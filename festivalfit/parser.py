"""Offline feedback parsing. A model-backed parser can implement the same callable."""
import re
from decimal import Decimal

from .contracts import Clarification

def parse_feedback(text: str) -> dict:
    if re.search(r"为什么|推荐理由|why", text, re.I) and not re.search(r"改成|换|重新", text):
        return {"intent": "explain"}
    if re.search(r"比较|对比|区别|compare", text, re.I):
        return {"intent": "compare"}
    if re.search(r"(上一版|上一次|之前的|原来).{0,4}预算", text):
        return {"intent": "restore_budget"}
    budget = re.search(r"预算.{0,12}?(?:S\$|\$)?\s*(\d+(?:\.\d{1,2})?)(?![\d.])", text, re.I)
    genres = re.search(r"(?:不要|排除|不看)(恐怖|悬疑|剧情|喜剧|动作|科幻)(?:片)?", text)
    title = re.search(r"(?:不要|排除|不看)《([^》]+)》", text)
    slot = re.search(r"第([一二三123])(?:场|部)", text)
    plan = re.search(r"方案\s*([一二三123])", text)
    positions = {"一": 1, "二": 2, "三": 3, "1": 1, "2": 2, "3": 3}
    if slot and re.search(r"换|不喜欢|保留", text):
        return {"intent": "revise", "slot": positions[slot[1]],
                "action": "keep" if "保留" in text and "不保留" not in text else "replace",
                "plan_index": positions[plan[1]] if plan else None}
    if budget:
        return {"intent": "revise", "patch": {"budget_cents": int(Decimal(budget[1]) * 100)}}
    if genres or title:
        return {"intent": "revise", "exclude_genre": genres[1] if genres else None,
                "exclude_title": title[1] if title else None}
    if re.search(r"重新推荐|重新规划|都不满意|换个方案", text):
        return {"intent": "revise", "reject_all": "都" in text}
    raise Clarification("请说明想改哪一项，例如「预算改成 S$30」「第 2 部换一部」，或在配置面板修改条件。")
