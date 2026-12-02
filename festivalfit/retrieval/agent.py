"""Retrieval Agent for FestivalFit (owner: Member B).

Implements the retrieval side of the team contract (``festivalfit/contracts.py``)::

    retrieve(context, *, previous, needs) -> snapshot dict

* First call (``previous is None``): search screenings for every date in the
  request's date range, normalise them into the shared snapshot format, apply
  only *safe* pre-filters (ones that can never remove a feasible option) and
  report coverage, filters and warnings.
* Follow-up call (``needs`` from the planner): resolve each need -- usually a
  directed route between two venues at a departure time -- and return the FULL
  merged snapshot with a new ``version``. Valid earlier data is kept.

The module uses only the Python standard library, like the rest of the repo.
Screening sources and route providers are pluggable; the default configuration
is the offline fixture, which reproduces the team's demo data exactly.
"""
from __future__ import annotations

import re
from datetime import date, datetime, time, timedelta, timezone
from typing import Callable, Iterable, Optional

from ..contracts import InputError, RetryableError

SCHEMA = "retrieval-1"
MAX_DAYS = 7
SGT = timezone(timedelta(hours=8))

AVAILABILITY_TEXT = {           # code -> text shown by the web page
    "available": "有座",
    "selling_fast": "快满",
    "sold_out": "售罄",
    "unknown": "库存未确认",
}
DEFAULT_MODE = "transit"        # used when the request says "auto" (to be confirmed by the team)


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------
def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _minutes(hhmm: str) -> int:
    t = time.fromisoformat(hhmm)
    return t.hour * 60 + t.minute


def normalise_title(title: str) -> str:
    """Case-folded title without brackets, punctuation or spaces (for matching only)."""
    t = title.casefold()
    t = re.sub(r"[《》〈〉「」『』\"'“”‘’]", "", t)
    return re.sub(r"[\s\-_:：·,，.。!！?？]+", "", t)


def date_range(request: dict) -> list[str]:
    start = date.fromisoformat(request["date_start"])
    end = date.fromisoformat(request.get("date_end") or request["date_start"])
    days = (end - start).days + 1
    return [(start + timedelta(days=i)).isoformat() for i in range(days)]


def route_key(from_id: str, to_id: str, mode: str) -> str:
    """Key in ``snapshot["routes"]``. The default mode uses the team's demo form "A:B"."""
    return f"{from_id}:{to_id}" if mode in (DEFAULT_MODE, "auto") else f"{from_id}:{to_id}@{mode}"


def next_version(previous: Optional[str]) -> str:
    m = re.fullmatch(r"ret-(\d+)", previous or "")
    return f"ret-{int(m.group(1)) + 1}" if m else "ret-1"


REQUIRED_RECORD_FIELDS = ("title", "date", "start", "end", "venue", "venue_id", "availability", "availability_code")


def check_record(sid: str, rec: dict) -> list[str]:
    """Return problems with one normalised screening record (empty list = OK)."""
    problems = [f"{sid}: missing {f}" for f in REQUIRED_RECORD_FIELDS if rec.get(f) in (None, "")]
    try:
        date.fromisoformat(rec["date"])
        if _minutes(rec["end"]) <= _minutes(rec["start"]) and not rec.get("ends_next_day"):
            problems.append(f"{sid}: end is not after start")
    except (KeyError, TypeError, ValueError):
        problems.append(f"{sid}: invalid date or time")
    price = rec.get("price_cents")
    if price is not None and (type(price) is not int or price < 0):
        problems.append(f"{sid}: price_cents must be a non-negative integer or null")
    if rec.get("availability_code") not in AVAILABILITY_TEXT:
        problems.append(f"{sid}: unknown availability_code {rec.get('availability_code')!r}")
    for key in ("poster_url", "source_url"):
        url = rec.get(key)
        if url is not None and not re.match(r"^https?://", url):
            problems.append(f"{sid}: {key} must be an absolute http(s) URL or null")
    return problems


