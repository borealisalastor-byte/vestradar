"""Command line entry point: ``vestradar <command> [options]``."""

from __future__ import annotations

import argparse
import json
import sys
import threading
import time
from pathlib import Path

from . import __version__, clock, config, engine, news, providers, realtime, render, replay, samples, server
from . import symbols as sym

DISCLAIMER_SHORT = "仅数据提示，不构成投资建议 · 高杠杆可能快速亏损全部保证金"


def _is_tty() -> bool:
    try:
        return bool(sys.stdout.isatty())
    except (ValueError, AttributeError):  # pragma: no cover
        return False


def _use_color(args) -> bool:
    return (not getattr(args, "no_color", False)) and _is_tty()


def _prepare_stdout() -> None:
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is None:
            continue
        try:
            reconfigure(encoding="utf-8", errors="replace")
        except (ValueError, OSError):
            pass


def _build_engine(args):
    cfg = config.load(args.config)
    items, warnings = config.resolve_watchlist(cfg)
    if getattr(args, "symbols", None):
        wanted = [part.strip() for part in args.symbols.split(",") if part.strip()]
        items = [sym.get(name) for name in wanted]
    if getattr(args, "replay", False):
        feed = replay.ReplayFeed(config.replay_path(cfg), loop=True)
        fetch = feed.fetch
        source = "replay"
    else:
        fetch = realtime.fetch_parallel
        source = "live"
    engine_ = engine.Engine(
        items,
        fetch,
        params=cfg.get("signals"),
        history=int(cfg.get("history", 240)),
    )
    return cfg, items, warnings, engine_, source


def cmd_snapshot(args) -> int:
    cfg, items, warnings, engine_, source = _build_engine(args)
    snapshot = engine_.poll()
    if args.json:
        print(json.dumps(snapshot, ensure_ascii=False, indent=2))
        return 0
    if warnings:
        for warning in warnings:
            print("提示：" + warning)
    print(render.render_snapshot(snapshot, color=_use_color(args)))
    if source == "replay":
        print("\n（数据来自离线回放，非实时行情）")
    return 0


def cmd_watch(args) -> int:
    cfg, items, warnings, engine_, source = _build_engine(args)
    interval = max(1.0, float(args.interval or cfg.get("loop_interval_seconds", 3)))
    if warnings:
        for warning in warnings:
            print("提示：" + warning)
    try:
        while True:
            snapshot = engine_.poll()
            if not args.no_clear:
                print("\033[2J\033[H", end="")
            print(render.render_snapshot(snapshot, color=_use_color(args)))
            print(f"\n  每 {interval:g} 秒刷新 · Ctrl+C 退出 · {DISCLAIMER_SHORT}")
            time.sleep(interval)
    except KeyboardInterrupt:
        print("\n已退出监控。")
        return 0


def cmd_serve(args) -> int:
    cfg, items, warnings, engine_, source = _build_engine(args)
    for warning in warnings:
        print("提示：" + warning)
    live_interval = float(args.live_interval or args.refresh or cfg.get("live_interval_seconds", 1.2))
    idle_interval = float(args.idle_interval or cfg.get("idle_interval_seconds", 20.0))
    broadcaster = realtime.Broadcaster(
        engine_,
        live_interval=max(0.5, live_interval),
        idle_interval=max(1.0, idle_interval),
    )
    news_feed = news.NewsFeed(
        api_key=cfg.get("tavily_api_key") or None,
        ttl=float(cfg.get("news_ttl_seconds", news.DEFAULT_TTL)),
    )

    def _news_loop() -> None:
        while True:
            try:
                if not news_feed.enabled:
                    return
                snapshot = broadcaster.snapshot()
                news_feed.refresh(news.symbols_needing_news(snapshot))
            except Exception:  # news must never break the quote pipeline
                pass
            time.sleep(max(60.0, news_feed.ttl / 4.0))

    if news_feed.enabled:
        threading.Thread(target=_news_loop, name="vestradar-news", daemon=True).start()

    keys = config.finnhub_keys(cfg)
    finnhub_provider = (
        providers.FinnhubProvider(keys, per_minute=int(cfg.get("finnhub", {}).get("per_minute", 60)))
        if keys else None
    )
    if finnhub_provider is not None:
        print(f"价格交叉校验：已启用（{len(keys)} 个 Finnhub key，{finnhub_provider.limiter.capacity}/分钟）")

    meta = {
        "generated_by": f"vestradar {__version__}",
        "source": source,
        "catalog": {"total": len(sym.CATALOG), "by_category": sym.summary()},
        "watchlist": [item.id for item in items],
        "disclaimer": engine.DISCLAIMER,
        "disclaimer_en": engine.DISCLAIMER_EN,
        "sessions": {
            kind: clock.describe(kind) for kind in ("equity", "futures", "fx", "crypto")
        },
    }
    server.serve(
        broadcaster,
        meta,
        host=args.host or cfg.get("server", {}).get("host", "127.0.0.1"),
        port=args.port or int(cfg.get("server", {}).get("port", 8765)),
        open_browser=args.open,
        news=news_feed,
        finnhub=finnhub_provider,
    )
    return 0


