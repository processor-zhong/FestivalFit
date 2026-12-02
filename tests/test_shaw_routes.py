"""Shaw and multi-departure route boundaries; no external requests."""
from copy import deepcopy
from io import BytesIO
import json
import unittest

from festivalfit.contracts import Context, normalize
from festivalfit.planning import FestivalPlanning
from festivalfit.planning_routes import collect_route_needs
from festivalfit.retrieval import FestivalRetrieval
from festivalfit.retrieval.onemap import OneMapRoutes
from festivalfit.retrieval.shaw import ShawPLQSource, parse_showtimes, verified_adult_price

DAY = "2026-12-05"
LOCATION = {"id": 9, "name": "Shaw Theatres Paya Lebar Quarter", "address": "10 Paya Lebar Road 409057"}
SHOW = {"performanceId": 123, "locationId": 9, "locationVenueBrandCode": "DGTL",
        "formatCode": "DGSD", "displayDate": DAY, "displayTime": "10:00 AM", "duration": 100,
        "primaryTitle": "Sample Movie", "seatingStatus": "AV", "locationVenueName": "PLQ Hall 1"}
MOVIES = [{"movieId": 42, "showTimes": [SHOW]}]
DETAIL = {"id": 123, "locationId": 9, "primaryTitle": "Sample Movie", "movieFormat": "DigitalStandard",
          "locationVenueBrand": "Digital", "type": "GeneralScreening", "duration": 100,
          "actualDateTime": DAY + "T10:00:00"}
TICKET = {"performanceId": 123, "ticketType": "Adult", "pricingTier": "Standard", "salesAmount": 15.5}


class ShawTests(unittest.TestCase):
    def record(self):
        return parse_showtimes(MOVIES, DAY, LOCATION, DAY + "T01:00:00+00:00")["SHAW-123"]

    def test_exact_branch_standard_format_and_date_only(self):
        record = self.record()
        self.assertEqual(record["venue_id"], "shaw-plq")
        self.assertEqual(record["end"], "12:00")
        self.assertIn("系统", record["end_time_basis"])
        for field, value in (("locationId", 1), ("locationVenueBrandCode", "IMAX"),
                             ("formatCode", "DG3D"), ("displayDate", "2026-12-06")):
            movies = deepcopy(MOVIES)
            movies[0]["showTimes"][0][field] = value
            self.assertFalse(parse_showtimes(movies, DAY, LOCATION, DAY + "T00:00:00+00:00"))

    def test_adult_standard_price_matches_performance(self):
        self.assertEqual(verified_adult_price(DETAIL, [TICKET], self.record()), 1550)
        for field, value in (("id", 999), ("locationId", 1), ("actualDateTime", DAY + "T11:00:00"),
                             ("duration", 90), ("primaryTitle", "Another")):
            detail = {**DETAIL, field: value}
            self.assertIsNone(verified_adult_price(detail, [TICKET], self.record()))

    def test_concession_premium_wrong_performance_and_invalid_prices_rejected(self):
        for field, value in (("ticketType", "Student"), ("pricingTier", "Recliner"),
                             ("performanceId", 999), ("salesAmount", True),
                             ("salesAmount", -1), ("salesAmount", 15.501)):
            self.assertIsNone(verified_adult_price(DETAIL, [{**TICKET, field: value}], self.record()))

    def test_multiple_adult_prices_not_arbitrarily_selected(self):
        self.assertIsNone(verified_adult_price(DETAIL, [TICKET, {**TICKET, "salesAmount": 20}], self.record()))

    def test_status_is_explicit_and_unknown_not_available(self):
        for status, expected in (("SO", "sold_out"), ("SF", "selling_fast"), ("unexpected", "unknown")):
            movies = deepcopy(MOVIES)
            movies[0]["showTimes"][0]["seatingStatus"] = status
            record = parse_showtimes(movies, DAY, LOCATION, DAY + "T00:00:00+00:00")["SHAW-123"]
            self.assertEqual(record["availability_code"], expected)

    def test_source_enriches_and_failure_does_not_guess_price(self):
        def fetch(path, params=None):
            if path == "/get_simple_locations":
                return [LOCATION]
            if path == "/get_show_times":
                return MOVIES
            if path.endswith("ticket_types"):
                return [TICKET]
            return DETAIL
        source = ShawPLQSource(fetch=fetch)
        result = source.query([DAY])
        self.assertEqual(result["screenings"]["SHAW-123"]["price_cents"], 1550)
        def broken_price(path, params=None):
            if path.endswith("ticket_types"):
                raise OSError
            return fetch(path, params)
        result = ShawPLQSource(fetch=broken_price).query([DAY])
        self.assertIsNone(result["screenings"]["SHAW-123"]["price_cents"])
        self.assertTrue(result["failures"])


