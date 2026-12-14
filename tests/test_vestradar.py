"""Tests: parsers on recorded payloads, rules at their boundaries, offline end to end."""

import datetime as dt
import io
import json
import tempfile
import threading
import unittest
import urllib.request
from contextlib import redirect_stdout
from http.server import ThreadingHTTPServer
from pathlib import Path

from vestradar import clock, config, engine, providers, realtime, replay, signals, symbols
from vestradar import samples, server
from vestradar.cli import main

ROOT = Path(__file__).resolve().parents[1]
UTC = dt.timezone.utc


def _quote(**kwargs):
    base = dict(
        symbol_id="TEST", name="测试", category="stock", source="test", code="TEST",
        last=100.0, prev_close=100.0, open=100.0, high=100.0, low=100.0, change_pct=0.0, volume=1000.0,
    )
    base.update(kwargs)
    return providers.Quote(**base)


def _series(values, volume_step=100.0, start=1000.0, same_time=False):
    out = []
    for i, value in enumerate(values):
        out.append(
            signals.Sample(
                ts=float(i),
                last=value,
                cum_volume=start + i * volume_step,
                quote_time="T+0" if same_time else f"T+{i}",
            )
        )
    return out


class SymbolCatalogTest(unittest.TestCase):
    def test_catalog_has_64_instruments(self):
        self.assertEqual(len(symbols.CATALOG), 64)

    def test_category_breakdown(self):
        self.assertEqual(
            symbols.summary(),
            {"stock": 41, "index": 4, "fx": 7, "metal": 4, "energy": 3, "crypto": 5},
        )

    def test_most_instruments_have_a_free_source(self):
        self.assertGreaterEqual(symbols.tradable_count(), 60)

    def test_rty_is_labelled_as_a_proxy(self):
        self.assertIn("IWM", symbols.get("RTY").note)

    def test_unknown_symbol_raises(self):
        with self.assertRaises(KeyError):
            symbols.get("NOT_A_SYMBOL")

    def test_session_kinds(self):
        self.assertEqual(symbols.get("AAPL").session, "equity")
        self.assertEqual(symbols.get("ES").session, "futures")
        self.assertEqual(symbols.get("EUR-USD").session, "fx")
        self.assertEqual(symbols.get("BTC").session, "crypto")


class ParserTest(unittest.TestCase):
    def test_tencent_us_stock(self):
        row = providers.parse_tencent(samples.TENCENT_US)["usaapl"]
        self.assertAlmostEqual(row["last"], 354.07)
        self.assertAlmostEqual(row["prev_close"], 349.08)
        self.assertAlmostEqual(row["change_pct"], 1.72)
        self.assertAlmostEqual(row["high"], 356.00)
        self.assertAlmostEqual(row["low"], 348.00)
        self.assertIn("2026-11-24", row["quote_time"])

    def test_tencent_index(self):
        row = providers.parse_tencent(samples.TENCENT_INDEX)["usinx"]
        self.assertAlmostEqual(row["last"], 7201.09)
        self.assertAlmostEqual(row["change_pct"], -0.50)

    def test_tencent_empty_payload(self):
        self.assertEqual(providers.parse_tencent('v_pv_none_match="1";'), {})

    def test_sina_futures(self):
        rows = providers.parse_sina(samples.SINA_FUTURES)
        es = rows["hf_es"]
        self.assertAlmostEqual(es["last"], 7167.82)
        self.assertAlmostEqual(es["prev_close"], 7217.5)
        self.assertAlmostEqual(es["open"], 7212.5)
        self.assertAlmostEqual(es["high"], 7224.0)
        self.assertAlmostEqual(es["low"], 7160.0)
        self.assertAlmostEqual(rows["hf_gc"]["last"], 3575.874)

    def test_sina_fx(self):
        row = providers.parse_sina(samples.SINA_FX)["fx_seurusd"]
        self.assertAlmostEqual(row["last"], 1.0944)
        self.assertAlmostEqual(row["change_pct"], -0.18)
        self.assertAlmostEqual(row["prev_close"], 1.0964)

    def test_sina_us_stock_derives_prev_close(self):
        row = providers.parse_sina(samples.SINA_US_STOCK)["gb_aapl"]
        self.assertAlmostEqual(row["last"], 354.07)
        self.assertAlmostEqual(row["prev_close"], 354.07 - 5.99, places=4)

    def test_sina_crypto(self):
        row = providers.parse_sina(samples.SINA_CRYPTO)["btc_btcbtcusd"]
        self.assertAlmostEqual(row["last"], 59233.32)
        self.assertAlmostEqual(row["prev_close"], 59832.0)

    def test_gate_payload(self):
        row = providers.parse_gate(samples.GATE_BTC, "BTC_USDT")
        self.assertAlmostEqual(row["last"], 59202.7)
        self.assertAlmostEqual(row["high"], 60773.3)
        self.assertAlmostEqual(row["change_pct"], -2.17)

    def test_gate_bad_payload(self):
        self.assertIsNone(providers.parse_gate("not json", "BTC_USDT"))

    def test_fetch_all_reports_unsupported_symbols(self):
        quotes = providers.fetch_all([symbols.get("PL")])
        self.assertFalse(quotes["PL"].ok)
        self.assertIn("未找到", quotes["PL"].error)


