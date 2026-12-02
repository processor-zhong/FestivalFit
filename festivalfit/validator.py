"""Independent, fail-closed validation using the current retrieval/plan contract.

Money is integer SGD cents. Source duration (when present) determines end time;
otherwise the source end time is used. No planner-supplied facts are trusted.
"""
from __future__ import annotations

from datetime import date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from .contracts import FIELDS

SINGAPORE = ZoneInfo("Asia/Singapore")
DEFAULT_BUFFER_MINUTES = 10
_EXTRA_FIELDS = {"allow_repeat_movie", "must_watch_movie_ids", "preferred_genres", "timezone",
                 "request_version", "constraints_version", "data_version", "schema_version", "request_id"}
_UNKNOWN_CODES = {"DATA_INVALID", "VENUE_UNKNOWN", "PRICE_UNKNOWN", "AVAILABILITY_UNKNOWN",
                  "TRANSIT_UNKNOWN", "GENRE_UNKNOWN", "MOVIE_UNKNOWN", "UNKNOWN_SCREENING",
                  "INVALID_CONSTRAINTS", "UNSUPPORTED_CONSTRAINT", "INVALID_OLD_PLAN"}


def _error(code: str, message: str, *, screening_ids=None, **details) -> dict:
    return {"code": code, "message": message, **({"screening_ids": list(screening_ids)} if screening_ids is not None else {}), **details}


def _normalize_constraints(constraints: Any) -> tuple[dict, list[dict], bool]:
    if not isinstance(constraints, dict):
        return {}, [_error("INVALID_CONSTRAINTS", "Constraints must be an object.")], True
    req, errors = dict(constraints), []
    unknown = set(req) - FIELDS - _EXTRA_FIELDS
    if unknown:
        errors.append(_error("UNSUPPORTED_CONSTRAINT", "Unrecognized structured requirements.", fields=sorted(map(str, unknown))))
    try:
        start = date.fromisoformat(req.get("date_start", ""))
        end = date.fromisoformat(req.get("date_end") or req["date_start"])
        if start > end:
            raise ValueError
    except (ValueError, TypeError, KeyError):
        errors.append(_error("INVALID_CONSTRAINTS", "A valid ordered date range is required."))
    for key, minimum in (("budget_cents", 0), ("film_count", 1), ("buffer_minutes", 0)):
        value = req.get(key)
        if value is not None and (type(value) is not int or value < minimum):
            errors.append(_error("INVALID_CONSTRAINTS", f"{key} must be an integer >= {minimum}.", field=key))
    for key in ("required_titles", "must_watch_movie_ids", "excluded_titles", "excluded_genres", "genres", "preferred_genres"):
        value = req.get(key, [])
        if not isinstance(value, list) or any(not isinstance(item, str) or not item.strip() for item in value):
            errors.append(_error("INVALID_CONSTRAINTS", f"{key} must be a list of nonempty strings.", field=key))
    bounds = {}
    for key in ("earliest_start", "latest_end"):
        if req.get(key) is not None:
            try:
                bound = time.fromisoformat(req[key])
                if bound.tzinfo is not None:
                    raise ValueError
                bounds[key] = bound
            except (ValueError, TypeError):
                errors.append(_error("INVALID_CONSTRAINTS", f"{key} must be a local time.", field=key))
    if len(bounds) == 2 and bounds["earliest_start"] >= bounds["latest_end"]:
        errors.append(_error("INVALID_CONSTRAINTS", "Overnight daily windows must not be implied by reversed times."))
    for key, allowed in (("transport", ("auto", "walk", "transit", "taxi")), ("genre_mode", ("prefer", "only"))):
        if req.get(key, allowed[0]) not in allowed:
            errors.append(_error("INVALID_CONSTRAINTS", f"Unsupported {key}.", field=key))
    if type(req.get("allow_repeat_movie", False)) is not bool:
        errors.append(_error("INVALID_CONSTRAINTS", "allow_repeat_movie must be boolean."))
    if req.get("timezone", "Asia/Singapore") != "Asia/Singapore":
        errors.append(_error("UNSUPPORTED_CONSTRAINT", "Only Asia/Singapore is supported."))
    notes = req.get("notes", "")
    if not isinstance(notes, str):
        errors.append(_error("INVALID_CONSTRAINTS", "notes must be text."))
    elif notes.strip():
        errors.append(_error("UNSUPPORTED_CONSTRAINT", "Parse free-text requirements into supported fields before validation.", field="notes"))
    return req, errors, bool(errors)


