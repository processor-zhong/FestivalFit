# Agent 接口与交接

Orchestrator 接受结构化表单，管理任务、上下文、人工介入和活动事件。检索负责人实现网上查询，规划负责人提供完成可行性验证的方案。排片及验证的实现方式由负责组员选择。

## 在本地接入适配器

```python
from festivalfit.api import handler_for
from festivalfit.orchestrator import Orchestrator
from festivalfit.storage import Store

service = Orchestrator(Store("festivalfit.sqlite3"), retrieval, planning,
                       parser=feedback_parser, mode="live")
# 将 handler_for(service) 传给 ThreadingHTTPServer。
```

`mode` 记录在会话和每轮任务中。联调页面以离线演示为入口，接入真实模块时需相应更新页面固定文案。

适配器同步返回 JSON 可序列化对象。单次调用超时后，其结果会被忽略。适配器自身应设置网络超时并允许并发调用，超时的工作线程只能等待其自然结束。`RetryableError` 表示允许有限重试的临时错误。

## 需求和对话上下文

`Context` 在每轮固定，含 `run_id`、`request_version`、结构化 `request`、保留或替换场次的 `feedback`、引用的 `previous_plan` 和已拒绝的 `rejected_plans`。历史方案采用独立 ID。需求字段定义见 `festivalfit/contracts.py`。

日期按新加坡时间解释；金额用 SGD 分。单日的起止日期相同，范围包含首尾。空预算、数量、时间或缓冲以 `null` 传递，交通未指定以 `auto` 传递。自动数量、交通方式及缓冲由组员共同确认。规划结果应展示实际采用的交通方式和缓冲。

反馈解析器目前是可替换的 `parser(text) -> dict`。解析结果可返回 `intent`（`revise`、`explain`、`compare`、`restore_budget`），可选 `patch`，以及 `plan_index`、`slot`、`action` 或 `reject_all`。编号从 1 开始。模型接入时建议向解析器提供必要的当前需求和方案引用，并验证输出结构；执行依据仍由 Orchestrator 的版本化状态维护。

## 检索接口

真实模式根据用户日期和条件在线搜索影院场次，优先从影院官网查证。可先评估 [Shaw Theatres 排片页](https://shaw.sg/Showtimes)和 [Filmhouse 影片列表](https://filmhouse.sg/films/)。项目没有预先存储的真实影片或场次数据库；本地固定样例用于离线联调。请返回原始链接、查询时间及实际覆盖范围。

调用 `retrieve(context, *, previous, needs)`。首次调用 `previous` 和 `needs` 为 `None`。补查返回合并后的完整数据快照，保留旧有场次及已查路线，并更新版本。最小示例：

```json
{
  "version": "data-2",
  "screenings": {
    "F01": {"title": "黑球", "genre": "剧情", "date": "2026-12-05",
            "start": "17:30", "end": "19:05", "venue": "影院 A",
            "address": null, "price_cents": 1800, "poster_url": null,
            "source_url": null, "availability": "库存未确认"}
  },
  "routes": {"A:B": 25},
  "scope": "固定模拟场次",
  "queried_at": "2026-11-30T12:00:00Z"
}
```

示例路线键供离线联调使用。真实路线需要区分出发日期及时间、方向和交通方式，记录来源与查询时间。没有路线时保留缺失状态。真实海报与场次链接使用绝对 HTTP(S) URL。

## 规划接口

调用 `plan(context, data, *, progress)`。可用 `progress(message)` 汇报实际发生的动作或发现。向前端提供简短的可公开文字。

| 状态 | 数据与调度 |
|---|---|
| `PLAN_READY` | 必须有匹配的 `request_version`、`data_version` 和 `plans`。每项含 `screening_ids`、`verified: true`、`total_price_cents`、`reason`、`validation_summary`。可包含 `title`、`source_scope`、`queried_at` 和 `transfers`。 |
| `NEED_INFORMATION` | 返回 `needs`，例如 `[{"kind":"route","from":"A","to":"B","depart_at":"2026-12-05T19:05:00+08:00","mode":"transit"}]` |
| `NO_PLAN_FOUND` | 提供原因；有明确补查项可携带 `needs` |
| `INFEASIBLE` | 必须提供有依据的 `message` 和证明判断所覆盖的 `scope` |
| `ERROR` | 提供 `message`，可标记 `retryable: true` |

`transfers` 每段的页面字段是 `from`、`to`、`mode`、`minutes`、`buffer_minutes`、`margin_minutes`。Orchestrator 校验消息形状、版本及场次 ID 是否存在，方案是否可行由规划模块确认。已有拒绝记录与重复结果会在展示前过滤。

## 前端 API

- `POST /api/sessions` 创建对话。
- `GET /api/sessions/{sid}` 读取快照，包括版本、消息、任务及事件。
- `POST /api/sessions/{sid}/runs` 提交 `request`，可带幂等键 `request_id`。
- `POST /api/sessions/{sid}/messages` 提交 `text` 和可选 `plan_id`。
- `GET /api/sessions/{sid}/runs/{rid}/events` 订阅 SSE；支持 `Last-Event-ID`。
- `POST /api/sessions/{sid}/runs/{rid}/answers` 提交 `question_id`、`version`、`patch`。
- `POST /api/sessions/{sid}/runs/{rid}/cancel` 请求取消。

## 供其他负责人评估的方案

- **覆盖范围与路线成本**：首轮查询相关场次和准确分店。根据有希望的组合批量补查路线，复用有效记录，并报告来源范围。
- **排片成功率**：以相同需求、候选与路线比较 LLM 直接排片、校验后有限修订和工具辅助。分别报告有解通过率及无解识别率。
- **免费工具与运行时间**：小规模可试 Python 枚举，候选规模和约束增加后可试本地 OR-Tools CP-SAT。记录求解、外部检索与模型耗时，以及调用次数。排片工具本身的费用与模型、地图服务费用分别计算。
- **数据不足**：缺少决定可行性的字段时返回具体补查项。查询失败、样本覆盖不足及达到时限应与已证实无解区分。
- **刷新与替代**：售罄后刷新票务，传回旧方案，在仍满足需求时优先保留用户明确固定的场次。