def cmd_crosscheck(args) -> int:
    cfg, items, warnings, engine_, source = _build_engine(args)
    for warning in warnings:
        print("提示：" + warning)
    keys = config.finnhub_keys(cfg)
    if not keys:
        print("未配置 Finnhub key：请设置环境变量 FINNHUB_API_KEYS，或写进本地 config.json 的 finnhub.keys")
        return 2
    provider = providers.FinnhubProvider(keys, per_minute=int(cfg.get("finnhub", {}).get("per_minute", 60)))
    snapshot = engine_.poll()
    rows = []
    consistent = 0
    checked = 0
    for item in items:
        quote = engine_.quote_for(item.id)
        result = providers.crosscheck(item, quote, provider)
        if not result.get("supported"):
            rows.append([item.id, "—", "—", "不覆盖", "—"])
            continue
        if not result.get("ok"):
            rows.append([item.id, "—", "—", f"失败：{result.get('reason', '')[:18]}", "—"])
            continue
        checked += 1
        if result.get("consistent"):
            consistent += 1
        rows.append(
            [
                item.id,
                f"{result['primary_price']:.4f}" if result.get("primary_price") else "—",
                f"{result['price']:.4f}",
                f"{result['diff_pct']:+.3f}%",
                "一致" if result.get("consistent") else "偏差超阈值",
            ]
        )
    print(f"价格交叉校验（主源 vs Finnhub，阈值 ±{float(cfg.get('finnhub', {}).get('crosscheck_threshold_pct', 0.35)):.2f}%）")
    print(render.table(["品种", "主源价格", "Finnhub", "偏差", "结论"], rows))
    print("")
    print(f"  已校验 {checked} 个，其中 {consistent} 个一致；未覆盖品种请继续用免费源。")
    print("  仅数据核对，不构成投资建议。")
    return 0


def cmd_catalog(args) -> int:
    if args.json:
        print(json.dumps([item.__dict__ for item in sym.CATALOG], ensure_ascii=False, indent=2))
        return 0
    print(f"Vest Markets 可监控品种：{len(sym.CATALOG)} 个，其中有免费数据源 {sym.tradable_count()} 个")
    print("  " + " · ".join(f"{render.CATEGORY_LABELS.get(k, k)} {v}" for k, v in sym.summary().items()))
    print("")
    print(render.render_catalog(sym.CATALOG, color=_use_color(args)))
    print("\n  缺数据源的品种可在 config/symbols.py 中补充代码；PL/BZ 目前无免费连续合约源。")
    return 0


def cmd_samples(args) -> int:
    checks = _selftest_checks(args)
    failures = [name for name, ok, _ in checks if not ok]
    for name, ok, detail in checks:
        print(f"  [{'PASS' if ok else 'FAIL'}] {name} · {detail}")
    print("")
    print(f"自检 {len(checks) - len(failures)}/{len(checks)} 通过（全程离线）")
    return 1 if failures else 0


def _selftest_checks(args):
    checks = []

    # 1) parsers against recorded payloads
    tencent = providers.parse_tencent(samples.TENCENT_US)
    row = tencent.get("usaaple") or tencent.get("usaapl") or next(iter(tencent.values()), None)
    checks.append(("腾讯美股解析", bool(row) and row["last"] == 354.07, f"last={row['last'] if row else None}"))

    futures = providers.parse_sina(samples.SINA_FUTURES)
    es = futures.get("hf_es")
    checks.append(("新浪期货解析", bool(es) and es["last"] == 7167.82 and es["prev_close"] == 7217.5,
                   f"last={es['last'] if es else None}"))

    fx = providers.parse_sina(samples.SINA_FX).get("fx_seurusd")
    checks.append(("新浪外汇解析", bool(fx) and fx["last"] == 1.0944 and round(fx["change_pct"], 2) == -0.18,
                   f"last={fx['last'] if fx else None}"))

    crypto = providers.parse_gate(samples.GATE_BTC, "BTC_USDT")
    checks.append(("Gate 加密解析", bool(crypto) and crypto["last"] == 59202.7, f"last={crypto['last'] if crypto else None}"))

    # 2) session clock
    import datetime as dt

    utc = dt.timezone.utc
    pre = clock.describe("equity", dt.datetime(2026, 11, 25, 14, 0, tzinfo=utc))
    regular = clock.describe("equity", dt.datetime(2026, 11, 26, 15, 0, tzinfo=utc))
    weekend = clock.describe("futures", dt.datetime(2026, 11, 29, 4, 0, tzinfo=utc))
    checks.append(("交易时段判断", pre["phase"] == "pre" and regular["phase"] == "regular" and weekend["phase"] == "weekend",
                   f"pre={pre['phase']} regular={regular['phase']} weekend={weekend['phase']}"))

    # 3) replay end to end
    cfg = config.load(args.config)
    path = config.replay_path(cfg)
    ok_replay = False
    detail = f"{path}"
    try:
        feed = replay.ReplayFeed(path)
        items, _ = config.resolve_watchlist(cfg)
        eng = engine.Engine(items, feed.fetch, params=cfg.get("signals"))
        snapshots = [eng.poll() for _ in range(12)]
        live = snapshots[-1]["totals"]["live"]
        signals = sum(sum(row["signals"].__len__() for row in snap["items"]) for snap in snapshots)
        ok_replay = live > 0 and signals > 0 and "disclaimer" in snapshots[-1]
        detail = f"{live} 个品种有行情，{signals} 条信号，{feed.total_frames} 帧"
    except Exception as exc:
        detail = f"回放失败：{exc}"
    checks.append(("离线回放端到端", ok_replay, detail))

    # 4) signal rules
    from . import signals as sig_mod

    fake_series = [sig_mod.Sample(ts=float(i), last=100.0 + i * 0.5, cum_volume=1000.0 + i * 100.0,
                                  quote_time=f"T+{i}") for i in range(6)]
    quote = providers.Quote("TEST", "测试", "stock", "test", "TEST", last=104.0, prev_close=100.0,
                            open=100.0, high=105.0, low=99.5, change_pct=4.0, volume=1600.0)
    ind = sig_mod.compute_indicators(quote, fake_series, "stock", 5.0)
    found = sig_mod.detect(quote, fake_series, ind, "stock", 5.0, True)
    codes = {item.code for item in found}
    checks.append(("信号规则触发", {"rapid_move", "new_high"} <= codes, f"触发 {sorted(codes)}"))

    return checks


