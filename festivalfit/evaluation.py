"""Offline D evaluation and CLI; no external services or fabricated model metrics."""
from __future__ import annotations

import argparse
import csv
import json
from copy import deepcopy
from pathlib import Path
from statistics import mean
from time import perf_counter
from typing import Iterable

from .logging_tools import EventLogger
from .reference_solver import enumerate_reference
from .validator import validate_plan

_DATA_DIR = Path(__file__).resolve().parent.parent / "data" / "evaluation"
_CSV_FIELDS = ["case_id", "experiment", "actual_valid", "indeterminate", "error_codes", "expected_valid",
               "valid_match", "reference_status", "expected_reference_status", "reference_match", "planner_status",
               "feasible_count", "search_complete", "ranking_complete", "replacement_count", "min_replacements",
               "replacement_gap", "dynamic", "validation_ms", "reference_ms", "calls", "tokens", "cost_sgd",
               "revision_count", "data_version", "request_version", "expectation_source", "validation_error",
               "error_codes_match"]


def _merge(base: dict, patch: dict) -> dict:
    merged = deepcopy(base)
    for key, value in patch.items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = _merge(merged[key], value)
        else:
            merged[key] = deepcopy(value)
    return merged


def evaluate_cases(cases: Iterable[dict], snapshot: dict, *, log_path: str | Path | None = None) -> list[dict]:
    """Score supplied plans against human labels; missing telemetry stays null.

    A case may provide a full snapshot or a recursive snapshot_patch. Fixtures and
    expected labels are never sent to an agent. The reference is a diagnostic tool,
    not an external ground truth; human expectations remain separate CSV columns.
    """
    rows = []
    for case in cases:
        data = _merge(case.get("snapshot", snapshot), case.get("snapshot_patch", {}))
        req, old_plan = case["constraints"], case.get("old_plan")
        request_version = req.get("request_version", req.get("constraints_version"))
        logger = EventLogger(log_path, request_id=case["case_id"], data_version=data.get("version"),
                             constraints_version=request_version) if log_path is not None else None
        started = perf_counter()
        validation = validate_plan(req, case.get("plan"), data, old_plan)
        validation_ms = round((perf_counter() - started) * 1000, 3)
        reference = enumerate_reference(req, data, old_plan, **case.get("search_limits", {}))
        if logger:
            logger.record("validation", valid=validation["valid"], indeterminate=validation["indeterminate"],
                          error_codes=[e["code"] for e in validation["errors"]], elapsed_ms=validation_ms,
                          replacement_count=validation["replacement_count"])
            logger.record("reference", status=reference["status"], elapsed_ms=reference["elapsed_ms"],
                          search_complete=reference["search_complete"], ranking_complete=reference["ranking_complete"],
                          searched_count=reference["searched_count"], feasible_count=reference["feasible_count"],
                          unknown_count=reference["unknown_count"], min_replacements=reference["min_replacements"])
        expected_valid = case.get("expected_valid")
        expected_status = case.get("expected_reference_status")
        codes = sorted({e["code"] for e in validation["errors"]})
        expected_codes = set(case.get("expected_error_codes", []))
        minimum = reference["min_replacements"]
        replacements = validation["replacement_count"]
        gap = (replacements - minimum if validation["valid"] and minimum is not None and replacements is not None else None)
        rows.append({"case_id": case["case_id"], "experiment": case.get("experiment", "offline_validator"),
                     "actual_valid": validation["valid"], "indeterminate": validation["indeterminate"],
                     "error_codes": ";".join(codes), "expected_valid": expected_valid,
                     "valid_match": validation["valid"] == expected_valid if expected_valid is not None else None,
                     "reference_status": reference["status"], "expected_reference_status": expected_status,
                     "reference_match": reference["status"] == expected_status if expected_status is not None else None,
                     "error_codes_match": expected_codes.issubset(codes),
                     "feasible_count": reference["feasible_count"], "search_complete": reference["search_complete"],
                     "ranking_complete": reference["ranking_complete"], "planner_status": case.get("planner_status"),
                     "replacement_count": replacements, "min_replacements": minimum,
                     "replacement_gap": gap, "dynamic": old_plan is not None,
                     "validation_ms": validation_ms, "reference_ms": reference["elapsed_ms"],
                     "calls": case.get("calls"), "tokens": case.get("tokens"), "cost_sgd": case.get("cost_sgd"),
                     "revision_count": case.get("revision_count"), "data_version": data.get("version"),
                     "request_version": request_version, "expectation_source": case.get("expectation_source", "caller supplied"),
                     "validation_error": None})
    return rows


