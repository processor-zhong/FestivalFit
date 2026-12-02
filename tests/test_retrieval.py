"""Tests for Member B's Retrieval Agent (standard library unittest, no network)."""
import json
import os
import tempfile
import unittest
import urllib.error
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace

from festivalfit.contracts import FIELDS, RetryableError
from festivalfit.demo import DemoPlanning
from festivalfit.orchestrator import Orchestrator, TERMINAL
from festivalfit.retrieval import FestivalRetrieval
from festivalfit.retrieval.agent import check_record, next_version, normalise_title, route_key
from festivalfit.retrieval.fixture import FixtureRoutes, FixtureSource
from festivalfit.retrieval.onemap import OneMapRoutes
from festivalfit.storage import Store

FIXED_CLOCK = lambda: "2026-12-01T10:00:00+00:00"


def make_request(**changes):
    request = {
        "date_start": "2026-12-05", "date_end": "2026-12-05", "earliest_start": "17:00",
        "latest_end": "22:00", "budget_cents": 4000, "film_count": 2, "genres": [],
        "genre_mode": "prefer", "transport": "transit", "buffer_minutes": 10,
        "required_titles": ["黑球"], "excluded_titles": [], "excluded_genres": [], "notes": "",
    }
    request.update(changes)
    assert set(request) == set(FIELDS), "test request must use the shared contract fields"
    return request


def ctx(**changes):
    return SimpleNamespace(request=make_request(**changes))


def agent(**kwargs):
    return FestivalRetrieval(clock=FIXED_CLOCK, **kwargs)


class FirstSearch(unittest.TestCase):
    def test_snapshot_shape_matches_contract(self):
        snap = agent().retrieve(ctx(), previous=None, needs=None)
        self.assertEqual(snap["version"], "ret-1")
        self.assertIsInstance(snap["screenings"], dict)
        self.assertEqual(snap["routes"], {})
        self.assertTrue(snap["coverage"]["complete"])
        self.assertIn("合成数据", snap["scope"])
        for sid, rec in snap["screenings"].items():
            self.assertEqual(check_record(sid, rec), [], sid)
            for field in ("title", "genre", "date", "start", "end", "venue", "address",
                          "price_cents", "poster_url", "source_url", "availability"):
                self.assertIn(field, rec)

    def test_demo_ids_are_kept_for_the_team_planner(self):
        snap = agent().retrieve(ctx(), previous=None, needs=None)
        for sid in ("F01", "F07", "F09", "F11", "F12"):
            self.assertIn(sid, snap["screenings"])
        f01 = snap["screenings"]["F01"]
        self.assertEqual((f01["title"], f01["start"], f01["end"], f01["price_cents"], f01["venue_id"]),
                         ("黑球", "17:30", "19:05", 1800, "A"))

    def test_only_safe_filters_are_applied(self):
        snap = agent().retrieve(ctx(latest_end="22:00"), previous=None, needs=None)
        reasons = {e["screening_id"]: e["reason"] for e in snap["filters"]["excluded"]}
        self.assertEqual(reasons["F13"], "ENDS_AFTER_WINDOW")        # ends 23:35
        self.assertEqual(reasons["F02"], "STARTS_BEFORE_WINDOW")     # starts 13:00
        self.assertIn("F08", snap["screenings"])                     # sold out is kept, only marked
        self.assertEqual(snap["screenings"]["F08"]["availability_code"], "sold_out")

    def test_exclusions_and_genre_only(self):
        snap = agent().retrieve(ctx(excluded_titles=["《失物招领》"], excluded_genres=["纪录片"]),
                                previous=None, needs=None)
        self.assertNotIn("F12", snap["screenings"])
        self.assertNotIn("F10", snap["screenings"])
        only = agent().retrieve(ctx(genres=["悬疑"], genre_mode="only", required_titles=[]),
                                previous=None, needs=None)
        self.assertEqual({r["genre"] for r in only["screenings"].values()}, {"悬疑"})

    def test_single_ticket_over_budget_is_dropped_but_not_combinations(self):
        snap = agent().retrieve(ctx(budget_cents=2000), previous=None, needs=None)
        self.assertNotIn("F07", snap["screenings"])                  # 2200 > 2000
        self.assertIn("F01", snap["screenings"])                     # 1800 alone fits

    def test_required_title_warnings(self):
        snap = agent().retrieve(ctx(latest_end="23:00"), previous=None, needs=None)
        codes = {w["code"]: w for w in snap["warnings"]}
        self.assertIn("REQUIRED_TITLE_SIMILAR_TITLES", codes)         # 黑球 vs 黑球（导演剪辑版）
        missing = agent().retrieve(ctx(required_titles=["不存在的电影"]), previous=None, needs=None)
        self.assertEqual(missing["warnings"][0]["code"], "REQUIRED_TITLE_NOT_FOUND")

    def test_multi_day_range_has_unique_ids_and_truncation(self):
        snap = agent().retrieve(ctx(date_end="2026-12-06"), previous=None, needs=None)
        self.assertEqual(snap["screenings"]["F01-D2"]["date"], "2026-12-06")
        long = agent(max_days=2).retrieve(ctx(date_end="2026-12-08"), previous=None, needs=None)
        self.assertFalse(long["coverage"]["complete"])
        self.assertIn("覆盖不完整", long["scope"])

    def test_source_failure(self):
        class Down:
            name = "down"
            def query(self, days):
                raise RetryableError("timeout")
        with self.assertRaises(RetryableError):
            agent(sources=[Down()]).retrieve(ctx(), previous=None, needs=None)
        snap = agent(sources=[FixtureSource(), Down()]).retrieve(ctx(), previous=None, needs=None)
        self.assertFalse(snap["coverage"]["complete"])
        self.assertIn("SOURCE_FAILED", [w["code"] for w in snap["warnings"]])

    def test_invalid_records_are_dropped_with_warning(self):
        class Bad:
            name = "bad"
            def query(self, days):
                return {"screenings": {"X1": {"title": "坏数据", "date": days[0], "start": "20:00",
                                              "end": "19:00", "venue": "V", "venue_id": "V",
                                              "availability": "?", "availability_code": "available",
                                              "price_cents": -1}}}
        snap = agent(sources=[Bad()], routes=[]).retrieve(ctx(required_titles=[]), previous=None, needs=None)
        self.assertEqual(snap["screenings"], {})
        self.assertEqual(snap["warnings"][0]["code"], "INVALID_RECORD_DROPPED")


