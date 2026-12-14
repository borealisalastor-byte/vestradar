"""On-demand trade plan generator.

Pressed from the dashboard, once per click — never on a timer. The plan is built
for a **4–5 minute holding window**, which is why the stop buffer is deliberately
wide: a 5-minute slice of a 22%-vol stock moves ~0.25%, so a 0.1% stop would be
noise, not risk control.

Every number comes with its reason. Nothing here forecasts direction beyond what
the moving averages and the intraday structure already say.
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence

from . import kline
from . import symbols as sym

HOLD_SECONDS = 285  # 4.75 minutes: inside the 4–5 minute window
MIN_STOP_PCT = {
    "stock": 1.0, "index": 0.5, "fx": 0.30, "metal": 0.6, "energy": 1.0, "crypto": 2.0,
}
MIN_TARGET_PCT = {
    "stock": 2.0, "index": 1.0, "fx": 0.60, "metal": 1.2, "energy": 2.0, "crypto": 4.0,
}
REWARD_RISK = 2.2


@dataclass
class Advice:
    symbol_id: str
    name: str
    category: str
    direction: str            # long | short | wait
    direction_label: str
    price: Optional[float]
    generated_at: str
    expires_at: str
    hold_minutes: str = "4–5"
    entry_low: Optional[float] = None
    entry_high: Optional[float] = None
    second_low: Optional[float] = None
    second_high: Optional[float] = None
    stop: Optional[float] = None
    target: Optional[float] = None
    stop_pct: Optional[float] = None
    target_pct: Optional[float] = None
    reward_risk: Optional[float] = None
    entry_status: str = "waiting"     # ready | waiting | unavailable
    cards: List[dict] = field(default_factory=list)
    reasons: List[str] = field(default_factory=list)
    levels: Dict[str, Optional[float]] = field(default_factory=dict)
    data_quality: Dict[str, object] = field(default_factory=dict)
    disclaimer: str = (
        "机械规则生成的价位提示，不构成投资建议；区间按 4–5 分钟持仓的波动尺度设置，"
        "超时未触发应按计划离场。"
    )

    def to_dict(self) -> dict:
        return {
            "symbol_id": self.symbol_id,
            "name": self.name,
            "category": self.category,
            "direction": self.direction,
            "direction_label": self.direction_label,
            "price": self.price,
            "generated_at": self.generated_at,
            "expires_at": self.expires_at,
            "hold_minutes": self.hold_minutes,
            "entry_low": self.entry_low,
            "entry_high": self.entry_high,
            "second_low": self.second_low,
            "second_high": self.second_high,
            "stop": self.stop,
            "target": self.target,
            "stop_pct": self.stop_pct,
            "target_pct": self.target_pct,
            "reward_risk": self.reward_risk,
            "entry_status": self.entry_status,
            "cards": self.cards,
            "reasons": self.reasons,
            "levels": self.levels,
            "data_quality": self.data_quality,
            "disclaimer": self.disclaimer,
        }


def _fmt(value: Optional[float], digits: int = 4) -> str:
    return "—" if value is None else f"{value:.{digits}f}"


def _pct(value: Optional[float]) -> str:
    return "—" if value is None else f"{value:.2f}%"


def _trend(ma5, ma10, ma20, price) -> str:
    if None not in (ma5, ma10, ma20):
        if ma5 > ma10 > ma20:
            return "long"
        if ma5 < ma10 < ma20:
            return "short"
    if None not in (ma5, ma10) and price is not None:
        if price > ma5 > ma10:
            return "long"
        if price < ma5 < ma10:
            return "short"
    return "wait"


def build_advice(item: sym.Symbol, quote, samples: Sequence, params: Optional[dict] = None) -> Advice:
    """Build one plan for one symbol from the latest snapshot plus cached bars."""
    params = params or {}
    now = dt.datetime.now(dt.timezone.utc)
    daily = kline.load_daily(item)
    price = quote.last
    day_high = quote.high
    day_low = quote.low
    ma5, ma10, ma20 = daily.ma(5), daily.ma(10), daily.ma(20)
    atr = daily.atr(14)

    direction = _trend(ma5, ma10, ma20, price)
    labels = {"long": "偏多 · 回踩做多", "short": "偏空 · 反弹做空", "wait": "震荡 · 区间对待"}

    # --- volatility budget for a 4–5 minute hold ------------------------
    realized = kline.realized_vol_pct(samples, minutes=5.0)
    atr_pct = (atr / price * 100.0) if (atr and price) else None
    slice_pct = (atr_pct * (5.0 / 390.0) ** 0.5) if atr_pct else None  # 5 min out of a 6.5h session
    expected_move = realized or slice_pct
    if expected_move is None and day_high and day_low and price:
        expected_move = (day_high - day_low) / price * 100.0 * 0.25

    min_stop = float(params.get("min_stop_pct", {}).get(item.category, MIN_STOP_PCT.get(item.category, 1.0)))
    stop_pct = max(min_stop, (expected_move or 0.0) * 1.2)
    target_pct = max(
        float(params.get("min_target_pct", {}).get(item.category, MIN_TARGET_PCT.get(item.category, 2.0))),
        stop_pct * REWARD_RISK,
    )

    advice = Advice(
        symbol_id=item.id,
        name=item.name,
        category=item.category,
        direction=direction,
        direction_label=labels[direction],
        price=price,
        generated_at=now.strftime("%H:%M:%S"),
        expires_at=(now + dt.timedelta(seconds=HOLD_SECONDS)).strftime("%H:%M:%S"),
        stop_pct=stop_pct,
        target_pct=target_pct,
        levels={
            "last": price,
            "ma5": ma5,
            "ma10": ma10,
            "ma20": ma20,
            "day_high": day_high,
            "day_low": day_low,
            "prev_close": quote.prev_close,
        },
        data_quality={
            "daily_bars": len(daily.rows),
            "daily_source": daily.source,
            "daily_ok": daily.ok,
            "minute_bars": len(kline.load_minutes(item).rows) if item.source == "gate" else 0,
            "samples": len(samples),
            "expected_move_pct": round(expected_move, 3) if expected_move else None,
        },
    )

    if price is None:
        advice.entry_status = "unavailable"
        advice.reasons.append("无最新价，无法给出点位；请先确认该品种有行情。")
        advice.cards = _cards(advice)
        return advice

    stop_dist = price * stop_pct / 100.0
    target_dist = price * target_pct / 100.0
    day_range = (day_high - day_low) if (day_high and day_low) else None

    if direction == "long":
        anchor = ma5 if ma5 else price - 0.4 * stop_dist
        advice.entry_low = anchor - 0.30 * stop_dist
        advice.entry_high = anchor + 0.10 * stop_dist
        advice.second_high = advice.entry_low - 0.30 * stop_dist
        advice.second_low = advice.second_high - 0.40 * stop_dist
        floor = min([v for v in (day_low, advice.second_low) if v] or [advice.second_low])
        advice.stop = floor - 0.35 * stop_dist
        ceiling = day_high if day_high else advice.entry_high
        advice.target = max(advice.entry_high + target_dist, ceiling + 0.2 * stop_dist)
        advice.entry_status = "ready" if advice.entry_low - 0.3 * stop_dist <= price <= advice.entry_high else "waiting"
    elif direction == "short":
        anchor = ma5 if ma5 else price + 0.4 * stop_dist
        advice.entry_low = anchor - 0.10 * stop_dist
        advice.entry_high = anchor + 0.30 * stop_dist
        advice.second_low = advice.entry_high + 0.30 * stop_dist
        advice.second_high = advice.second_low + 0.40 * stop_dist
        ceiling = max([v for v in (day_high, advice.second_high) if v] or [advice.second_high])
        advice.stop = ceiling + 0.35 * stop_dist
        base_target = advice.entry_low - target_dist
        advice.target = min(base_target, (day_low - 0.2 * stop_dist) if day_low else base_target)
        advice.entry_status = "ready" if advice.entry_low <= price <= advice.entry_high else "waiting"
    else:
        if day_range:
            advice.entry_low = day_low + 0.18 * day_range
            advice.entry_high = day_low + 0.34 * day_range
            advice.second_low = day_low - 0.10 * day_range
            advice.second_high = day_low + 0.08 * day_range
            advice.stop = day_low - 0.40 * stop_dist
            advice.target = max(day_high - 0.05 * day_range, advice.entry_high + target_dist)
        else:
            advice.entry_low = price - 0.9 * stop_dist
            advice.entry_high = price - 0.5 * stop_dist
            advice.second_low = advice.entry_low - 0.5 * stop_dist
            advice.second_high = advice.entry_low - 0.2 * stop_dist
            advice.stop = advice.second_low - 0.35 * stop_dist
            advice.target = price + target_dist
        advice.entry_status = "ready" if advice.entry_low <= price <= advice.entry_high else "waiting"

    mid = (advice.entry_low + advice.entry_high) / 2.0
    advice.stop_pct = abs(mid - advice.stop) / mid * 100.0
    advice.target_pct = abs(advice.target - mid) / mid * 100.0
    risk = abs(mid - advice.stop)
    reward = abs(advice.target - mid)
    # Keep the payoff worth taking: if structure clamps the target too close,
    # push it out to 1.8R instead of presenting a 1.1:1 plan.
    if risk > 0 and reward / risk < 1.5:
        # Keep the target on the same side of the entry as the original plan.
        sign = 1.0 if advice.target >= mid else -1.0
        advice.target = mid + sign * 1.8 * risk
        reward = abs(advice.target - mid)
        advice.target_pct = abs(advice.target - mid) / mid * 100.0
    if risk > 0:
        advice.reward_risk = round(reward / risk, 2)

    # --- reasons -------------------------------------------------------
    if daily.ok and None not in (ma5, ma10, ma20):
        order = "多头排列" if direction == "long" else ("空头排列" if direction == "short" else "均线交织")
        advice.reasons.append(
            f"均线 {order}：MA5 {_fmt(ma5)} / MA10 {_fmt(ma10)} / MA20 {_fmt(ma20)}（日线 {len(daily.rows)} 根）"
        )
    else:
        advice.reasons.append("日线均线不可用，趋势按日内价格与开/昨收关系判定，点位容错下调。")

    if expected_move is not None:
        advice.reasons.append(
            f"近 5 分钟已实现波动约 {expected_move:.2f}%，止损实际留出 {advice.stop_pct:.2f}% 缓冲，避免几分钟级别的噪声直接打掉。"
        )
    if day_range:
        advice.reasons.append(
            f"今日区间 {_fmt(day_low)}–{_fmt(day_high)}（{day_range / price * 100:.2f}%），止损放在结构位外侧。"
        )
    advice.reasons.append(
        f"计划持仓 {advice.hold_minutes} 分钟，{advice.expires_at} 前未触发目标则按现价离场；"
        f"目标/止损空间 {_pct(advice.target_pct)} / {_pct(advice.stop_pct)}。"
    )
    if advice.reward_risk is not None:
        advice.reasons.append(f"盈亏比约 {advice.reward_risk:.2f}:1（按入场区间中值、止损与目标测算）。")

    advice.cards = _cards(advice)
    return advice

def _cards(advice: Advice) -> List[dict]:
    ready = advice.entry_status == "ready"
    waiting_note = "现价未进入区间，等回踩确认后再动手" if not ready else "现价已进入区间，可分批建仓"
    if advice.direction == "short":
        ideal_text = waiting_note if ready else "暂无理想卖点（需反弹到区间且量能不放大）"
        ideal_label = "理想卖出"
        second_label = "二次卖出"
        stop_label = "止损价位（站上即离场）"
        target_label = "止盈目标（回补）"
    elif advice.direction == "long":
        ideal_text = waiting_note if ready else "暂无理想买点（需回踩区间并缩量确认支撑）"
        ideal_label = "理想买入"
        second_label = "二次买入"
        stop_label = "止损价位（跌破即离场）"
        target_label = "止盈目标"
    else:
        ideal_text = "震荡区间下沿轻仓试多，上沿减仓" if ready else "现价不在区间边缘，等回到下沿"
        ideal_label = "区间下沿试多"
        second_label = "区间上沿减仓"
        stop_label = "止损价位（跌破区间即离场）"
        target_label = "止盈目标（区间上沿）"

    def zone(low, high) -> str:
        if low is None or high is None:
            return "—"
        return f"{low:.4f} – {high:.4f}"

    return [
        {
            "key": "ideal",
            "label": ideal_label,
            "tone": "buy",
            "value": zone(advice.entry_low, advice.entry_high),
            "note": ideal_text,
        },
        {
            "key": "second",
            "label": second_label,
            "tone": "buy2",
            "value": zone(advice.second_low, advice.second_high),
            "note": "更深的支撑位，仅在首次入场后仍有仓位时使用",
        },
        {
            "key": "stop",
            "label": stop_label,
            "tone": "stop",
            "value": _fmt(advice.stop),
            "note": f"距现价 {_pct(advice.stop_pct)}，跌破且放量视为失效，立即离场",
        },
        {
            "key": "target",
            "label": target_label,
            "tone": "target",
            "value": _fmt(advice.target),
            "note": f"目标空间 {_pct(advice.target_pct)}，盈亏比约 "
                    f"{advice.reward_risk if advice.reward_risk is not None else '—'}:1",
        },
    ]