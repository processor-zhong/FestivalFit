# D 可行性校验与评估交付

本交付依据仓库内的 `FESTIVALFIT_HANDOFF.md` 和 `docs/AGENT_CONTRACTS.md`，
以当前 `festivalfit/` 包、同步 Python 接口、SGD 整数分作为契约。无需安装第三方依赖，
与现有项目一样使用 Python 3.9+。开发分支为 `d-validation`。

本次新增 D 模块及测试，没有修改 A 的调度器、契约、HTTP 服务、模拟适配器或前端。
因此启动原有网页仍然运行原来的模拟验证。C/规划负责人接入 D 后才能把真实校验结果
用于 `PLAN_READY`；本交付不把独立模块完成误称为前端已集成。

## 文件与运行

| 文件 | 职责 |
| --- | --- |
| `festivalfit/validator.py` | 独立重算价格、时序及全部已支持硬约束，返回错误与未知状态 |
| `festivalfit/reference_solver.py` | 有限时间/组合数的完整组合搜索、可行性证明及最小替换参考 |
| `festivalfit/logging_tools.py` | 限定元数据字段的 JSONL 日志和计时器 |
| `festivalfit/evaluation.py` | 独立样例评估、指标汇总、CSV/JSON/JSONL 入口 |
| `data/evaluation/snapshot.json` | 5 场、2 家影院的明确模拟快照，补充机器可读字段 |
| `data/evaluation/cases.json` | 30 个有预期标签的固定案例，包括失败及未知案例 |
| `data/evaluation/README.md` | 手算依据、数据语义和指标口径 |
| `tests/test_validator.py`、`test_reference.py` | 校验边界和枚举证明测试 |
| `tests/test_logging_evaluation.py`、`test_guardrails.py` | 日志、评估入口和不可信文本测试 |

在项目根目录运行：

```sh
python3 -B -m unittest discover -s tests -v
python3 -B -m festivalfit.evaluation --output-dir outputs/d-evaluation
```

评估会生成：

- `evaluation_results.csv`：每个案例的预期、实际结果、错误码、版本、耗时及重排差距；
- `summary.json`：计数、分母、通过率和已观察的耗时/成本数据；
- `run_log.jsonl`：每例的 validation/reference 事件。

CLI 预期全部一致时退出 0，标签不一致时退出 1。可用 `--snapshot`、`--cases`、
`--output-dir` 替换输入输出位置。CSV 和 summary 每次覆盖，JSONL 追加以保留运行轨迹。
`outputs/` 中的运行产物忽略 Git；固定输入和预期标签纳入版本管理。

## 给 C 的校验入口

```python
from festivalfit.validator import validate_plan

result = validate_plan(
    constraints=context.request,
    plan={"screening_ids": proposed_ids,
          "request_version": context.request_version,
          "data_version": data["version"]},
    snapshot=data,
    old_plan=context.previous_plan,
)
```

输入为普通字典，不依赖 Orchestrator，也不调用模型、网络、购票或库存更新工具。
不会修改输入对象。`Context` 的 `request_version` 位于请求外层，调用方若要比较约束版本，
应传入 `constraints={**context.request, "request_version": context.request_version}`。
仅传 `context.request` 不会凭空推断其版本。

最小可运行样例：

```python
import json
from pathlib import Path
from festivalfit.validator import validate_plan
from festivalfit.reference_solver import enumerate_reference

snapshot = json.loads(Path("data/evaluation/snapshot.json").read_text(encoding="utf-8"))
request = {"date_start": "2026-12-05", "date_end": "2026-12-05",
           "film_count": 2, "budget_cents": 4000,
           "required_titles": ["黑球"], "buffer_minutes": 10}
feedback = validate_plan(request, {"screening_ids": ["F01", "F07"]}, snapshot)
assert feedback["valid"] is False
assert any(error["code"] == "TRANSFER_SHORTFALL" and error["shortfall_min"] == 20
           for error in feedback["errors"])
valid = validate_plan(request, {"screening_ids": ["F01", "F09"]}, snapshot)
assert valid["computed_total_cents"] == 4000
assert valid["schedule"][1]["slack_min"] == 5
reference = enumerate_reference(request, snapshot)
assert reference["feasible_count"] == 3
```

### 返回格式

- `valid`：仅在全部已支持检查通过且没有未知项时为 true。
- `indeterminate`：存在缺失、无效或无法支持的决定性事实。可能与已知违规同时存在。
- `checks`：按源数据、ID、数量、重复影片、必看片、排除/类型、日期、时间、库存、预算、
  重叠、通勤、版本和旧方案分组，状态为 passed、failed 或 unknown。
