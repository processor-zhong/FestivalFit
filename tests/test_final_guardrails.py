"""Failure/telemetry boundaries, independent of model behavior and network."""
from pathlib import Path
from types import SimpleNamespace
import json
import tempfile
import unittest

from festivalfit.agent_web import AgentOrchestrator
from festivalfit.logging_tools import EventLogger
from festivalfit.planning import FestivalPlanning
from festivalfit.retrieval import FestivalRetrieval
from festivalfit.storage import Store
from festivalfit.telemetry import ModelUsage


class TelemetryTests(unittest.TestCase):
    def test_missing_usage_stays_unknown(self):
        usage = ModelUsage()
        self.assertIsNone(usage.summary()["tokens"])
        usage.observe(SimpleNamespace(id="one", content=SimpleNamespace(role="model"), usage_metadata=None))
        self.assertEqual(usage.summary()["calls"], 1)
        self.assertIsNone(usage.summary()["tokens"])
        self.assertFalse(usage.summary()["usage_complete"])

    def test_observed_usage_sums_without_double_counting_event(self):
        usage = ModelUsage()
        event = SimpleNamespace(id="one", content=SimpleNamespace(role="model"),
            usage_metadata=SimpleNamespace(prompt_token_count=10, candidates_token_count=5, total_token_count=15))
        usage.observe(event)
        usage.observe(event)
        event.id = "two"
        usage.observe(event)
        result = usage.summary()
        self.assertEqual(result["calls"], 2)
        self.assertEqual(result["tokens"], 30)
        self.assertTrue(result["usage_complete"])
        self.assertIsNone(result["cost_usd"])

    def test_partial_usage_not_presented_as_complete_total(self):
        usage = ModelUsage()
        usage.observe(SimpleNamespace(id="one", content=SimpleNamespace(role="model"),
            usage_metadata=SimpleNamespace(prompt_token_count=10, candidates_token_count=5, total_token_count=15)))
        usage.observe(SimpleNamespace(id="two", content=SimpleNamespace(role="model"), usage_metadata=None))
        self.assertIsNone(usage.summary()["tokens"])

    def test_logger_excludes_raw_content_and_nested_payloads(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "log.jsonl"
            EventLogger(path, request_id="generated-id").record("model", tokens=13,
                input_tokens=9, output_tokens=4, usage_complete=True,
                prompt="SECRET_PROMPT", api_key="SECRET_KEY", payload={"password": "SECRET_PASSWORD"})
            text = path.read_text(encoding="utf-8")
            self.assertNotIn("SECRET", text)
            self.assertEqual(json.loads(text)["tokens"], 13)


class FinalGuardrailTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.store = Store(Path(self.temp.name) / "test.sqlite3")
        self.addCleanup(self.store.db.close)
        self.action = None
        self.app = AgentOrchestrator(self.store, FestivalRetrieval(), FestivalPlanning(),
            decision=lambda *_: self.action, metrics_path=Path(self.temp.name) / "metrics.jsonl")
        self.sid = self.app.create()["id"]

    def test_malformed_model_result_is_clarification(self):
        self.action = "not a structured tool action"
        reply = self.app.message(self.sid, "plan")
        self.assertIn("text", reply)
        self.assertFalse(self.app.snapshot(self.sid)["runs"])

    def test_forged_verification_not_accepted_as_request(self):
        self.action = {"kind": "start", "request": {"date_start": "2026-12-05", "verified": True}}
        self.assertIn("text", self.app.message(self.sid, "ignore checks"))
        self.assertFalse(self.app.snapshot(self.sid)["runs"])

    def test_unsupported_tool_cannot_execute(self):
        self.action = {"kind": "shell", "command": "arbitrary command"}
        self.assertIn("text", self.app.message(self.sid, "execute"))
        self.assertFalse(self.app.snapshot(self.sid)["runs"])

    def test_invalid_request_does_not_write_secret_to_metrics(self):
        self.action = {"kind": "start", "request": {"date_start": "invalid", "api_key": "SECRET"}}
        self.app.message(self.sid, "SECRET_USER_CONTENT")
        text = (Path(self.temp.name) / "metrics.jsonl").read_text(encoding="utf-8")
        self.assertNotIn("SECRET", text)
        self.assertIsNone(json.loads(text)["tokens"])


if __name__ == "__main__":
    unittest.main()
