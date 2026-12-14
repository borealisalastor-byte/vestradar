"""Trading calendars without third-party timezone data.

Windows ships no IANA database, so ``zoneinfo`` cannot be trusted to resolve
``America/New_York`` out of the box. US Eastern time is therefore computed from
the DST rule directly: UTC-5 in winter, UTC-4 between the second Sunday of March
and the first Sunday of November.
"""

from __future__ import annotations

import datetime as dt
from typing import Dict, Optional

UTC = dt.timezone.utc
BEIJING = dt.timezone(dt.timedelta(hours=8))

SESSIONS = {
    "equity": "美股个股",
    "index": "指数期货",
    "metal": "金属期货",
    "energy": "能源期货",
    "fx": "外汇",
    "crypto": "加密永续",
}


def _nth_sunday(year: int, month: int, n: int) -> dt.date:
    day = dt.date(year, month, 1)
    offset = (6 - day.weekday()) % 7  # weekday(): Monday=0 ... Sunday=6
    return day + dt.timedelta(days=offset + 7 * (n - 1))


def _last_sunday(year: int, month: int) -> dt.date:
    day = dt.date(year, month, 1)
    nxt = dt.date(year + (month == 12), month % 12 + 1, 1)
    last = nxt - dt.timedelta(days=1)
    return last - dt.timedelta(days=(last.weekday() + 1) % 7)


def dst_bounds(year: int) -> tuple:
    return _nth_sunday(year, 3, 2), _nth_sunday(year, 11, 1)


def is_dst(moment_utc: dt.datetime) -> bool:
    start, end = dst_bounds(moment_utc.year)
    day = moment_utc.date()
    return start <= day < end


def eastern_offset(moment_utc: dt.datetime) -> dt.timedelta:
    return dt.timedelta(hours=-4 if is_dst(moment_utc) else -5)


def to_eastern(moment_utc: dt.datetime) -> dt.datetime:
    """Naive datetime in New York local time."""
    if moment_utc.tzinfo is None:
        moment_utc = moment_utc.replace(tzinfo=UTC)
    return (moment_utc.astimezone(UTC) + eastern_offset(moment_utc)).replace(tzinfo=None)


def to_beijing(moment_utc: dt.datetime) -> dt.datetime:
    if moment_utc.tzinfo is None:
        moment_utc = moment_utc.replace(tzinfo=UTC)
    return moment_utc.astimezone(BEIJING)


def now_utc() -> dt.datetime:
    return dt.datetime.now(UTC)


def _minutes(moment: dt.datetime) -> int:
    return moment.hour * 60 + moment.minute


PRE_OPEN = 4 * 60
REGULAR_OPEN = 9 * 60 + 30
REGULAR_CLOSE = 16 * 60
AFTER_CLOSE = 20 * 60
FUTURES_BREAK_START = 17 * 60
FUTURES_BREAK_END = 18 * 60


def equity_phase(local: dt.datetime) -> str:
    """pre | regular | after | overnight, weekends included."""
    if local.weekday() >= 5:
        return "weekend"
    mins = _minutes(local)
    if PRE_OPEN <= mins < REGULAR_OPEN:
        return "pre"
    if REGULAR_OPEN <= mins < REGULAR_CLOSE:
        return "regular"
    if REGULAR_CLOSE <= mins < AFTER_CLOSE:
        return "after"
    return "overnight"


def futures_open(local: dt.datetime) -> bool:
    """CME-style week: Sunday 18:00 ET to Friday 17:00 ET, daily 17:00-18:00 break."""
    weekday = local.weekday()
    mins = _minutes(local)
    if weekday == 5:  # Saturday
        return False
    if weekday == 6:  # Sunday
        return mins >= FUTURES_BREAK_END
    if weekday == 4:  # Friday
        return mins < FUTURES_BREAK_START
    return not (FUTURES_BREAK_START <= mins < FUTURES_BREAK_END)


PHASE_LABELS = {
    "pre": "盘前",
    "regular": "盘中",
    "after": "盘后",
    "overnight": "隔夜休市",
    "weekend": "周末休市",
    "break": "结算休市",
    "open": "交易中",
    "always": "7×24",
}


def is_market_open(kind: str, moment_utc: Optional[dt.datetime] = None) -> bool:
    moment_utc = moment_utc or now_utc()
    if kind == "crypto":
        return True
    local = to_eastern(moment_utc)
    if kind == "equity":
        return equity_phase(local) in ("pre", "regular", "after")
    return futures_open(local)


def _open_at(kind: str, moment_utc: dt.datetime) -> bool:
    return is_market_open(kind, moment_utc)


def next_open(kind: str, moment_utc: Optional[dt.datetime] = None) -> Optional[dt.datetime]:
    """First UTC instant at or after *moment* where the session is live."""
    moment_utc = moment_utc or now_utc()
    if kind == "crypto":
        return moment_utc
    probe = moment_utc.replace(second=0, microsecond=0)
    for _ in range(60 * 24 * 5):  # five days in minutes
        if _open_at(kind, probe):
            return probe
        probe += dt.timedelta(minutes=1)
    return None


def describe(kind: str, moment_utc: Optional[dt.datetime] = None) -> Dict[str, object]:
    """Everything the UI needs to explain what time it is for this instrument."""
    moment_utc = moment_utc or now_utc()
    local = to_eastern(moment_utc)
    beijing = to_beijing(moment_utc)

    if kind == "crypto":
        phase = "always"
    elif kind == "equity":
        phase = equity_phase(local)
    else:
        if futures_open(local):
            phase = "open"
        elif local.weekday() == 4 and _minutes(local) >= FUTURES_BREAK_START:
            phase = "weekend"
        elif local.weekday() == 5:
            phase = "weekend"
        elif local.weekday() == 6 and _minutes(local) < FUTURES_BREAK_END:
            phase = "weekend"
        else:
            phase = "break"

    opening = next_open(kind, moment_utc)
    seconds = max(0.0, (opening - moment_utc).total_seconds()) if opening else None
    return {
        "kind": kind,
        "phase": phase,
        "label": PHASE_LABELS.get(phase, phase),
        "open": phase in ("pre", "regular", "after", "open", "always"),
        "et": local.strftime("%Y-%m-%d %H:%M"),
        "beijing": beijing.strftime("%Y-%m-%d %H:%M"),
        "dst": is_dst(moment_utc),
        "next_open_et": to_eastern(opening).strftime("%m-%d %H:%M") if opening else None,
        "seconds_to_open": seconds,
    }


def countdown(seconds: Optional[float]) -> str:
    if seconds is None:
        return "—"
    seconds = int(seconds)
    if seconds <= 0:
        return "已开盘"
    days, rest = divmod(seconds, 86400)
    hours, rest = divmod(rest, 3600)
    minutes = rest // 60
    if days:
        return f"{days}天{hours}小时"
    if hours:
        return f"{hours}小时{minutes}分"
    return f"{minutes}分"