class FollowUpNeeds(unittest.TestCase):
    def setUp(self):
        self.agent = agent()
        self.first = self.agent.retrieve(ctx(), previous=None, needs=None)

    def need(self, src, dst):
        return {"kind": "route", "from": src, "to": dst,
                "depart_at": "2026-12-05T19:05:00+08:00", "mode": "transit"}

    def test_route_is_merged_with_new_version(self):
        snap = self.agent.retrieve(ctx(), previous=self.first, needs=[self.need("A", "B")])
        self.assertEqual(snap["version"], "ret-2")
        self.assertEqual(snap["routes"], {"A:B": 25})
        self.assertEqual(snap["screenings"], self.first["screenings"])     # earlier data kept
        self.assertEqual(self.first["routes"], {})                          # previous not mutated

    def test_transfer_margins_from_handbook(self):
        snap = self.agent.retrieve(ctx(), previous=self.first, needs=[self.need("A", "B")])
        s, travel, buffer = snap["screenings"], snap["routes"]["A:B"], 10
        def gap(a, b):
            h1, m1 = map(int, s[a]["end"].split(":")); h2, m2 = map(int, s[b]["start"].split(":"))
            return (h2 * 60 + m2) - (h1 * 60 + m1)
        self.assertEqual(gap("F01", "F07") - travel - buffer, -20)
        self.assertEqual(gap("F01", "F09") - travel - buffer, 5)

    def test_not_found_is_not_an_error_and_not_guessed(self):
        snap = self.agent.retrieve(ctx(), previous=self.first, needs=[self.need("C", "B")])
        self.assertNotIn("C:B", snap["routes"])
        self.assertEqual(snap["route_details"]["C:B"]["status"], "not_found")

    def test_provider_error_falls_back_then_reports(self):
        class Broken:
            name = "broken"
            def lookup(self, *a, **k):
                raise RetryableError("503")
        a = agent(routes=[Broken(), FixtureRoutes()])
        snap = a.retrieve(ctx(), previous=self.first, needs=[self.need("A", "B")])
        self.assertEqual(snap["routes"]["A:B"], 25)
        only_broken = agent(routes=[Broken()]).retrieve(ctx(), previous=self.first, needs=[self.need("A", "B")])
        self.assertEqual(only_broken["route_details"]["A:B"]["status"], "error")

    def test_same_venue_and_other_modes(self):
        snap = self.agent.retrieve(ctx(), previous=self.first,
                                   needs=[self.need("A", "A"), {**self.need("A", "B"), "mode": "taxi"}])
        self.assertEqual(snap["routes"]["A:A"], 0)
        self.assertEqual(route_key("A", "B", "taxi"), "A:B@taxi")
        self.assertIn("A:B@taxi", snap["routes"])

    def test_refresh_detects_sell_out(self):
        source = FixtureSource()
        a = agent(sources=[source])
        first = a.retrieve(ctx(), previous=None, needs=None)
        source.set_availability("F09", "sold_out")
        snap = a.retrieve(ctx(), previous=first, needs=[{"kind": "refresh", "screening_ids": ["F09", "ZZ"]}])
        self.assertEqual(snap["screenings"]["F09"]["availability_code"], "sold_out")
        self.assertEqual(snap["needs_log"][-1]["changed_screening_ids"], ["F09"])
        self.assertEqual(snap["needs_log"][-1]["unknown_screening_ids"], ["ZZ"])

    def test_unknown_need_kind(self):
        snap = self.agent.retrieve(ctx(), previous=self.first, needs=[{"kind": "weather"}])
        self.assertEqual(snap["needs_log"][-1]["status"], "unsupported")


