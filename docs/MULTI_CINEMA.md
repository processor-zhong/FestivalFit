# 双影院与跨影院路线

## 当前接入范围

- Filmhouse：Golden Mile Tower，沿用已实现的实时查询。
- Shaw：Paya Lebar Quarter（官网 locationId=9），仅普通数字2D厅。
- 不包括Shaw全品牌、IMAX、Dreamers、Lumiere或其他精品厅。
- 两家场次合并后一起规划，不要求每个方案都去两家影院。

Shaw来源为官网公开页面使用的匿名GET接口：
`https://shaw.sg/internal/get_simple_locations`、`get_show_times`及
`api/v2/performances/{id}`、`api/v2/performances/{id}/ticket_types`。
请求头沿用官网公开客户端的`x-api-forward-to: internal`和`x-app: PWSM`。
不登录、不选择座位、不创建订单、不调用支付。

票价仅取匹配该场次的Adult/Standard价格；核对performanceId、分店、片名、
完整日期和开场时间。优惠票、儿童票和其他场次价格均不替代普通成人票。
库存取官网明确的AV/SF/SO状态；未识别状态为未知。
Shaw接口未提供类型，类型保持未知，不能通过需要该信息的硬性类型约束。

Shaw预计散场=公布开场+官网片长+系统预留20分钟（预告/出厅估计）。
20分钟是系统策略，不是官网给出的散场时间保证；网页明确显示“预计”。
普通票价不包括另收的线上交易费。年龄限制资格未自动验证。

## 启动双影院查询（尚未配置路线时）

```powershell
.\.venv\Scripts\python.exe -B -m festivalfit.agent_web --live --shaw
```

网页新建对话后显示Filmhouse + Shaw PLQ。
可查询两家真实影院，但没有路线凭据时跨影院组合不会通过校验。
同影院可行方案仍然可交付，下方官网检索记录显示两家来源。
默认数据库为`festivalfit-multi.sqlite3`，与单影院/离线数据库分开。

## 配置OneMap

官方注册页：https://www.onemap.gov.sg/apidocs/register
官方路线文档：https://www.onemap.gov.sg/apidocs/routing

注册、验证邮箱后，只在本地`.env`填写以下之一：

```dotenv
ONEMAP_TOKEN=本地填写的Token
```

或使用账号方式自动获取Token：

```dotenv
ONEMAP_EMAIL=本地邮箱
ONEMAP_PASSWORD=本地密码
```

不要向聊天或Git提交Token/密码。Gemini Key不能替代OneMap凭据。
官方公共交通接口对日期范围有限制，超范围或查不到时保留未知。

先运行独立测试：

```powershell
.\.venv\Scripts\python.exe -B check_onemap.py --depart "2026-12-05T15:40:00+08:00"
```

成功后启动：

```powershell
.\.venv\Scripts\python.exe -B -m festivalfit.agent_web --live --shaw --onemap
```

路线按方向、交通方式和精确出发时间查询/缓存，缓存最长5分钟。
时长向上取整为分钟，再由D加生效缓冲计算余量。
公交/步行/驾车为接口估计；taxi使用驾车路线，不含叫车等候，不保证路况。
每条不同出发时间的成功或失败记录独立保存在route_history，
兼容保留原routes/route_details字段，避免同一影院对的不同时段互相覆盖。

## 验证与剩余事项

离线测试覆盖Shaw字段核对、优惠与精品票排除、未知数据处理，以及
同一影院对多个出发时间的补查、缓存和D校验，不用伪造路线充当在线证据。

2026-12-02实际读取2026-12-05的Shaw PLQ普通数字2D厅，返回4场
《You Can See Everything》，票价均为1550分，官网状态为AV。
这是一次查询证据，价格/库存/排片可能改变，不是未来保证。

后续已完成OneMap账户配置与真实公共交通实测：2026-12-05 15:40出发，
Filmhouse到Shaw PLQ估计16分钟，实际跨影院方案已通过网页验收。
曾因完整地址定位失败而缺路线，已改为优先提取末尾6位邮编，并补回归测试。
完整最终记录见FINAL_DELIVERY.md；以上结果不是未来库存/交通时间保证。
