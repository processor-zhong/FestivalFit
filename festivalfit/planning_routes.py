"""成员 C：生成跨影院路线补查请求。"""

from datetime import datetime, timedelta, timezone


SGT = timezone(timedelta(hours=8))


def collect_route_needs(request, combinations, data):
    """返回缺失路线请求，不判断最终方案是否可行。

    使用成员 B 的 venue_id、routes、route_details 格式。
    同一次快照中已查询失败的路线不重复请求。
    """
    screenings = data.get("screenings", {})
    routes = data.get("routes", {})
    details = data.get("route_details", {})

    mode = request.get("transport") or "auto"
    if mode == "auto":
        # 与 B 当前实现一致，后续由全组确认默认策略。
        mode = "transit"

    needs = []
    seen = set()

    for combination in combinations:
        ids = combination["screening_ids"]

        for previous_id, next_id in zip(ids, ids[1:]):
            previous = screenings[previous_id]
            following = screenings[next_id]

            source = previous.get("venue_id")
            destination = following.get("venue_id")

            # 缺少影院 ID 时不能猜测，后续交校验器报告。
            if not source or not destination:
                continue

            if source == destination:
                continue

            end_at = datetime.fromisoformat(
                previous["date"] + "T" + previous["end"]
            ).replace(tzinfo=SGT)

            if previous.get("ends_next_day"):
                end_at += timedelta(days=1)

            start_at = datetime.fromisoformat(
                following["date"] + "T" + following["start"]
            ).replace(tzinfo=SGT)

            # 已经重叠的组合无需再花请求查询通勤。
            if start_at < end_at:
                continue

            key = (
                f"{source}:{destination}"
                if mode == "transit"
                else f"{source}:{destination}@{mode}"
            )

            detail = details.get(key, {})
            for historical in data.get("route_history", []):
                if (historical.get("from") == source and historical.get("to") == destination
                        and historical.get("mode") == mode
                        and historical.get("depart_at") == end_at.isoformat()):
                    detail = historical
                    break

            # B 当前按影院对和交通方式保存路线。
            if key in routes:
                # 离线固定路线可复用；在线路线核对出发时间。
                if not detail:
                    continue

                same_departure = (
                    detail.get("depart_at") == end_at.isoformat()
                )
                fixed_route = (
                    detail.get("source") == "offline-fixture-routes"
                )

                if detail.get("status") == "ok":
                    if same_departure or fixed_route:
                        continue

            # 同时段已查询过但失败，不重复制造补查循环。
            if (
                detail.get("depart_at") == end_at.isoformat()
                and detail.get("status") in {
                    "not_found",
                    "error",
                    "no_provider",
                    "invalid_need",
                }
            ):
                continue

            signature = (
                source,
                destination,
                end_at.isoformat(),
                mode,
            )

            if signature in seen:
                continue

            seen.add(signature)
            needs.append({
                "kind": "route",
                "from": source,
                "to": destination,
                "depart_at": end_at.isoformat(),
                "mode": mode,
            })

    return needs
