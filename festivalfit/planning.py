"""成员 C：观影规划与重排模块。"""

from .planning_helpers import (
    filter_screenings,
    build_combinations,
    rank_combinations,
)
from .planning_routes import collect_route_needs
from .planning_validation import validate_candidate


class FestivalPlanning:
    def __init__(self, validator=None):
        self.validator = (
            validator if validator is not None else validate_candidate
        )

    def plan(self, context, data, *, progress):
        request = context.request
        screenings = data.get("screenings", {})

        progress("规划模块已收到需求和场次数据。")

        if not screenings:
            return {
                "status": "NO_PLAN_FOUND",
                "message": "当前数据中没有可用于规划的场次。",
            }

        filtered = filter_screenings(request, screenings)

        progress(
            f"筛选完成：{len(filtered['candidates'])} 个候选场次，"
            f"{len(filtered['excluded'])} 个已排除，"
            f"{len(filtered['incomplete'])} 个数据不足。"
        )

        combinations = build_combinations(
            request,
            filtered["candidates"],
            feedback=context.feedback,
            rejected_plans=context.rejected_plans,
        )

        progress(f"已生成 {len(combinations)} 个初步候选组合。")

        if not combinations:
            return {
                "status": "NO_PLAN_FOUND",
                "message": (
                    "当前完整字段的候选中未找到满足初步条件的组合；"
                    "这不代表已经证明无解。"
                ),
            }

        combinations = rank_combinations(
            request,
            combinations,
            filtered["candidates"],
            previous_plan=context.previous_plan,
        )

        progress("候选组合已按保留原场次、类型偏好和总价排序。")

        needs = collect_route_needs(
            request,
            combinations,
            data,
        )

        if needs:
            progress(f"发现 {len(needs)} 条需要补查的跨影院路线。")

            return {
                "status": "NEED_INFORMATION",
                "needs": needs,
                "message": "需要补查跨影院路线后继续规划。",
            }

        plans = []
        failures = []

        for combination in combinations:
            ids = combination["screening_ids"]

            try:
                checked = self.validator(context, data, ids)

                if (
                    checked["valid"] is not True
                    or checked["indeterminate"] is not False
                ):
                    failures.append({
                        "screening_ids": list(ids),
                        "errors": checked["errors"],
                        "indeterminate": checked["indeterminate"],
                    })
                    continue

                total = checked["computed_total_cents"]
                if type(total) is not int or total < 0:
                    raise ValueError("校验器未返回有效总价")

                schedule = checked["schedule"]
                transfers = []

                for previous, current in zip(schedule, schedule[1:]):
                    if current["mode"] == "same_venue":
                        continue

                    transfers.append({
                        "from": previous["venue_id"],
                        "to": current["venue_id"],
                        "mode": current["mode"],
                        "minutes": current["transit_min"],
                        "buffer_minutes": current["buffer_min"],
                        "margin_minutes": current["slack_min"],
                    })

                preferred = set(request.get("genres", []))
                matches = sum(
                    bool(set(row["genres"]) & preferred)
                    for row in schedule
                )

                reason = (
                    f"已通过硬约束校验，共 {len(ids)} 场，"
                    f"票价合计 S${total / 100:.2f}。"
                )

                if preferred:
                    reason += f"{matches} 场匹配类型偏好。"

                if request.get("film_count") is None:
                    reason += "本轮自动数量策略为两场。"

                replacements = checked.get("replacement_count")
                if replacements is not None:
                    reason += f"相较原方案替换 {replacements} 场。"

                plans.append({
                    "screening_ids": list(ids),
                    "verified": True,
                    "total_price_cents": total,
                    "reason": reason,
                    "validation_summary": (
                        "D 校验通过：场次、数量、必看片与排除、"
                        "日期时间、库存、预算和换场。"
                    ),
                    "transfers": transfers,
                    "validation": checked,
                })

            except Exception:
                return {
                    "status": "ERROR",
                    "retryable": False,
                    "message": "最终校验执行失败，本轮未交付方案。",
                }

            if len(plans) == 3:
                break

        progress(
            f"最终校验完成：{len(plans)} 个方案通过，"
            f"{len(failures)} 个候选未通过。"
        )

        if plans:
            return {
                "status": "PLAN_READY",
                "request_version": context.request_version,
                "data_version": data["version"],
                "plans": plans,
            }

        return {
            "status": "NO_PLAN_FOUND",
            "message": (
                "当前候选均未通过最终校验，"
                "存在约束冲突或数据不足；尚不能证明全局无解。"
            ),
            "validation_failures": failures,
        }