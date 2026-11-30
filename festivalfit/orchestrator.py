"""Session memory, adapter routing, and replayable progress events."""
from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timezone
from queue import Empty, Queue
from threading import Condition, Thread
from uuid import uuid4

from .contracts import Clarification, Context, InputError, RetryableError, normalize
from .parser import parse_feedback

TERMINAL = {"COMPLETED", "NO_SOLUTION", "INCOMPLETE", "FAILED", "CANCELLED"}

class Superseded(Exception):
    pass

class Orchestrator:
    def __init__(self, store, retrieval, planning, *, parser=parse_feedback,
                 timeout=10, retries=1, max_calls=12, mode="demo"):
        self.store, self.retrieval, self.planning = store, retrieval, planning
        self.parser, self.timeout, self.retries = parser, timeout, retries
        self.max_calls, self.mode = max_calls, mode
        self.changed = Condition()
        self.sessions = store.load()
        for session in self.sessions.values():
            for run in session["runs"]:
                if run["state"] not in TERMINAL | {"WAITING_FOR_USER"}:
                    self._event(session, run, "FAILED", "服务重启，未完成的任务已中断。")

    def create(self):
        with self.changed:
            session = {"id": uuid4().hex, "mode": self.mode, "runs": [], "messages": [],
                       "versions": [], "rejected_plans": []}
            self.sessions[session["id"]] = session
            self.store.save(session)
            return deepcopy(session)

    def _session(self, session_id):
        if session_id not in self.sessions:
            raise InputError("找不到此对话。")
        return self.sessions[session_id]

    def _run(self, session, run_id):
        for run in session["runs"]:
            if run["id"] == run_id:
                return run
        raise InputError("找不到此任务。")

    def snapshot(self, session_id):
        with self.changed:
            return deepcopy(self._session(session_id))

    def _event(self, session, run, state, message):
        with self.changed:
            run["state"] = state
            run["events"].append({"event_id": len(run["events"]) + 1, "run_id": run["id"],
                                  "request_version": run["version"], "state": state,
                                  "timestamp": datetime.now(timezone.utc).isoformat(), "message": message})
            self.store.save(session)
            self.changed.notify_all()

    def _active(self, run):
        if run["state"] in TERMINAL:
            raise Superseded()

    def _start(self, session, request, feedback, previous_plan, request_id=None):
        if request_id:
            for old in session["runs"]:
                if old.get("request_id") == request_id:
                    return deepcopy(old)
        if session["runs"] and session["runs"][-1]["state"] not in TERMINAL:
            self._event(session, session["runs"][-1], "CANCELLED", "已切换到新一轮规划。")
        version = len(session["versions"]) + 1
        session["versions"].append(request)
        run = {"id": uuid4().hex, "version": version, "request_id": request_id,
               "request": request, "feedback": feedback, "previous_plan": previous_plan,
               "events": [], "plans": [], "question": None, "calls": 0, "mode": self.mode}
        session["runs"].append(run)
        self._event(session, run, "CREATED", "已接收本轮需求。")
        context = deepcopy(Context(run["id"], version, request, feedback, previous_plan,
                                   session["rejected_plans"]))
        Thread(target=self._execute, args=(session, run, context), daemon=True).start()
        return deepcopy(run)

    def submit(self, session_id, raw, request_id=None):
        with self.changed:
            session = self._session(session_id)
            prior = session["versions"][-1] if session["versions"] else {}
            request = normalize({**prior, **raw} if isinstance(raw, dict) else raw)
            return self._start(session, request, {}, None, request_id)

    def cancel(self, session_id, run_id):
        with self.changed:
            session = self._session(session_id)
            run = self._run(session, run_id)
            if run["state"] not in TERMINAL:
                self._event(session, run, "CANCELLED", "已取消任务。")
            return deepcopy(run)

    def events(self, session_id, run_id, after, timeout=10):
        with self.changed:
            run = self._run(self._session(session_id), run_id)
            self.changed.wait_for(lambda: len(run["events"]) > after or run["state"] in TERMINAL,
                                  timeout=timeout)
            return deepcopy(run["events"][after:]), run["state"] in TERMINAL

    def answer(self, session_id, run_id, question_id, version, patch):
        with self.changed:
            session = self._session(session_id)
            run = self._run(session, run_id)
            if (run["state"] != "WAITING_FOR_USER" or run["version"] != version
                    or run["question"]["id"] != question_id):
                raise InputError("这个问题已失效，请查看当前任务。")
            if not isinstance(patch, dict) or not patch:
                raise InputError("请明确填写愿意修改的条件。")
            merged = {**run["request"], **patch}
            if "date_start" in patch and "date_end" not in patch and run["request"]["date_start"] == run["request"]["date_end"]:
                merged["date_end"] = patch["date_start"]
            request = normalize(merged)
            if request == run["request"]:
                raise InputError("请至少修改一项条件。")
            return self._start(session, request, run["feedback"], run["previous_plan"])

    def message(self, session_id, text, plan_id=None):
        if not isinstance(text, str) or not text.strip():
            raise InputError("请输入反馈。")
        try:
            instruction = self.parser(text)
            parse_error = None
        except Clarification as exc:
            instruction, parse_error = {}, str(exc)
        with self.changed:
            session = self._session(session_id)
            if not session["versions"]:
                raise InputError("请先提交观影日期。")
            version = len(session["versions"])
            session["messages"].append({"role": "user", "text": text, "plan_id": plan_id, "version": version})
            try:
                if parse_error:
                    raise Clarification(parse_error)
                response = self._apply_message(session, instruction, plan_id)
            except (Clarification, InputError) as exc:
                response = {"text": str(exc)}
            if "text" in response:
                session["messages"].append({"role": "assistant", "text": response["text"], "version": version})
            self.store.save(session)
            return response

    def _apply_message(self, session, instruction, plan_id):
        intent = instruction.get("intent")
        runs = session["runs"]
        plans = next((run["plans"] for run in reversed(runs) if run["plans"]), [])
        history = {plan["id"]: plan for run in runs for plan in run["plans"]}
        selected = history.get(plan_id)
        index = instruction.get("plan_index")
        if index:
            if index > len(plans):
                raise Clarification("最近一轮没有这个编号的方案，请选择要引用的方案。")
            selected = plans[index - 1]
        if plan_id and not selected:
            raise Clarification("找不到引用的方案，请重新选择。")
        if not selected and len(plans) == 1:
            selected = plans[0]
        if intent == "compare":
            if len(plans) < 2:
                raise Clarification("至少需要两个方案才能比较。")
            return {"text": "\n".join(
                f'{p["title"]} · S${p["total_price_cents"] / 100:.2f} · {p["reason"]}' for p in plans)}
        if intent == "explain":
            if not selected:
                raise Clarification("请选择要解释的方案。")
            return {"text": selected["reason"]}
        if intent not in {"restore_budget", "revise"}:
            raise Clarification("请说明想调整的观影条件。")
        request = deepcopy(session["versions"][-1])
        feedback = deepcopy(runs[-1]["feedback"])
        if intent == "restore_budget":
            if len(session["versions"]) < 2:
                raise Clarification("暂时没有上一版预算。")
            request["budget_cents"] = session["versions"][-2]["budget_cents"]
        else:
            request.update(instruction.get("patch", {}))
            if "date_start" in instruction.get("patch", {}) and "date_end" not in instruction["patch"]:
                last = session["versions"][-1]
                if last["date_start"] == last["date_end"]:
                    request["date_end"] = request["date_start"]
            for key, field in (("exclude_title", "excluded_titles"), ("exclude_genre", "excluded_genres")):
                if instruction.get(key):
                    request[field].append(instruction[key])
            if instruction.get("slot"):
                if not selected:
                    raise Clarification("请选择要修改的方案，再告诉我第几部需要调整。")
                ids = selected["screening_ids"]
                slot = instruction["slot"] - 1
                if slot >= len(ids):
                    raise Clarification("此方案没有那一场，请核对场次。")
                feedback.update(
                    keep_ids=[ids[slot]] if instruction["action"] == "keep" else ids[:slot] + ids[slot+1:],
                    replace_ids=[] if instruction["action"] == "keep" else [ids[slot]],
                )
        request = normalize(request)
        if (request["date_start"], request["date_end"]) != (session["versions"][-1]["date_start"], session["versions"][-1]["date_end"]):
            feedback = {}
        if instruction.get("reject_all"):
            for plan in plans:
                if plan["screening_ids"] not in session["rejected_plans"]:
                    session["rejected_plans"].append(plan["screening_ids"])
        return {"run": self._start(session, request, feedback, selected)}

    def _adapter(self, session, run, state, label, function):
        for attempt in range(self.retries + 1):
            with self.changed:
                self._active(run)
                if run["calls"] >= self.max_calls:
                    raise RetryableError("已达到本轮调用上限。")
                run["calls"] += 1
                self._event(session, run, state, label if not attempt else f"正在重试：{label}")
            result = Queue(maxsize=1)
            def invoke(target, output):
                try:
                    output.put((True, target()))
                except Exception as exc:
                    output.put((False, exc))
            Thread(target=invoke, args=(function, result), daemon=True).start()
            try:
                ok, value = result.get(timeout=self.timeout)
            except Empty:
                ok, value = False, RetryableError("模块调用超时。")
            with self.changed:
                self._active(run)
            if ok:
                return value
            if not isinstance(value, RetryableError) or attempt == self.retries:
                raise value

    def _execute(self, session, run, context):
        try:
            self._route(session, run, context)
        except Superseded:
            return
        except (InputError, RetryableError) as exc:
            with self.changed:
                if run["state"] not in TERMINAL:
                    self._event(session, run, "FAILED", str(exc))
        except Exception:
            import logging
            logging.exception("Adapter failure for run %s", run["id"])
            with self.changed:
                if run["state"] not in TERMINAL:
                    self._event(session, run, "FAILED", "模块执行失败，请重试。")

    def _route(self, session, run, context):
        data, needs, seen = None, None, set()
        while True:
            label = "正在检索场次和影院。" if needs is None else "正在按规划模块的请求补查信息。"
            if run["mode"] == "demo":
                label = "模拟调用 · " + label
            data = self._adapter(session, run, "RETRIEVING", label,
                                 lambda prior=data, pending=needs: self.retrieval.retrieve(
                                     deepcopy(context), previous=deepcopy(prior), needs=deepcopy(pending)))
            if (not isinstance(data, dict) or not isinstance(data.get("version"), str)
                    or not isinstance(data.get("screenings"), dict)):
                raise InputError("检索模块返回了无效的数据格式。")
            def progress(message):
                with self.changed:
                    self._active(run)
                    if run["state"] == "PLANNING":
                        self._event(session, run, "PLANNING", message)
            result = self._adapter(session, run, "PLANNING", "正在请求规划模块。",
                                   lambda snapshot=data: self.planning.plan(
                                       deepcopy(context), deepcopy(snapshot), progress=progress))
            if not isinstance(result, dict):
                raise InputError("规划模块返回了无效的数据格式。")
            status = result.get("status")
            if status == "ERROR" and result.get("retryable") is True:
                if not run.get("retried_planning_error"):
                    with self.changed:
                        self._active(run)
                        run["retried_planning_error"] = True
                        self._event(session, run, "PLANNING", "规划模块报告暂时故障，正在重试。")
                    result = self._adapter(session, run, "PLANNING", "正在重试规划模块。",
                                           lambda: self.planning.plan(deepcopy(context), deepcopy(data), progress=progress))
                    if not isinstance(result, dict):
                        raise InputError("规划模块返回了无效的数据格式。")
                    status = result.get("status")
            if status in ("NEED_INFORMATION", "NO_PLAN_FOUND") and result.get("needs"):
                import json
                needs = result["needs"]
                if not isinstance(needs, list) or any(not isinstance(need, dict) for need in needs):
                    raise InputError("补查请求格式无效。")
                key = tuple(sorted(set(json.dumps(need, sort_keys=True) for need in needs)))
                if key not in seen:
                    seen.add(key)
                    continue
                result["message"] = "规划模块重复请求相同信息，目前无法确认方案。"
                status = "NO_PLAN_FOUND"
            with self.changed:
                self._active(run)
                if status == "PLAN_READY":
                    run["plans"] = self._plans(result, data, context)
                    self._event(session, run, "COMPLETED", f"已收到 {len(run['plans'])} 个方案。")
                elif status == "INFEASIBLE":
                    if not result.get("scope") or not result.get("message"):
                        raise InputError("无解响应缺少判断范围或依据。")
                    run["question"] = {"id": uuid4().hex, "version": run["version"],
                                       "scope": result["scope"], "message": result["message"]}
                    self._event(session, run, "WAITING_FOR_USER", "当前范围内确认无解，等待你决定是否修改条件。")
                elif status in ("NEED_INFORMATION", "NO_PLAN_FOUND"):
                    self._event(session, run, "INCOMPLETE", result.get("message") or "目前未找到可验证的方案。")
                elif status == "ERROR":
                    self._event(session, run, "FAILED", result.get("message") or "规划模块执行失败。")
                else:
                    raise InputError("规划模块返回了未知状态。")
                return

    def _plans(self, result, data, context):
        if result.get("request_version") != context.request_version or result.get("data_version") != data["version"]:
            raise InputError("规划结果与本轮需求或数据版本不一致。")
        raw = result.get("plans")
        if not isinstance(raw, list) or not raw:
            raise InputError("规划模块未提供方案。")
        plans, seen = [], set()
        for plan in raw:
            if not isinstance(plan, dict):
                raise InputError("方案格式无效。")
            ids = plan.get("screening_ids")
            if (not isinstance(ids, list) or not ids or any(
                    not isinstance(i, str) or i not in data["screenings"] for i in ids)
                    or len(set(ids)) != len(ids) or plan.get("verified") is not True
                    or not isinstance(plan.get("validation_summary"), str) or not plan["validation_summary"].strip()
                    or type(plan.get("total_price_cents")) is not int
                    or not isinstance(plan.get("reason"), str)):
                raise InputError("方案缺少有效的场次引用、费用、推荐理由或验证摘要。")
            signature = tuple(ids)
            if signature in seen or ids in context.rejected_plans:
                continue
            seen.add(signature)
            plans.append({**plan, "id": uuid4().hex,
                          "title": plan.get("title") or f"方案 {len(plans) + 1}",
                          "screenings": [data["screenings"][i] for i in ids]})
            if len(plans) == 3:
                break
        if not plans:
            raise InputError("没有可展示的新方案。")
        return plans