class ClockTest(unittest.TestCase):
    def test_equity_phases(self):
        cases = {
            dt.datetime(2026, 11, 25, 14, 0, tzinfo=UTC): "pre",
            dt.datetime(2026, 11, 25, 15, 0, tzinfo=UTC): "regular",
            dt.datetime(2026, 11, 25, 21, 0, tzinfo=UTC): "after",
            dt.datetime(2026, 11, 25, 5, 0, tzinfo=UTC): "overnight",
        }
        for moment, expected in cases.items():
            self.assertEqual(clock.describe("equity", moment)["phase"], expected, msg=str(moment))

    def test_futures_closed_on_weekend(self):
        moment = dt.datetime(2026, 11, 29, 4, 0, tzinfo=UTC)  # Saturday 23:00 ET
        self.assertFalse(clock.describe("futures", moment)["open"])

    def test_crypto_always_open(self):
        moment = dt.datetime(2026, 11, 29, 4, 0, tzinfo=UTC)
        self.assertTrue(clock.describe("crypto", moment)["open"])

    def test_dst_flag(self):
        self.assertTrue(clock.is_dst(dt.datetime(2026, 3, 9, 12, tzinfo=UTC)))
        self.assertFalse(clock.is_dst(dt.datetime(2026, 11, 2, 12, tzinfo=UTC)))

    def test_eastern_and_beijing_offsets(self):
        moment = dt.datetime(2026, 11, 25, 5, 0, tzinfo=UTC)
        self.assertEqual(clock.to_eastern(moment).hour, 0)
        self.assertEqual(clock.to_beijing(moment).hour, 13)

    def test_next_open_is_in_the_future(self):
        moment = dt.datetime(2026, 11, 27, 23, 0, tzinfo=UTC)  # Friday 18:00 ET
        opening = clock.next_open("futures", moment)
        self.assertIsNotNone(opening)
        self.assertGreater(opening, moment)

    def test_countdown_text(self):
        self.assertEqual(clock.countdown(0), "已开盘")
        self.assertEqual(clock.countdown(90), "1分")
        self.assertIn("小时", clock.countdown(7200))


