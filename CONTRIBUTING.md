# Contributing to vestradar

感谢你有兴趣贡献。先开 issue 对齐方向，再提 PR。

## 开发环境

只要 Python 3.9+，没有任何第三方依赖：

```bash
git clone https://github.com/borealisalastor-byte/vestradar.git
cd vestradar
python -m unittest discover -s tests -v
python -m vestradar selftest
python -m vestradar demo
```

## 什么样的 PR 容易被合并

- **新增数据源**：优先补 PL（铂金）、BZ（布伦特）、加密永续这类缺口；必须附一段真实响应样本与解析测试
- **新增信号规则**：必须给出触发数字、分级依据、以及「什么情况下会误报」的说明
- **修复解析**：上游接口字段变动时，先用 `vestradar/samples.py` 更新样本，再改解析器
- **看板改进**：保持单文件、无 CDN、无构建步骤

## 代码约定

- 只用标准库；引入第三方依赖的 PR 默认不合并
- `providers` 的解析函数必须是**纯函数**（字符串进、字典出），不允许在里面发请求
- 信号规则必须能被单测覆盖到边界（刚好触发 / 刚好不触发）
- 新增中文文案放入 `cli.py` / `render.py` 的映射表，不要散落在逻辑里
- 不要加入任何下单、账户、密钥相关能力，这是产品红线

## 数据与合规

- 不要提高抓取频率到秒级以下，不要并发打同一个源
- 不要在 PR 里提交真实的账户信息、持仓截图或行情数据包
- 新增数据源请在 PR 描述里说明授权与使用条款情况

## 提交前自检

```bash
python -m unittest discover -s tests -v
python -m vestradar selftest
```

## English

Zero third-party dependencies is the product, not a preference. New data sources need a
recorded payload plus a parser test. Signals must carry their trigger numbers. No order
placement, no account access — ever.