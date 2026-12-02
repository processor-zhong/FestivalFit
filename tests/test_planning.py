"""成员 C 规划接口的基础测试。"""

import unittest

from festivalfit.contracts import Context, normalize
from festivalfit.demo import DemoRetrieval
from festivalfit.planning import FestivalPlanning


class PlanningTests(unittest.TestCase):
    def setUp(self):
        self.context = Context(
            run_id="test-member-c",
            request_version=1,
            request=normalize({
                "date_start": "2026-12-05",
                "budget_cents": 4000,
                "film_count": 2,
            }),
            feedback={},
            previous_plan=None,
            rejected_plans=[],
        )
        self.planning = FestivalPlanning()

    def test_receives_demo_data_and_reports_progress(self):
        data = DemoRetrieval().retrieve(
            self.context,
            previous=None,
            needs=None,
        )
        messages = []

        result = self.planning.plan(
            self.context,
            data,
            progress=messages.append,
        )

        self.assertGreater(len(data["screenings"]), 0)
        self.assertEqual(result["status"], "NO_PLAN_FOUND")
        self.assertTrue(result["validation_failures"])
        self.assertNotIn("plans", result)
        self.assertTrue(messages)

    def test_empty_data_does_not_claim_infeasible(self):
        result = self.planning.plan(
            self.context,
            {"version": "empty-1", "screenings": {}},
            progress=lambda message: None,
        )

        self.assertEqual(result["status"], "NO_PLAN_FOUND")
        self.assertIn("没有", result["message"])


if __name__ == "__main__":
    unittest.main()