def cmd_config_init(args) -> int:
    path = Path(args.path or "config.example.json")
    config.save_template(path)
    print(f"已生成配置模板：{path.resolve()}")
    return 0


def cmd_demo(args) -> int:
    args.replay = True
    return cmd_snapshot(args)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="vestradar",
        description="Vest Markets 永续合约实时监控：免密钥行情 + 可解释信号 + 本地看板",
    )
    parser.add_argument("--version", action="version", version=f"vestradar {__version__}")
    parser.add_argument("--config", default=None, help="配置文件路径（默认自动查找 config.json）")
    parser.add_argument("--no-color", action="store_true", help="关闭 ANSI 颜色")
    sub = parser.add_subparsers(dest="command")

    snapshot = sub.add_parser("snapshot", help="抓取一次并打印结果")
    snapshot.add_argument("--symbols", default=None, help="逗号分隔的品种，如 AAPL,ES,BTC")
    snapshot.add_argument("--replay", action="store_true", help="使用离线回放数据")
    snapshot.add_argument("--json", action="store_true")

    watch = sub.add_parser("watch", help="持续刷新（命令行）")
    watch.add_argument("--symbols", default=None)
    watch.add_argument("--replay", action="store_true")
    watch.add_argument("--interval", type=float, default=None, help="刷新间隔秒数")
    watch.add_argument("--no-clear", action="store_true", help="不清屏，保留历史输出")

    serve = sub.add_parser("serve", help="启动本地看板")
    serve.add_argument("--symbols", default=None)
    serve.add_argument("--replay", action="store_true")
    serve.add_argument("--host", default=None)
    serve.add_argument("--port", type=int, default=None)
    serve.add_argument("--refresh", type=float, default=None, help="兼容旧参数：等价于 --live-interval")
    serve.add_argument("--live-interval", dest="live_interval", type=float, default=None, help="开市时刷新间隔（秒）")
    serve.add_argument("--idle-interval", dest="idle_interval", type=float, default=None, help="休市时刷新间隔（秒）")
    serve.add_argument("--open", action="store_true", help="启动后自动打开浏览器")

    demo = sub.add_parser("demo", help="离线回放演示（不联网）")
    demo.add_argument("--json", action="store_true")

    cross_p = sub.add_parser("crosscheck", help="用 Finnhub 交叉校验免费源价格")
    cross_p.add_argument("--symbols", default=None)
    cross_p.add_argument("--replay", action="store_true")

    catalog = sub.add_parser("catalog", help="列出 64 个品种与数据源映射")
    catalog.add_argument("--json", action="store_true")

    selftest = sub.add_parser("selftest", help="离线自检")
    selftest.add_argument("--config", default=argparse.SUPPRESS)

    init = sub.add_parser("config-init", help="生成配置模板")
    init.add_argument("--path", default=None)
    return parser


COMMANDS = {
    "snapshot": cmd_snapshot,
    "watch": cmd_watch,
    "serve": cmd_serve,
    "demo": cmd_demo,
    "catalog": cmd_catalog,
    "crosscheck": cmd_crosscheck,
    "selftest": cmd_samples,
    "config-init": cmd_config_init,
}


def main(argv=None) -> int:
    _prepare_stdout()
    parser = build_parser()
    args = parser.parse_args(argv)
    if not args.command:
        parser.print_help()
        return 0
    if not hasattr(args, "replay"):
        args.replay = False
    try:
        return COMMANDS[args.command](args)
    except FileNotFoundError as exc:
        print(f"错误：{exc}")
        return 2
    except KeyError as exc:
        print(f"错误：{exc}")
        return 2
    except ValueError as exc:
        print(f"错误：{exc}")
        return 2


if __name__ == "__main__":
    sys.exit(main())