def _as_datetime(value: Any, day: str | None = None) -> datetime:
    if not isinstance(value, str) or not value.strip():
        raise ValueError("Missing date/time")
    value = value.replace("Z", "+00:00")
    if "T" in value or " " in value:
        parsed = datetime.fromisoformat(value)
    else:
        parsed = datetime.combine(date.fromisoformat(day), time.fromisoformat(value))
    return (parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=SINGAPORE)).astimezone(SINGAPORE)


def _genres(record: dict) -> set[str]:
    value = record.get("genres")
    if isinstance(value, list) and value and all(isinstance(item, str) and item for item in value):
        return set(value)
    genre = record.get("genre")
    return {genre} if isinstance(genre, str) and genre else set()


def _movie_key(record: dict) -> str | None:
    movie_id, title = record.get("movie_id"), record.get("title")
    if isinstance(movie_id, str) and movie_id:
        return "id:" + movie_id
    if isinstance(title, str) and title.strip():
        return "title:" + " ".join(title.casefold().split())
    return None


def _availability(record: dict) -> bool | None:
    if type(record.get("sold_out")) is bool:
        return not record["sold_out"]
    value = record.get("availability")
    if not isinstance(value, str):
        return None
    value = value.strip().casefold()
    if value in {"available", "on sale", "onsale", "可售", "有票", "在售"}:
        return True
    if value in {"sold out", "sold_out", "售罄", "已售罄", "售完"}:
        return False
    return None


def _record_schedule(sid: str, raw: Any) -> tuple[dict | None, list[dict], bool]:
    if not isinstance(raw, dict):
        return None, [_error("DATA_INVALID", "Screening record must be an object.", screening_ids=[sid])], True
    try:
        start = _as_datetime(raw.get("start"), raw.get("date"))
        if "duration_min" in raw:
            duration = raw["duration_min"]
            if type(duration) is not int or duration <= 0:
                raise ValueError
            end = start + timedelta(minutes=duration)
        else:
            end = _as_datetime(raw.get("end"), raw.get("date"))
        if end <= start:
            raise ValueError
    except (ValueError, TypeError, OverflowError):
        return None, [_error("DATA_INVALID", "Screening has invalid start, end, or duration.", screening_ids=[sid])], True
    errors = []
    price = raw.get("price_cents")
    if price is not None and (type(price) is not int or price < 0):
        errors.append(_error("DATA_INVALID", "Price must be non-negative integer cents.", screening_ids=[sid]))
        price = None
    venue = raw.get("venue_id") or raw.get("venue")
    if not isinstance(venue, str) or not venue:
        errors.append(_error("VENUE_UNKNOWN", "Cinema branch is missing.", screening_ids=[sid]))
        venue = None
    title = raw.get("title")
    if not isinstance(title, str) or not title:
        errors.append(_error("DATA_INVALID", "Movie title is missing.", screening_ids=[sid]))
    return {"screening_id": sid, "raw": raw, "start": start, "end": end, "price": price,
            "venue": venue, "movie_key": _movie_key(raw)}, errors, bool(errors)


def _route_for(snapshot: dict, origin: str, destination: str, depart: datetime, requested_mode: str) -> dict | None:
    routes = snapshot.get("routes")
    demo = "demo" in str(snapshot.get("scope", "")).casefold() or "模拟" in str(snapshot.get("scope", ""))
    if isinstance(routes, dict):
        value = routes.get(f"{origin}:{destination}")
        if type(value) is int:
            # The repository's numeric legacy fixture represents public transit only.
            if demo and value >= 0 and requested_mode in ("auto", "transit"):
                return {"minutes": value, "mode": "transit"}
            return None
        records = [value] if isinstance(value, dict) else []
    elif isinstance(routes, list):
        records = [r for r in routes if isinstance(r, dict) and r.get("from") == origin and r.get("to") == destination]
    else:
        return None
    applicable = []
    for record in records:
        if ("from" in record and record["from"] != origin) or ("to" in record and record["to"] != destination):
            continue
        minutes, mode = record.get("minutes"), record.get("mode")
        if type(minutes) is not int or minutes < 0 or mode not in ("walk", "transit", "taxi"):
            continue
        if requested_mode != "auto" and mode != requested_mode:
            continue
        try:
            exact = record.get("depart_at")
            lower, upper = record.get("valid_from"), record.get("valid_until")
            if exact is not None and depart != _as_datetime(exact):
                continue
            if lower is not None and depart < _as_datetime(lower):
                continue
            if upper is not None and depart > _as_datetime(upper):
                continue
            if not demo and exact is None and (lower is None or upper is None):
                continue
        except (ValueError, TypeError, OverflowError):
            continue
        applicable.append({"minutes": minutes, "mode": mode})
    return min(applicable, key=lambda r: (r["minutes"], r["mode"])) if applicable else None


