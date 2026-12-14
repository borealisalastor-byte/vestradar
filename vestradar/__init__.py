"""vestradar - real-time monitoring for the 64 Vest Markets perpetual markets.

Zero third-party dependencies: quotes come from free public endpoints, signals
are transparent rules, and the dashboard is a single static page served by the
standard library. Offline replay keeps every demo and test hermetic.

    from vestradar import engine, providers, symbols

    items = [symbols.get("AAPL"), symbols.get("ES")]
    eng = engine.Engine(items, providers.fetch_all)
    print(eng.poll()["totals"])
"""

from __future__ import annotations

from . import clock, config, engine, providers, replay, signals, symbols

__version__ = "0.4.0"
__all__ = ["clock", "config", "engine", "providers", "replay", "signals", "symbols", "__version__"]