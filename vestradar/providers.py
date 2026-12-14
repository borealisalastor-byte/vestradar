"""Quote providers over free, key-less public endpoints.

Three sources are used, chosen because they are reachable from mainland China
without an API key or account:

* **tencent** ``qt.gtimg.cn`` — US stocks/ETFs and US indices, GBK encoded
* **sina** ``hq.sinajs.cn`` — CME futures, FX spots, US stocks, BTC, requires a Referer
* **gate** ``api.gateio.ws`` — crypto spot pairs as a proxy for crypto perps

East Money's push2 endpoints were tested and rejected: they dropped the connection
on repeated polling, so they are not wired in as a fallback.
"""

from __future__ import annotations

import http.client
import json
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence

from . import symbols as sym

TENCENT_URL = "https://qt.gtimg.cn/q={codes}"
SINA_URL = "https://hq.sinajs.cn/list={codes}"
GATE_URL = "https://api.gateio.ws/api/v4/spot/tickers?currency_pair={pair}"
FINNHUB_URL = "https://finnhub.io/api/v1/quote?symbol={symbol}&token={token}"

# Finnhub's free tier only covers US equities and Binance crypto (verified
# 2026-11-25: OANDA FX -> 403, index futures -> not supported, /stock/candle -> 403).
FINNHUB_CRYPTO = {
    "BTC": "BINANCE:BTCUSDT", "ETH": "BINANCE:ETHUSDT", "SOL": "BINANCE:SOLUSDT",
    "XRP": "BINANCE:XRPUSDT", "HYPE": "BINANCE:HYPEUSDT",
}

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) vestradar/0.1",
    "Referer": "https://finance.sina.com.cn",
}
TIMEOUT = 6.0
RETRIES = 2

TIME_RE = re.compile(r"^\d{4}-\d{2}-\d{2}[ T]?\d{2}:?\d{2}|^\d{14}$|^\d{2}:\d{2}:\d{2}$")


class ProviderError(RuntimeError):
    pass


@dataclass
class Quote:
    symbol_id: str
    name: str
    category: str
    source: str
    code: str
    last: Optional[float] = None
    prev_close: Optional[float] = None
    open: Optional[float] = None
    high: Optional[float] = None
    low: Optional[float] = None
    change_pct: Optional[float] = None
    volume: Optional[float] = None
    quote_time: str = ""
    ok: bool = True
    error: str = ""
    fetched_at: float = field(default_factory=time.time)

    def to_dict(self) -> dict:
        return {
            "id": self.symbol_id,
            "name": self.name,
            "category": self.category,
            "source": self.source,
            "last": self.last,
            "prev_close": self.prev_close,
            "open": self.open,
            "high": self.high,
            "low": self.low,
            "change_pct": self.change_pct,
            "volume": self.volume,
            "quote_time": self.quote_time,
            "ok": self.ok,
            "error": self.error,
        }


_CONN = threading.local()


def _connection(scheme: str, host: str, timeout: float):
    """One keep-alive connection per (thread, host): TLS handshakes are not free."""
    table = getattr(_CONN, "table", None)
    if table is None:
        table = {}
        _CONN.table = table
    key = (scheme, host)
    conn = table.get(key)
    if conn is None:
        factory = http.client.HTTPSConnection if scheme == "https" else http.client.HTTPConnection
        conn = factory(host, timeout=timeout)
        table[key] = conn
    return conn


def _drop_connection(scheme: str, host: str) -> None:
    table = getattr(_CONN, "table", None)
    if not table:
        return
    conn = table.pop((scheme, host), None)
    if conn is not None:
        try:
            conn.close()
        except OSError:
            pass


def http_get(url: str, encoding: str = "utf-8", timeout: float = TIMEOUT, retries: int = RETRIES) -> str:
    """GET with connection reuse; a broken keep-alive link is retried once on a new socket."""
    last_error: Optional[Exception] = None
    parsed = urllib.parse.urlsplit(url)
    target = parsed.path + (f"?{parsed.query}" if parsed.query else "")
    for attempt in range(retries + 1):
        conn = _connection(parsed.scheme, parsed.netloc, timeout)
        try:
            conn.request("GET", target, headers=HEADERS)
            response = conn.getresponse()
            body = response.read()
            if response.status >= 400:
                raise ProviderError(f"HTTP {response.status}")
            return body.decode(encoding, errors="replace")
        except (http.client.HTTPException, OSError, ValueError) as exc:
            last_error = exc
            _drop_connection(parsed.scheme, parsed.netloc)
            if attempt < retries:
                time.sleep(0.15 * (attempt + 1))
    raise ProviderError(str(last_error))


def _to_float(value: str) -> Optional[float]:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number