def _versions(req: dict, plan: dict, snapshot: dict) -> list[dict]:
    errors = []
    checks = [("request", req.get("request_version", req.get("constraints_version")),
               plan.get("request_version", plan.get("constraints_version"))),
              ("snapshot", req.get("data_version"), snapshot.get("version")),
              ("data", snapshot.get("version"), plan.get("data_version"))]
    for label, expected, actual in checks:
        if expected is not None and actual is not None and expected != actual:
            errors.append(_error("STALE_VERSION", f"Mismatched {label} version.", expected_version=expected, actual_version=actual))
    return errors


def _row(item: dict) -> dict:
    return {"screening_id": item["screening_id"], "movie_id": item["raw"].get("movie_id"),
            "title": item["raw"].get("title"), "genres": sorted(_genres(item["raw"])),
            "venue_id": item["venue"], "start_time": item["start"].isoformat(), "end_time": item["end"].isoformat(),
            "price_cents": item["price"]}


def _transfers(items: list[dict], data: dict, req: dict, buffer: int) -> tuple[list[dict], list[dict]]:
    rows, errors = [], []
    for index, item in enumerate(items):
        row = _row(item)
        if index:
            previous = items[index - 1]
            ids = [previous["screening_id"], item["screening_id"]]
            gap = (item["start"] - previous["end"]).total_seconds() / 60
            if gap < 0:
                errors.append(_error("OVERLAP", "Screenings overlap.", screening_ids=ids, actual_gap_min=gap, required_gap_min=0))
            same = previous["venue"] is not None and previous["venue"] == item["venue"]
            route = {"minutes": 0, "mode": "same_venue"} if same else None
            if not same and previous["venue"] and item["venue"] and gap >= 0:
                route = _route_for(data, previous["venue"], item["venue"], previous["end"], req.get("transport", "auto"))
            if route is None:
                # Already overlapping plans fail regardless of the missing route.
                if gap >= 0:
                    errors.append(_error("TRANSIT_UNKNOWN", "No applicable route for direction, departure time and mode.", screening_ids=ids,
                                         from_venue=previous["venue"], to_venue=item["venue"], depart_at=previous["end"].isoformat(),
                                         requested_mode=req.get("transport", "auto")))
                row.update(gap_min=gap, transit_min=None, buffer_min=buffer, required_gap_min=None,
                           slack_min=None, slack_minutes=None, mode=None)
            else:
                effective_buffer = 0 if same else buffer
                required = route["minutes"] + effective_buffer
                slack = gap - required
                if gap >= 0 and slack < 0:
                    errors.append(_error("TRANSFER_SHORTFALL", "Gap is shorter than route time plus buffer.", screening_ids=ids,
                                         actual_gap_min=gap, required_gap_min=required, shortfall_min=-slack))
                row.update(gap_min=gap, transit_min=route["minutes"], buffer_min=effective_buffer,
                           required_gap_min=required, slack_min=slack, slack_minutes=slack, mode=route["mode"])
        rows.append(row)
    return rows, errors


