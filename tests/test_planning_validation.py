"""成员 C：最终校验接入测试。"""

import unittest
from copy import deepcopy

from festivalfit.contracts import Context, normalize
from festivalfit.planning import FestivalPlanning


class PlanningValidationTests(unittest.TestCase):
    def setUp(self):
        self.context = Context(
            run_id="validation-test",
            request_version=3,
            request=normalize({
                "date_start": "2026-12-05",
                "film_count": 2,
                "budget_cents": 4000,
                "required_titles": ["黑球"],
                "genres": ["悬疑"],
                "transport": "transit",
                "buffer_minutes": 10,
            }),
            feedback={},
            previous_plan=None,
            rejected_plans=[],
        )

        self.data = {
            "version": "ret-2",
            "scope": "离线模拟测试",
            "screenings": {
                "F01": self.film(
                    "黑球", "剧情", "17:30", "19:05", "A", 1800
                ),
                "F07": self.film(
                    "暗影回声", "悬疑", "19:20", "21:00", "B", 2200
                ),
                "F09": self.film(
                    "午夜放映室", "悬疑", "19:45", "21:25", "B", 2200
                ),
            },
            "routes": {"A:B": 25},
            "route_details": {
                "A:B": {
                    "status": "ok",
                    "from": "A",
                    "to": "B",
                    "mode": "transit",
                    "depart_at": "2026-12-05T19:05:00+08:00",
                    "minutes": 25,
                },
            },
        }

    @staticmethod
    def film(title, genre, start, end, venue, price):
        return {
            "title": title,
            "genre": genre,
            "date": "2026-12-05",
            "start": start,
            "end": end,
            "venue_id": venue,
            "venue": f"影院 {venue}",
            "price_cents": price,
            "availability_code": "available",
            "availability": "有座",
        }

    def run_plan(self, planner=None):
        planner = planner if planner is not None else FestivalPlanning()
        return planner.plan(
            self.context,
            self.data,
            progress=lambda message: None,
        )

    def test_rejects_short_transfer_and_returns_valid_alternative(self):
        result = self.run_plan()

        self.assertEqual(result["status"], "PLAN_READY")
        self.assertEqual(
            [plan["screening_ids"] for plan in result["plans"]],
            [["F01", "F09"]],
        )

        plan = result["plans"][0]
        self.assertTrue(plan["verified"])
        self.assertEqual(plan["total_price_cents"], 4000)
        self.assertEqual(
            plan["transfers"][0]["margin_minutes"], 5
        )

    def test_binds_versions_and_does_not_modify_inputs(self):
        original_data = deepcopy(self.data)
        original_request = deepcopy(self.context.request)

        result = self.run_plan()

        self.assertEqual(result["status"], "PLAN_READY")
        self.assertEqual(result["request_version"], 3)
        self.assertEqual(result["data_version"], "ret-2")

        validation = result["plans"][0]["validation"]
        self.assertEqual(validation["request_version"], 3)
        self.assertEqual(validation["data_version"], "ret-2")
        self.assertEqual(self.data, original_data)
        self.assertEqual(self.context.request, original_request)

    def test_unknown_availability_does_not_pass(self):
        self.data["screenings"]["F09"]["availability_code"] = "unknown"

        result = self.run_plan()

        self.assertEqual(result["status"], "NO_PLAN_FOUND")
        self.assertNotIn("plans", result)

        errors = [
            error
            for failure in result["validation_failures"]
            for error in failure["errors"]
        ]
        self.assertTrue(
            any(
                error["code"] == "AVAILABILITY_UNKNOWN"
                for error in errors
            )
        )

    def test_all_invalid_candidates_do_not_claim_global_infeasibility(self):
        del self.data["screenings"]["F09"]

        result = self.run_plan()

        self.assertEqual(result["status"], "NO_PLAN_FOUND")
        self.assertNotIn("plans", result)

        errors = result["validation_failures"][0]["errors"]
        shortfall = next(
            error
            for error in errors
            if error["code"] == "TRANSFER_SHORTFALL"
        )
        self.assertEqual(shortfall["shortfall_min"], 20)

    def test_validator_exception_returns_error_without_details(self):
        def broken_validator(context, data, screening_ids):
            raise RuntimeError("private-exception-details")

        result = self.run_plan(FestivalPlanning(broken_validator))

        self.assertEqual(result["status"], "ERROR")
        self.assertFalse(result["retryable"])
        self.assertNotIn("plans", result)
        self.assertNotIn("private-exception-details", str(result))


if __name__ == "__main__":
    unittest.main()