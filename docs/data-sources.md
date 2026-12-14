# 数据源实测记录

目标：不登录、不申请 key、不付费，能直连就接，接不上就记录原因，不猜测。

测试环境：Windows + git-bash，Python 3.13，直连公网（无代理），测试时间 2026-11-25。

## 结论速览

| 数据源 | 覆盖 | 状态 | 备注 |
| --- | --- | --- | --- |
| 腾讯 `qt.gtimg.cn` | 美股个股、美股 ETF、美股指数 | ✅ 主用 | GBK 编码，单请求可批量，响应 0.16s 左右 |
| 新浪 `hq.sinajs.cn` | CME 期货、外汇、美股、BTC | ✅ 主用 | 必须带 `Referer`，否则返回空 |
| Gate.io `api.gateio.ws` | 加密现货 | ✅ 主用 | 逐对请求，作为永续代理 |
| Finnhub `finnhub.io/api/v1` | 美股/ETF、Binance 加密 | ⚠️ 仅校验 | 需 key；外汇与指数期货不覆盖，日 K 403 |
| 东财 `push2.eastmoney.com` | 全市场 | ❌ 未接入 | 多次 `RemoteDisconnected`，不可靠 |
| Binance / OKX / Coinbase / CoinGecko | 加密 | ❌ 不可达 | DNS 失败或连接被重置 |
| 火币 `api.huobi.pro` | 加密 | ❌ 超时 | |

## 腾讯：`https://qt.gtimg.cn/q=<code1>,<code2>`

- 美股个股/ETF：`usAAPL`、`usIWM`
- 美股指数：`usINX`（标普500）、`usNDX`（纳指100）、`usDJI`（道指）、`usIXIC`（纳指综合）
- 编码：GBK；返回形如 `v_usAAPL="200~苹果~AAPL.OQ~354.07~...";`

字段（`~` 分隔，索引从 0 开始）：`1` 名称、`3` 最新价、`4` 昨收、`5` 今开、`6` 成交量；随后 20 个字段是五档买卖盘；再往后是时间戳、涨跌额、涨跌幅、最高、最低。
解析器不写死索引，而是**先定位时间戳字段**，再取其后 4 个字段——这样美股与 A 股的字段长度差异都能兼容。

单请求可带 40 个代码（本工具的分批大小），再多也没有必要。

## 新浪：`https://hq.sinajs.cn/list=<code1>,<code2>`

必须带 `Referer: https://finance.sina.com.cn`，否则返回空内容。

### 外盘期货 `hf_*`

`hf_ES`、`hf_NQ`、`hf_YM`、`hf_GC`、`hf_SI`、`hf_HG`、`hf_CL`、`hf_NG`

字段（`,` 分隔）：`0` 最新价、`2` 买价、`3` 卖价、`4` 最高、`5` 最低、`6` 时间（北京时间）、`7` 昨收、`8` 开盘、`12` 日期、`13` 名称。

未找到：`hf_RTY`、`hf_PL`、`hf_BZ` 均返回空字符串 → RTY 改用 IWM 代理，PL/BZ 标记为无源。

### 外汇 `fx_s*`

`fx_seurusd`、`fx_sgbpusd`、`fx_susdjpy`、`fx_saudusd`、`fx_susdcad`、`fx_susdchf`、`fx_snzdusd`

字段：`0` 时间、`3` 昨收、`5` 开盘、`6` 最高、`7` 最低、`8` 最新价、`9` 名称、`10` 涨跌幅、`11` 涨跌额。注意 `fx_susdjpy` 是「美元/日元」，在 UI 中标注为「美元/日元」。

### 美股 `gb_*`

`gb_aapl` 等。字段：`0` 名称、`1` 最新价、`2` 涨跌幅、`3` 时间、`4` 涨跌额、`5` 开盘、`6` 最高、`7` 最低、`10` 成交量；昨收由「最新价 − 涨跌额」推得。