class SignalTest(unittest.TestCase):
    def test_indicators_basic(self):
        quote = _quote(last=104.0, high=105.0, low=99.0, prev_close=100.0)
        ind = signals.compute_indicators(quote, _series([100, 101, 102, 103, 104]), "stock", 5.0)
        self.assertAlmostEqual(ind["range_pct"], 6.0)
        self.assertAlmostEqual(ind["position"], 5.0 / 6.0, places=6)
        # window=3 compares the latest price with the sample three steps back (101 -> 104)
        self.assertAlmostEqual(ind["velocity_pct"], (104 / 101 - 1) * 100, places=6)

    def test_rapid_move_triggers_both_directions(self):
        up = signals.compute_indicators(_quote(last=106.0), _series([100, 101, 102, 103, 106]), "stock", 5.0)
        found = {s.code for s in signals.detect(_quote(last=106.0), [], up, "stock", 5.0, True)}
        self.assertIn("rapid_move", found)

        down = signals.compute_indicators(_quote(last=94.0), _series([100, 99, 98, 97, 94]), "stock", 5.0)
        found_down = {s.code for s in signals.detect(_quote(last=94.0), [], down, "stock", 5.0, True)}
        self.assertIn("rapid_move", found_down)

    def test_no_signal_when_flat(self):
        series = _series([100.0] * 6)
        quote = _quote(last=100.0)
        ind = signals.compute_indicators(quote, series, "stock", 5.0)
        codes = {s.code for s in signals.detect(quote, series, ind, "stock", 5.0, True)}
        self.assertEqual(codes, set())

    def test_new_high_needs_history(self):
        series = _series([100, 101, 102, 103])
        quote = _quote(last=104.0, high=104.0)
        ind = signals.compute_indicators(quote, series, "stock", 5.0)
        codes = {s.code for s in signals.detect(quote, series, ind, "stock", 5.0, True)}
        self.assertIn("new_high", codes)

        early = _series([100])
        ind_early = signals.compute_indicators(_quote(last=101.0), early, "stock", 5.0)
        codes_early = {s.code for s in signals.detect(_quote(last=101.0), early, ind_early, "stock", 5.0, True)}
        self.assertNotIn("new_high", codes_early)

    def test_volume_burst_ratio(self):
        series = [signals.Sample(ts=float(i), last=100.0, cum_volume=1000.0 + i * 100.0) for i in range(4)]
        series.append(signals.Sample(ts=9.0, last=100.5, cum_volume=1400.0 + 800.0))
        ind = signals.compute_indicators(_quote(last=100.5), series, "stock", 5.0)
        self.assertGreater(ind["vol_ratio"], 3.0)

    def test_leverage_buffer_scales_with_leverage(self):
        quote = _quote(last=98.0, high=100.0, low=97.0)
        high_lev = signals.compute_indicators(quote, [], "index", 50.0)
        low_lev = signals.compute_indicators(quote, [], "stock", 5.0)
        self.assertGreater(high_lev["leverage_buffer_used"], low_lev["leverage_buffer_used"])
        found = {s.code for s in signals.detect(quote, [], high_lev, "index", 50.0, True)}
        self.assertIn("leverage_buffer", found)

    def test_amplitude_threshold_by_category(self):
        quote = _quote(last=100.0, high=102.0, low=99.5, prev_close=100.0)
        ind = signals.compute_indicators(quote, [], "fx", 75.0)
        codes_fx = {s.code for s in signals.detect(quote, [], ind, "fx", 75.0, True)}
        self.assertIn("amplitude", codes_fx)
        codes_crypto = {s.code for s in signals.detect(quote, [], ind, "crypto", 10.0, True)}
        self.assertNotIn("amplitude", codes_crypto)

    def test_stale_feed_detected_only_when_open(self):
        series = _series([100.0] * 4, same_time=True)
        quote = _quote(last=100.0, quote_time="T+0 · test")
        ind = signals.compute_indicators(quote, series, "stock", 5.0)
        codes_open = {s.code for s in signals.detect(quote, series, ind, "stock", 5.0, True)}
        self.assertIn("stale", codes_open)
        codes_closed = {s.code for s in signals.detect(quote, series, ind, "stock", 5.0, False)}
        self.assertNotIn("stale", codes_closed)

    def test_gap_signal(self):
        quote = _quote(last=102.0, open=103.0, prev_close=100.0)
        ind = signals.compute_indicators(quote, [], "stock", 5.0)
        codes = {s.code for s in signals.detect(quote, [], ind, "stock", 5.0, True)}
        self.assertIn("gap", codes)

    def test_signals_sorted_by_severity(self):
        quote = _quote(last=106.0, high=106.0, low=99.0, prev_close=100.0, change_pct=6.0)
        series = _series([100, 101, 102, 103, 106])
        ind = signals.compute_indicators(quote, series, "stock", 5.0)
        found = signals.detect(quote, series, ind, "stock", 5.0, True)
        levels = [signals.LEVELS[s.level] for s in found]
        self.assertEqual(levels, sorted(levels, reverse=True))