def validate_plan(constraints: dict, plan: dict, snapshot: dict, old_plan: dict | None = None) -> dict:
    """Validate a concrete plan independently; domain completeness is not required.

    ``valid`` is true only after all supported checks pass. ``indeterminate`` marks
    missing/unsupported decisive facts, and may coexist with a definite violation.
    Version tags are compared when supplied; callers must bind versions themselves
    before using the result to confirm/export a plan.
    """
    req, errors, _ = _normalize_constraints(constraints)
    data = snapshot if isinstance(snapshot, dict) else {}
    result = {"valid": False, "indeterminate": False, "checks": [], "errors": errors,
              "computed_total_cents": None, "schedule": [], "replacement_count": None,
              "request_version": req.get("request_version", req.get("constraints_version")),
              "data_version": data.get("version"), "policy": {}}
    if errors:
        result.update(indeterminate=True, checks=[{"name": "constraints", "passed": False, "status": "unknown"}])
        return result
    buffer = req.get("buffer_minutes")
    result["policy"] = {"buffer_minutes": buffer if buffer is not None else DEFAULT_BUFFER_MINUTES,
                        "buffer_source": "user" if buffer is not None else "system_default",
                        "default_buffer_minutes": DEFAULT_BUFFER_MINUTES, "money_unit": "SGD cents",
                        "auto_transport_policy": "minimum applicable route minutes, then mode"}
    records = data.get("screenings")
    if not isinstance(records, dict):
        errors.append(_error("DATA_INVALID", "Snapshot screenings must be an object."))
        records = {}
    ids = plan.get("screening_ids") if isinstance(plan, dict) else None
    if not isinstance(ids, list) or not ids or any(not isinstance(sid, str) or not sid for sid in ids):
        errors.append(_error("INVALID_PLAN", "Provide a nonempty list of screening IDs."))
        ids = []
    plan = plan if isinstance(plan, dict) else {}
    if old_plan is not None:
        old_ids = old_plan.get("screening_ids") if isinstance(old_plan, dict) else None
        if not isinstance(old_ids, list) or any(not isinstance(sid, str) for sid in old_ids):
            errors.append(_error("INVALID_OLD_PLAN", "old_plan must contain a list of screening IDs."))
        else:
            result["replacement_count"] = len(set(old_ids) - set(ids))
    if len(ids) != len(set(ids)):
        errors.append(_error("DUPLICATE_SCREENING", "Repeated screening ID.", screening_ids=ids))
    if req.get("film_count") is not None and len(ids) != req["film_count"]:
        errors.append(_error("COUNT_MISMATCH", "Incorrect exact screening count.", actual_count=len(ids), required_count=req["film_count"]))
    errors.extend(_versions(req, plan, data))
    items, seen_movies, selected_raw = [], {}, []
    start_day = date.fromisoformat(req["date_start"])
    end_day = date.fromisoformat(req.get("date_end") or req["date_start"])
    for sid in ids:
        if sid not in records:
            errors.append(_error("UNKNOWN_SCREENING", "Screening ID is absent from snapshot.", screening_ids=[sid]))
            continue
        raw = records[sid]
        if isinstance(raw, dict):
            selected_raw.append(raw)
        item, record_errors, _ = _record_schedule(sid, raw)
        errors.extend(record_errors)
        if item is None:
            continue
        items.append(item)
        title = raw.get("title")
        if item["price"] is None:
            errors.append(_error("PRICE_UNKNOWN", "Price is missing or invalid.", screening_ids=[sid]))
        available = _availability(raw)
        if available is not True:
            errors.append(_error("SOLD_OUT" if available is False else "AVAILABILITY_UNKNOWN", "Availability is sold out or unconfirmed.", screening_ids=[sid]))
        if title in req.get("excluded_titles", []):
            errors.append(_error("EXCLUDED_TITLE", "Excluded film selected.", screening_ids=[sid]))
        genres, excluded = _genres(raw), set(req.get("excluded_genres", []))
        required_genres = set(req.get("genres", [])) if req.get("genre_mode") == "only" else set()
        if not genres and (required_genres or excluded):
            errors.append(_error("GENRE_UNKNOWN", "Genre is needed for a hard constraint.", screening_ids=[sid]))
        if genres & excluded:
            errors.append(_error("EXCLUDED_GENRE", "Excluded genre selected.", screening_ids=[sid]))
        if genres and required_genres and not genres & required_genres:
            errors.append(_error("GENRE_MISMATCH", "Film matches none of the allowed genres.", screening_ids=[sid]))
        key = item["movie_key"]
        if key in seen_movies and not req.get("allow_repeat_movie", False):
            errors.append(_error("DUPLICATE_MOVIE", "Same movie selected more than once.", screening_ids=[seen_movies[key], sid]))
        if key:
            seen_movies[key] = sid
        if not req.get("allow_repeat_movie", False) and isinstance(title, str):
            for other in items[:-1]:
                other_title = other["raw"].get("title")
                if not isinstance(other_title, str) or " ".join(other_title.casefold().split()) != " ".join(title.casefold().split()):
                    continue
                has_id = isinstance(raw.get("movie_id"), str) and bool(raw["movie_id"])
                other_has_id = isinstance(other["raw"].get("movie_id"), str) and bool(other["raw"]["movie_id"])
                if has_id != other_has_id:
                    errors.append(_error("MOVIE_UNKNOWN", "Matching titles have mixed movie ID coverage; resolve identity before allowing repeats.",
                                         screening_ids=[other["screening_id"], sid]))
        inside = start_day <= item["start"].date() <= end_day
        # Treat an end exactly at next midnight as the prior day's closing boundary,
        # without constructing a date beyond datetime's supported range.
        last_occupied_day = (item["end"] - timedelta(microseconds=1)).date()
        if not inside or last_occupied_day > end_day:
            errors.append(_error("OUTSIDE_WINDOW", "Whole screening must fit the date range.", screening_ids=[sid]))
        for name, actual, minimum in (("earliest_start", item["start"], True), ("latest_end", item["end"], False)):
            if req.get(name) is not None:
                bound = datetime.combine(item["start"].date(), time.fromisoformat(req[name]), SINGAPORE)
                if (actual < bound if minimum else actual > bound):
                    errors.append(_error("OUTSIDE_WINDOW", f"Screening violates {name}.", screening_ids=[sid], bound=bound.isoformat()))
    for field, raw_field in (("required_titles", "title"), ("must_watch_movie_ids", "movie_id")):
        required = set(req.get(field, []))
        present = {raw[raw_field] for raw in selected_raw if isinstance(raw.get(raw_field), str)}
        missing = sorted(required - present)
        if missing:
            if any(not isinstance(raw.get(raw_field), str) for raw in selected_raw):
                errors.append(_error("MOVIE_UNKNOWN", "Required film identity cannot be resolved.", field=field))
            else:
                errors.append(_error("MUST_WATCH_MISSING", "Required film is not selected.", field=field, missing=missing))
    known_prices = len(items) == len(ids) and bool(ids) and all(item["price"] is not None for item in items)
    total = sum(item["price"] for item in items) if known_prices else None
    result["computed_total_cents"] = total
    if total is not None and req.get("budget_cents") is not None and total > req["budget_cents"]:
        errors.append(_error("BUDGET_EXCEEDED", "Ticket total exceeds budget.", actual_cents=total, required_cents=req["budget_cents"], excess_cents=total - req["budget_cents"]))
    chronological = sorted(items, key=lambda item: (item["start"], item["end"], item["screening_id"]))
    if len(items) == len(ids) and [item["screening_id"] for item in chronological] != ids:
        errors.append(_error("ORDER_INVALID", "IDs must be in chronological order.", screening_ids=ids))
    rows, transfer_errors = _transfers(chronological, data, req, result["policy"]["buffer_minutes"])
    errors.extend(transfer_errors)
    result.update(valid=not errors, indeterminate=any(e["code"] in _UNKNOWN_CODES for e in errors),
                  schedule=rows, checks=_check_summary(errors))
    return result


