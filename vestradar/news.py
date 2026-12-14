"""Optional news catalyst layer backed by Tavily.

Tavily is a retrieval/search API — it does **not** provide quotes. It is used here
only to surface recent headlines and events for the symbols that are already
signalling, which is a different job from pricing.

Design rules:

* disabled unless ``TAVILY_API_KEY`` (or ``tavily_api_key`` in config) is present;
* never blocks the quote pipeline — failures degrade to "no news", never to an error;
* one query per symbol per TTL, capped per cycle, so a 1-second dashboard cannot
  turn into a 1-second search storm;
* every item keeps its source URL so a claim can be checked.
"""

from __future__ import annotations

import json
import os
import threading
import time
import urllib.error
import urllib.request
from typing import Dict, List, Optional, Sequence

ENDPOINT = "https://api.tavily.com/search"
DEFAULT_TTL = 900.0
MAX_SYMBOLS = 4
MAX_ITEMS_PER_SYMBOL = 3

QUERY_SUFFIX = "stock news today catalyst"
CATEGORIES_WITH_NEWS = {"stock", "index", "crypto", "energy", "metal"}


class NewsFeed:
    def __init__(
        self,
        api_key: Optional[str] = None,
        ttl: float = DEFAULT_TTL,
        max_symbols: int = MAX_SYMBOLS,
        fetcher=None,
    ) -> None:
        self.api_key = api_key or os.environ.get("TAVILY_API_KEY", "")
        self.ttl = max(60.0, float(ttl))
        self.max_symbols = max(1, int(max_symbols))
        self._fetcher = fetcher or _tavily_search
        self._cache: Dict[str, dict] = {}
        self._lock = threading.Lock()
        self._last_error = ""

    @property
    def enabled(self) -> bool:
        return bool(self.api_key)

    def status(self) -> dict:
        return {
            "enabled": self.enabled,
            "reason": "" if self.enabled else "未配置 TAVILY_API_KEY",
            "ttl_seconds": self.ttl,
            "cached_symbols": len(self._cache),
            "last_error": self._last_error,
        }

    # ------------------------------------------------------------------
    def refresh(self, items: Sequence) -> None:
        """Refresh headlines for the highest-priority symbols; safe to call often."""
        if not self.enabled:
            return
        candidates = [item for item in items if item.category in CATEGORIES_WITH_NEWS][: self.max_symbols]
        now = time.time()
        for item in candidates:
            with self._lock:
                cached = self._cache.get(item.id)
                if cached and now - cached["at"] < self.ttl:
                    continue
            try:
                rows = self._fetcher(self.api_key, item)
            except Exception as exc:  # network / quota / auth: degrade, never raise
                self._last_error = f"{type(exc).__name__}: {exc}"
                rows = []
            with self._lock:
                self._cache[item.id] = {"at": now, "items": rows}

    def payload(self) -> dict:
        with self._lock:
            symbols = {
                symbol_id: sorted(entry["items"], key=lambda row: -row.get("score", 0))
                for symbol_id, entry in self._cache.items()
                if entry["items"]
            }
        return {
            "enabled": self.enabled,
            "reason": self.status()["reason"],
            "ttl_seconds": self.ttl,
            "symbols": symbols,
            "note": "新闻仅作事件提示，未经人工核实，不构成投资建议",
        }


def _tavily_search(api_key: str, item) -> List[dict]:
    query = f"{item.name} {item.id} {QUERY_SUFFIX}"
    body = json.dumps(
        {
            "api_key": api_key,
            "query": query,
            "topic": "news",
            "search_depth": "basic",
            "max_results": MAX_ITEMS_PER_SYMBOL,
            "include_answer": False,
        }
    ).encode("utf-8")
    request = urllib.request.Request(
        ENDPOINT,
        data=body,
        headers={"Content-Type": "application/json", "User-Agent": "vestradar/0.2"},
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=8.0) as response:
        payload = json.loads(response.read().decode("utf-8", errors="replace"))
    rows = []
    for row in payload.get("results", [])[:MAX_ITEMS_PER_SYMBOL]:
        rows.append(
            {
                "title": (row.get("title") or "").strip()[:160],
                "url": row.get("url", ""),
                "published": row.get("published_date", ""),
                "score": float(row.get("score") or 0.0),
            }
        )
    return rows


def symbols_needing_news(snapshot: dict, limit: int = MAX_SYMBOLS) -> List:
    """Highest-severity rows first: news only matters where something is moving."""
    from . import signals as sig
    from . import symbols as sym

    ranked = sorted(
        snapshot.get("items", []),
        key=lambda row: (-sig.LEVELS.get(row["top_level"], -1), -(abs(row["quote"].get("change_pct") or 0.0))),
    )
    out = []
    for row in ranked:
        if len(out) >= limit:
            break
        if not row["quote"]["ok"]:
            continue
        try:
            out.append(sym.get(row["id"]))
        except KeyError:
            continue
    return out