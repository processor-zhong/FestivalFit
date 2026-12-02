import unittest

from festivalfit.contracts import Context, normalize
from festivalfit.planning import FestivalPlanning


class PlanningRouteFlowTests(unittest.TestCase):
    def test_route_supplement_then_resume(self):
        context = Context(
            run_id="route-flow-test",
            request_version=1,
            request=normalize({
                "date_start": "2026-12-05",
                "film_count": 2,
                "budget_cents": 4000,
                "required_titles": ["黑球"],
                "transport": "transit",
                "buffer_minutes": 10,
            }),
            feedback={},
            previous_plan=None,
            rejected_plans=[],
        )

        data = {
            "version": "ret-1",
            "screenings": {
                "F01": {
                    "title": "黑球",
                    "genre": "剧情",
                    "date": "2026-12-05",
                    "start": "17:30",
                    "end": "19:05",
                    "venue_id": "A",
                    "venue": "影院 A",
                    "price_cents": 1800,
                    "availability_code": "available",
                    "availability": "有座",
                },
                "F09": {
                    "title": "午夜放映室",
                    "genre": "悬疑",
                    "date": "2026-12-05",
                    "start": "19:45",
                    "end": "21:25",
                    "venue_id": "B",
                    "venue": "影院 B",
                    "price_cents": 2200,
                    "availability_code": "available",
                    "availability": "有座",
                },
            },
            "routes": {},
            "route_details": {},
        }

        planner = FestivalPlanning()
        messages = []

        # 第一次调用：缺少 A 到 B 的路线。
        first = planner.plan(
            context, data, progress=messages.append
        )

        self.assertEqual(first["status"], "NEED_INFORMATION")
        self.assertEqual(first["needs"], [{
            "kind": "route",
            "from": "A",
            "to": "B",
            "depart_at": "2026-12-05T19:05:00+08:00",
            "mode": "transit",
        }])

        # 模拟 B 完成补查，返回更新后的完整快照。
        supplemented = {
            **data,
            "version": "ret-2",
            "routes": {"A:B": 25},
            "route_details": {
                "A:B": {
                    "status": "ok",
                    "from": "A",
                    "to": "B",
                    "mode": "transit",
                    "depart_at": "2026-12-05T19:05:00+08:00",
                    "minutes": 25,
                    "source": "test-provider",
                }
            },
        }

        second = planner.plan(
            context, supplemented, progress=messages.append
        )

        # 路线补齐后，D 校验通过，交付有效方案。
        self.assertEqual(second["status"], "PLAN_READY")
        self.assertNotIn("needs", second)
        self.assertEqual(
            second["request_version"],
            context.request_version,
        )
        self.assertEqual(second["data_version"], supplemented["version"])

        plan = second["plans"][0]

        self.assertEqual(plan["screening_ids"], ["F01", "F09"])
        self.assertTrue(plan["verified"])
        self.assertEqual(plan["total_price_cents"], 4000)
        self.assertTrue(plan["validation"]["valid"])
        self.assertFalse(plan["validation"]["indeterminate"])

        transfer = plan["transfers"][0]

        self.assertEqual(transfer["minutes"], 25)
        self.assertEqual(transfer["buffer_minutes"], 10)
        self.assertEqual(transfer["margin_minutes"], 5)


if __name__ == "__main__":
    unittest.main()