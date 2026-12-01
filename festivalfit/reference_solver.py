"""Bounded exhaustive reference search; proofs apply only to an explicit snapshot."""
from __future__ import annotations

from itertools import combinations
from math import isfinite
from time import perf_counter

from .validator import _genres, _normalize_constraints, _record_schedule, validate_plan

# These errors independently disqualify a combination even when another field is unknown.
_DEFINITE_FAILURES = {
    "COUNT_MISMATCH", "DUPLICATE_SCREENING", "DUPLICATE_MOVIE", "SOLD_OUT",
    "OUTSIDE_WINDOW", "BUDGET_EXCEEDED", "OVERLAP", "TRANSFER_SHORTFALL",
    "EXCLUDED_TITLE", "EXCLUDED_GENRE", "GENRE_MISMATCH", "STALE_VERSION",
}


def enumerate_reference(constraints: dict, snapshot: dict, old_plan: dict | None = None,
                        *, max_combinations: int = 100000,
                        timeout_seconds: float = 5.0) -> dict:
    """Search chronological combinations, with exact count or every nonempty size.

    Reference ranking: replacements, genre matches, ticket cents, transit minutes,
    chronological IDs. Count=None imposes no count requirement and every feasible
    nonempty size is considered. This tie-break policy is not an automatic planner.
    Unknown domains and interrupted searches never produce an infeasibility proof
    or certified optimum. A known feasible witness may still be returned.
    """
    if type(max_combinations) is not int or max_combinations < 0:
        raise ValueError("max_combinations must be a non-negative integer")
    if (isinstance(timeout_seconds, bool) or not isinstance(timeout_seconds, (int, float))
            or not isfinite(timeout_seconds) or timeout_seconds < 0):
        raise ValueError("timeout_seconds must be a non-negative finite number")
    started = perf_counter()
    req, problems, _ = _normalize_constraints(constraints)
    data = snapshot if isinstance(snapshot, dict) else {}
    result = {"status": "indeterminate", "search_complete": False, "scope": data.get("scope") or "supplied snapshot only",
              "candidate_ids": [], "searched_count": 0, "feasible_count": 0,
              "unknown_count": 0, "reference_plan": None, "min_replacements": None,
              "ranking_complete": False, "data_version": data.get("version"),
              "request_version": req.get("request_version", req.get("constraints_version")),
              "limits": {"max_combinations": max_combinations, "timeout_seconds": timeout_seconds},
              "reason": None}

    def finish(reason, *, search_complete=False):
        result["reason"] = reason
        result["search_complete"] = search_complete
        result["elapsed_ms"] = round((perf_counter() - started) * 1000, 3)
        return result

    records = data.get("screenings")
    if problems:
        result["constraint_errors"] = problems
        return finish("invalid_or_unsupported_constraints")
    if not isinstance(records, dict) or any(not isinstance(sid, str) or not sid for sid in records):
        return finish("invalid_snapshot")
    result["candidate_ids"] = sorted(records)
    if data.get("complete") is not True:
        return finish("candidate_scope_not_confirmed_complete")
    if req.get("data_version") is not None and req["data_version"] != data.get("version"):
        return finish("stale_snapshot")
    if old_plan is not None and (not isinstance(old_plan, dict) or not isinstance(old_plan.get("screening_ids"), list)
                                 or any(not isinstance(x, str) for x in old_plan["screening_ids"])):
        return finish("invalid_old_plan")
    count = req.get("film_count")
    if count is not None and count > len(records):
        result.update(status="proven_infeasible", ranking_complete=True)
        return finish("requested_count_exceeds_domain", search_complete=True)
    sizes = [count] if count is not None else range(1, len(records) + 1)
    best_rank = None
    unresolved = False
    for size in sizes:
        for combo in combinations(sorted(records), size):
            if result["searched_count"] >= max_combinations:
                return finish("combination_limit_reached")
            if perf_counter() - started >= timeout_seconds:
                return finish("timeout")
            result["searched_count"] += 1
            ordered = []
            for sid in combo:
                record, _, _ = _record_schedule(sid, records[sid])
                if record is None:
                    ordered = list(combo)
                    break
                ordered.append((record["start"], record["end"], sid))
            if ordered and isinstance(ordered[0], tuple):
                ordered = [entry[2] for entry in sorted(ordered)]
            validation = validate_plan(req, {"screening_ids": ordered}, data, old_plan)
            if validation["valid"]:
                result["feasible_count"] += 1
                rank = _rank(ordered, validation, req, records, old_plan)
                if best_rank is None or rank < best_rank:
                    best_rank = rank
                    result["reference_plan"] = {"screening_ids": ordered, "source": "python_reference",
                                                "computed_total_cents": validation["computed_total_cents"],
                                                "validation": validation}
            elif validation["indeterminate"]:
                codes = {error["code"] for error in validation["errors"]}
                # Unknown times/identity must not produce a bogus MUST_WATCH proof.
                missing_required_is_certain = ("MUST_WATCH_MISSING" in codes and "DATA_INVALID" not in codes and
                    all(isinstance(records[sid], dict) and isinstance(records[sid].get("title"), str)
                        and (not req.get("must_watch_movie_ids") or isinstance(records[sid].get("movie_id"), str))
                        for sid in combo))
                if not codes.intersection(_DEFINITE_FAILURES) and not missing_required_is_certain:
                    unresolved = True
                    result["unknown_count"] += 1
    if result["feasible_count"]:
        result["status"] = "feasible"
    elif not unresolved:
        result["status"] = "proven_infeasible"
    if unresolved:
        # A feasible witness proves existence but cannot certify ranking or minimum edits.
        return finish("unresolved_combinations", search_complete=True)
    result["ranking_complete"] = True
    if old_plan is not None and result["reference_plan"] is not None:
        result["min_replacements"] = result["reference_plan"]["validation"]["replacement_count"]
    return finish("all_combinations_checked", search_complete=True)


def _rank(ids: list[str], validation: dict, req: dict, records: dict, old_plan: dict | None) -> tuple:
    old_ids = set(old_plan["screening_ids"]) if old_plan is not None else set()
    preferred = set(req.get("preferred_genres") or req.get("genres") or [])
    matched = sum(bool(_genres(records[sid]) & preferred) for sid in ids)
    transit = sum(row.get("transit_min") or 0 for row in validation["schedule"])
    return (len(old_ids - set(ids)), -matched, validation["computed_total_cents"], transit, tuple(ids))
