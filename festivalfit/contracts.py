"""Contracts for FestivalFit's orchestration layer."""
from __future__ import annotations
from dataclasses import dataclass
from datetime import date, time
from typing import Callable, Protocol

class InputError(ValueError):
    pass

class Clarification(ValueError):
    pass

class RetryableError(Exception):
    pass

@dataclass(frozen=True)
class Context:
    run_id: str
    request_version: int
    request: dict
    feedback: dict
    previous_plan: dict | None
    rejected_plans: list[list[str]]

class Retrieval(Protocol):
    def retrieve(self, context: Context, *, previous: dict | None,
                 needs: list[dict] | None) -> dict: ...

class Planning(Protocol):
    def plan(self, context: Context, data: dict, *,
             progress: Callable[[str], None]) -> dict: ...

FIELDS = {
    "date_start", "date_end", "earliest_start", "latest_end", "budget_cents",
    "film_count", "genres", "genre_mode", "transport", "buffer_minutes",
    "required_titles", "excluded_titles", "excluded_genres", "notes",
}
TRANSPORTS = {"auto", "walk", "transit", "taxi"}

def normalize(raw: dict) -> dict:
    if not isinstance(raw, dict) or raw.keys() - FIELDS:
        raise InputError("需求包含未知字段。")
    req = dict(raw)
    try:
        start = date.fromisoformat(req.get("date_start") or "")
        end = date.fromisoformat(req.get("date_end") or start.isoformat())
    except (TypeError, ValueError) as exc:
        raise InputError("请选择有效的日期或日期范围。") from exc
    if end < start:
        raise InputError("结束日期不能早于开始日期。")
    req.update(date_start=start.isoformat(), date_end=end.isoformat())
    for key in ("earliest_start", "latest_end"):
        value = req.get(key)
        try:
            req[key] = time.fromisoformat(value).strftime("%H:%M") if value else None
        except (ValueError, TypeError) as exc:
            raise InputError("请填写有效的时间。") from exc
    if req["earliest_start"] and req["latest_end"] and req["earliest_start"] >= req["latest_end"]:
        raise InputError("最晚结束时间必须晚于最早开始时间。")
    for key, minimum in (("budget_cents", 0), ("film_count", 1), ("buffer_minutes", 0)):
        value = req.setdefault(key, None)
        if value is not None and (type(value) is not int or value < minimum):
            raise InputError(f"{key} 必须是大于或等于 {minimum} 的整数。")
    for key in ("genres", "required_titles", "excluded_titles", "excluded_genres"):
        value = req.setdefault(key, [])
        if not isinstance(value, list) or any(not isinstance(x, str) or not x.strip() for x in value):
            raise InputError(f"{key} 必须是有效的文字列表。")
        req[key] = list(dict.fromkeys(x.strip() for x in value))
    if req.setdefault("transport", "auto") not in tuple(TRANSPORTS):
        raise InputError("请选择有效的交通方式。")
    if req.setdefault("genre_mode", "prefer") not in ("prefer", "only"):
        raise InputError("请选择有效的类型偏好。")
    if not isinstance(req.setdefault("notes", ""), str):
        raise InputError("补充要求必须是文字。")
    if set(req["required_titles"]) & set(req["excluded_titles"]):
        raise InputError("同一部电影不能同时设为必看和排除。")
    return req