- `errors`：错误码、说明、涉及 ID 和可计算的实际值、要求值、差额。
- `computed_total_cents`：原始票价整数分总和；缺少任一入选价格/记录时为 null。
- `schedule`：从原始数据计算的时间、影院、价格；相邻项增加 `gap_min`、`transit_min`、
  `buffer_min`、`required_gap_min`、`slack_min`、`mode`。兼容别名 `slack_minutes=slack_min`。
- `replacement_count`：有旧计划时为旧 ID 集中被删除的数量；没有旧计划时为 null。
- `request_version`、`data_version`：绑定当前调用的版本元数据。
- `policy`：生效的缓冲值、来源、金额单位和 auto 交通选择规则。

`valid=false, indeterminate=false` 表示确定违反已检查规则；
`valid=false, indeterminate=true` 表示至少有未知项，不能当作无解证明。

### 数据格式与确定性规则

1. 金额用 `price_cents`、`budget_cents`，只接受非负整数，拒绝 bool、浮点和负数。
   不计交通费；票价缺失时即使没有预算也不能输出已验证总价。
2. 原始场次使用 `date/start/end`，也可提供带时区的完整 ISO start/end。
   没有时区的时间按 Asia/Singapore 解释，带偏移的时间先转换到该时区。
   有 `duration_min` 时必须为正整数，并以 start + duration 重算 end；否则使用原始 end。
   不信任提案中的时间或价格。跨午夜必须给出明确日期时间或时长，不推测结束日期。
3. 日期范围含首尾，电影整体必须落在范围内；每日时间窗应用到电影开场当天。
   不支持反向时间窗暗示跨午夜。未指定数量不强加数量要求；非空方案仍是必要条件。
4. 类型偏好不排除影片。`genre_mode=only` 时多种类型任选其一。支持原始单个 `genre`
   或多个 `genres`。排除类型任一匹配即拒绝。硬类型条件需要类型数据。
5. 必看片支持当前的 `required_titles`；另支持显式 `must_watch_movie_ids`。
   默认不重复同一电影，有 `movie_id` 时以其为准，否则回退到规范化标题。
   同名电影只有部分记录带 movie_id 时返回 MOVIE_UNKNOWN，请 B 先澄清身份。
   `allow_repeat_movie=true` 可显式允许重复电影，但不能重复同一个场次。
6. `sold_out` 明确 bool 时以其为准；否则只接受已列出的 available/sold_out/可售/售罄等
   明确状态。`库存未确认`、`模拟库存`、null 均是未知；不会伪装成有票。
7. 优先以 `venue_id` 标识影院分店，否则用 `venue` 原文。不会把“影院 A（模拟）”
   猜测映射成 `A`。检索侧必须保证场次与路线使用一致的稳定分店标识。
8. 跨影院 required_gap = transit + buffer；同影院 required_gap=0，不加跨影院缓冲。
   秒数保留为小数分钟，不取整。间隔等于要求时通过。
9. `buffer_minutes=null` 使用 D 的可披露默认值 10 分钟，显式 0 保持为 0。
   这是 D 的本地默认，不代表团队已最终确认；C 如采用其他默认，应先解析成显式数值。
10. auto 从适用路线中按分钟数最小、再按 mode 排序选一条。结果返回实际 mode，
    不把 `auto` 当成具体交通方式。
11. `notes` 非空返回 UNSUPPORTED_CONSTRAINT，避免遗漏未经解析的自由文本要求。
    A/C 应先解析成可支持字段或明确报告不支持；不能静默清空来绕过限制。
12. 版本标签只在两侧提供时比较，不代替 A 的用户确认/导出鉴权。D 不修改确认状态。

### 路线格式

兼容离线字典：

```json
{"routes": {"A:B": {"minutes": 25, "mode": "transit"}}}
```

真实数据建议使用含方向和有效时段的列表：

```json
{"routes": [{"from": "A", "to": "B", "mode": "transit", "minutes": 25,
             "valid_from": "2026-12-05T19:00:00+08:00",
             "valid_until": "2026-12-05T19:10:00+08:00"}]}
```

时段针对上一场的散场时刻，两端均含边界；也支持精确 `depart_at`。
真实 scope 缺少完整有效时段或精确 depart_at 时返回 TRANSIT_UNKNOWN。
离线 scope 含 demo/模拟时允许无时段的固定路线；旧 `{"A:B":25}` 仅在该离线范围
按公共交通解释，不能用于验证出租车或步行。方向、模式、时间不符、时长负值或缺失
均不当成 0。来源及查询时间由检索提供，D 不验证网站的真实性。