def _rate(numerator: int, denominator: int) -> float | None:
    return numerator / denominator if denominator else None


def summarize(rows: Iterable[dict]) -> dict:
    """Rates use labeled cases as denominators; unknown telemetry is not zero."""
    rows = list(rows)
    feasible = [row for row in rows if row["expected_reference_status"] == "feasible"]
    infeasible = [row for row in rows if row["expected_reference_status"] == "proven_infeasible"]
    labeled_validation = [row for row in rows if row["expected_valid"] is not None]
    labeled_reference = [row for row in rows if row["expected_reference_status"] is not None]
    dynamic = [row for row in rows if row["dynamic"] and row["expected_reference_status"] == "feasible"]
    passing = sum(row["actual_valid"] for row in feasible)
    recognized = sum(row["planner_status"] == "INFEASIBLE" and row["reference_status"] == "proven_infeasible" for row in infeasible)
    result = {"sample_count": len(rows), "feasible_case_count": len(feasible),
              "hard_constraint_pass_count": passing, "hard_constraint_pass_rate": _rate(passing, len(feasible)),
              "infeasible_case_count": len(infeasible), "infeasible_recognized_count": recognized,
              "infeasible_recognition_rate": _rate(recognized, len(infeasible)),
              "false_infeasible_count": sum(row["planner_status"] == "INFEASIBLE" for row in feasible),
              "validation_labeled_count": len(labeled_validation),
              "validation_label_match_rate": _rate(sum(row["valid_match"] for row in labeled_validation), len(labeled_validation)),
              "reference_labeled_count": len(labeled_reference),
              "reference_label_match_rate": _rate(sum(row["reference_match"] for row in labeled_reference), len(labeled_reference)),
              "dynamic_feasible_count": len(dynamic),
              "dynamic_valid_rate": _rate(sum(row["actual_valid"] for row in dynamic), len(dynamic)),
              "expectations_passed": all(row["valid_match"] is not False and row["reference_match"] is not False
                                         and row["error_codes_match"] for row in rows),
              "note": "Offline fixture diagnostics, not measured live-agent performance; null means unmeasured or no denominator."}
    for field in ("validation_ms", "reference_ms", "calls", "tokens", "cost_sgd", "revision_count", "replacement_gap"):
        observed = [row[field] for row in rows if row.get(field) is not None]
        result["mean_" + field] = mean(observed) if observed else None
        result[field + "_observed_count"] = len(observed)
    return result


def write_evaluation_csv(rows: Iterable[dict], path: str | Path) -> None:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=_CSV_FIELDS)
        writer.writeheader()
        writer.writerows({field: row.get(field) for field in _CSV_FIELDS} for row in rows)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--snapshot", type=Path, default=_DATA_DIR / "snapshot.json")
    parser.add_argument("--cases", type=Path, default=_DATA_DIR / "cases.json")
    parser.add_argument("--output-dir", type=Path, default=Path("outputs/d-evaluation"))
    args = parser.parse_args(argv)
    data = json.loads(args.snapshot.read_text(encoding="utf-8"))
    cases = json.loads(args.cases.read_text(encoding="utf-8"))
    args.output_dir.mkdir(parents=True, exist_ok=True)
    rows = evaluate_cases(cases, data, log_path=args.output_dir / "run_log.jsonl")
    write_evaluation_csv(rows, args.output_dir / "evaluation_results.csv")
    summary = summarize(rows)
    (args.output_dir / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0 if summary["expectations_passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
