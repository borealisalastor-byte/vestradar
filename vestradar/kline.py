"""Daily and minute bars from the same free endpoints as the quotes.

Needed only when the user asks for advice: moving averages and ATR come from
daily bars, and 4–5 minute holding windows come from minute bars where a source
exists. Everything is cached (10 minutes for daily, 60 seconds for minute bars)
so pressing "get advice" repeatedly does not hammer the providers.
"""

from __future__ import annotations

import json
import re
import time
import urllib.parse
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Tuple

from . import providers
from . import symbols as sym

TTL_DAILY = 600.0
TTL_MINUTE = 60.0

TENCENT_DAY = "https://web.ifzq.gtimg.cn/appstock/app/fqkline/get?param={code},day,,,{n},qfq"
SINA_FUT_DAY = (
    "https://stock2.finance.sina.com.cn/futures/api/jsonp.php/var%20_{sym}=/"
    "GlobalFuturesService.getGlobalFuturesDailyKLine?symbol={sym}"
)
SINA_FX_DAY = "https://vip.stock.finance.sina.com.cn/forex/api/jsonp.php/var%20_{sym}=/NewForexService.getDayKLine?symbol={sym}"
GATE_CANDLES = "https://api.gateio.ws/api/v4/spot/candlesticks?currency_pair={pair}&interval={interval}&limit={limit}"
YAHOO_CHART = "https://query1.finance.yahoo.com/v8/finance/chart/{symbol}?range=6mo&interval=1d"

# One daily-bar source that actually covers all six asset classes, instead of a
# per-provider patchwork. Tested on 2026-11-25: AAPL, ES=F, NQ=F, EURUSD=X, GC=F,
# BTC-USD and even HYPE all returned >=120 closes.
YAHOO_CODES = {
    "ES": "ES=F", "NQ": "NQ=F", "YM": "YM=F", "RTY": "RTY=F",
    "EUR-USD": "EURUSD=X", "GBP-USD": "GBPUSD=X", "JPY-USD": "USDJPY=X",
    "AUD-USD": "AUDUSD=X", "CAD-USD": "USDCAD=X", "CHF-USD": "USDCHF=X", "NZD-USD": "NZDUSD=X",
    "GC": "GC=F", "SI": "SI=F", "HG": "HG=F", "PL": "PL=F",
    "CL": "CL=F", "BZ": "BZ=F", "NG": "NG=F",
    "BTC": "BTC-USD", "ETH": "ETH-USD", "SOL": "SOL-USD",
    "HYPE": "HYPE32196-USD", "XRP": "XRP-USD",
}


def yahoo_symbol(item: sym.Symbol) -> Optional[str]:
    if item.category == "stock":
        return item.id
    return YAHOO_CODES.get(item.id)

_CACHE: Dict[str, dict] = {}


@dataclass
class Bars:
    """OHLC series, oldest first."""

    symbol_id: str
    rows: List[Tuple[float, float, float, float]] = field(default_factory=list)  # (o, h, l, c)
    source: str = ""
    ok: bool = False
    error: str = ""

    @property
    def closes(self) -> List[float]:
        return [row[3] for row in self.rows]

    @property
    def highs(self) -> List[float]:
        return [row[1] for row in self.rows]

    @property
    def lows(self) -> List[float]:
        return [row[2] for row in self.rows]

    def ma(self, window: int) -> Optional[float]:
        closes = self.closes
        if len(closes) < window:
            return None
        return sum(closes[-window:]) / window

    def atr(self, window: int = 14) -> Optional[float]:
        rows = self.rows
        if len(rows) < window + 1:
            return None
        total = 0.0
        for index in range(len(rows) - window, len(rows)):
            prev_close = rows[index - 1][3]
            high, low = rows[index][1], rows[index][2]
            total += max(high - low, abs(high - prev_close), abs(low - prev_close))
        return total / window


def _cached(key: str, ttl: float, loader):
    entry = _CACHE.get(key)
    now = time.time()
    if entry and now - entry["at"] < ttl:
        return entry["value"]
    try:
        value = loader()
    except Exception as exc:  # network problems must degrade, not explode
        value = Bars(symbol_id=key, ok=False, error=f"{type(exc).__name__}: {exc}")
    _CACHE[key] = {"at": now, "value": value}
    return value


def _num(value) -> Optional[float]:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def parse_tencent_day(payload: str, symbol_id: str) -> Bars:
    data = json.loads(payload).get("data") or {}
    node = next(iter(data.values()), {})
    rows = node.get("qfqday") or node.get("day") or []
    bars = []
    for row in rows:
        if len(row) < 5:
            continue
        o, c, h, l = _num(row[1]), _num(row[2]), _num(row[3]), _num(row[4])
        if None in (o, c, h, l):
            continue
        bars.append((o, h, l, c))
    return Bars(symbol_id=symbol_id, rows=bars, source="tencent-day", ok=bool(bars))


def parse_sina_futures_day(payload: str, symbol_id: str) -> Bars:
    match = re.search(r"\((\[.*\])\)", payload, re.S)
    if not match:
        return Bars(symbol_id=symbol_id, source="sina-fut-day", error="no jsonp payload")
    rows = json.loads(match.group(1))
    bars = []
    for row in rows:
        o, h, l, c = (_num(row.get("open")), _num(row.get("high")),
                      _num(row.get("low")), _num(row.get("close")))
        if None in (o, h, l, c):
            continue
        bars.append((o, h, l, c))
    return Bars(symbol_id=symbol_id, rows=bars, source="sina-fut-day", ok=bool(bars))


