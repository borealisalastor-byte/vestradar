# vestradar

盯住你在 Vest Markets 上真正交易的那 64 个永续市场：免费公开行情、可解释的分级信号、本地网页看板与命令行两种视图，零第三方依赖。

![demo](assets/demo.svg)

[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
[![Python 3.9+](https://img.shields.io/badge/python-3.9%2B-blue.svg)](pyproject.toml)
[![deps](https://img.shields.io/badge/dependencies-0-brightgreen.svg)](pyproject.toml)

> **免责声明**：本工具只把公开行情按固定规则换算成数字提示，**不构成投资建议**，也不接入任何账户或下单接口。高杠杆永续合约可能在很短时间内亏掉全部保证金，任何信号都不能替代你自己的判断和风控。

## 为什么做这个 / Why

Vest Markets 的 64 个市场横跨美股、指数期货、外汇、金属、能源和加密，加密还 7×24 开着，指数最高 75 倍杠杆。人盯不过来，而市面上的盯盘工具通常要求：付费行情、券商客户端、或者干脆只支持 A 股。

这个工具解决三件具体的事：

1. **把「现在该看哪个」排序**：按风险 > 异动 > 关注 > 提示分级，最该看的排最前，不用自己扫 64 行。
2. **每条信号都给出触发数字**：不是「异动」两个字，而是「最近 3 个采样点累计下跌 0.84%」「按 50 倍杠杆，价格反向 2.00% 即触及维持保证金，今日已回撤 0.87%」。
3. **零依赖、断网可跑**：只用 Python 标准库；内置离线回放，没网也能把整条链路跑通并自检。

## 安装 / Install

只需要 Python 3.9+，**不需要装任何第三方包**：

```bash
git clone https://github.com/borealisalastor-byte/vestradar.git
cd vestradar
python -m vestradar selftest     # 离线自检，7 项全过再往下
```

想装成命令也可以：`python -m pip install -e .`，之后可直接用 `vestradar`。

## 快速开始 / Quick Start

```bash
python -m vestradar serve --open            # 启动本地看板并自动打开浏览器（默认 http://127.0.0.1:8765）
python -m vestradar snapshot                # 命令行抓一次，打印表格 + 信号明细
python -m vestradar watch --interval 5      # 命令行持续刷新，Ctrl+C 退出
python -m vestradar snapshot --replay        # 离线回放，不联网
python -m vestradar catalog                 # 列出 64 个品种与数据源映射
python -m vestradar crosscheck              # 用 Finnhub 交叉校验免费源价格（需 key）
python -m vestradar config-init             # 生成 config.example.json
```

Windows 用户可以直接双击 `start.bat`（内部已处理 UTF-8 与目录切换）；git-bash 用 `./start.sh`。

### 只盯你关心的几个

```bash
python -m vestradar serve --symbols AAPL,NVDA,ES,BTC,EUR-USD
```

或在 `config.json` 里写 `watchlist`（支持 64 个品种中的任意 id），默认 21 个。

## 看板长什么样

页面是一个自包含的静态页，由标准库 `http.server` 提供。服务端只有一个轮询线程，通过 **SSE（`/api/stream`）** 把每一帧推给所有打开着的页面：开市 1.2 秒、休市 20 秒自适应，实测整轮抓取约 0.95–1.5 秒，所以页面大约每 1.5 秒刷新一次，且多个标签页只会产生一份请求。

- 顶部：北京时间 / 美东时间、四个市场的时段状态（美股隔夜休市、期货交易中、外汇交易中、加密 7×24）、风险/异动/关注/提示计数
- 卡片：现价、涨跌、日内振幅、日内位置条、量比、杠杆，以及逐条信号与解释
- 卡片左边框颜色即分级：红=风险、黄=异动、蓝=关注
- 底部固定免责声明；支持按类别筛选、只看有信号、暂停刷新、立即刷新

**每张卡片都有「返回建议」按钮**：点一次生成一次，不是自动刷新。生成的是 4–5 分钟持仓口径的策略点位——

- **理想买入/卖出**：以 MA5 为锚的回踩/反弹区间，附「现价是否已在区间」的状态
- **二次买入/卖出**：更深的备用位置
- **止损**：结构位外侧，缓冲按 5 分钟已实现波动与类别下限取大（个股 1%、指数 0.5%、加密 2%）
- **止盈**：结构位与 2.2R 取较远者，盈亏比低于 1.5 时强制推到 1.8R
- 附「价格点位图」：MA5/10/20、日高日低、买卖区、止损、目标与现价同框
- 卡片上标生成时间与失效时间（4 分 45 秒后失效）

规则细节见 [docs/advice-rules.md](docs/advice-rules.md)。

如果配置了 Finnhub key，建议面板里会多一行**交叉校验**：用独立vendor的美股/加密报价和免费源比对，偏差超过 ±0.35% 会提示「以成交价为准」。key 只从 `FINNHUB_API_KEYS` 环境变量或本地 `config.json` 读取，不写进仓库。

接口有四个，方便你自己接别的界面：

```
GET /api/stream        # SSE 实时推送（推荐）
GET /api/advice?id=ES  # 按需生成一份点位建议
GET /api/snapshot      # 当前快照（含指标与信号）
GET /api/meta          # 品种目录、节奏、时段状态、新闻开关、免责声明
```

## 覆盖的 64 个市场

| 类别 | 数量 | 代表品种 | 数据源 |
| --- | --- | --- | --- |
| 美股 / ETF | 41 | AAPL、NVDA、TSLA、COIN、HOOD、IWM | 腾讯 `qt.gtimg.cn`（新浪 `gb_` 备用） |
| 美股指数 | 4 | ES、NQ、YM、RTY | 新浪 `hf_ES/hf_NQ/hf_YM`；RTY 用 IWM 代理 |
| 外汇 | 7 | EUR-USD、GBP-USD、JPY-USD… | 新浪 `fx_s*` |
| 金属 | 4 | GC、SI、HG、PL | 新浪 `hf_GC/hf_SI/hf_HG`；PL 暂无免费源 |
| 能源 | 3 | CL、NG、BZ | 新浪 `hf_CL/hf_NG`；BZ 暂无免费连续合约 |
| 加密 | 5 | BTC、ETH、SOL、HYPE、XRP | Gate.io 现货 `*_USDT`（永续暂无免费源，用现货代理） |

64 个品种里 62 个有可用免费数据源。东财 push2 实测反复断连、Binance/OKX/Coinbase/CoinGecko 本机不可达，因此没有接入——数据源细节与实测记录见 [docs/data-sources.md](docs/data-sources.md)。

## 信号规则

7 条规则、4 个等级，全部可解释、可调阈值（见 [docs/signal-rules.md](docs/signal-rules.md)）。

| 信号 | 触发条件（默认） | 等级 |
| --- | --- | --- |
| 急涨/急跌 | 最近 3 个采样点累计变动 ≥ 0.6% | 关注；≥ 1.08% 升为异动 |
| 放量 | 最新区间成交量是此前均值的 3 倍以上 | 关注；同时涨跌 ≥ 1% 升为异动 |
| 刷新监控期新高/新低 | 现价越过此前采样极值 | 关注；伴随 2 倍以上放量升为异动 |
| 日内振幅异常 | 振幅超过类别阈值（美股 3%、指数 1.2%、外汇 0.6%、加密 4%） | 关注；1.5 倍阈值升为异动 |
| 强平缓冲消耗 | 按平台杠杆估算，反向波动已消耗 ≥ 35% 强平距离 | 关注；≥ 60% 升为风险 |
| 贴近日内高/低点 | 现价位于当日区间 ≥ 90% / ≤ 10% 分位 | 提示 |
| 跳空 | 开盘相对昨收 ≥ 1% | 提示 |
| 行情停滞 | 连续 3 次采样的行情时间完全相同（仅在开盘时段判定） | 提示 |

「强平缓冲」是一个**假设**：按平台公布的杠杆（指数 50x、外汇 75x、个股 5x 等）估算，价格反向 `100/杠杆` 百分比即触及维持保证金，再用「今日自高点回撤」去比。它衡量的是「若你恰好在日内高点满杠杆做多」的处境，不读取你的真实持仓——工具不接账户，也不该接。

## 交易时段

所有判断按**美东时间**，显示同时给出北京时间。冬夏令时按美国规则自己算（Windows 不自带 IANA 时区库，`zoneinfo` 不一定可用）。

| 市场 | 时段 |
| --- | --- |
| 美股 / ETF | 盘前 04:00–09:30、盘中 09:30–16:00、盘后 16:00–20:00（美东），周末休市 |
| 指数 / 金属 / 能源 | 周日 18:00 至周五 17:00（美东），每日 17:00–18:00 结算停歇 |
| 外汇 | 同上（24×5） |
| 加密 | 7×24 |

## 配置

`config.example.json` → 复制成 `config.json` 后按需改：

```json
{
  "watchlist": ["AAPL", "NVDA", "ES", "BTC"],
  "refresh_seconds": 5,
  "signals": { "rapid_move_pct": 0.6, "volume_burst_ratio": 3.0 },
  "server": { "host": "127.0.0.1", "port": 8765 }
}
```

阈值调松紧随你：抓短线就把 `rapid_move_pct` 调到 0.3，做波段就调到 1.5。

## 已知限制

- **加密用现货代理**：Gate.io 没有可直连的永续接口，`BTC_USDT` 现货价格与永续会有基差。
- **RTY 用 IWM 代理**：免费源没有罗素 2000 期货连续合约。
- **PL / BZ 无源**：保持条目但会显示「无行情」，可在 `symbols.py` 里补自定义代码。
- **不建模节假日**：美股假期会按工作日时段判定，属已知偏差。
- **不接账户**：风险提示基于满杠杆假设，不是你的真实持仓风险。
- **免费源有延迟**：实测秒级快照 1–3 秒，不是逐笔；不适合撮合、做市或抢价位。
- **点位的波动假设**：止损/目标按「4–5 分钟持仓 + 当日波动」推算，不读你的真实持仓，也不保证成交；短线滑点可能吃掉大部分止损距离。
- **要更实时必须付费**：见 [docs/realtime-api-guide.md](docs/realtime-api-guide.md)，那里按「免费 / 注册免费额度 / 付费逐笔」列了要申请哪些接口与大致成本。

## 部署到本机（Windows）

一键与服务化部署见 [docs/deployment.md](docs/deployment.md)：后台常驻、开机自启、日志位置、端口与 key 设置、升级步骤。

## 开发与测试

```bash
python -m unittest discover -s tests -v     # 53 项，全程离线
python -m vestradar selftest                # 7 项端到端自检
python -m vestradar demo                    # 回放演示，不联网
```

测试里有真实响应样本（`vestradar/samples.py`），解析、规则边界、时段判断、看板接口、CLI 退出码都覆盖。

## 贡献 / Contributing

欢迎 PR：补数据源（尤其是 PL、BZ、ETH/SOL 之外的加密）、加规则、改看板都行。请先读 [CONTRIBUTING.md](CONTRIBUTING.md)。

## 许可证 / License

MIT © vestradar contributors

---

## English

**vestradar watches the 64 perpetual markets you actually trade on Vest Markets** — 41 US stocks/ETFs, 4 index futures, 7 FX pairs, 4 metals, 3 energy contracts and 5 crypto pairs — using free public quotes, explainable signals and a local dashboard. Zero third-party dependencies.

> **Disclaimer**: mechanical rules over public quotes, **not investment advice**. No account access, no order placement. Leveraged perpetuals can wipe out margin quickly.

### Why

- **Ranked by severity** (risk > alert > watch > info) so you look at the right row first
- **Every signal carries its trigger number**, e.g. "3 samples moved -0.84%" or "50x leverage: 2.00% adverse move hits maintenance margin, 81% already used today"
- **Works offline**: standard library only, plus a recorded replay so the whole pipeline is testable without a network

### Install

```bash
git clone https://github.com/borealisalastor-byte/vestradar.git
cd vestradar
python -m vestradar selftest
```

### Quick start

```bash
python -m vestradar serve --open        # dashboard at http://127.0.0.1:8765
python -m vestradar watch --interval 5  # terminal loop
python -m vestradar snapshot            # one shot
python -m vestradar catalog             # all 64 instruments and their sources
```

### Real-time

The server keeps one polling thread and pushes every snapshot over SSE (`/api/stream`): 1.2s while any market is open, 20s when everything is closed, measured round trip 0.95–1.5s. Each card has a **"Get advice"** button that generates a plan on click for a 4–5 minute holding window: an entry zone around MA5, a second zone deeper, a stop outside structure with a buffer sized to 5-minute realised volatility (never tighter than 1% for stocks), and a target that keeps reward/risk at or above 1.8 when structure gets in the way.

### Sources

Tencent `qt.gtimg.cn` for US stocks and indices, Sina `hq.sinajs.cn` for CME futures, FX, BTC and US stocks, Gate.io spot for crypto, Yahoo chart API for daily bars (MA/ATR). East Money's endpoints were tested and dropped (repeated `RemoteDisconnected`); Binance/OKX/Coinbase/CoinGecko were unreachable from this environment.

### Sessions

Equity: pre 04:00, regular 09:30–16:00, after 16:00–20:00 ET. Futures/FX: Sunday 18:00 to Friday 17:00 ET with a daily 17:00–18:00 break. Crypto: 24/7. DST is computed from the US rule directly, because Windows does not ship an IANA database.

### Limits

Crypto prices are spot proxies; RTY is proxied by IWM; PL and BZ have no free feed; market holidays are not modelled; risk notes assume a full-leverage entry at the session high rather than your real position.