# --------------------------------------------------------------------------
# parsers (pure functions so tests can feed recorded payloads)
# --------------------------------------------------------------------------
def parse_tencent(payload: str) -> Dict[str, dict]:
    """``v_usAAPL="200~苹果~AAPL.OQ~354.07~..."`` -> {code: fields}."""
    out: Dict[str, dict] = {}
    for match in re.finditer(r'v_([A-Za-z0-9_.]+)="([^"]*)"', payload):
        code, body = match.group(1), match.group(2)
        parts = body.split("~")
        if len(parts) < 10:
            continue
        time_index = next((i for i, part in enumerate(parts) if TIME_RE.match(part.strip())), None)
        if time_index is None:
            continue
        tail = parts[time_index + 1 : time_index + 5]
        out[code.lower()] = {
            "name": parts[1].strip(),
            "last": _to_float(parts[3]),
            "prev_close": _to_float(parts[4]),
            "open": _to_float(parts[5]),
            "volume": _to_float(parts[6]),
            "quote_time": parts[time_index].strip(),
            "change": _to_float(tail[0]) if len(tail) > 0 else None,
            "change_pct": _to_float(tail[1]) if len(tail) > 1 else None,
            "high": _to_float(tail[2]) if len(tail) > 2 else None,
            "low": _to_float(tail[3]) if len(tail) > 3 else None,
        }
    return out


def parse_sina(payload: str) -> Dict[str, dict]:
    """Handles ``hf_`` futures, ``fx_s`` FX, ``gb_`` US stocks and ``btc_`` crypto."""
    out: Dict[str, dict] = {}
    for match in re.finditer(r'hq_str_([A-Za-z0-9_]+)="([^"]*)"', payload):
        code, body = match.group(1), match.group(2)
        if not body:
            continue
        parts = body.split(",")
        try:
            if code.startswith("hf_"):
                if len(parts) < 13:
                    continue
                last, high, low = _to_float(parts[0]), _to_float(parts[4]), _to_float(parts[5])
                prev_close, open_price = _to_float(parts[7]), _to_float(parts[8])
                quote_time = f"{parts[12].strip()} {parts[6].strip()}"
                name = parts[13].strip() if len(parts) > 13 else code
            elif code.startswith("fx_s"):
                if len(parts) < 12:
                    continue
                last = _to_float(parts[8])
                prev_close = _to_float(parts[3])
                open_price = _to_float(parts[5])
                high, low = _to_float(parts[6]), _to_float(parts[7])
                quote_time = f"{parts[17].strip()} {parts[0].strip()}" if len(parts) > 17 else parts[0].strip()
                name = parts[9].strip() if len(parts) > 9 else code
                out[code.lower()] = {
                    "name": name,
                    "last": last,
                    "prev_close": prev_close,
                    "open": open_price,
                    "high": high,
                    "low": low,
                    "volume": None,
                    "quote_time": quote_time,
                    "change": _to_float(parts[11]) if len(parts) > 11 else None,
                    "change_pct": _to_float(parts[10]) if len(parts) > 10 else None,
                }
                continue
            elif code.startswith("gb_"):
                if len(parts) < 11:
                    continue
                last = _to_float(parts[1])
                change = _to_float(parts[4])
                prev_close = (last - change) if (last is not None and change is not None) else None
                open_price = _to_float(parts[5])
                high, low = _to_float(parts[6]), _to_float(parts[7])
                quote_time = parts[3].strip()
                name = parts[0].strip()
                out[code.lower()] = {
                    "name": name,
                    "last": last,
                    "prev_close": prev_close,
                    "open": open_price,
                    "high": high,
                    "low": low,
                    "volume": _to_float(parts[10]) if len(parts) > 10 else None,
                    "quote_time": quote_time,
                    "change": change,
                    "change_pct": _to_float(parts[2]),
                }
                continue
            else:  # crypto index style: time,bid,ask,prev_close,?,open,high,low,last,name,pct,change...
                if len(parts) < 10:
                    continue
                last = _to_float(parts[8])
                prev_close = _to_float(parts[3])
                open_price = _to_float(parts[5])
                high, low = _to_float(parts[6]), _to_float(parts[7])
                name = parts[9].strip() if len(parts) > 9 else code
                quote_time = parts[0].strip()
        except (IndexError, ValueError):
            continue

        out[code.lower()] = {
            "name": name,
            "last": last,
            "prev_close": prev_close,
            "open": open_price,
            "high": high,
            "low": low,
            "volume": None,
            "quote_time": quote_time,
            "change": (last - prev_close) if (last is not None and prev_close is not None) else None,
            "change_pct": (((last / prev_close - 1.0) * 100.0)
                           if last is not None and prev_close not in (None, 0.0) else None),
        }
    return out


