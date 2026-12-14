"""Indicator and signal engine.

Every signal carries the number that triggered it, because "异动" without a
reason is noise. Rules are intentionally simple and inspectable: rapid moves,
volume bursts, new session highs/lows, amplitude, leverage buffer and stale feeds.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, List, Optional, Sequence

LEVELS = {"info": 0, "watch": 1, "alert": 2, "risk": 3}
LEVEL_LABELS = {"info": "提示", "watch": "关注", "alert": "异动", "risk": "风险"}

DEFAULT_PARAMS: Dict[str, object] = {
    "rapid_move_pct": 0.6,
    "rapid_window": 3,
    "volume_burst_ratio": 3.0,
    "volume_min_samples": 3,
    "amplitude_pct": {
        "stock": 3.0,
        "index": 1.2,
        "fx": 0.6,
        "metal": 1.5,
        "energy": 3.0,
        "crypto": 4.0,
    },
    "extreme_position": 0.9,
    "stale_polls": 3,
    "leverage_watch": 0.35,
    "leverage_alert": 0.6,
    "gap_pct": 1.0,
}


@dataclass
class Sample:
    ts: float
    last: float
    cum_volume: Optional[float] = None
    quote_time: str = ""


@dataclass
class Signal:
    code: str
    level: str
    title: str
    detail: str

    def to_dict(self) -> dict:
        return {
            "code": self.code,
            "level": self.level,
            "label": LEVEL_LABELS.get(self.level, self.level),
            "title": self.title,
            "detail": self.detail,
        }


def _pct(value: Optional[float], digits: int = 2) -> str:
    return "—" if value is None else f"{value:+.{digits}f}%"


def _ratio(value: Optional[float], digits: int = 2) -> str:
    return "—" if value is None else f"{value:.{digits}f}×"


def compute_indicators(
    quote,
    series: Sequence[Sample],
    category: str,
    leverage: float,
    params: Optional[dict] = None,
) -> Dict[str, Optional[float]]:
    """Derive everything the rules need from one quote plus its recent samples."""
    params = params or DEFAULT_PARAMS
    window = int(params.get("rapid_window", 3))
    candles = [s for s in series if s.last is not None]

    prev_close = quote.prev_close or None
    high = quote.high or max((s.last for s in candles), default=None)
    low = quote.low or min((s.last for s in candles), default=None)
    last = quote.last

    range_pct = None
    position = None
    if prev_close and high is not None and low is not None:
        range_pct = (high - low) / prev_close * 100.0
        if high > low and last is not None:
            position = (last - low) / (high - low)

    velocity = None
    if len(candles) > window:
        base = candles[-window - 1].last
        if base:
            velocity = (candles[-1].last / base - 1.0) * 100.0

    vol_ratio = None
    deltas: List[float] = []
    for previous, current in zip(candles, candles[1:]):
        if previous.cum_volume is None or current.cum_volume is None:
            continue
        delta = current.cum_volume - previous.cum_volume
        if delta >= 0:
            deltas.append(delta)
    if len(deltas) >= int(params.get("volume_min_samples", 4)):
        baseline = sum(deltas[:-1]) / max(1, len(deltas) - 1)
        if baseline > 0:
            vol_ratio = deltas[-1] / baseline

    observed_high = max((s.last for s in candles[:-1]), default=None) if len(candles) > 2 else None
    observed_low = min((s.last for s in candles[:-1]), default=None) if len(candles) > 2 else None

    session_high = high
    adverse = None
    buffer_used = None
    if session_high and last:
        adverse = (session_high - last) / session_high * 100.0
        buffer_pct = 100.0 / leverage if leverage else None
        if buffer_pct:
            buffer_used = adverse / buffer_pct

    return {
        "range_pct": range_pct,
        "position": position,
        "velocity_pct": velocity,
        "vol_ratio": vol_ratio,
        "observed_high": observed_high,
        "observed_low": observed_low,
        "adverse_from_high_pct": adverse,
        "leverage_buffer_pct": (100.0 / leverage) if leverage else None,
        "leverage_buffer_used": buffer_used,
        "samples": float(len(candles)),
    }


def detect(
    quote,
    series: Sequence[Sample],
    indicators: Dict[str, Optional[float]],
    category: str,
    leverage: float,
    market_open: bool,
    params: Optional[dict] = None,
) -> List[Signal]:
    params = params or DEFAULT_PARAMS
    signals: List[Signal] = []
    last = quote.last
    pct = quote.change_pct

    velocity = indicators.get("velocity_pct")
    rapid = float(params.get("rapid_move_pct", 0.6))
    window = int(params.get("rapid_window", 3))
    if velocity is not None and abs(velocity) >= rapid:
        direction = "急涨" if velocity > 0 else "急跌"
        level = "alert" if abs(velocity) >= rapid * 1.8 else "watch"
        signals.append(
            Signal(
                "rapid_move",
                level,
                f"{direction} {_pct(velocity)}",
                f"最近 {window} 个采样点累计变动 {_pct(velocity)}，当前价 {last}",
            )
        )

    vol_ratio = indicators.get("vol_ratio")
    burst = float(params.get("volume_burst_ratio", 3.0))
    if vol_ratio is not None and vol_ratio >= burst:
        level = "alert" if (pct is not None and abs(pct) >= 1.0) else "watch"
        signals.append(
            Signal(
                "volume_burst",
                level,
                f"放量 {_ratio(vol_ratio)}",
                f"最新区间成交量是此前均值 {_ratio(vol_ratio)}，同期涨跌幅 {_pct(pct)}",
            )
        )

    observed_high = indicators.get("observed_high")
    observed_low = indicators.get("observed_low")
    if last is not None and observed_high is not None and last > observed_high:
        level = "alert" if (vol_ratio or 0) >= 2.0 else "watch"
        signals.append(
            Signal(
                "new_high",
                level,
                "刷新监控期新高",
                f"现价 {last} 高于此前监控高点 {observed_high:.4f}"
                + (f"，并伴随放量 {_ratio(vol_ratio)}" if vol_ratio else ""),
            )
        )
    if last is not None and observed_low is not None and last < observed_low:
        level = "alert" if (vol_ratio or 0) >= 2.0 else "watch"
        signals.append(
            Signal(
                "new_low",
                level,
                "刷新监控期新低",
                f"现价 {last} 低于此前监控低点 {observed_low:.4f}"
                + (f"，并伴随放量 {_ratio(vol_ratio)}" if vol_ratio else ""),
            )
        )

    position = indicators.get("position")
    extreme = float(params.get("extreme_position", 0.9))
    if position is not None:
        if position >= extreme:
            signals.append(
                Signal(
                    "near_high",
                    "info",
                    "贴近日内高点",
                    f"现价位于当日区间 {position * 100:.0f}% 分位，上方抛压区更近",
                )
            )
        elif position <= 1.0 - extreme:
            signals.append(
                Signal(
                    "near_low",
                    "info",
                    "贴近日内低点",
                    f"现价位于当日区间 {position * 100:.0f}% 分位，注意下方支撑",
                )
            )

    range_pct = indicators.get("range_pct")
    threshold = float(params.get("amplitude_pct", {}).get(category, 3.0))
    if range_pct is not None and range_pct >= threshold:
        level = "alert" if range_pct >= threshold * 1.5 else "watch"
        signals.append(
            Signal(
                "amplitude",
                level,
                f"日内振幅 {range_pct:.2f}%",
                f"{category} 类阈值 {threshold:.2f}%，振幅已{'明显' if level == 'alert' else ''}放大，"
                "高杠杆下波动被同步放大",
            )
        )

    used = indicators.get("leverage_buffer_used")
    alert = float(params.get("leverage_alert", 0.6))
    watch = float(params.get("leverage_watch", 0.35))
    if used is not None and used >= watch:
        buffer_pct = indicators.get("leverage_buffer_pct") or 0.0
        level = "risk" if used >= alert else "watch"
        signals.append(
            Signal(
                "leverage_buffer",
                level,
                f"已消耗 {used * 100:.0f}% 强平缓冲",
                f"按 {leverage:g}× 杠杆估算，价格反向 {buffer_pct:.2f}% 即触及维持保证金；"
                f"今日自高点已回撤 {indicators.get('adverse_from_high_pct') or 0:.2f}%",
            )
        )

    if market_open and len(series) >= int(params.get("stale_polls", 3)):
        recent = [s.quote_time for s in series[-int(params.get("stale_polls", 3)) :]]
        if recent and len(set(recent)) == 1 and quote.quote_time and quote.quote_time != "—":
            signals.append(
                Signal(
                    "stale",
                    "info",
                    "行情时间未更新",
                    f"连续 {len(recent)} 次采样行情时间都是 {recent[-1]}，可能为延迟或停牌",
                )
            )

    gap = float(params.get("gap_pct", 1.0))
    if quote.open and quote.prev_close:
        gap_pct = (quote.open / quote.prev_close - 1.0) * 100.0
        if abs(gap_pct) >= gap:
            signals.append(
                Signal(
                    "gap",
                    "info",
                    f"跳空开盘 {_pct(gap_pct)}",
                    f"开盘 {quote.open} 相对昨收 {quote.prev_close}，跳空幅度 {_pct(gap_pct)}",
                )
            )

    signals.sort(key=lambda s: -LEVELS.get(s.level, 0))
    return signals


def top_level(signals: Sequence[Signal]) -> str:
    if not signals:
        return "none"
    return max(signals, key=lambda s: LEVELS.get(s.level, 0)).level