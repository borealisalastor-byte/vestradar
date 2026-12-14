# 设计说明

## 一句话

把「64 个永续市场，人盯不过来」压缩成「一张按风险排序的卡片墙」，并且让每个数字都能被解释。

## 目标与非目标

**目标**：本地跑、零依赖、断网可验证；信号可解释、阈值可调；不接账户、不下单。

**非目标**：不是行情终端（不做深度盘口、逐笔）、不是撮合或回测系统、不做持仓管理、不做自动交易。

## 架构

```
symbols.py     64 个品种 → 数据源代码映射（tencent / sina / gate / none）
providers.py   HTTP 抓取 + 三个纯解析函数（parse_tencent / parse_sina / parse_gate）
clock.py       美东时段判定（自算冬夏令时）、北京/美东双时钟、下次开盘倒计时
signals.py     指标计算 + 8 条规则（纯函数，输入快照与采样序列）
engine.py      轮询、维护采样队列、聚合快照、排序、免责声明
config.py      watchlist / 刷新间隔 / 阈值合并与校验
replay.py      离线回放数据源（可由实时快照 + 随机游走生成）
server.py      标准库 HTTP 服务：静态页 + /api/snapshot + /api/meta
web/index.html 单文件看板（自带样式与 JS，无 CDN）
cli.py         snapshot / watch / serve / demo / catalog / selftest / config-init
```

数据流单向：`providers → engine → (render | server) → 用户`。`signals` 与 `clock` 不依赖网络，因此可以单独拿去做策略原型。

## 四个关键取舍

### 1. 零第三方依赖

没有 `requests`、没有 `pandas`、没有 `flask`。HTTP 用 `urllib`，服务用 `http.server`，表格自己对齐（含 CJK 宽度）。代价是代码多一些；好处是：

- 拷到任何一台机器，`python -m vestradar serve` 就能跑，不用装包、不用配镜像
- CI 秒级完成，不存在依赖漂移
- 每个字节的来源都看得见，适合要审计的工具

### 2. 自算美东时间

Windows 不自带 IANA 时区库，`zoneinfo.ZoneInfo("America/New_York")` 在裸机上会抛 `ZoneInfoNotFoundError`——为了一个时区引入 `tzdata` 依赖不值得。因此按美国 DST 规则直接算：**3 月第二个周日 至 11 月第一个周日为 UTC-4，其余 UTC-5**。测试里对春秋两个切换日都有断言。

代价：不建模美国交易所节假日。真实假期会显示「盘中」但实际无成交，`stale` 规则会提示行情时间不动。

### 3. 信号只做算术，不做预测

没有任何「AI 推荐买卖」。规则只有三类输入：价格位置（相对高低点、相对昨收）、成交量变化、杠杆缓冲。这类信号的正确用法是**缩小注意力范围**，不是替代判断。

刻意保留的设计：每条信号必须带触发数字。写不出数字的规则不允许进 `signals.py`。

### 4. 离线回放是一等公民

`data/replay/markets.json` 是 36 帧、21 个品种的合成序列（由一次实时快照 + 随机游走生成）。它让三件事成立：

- `demo` 不联网也能讲清产品
- `selftest` 能在任何环境跑过 7 项端到端检查
- 单元测试不需要 mock 网络

`replay.build_replay()` 可以在行情变动后重新生成基线。

## 看板为什么用 `http.server`

不需要构建、不需要 Node、不需要 CDN。页面是一个 HTML 文件，`fetch('/api/snapshot')` 每 5 秒拉一次。`SnapshotCache` 做单飞缓存：多个标签页同时刷新只会触发一次真实抓取，避免把免费源打到限流。

安全默认值：只监听 `127.0.0.1`，不提供写接口，不做 CORS 放开。

## 风险提示的假设必须写明

`leverage_buffer` 用 `100/杠杆` 估算强平距离，再拿「今日自高点回撤」去比。它假设你在日内高点满杠杆做多——这是一个上界，不是你的真实处境。工具在 CLI 与看板里都写明了这一点，因为把假设当事实正是这类工具最危险的地方。

## 扩展点

**加品种**：`symbols.py` 加一条 `Symbol(...)`，随后 `catalog` 与看板自动包含它。

**加数据源**：写 `Provider` 子类 + 纯解析函数 + 解析测试，注册进 `DEFAULT_PROVIDERS`。

**加规则**：在 `signals.detect` 里追加一段，返回 `Signal(code, level, title, detail)`，`title` 里必须含数字。

**接别的界面**：`/api/snapshot` 的 JSON 是稳定契约，字段见 `engine.Engine.poll()` 的返回结构。

## 已知局限

1. 免费源延迟数秒到十几秒，不适合撮合级用途
2. 加密用现货代理；RTY 用 ETF 代理；PL/BZ 无源
3. 「新高/新低」是监控期内极值，不是历史极值
4. 不建模节假日；不支持盘前竞价数据
5. 无持仓接入，风险提示是上界估计