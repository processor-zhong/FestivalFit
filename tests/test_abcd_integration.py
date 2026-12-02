"""A 调度、B 检索、C 规划、D 校验的离线联调测试。"""

import tempfile
import unittest
from pathlib import Path

from festivalfit.orchestrator import Orchestrator, TERMINAL
from festivalfit.planning import FestivalPlanning
from festivalfit.retrieval import FestivalRetrieval
from festivalfit.storage import Store


class ABCDIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)

        self.store = Store(Path(self.temp.name) / "integration.sqlite3")
        self.addCleanup(self.store.db.close)

        self.app = Orchestrator(
            self.store,
            FestivalRetrieval(),
            FestivalPlanning(),
        )
        self.sid = self.app.create()["id"]

    def wait_for_run(self, run):
        with self.app.changed:
            def current():
                return self.app._run(
                    self.app._session(self.sid),
                    run["id"],
                )

            finished = self.app.changed.wait_for(
                lambda: current()["state"] in TERMINAL,
                timeout=10,
            )
            self.assertTrue(finished, "联调任务未在规定时间内结束")

            return next(
                item
                for item in self.app.snapshot(self.sid)["runs"]
                if item["id"] == run["id"]
            )

    def test_plan_then_replace_second_screening(self):
        first = self.wait_for_run(
            self.app.submit(self.sid, {
                "date_start": "2026-12-05",
                "film_count": 2,
                "budget_cents": 4000,
                "required_titles": ["黑球"],
                "genres": ["悬疑"],
                "transport": "transit",
                "buffer_minutes": 10,
            })
        )

        self.assertEqual(first["state"], "COMPLETED", first)
        self.assertGreater(len(first["plans"]), 0)
        self.assertLessEqual(len(first["plans"]), 3)

        selected = next(
            (
                plan
                for plan in first["plans"]
                if plan["screening_ids"] == ["F01", "F09"]
            ),
            None,
        )
        self.assertIsNotNone(selected, first["plans"])
        self.assertTrue(selected["validation"]["valid"])
        self.assertEqual(
            selected["transfers"][0]["margin_minutes"], 5
        )

        response = self.app.message(
            self.sid,
            "第二部换一部",
            selected["id"],
        )
        self.assertIn("run", response)

        second = self.wait_for_run(response["run"])

        self.assertEqual(second["state"], "COMPLETED", second)
        self.assertTrue(second["plans"])

        for plan in second["plans"]:
            self.assertIn("F01", plan["screening_ids"])
            self.assertNotIn("F09", plan["screening_ids"])
            self.assertTrue(plan["verified"])
            self.assertTrue(plan["validation"]["valid"])

        history = self.app.snapshot(self.sid)["runs"]
        self.assertEqual(len(history), 2)
        self.assertEqual(history[0]["plans"], first["plans"])


if __name__ == "__main__":
    unittest.main()