def parse_sina_fx_day(payload: str, symbol_id: str) -> Bars:
    match = re.search(r'\(\"([^\"]+)\"\)', payload)
    if not match:
        return Bars(symbol_id=symbol_id, source="sina-fx-day", error="no payload")
    bars = []
    for record in match.group(1).split("|"):
        parts = record.split(",")
        if len(parts) < 5:
            continue
        o, h, l, c = (_num(parts[1]), _num(parts[2]), _num(parts[3]), _num(parts[4]))
        if None in (o, h, l, c):
            continue
        bars.append((o, h, l, c))
    return Bars(symbol_id=symbol_id, rows=bars, source="sina-fx-day", ok=bool(bars))


def parse_gate_candles(payload: str, symbol_id: str, source: str = "gate-candles") -> Bars:
    rows = json.loads(payload)
    bars = []
    for row in rows:
        if len(row) < 6:
            continue
        o, h, l, c = _num(row[5]), _num(row[3]), _num(row[4]), _num(row[2])
        if None in (o, h, l, c):
            continue
        bars.append((o, h, l, c))
    return Bars(symbol_id=symbol_id, rows=bars, source=source, ok=bool(bars))


def parse_yahoo_day(payload: str, symbol_id: str) -> Bars:
    data = json.loads(payload)
    result = (data.get("chart") or {}).get("result") or []
    if not result:
        return Bars(symbol_id=symbol_id, source="yahoo-day", error="empty chart")
    quote = ((result[0].get("indicators") or {}).get("quote") or [{}])[0]
    opens = quote.get("open") or []
    highs = quote.get("high") or []
    lows = quote.get("low") or []
    closes = quote.get("close") or []
    bars = []
    for index, close in enumerate(closes):
        try:
            o, h, l = opens[index], highs[index], lows[index]
        except IndexError:
            continue
        if None in (o, h, l, close):
            continue
        bars.append((float(o), float(h), float(l), float(close)))
    return Bars(symbol_id=symbol_id, rows=bars, source="yahoo-day", ok=bool(bars))


def load_daily(item: sym.Symbol, bars: int = 60) -> Bars:
    """Daily bars for MA/ATR; graceful failure per source."""
    key = f"day:{item.id}"

    def loader() -> Bars:
        code = yahoo_symbol(item)
        if code:
            payload = providers.http_get(YAHOO_CHART.format(symbol=code), encoding="utf-8")
            parsed = parse_yahoo_day(payload, item.id)
            if parsed.ok:
                return parsed
        if item.source == "tencent":
            payload = providers.http_get(TENCENT_DAY.format(code=item.code, n=bars), encoding="utf-8")
            return parse_tencent_day(payload, item.id)
        if item.source == "sina":
            if item.category == "fx":
                key_code = item.code
                payload = providers.http_get(SINA_FX_DAY.format(sym=key_code), encoding="utf-8")
                return parse_sina_fx_day(payload, item.id)
            symbol = item.code.replace("hf_", "").upper()
            payload = providers.http_get(SINA_FUT_DAY.format(sym=symbol), encoding="gbk")
            return parse_sina_futures_day(payload, item.id)
        if item.source == "gate":
            payload = providers.http_get(
                GATE_CANDLES.format(pair=item.code, interval="1d", limit=max(30, bars)), encoding="utf-8"
            )
            return parse_gate_candles(payload, item.id, "gate-day")
        return Bars(symbol_id=item.id, error="无日K数据源")

    return _cached(key, TTL_DAILY, loader)


def load_minutes(item: sym.Symbol, interval: str = "1m", limit: int = 120) -> Bars:
    """Minute bars where available (Gate only, for now)."""
    key = f"min:{item.id}:{interval}"

    def loader() -> Bars:
        if item.source != "gate":
            return Bars(symbol_id=item.id, error="该源暂不提供分钟K")
        payload = providers.http_get(
            GATE_CANDLES.format(pair=item.code, interval=interval, limit=limit), encoding="utf-8"
        )
        return parse_gate_candles(payload, item.id, "gate-1m")

    return _cached(key, TTL_MINUTE, loader)


def realized_vol_pct(samples: Sequence, minutes: float = 5.0) -> Optional[float]:
    """Per-minute volatility from the 1-second sampling series, in percent."""
    values = [s.last for s in samples if s.last]
    if len(values) < 30:
        return None
    returns = [values[i] / values[i - 1] - 1.0 for i in range(1, len(values)) if values[i - 1]]
    if len(returns) < 20:
        return None
    mean = sum(returns) / len(returns)
    var = sum((r - mean) ** 2 for r in returns) / max(1, len(returns) - 1)
    per_sample = var ** 0.5
    per_minute = per_sample * (60.0 ** 0.5)  # samples arrive ~1/second
    return per_minute * 100.0 * (minutes ** 0.5) / (minutes ** 0.5)


def clear_cache() -> None:
    _CACHE.clear()