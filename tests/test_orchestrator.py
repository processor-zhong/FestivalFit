import json
import tempfile
import unittest
from pathlib import Path
from threading import Event

from festivalfit.contracts import InputError
from festivalfit.demo import DemoPlanning, DemoRetrieval
from festivalfit.orchestrator import Orchestrator, TERMINAL
from festivalfit.storage import Store

DATE = {"date_start": "2026-12-05"}

class WorkflowTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.store = Store(Path(self.temp.name) / "runs.sqlite3")
        self.addCleanup(self.store.db.close)
        self.app = Orchestrator(self.store, DemoRetrieval(), DemoPlanning())
        self.sid = self.app.create()["id"]

    def wait(self, run, states=TERMINAL):
        with self.app.changed:
            def current():
                return self.app._run(self.app._session(self.sid), run["id"])
            if not self.app.changed.wait_for(lambda: current()["state"] in states, timeout=5):
                self.fail(current())
            return self.app.snapshot(self.sid)["runs"][run["version"] - 1]

    def test_date_only_supplement_then_edit_in_same_session(self):
        run = self.wait(self.app.submit(self.sid, DATE))
        self.assertEqual(run["state"], "COMPLETED")
        self.assertIsNone(run["request"]["budget_cents"])
        self.assertEqual(run["plans"][0]["screening_ids"], ["F01", "F09"])
        self.assertEqual(run["plans"][0]["transfers"][0]["margin_minutes"], 5)
        self.assertTrue(any("少 20 分钟" in event["message"] for event in run["events"]))
        self.assertEqual(len(run["plans"]), 3)
        reference = run["plans"][0]["id"]
        next_run = self.app.message(self.sid, "第二部换一部", reference)["run"]
        edited = self.wait(next_run)
        self.assertEqual(edited["state"], "COMPLETED")
        self.assertEqual(edited["feedback"]["keep_ids"], ["F01"])
        self.assertTrue(all("F09" not in plan["screening_ids"] for plan in edited["plans"]))
        self.assertEqual(edited["request"]["date_start"], DATE["date_start"])
        response = self.app.message(self.sid, "为什么推荐", reference)
        self.assertEqual(response["text"], run["plans"][0]["reason"])
        self.assertEqual(len(self.app.snapshot(self.sid)["runs"]), 2)
        restored = Orchestrator(self.store, DemoRetrieval(), DemoPlanning())
        self.assertEqual(restored.snapshot(self.sid), self.app.snapshot(self.sid))

    def test_budget_confirmation_and_stale_answer(self):
        run = self.app.submit(self.sid, {**DATE, "budget_cents": 2000, "film_count": 2,
                                         "required_titles": ["黑球"]})
        waiting = self.wait(run, {"WAITING_FOR_USER"})
        self.assertEqual(waiting["request"]["budget_cents"], 2000)
        question = waiting["question"]
        with self.assertRaises(InputError):
            self.app.answer(self.sid, run["id"], question["id"], 99, {"budget_cents": 3000})
        adjusted = self.wait(self.app.answer(self.sid, run["id"], question["id"], 1, {"budget_cents": 3000}))
        self.assertEqual(adjusted["state"], "COMPLETED")
        self.assertEqual(adjusted["request"]["required_titles"], ["黑球"])
        self.assertEqual(adjusted["request"]["film_count"], 2)
        self.assertEqual(adjusted["request"]["budget_cents"], 3000)

    def test_duplicate_request_and_cancel_ignore_late_result(self):
        started, release = Event(), Event()
        class BlockingRetrieval:
            def retrieve(self, *args, **kwargs):
                started.set()
                release.wait(2)
                return DemoRetrieval().retrieve(*args, **kwargs)
        self.app.retrieval = BlockingRetrieval()
        run = self.app.submit(self.sid, DATE, "unique-click")
        try:
            self.assertTrue(started.wait(2))
            self.assertEqual(self.app.submit(self.sid, DATE, "unique-click")["id"], run["id"])
            self.app.cancel(self.sid, run["id"])
        finally:
            release.set()
        replacement = self.wait(self.app.submit(self.sid, {**DATE, "budget_cents": 3000}))
        self.assertEqual(replacement["state"], "COMPLETED")
        old = self.app.snapshot(self.sid)["runs"][0]
        self.assertEqual(old["events"][-1]["state"], "CANCELLED")
        self.assertEqual(old["plans"], [])

    def test_routes_do_not_loop(self):
        class RepeatingPlanner:
            def plan(self, context, data, *, progress):
                return {"status": "NEED_INFORMATION", "needs": [{"kind": "route", "from": "A", "to": "B"}]}
        self.app.planning = RepeatingPlanner()
        run = self.wait(self.app.submit(self.sid, DATE))
        self.assertEqual((run["state"], run["calls"]), ("INCOMPLETE", 4))

    def test_timeout_has_limited_retry(self):
        release = Event()
        class SlowRetrieval:
            def retrieve(self, *args, **kwargs):
                release.wait(2)
                return {}
        self.app.retrieval = SlowRetrieval()
        self.app.timeout = 0.03
        try:
            run = self.wait(self.app.submit(self.sid, DATE))
            self.assertEqual((run["state"], run["calls"]), ("FAILED", 2))
            self.assertIn("超时", run["events"][-1]["message"])
        finally:
            release.set()

    def test_actual_feedback_budget_and_replay(self):
        run = self.wait(self.app.submit(self.sid, {**DATE, "budget_cents": 4000, "film_count": 2}))
        edited = self.wait(self.app.message(self.sid, "预算改成 S$30")["run"])
        request = edited["request"]
        self.assertEqual((request["budget_cents"], request["film_count"]), (3000, 2))
        self.assertEqual(len(edited["plans"]), 2)
        restored = self.wait(self.app.message(self.sid, "用上一版预算")["run"])
        self.assertEqual(restored["request"]["budget_cents"], 4000)
        events, ended = self.app.events(self.sid, run["id"], 1)
        self.assertTrue(ended)
        self.assertEqual(events[0]["event_id"], 2)
        self.assertEqual(events[-1]["state"], "COMPLETED")
        json.dumps(events)

    def test_contract_rejects_bad_version(self):
        class WrongVersionPlanner(DemoPlanning):
            def plan(self, context, data, *, progress):
                result = super().plan(context, data, progress=progress)
                return {**result, "request_version": 99}
        self.app.planning = WrongVersionPlanner()
        run = self.wait(self.app.submit(self.sid, {**DATE, "budget_cents": 3000}))
        self.assertEqual(run["state"], "FAILED")
        self.assertEqual(run["plans"], [])