def parse_gate(payload: str, code: str) -> Optional[dict]:
    try:
        rows = json.loads(payload)
    except ValueError:
        return None
    if not isinstance(rows, list) or not rows:
        return None
    row = rows[0]
    last = _to_float(row.get("last"))
    pct = _to_float(row.get("change_percentage"))
    prev_close = (last / (1.0 + pct / 100.0)) if (last and pct is not None) else None
    return {
        "name": code.replace("_", "/"),
        "last": last,
        "prev_close": prev_close,
        "open": None,
        "high": _to_float(row.get("high_24h")),
        "low": _to_float(row.get("low_24h")),
        "volume": _to_float(row.get("base_volume")),
        "quote_time": time.strftime("%H:%M:%S"),
        "change": (last - prev_close) if (last is not None and prev_close is not None) else None,
        "change_pct": pct,
    }


# --------------------------------------------------------------------------
# providers
# --------------------------------------------------------------------------
class RateLimiter:
    """Token bucket: keeps Finnhub usage under the free-tier calls-per-minute."""

    def __init__(self, per_minute: int = 60) -> None:
        self.capacity = max(1, per_minute)
        self.tokens = float(self.capacity)
        self.rate = self.capacity / 60.0
        self.updated = time.time()
        self._lock = threading.Lock()

    def try_acquire(self) -> bool:
        with self._lock:
            now = time.time()
            self.tokens = min(self.capacity, self.tokens + (now - self.updated) * self.rate)
            self.updated = now
            if self.tokens >= 1.0:
                self.tokens -= 1.0
                return True
            return False


class Provider:
    name = "base"

    def fetch(self, items: Sequence[sym.Symbol]) -> Dict[str, Quote]:
        raise NotImplementedError


class TencentProvider(Provider):
    name = "tencent"
    batch = 40

    def fetch(self, items: Sequence[sym.Symbol]) -> Dict[str, Quote]:
        result: Dict[str, Quote] = {}
        items = [item for item in items if item.source == "tencent" and item.tradable]
        for start in range(0, len(items), self.batch):
            chunk = items[start : start + self.batch]
            codes = ",".join(item.code for item in chunk)
            try:
                parsed = parse_tencent(http_get(TENCENT_URL.format(codes=codes), encoding="gbk"))
            except ProviderError as exc:
                for item in chunk:
                    result[item.id] = _failed(item, str(exc))
                continue
            for item in chunk:
                row = parsed.get(item.code.lower())
                result[item.id] = _build(item, row, "腾讯行情")
        return result


class SinaProvider(Provider):
    name = "sina"
    batch = 40

    def fetch(self, items: Sequence[sym.Symbol]) -> Dict[str, Quote]:
        result: Dict[str, Quote] = {}
        items = [item for item in items if item.source == "sina" and item.tradable]
        for start in range(0, len(items), self.batch):
            chunk = items[start : start + self.batch]
            codes = ",".join(item.code for item in chunk)
            try:
                parsed = parse_sina(http_get(SINA_URL.format(codes=codes), encoding="gbk"))
            except ProviderError as exc:
                for item in chunk:
                    result[item.id] = _failed(item, str(exc))
                continue
            for item in chunk:
                row = parsed.get(item.code.lower())
                result[item.id] = _build(item, row, "新浪行情")
        return result


class GateProvider(Provider):
    """Gate.io has no perps endpoint we can reach, so spot is used as the proxy."""

    name = "gate"

    def fetch(self, items: Sequence[sym.Symbol]) -> Dict[str, Quote]:
        result: Dict[str, Quote] = {}
        for item in items:
            if item.source != "gate" or not item.tradable:
                continue
            try:
                payload = http_get(GATE_URL.format(pair=item.code), timeout=5.0)
            except ProviderError as exc:
                result[item.id] = _failed(item, str(exc))
                continue
            row = parse_gate(payload, item.code)
            result[item.id] = _build(item, row, "Gate 现货代理")
        return result


def _build(item: sym.Symbol, row: Optional[dict], source_label: str) -> Quote:
    if not row or row.get("last") in (None, 0.0):
        quote = _failed(item, "无数据")
        quote.source = item.source
        return quote
    return Quote(
        symbol_id=item.id,
        name=item.name or row.get("name", item.id),
        category=item.category,
        source=item.source,
        code=item.code,
        last=row.get("last"),
        prev_close=row.get("prev_close"),
        open=row.get("open"),
        high=row.get("high"),
        low=row.get("low"),
        change_pct=row.get("change_pct"),
        volume=row.get("volume"),
        quote_time=f"{row.get('quote_time', '')} · {source_label}",
        ok=True,
    )


def _failed(item: sym.Symbol, error: str) -> Quote:
    return Quote(
        symbol_id=item.id,
        name=item.name,
        category=item.category,
        source=item.source,
        code=item.code,
        ok=False,
        error=error,
    )


