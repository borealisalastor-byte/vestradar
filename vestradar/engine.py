"""Polling engine: fetch quotes, keep a short history, attach indicators and signals."""

from __future__ import annotations

import time
from collections import deque
from typing import Callable, Dict, List, Optional, Sequence

from . import clock, providers, signals
from . import symbols as sym

DISCLAIMER = (
    "本工具仅基于公开行情做机械规则计算，输出为客观数据提示，不构成投资建议；"
    "高杠杆永续合约可能快速亏损全部保证金，请自行判断并控制仓位。"
)
DISCLAIMER_EN = (
    "For information only. Mechanical rules over public quotes, not investment advice. "
    "Leveraged perpetuals can lose the entire margin quickly."
)


def _spark(samples: Sequence, points: int = 48) -> List[float]:
    """Evenly downsample the recent 1-second samples into a sparkline series."""
    values = [round(float(s.last), 6) for s in samples if s.last]
    if len(values) <= points:
        return values
    step = len(values) / float(points)
    picked = [values[min(len(values) - 1, int(i * step))] for i in range(points)]
    if picked[-1] != values[-1]:
        picked[-1] = values[-1]
    return picked


class Engine:
    def __init__(
        self,
        items: Sequence[sym.Symbol],
        fetch: Callable[[Sequence[sym.Symbol]], Dict[str, providers.Quote]],
        params: Optional[dict] = None,
        history: int = 240,
        now: Callable[[], object] = clock.now_utc,
    ) -> None:
        self.items = list(items)
        self.fetch = fetch
        self.params = {**signals.DEFAULT_PARAMS, **(params or {})}
        self.now = now
        self._series: Dict[str, deque] = {item.id: deque(maxlen=history) for item in self.items}
        self._last_price: Dict[str, float] = {}
        self.last_quotes: Dict[str, providers.Quote] = {}
        self._last_change_at: Dict[str, float] = {}
        self.poll_count = 0

    # ------------------------------------------------------------------
    def poll(self) -> dict:
        moment = self.now()
        timestamp = moment.timestamp()
        self.poll_count += 1

        try:
            quotes = self.fetch(self.items)
        except Exception as exc:  # provider outage must not kill the loop
            quotes = {item.id: providers._failed(item, f"抓取失败 {exc}") for item in self.items}

        sessions = {
            kind: clock.describe(kind, moment)
            for kind in ("equity", "futures", "fx", "crypto")
        }

        rows: List[dict] = []
        for item in self.items:
            quote = quotes.get(item.id) or providers._failed(item, "无返回")
            self.last_quotes[item.id] = quote
            session = clock.describe(item.session, moment)
            series = self._series[item.id]
            if quote.ok and quote.last:
                series.append(
                    signals.Sample(
                        ts=timestamp,
                        last=float(quote.last),
                        cum_volume=quote.volume,
                        quote_time=(quote.quote_time or "").split(" · ")[0].strip(),
                    )
                )
            indicators = signals.compute_indicators(
                quote, list(series), item.category, item.leverage, self.params
            )
            detected = (
                signals.detect(
                    quote,
                    list(series),
                    indicators,
                    item.category,
                    item.leverage,
                    bool(session["open"]),
                    self.params,
                )
                if quote.ok
                else []
            )
            changed = False
            if quote.ok and quote.last:
                previous = self._last_price.get(item.id)
                if previous is None or abs(float(quote.last) - previous) > 1e-12:
                    self._last_price[item.id] = float(quote.last)
                    self._last_change_at[item.id] = timestamp
                    changed = True
            last_change = self._last_change_at.get(item.id, timestamp)
            rows.append(
                {
                    "id": item.id,
                    "name": item.name,
                    "category": item.category,
                    "leverage": item.leverage,
                    "note": item.note,
                    "quote": quote.to_dict(),
                    "indicators": indicators,
                    "signals": [s.to_dict() for s in detected],
                    "top_level": signals.top_level(detected),
                    "session": session,
                    "spark": _spark(list(series), points=48),
                    "freshness": {
                        "age_seconds": round(max(0.0, timestamp - last_change), 1),
                        "changed": changed,
                    },
                }
            )

        rows.sort(key=self._sort_key)

        counts = {"risk": 0, "alert": 0, "watch": 0, "info": 0}
        for row in rows:
            for signal in row["signals"]:
                counts[signal["level"]] = counts.get(signal["level"], 0) + 1

        return {
            "generated_at": moment.isoformat(),
            "poll": self.poll_count,
            "beijing": clock.to_beijing(moment).strftime("%Y-%m-%d %H:%M:%S"),
            "et": clock.to_eastern(moment).strftime("%Y-%m-%d %H:%M:%S"),
            "sessions": sessions,
            "totals": {
                "symbols": len(rows),
                "live": sum(1 for row in rows if row["quote"]["ok"]),
                "signals": counts,
            },
            "items": rows,
            "disclaimer": DISCLAIMER,
            "disclaimer_en": DISCLAIMER_EN,
        }

    # ------------------------------------------------------------------
    def series_for(self, symbol_id: str):
        """Recent 1-second samples for one symbol, oldest first."""
        return list(self._series.get(symbol_id.upper()) or [])

    def quote_for(self, symbol_id: str):
        return self.last_quotes.get(symbol_id.upper())

    # ------------------------------------------------------------------
    @staticmethod
    def _sort_key(row: dict):
        level = signals.LEVELS.get(row["top_level"], -1)
        change = abs(row["quote"].get("change_pct") or 0.0)
        return (-level, -change, row["id"])

    def wave(self) -> None:
        """Blocking poll helper used by the watchdog loop."""
        self.poll()
        time.sleep(0.0)