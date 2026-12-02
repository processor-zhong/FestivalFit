import unittest

from festivalfit.contracts import normalize
from festivalfit.planning_helpers import filter_screenings


class FilterScreeningsTests(unittest.TestCase):
    def setUp(self):
        self.films = {
            "F01": {
                "title": "黑球",
                "genre": "剧情",
                "date": "2026-12-05",
                "start": "17:30",
                "end": "19:05",
                "price_cents": 1800,
                "availability": "模拟库存",
            },
            "F09": {
                "title": "午夜放映室",
                "genre": "悬疑",
                "date": "2026-12-05",
                "start": "19:45",
                "end": "21:25",
                "price_cents": 2200,
                "availability": "模拟库存",
            },
        }

    def request(self, **changes):
        values = {"date_start": "2026-12-05"}
        values.update(changes)
        return normalize(values)

    def test_soft_genre_preference_keeps_other_genres(self):
        result = filter_screenings(
            self.request(genres=["悬疑"]),
            self.films,
        )
        self.assertEqual(set(result["candidates"]), {"F01", "F09"})

    def test_hard_genre_restriction(self):
        result = filter_screenings(
            self.request(genres=["悬疑"], genre_mode="only"),
            self.films,
        )
        self.assertEqual(set(result["candidates"]), {"F09"})

    def test_latest_end_filters_late_screening(self):
        result = filter_screenings(
            self.request(latest_end="21:00"),
            self.films,
        )
        self.assertEqual(set(result["candidates"]), {"F01"})

    def test_budget_filters_individually_unaffordable_screening(self):
        result = filter_screenings(
            self.request(budget_cents=2000),
            self.films,
        )
        self.assertEqual(set(result["candidates"]), {"F01"})

    def test_unknown_price_is_not_zero(self):
        films = {
            key: dict(value)
            for key, value in self.films.items()
        }
        films["F01"]["price_cents"] = None

        result = filter_screenings(self.request(), films)

        self.assertIn("F01", result["incomplete"])
        self.assertNotIn("F01", result["candidates"])

    def test_sold_out_is_excluded(self):
        films = {
            key: dict(value)
            for key, value in self.films.items()
        }
        films["F09"]["availability"] = "sold_out"

        result = filter_screenings(self.request(), films)

        self.assertIn("F09", result["excluded"])
        self.assertNotIn("F09", result["candidates"])


if __name__ == "__main__":
    unittest.main()