class EngineTest(unittest.TestCase):
    def setUp(self):
        self.config = config.load(ROOT / "config.example.json") if (ROOT / "config.example.json").exists() else config.load()
        self.items, _ = config.resolve_watchlist(self.config)
        self.feed = replay.ReplayFeed(config.replay_path(self.config))

    def test_snapshot_shape(self):
        eng = engine.Engine(self.items, self.feed.fetch)
        snapshot = eng.poll()
        self.assertEqual(snapshot["totals"]["symbols"], len(self.items))
        self.assertGreater(snapshot["totals"]["live"], 0)
        self.assertIn("disclaimer", snapshot)
        self.assertIn("sessions", snapshot)
        self.assertEqual(len(snapshot["items"]), len(self.items))

    def test_items_sorted_by_severity(self):
        eng = engine.Engine(self.items, self.feed.fetch)
        rows = eng.poll()["items"]
        levels = [signals.LEVELS.get(row["top_level"], -1) for row in rows]
        self.assertEqual(levels, sorted(levels, reverse=True))

    def test_replay_produces_signals_over_time(self):
        eng = engine.Engine(self.items, self.feed.fetch)
        total = 0
        for _ in range(10):
            snapshot = eng.poll()
            total += sum(len(row["signals"]) for row in snapshot["items"])
        self.assertGreater(total, 0)

    def test_provider_outage_does_not_crash(self):
        def boom(_items):
            raise RuntimeError("network down")

        eng = engine.Engine(self.items, boom)
        snapshot = eng.poll()
        self.assertEqual(snapshot["totals"]["live"], 0)
        self.assertTrue(all(not row["quote"]["ok"] for row in snapshot["items"]))

    def test_unknown_symbol_in_replay_is_reported(self):
        only = [symbols.get("HYPE")]
        feed = replay.ReplayFeed(config.replay_path(self.config))
        eng = engine.Engine(only, feed.fetch)
        row = eng.poll()["items"][0]
        self.assertFalse(row["quote"]["ok"])


