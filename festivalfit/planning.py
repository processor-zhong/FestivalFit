"""成员 C：观影规划与重排模块。"""

from .planning_helpers import (
    filter_screenings,
    build_combinations,
    rank_combinations,
)
from .planning_routes import collect_route_needs


class FestivalPlanning:
    def __init__(self, validator=None):
        self.validator = validator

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

        return {
            "status": "NO_PLAN_FOUND",
            "message": (
                f"已生成 {len(combinations)} 个初步候选组合，"
                "尚未接入最终校验，不能交付为有效方案。"
            ),
        }