def provider_for(item: sym.Symbol, registry: Dict[str, Provider] = None) -> Optional[Provider]:
    registry = registry or DEFAULT_PROVIDERS
    return registry.get(item.source)


def fetch_all(items: Sequence[sym.Symbol], registry: Dict[str, Provider] = None) -> Dict[str, Quote]:
    """Fetch every instrument, grouping by provider. Unsupported ones come back as failures."""
    registry = registry or DEFAULT_PROVIDERS
    result: Dict[str, Quote] = {}
    grouped: Dict[str, List[sym.Symbol]] = {}
    for item in items:
        if not item.tradable:
            result[item.id] = _failed(item, item.note or "未配置数据源")
            continue
        grouped.setdefault(item.source, []).append(item)
    for source, subset in grouped.items():
        provider = registry.get(source)
        if provider is None:
            for item in subset:
                result[item.id] = _failed(item, f"未知数据源 {source}")
            continue
        result.update(provider.fetch(subset))
    return result


def finnhub_symbol(item: sym.Symbol) -> Optional[str]:
    if item.category == "stock":
        return item.id
    return FINNHUB_CRYPTO.get(item.id)


class FinnhubProvider(Provider):
    """Independent cross-check source (US equities + Binance crypto)."""

    name = "finnhub"

    def __init__(self, keys: Sequence[str], per_minute: int = 60) -> None:
        self.keys = [key for key in keys if key]
        self.limiter = RateLimiter(per_minute)
        self._cursor = 0

    @property
    def enabled(self) -> bool:
        return bool(self.keys)

    def next_key(self) -> Optional[str]:
        if not self.keys:
            return None
        key = self.keys[self._cursor % len(self.keys)]
        self._cursor += 1
        return key

    def fetch(self, items: Sequence[sym.Symbol]) -> Dict[str, Quote]:
        result: Dict[str, Quote] = {}
        for item in items:
            symbol = finnhub_symbol(item)
            if not symbol:
                result[item.id] = _failed(item, "Finnhub 免费档不覆盖该品种")
                continue
            if not self.limiter.try_acquire():
                result[item.id] = _failed(item, "Finnhub 配额已用尽（限流保护）")
                continue
            key = self.next_key()
            try:
                payload = http_get(FINNHUB_URL.format(symbol=symbol, token=key), timeout=6.0)
            except ProviderError as exc:
                result[item.id] = _failed(item, str(exc))
                continue
            row = parse_finnhub(payload)
            result[item.id] = _build(item, row, "Finnhub")
        return result


def parse_finnhub(payload: str) -> Optional[dict]:
    try:
        data = json.loads(payload)
    except ValueError:
        return None
    if not isinstance(data, dict) or data.get("c") in (None, 0):
        return None
    last = _to_float(data.get("c"))
    prev_close = _to_float(data.get("pc"))
    stamp = data.get("t")
    quote_time = time.strftime("%m-%d %H:%M:%S", time.localtime(stamp)) if stamp else ""
    return {
        "name": "",
        "last": last,
        "prev_close": prev_close,
        "open": _to_float(data.get("o")),
        "high": _to_float(data.get("h")),
        "low": _to_float(data.get("l")),
        "volume": None,
        "quote_time": quote_time,
        "change": _to_float(data.get("d")),
        "change_pct": _to_float(data.get("dp")),
    }


def crosscheck(item: sym.Symbol, primary: Quote, provider: FinnhubProvider) -> dict:
    """Compare the free-source price against an independent vendor."""
    if not provider or not provider.enabled:
        return {"enabled": False, "reason": "未配置 FINNHUB_API_KEYS"}
    symbol = finnhub_symbol(item)
    if not symbol:
        return {"enabled": True, "supported": False, "reason": "Finnhub 免费档不覆盖该品种"}
    quotes = provider.fetch([item])
    other = quotes.get(item.id)
    if other is None or not other.ok or other.last is None:
        return {
            "enabled": True,
            "supported": True,
            "ok": False,
            "reason": other.error if other else "无返回",
        }
    diff_pct = None
    if primary and primary.last:
        diff_pct = (other.last / primary.last - 1.0) * 100.0
    return {
        "enabled": True,
        "supported": True,
        "ok": True,
        "symbol": symbol,
        "price": other.last,
        "primary_price": primary.last if primary else None,
        "diff_pct": round(diff_pct, 4) if diff_pct is not None else None,
        "consistent": abs(diff_pct or 0.0) <= 0.35,
        "quote_time": other.quote_time,
        "threshold_pct": 0.35,
    }


DEFAULT_PROVIDERS: Dict[str, Provider] = {
    "tencent": TencentProvider(),
    "sina": SinaProvider(),
    "gate": GateProvider(),
}