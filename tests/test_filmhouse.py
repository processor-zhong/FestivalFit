"""Small hand-built HTML fixtures; unit tests never access the network."""
import json
import unittest

from festivalfit.contracts import Context, RetryableError, normalize
from festivalfit.planning import FestivalPlanning
from festivalfit.retrieval import FestivalRetrieval
from festivalfit.retrieval.filmhouse import (
    FAQ_URL, LIST_URL, FilmhouseSource, parse_booking, parse_listing,
)

CLOCK = "2026-12-02T04:00:00+00:00"
FAQ = "6001 Beach Road, Singapore 199589. We schedule around 10 minutes of trailers."


def film(title, performance, start, duration=100, sold=False):
    anchor = (f'<a class="soldfilm_book_button"><span>Sold Out</span>' if sold else
        f'<a class="film_book_button" href="https://filmhouse.sg/filmhouse-singapore/booknow/{performance}">')
    return f'''<div class="jacro-event">
    <a class="liveeventtitle" href="https://filmhouse.sg/film/{performance}/sample">{title}</a>
    <div class="running-time"><span>{duration}mins</span><span>(PG)</span><span>Drama</span></div>
    <ul class="performance-list-items"><div class="heading">Saturday 5th December</div>
    <li>{anchor}<span class="time">{start}</span></a></li></ul></div>'''


LISTING = film("First Film", "111", "1:00 pm") + film("Second Film", "222", "4:00 pm")


def booking(title="First Film", start="13:00", price=18, seats=True, day="2026-12-05"):
    items = [{"item_name": title, "item_category": "TicketProduct", "item_category2": "Standard",
              "price": price, "performance_date": day, "performance_time": start}]
    return '<script id="gtm_data" type="application/json">' + json.dumps(
        [["event", "view_item", {"items": items}]]) + '</script>' + (
        '<div class="seat-type-ST seat-is-wheelchair-N"><div class="seat-available">A6</div></div>'
        if seats else '<div class="seat-type-ST seat-is-wheelchair-N"><div class="seat-sold">A6</div></div>')


class FilmhouseTests(unittest.TestCase):
    def records(self, days=None, html=LISTING):
        return parse_listing(html, days or ["2026-12-05"], CLOCK)

    def test_listing_keeps_only_requested_date_and_stable_performance_id(self):
        records = self.records()
        self.assertEqual(set(records), {"FH-111", "FH-222"})
        self.assertEqual(records["FH-111"]["start"], "13:00")
        self.assertEqual(records["FH-111"]["genre"], "剧情")
        self.assertIsNone(records["FH-111"]["price_cents"])
        self.assertEqual(records["FH-111"]["availability_code"], "unknown")
        self.assertFalse(self.records(["2026-12-06"]))

    def test_year_not_reused_and_unrecognized_structure_is_failure(self):
        self.assertFalse(self.records(["2037-12-05"]))
        with self.assertRaises(ValueError):
            self.records(html="<html>No recognized film list</html>")

    def test_explicit_sold_out_preserved_without_booking_url(self):
        records = self.records(html=film("Sold Film", "333", "8:00 pm", sold=True))
        record = next(iter(records.values()))
        self.assertEqual(record["availability_code"], "sold_out")
        self.assertIsNone(record["booking_url"])

    def test_matching_price_and_actual_ordinary_seat_required(self):
        record = self.records()["FH-111"]
        result = parse_booking(booking(), record)
        self.assertEqual(result["price_cents"], 1800)
        self.assertEqual(result["availability_code"], "available")

    def test_wrong_date_time_or_title_never_used(self):
        record = self.records()["FH-111"]
        for html in (booking(title="Other Film"), booking(start="14:00"), booking(day="2027-12-05")):
            result = parse_booking(html, record)
            self.assertNotIn("price_cents", result)
            self.assertNotIn("availability_code", result)

    def test_missing_seats_not_inferred_available_or_sold_out(self):
        result = parse_booking(booking(seats=False), self.records()["FH-111"])
        self.assertEqual(result["price_cents"], 1800)
        self.assertNotIn("availability_code", result)

    def test_invalid_price_not_rounded_or_coerced(self):
        record = self.records()["FH-111"]
        for price in (True, -1, 18.001, "not money"):
            self.assertNotIn("price_cents", parse_booking(booking(price=price), record))

    def source(self, faq=FAQ, fail_booking=False):
        def fetch(url):
            if url == LIST_URL:
                return LISTING
            if url == FAQ_URL:
                return faq
            if fail_booking:
                raise OSError("unavailable")
            if "perfcode=111&" in url:
                return booking()
            return booking(title="Second Film", start="16:00")
        return FilmhouseSource(fetch=fetch, clock=lambda: CLOCK)

    def test_source_and_existing_planner_produce_verified_plan(self):
        context = Context("live-test", 1, normalize({"date_start": "2026-12-05", "film_count": 2,
                          "budget_cents": 4000}), {}, None, [])
        data = FestivalRetrieval(sources=[self.source()], routes=[]).retrieve(context)
        self.assertEqual(data["screenings"]["FH-111"]["end"], "14:50")
        self.assertEqual(data["screenings"]["FH-111"]["duration_min"], 110)
        result = FestivalPlanning().plan(context, data, progress=lambda _: None)
        self.assertEqual(result["status"], "PLAN_READY")
        self.assertEqual(result["plans"][0]["total_price_cents"], 3600)
        self.assertTrue(result["plans"][0]["validation"]["valid"])

    def test_booking_failure_remains_unknown_without_fixture_fallback(self):
        result = self.source(fail_booking=True).query(["2026-12-05"])
        self.assertTrue(result["failures"])
        self.assertEqual(set(result["screenings"]), {"FH-111", "FH-222"})
        self.assertIsNone(result["screenings"]["FH-111"]["price_cents"])
        self.assertEqual(result["screenings"]["FH-111"]["availability_code"], "unknown")

    def test_unconfirmed_trailers_do_not_produce_verified_candidates(self):
        result = self.source(faq="Unknown timing policy").query(["2026-12-05"])
        self.assertIsNone(result["screenings"]["FH-111"]["price_cents"])
        self.assertTrue(result["failures"])

    def test_source_failure_is_reported(self):
        def failed(_):
            raise OSError("unavailable")
        with self.assertRaises(RetryableError):
            FilmhouseSource(fetch=failed).query(["2026-12-05"])

    def test_booking_limit_preserves_unqueried_records_as_unknown(self):
        source = self.source()
        source.max_bookings = 1
        records = source.query(["2026-12-05"])["screenings"]
        self.assertEqual(records["FH-111"]["price_cents"], 1800)
        self.assertIsNone(records["FH-222"]["price_cents"])


if __name__ == "__main__":
    unittest.main()