### 错误交接

| 分类 | 错误码 |
| --- | --- |
| 输入/数据 | INVALID_CONSTRAINTS、UNSUPPORTED_CONSTRAINT、INVALID_PLAN、INVALID_OLD_PLAN、DATA_INVALID |
| 场次/身份 | UNKNOWN_SCREENING、DUPLICATE_SCREENING、DUPLICATE_MOVIE、MOVIE_UNKNOWN、VENUE_UNKNOWN |
| 要求 | COUNT_MISMATCH、MUST_WATCH_MISSING、EXCLUDED_TITLE、EXCLUDED_GENRE、GENRE_MISMATCH、GENRE_UNKNOWN |
| 可用性/预算 | SOLD_OUT、AVAILABILITY_UNKNOWN、BUDGET_EXCEEDED、PRICE_UNKNOWN |
| 时间/通勤 | OUTSIDE_WINDOW、ORDER_INVALID、OVERLAP、TRANSFER_SHORTFALL、TRANSIT_UNKNOWN |
| 版本 | STALE_VERSION |

例如 F01 → F07 返回 actual_gap_min=15、required_gap_min=35、shortfall_min=20。
预算错误附 actual_cents、required_cents、excess_cents。C 应根据结构化错误重新组合，
不能改变用户硬约束或将数据未知标成通过。

## 参考枚举

```python
reference = enumerate_reference(request, snapshot, old_plan=old_plan,
                                max_combinations=100000, timeout_seconds=5.0)
```

仅当 `snapshot.complete is True` 时枚举。该标志由数据提供方声明，定义域是该版本快照，
不是整个互联网或未来库存；缺失/false 时返回 indeterminate。

枚举所有指定数量的组合，按真实开场时间排序后校验；未指定数量时遍历全部非空大小。
后者只是参考工具的覆盖方式，不替 C 决定“推荐几场”。默认上限是 100000 个组合、5 秒。

返回 `status` 为 feasible / proven_infeasible / indeterminate，并包含：
`candidate_ids`、`searched_count`、`feasible_count`、`unknown_count`、`search_complete`、
`ranking_complete`、`reference_plan`、`min_replacements`、`scope`、版本、耗时、限制及 reason。

- 完整遍历且没有可行/未知组合，才报告 proven_infeasible。
- 已知某硬约束不成立的组合，即使另有未知项，也可以排除。
- 有可行证据但还有未知组合时，status=feasible，但 ranking_complete=false，
  min_replacements=null，不宣称最优；feasible_count 是已确认的下界。
- 限时/限次数中断时 status=indeterminate、search_complete=false；可能保留已知可行证据。
- `search_complete=true` 只代表组合遍历完成，不能替代数据完整或结果确定。
- 排序先最少替换，再最多类型匹配，再最低票价、最低通勤、最后 ID。
  只有全部相关组合可判断时，才证明 min_replacements。
- 方案注明 source=python_reference。C 生成失败但参考有解时，应记录 planner_failed，
  不能把参考救场算作原规划成功。

枚举器复用同一确定性校验标准。其正确性另由手算案例和边界测试验证，不以“两个模块
都调用同一函数”作为独立正确性证据。未做大规模求解性能承诺。

## 日志与评估边界

`EventLogger(path, request_id=..., data_version=..., constraints_version=...)` 提供
`record(stage, **fields)` 和 `timed(stage, **fields)`。日志字段采用白名单，只接收状态、
ID、错误码、版本、耗时、数量和成本等简单类型；原始消息、payload、提示词、简介、
API Key 字段及异常正文不会写入。多个线程通过同一进程锁追加完整 JSON 行。
不支持跨进程文件锁；传入合法元数据字段/ID 的值仍应由调用方保证不含秘密。
不宣称能从任意字符串中识别全部密钥或全面阻断提示注入。

当前结果衡量固定案例的程序行为，不是在线 Agent 成功率。调用/Token/成本/修订次数
只有案例实际携带测量值才汇总，否则为 null，不能填 0 冒充已测。真实模型实验需要
C 在同模型、同数据下提供一次生成、反馈修订及重排对照的实际输出与遥测，再交给
同一 `evaluate_cases` 评估。A 的需求解析、确认导出、安全权限和恢复不由 D 接管。