# ---------------------------------------------------------------------------
# The agent
# ---------------------------------------------------------------------------
class FestivalRetrieval:
    """Retrieval adapter passed to ``Orchestrator(store, retrieval, planning, ...)``.

    Parameters
    ----------
    sources:
        Objects with ``name`` and ``query(days: list[str]) -> dict`` returning
        ``{"screenings": {id: record}, "venues": {venue_id: {...}}, "scope": str,
        "failures": [{"date": ..., "error": ...}]}``. Raise ``RetryableError`` if
        the whole source is unavailable.
        Defaults to the offline fixture.
    routes:
        Objects with ``name`` and ``lookup(from_venue, to_venue, depart_at, mode)``
        returning minutes (int), ``None`` when no route exists in that source, or
        raising ``RetryableError`` on a temporary failure. Tried in order.
    max_days:
        Longest date range searched in one call (longer ranges are cut and the
        snapshot is marked incomplete).
    """

    def __init__(self, sources: Optional[list] = None, routes: Optional[list] = None, *,
                 max_days: int = MAX_DAYS, clock: Callable[[], str] = _now):
        if sources is None or routes is None:
            from .fixture import FixtureRoutes, FixtureSource
            fixture = FixtureSource()
            sources = [fixture] if sources is None else sources
            routes = [FixtureRoutes()] if routes is None else routes
        self.sources, self.route_providers = list(sources), list(routes)
        self.max_days, self.clock = max_days, clock

    # -- contract entry point ------------------------------------------------
    def retrieve(self, context, *, previous: Optional[dict] = None, needs: Optional[list] = None) -> dict:
        request = context.request
        if previous is None:
            return self._initial(request)
        snapshot = {**previous, "routes": dict(previous.get("routes", {})),
                    "route_history": [dict(r) for r in previous.get("route_history", [])],
                    "route_details": dict(previous.get("route_details", {})),
                    "screenings": dict(previous.get("screenings", {})),
                    "warnings": list(previous.get("warnings", [])),
                    "needs_log": list(previous.get("needs_log", []))}
        for need in needs or []:
            snapshot["needs_log"].append(self._resolve_need(snapshot, request, need))
        snapshot["version"] = next_version(previous.get("version"))
        snapshot["queried_at"] = self.clock()
        return snapshot

    # -- first call ----------------------------------------------------------
    def _initial(self, request: dict) -> dict:
        days = date_range(request)
        truncated_days = days[self.max_days:]
        days = days[:self.max_days]
        screenings, venues, scopes, warnings, failures = {}, {}, [], [], []
        for source in self.sources:
            try:
                result = source.query(days)
            except RetryableError as exc:
                failures.append({"source": source.name, "dates": days, "error": str(exc)})
                continue
            failures += [{"source": source.name, **f} for f in result.get("failures", [])]
            venues.update(result.get("venues", {}))
            if result.get("scope"):
                scopes.append(result["scope"])
            for sid, rec in result.get("screenings", {}).items():
                problems = check_record(sid, rec)
                if problems:
                    warnings.append({"code": "INVALID_RECORD_DROPPED", "screening_id": sid,
                                     "detail": "; ".join(problems)})
                    continue
                if sid in screenings and screenings[sid] != rec:
                    warnings.append({"code": "DUPLICATE_ID_CONFLICT", "screening_id": sid})
                    continue
                screenings[sid] = rec
        if failures and not screenings:
            raise RetryableError("All screening sources failed: " + "; ".join(f["error"] for f in failures))

        kept, excluded = self._prefilter(screenings, request)
        warnings += self._title_warnings(kept, screenings, request)
        complete = not failures and not truncated_days
        if truncated_days:
            warnings.append({"code": "DATE_RANGE_TRUNCATED", "dates_not_searched": truncated_days})
        for f in failures:
            warnings.append({"code": "SOURCE_FAILED", **f})
        queried_at = self.clock()
        scope = "；".join(dict.fromkeys(scopes)) or "无可用来源"
        if not complete:
            scope += "（覆盖不完整）"
        return {
            "schema": SCHEMA,
            "version": "ret-1",
            "screenings": kept,
            "routes": {},
            "route_details": {},
            "venues": venues,
            "scope": scope,
            "queried_at": queried_at,
            "coverage": {"dates": days, "sources": [s.name for s in self.sources],
                         "complete": complete, "screenings_found": len(screenings),
                         "screenings_kept": len(kept)},
            "filters": {"applied": ["date_range", "whole_film_in_time_window", "excluded_titles",
                                    "excluded_genres_when_known", "only_genres_when_known",
                                    "single_ticket_over_budget_when_price_known"],
                        "not_applied": ["genre_preference", "sold_out (kept and marked)",
                                        "film_count", "transfers"],
                        "excluded": excluded},
            "warnings": warnings,
            "needs_log": [],
        }

    @staticmethod
    def _prefilter(screenings: dict, request: dict) -> tuple[dict, list]:
        """Drop only records that no valid plan could ever contain."""
        early = _minutes(request["earliest_start"]) if request.get("earliest_start") else None
        late = _minutes(request["latest_end"]) if request.get("latest_end") else None
        excluded_titles = {normalise_title(t) for t in request.get("excluded_titles", [])}
        excluded_genres = set(request.get("excluded_genres", []))
        only = set(request.get("genres", [])) if request.get("genre_mode") == "only" else set()
        budget = request.get("budget_cents")
        kept, excluded = {}, []
        for sid, rec in sorted(screenings.items(), key=lambda kv: (kv[1]["date"], kv[1]["start"], kv[0])):
            genres = set(rec.get("genres") or ([rec["genre"]] if rec.get("genre") else []))
            reason = None
            if early is not None and _minutes(rec["start"]) < early:
                reason = "STARTS_BEFORE_WINDOW"
            elif late is not None and (rec.get("ends_next_day") or _minutes(rec["end"]) > late):
                reason = "ENDS_AFTER_WINDOW"
            elif normalise_title(rec["title"]) in excluded_titles:
                reason = "EXCLUDED_TITLE"
            elif genres & excluded_genres:
                reason = "EXCLUDED_GENRE"
            elif only and genres and not genres & only:
                reason = "GENRE_NOT_ALLOWED"
            elif budget is not None and rec.get("price_cents") is not None and rec["price_cents"] > budget:
                reason = "SINGLE_TICKET_OVER_BUDGET"
            if reason:
                excluded.append({"screening_id": sid, "reason": reason})
            else:
                kept[sid] = rec
        return kept, excluded

    @staticmethod
    def _title_warnings(kept: dict, all_found: dict, request: dict) -> list:
        """Report missing or ambiguous required titles. Never substitutes a different film."""
        warnings = []
        for wanted in request.get("required_titles", []):
            key = normalise_title(wanted)
            exact = sorted({sid for sid, r in kept.items() if normalise_title(r["title"]) == key})
            partial = sorted({r["title"] for r in kept.values()
                              if key and key in normalise_title(r["title"]) and normalise_title(r["title"]) != key})
            if exact:
                if partial:
                    warnings.append({"code": "REQUIRED_TITLE_SIMILAR_TITLES", "title": wanted,
                                     "exact_screening_ids": exact, "similar_titles": partial,
                                     "detail": "exact match used; similar titles were not substituted"})
            elif partial:
                warnings.append({"code": "REQUIRED_TITLE_AMBIGUOUS", "title": wanted, "candidates": partial,
                                 "detail": "no exact title match; ask the user which film they mean"})
            else:
                found_elsewhere = sorted(sid for sid, r in all_found.items() if normalise_title(r["title"]) == key)
                warnings.append({"code": "REQUIRED_TITLE_NOT_FOUND", "title": wanted,
                                 "filtered_out_screening_ids": found_elsewhere,
                                 "detail": "no usable screening in the searched coverage"})
        return warnings

    # -- follow-up needs -------------------------------------------------------
    def _resolve_need(self, snapshot: dict, request: dict, need: dict) -> dict:
        kind = need.get("kind")
        if kind == "route":
            return self._resolve_route(snapshot, request, need)
        if kind in ("refresh", "screenings"):
            return self._refresh(snapshot, need)
        return {"need": need, "status": "unsupported", "detail": f"unknown need kind {kind!r}"}

    def _resolve_route(self, snapshot: dict, request: dict, need: dict) -> dict:
        src, dst = need.get("from"), need.get("to")
        mode = need.get("mode") or request.get("transport") or DEFAULT_MODE
        mode = DEFAULT_MODE if mode == "auto" else mode
        depart_at = need.get("depart_at")
        record = {"from": src, "to": dst, "mode": mode, "depart_at": depart_at,
                  "minutes": None, "status": None, "source": None, "queried_at": self.clock()}
        key = route_key(str(src), str(dst), mode)
        if not src or not dst:
            record["status"] = "invalid_need"
        elif src == dst:
            record.update(status="ok", minutes=0, source="same venue (rule)")
        else:
            for provider in self.route_providers:
                try:
                    minutes = provider.lookup(src, dst, depart_at, mode,
                                              venues=snapshot.get("venues", {}))
                except RetryableError as exc:
                    record.update(status="error", detail=str(exc), source=provider.name)
                    continue
                if minutes is not None:
                    record.update(status="ok", minutes=int(minutes), source=provider.name, detail=None)
                    break
                record.update(status="not_found", source=provider.name)
            if record["status"] is None:
                record["status"] = "no_provider"
        if record["status"] == "ok":
            snapshot["routes"][key] = record["minutes"]
        snapshot["route_details"][key] = record
        history = snapshot.setdefault("route_history", [])
        signature = (src, dst, mode, depart_at)
        history[:] = [r for r in history if (r.get("from"), r.get("to"),
                      r.get("mode"), r.get("depart_at")) != signature]
        history.append(dict(record))
        return {"need": need, "status": record["status"], "key": key}

    def _refresh(self, snapshot: dict, need: dict) -> dict:
        ids = [i for i in need.get("screening_ids", []) if i in snapshot["screenings"]]
        days = sorted({snapshot["screenings"][i]["date"] for i in ids})
        changed = []
        for source in self.sources:
            try:
                fresh = source.query(days).get("screenings", {})
            except RetryableError as exc:
                return {"need": need, "status": "error", "detail": str(exc)}
            for sid in ids:
                if sid in fresh and not check_record(sid, fresh[sid]) and fresh[sid] != snapshot["screenings"][sid]:
                    snapshot["screenings"][sid] = fresh[sid]
                    changed.append(sid)
        return {"need": need, "status": "ok", "changed_screening_ids": changed,
                "unknown_screening_ids": [i for i in need.get("screening_ids", []) if i not in snapshot["screenings"]]}
