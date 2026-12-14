"""Terminal rendering for snapshots."""

from __future__ import annotations

from typing import List, Sequence
from unicodedata import east_asian_width

LEVEL_COLORS = {"risk": "红", "alert": "橙", "watch": "黄", "info": "灰", "none": "—"}
LEVEL_MARKS = {"risk": "!!", "alert": "! ", "watch": "· ", "info": "  ", "none": "  "}

ANSI = {"red": "31", "orange": "33", "yellow": "33", "grey": "2", "bold": "1", "green": "32", "cyan": "36"}
LEVEL_ANSI = {"risk": "31", "alert": "33", "watch": "36", "info": "2"}

CATEGORY_LABELS = {
    "stock": "美股",
    "index": "指数",
    "fx": "外汇",
    "metal": "金属",
    "energy": "能源",
    "crypto": "加密",
}


def _width(text: str) -> int:
    return sum(2 if east_asian_width(ch) in ("W", "F") else 1 for ch in text)


def _pad(text: str, width: int, align: str = "left") -> str:
    gap = max(0, width - _width(text))
    if align == "right":
        return " " * gap + text
    if align == "center":
        left = gap // 2
        return " " * left + text + " " * (gap - left)
    return text + " " * gap


def table(headers: Sequence[str], rows: Sequence[Sequence[str]], aligns: Sequence[str] = None) -> str:
    if not rows:
        return ""
    columns = len(headers)
    aligns = list(aligns) if aligns else ["left"] + ["right"] * (columns - 1)
    widths = [_width(h) for h in headers]
    for row in rows:
        for i, cell in enumerate(row):
            widths[i] = max(widths[i], _width(str(cell)))
    lines = ["  ".join(_pad(h, widths[i]) for i, h in enumerate(headers))]
    lines.append("  ".join("─" * widths[i] for i in range(columns)))
    for row in rows:
        lines.append("  ".join(_pad(str(cell), widths[i], aligns[i]) for i, cell in enumerate(row)))
    return "\n".join(lines)


def _paint(text: str, level: str, color: bool) -> str:
    code = LEVEL_ANSI.get(level)
    if not color or not code:
        return text
    return f"\033[{code}m{text}\033[0m"


def _fmt(value, digits: int = 2, suffix: str = "") -> str:
    if value is None:
        return "—"
    return f"{value:.{digits}f}{suffix}"


def render_snapshot(snapshot: dict, color: bool = False, max_signals: int = 10) -> str:
    lines: List[str] = []
    totals = snapshot["totals"]
    sessions = snapshot["sessions"]

    header = (
        f"Vest 雷达 · 北京 {snapshot['beijing']} / 美东 {snapshot['et']} · "
        f"品种 {totals['live']}/{totals['symbols']} 有行情"
    )
    lines.append(_paint(header, "bold", color) if color else header)

    session_bits = []
    for kind, info in sessions.items():
        name = {"equity": "美股", "futures": "期货", "fx": "外汇", "crypto": "加密"}.get(kind, kind)
        session_bits.append(f"{name}:{info['label']}")
    lines.append("  " + "  ".join(session_bits))

    counts = totals["signals"]
    lines.append(
        f"  信号 风险 {counts.get('risk', 0)} · 异动 {counts.get('alert', 0)} · "
        f"关注 {counts.get('watch', 0)} · 提示 {counts.get('info', 0)}"
    )
    lines.append("")

    rows = []
    for item in snapshot["items"]:
        quote = item["quote"]
        ind = item["indicators"]
        top = item["signals"][0]["title"] if item["signals"] else ""
        level = item["top_level"]
        mark = LEVEL_MARKS.get(level, "  ")
        rows.append(
            [
                f"{mark}{item['id']}",
                CATEGORY_LABELS.get(item["category"], item["category"]),
                _fmt(quote.get("last"), 4),
                _fmt(quote.get("change_pct"), 2, "%"),
                _fmt(ind.get("range_pct"), 2, "%"),
                _fmt((ind.get("position") or 0) * 100 if ind.get("position") is not None else None, 0, "%"),
                f"{item['leverage']:g}x",
                (top[:22] + "…") if len(top) > 22 else top,
            ]
        )
    lines.append(
        table(
            ["品种", "类别", "最新", "涨跌", "振幅", "日内位置", "杠杆", "首要信号"],
            rows,
            aligns=["left", "left", "right", "right", "right", "right", "right", "left"],
        )
    )

    detailed = [item for item in snapshot["items"] if item["signals"] and item["top_level"] in ("risk", "alert", "watch")]
    if detailed:
        lines.append("")
        lines.append("信号明细")
        shown = 0
        for item in detailed:
            for sig in item["signals"]:
                if sig["level"] == "info":
                    continue
                lines.append(
                    "  "
                    + _paint(f"[{sig['label']}]", sig["level"], color)
                    + f" {item['id']} {item['name']} · {sig['title']}"
                )
                lines.append(f"       {sig['detail']}")
                shown += 1
                if shown >= max_signals:
                    break
            if shown >= max_signals:
                break

    lines.append("")
    lines.append("  " + snapshot["disclaimer"])
    return "\n".join(lines)


def render_catalog(items: Sequence, color: bool = False) -> str:
    rows = []
    for item in items:
        source = item.source if item.tradable else "无免费源"
        code = item.code or item.note or "—"
        rows.append([item.id, item.name, CATEGORY_LABELS.get(item.category, item.category), f"{item.leverage:g}x", source, code])
    return table(
        ["品种", "名称", "类别", "杠杆", "数据源", "代码"],
        rows,
        aligns=["left", "left", "left", "right", "left", "left"],
    )