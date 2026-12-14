# 安全说明 / Security Policy

## 报告漏洞

发现安全问题请**不要**开公开 issue，用 GitHub 的 [私密安全通告](https://github.com/borealisalastor-byte/vestradar/security/advisories/new) 提交，或者直接给维护者发邮件。请尽量附上复现步骤、版本号（`python -m vestradar --version`）和影响范围。

这是个人维护的本地工具，回复不保证时效，但会尽量在一周内给出结论。

## 密钥处理

- Finnhub key 只从**环境变量 `FINNHUB_API_KEYS`**（多个 key 用逗号分隔）或 **gitignored 的 `config.json`** 读取，不进仓库、不进打包产物。
- 日志、`runtime/`、`logs/` 与本地 `config.json` 都在 `.gitignore` 内，不要为了「方便复现」把它们提交上来。
- 如果 key 曾经出现在截图、日志或 issue 里，请到 Finnhub 后台重置，旧 key 视为已泄露。

## 部署边界

看板由 Python 标准库 `http.server` 提供，**没有任何登录或鉴权**，并且默认只监听 `127.0.0.1`。

- 不要把端口直接映射到公网。需要外网访问时，前面加一层反向代理并配 Basic Auth / IP 白名单，同时走 HTTPS。
- 需要局域网访问时改 `config.json` 的 `server.host` 为 `0.0.0.0`，同网段任何人都能打开页面（只读行情，但会暴露你的自选列表与看板状态）。

## 支持的版本

只对最新 release 提供修复；`0.4.x` 及更早版本请先升级再报告。