class Helpers(unittest.TestCase):
    def test_helpers(self):
        self.assertEqual(normalise_title("《黑 球》"), normalise_title("黑球"))
        self.assertEqual(next_version(None), "ret-1")
        self.assertEqual(next_version("ret-9"), "ret-10")


class OneMapOffline(unittest.TestCase):
    """OneMap is exercised with a fake opener; nothing goes to the network."""

    VENUES = {"A": {"lat": 1.30, "lon": 103.83}, "B": {"lat": 1.28, "lon": 103.85}}

    def fake(self, responses, seen):
        def opener(req):
            seen.append(req.full_url)
            item = responses.pop(0)
            if isinstance(item, Exception):
                raise item
            return BytesIO(json.dumps(item).encode())
        return opener

    def test_unconfigured_returns_none(self):
        env = {k: os.environ.pop(k) for k in ("ONEMAP_TOKEN", "ONEMAP_EMAIL", "ONEMAP_PASSWORD") if k in os.environ}
        try:
            self.assertIsNone(OneMapRoutes().lookup("A", "B", None, "transit", venues=self.VENUES))
        finally:
            os.environ.update(env)

    def test_transit_minutes_and_cache(self):
        seen = []
        om = OneMapRoutes(token="t", opener=self.fake([
            {"plan": {"itineraries": [{"duration": 1490}]}},
            {"plan": {"itineraries": [{"duration": 1801}]}},
        ], seen))
        self.assertEqual(om.lookup("A", "B", "2026-12-05T19:05:00+08:00", "transit", venues=self.VENUES), 25)
        self.assertEqual(om.lookup("A", "B", "2026-12-05T19:05:00+08:00", "transit", venues=self.VENUES), 25)
        self.assertEqual(om.lookup("A", "B", "2026-12-05T19:20:00+08:00", "transit", venues=self.VENUES), 31)
        self.assertEqual(len(seen), 2)
        self.assertIn("routeType=pt", seen[0])

    def test_http_error_is_retryable(self):
        err = urllib.error.HTTPError("u", 503, "busy", {}, None)
        om = OneMapRoutes(token="t", opener=self.fake([err], []))
        with self.assertRaises(RetryableError):
            om.lookup("A", "B", None, "walk", venues=self.VENUES)

    def test_no_route_returns_none(self):
        om = OneMapRoutes(token="t", opener=self.fake([{"plan": {"itineraries": []}}], []))
        self.assertIsNone(om.lookup("A", "B", None, "transit", venues=self.VENUES))


class EndToEndWithTeamOrchestrator(unittest.TestCase):
    """Real Retrieval Agent + the team's Orchestrator and DemoPlanning (same flow as test_orchestrator)."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        store = Store(Path(temp.name) / "runs.sqlite3")
        self.addCleanup(store.db.close)
        self.app = Orchestrator(store, agent(), DemoPlanning(), mode="retrieval")
        self.sid = self.app.create()["id"]

    def wait(self, run):
        with self.app.changed:
            current = lambda: self.app._run(self.app._session(self.sid), run["id"])
            if not self.app.changed.wait_for(lambda: current()["state"] in TERMINAL, timeout=5):
                self.fail(current())
            return self.app.snapshot(self.sid)["runs"][run["version"] - 1]

    def test_route_need_round_trip_produces_plans(self):
        run = self.wait(self.app.submit(self.sid, {"date_start": "2026-12-05"}))
        self.assertEqual(run["state"], "COMPLETED", run["events"])
        self.assertEqual(run["plans"][0]["screening_ids"], ["F01", "F09"])
        self.assertEqual(len(run["plans"]), 3)


if __name__ == "__main__":
    unittest.main()
