"""Offline fixture source and route table (synthetic data, owner: Member B).

The fixture keeps the exact films, times, venues and prices of
``festivalfit/demo.py`` (F01, F07, F09, F11, F12) so the team's demo planner,
tests and web page behave the same, and adds records for sold-out screenings,
an unknown route (C -> B), a second date-independent venue and a similar title.
"""
from __future__ import annotations

import json
from copy import deepcopy
from pathlib import Path
from typing import Optional

from .agent import AVAILABILITY_TEXT

FIXTURE_PATH = Path(__file__).with_name("fixture.json")


def _load(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _duration(start: str, end: str) -> int:
    (h1, m1), (h2, m2) = (map(int, start.split(":")), map(int, end.split(":")))
    return (h2 * 60 + m2) - (h1 * 60 + m1)


class FixtureSource:
    """Applies the fixture template to any requested date."""

    name = "offline-fixture"

    def __init__(self, path: Path = FIXTURE_PATH):
        self.data = _load(path)
        self.overrides: dict[str, str] = {}   # screening_id -> availability_code (demo control)

    def set_availability(self, screening_id: str, code: str) -> None:
        """Demo control: simulate a sell-out (or re-opening) before the next refresh.
        Only the demo/test code calls this; it is not reachable from user text."""
        if code not in AVAILABILITY_TEXT:
            raise ValueError(f"unknown availability code {code!r}")
        self.overrides[screening_id] = code

    def query(self, days: list[str]) -> dict:
        """Same template for every date. The first date keeps the demo IDs (F01 ...);
        later dates get a suffix (F01-D2 ...) so IDs stay unique across a range."""
        venues = self.data["venues"]
        screenings = {}
        for index, day in enumerate(days):
            suffix = "" if index == 0 else f"-D{index + 1}"
            for film in self.data["films"]:
                v = venues[film["venue_id"]]
                sid = film["id"] + suffix
                code = self.overrides.get(sid, film["availability_code"])
                screenings[sid] = {
                    "title": film["title"], "genre": film["genre"], "genres": [film["genre"]],
                    "date": day, "start": film["start"], "end": film["end"],
                    "duration_minutes": _duration(film["start"], film["end"]),
                    "venue": v["name"], "venue_id": film["venue_id"], "address": v["address"],
                    "price_cents": film["price_cents"], "poster_url": None, "source_url": None,
                    "availability_code": code,
                    "availability": AVAILABILITY_TEXT[code] + "（离线样例）",
                    "source": self.name,
                }
        return {"screenings": screenings, "venues": deepcopy(venues),
                "scope": "固定离线样例（合成数据）", "failures": []}


class FixtureRoutes:
    """Directed minutes between fixture venues. Missing pairs stay unknown (``None``)."""

    name = "offline-fixture-routes"

    def __init__(self, path: Path = FIXTURE_PATH):
        self.table = {(r["from"], r["to"]): r["minutes"] for r in _load(path)["routes"]}

    def lookup(self, from_venue: str, to_venue: str, depart_at: Optional[str], mode: str,
               venues: Optional[dict] = None) -> Optional[int]:
        return self.table.get((from_venue, to_venue))
