"""Web Agent boundary tests; no API key or model calls required."""
import tempfile
import unittest
from pathlib import Path

from festivalfit.agent_web import AgentOrchestrator, validate_instruction
from festivalfit.contracts import InputError
from festivalfit.planning import FestivalPlanning
from festivalfit.retrieval import FestivalRetrieval
from festivalfit.storage import Store


class AgentWebTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.store = Store(Path(self.temp.name) / "test.sqlite3")
        self.addCleanup(self.store.db.close)
        self.action = {"kind": "start", "request": {
            "date_start": "2026-12-05", "film_count": 2,
            "budget_cents": 4000, "required_titles": ["黑球"], "genres": ["悬疑"]}}
        self.app = AgentOrchestrator(self.store, FestivalRetrieval(), FestivalPlanning(),
            mode="gemini-offline", decision=lambda *_: self.action)
        self.sid = self.app.create()["id"]

    def wait(self, run):
        with self.app.changed:
            def current():
                return self.app._run(self.app._session(self.sid), run["id"])
            self.assertTrue(self.app.changed.wait_for(
                lambda: current()["state"] in {"COMPLETED", "FAILED", "INCOMPLETE"}, 8))
            return self.app.snapshot(self.sid)["runs"][-1]

    def test_first_message_and_replacement_use_existing_verified_pipeline(self):
        first = self.wait(self.app.message(self.sid, "两部，必看黑球")["run"])
        self.assertEqual(first["state"], "COMPLETED")
        selected = next(p for p in first["plans"] if p["screening_ids"] == ["F01", "F09"])
        self.action = {"kind": "feedback", "instruction": {
            "intent": "revise", "slot": 2, "action": "replace"}}
        second = self.wait(self.app.message(self.sid, "换第二部", selected["id"])["run"])
        self.assertEqual(second["state"], "COMPLETED")
        for plan in second["plans"]:
            self.assertIn("F01", plan["screening_ids"])
            self.assertNotIn("F09", plan["screening_ids"])
            self.assertTrue(plan["validation"]["valid"])
        self.assertEqual(len(self.app.snapshot(self.sid)["runs"]), 2)

    def test_clarification_before_first_run_is_saved(self):
        self.action = {"kind": "ask", "text": "请问哪一天？"}
        reply = self.app.message(self.sid, "想看电影")
        self.assertIn("哪一天", reply["text"])
        snapshot = self.app.snapshot(self.sid)
        self.assertFalse(snapshot["runs"])
        self.assertEqual(snapshot["messages"][-1]["version"], 0)

    def test_invalid_request_never_starts_run(self):
        self.action["request"]["budget_cents"] = -1
        self.assertIn("text", self.app.message(self.sid, "规划"))
        self.assertFalse(self.app.snapshot(self.sid)["runs"])

    def test_model_exception_is_safe_and_does_not_start_run(self):
        def broken(*_):
            raise RuntimeError("SECRET_EXCEPTION")
        self.app.decision = broken
        reply = self.app.message(self.sid, "规划")
        self.assertNotIn("SECRET_EXCEPTION", str(reply))
        self.assertFalse(self.app.snapshot(self.sid)["runs"])

    def test_concurrent_session_change_rejects_stale_model_result(self):
        def changed(*_):
            with self.app.changed:
                self.app._session(self.sid)["messages"].append({"role": "user", "text": "newer", "version": 0})
            return self.action
        self.app.decision = changed
        with self.assertRaises(InputError):
            self.app.message(self.sid, "older")
        self.assertFalse(self.app.snapshot(self.sid)["runs"])

    def test_zero_negative_boolean_slots_and_unknown_fields_rejected(self):
        for slot in (0, -1, True, "2"):
            with self.assertRaises(InputError):
                validate_instruction({"intent": "revise", "slot": slot, "action": "replace"})
        with self.assertRaises(InputError):
            validate_instruction({"intent": "revise", "patch": {"verified": True}})

    def test_ambiguous_reference_requests_clarification(self):
        self.wait(self.app.message(self.sid, "规划")["run"])
        self.action = {"kind": "feedback", "instruction": {
            "intent": "revise", "slot": 2, "action": "replace"}}
        self.assertIn("text", self.app.message(self.sid, "换第二部"))
        self.assertEqual(len(self.app.snapshot(self.sid)["runs"]), 1)


if __name__ == "__main__":
    unittest.main()
