import unittest

from festivalfit.planning_routes import collect_route_needs


class RouteNeedsTests(unittest.TestCase):
    def setUp(self):
        self.request = {"transport": "transit"}

        self.combinations = [
            {"screening_ids": ["F01", "F09"]}
        ]

        self.data = {
            "screenings": {
                "F01": {
                    "date": "2026-12-05",
                    "start": "17:30",
                    "end": "19:05",
                    "venue_id": "A",
                },
                "F09": {
                    "date": "2026-12-05",
                    "start": "19:45",
                    "end": "21:25",
                    "venue_id": "B",
                },
            },
            "routes": {},
            "route_details": {},
        }

    def test_missing_route_requests_correct_direction_and_time(self):
        needs = collect_route_needs(
            self.request, self.combinations, self.data
        )

        self.assertEqual(needs, [{
            "kind": "route",
            "from": "A",
            "to": "B",
            "depart_at": "2026-12-05T19:05:00+08:00",
            "mode": "transit",
        }])

    def test_available_route_does_not_request_again(self):
        self.data["routes"]["A:B"] = 25
        self.data["route_details"]["A:B"] = {
            "status": "ok",
            "depart_at": "2026-12-05T19:05:00+08:00",
            "source": "test-provider",
            "minutes": 25,
        }

        needs = collect_route_needs(
            self.request, self.combinations, self.data
        )

        self.assertEqual(needs, [])

    def test_failed_lookup_does_not_request_again(self):
        self.data["route_details"]["A:B"] = {
            "status": "not_found",
            "depart_at": "2026-12-05T19:05:00+08:00",
        }

        needs = collect_route_needs(
            self.request, self.combinations, self.data
        )

        self.assertEqual(needs, [])

    def test_same_venue_needs_no_route(self):
        self.data["screenings"]["F09"]["venue_id"] = "A"

        needs = collect_route_needs(
            self.request, self.combinations, self.data
        )

        self.assertEqual(needs, [])

    def test_duplicate_combinations_do_not_duplicate_requests(self):
        needs = collect_route_needs(
            self.request,
            self.combinations + self.combinations,
            self.data,
        )

        self.assertEqual(len(needs), 1)

    def test_wrong_departure_time_requires_new_lookup(self):
        self.data["routes"]["A:B"] = 25
        self.data["route_details"]["A:B"] = {
            "status": "ok",
            "depart_at": "2026-12-05T10:00:00+08:00",
            "source": "test-provider",
        }

        needs = collect_route_needs(
            self.request, self.combinations, self.data
        )

        self.assertEqual(len(needs), 1)
        self.assertEqual(
            needs[0]["depart_at"],
            "2026-12-05T19:05:00+08:00",
        )


if __name__ == "__main__":
    unittest.main()