### BTC `btc_btcbtcusd`

字段与外汇同构：`3` 昨收、`5` 开盘、`6` 最高、`7` 最低、`8` 最新价。ETH/SOL 在本源上返回空。

## Gate.io：`https://api.gateio.ws/api/v4/spot/tickers?currency_pair=BTC_USDT`

- 返回 JSON 数组，字段含 `last`、`highest_bid`、`lowest_ask`、`high_24h`、`low_24h`、`change_percentage`、`base_volume`
- 昨收由 `last / (1 + change_percentage / 100)` 反推
- 逐对请求（5 个品种 5 次请求），每次约 0.3–0.5s

这是**现货**报价。Vest 的加密是永续，二者存在基差与资金费率影响，工具在 UI 中标注「Gate 现货代理」，不假装是永续价格。

## 为什么不用东方财富

测试期间 `push2.eastmoney.com` 与 `push2his.eastmoney.com`（日 K）多次返回 `RemoteDisconnected: Remote end closed connection without response`。同一网络下 A 股快照曾成功一次，说明不是 DNS 问题，更像限流或反爬策略。作为盯盘工具，主数据源必须稳定，因此不接入，也不作为降级目标。

## 限流与合规

- 工具默认 5 秒一次快照，单次 1–3 个 HTTP 请求，属于温和频率
- 这些端点都是公开行情页使用的接口，本工具只做个人本地查看，不二次分发数据
- 请勿把 `refresh_seconds` 调到 1 秒以下做高频抓取，也不要用于任何再分发或商业用途
- 交易决策与合规责任在你自己，工具不提供任何数据担保

## 加一个新的数据源

1. 在 `vestradar/symbols.py` 的 `Symbol` 里填 `source` 与 `code`
2. 在 `vestradar/providers.py` 写一个 `Provider` 子类，实现 `fetch(items) -> Dict[str, Quote]`
3. 把该 provider 注册进 `DEFAULT_PROVIDERS`
4. 在 `vestradar/samples.py` 存一段真实响应，并补一条解析测试

解析函数必须是纯函数（输入字符串、输出字典），这是能被测试的前提。

## Finnhub（需要 key，实测于 2026-11-25）

用一个自有 key 实测 `/quote` 与相关端点：

| 请求 | 结果 | 说明 |
| --- | --- | --- |
| `/quote?symbol=AAPL` | 200 | `c/d/dp/h/l/o/pc/t` 全字段，价格与腾讯一致到 0.000% |
| `/quote?symbol=NVDA`、`SPY` 等 | 200 | 美股与 ETF 均可用 |
| `/quote?symbol=BINANCE:BTCUSDT` | 200 | 加密用 `BINANCE:<PAIR>` 形式，实时性优于现货代理 |
| `/quote?symbol=OANDA:EUR_USD` | **403** | 免费档无外汇权限 |
| `/quote?symbol=^GSPC` | 200 但正文报错 | "Market data subscription required for CFD indices" |
| `/quote?symbol=ES=F` | 200 但全 0 | 不支持指数期货 |
| `/stock/candle?...&resolution=D` | **403** | 免费档无历史 K 线，日线继续用 Yahoo |
| `/stock/market-status?exchange=US` | 200 | 可判断美股是否开市 |
| 连续 8 次快速请求 | 全部 200 | 未见 429；官方为 60 次/分钟 |

结论：Finnhub 适合当**独立价格校验源**（美股 + 加密），不适合当 41 个美股品种的秒级主源——按 60 次/分钟算，41 个品种一轮就要 41 次，1.5 秒轮询会瞬间打满配额。因此本项目用它做交叉校验，而不是主链路。

key 存放：只从环境变量 `FINNHUB_API_KEYS`（逗号分隔可放多个）或本地 `config.json` 的 `finnhub.keys` 读取，仓库内不留任何真实 key；`config.json` 已在 `.gitignore` 中。