class ConfigTest(unittest.TestCase):
    def test_defaults_are_complete(self):
        cfg = config.load()
        for key in ("watchlist", "refresh_seconds", "server", "signals", "replay"):
            self.assertIn(key, cfg)

    def test_merge_overrides(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.json"
            path.write_text(json.dumps({"watchlist": ["AAPL", "BTC"], "signals": {"rapid_move_pct": 1.2}}), encoding="utf-8")
            cfg = config.load(path)
            self.assertEqual(cfg["watchlist"], ["AAPL", "BTC"])
            self.assertAlmostEqual(cfg["signals"]["rapid_move_pct"], 1.2)
            self.assertIn("volume_burst_ratio", cfg["signals"])

    def test_unknown_symbols_are_warned_not_fatal(self):
        items, warnings = config.resolve_watchlist({"watchlist": ["AAPL", "FOO"]})
        self.assertEqual([item.id for item in items], ["AAPL"])
        self.assertTrue(warnings)

    def test_empty_watchlist_falls_back(self):
        items, warnings = config.resolve_watchlist({"watchlist": []})
        self.assertEqual([item.id for item in items], ["AAPL"])
        self.assertTrue(warnings)

    def test_template_writer(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = config.save_template(Path(tmp) / "config.example.json")
            self.assertIn("watchlist", json.loads(path.read_text(encoding="utf-8")))


class ServerTest(unittest.TestCase):
    def setUp(self):
        cfg = config.load()
        items, _ = config.resolve_watchlist(cfg)
        feed = replay.ReplayFeed(config.replay_path(cfg))
        self.engine = engine.Engine(items, feed.fetch)
        self.broadcaster = realtime.Broadcaster(
            self.engine, live_interval=0.8, idle_interval=2.0
        ).start()
        handler = server.make_handler(
            self.broadcaster, {"disclaimer": "test"}, None, server.AdviceCache(self.broadcaster)
        )
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        self.port = self.httpd.server_address[1]
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.broadcaster.stop()
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=2)

    def _get(self, path):
        with urllib.request.urlopen(f"http://127.0.0.1:{self.port}{path}", timeout=5) as response:
            return response.status, response.read()

    def test_index_page(self):
        status, body = self._get("/")
        self.assertEqual(status, 200)
        self.assertIn("Vest 雷达".encode("utf-8"), body)
        self.assertIn("返回建议".encode("utf-8"), body)

    def test_snapshot_api(self):
        status, body = self._get("/api/snapshot")
        self.assertEqual(status, 200)
        payload = json.loads(body)
        self.assertIn("items", payload)
        self.assertGreater(payload["totals"]["live"], 0)

    def test_meta_api_exposes_cadence_and_news(self):
        status, body = self._get("/api/meta")
        self.assertEqual(status, 200)
        payload = json.loads(body)
        self.assertIn("cadence", payload)
        self.assertFalse(payload["news"]["enabled"])

    def test_sse_stream_delivers_a_frame(self):
        with urllib.request.urlopen(f"http://127.0.0.1:{self.port}/api/stream", timeout=8) as response:
            self.assertEqual(response.headers.get("Content-Type", "").split(";")[0], "text/event-stream")
            found = False
            for _ in range(12):
                line = response.readline()
                if not line:
                    break
                if line.startswith(b"data: "):
                    payload = json.loads(line[6:])
                    self.assertIn("items", payload)
                    found = True
                    break
        self.assertTrue(found, "no SSE frame received")

    def test_advice_api(self):
        status, body = self._get("/api/advice?id=AAPL")
        self.assertEqual(status, 200)
        payload = json.loads(body)
        self.assertEqual(payload["symbol_id"], "AAPL")
        self.assertEqual(len(payload["cards"]), 4)

    def test_unknown_route(self):
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            self._get("/nope")
        self.assertEqual(ctx.exception.code, 404)


class CliTest(unittest.TestCase):
    def _run(self, argv):
        buffer = io.StringIO()
        with redirect_stdout(buffer):
            code = main(argv)
        return code, buffer.getvalue()

    def test_snapshot_json_with_replay(self):
        code, out = self._run(["snapshot", "--replay", "--json"])
        self.assertEqual(code, 0)
        payload = json.loads(out)
        self.assertIn("totals", payload)

    def test_demo_runs_offline(self):
        code, out = self._run(["demo"])
        self.assertEqual(code, 0)
        self.assertIn("不构成投资建议", out)

    def test_catalog_lists_all(self):
        code, out = self._run(["catalog"])
        self.assertEqual(code, 0)
        self.assertIn("64 个", out)

    def test_selftest_passes(self):
        code, out = self._run(["selftest"])
        self.assertEqual(code, 0, msg=out)
        self.assertIn("通过", out)

    def test_unknown_symbol_exits_two(self):
        code, _ = self._run(["snapshot", "--symbols", "NOPE", "--replay"])
        self.assertEqual(code, 2)

    def test_config_init_writes_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "config.example.json"
            code, out = self._run(["config-init", "--path", str(target)])
            self.assertEqual(code, 0)
            self.assertTrue(target.is_file())
            self.assertIn("已生成", out)


if __name__ == "__main__":
    unittest.main()

class AdviceTest(unittest.TestCase):
    def _stub_daily(self, closes):
        from vestradar import kline

        rows = [(c, c * 1.01, c * 0.99, c) for c in closes]
        return kline.Bars(symbol_id="TEST", rows=rows, source="stub", ok=True)

    def _series(self, start=100.0, step=0.02, count=40):
        return [
            signals.Sample(ts=float(i), last=start + i * step, cum_volume=None, quote_time=f"T{i}")
            for i in range(count)
        ]

    def test_long_trend_produces_four_cards_and_wide_stop(self):
        from unittest import mock

        from vestradar import advice as advice_mod

        item = symbols.get("AAPL")
        quote = _quote(last=120.0, prev_close=118.0, open=118.5, high=121.0, low=117.5, change_pct=1.69)
        daily = self._stub_daily([100 + i for i in range(30)])  # rising: 100..129
        with mock.patch("vestradar.kline.load_daily", return_value=daily), \
             mock.patch("vestradar.kline.load_minutes", return_value=daily):
            plan = advice_mod.build_advice(item, quote, self._series()).to_dict()

        self.assertEqual(plan["direction"], "long")
        self.assertEqual(len(plan["cards"]), 4)
        self.assertGreaterEqual(plan["stop_pct"], advice_mod.MIN_STOP_PCT["stock"])
        self.assertGreaterEqual(plan["reward_risk"], 1.5)
        self.assertLess(plan["stop"], plan["entry_low"] < plan["entry_high"] and plan["entry_low"])
        self.assertNotEqual(plan["expires_at"], plan["generated_at"])

    def test_short_trend_stop_above_entry_and_target_below(self):
        from unittest import mock

        from vestradar import advice as advice_mod

        item = symbols.get("ES")
        quote = _quote(last=5000.0, prev_close=5100.0, open=5095.0, high=5105.0, low=4990.0, change_pct=-1.96)
        daily = self._stub_daily([6000 - i * 30 for i in range(30)])  # falling
        with mock.patch("vestradar.kline.load_daily", return_value=daily), \
             mock.patch("vestradar.kline.load_minutes", return_value=daily):
            plan = advice_mod.build_advice(item, quote, self._series(5000.0, -0.5)).to_dict()

        self.assertEqual(plan["direction"], "short")
        self.assertGreater(plan["stop"], plan["entry_high"])
        self.assertLess(plan["target"], plan["entry_low"])
        self.assertGreaterEqual(plan["reward_risk"], 1.5)

    def test_no_daily_bars_degrades_gracefully(self):
        from unittest import mock

        from vestradar import advice as advice_mod, kline

        failure = kline.Bars(symbol_id="AAPL", ok=False, error="offline")
        quote = _quote(last=100.0, prev_close=99.0, open=99.2, high=101.0, low=98.5)
        with mock.patch("vestradar.kline.load_daily", return_value=failure), \
             mock.patch("vestradar.kline.load_minutes", return_value=failure):
            plan = advice_mod.build_advice(symbols.get("AAPL"), quote, self._series()).to_dict()

        self.assertTrue(any("日线均线不可用" in reason for reason in plan["reasons"]))
        self.assertEqual(len(plan["cards"]), 4)

    def test_missing_price_marks_unavailable(self):
        from unittest import mock

        from vestradar import advice as advice_mod

        quote = _quote(last=None)
        with mock.patch("vestradar.kline.load_daily", return_value=self._stub_daily([1, 2, 3])), \
             mock.patch("vestradar.kline.load_minutes", return_value=self._stub_daily([1])):
            plan = advice_mod.build_advice(symbols.get("AAPL"), quote, []).to_dict()

        self.assertEqual(plan["entry_status"], "unavailable")
        self.assertEqual(len(plan["cards"]), 4)


class AdviceApiTest(unittest.TestCase):
    def setUp(self):
        cfg = config.load()
        items, _ = config.resolve_watchlist(cfg)
        feed = replay.ReplayFeed(config.replay_path(cfg))
        self.eng = engine.Engine(items, feed.fetch)
        self.eng.poll()

    def test_advice_cache_returns_plan(self):
        class StubBroadcaster:
            def __init__(self, eng):
                self.eng = eng

            def snapshot(self):
                return self.eng.poll()

        cache = server.AdviceCache(StubBroadcaster(self.eng))
        payload = cache.get("AAPL")
        self.assertEqual(payload["symbol_id"], "AAPL")
        self.assertIn("cards", payload)
        self.assertEqual(len(payload["cards"]), 4)
        self.assertIn("disclaimer", payload)


class FinnhubTest(unittest.TestCase):
    PAYLOAD = '{"c":354.07,"d":4.99,"dp":1.4295,"h":354.4,"l":345.88,"o":348.06,"pc":349.08,"t":1795554000}'

    def test_parse_quote(self):
        row = providers.parse_finnhub(self.PAYLOAD)
        self.assertAlmostEqual(row["last"], 354.07)
        self.assertAlmostEqual(row["prev_close"], 349.08)
        self.assertAlmostEqual(row["change_pct"], 1.4295)
        self.assertAlmostEqual(row["high"], 354.4)

    def test_parse_rejects_empty_quote(self):
        self.assertIsNone(providers.parse_finnhub('{"c":0,"d":null,"dp":null}'))
        self.assertIsNone(providers.parse_finnhub("not json"))

    def test_symbol_mapping(self):
        self.assertEqual(providers.finnhub_symbol(symbols.get("AAPL")), "AAPL")
        self.assertEqual(providers.finnhub_symbol(symbols.get("BTC")), "BINANCE:BTCUSDT")
        self.assertIsNone(providers.finnhub_symbol(symbols.get("EUR-USD")))
        self.assertIsNone(providers.finnhub_symbol(symbols.get("ES")))

    def test_rate_limiter_blocks_after_budget(self):
        limiter = providers.RateLimiter(per_minute=2)
        self.assertTrue(limiter.try_acquire())
        self.assertTrue(limiter.try_acquire())
        self.assertFalse(limiter.try_acquire())

    def test_crosscheck_without_keys_is_disabled(self):
        result = providers.crosscheck(symbols.get("AAPL"), _quote(last=100.0), None)
        self.assertFalse(result["enabled"])

    def test_crosscheck_marks_unsupported_symbol(self):
        provider = providers.FinnhubProvider(["k"], per_minute=60)
        result = providers.crosscheck(symbols.get("ES"), _quote(last=100.0), provider)
        self.assertTrue(result["enabled"])
        self.assertFalse(result["supported"])

    def test_crosscheck_compares_prices(self):
        from unittest import mock

        provider = providers.FinnhubProvider(["k"], per_minute=60)
        fake = _quote(symbol_id="AAPL", last=100.0, name="苹果", category="stock", source="tencent")
        with mock.patch("vestradar.providers.FinnhubProvider.fetch",
                        return_value={"AAPL": _quote(symbol_id="AAPL", last=100.4, source="finnhub")}):
            result = providers.crosscheck(symbols.get("AAPL"), fake, provider)
        self.assertTrue(result["ok"])
        self.assertAlmostEqual(result["diff_pct"], 0.4, places=6)
        self.assertFalse(result["consistent"])  # 0.4% > 0.35% threshold

    def test_keys_from_env(self):
        import os
        from unittest import mock

        with mock.patch.dict(os.environ, {"FINNHUB_API_KEYS": "a,b"}, clear=False):
            self.assertEqual(config.finnhub_keys({"finnhub": {"keys": ["cfg"]}}), ["a", "b"])
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertEqual(config.finnhub_keys({"finnhub": {"keys": ["cfg"]}}), ["cfg"])

    def test_advice_payload_includes_crosscheck_when_configured(self):
        cfg = config.load()
        items, _ = config.resolve_watchlist(cfg)
        feed = replay.ReplayFeed(config.replay_path(cfg))
        eng = engine.Engine(items, feed.fetch)
        eng.poll()

        class Stub:
            def __init__(self, eng):
                self.eng = eng

            def snapshot(self):
                return self.eng.poll()

        provider = providers.FinnhubProvider([], per_minute=60)
        cache = server.AdviceCache(Stub(eng), finnhub=provider)
        payload = cache.get("AAPL")
        self.assertIn("crosscheck", payload)
        self.assertFalse(payload["crosscheck"]["enabled"])
