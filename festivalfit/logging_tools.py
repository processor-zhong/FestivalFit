"""JSONL audit events with restricted fields; never log prompts or remote errors."""
from __future__ import annotations

import json
import math
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from threading import Lock
from time import perf_counter

# Arbitrary message/payload/exception content is deliberately outside this schema.
_FIELDS = {"status", "error_codes", "screening_ids", "replacement_count", "search_complete",
           "searched_count", "feasible_count", "unknown_count", "elapsed_ms", "calls",
           "tokens", "cost_sgd", "revision_count", "case_id", "valid", "indeterminate",
           "reference_status", "error_type", "ranking_complete", "source", "min_replacements",
           "input_tokens", "output_tokens", "cost_usd", "usage_complete"}
_WRITE_LOCK = Lock()
_LIST_FIELDS = {"error_codes", "screening_ids"}
_BOOL_FIELDS = {"search_complete", "ranking_complete", "valid", "indeterminate", "usage_complete"}
_TEXT_FIELDS = {"status", "case_id", "reference_status", "error_type", "source"}


def _allowed(key, value):
    if value is None:
        return True
    if key in _LIST_FIELDS:
        return isinstance(value, list) and all(isinstance(item, str) for item in value)
    if key in _BOOL_FIELDS:
        return type(value) is bool
    if key in _TEXT_FIELDS:
        return isinstance(value, str)
    return type(value) in (int, float) and math.isfinite(value)


class EventLogger:
    """Append bounded metadata only; identifiers must be generated IDs, never secrets."""

    def __init__(self, path: str | Path, *, request_id: str, data_version: str | None = None,
                 constraints_version: int | str | None = None):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.request_id = request_id
        self.data_version = data_version
        self.constraints_version = constraints_version

    def record(self, stage: str, **fields) -> dict:
        event = {"timestamp": datetime.now(timezone.utc).isoformat(), "request_id": self.request_id,
                 "data_version": self.data_version, "constraints_version": self.constraints_version,
                 "stage": stage, **{key: value for key, value in fields.items() if key in _FIELDS and _allowed(key, value)}}
        encoded = json.dumps(event, ensure_ascii=False, allow_nan=False, sort_keys=True) + "\n"
        with _WRITE_LOCK, self.path.open("a", encoding="utf-8") as handle:
            handle.write(encoded)
        return event

    @contextmanager
    def timed(self, stage: str, **fields):
        started = perf_counter()
        try:
            yield
        except BaseException as exc:
            self.record(stage, **{**fields, "elapsed_ms": round((perf_counter() - started) * 1000, 3),
                                  "status": "failed", "error_type": type(exc).__name__})
            raise
        else:
            self.record(stage, **{**fields, "elapsed_ms": round((perf_counter() - started) * 1000, 3), "status": "ok"})


def read_jsonl(path: str | Path) -> list[dict]:
    target = Path(path)
    if not target.exists():
        return []
    return [json.loads(line) for line in target.read_text(encoding="utf-8").splitlines() if line.strip()]
