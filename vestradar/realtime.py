"""Real-time plumbing: concurrent fetching and an adaptive polling broadcaster.

Three free sources are queried in parallel (and Gate's pairs are sharded), so a
full 64-symbol round trip costs roughly the slowest single request instead of the
sum of all of them. Measured on 2026-11-25: tencent 0.16s, sina 0.08s, gate 0.20s
per pair -> a 21-symbol round trip lands in ~0.3–0.6s, which is what makes a
1–2 second dashboard cadence honest rather than aspirational.
"""

from __future__ import annotations

import queue
import threading
import time
from concurrent.futures import ThreadPoolExecutor, wait
from typing import Dict, List, Optional, Sequence

from . import clock, engine, providers
from . import symbols as sym

LIVE_INTERVAL = 1.2
IDLE_INTERVAL = 20.0
SLOW_INTERVAL = 5.0
HTTP_TIMEOUT = 5.0


def fetch_parallel(
    items: Sequence[sym.Symbol],
    registry: Dict[str, providers.Provider] = None,
    max_workers: int = 8,
) -> Dict[str, providers.Quote]:
    """Fetch every symbol, one task per source — and one task per Gate pair."""
    registry = registry or providers.DEFAULT_PROVIDERS
    tasks: List[tuple] = []
    results: Dict[str, providers.Quote] = {}
    for item in items:
        if not item.tradable:
            results[item.id] = providers._failed(item, item.note or "未配置数据源")
            continue
        provider = registry.get(item.source)
        if provider is None:
            results[item.id] = providers._failed(item, f"未知数据源 {item.source}")
            continue
        tasks.append((item, provider))

    if not tasks:
        return results

    # One 42-code Tencent request measured 2–6s, which alone breaks a 1s cadence.
    # Everything is therefore sharded small enough that the round trip is bounded
    # by the slowest single request rather than by the largest batch.
    shard = {"tencent": 21, "sina": 8, "gate": 1}
    batches: List[tuple] = []
    by_source: Dict[str, List[sym.Symbol]] = {}
    for item, _provider in tasks:
        by_source.setdefault(item.source, []).append(item)
    for source, subset in by_source.items():
        size = shard.get(source, 12)
        for start in range(0, len(subset), size):
            batches.append((source, subset[start : start + size]))

    with ThreadPoolExecutor(max_workers=max(max_workers, len(batches))) as pool:
        futures = {
            pool.submit(registry[source].fetch, subset): (source, subset)
            for source, subset in batches
        }
        wait(futures, timeout=14.0)
        for future, (source, subset) in futures.items():
            try:
                results.update(future.result(timeout=6.0))
            except Exception as exc:  # keep the dashboard alive on any failure
                for item in subset:
                    results.setdefault(item.id, providers._failed(item, f"抓取失败 {exc}"))
    return results


class Broadcaster:
    """Polls on a timer and fan-outs every snapshot to SSE subscribers."""

    def __init__(
        self,
        eng: engine.Engine,
        live_interval: float = LIVE_INTERVAL,
        idle_interval: float = IDLE_INTERVAL,
        slow_interval: float = SLOW_INTERVAL,
        max_clients: int = 16,
    ) -> None:
        self.eng = eng
        self.live_interval = max(0.5, float(live_interval))
        self.idle_interval = max(self.live_interval, float(idle_interval))
        self.slow_interval = float(slow_interval)
        self.max_clients = max_clients
        self._subscribers: List[queue.Queue] = []
        self._lock = threading.Lock()
        self._snapshot: Optional[dict] = None
        self._snapshot_at = 0.0
        self._last_round = 0.0
        self._thread: Optional[threading.Thread] = None
        self._stop = threading.Event()
        self.rounds = 0
        self.last_round_seconds = 0.0

    # -- lifecycle ------------------------------------------------------
    def start(self) -> "Broadcaster":
        if self._thread and self._thread.is_alive():
            return self
        self._thread = threading.Thread(target=self._loop, name="vestradar-poller", daemon=True)
        self._thread.start()
        return self

    def stop(self) -> None:
        self._stop.set()

    # -- data -----------------------------------------------------------
    def snapshot(self, force: bool = False) -> dict:
        if force or self._snapshot is None:
            self._snapshot = self.eng.poll()
            self._snapshot_at = time.time()
        return self._snapshot

    @property
    def snapshot_age(self) -> float:
        return time.time() - self._snapshot_at if self._snapshot_at else 0.0

    def interval_for(self, snapshot: Optional[dict] = None) -> float:
        snapshot = snapshot or self._snapshot
        if not snapshot:
            return self.live_interval
        open_kinds = [info for info in snapshot["sessions"].values() if info["open"]]
        if not open_kinds:
            return self.idle_interval
        return self.live_interval

    # -- subscribers ----------------------------------------------------
    def subscribe(self) -> queue.Queue:
        channel: queue.Queue = queue.Queue(maxsize=4)
        with self._lock:
            if len(self._subscribers) >= self.max_clients:
                drop = self._subscribers.pop(0)
                drop.put_nowait({"event": "closed", "reason": "too many clients"})
            self._subscribers.append(channel)
        if self._snapshot:
            channel.put_nowait(self._snapshot)
        return channel

    def unsubscribe(self, channel: queue.Queue) -> None:
        with self._lock:
            if channel in self._subscribers:
                self._subscribers.remove(channel)

    @property
    def subscriber_count(self) -> int:
        with self._lock:
            return len(self._subscribers)

    def _broadcast(self, snapshot: dict) -> None:
        with self._lock:
            subscribers = list(self._subscribers)
        for channel in subscribers:
            try:
                channel.put_nowait(snapshot)
            except queue.Full:
                try:
                    channel.get_nowait()
                    channel.put_nowait(snapshot)
                except (queue.Empty, queue.Full):
                    continue

    # -- loop -----------------------------------------------------------
    def _loop(self) -> None:
        while not self._stop.is_set():
            started = time.time()
            try:
                snapshot = self.eng.poll()
                self.last_round_seconds = time.time() - started
                self._snapshot = snapshot
                self._snapshot_at = time.time()
                self.rounds += 1
                self._broadcast(snapshot)
            except Exception:  # engine already degrades to failed quotes; never die
                time.sleep(self.slow_interval)
                continue
            # Never run faster than the network allows: keep a small cushion on top
            # of the slowest observed round so snapshots do not queue up.
            target = max(self.interval_for(snapshot), self.last_round_seconds * 1.15)
            wait_for = target - (time.time() - started)
            self._stop.wait(max(0.2, wait_for))


def open_sessions(snapshot: dict) -> List[str]:
    return [kind for kind, info in snapshot.get("sessions", {}).items() if info.get("open")]


def describe_cadence(live: float, idle: float) -> str:
    return f"开市 {live:g}s / 休市 {idle:g}s 自适应刷新"


def now_label() -> str:
    return clock.to_beijing(clock.now_utc()).strftime("%H:%M:%S")