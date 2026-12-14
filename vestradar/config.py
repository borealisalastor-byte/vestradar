"""Configuration loading with sane defaults."""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

from . import signals
from . import symbols as sym

DEFAULTS: Dict[str, object] = {
    "watchlist": [
        "AAPL", "NVDA", "TSLA", "AMZN", "GOOGL", "ES", "NQ", "YM",
        "BTC", "ETH", "EUR-USD", "GC", "CL",
    ],
    "refresh_seconds": 5,
    "history": 240,
    "server": {"host": "127.0.0.1", "port": 8765},
    "signals": copy.deepcopy(signals.DEFAULT_PARAMS),
    "replay": {"file": "data/replay/markets.json", "loop": True},
    "finnhub": {"keys": [], "per_minute": 60, "crosscheck_threshold_pct": 0.35},
    "loop_interval_seconds": 3,
}

CONFIG_NAMES = ("config.json", "config.example.json")


def _deep_merge(base: dict, override: dict) -> dict:
    out = copy.deepcopy(base)
    for key, value in (override or {}).items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _deep_merge(out[key], value)
        else:
            out[key] = value
    return out


def find_config(start: Optional[Path] = None) -> Optional[Path]:
    start = Path(start or ".").resolve()
    for directory in [start, *start.parents]:
        for name in CONFIG_NAMES:
            candidate = directory / name
            if candidate.is_file():
                return candidate
    return None


def load(path=None) -> dict:
    """Load config, merging over defaults. Missing file -> pure defaults."""
    config = copy.deepcopy(DEFAULTS)
    if path is None:
        path = find_config()
    elif not Path(path).is_file():
        raise FileNotFoundError(f"config not found: {path}")
    if path is not None:
        raw = json.loads(Path(path).read_text(encoding="utf-8"))
        config = _deep_merge(config, raw)
        config["_path"] = str(Path(path).resolve())
    return config


def finnhub_keys(config: dict = None) -> list:
    """Keys come from the environment first, then the local config file.

    They are never written into the repository: config.json is gitignored and the
    examples ship an empty list.
    """
    import os

    raw = os.environ.get("FINNHUB_API_KEYS") or os.environ.get("FINNHUB_API_KEY") or ""
    keys = [part.strip() for part in raw.replace(";", ",").split(",") if part.strip()]
    if not keys and config:
        keys = [str(k).strip() for k in (config.get("finnhub") or {}).get("keys") or [] if str(k).strip()]
    return keys


def resolve_watchlist(config: dict) -> Tuple[List[sym.Symbol], List[str]]:
    """Map configured ids to catalog entries; unknown ids are reported, not fatal."""
    items: List[sym.Symbol] = []
    warnings: List[str] = []
    seen = set()
    for symbol_id in config.get("watchlist", []):
        key = str(symbol_id).strip()
        if not key or key.upper() in seen:
            continue
        seen.add(key.upper())
        try:
            items.append(sym.get(key))
        except KeyError:
            warnings.append(f"未知品种 {key}，已跳过（可用 starkit 式的自定义条目扩展 symbols.py）")
    if not items:
        items = [sym.get("AAPL")]
        warnings.append("watchlist 为空，已回退到 AAPL")
    return items, warnings


def save_template(path) -> Path:
    path = Path(path)
    payload = copy.deepcopy(DEFAULTS)
    payload["_说明"] = "watchlist 支持目录内任意品种 id；refresh_seconds 控制轮询间隔"
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def replay_path(config: dict, base: Optional[Path] = None) -> Path:
    configured = Path(config.get("replay", {}).get("file", "data/replay/markets.json"))
    if configured.is_absolute():
        return configured
    roots = [Path(base) if base else Path(".").resolve()]
    if config.get("_path"):
        roots.insert(0, Path(config["_path"]).resolve().parent)
    package_root = Path(__file__).resolve().parent.parent
    roots.append(package_root)
    for root in roots:
        candidate = root / configured
        if candidate.is_file():
            return candidate
    return roots[-1] / configured