class MultiDepartureTests(unittest.TestCase):
    def test_full_address_uses_explicit_postcode_for_geocoding(self):
        seen = []
        def opener(request):
            seen.append(request.full_url)
            return BytesIO(json.dumps({"results": [{"LATITUDE": "1.3", "LONGITUDE": "103.8"}]}).encode())
        provider = OneMapRoutes(token="test", opener=opener)
        coordinates = provider._coords("filmhouse", {"filmhouse": {
            "address": "6001 Beach Road, #05-00 Golden Mile Tower, Singapore 199589"}})
        self.assertEqual(coordinates, (1.3, 103.8))
        self.assertIn("searchVal=199589", seen[0])

    def test_multiple_departures_preserved_and_no_repeat_lookup_loop(self):
        class Source:
            name = "test-source"
            def query(self, days):
                def film(title, start, end, venue):
                    return {"title": title, "genre": "剧情", "date": DAY, "start": start, "end": end,
                            "venue": venue, "venue_id": venue, "availability_code": "available",
                            "availability": "available", "price_cents": 1000}
                return {"scope": "test live records", "screenings": {
                    "A1": film("Anchor", "13:00", "14:00", "A"),
                    "A2": film("Anchor", "16:00", "17:00", "A"),
                    "B": film("Other", "20:00", "21:00", "B")}}
        class Routes:
            name = "test-provider"
            def lookup(self, *args, **kwargs):
                return 25
        context = Context("test", 1, normalize({"date_start": DAY, "film_count": 2,
                            "required_titles": ["Anchor"]}), {}, None, [])
        retrieval, planning = FestivalRetrieval(sources=[Source()], routes=[Routes()]), FestivalPlanning()
        data = retrieval.retrieve(context)
        first = planning.plan(context, data, progress=lambda _: None)
        self.assertEqual(first["status"], "NEED_INFORMATION")
        self.assertEqual(len(first["needs"]), 2)
        data = retrieval.retrieve(context, previous=data, needs=first["needs"])
        self.assertEqual(len(data["route_history"]), 2)
        second = planning.plan(context, data, progress=lambda _: None)
        self.assertEqual(second["status"], "PLAN_READY")
        self.assertEqual(len(second["plans"]), 2)
        self.assertTrue(all(plan["validation"]["valid"] for plan in second["plans"]))

    def test_failed_departures_also_preserved_without_requery(self):
        # Reuse the focused initial fixture with two distinct departures in one direction.
        request = normalize({"date_start": DAY, "film_count": 2})
        records = {sid: {"date": DAY, "start": start, "end": end, "venue_id": venue}
                   for sid, start, end, venue in [("A1", "13:00", "14:00", "A"),
                     ("A2", "16:00", "17:00", "A"), ("B", "20:00", "21:00", "B")]}
        history = [{"from": "A", "to": "B", "mode": "transit", "status": "no_provider",
                    "depart_at": DAY + "T" + end + ":00+08:00"} for end in ("14:00", "17:00")]
        needs = collect_route_needs(request, [{"screening_ids": ["A1", "B"]},
            {"screening_ids": ["A2", "B"]}], {"screenings": records, "route_history": history})
        self.assertFalse(needs)

    def test_onemap_different_departure_and_direction_not_reused(self):
        seen = []
        def opener(request):
            seen.append(request.full_url)
            return BytesIO(json.dumps({"plan": {"itineraries": [{"duration": 1501}]}}).encode())
        provider = OneMapRoutes(token="test", opener=opener)
        venues = {"A": {"lat": 1.3, "lon": 103.8}, "B": {"lat": 1.31, "lon": 103.81}}
        for a, b, time in [("A", "B", "14:00"), ("A", "B", "14:00"),
                           ("A", "B", "14:10"), ("B", "A", "14:00")]:
            self.assertEqual(provider.lookup(a, b, DAY + "T" + time + ":00+08:00", "transit", venues), 26)
        self.assertEqual(len(seen), 3)

    def test_invalid_durations_fail_closed(self):
        venues = {"A": {"lat": 1.3, "lon": 103.8}, "B": {"lat": 1.31, "lon": 103.81}}
        for seconds in (-1, True, "120", None):
            def opener(_):
                return BytesIO(json.dumps({"plan": {"itineraries": [{"duration": seconds}]}}).encode())
            self.assertIsNone(OneMapRoutes(token="test", opener=opener).lookup(
                "A", "B", DAY + "T14:00:00+08:00", "transit", venues))


if __name__ == "__main__":
    unittest.main()
