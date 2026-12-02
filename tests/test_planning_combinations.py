import unittest

from festivalfit.contracts import normalize
from festivalfit.planning_helpers import build_combinations


class CombinationTests(unittest.TestCase):
    def setUp(self):
        self.films = {
            "F01": {
                "title": "黑球",
                "date": "2026-12-05",
                "start": "17:30",
                "price_cents": 1800,
            },
            "F09": {
                "title": "午夜放映室",
                "date": "2026-12-05",
                "start": "19:45",
                "price_cents": 2200,
            },
            "F11": {
                "title": "雨后的城市",
                "date": "2026-12-05",
                "start": "19:30",
                "price_cents": 1200,
            },
        }

    def request(self, **changes):
        values = {
            "date_start": "2026-12-05",
            "film_count": 2,
            "required_titles": ["黑球"],
        }
        values.update(changes)
        return normalize(values)

    def test_total_budget_and_required_title(self):
        results = build_combinations(
            self.request(budget_cents=3000),
            self.films,
        )

        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]["screening_ids"], ["F01", "F11"])
        self.assertEqual(results[0]["total_price_cents"], 3000)

    def test_keep_first_and_replace_second(self):
        results = build_combinations(
            self.request(),
            self.films,
            feedback={
                "keep_ids": ["F01"],
                "replace_ids": ["F09"],
            },
        )

        self.assertEqual(
            [item["screening_ids"] for item in results],
            [["F01", "F11"]],
        )

    def test_rejected_plan_is_not_returned(self):
        results = build_combinations(
            self.request(),
            self.films,
            rejected_plans=[["F01", "F09"]],
        )

        self.assertEqual(
            [item["screening_ids"] for item in results],
            [["F01", "F11"]],
        )

    def test_missing_required_title_returns_no_combination(self):
        results = build_combinations(
            self.request(required_titles=["不存在的电影"]),
            self.films,
        )

        self.assertEqual(results, [])

    def test_count_is_exact(self):
        results = build_combinations(
            self.request(film_count=3),
            self.films,
        )

        self.assertEqual(len(results), 1)
        self.assertEqual(len(results[0]["screening_ids"]), 3)


if __name__ == "__main__":
    unittest.main()