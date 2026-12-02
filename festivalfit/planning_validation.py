"""成员 C：连接检索快照与 D 的真实校验器。"""

from copy import deepcopy

from .validator import validate_plan


def prepare_validation_snapshot(data):
    """转换 B 的机器字段，不修改原始快照。"""
    snapshot = deepcopy(data)

    availability_map = {
        "available": "available",
        "selling_fast": "available",
        "sold_out": "sold_out",
        "unknown": "库存未确认",
    }

    for film in snapshot.get("screenings", {}).values():
        code = film.get("availability_code")
        if code in availability_map:
            film["availability"] = availability_map[code]

    # D 支持包含方向、方式和出发时间的路线列表。
    # B 的 route_details 正好包含这些信息。
    route_details = snapshot.get("route_details", {})

    if snapshot.get("route_history"):
        snapshot["routes"] = [dict(detail) for detail in snapshot["route_history"]
                              if detail.get("status") == "ok"]
        return snapshot

    if route_details:
        routes = []

        for detail in route_details.values():
            if detail.get("status") != "ok":
                continue

            minutes = detail.get("minutes")
            if type(minutes) is not int or minutes < 0:
                continue

            if not all(
                detail.get(field)
                for field in ("from", "to", "mode", "depart_at")
            ):
                continue

            routes.append({
                "from": detail["from"],
                "to": detail["to"],
                "mode": detail["mode"],
                "depart_at": detail["depart_at"],
                "minutes": minutes,
            })

        snapshot["routes"] = routes

    return snapshot


def validate_candidate(context, data, screening_ids):
    """调用 D 的校验器，绑定本轮需求和数据版本。"""
    snapshot = prepare_validation_snapshot(data)

    constraints = {
        **context.request,
        "request_version": context.request_version,
    }

    proposal = {
        "screening_ids": list(screening_ids),
        "request_version": context.request_version,
        "data_version": data["version"],
    }

    return validate_plan(
        constraints=constraints,
        plan=proposal,
        snapshot=snapshot,
        old_plan=context.previous_plan,
    )
