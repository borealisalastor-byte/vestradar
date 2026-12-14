# 部署说明（Windows 本机）

本文对应一次实际部署：项目放在 `C:\path\to\vestradar`，作为 Windows 用户级服务在后台运行，看板地址 `http://127.0.0.1:8765`。

## 一、目录结构

```
C:\path\to\vestradar\
├─ vestradar\            源码（已用 pip install -e 安装）
├─ config.json           本机配置（watchlist、阈值、端口、Finnhub 配置项）
├─ scripts\
│  ├─ start.bat          启动并打开浏览器
│  ├─ service-start.bat  仅后台启动（开机自启调用这个）
│  ├─ stop.bat           停止服务
│  ├─ status.bat         查看状态与健康接口
│  └─ ensure-running.bat 已运行则不重复启动
├─ logs\
│  ├─ service.out.log    标准输出
│  └─ service.err.log    错误输出
├─ data\replay\          离线回放数据
└─ runtime\              预留
```

## 二、启停方式

| 操作 | 方式 |
| --- | --- |
| 启动 + 打开看板 | 双击桌面「Vest 雷达」，或 `scripts\start.bat` |
| 仅后台启动 | `scripts\service-start.bat` |
| 停止 | `scripts\stop.bat` |
| 查看状态 | `scripts\status.bat`（带 `/api/health` 返回） |
| 命令行方式 | `python -m vestradar serve --port 8765 --open` |

开机自启：启动文件夹已放置 `Vest radar.lnk`（`%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup`），登录后自动后台拉起，窗口为最小化。

## 三、端口与访问范围

- 默认只监听 `127.0.0.1:8765`，**局域网内其他设备访问不到**，这是刻意的安全默认值。
- 需要手机/平板同看时，把 `config.json` 的 `server.host` 改成 `0.0.0.0`，并在 Windows 防火墙放行该端口；注意此时同网段任何人可访问。
- 改端口：改 `config.json` 的 `server.port` 与 `scripts\ensure-running.bat` 里的 `8765`（两处要一致）。

## 四、Finnhub key（可选）

已用 `setx FINNHUB_API_KEYS "<key>"` 写入**用户级环境变量**（不是文件，仓库与配置里都不含 key）。

- 只影响「交叉校验」：没有 key 时该功能显示“未配置”，行情主链路照常工作。
- 新开终端或重新登录后才生效；若当前会话未生效，可临时 `set FINNHUB_API_KEYS=<key>`。
- 更换/吊销：`setx FINNHUB_API_KEYS "" ` 清空，然后去 Finnhub 后台重置 key。
- 想多 key 轮换：`setx FINNHUB_API_KEYS "key1,key2"`。

## 五、日志与排查

| 现象 | 先看 | 处理 |
| --- | --- | --- |
| 打不开页面 | `scripts\status.bat` | 未运行则启动；端口被占则改端口 |
| 页面空数据 | `logs\service.err.log` | 多为网络/接口变更；无网时用 `--replay` 验证程序本身 |
| 交叉校验一直“未配置” | `echo %FINNHUB_API_KEYS%` | 未生效则重开终端或 `setx` 后重新登录 |
| 启动脚本报 `'wershell' is not recognized` | 脚本行尾 | 已修为 CRLF；如自行编辑过，保持 CRLF |
| 提示找不到 `vestradar` 模块 | 解释器路径 | 见下方「依赖」 |

## 六、依赖与解释器

零第三方依赖，但**需要一个 Python 3.13 解释器**（3.9+ 亦可）。`scripts\ensure-running.bat` 直接用 PATH 里的 `python`：

```
python -m vestradar serve --port 8765
```

如果后台启动时找不到解释器（例如 PATH 里只有 Windows Store 的占位 `python.exe`），把该脚本里的 `'python'` 换成解释器的绝对路径，例如：

```
C:\path\to\python.exe
```

## 七、升级方法

```bat
cd /d C:\path\to\vestradar
scripts\stop.bat
:: 覆盖源码后
python -m pip install -e . --no-deps
rmdir /s /q vestradar\__pycache__
scripts\service-start.bat
```

升级后务必清 `__pycache__`，否则可能加载旧字节码（本次部署就踩到过：改了源码但版本号仍显示旧值）。

## 八、安全与边界

- 看板无登录，仅本机可访问；不要把 `host` 改成 `0.0.0.0` 后长期暴露在公网。
- 无下单、无账户接入能力；所有信号与点位都是公开行情的机械计算结果。
- 免费行情源有 1–3 秒延迟，不构成投资建议。