_CHECK_CODES = {
    "source_data": {"DATA_INVALID", "VENUE_UNKNOWN", "MOVIE_UNKNOWN"},
    "screening_ids": {"INVALID_PLAN", "UNKNOWN_SCREENING", "DUPLICATE_SCREENING"},
    "count": {"COUNT_MISMATCH"}, "duplicate_movies": {"DUPLICATE_MOVIE", "MOVIE_UNKNOWN"},
    "required_movies": {"MUST_WATCH_MISSING", "MOVIE_UNKNOWN"},
    "excluded_content": {"EXCLUDED_TITLE", "EXCLUDED_GENRE", "GENRE_MISMATCH", "GENRE_UNKNOWN"},
    "date_window": {"OUTSIDE_WINDOW", "DATA_INVALID"}, "time_window": {"OUTSIDE_WINDOW", "DATA_INVALID"},
    "sold_out": {"SOLD_OUT", "AVAILABILITY_UNKNOWN"}, "budget": {"BUDGET_EXCEEDED", "PRICE_UNKNOWN", "DATA_INVALID"},
    "overlap": {"OVERLAP", "ORDER_INVALID", "DATA_INVALID"},
    "transit_buffer": {"TRANSFER_SHORTFALL", "TRANSIT_UNKNOWN", "DATA_INVALID", "VENUE_UNKNOWN"},
    "versions": {"STALE_VERSION"}, "old_plan": {"INVALID_OLD_PLAN"}}


def _check_summary(errors: list[dict]) -> list[dict]:
    codes = {error["code"] for error in errors}
    unknown_selection = bool(codes & {"INVALID_PLAN", "UNKNOWN_SCREENING"})
    checks = []
    for name, related in _CHECK_CODES.items():
        found = codes & related
        # Missing selected records invalidate dependent checks, not just the ID check.
        unknown = bool(found & _UNKNOWN_CODES) or (unknown_selection and name not in ("screening_ids", "count", "versions", "old_plan"))
        status = "unknown" if unknown else "failed" if found else "passed"
        checks.append({"name": name, "status": status, "passed": status == "passed"})
    return checks
