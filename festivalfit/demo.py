"""Scripted adapter responses for testing the handoff, not a feasibility engine."""
from datetime import datetime, timezone
from time import sleep

FILMS = {
    "F01": ("黑球", "剧情", "A", "17:30", "19:05", 1800),
    "F07": ("暗影回声", "悬疑", "B", "19:20", "21:00", 2200),
    "F09": ("午夜放映室", "悬疑", "B", "19:45", "21:25", 2200),
    "F11": ("雨后的城市", "剧情", "A", "19:30", "21:10", 1200),
    "F12": ("失物招领", "喜剧", "A", "19:35", "21:15", 1200),
}

class DemoRetrieval:
    def retrieve(self, context, *, previous, needs):
        sleep(0.35)
        if previous:
            return {**previous, "version": "demo-2", "routes": {"A:B": 25}}
        screenings = {}
        for key, (title, genre, venue, start, end, price) in FILMS.items():
            screenings[key] = {"title": title, "genre": genre, "venue": f"影院 {venue}（模拟）",
                               "date": context.request["date_start"], "start": start, "end": end,
                               "price_cents": price, "poster_url": None,
                               "source_url": None, "availability": "模拟库存"}
        return {"version": "demo-1", "screenings": screenings, "routes": {},
                "scope": "固定模拟场次", "queried_at": datetime.now(timezone.utc).isoformat()}

class DemoPlanning:
    def plan(self, context, data, *, progress):
        sleep(0.3)
        request = context.request
        if request.get("budget_cents") == 2000 and request.get("film_count") == 2:
            return {"status": "INFEASIBLE", "scope": data["scope"],
                    "message": "演示场景中两场的最低票价超过 S$20。可以尝试提高预算。"}
        supported = (
            request.get("film_count") in (None, 2)
            and request.get("budget_cents") in (None, 3000, 4000)
            and request.get("buffer_minutes") in (None, 10)
            and request.get("transport") in ("auto", "transit")
            and request.get("earliest_start") in (None, "17:00", "17:30")
            and request.get("latest_end") in (None, "22:00", "23:00")
            and set(request["required_titles"]) <= {"黑球"}
            and not request["notes"]
        )
        if not supported:
            return {"status": "NO_PLAN_FOUND", "message": "此条件超出固定样例覆盖范围，可用真实规划适配器处理。"}
        options = [
            (["F01", "F09"], 4000, "悬疑搭配", "保留《黑球》，搭配悬疑片，模拟换场余量 5 分钟。"),
            (["F01", "F11"], 3000, "同影院 · 更省", "两场在同一家影院，票价合计 S$30。"),
            (["F01", "F12"], 3000, "同影院 · 喜剧备选", "同影院观看一部剧情片和一部喜剧。"),
        ]
        accepted = []
        for ids, cost, label, reason in options:
            films = [data["screenings"][key] for key in ids]
            if ((request["budget_cents"] is not None and cost > request["budget_cents"])
                    or any(f["title"] in request["excluded_titles"] for f in films)
                    or any(f["genre"] in request["excluded_genres"] for f in films)
                    or (request["genre_mode"] == "only" and request["genres"]
                        and any(f["genre"] not in request["genres"] for f in films))
                    or ids in context.rejected_plans
                    or set(context.feedback.get("keep_ids", [])) - set(ids)
                    or set(context.feedback.get("replace_ids", [])) & set(ids)):
                continue
            if ids[-1] == "F09" and not data["routes"]:
                return {"status": "NEED_INFORMATION", "needs": [
                    {"kind": "route", "from": "A", "to": "B",
                     "depart_at": request["date_start"] + "T19:05:00+08:00", "mode": "transit"}]}
            accepted.append({"screening_ids": ids, "total_price_cents": cost, "title": label,
                             "reason": reason, "verified": True,
                             "validation_summary": "固定样例的预设验证结果",
                             "source_scope": data["scope"], "queried_at": data["queried_at"],
                             "transfers": [{"from": "A", "to": "B", "mode": "公共交通", "minutes": 25,
                                            "buffer_minutes": 10, "margin_minutes": 5}]
                                          if ids[-1] == "F09" else []})
        if not accepted:
            return {"status": "NO_PLAN_FOUND", "message": "固定样例没有匹配的替代方案。"}
        if data["routes"]:
            progress("模拟规划已收到路线数据。预设样例排除了少 20 分钟的 F01 → F07。")
        return {"status": "PLAN_READY", "request_version": context.request_version,
                "data_version": data["version"], "plans": accepted}
