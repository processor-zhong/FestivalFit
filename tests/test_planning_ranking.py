import unittest

from festivalfit.planning_helpers import rank_combinations


class RankingTests(unittest.TestCase):
    def setUp(self):
        self.screenings = {
            "F01": {"genre": "剧情"},
            "F09": {"genre": "悬疑"},
            "F11": {"genre": "剧情"},
            "F12": {"genre": "悬疑"},
        }

    def test_genre_preference_before_price(self):
        plans = [
            {
                "screening_ids": ["F01", "F11"],
                "total_price_cents": 3000,
            },
            {
                "screening_ids": ["F01", "F09"],
                "total_price_cents": 4000,
            },
        ]

        result = rank_combinations(
            {"genres": ["悬疑"]},
            plans,
            self.screenings,
        )

        self.assertEqual(
            result[0]["screening_ids"],
            ["F01", "F09"],
        )

    def test_preserving_old_plan_before_genre_preference(self):
        plans = [
            {
                "screening_ids": ["F09", "F12"],
                "total_price_cents": 3000,
            },
            {
                "screening_ids": ["F01", "F11"],
                "total_price_cents": 3500,
            },
        ]

        result = rank_combinations(
            {"genres": ["悬疑"]},
            plans,
            self.screenings,
            previous_plan={"screening_ids": ["F01", "F09"]},
        )

        # 两个方案都替换一场，因此再比较类型偏好。
        self.assertEqual(
            result[0]["screening_ids"],
            ["F09", "F12"],
        )

        result = rank_combinations(
            {"genres": ["悬疑"]},
            plans,
            self.screenings,
            previous_plan={"screening_ids": ["F01", "F11"]},
        )

        # 保留两场优先于类型偏好。
        self.assertEqual(
            result[0]["screening_ids"],
            ["F01", "F11"],
        )

    def test_lower_price_breaks_preference_tie(self):
        plans = [
            {
                "screening_ids": ["F01", "F09"],
                "total_price_cents": 4000,
            },
            {
                "screening_ids": ["F01", "F12"],
                "total_price_cents": 3200,
            },
        ]

        result = rank_combinations(
            {"genres": ["悬疑"]},
            plans,
            self.screenings,
        )

        self.assertEqual(
            result[0]["screening_ids"],
            ["F01", "F12"],
        )


if __name__ == "__main__":
    unittest.main()