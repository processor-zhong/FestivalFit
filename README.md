# FestivalFit · group24

Gemini / Google ADK理解需求并选择结构化工具，A调度会话与版本，B查询
Filmhouse Golden Mile Tower、Shaw Paya Lebar Quarter及OneMap，
C生成候选并排序，D独立校验，网页显示最多三个方案及历史。
不购票、不选座、不锁座，服务只监听本机。

## 最终在线版本：安装与启动

已验证：Python 3.11.8、ADK 2.15.1、GenAI 2.34.0。

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-lock.txt
# 仅首次创建；已有.env时不要覆盖
Copy-Item .env.example .env
notepad .env
```

本地填写GOOGLE_API_KEY、GEMINI_MODEL、GOOGLE_GENAI_USE_VERTEXAI=FALSE，
以及ONEMAP_TOKEN，或ONEMAP_EMAIL和ONEMAP_PASSWORD。不要提交真实凭据。
本次模型为gemini-flash-lite-latest，别名可能变化；OneMap Token会过期。

```powershell
.\.venv\Scripts\python.exe -B -m festivalfit.agent_web --live --shaw --onemap
```

打开 http://127.0.0.1:8765 ，点击新对话；Ctrl+C停止。
端口占用时停止旧服务或加`--port 8766`。用`--db`指定独立数据库。

示例（实际日期与场次须仍被官网公布）：

> 2026年12月5日看两部电影，票价预算50新元，必须看Paprika和You Can See Everything，乘公共交通，换场缓冲10分钟。

引用方案后可换第二场；必看片仍继承，可能只能更换同一影片的场次。
修改影片要求时需明确撤销/更改原必看片条件，不能悄悄放宽。

其他模式：省略`--onemap`不查询交通，不能交付跨院组合；
省略`--shaw`只查Filmhouse；不加上述选项为真实Gemini+固定检索数据。
`python -B -m festivalfit.planning_serve`不调用模型；
`festivalfit.api`是最初模拟入口，不是最终在线入口。

## 验收与运行记录

```powershell
.\.venv\Scripts\python.exe -B -m unittest discover -s tests -q
node --check web/app.js
.\.venv\Scripts\python.exe -B -m festivalfit.evaluation --output-dir outputs/final-d-evaluation
# 以下使用真实Gemini，会消耗Token；检索仍是固定样例
.\.venv\Scripts\python.exe -B -m festivalfit.acceptance --live-model
```

2026-12-02：165项单元测试通过；D的30个固定案例标签匹配；
6个真实Gemini验收通过，12次模型响应、13023 Token。
这些是一次有限样本验证，不是总体准确率。费用未测，不以Token推算账单。

网页默认日志`outputs/runtime_metrics.jsonl`记录调用次数、实测Token、
检索/规划耗时和状态，不写原始提示词、响应正文、密钥或远程异常正文。
缺失用量与费用为null。SQLite另外保存对话和历史，仅留本地。
用`--metrics`指定元数据日志路径。

## 范围与限制

- 仅Filmhouse Golden Mile Tower和Shaw PLQ普通数字2D厅；不是全新加坡覆盖。
- 普通成人Standard票价，不含另收交易费、交通费或优惠资格。
- 库存是查询时状态；散场和路线均为估计，不保证实际衔接。
- Filmhouse预计散场含FAQ约10分钟预告；Shaw加系统预留20分钟。
- 类型未知不通过依赖它的硬约束；年龄、字幕、无障碍未全面自动验证。
- C暂不支持跨午夜；自动两场；范围和请求有上限，不承诺全局最优或全网无解证明。
- Learn使用few-shot和反馈上下文，不是模型训练；未实现MCP/A2A/RL。
- 模型只能登记受校验的操作，不能直接写入verified方案；并发过期操作被拒绝。

完整验收、视频及交付清单见 [最终交付说明](docs/FINAL_DELIVERY.md)。
真实数据接入见 [双影院](docs/MULTI_CINEMA.md) 与 [Filmhouse](docs/LIVE_RETRIEVAL.md)。

## 以下为最初的纯模拟版本说明

以下固定案例和启动入口供历史回归演示，不代表当前在线数据与模型状态。

FestivalFit 将一次对话中的观影需求、方案、反馈和执行记录保存在本地。页面提供条件面板、实时活动及每轮最多三个方案。当前使用固定场次、通勤和验证响应，页面标为离线联调。

## 启动

在项目根目录运行，使用 Python 3.9 或以上，无需安装第三方依赖。

```sh
python3 -B -m festivalfit.api
```

浏览器打开 [http://127.0.0.1:8765](http://127.0.0.1:8765)。可使用 `--port` 更改端口，`--db` 更改 SQLite 文件位置。浏览器保存当前对话 ID，刷新或重启服务后可读取历史。服务重启会结束尚在执行的调用，已有结果与等待用户确认的任务可继续查看。

## 试跑

1. 选任意演示日期，其他留空，点击「开始规划」。活动记录会显示检索、规划、补查路线和再次规划。第一方案为 F01 + F09，模拟换场余量 5 分钟。
2. 点击第一方案的「引用这个方案」，发送「第二部换一部」。新一轮保留 F01，替换 F09。展开上一轮可查看旧方案。
3. 发送「预算改成 S$30」或「为什么推荐」。只修改预算会继续规划，询问原因会引用已有方案。
4. 在新对话中填写两部、预算 S$20，可触发人工确认。确认提高到 S$30 后继续，日期与数量会保留。
5. 也可使用「都不满意，重新推荐」。若这轮全部固定组合都已被拒绝，页面会报告样例内没有替代方案。

仅日期必填。演示按选中范围的首日提供固定场次，日期范围的真实覆盖、片名匹配、默认排序和交通选择由接入模块负责。离线文字解析支持上述示例及少量明确措辞，表单可用于其他输入。固定样例没有海报，页面显示占位。真实适配器可提供海报和来源地址。

## 验证

```sh
python3 -B -m unittest discover -s tests -v
node --check web/app.js
```

第二条用于检查浏览器脚本语法，可选。测试使用固定数据，覆盖接口和调度行为。组员接入方式见 [Agent 接口与交接](docs/AGENT_CONTRACTS.md)。产品范围见 [PRD](FESTIVALFIT_PRD.md)。
