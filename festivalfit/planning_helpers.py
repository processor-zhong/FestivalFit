"""成员 C：规划前的候选筛选工具。"""

from datetime import date, time


def filter_screenings(request, screenings):
    """返回候选、明确排除项和数据不足项。"""
    candidates = {}
    excluded = {}
    incomplete = {}

    for screening_id, film in screenings.items():
        reasons = []
        missing = []

        # 检查日期和起止时间。
        try:
            film_date = date.fromisoformat(film["date"])
            start = time.fromisoformat(film["start"])
            end = time.fromisoformat(film["end"])

            if not (
                date.fromisoformat(request["date_start"])
                <= film_date
                <= date.fromisoformat(request["date_end"])
            ):
                reasons.append("日期不在要求范围内")

            # 第一版暂不支持跨午夜场次。
            if end <= start:
                missing.append("跨午夜场次暂不支持")
            else:
                earliest = request.get("earliest_start")
                latest = request.get("latest_end")

                if earliest and start < time.fromisoformat(earliest):
                    reasons.append("早于最早开场时间")

                if latest and end > time.fromisoformat(latest):
                    reasons.append("晚于最晚散场时间")

        except (KeyError, TypeError, ValueError):
            missing.append("日期或起止时间缺失或格式错误")

        title = film.get("title")
        if not isinstance(title, str) or not title.strip():
            missing.append("片名缺失")
        elif title in request.get("excluded_titles", []):
            reasons.append("影片被用户排除")

        # 当前仓库使用 genre 字符串。
        genre = film.get("genre")
        genre_known = isinstance(genre, str) and bool(genre.strip())

        excluded_genres = request.get("excluded_genres", [])
        preferred_genres = request.get("genres", [])
        only_selected = request.get("genre_mode") == "only"

        if genre_known:
            if genre in excluded_genres:
                reasons.append("类型被用户排除")
            if only_selected and preferred_genres:
                if genre not in preferred_genres:
                    reasons.append("不满足限定类型")
        elif excluded_genres or (only_selected and preferred_genres):
            missing.append("类型未知，无法检查类型限制")

        price = film.get("price_cents")
        price_known = type(price) is int and price >= 0
        budget = request.get("budget_cents")

        if not price_known:
            missing.append("票价未知或格式错误")
        elif budget is not None and price > budget:
            reasons.append("单场票价已超过总预算")

        # availability 的具体枚举仍需与 B、D 统一。
        availability_code = film.get("availability_code")
        availability = film.get("availability")

        if (
            availability_code == "sold_out"
            or availability in ("sold_out", "??", "???")
        ):
            reasons.append("?????")

        if reasons:
            excluded[screening_id] = reasons
        elif missing:
            incomplete[screening_id] = missing
        else:
            candidates[screening_id] = film

    return {
        "candidates": candidates,
        "excluded": excluded,
        "incomplete": incomplete,
    }
def build_combinations(request, candidates, *, feedback=None,
                       rejected_plans=None, auto_count=2):
    """生成初步候选组合，不代表已通过最终校验。"""
    from itertools import combinations

    feedback = feedback or {}
    rejected_plans = rejected_plans or []

    count = request.get("film_count")
    if count is None:
        # 暂定策略：自动推荐两场，需与 A 确认。
        count = auto_count

    budget = request.get("budget_cents")
    required_titles = set(request.get("required_titles", []))
    keep_ids = set(feedback.get("keep_ids", []))
    replace_ids = set(feedback.get("replace_ids", []))
    rejected_sets = {frozenset(ids) for ids in rejected_plans}

    results = []

    for selected in combinations(candidates, count):
        ids = sorted(
            selected,
            key=lambda sid: (
                candidates[sid]["date"],
                candidates[sid]["start"],
                sid,
            ),
        )
        id_set = set(ids)
        films = [candidates[sid] for sid in ids]
        titles = [film["title"] for film in films]

        # 第一版默认不重复观看同一影片。
        if len(set(titles)) != len(titles):
            continue

        if not required_titles.issubset(set(titles)):
            continue

        if not keep_ids.issubset(id_set):
            continue

        if replace_ids & id_set:
            continue

        if frozenset(ids) in rejected_sets:
            continue

        total = sum(film["price_cents"] for film in films)
        if budget is not None and total > budget:
            continue

        results.append({
            "screening_ids": ids,
            "total_price_cents": total,
        })

    return results
def rank_combinations(request, combinations, screenings,
                      previous_plan=None):
    """按保留旧场次、类型偏好、总价排序，不代替最终校验。"""
    old_ids = set(
        (previous_plan or {}).get("screening_ids", [])
    )
    preferred_genres = set(request.get("genres", []))

    def sort_key(plan):
        ids = plan["screening_ids"]

        # 原计划中有多少场次没有保留下来。
        replacements = len(old_ids - set(ids))

        # 匹配偏好类型的场次数，越多越优先。
        genre_matches = sum(
            screenings[sid].get("genre") in preferred_genres
            for sid in ids
        )

        return (
            replacements,
            -genre_matches,
            plan["total_price_cents"],
            tuple(ids),
        )

    return sorted(combinations, key=sort_key)
