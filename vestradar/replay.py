"""Offline replay feed: runs the whole pipeline without a single network call."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Dict, List, Optional, Sequence

from . import providers
from . import symbols as sym


class ReplayFeed:
    """Serves recorded frames in order, so demos and tests are deterministic."""

    def __init__(self, path, loop: bool = True) -> None:
        path = Path(path)
        if not path.exists():
            raise FileNotFoundError(f"replay file not found: {path}")
        data = json.loads(path.read_text(encoding="utf-8"))
        self.frames: List[dict] = data.get("frames") or []
        if not self.frames:
            raise ValueError("replay file has no frames")
        self.meta = {key: value for key, value in data.items() if key != "frames"}
        self.loop = loop
        self.index = 0

    @property
    def source_label(self) -> str:
        return str(self.meta.get("source", "离线回放"))

    def fetch(self, items: Sequence[sym.Symbol]) -> Dict[str, providers.Quote]:
        frame = self.frames[self.index % len(self.frames)]
        quotes = frame.get("quotes", {})
        result: Dict[str, providers.Quote] = {}
        for item in items:
            row = quotes.get(item.id)
            if row is None:
                result[item.id] = providers.Quote(
                    symbol_id=item.id,
                    name=item.name,
                    category=item.category,
                    source="replay",
                    code=item.code,
                    ok=False,
                    error="回放数据缺失",
                )
                continue
            result[item.id] = providers.Quote(
                symbol_id=item.id,
                name=item.name,
                category=item.category,
                source="replay",
                code=item.code,
                last=row.get("last"),
                prev_close=row.get("prev_close"),
                open=row.get("open"),
                high=row.get("high"),
                low=row.get("low"),
                change_pct=row.get("change_pct"),
                volume=row.get("volume"),
                quote_time=f"{frame.get('clock', '')} · {self.source_label}".strip(" ·"),
                ok=True,
            )
        self._advance()
        return result

    def _advance(self) -> None:
        if self.index + 1 < len(self.frames):
            self.index += 1
        elif self.loop:
            self.index = 0
        # when not looping, the last frame simply repeats

    @property
    def total_frames(self) -> int:
        return len(self.frames)

    def reset(self) -> None:
        self.index = 0


def build_replay(
    path,
    symbols: Optional[Sequence[str]] = None,
    frames: int = 36,
    seed: int = 7,
) -> Path:
    """Generate a replay file from the current live snapshot plus a random walk.

    Used once to bake the shipped ``data/replay/markets.json``; also handy for
    refreshing the offline demo after market moves.
    """
    import random

    from . import providers

    ids = list(symbols or ["AAPL", "NVDA", "TSLA", "ES", "NQ", "BTC", "ETH", "EUR-USD", "GC", "CL"])
    items = [sym.get(symbol_id) for symbol_id in ids]
    live = providers.fetch_all(items)
    rng = random.Random(seed)

    state = {}
    for item in items:
        quote = live.get(item.id)
        base = quote.last if quote and quote.last else 100.0
        state[item.id] = {
            "last": base,
            "prev_close": (quote.prev_close if quote and quote.prev_close else base),
            "open": (quote.open if quote and quote.open else base),
            "high": (quote.high if quote and quote.high else base),
            "low": (quote.low if quote and quote.low else base),
            "volume": (quote.volume if quote and quote.volume else 1.0e6),
            "tick": max(base * 0.00035, 1e-6),
        }

    out_frames = []
    for frame_index in range(frames):
        quotes = {}
        for item in items:
            row = state[item.id]
            drift = rng.gauss(0.0, 1.0) * row["tick"] * (2.5 if frame_index % 9 == 8 else 1.0)
            row["last"] = max(row["last"] + drift, row["tick"])
            row["high"] = max(row["high"], row["last"])
            row["low"] = min(row["low"], row["last"])
            row["volume"] += rng.uniform(0.5, 2.5) * 1.0e5
            if row["prev_close"]:
                pct = (row["last"] / row["prev_close"] - 1.0) * 100.0
            else:
                pct = 0.0
            quotes[item.id] = {
                "last": round(row["last"], 4),
                "prev_close": round(row["prev_close"], 4),
                "open": round(row["open"], 4),
                "high": round(row["high"], 4),
                "low": round(row["low"], 4),
                "change_pct": round(pct, 3),
                "volume": round(row["volume"], 0),
            }
        out_frames.append({"clock": f"T+{frame_index}", "quotes": quotes})

    payload = {
        "source": "离线回放（实时快照 + 随机游走合成）",
        "generated_from": "live snapshot",
        "frames": out_frames,
    }
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
    return path