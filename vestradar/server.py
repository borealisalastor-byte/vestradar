"""Zero-dependency dashboard server: static page, JSON API and an SSE stream.

The browser no longer polls: the server runs one polling thread (adaptive cadence
from `realtime.Broadcaster`) and pushes every snapshot down `/api/stream`. Each
open tab costs a queue, not a provider request, so ten tabs are as cheap as one.
"""

from __future__ import annotations

import json
import queue
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

from . import symbols as sym

WEB_DIR = Path(__file__).resolve().parent / "web"
HEARTBEAT_SECONDS = 15.0
ADVICE_TTL = 15.0


class AdviceCache:
    """Advice is generated on click, then reused for a few seconds so double
    clicks do not re-query the daily bars."""

    def __init__(self, broadcaster, ttl: float = ADVICE_TTL, finnhub=None) -> None:
        self.broadcaster = broadcaster
        self.ttl = ttl
        self.finnhub = finnhub
        self._items = {}

    def get(self, symbol_id: str) -> dict:
        from . import advice as advice_mod
        from . import providers as providers_mod
        from . import symbols as sym

        key = symbol_id.upper()
        now = time.time()
        cached = self._items.get(key)
        if cached and now - cached[0] < self.ttl:
            return cached[1]
        item = sym.get(key)
        quote = self.broadcaster.eng.quote_for(key)
        if quote is None:
            snapshot = self.broadcaster.snapshot()
            row = next((r for r in snapshot["items"] if r["id"] == key), None)
            if row is None:
                raise KeyError(f"未知品种 {key}")
            quote = self.broadcaster.eng.quote_for(key)
        if quote is None:
            raise KeyError(f"{key} 暂无行情")
        plan = advice_mod.build_advice(item, quote, self.broadcaster.eng.series_for(key))
        payload = plan.to_dict()
        if self.finnhub is not None:
            try:
                payload["crosscheck"] = providers_mod.crosscheck(item, quote, self.finnhub)
            except Exception as exc:  # never break advice because a vendor hiccuped
                payload["crosscheck"] = {"enabled": True, "ok": False, "reason": str(exc)}
        self._items[key] = (now, payload)
        return payload


def _json_bytes(payload) -> bytes:
    return json.dumps(payload, ensure_ascii=False).encode("utf-8")


def make_handler(broadcaster, meta: dict, news=None, advice_cache=None, finnhub=None):
    class Handler(BaseHTTPRequestHandler):
        server_version = "vestradar/0.2"
        protocol_version = "HTTP/1.1"

        # ------------------------------------------------------------------
        def do_GET(self) -> None:  # noqa: N802 - http.server API
            route = urlparse(self.path)
            path = route.path
            try:
                if path in ("/", "/index.html"):
                    self._serve_file(WEB_DIR / "index.html", "text/html; charset=utf-8")
                elif path == "/api/stream":
                    self._serve_stream()
                elif path == "/api/snapshot":
                    force = "force=1" in (route.query or "")
                    self._send_json(broadcaster.snapshot(force=force))
                elif path == "/api/meta":
                    snapshot = broadcaster.snapshot()
                    self._send_json(
                        {
                            **meta,
                            "cadence": {
                                "live_seconds": broadcaster.live_interval,
                                "idle_seconds": broadcaster.idle_interval,
                                "last_round_seconds": round(broadcaster.last_round_seconds, 3),
                                "rounds": broadcaster.rounds,
                                "open_sessions": [k for k, v in snapshot["sessions"].items() if v["open"]],
                            },
                            "news": news.status() if news else {"enabled": False, "reason": "未启用"},
                        }
                    )
                elif path == "/api/crosscheck":
                    query = route.query or ""
                    symbol_id = ""
                    for part in query.split("&"):
                        if part.startswith("id="):
                            symbol_id = part[3:]
                    try:
                        item = sym.get(symbol_id) if symbol_id else None
                    except KeyError:
                        item = None
                    quote = broadcaster.eng.quote_for(symbol_id) if symbol_id else None
                    if item is None or quote is None:
                        self._send_json({"error": "缺少该品种，或暂无行情"}, status=400)
                    else:
                        from . import providers as providers_mod

                        self._send_json(providers_mod.crosscheck(item, quote, finnhub))
                elif path == "/api/advice":
                    query = route.query or ""
                    symbol_id = ""
                    for part in query.split("&"):
                        if part.startswith("id="):
                            symbol_id = part[3:]
                    if not symbol_id:
                        self._send_json({"error": "缺少 id 参数"}, status=400)
                    else:
                        self._send_json(advice_cache.get(symbol_id))
                elif path == "/api/news":
                    self._send_json(news.payload() if news else {"enabled": False, "items": []})
                elif path == "/api/health":
                    self._send_json(
                        {
                            "ok": True,
                            "snapshot_age_seconds": round(broadcaster.snapshot_age, 2),
                            "rounds": broadcaster.rounds,
                            "subscribers": broadcaster.subscriber_count,
                        }
                    )
                else:
                    self.send_error(404, "not found")
            except (BrokenPipeError, ConnectionResetError):
                return
            except Exception as exc:  # never leak a traceback to the browser
                try:
                    self._send_json({"error": str(exc)}, status=500)
                except (BrokenPipeError, ConnectionResetError):
                    return

        # ------------------------------------------------------------------
        def _send_json(self, payload, status: int = 200) -> None:
            body = _json_bytes(payload)
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _serve_file(self, path: Path, content_type: str) -> None:
            if not path.is_file():
                self.send_error(404, "page missing")
                return
            body = path.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _serve_stream(self) -> None:
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Connection", "keep-alive")
            self.send_header("X-Accel-Buffering", "no")
            self.end_headers()
            channel = broadcaster.subscribe()
            try:
                self.wfile.write(b"retry: 2000\n\n")
                self.wfile.flush()
                while True:
                    try:
                        snapshot = channel.get(timeout=HEARTBEAT_SECONDS)
                    except queue.Empty:
                        self.wfile.write(b": ping\n\n")
                        self.wfile.flush()
                        continue
                    self.wfile.write(b"data: " + _json_bytes(snapshot) + b"\n\n")
                    self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError, OSError):
                return
            finally:
                broadcaster.unsubscribe(channel)

        def handle_error(self, request, client_address) -> None:
            """Browser tabs closing an SSE stream is normal; do not spam tracebacks."""
            import sys as _sys

            exc = _sys.exc_info()[1]
            if isinstance(exc, (ConnectionAbortedError, ConnectionResetError, BrokenPipeError)):
                return
            super().handle_error(request, client_address)

        def log_message(self, fmt: str, *args) -> None:  # keep the console clean
            return

    return Handler


def serve(
    broadcaster,
    meta: dict,
    host: str = "127.0.0.1",
    port: int = 8765,
    open_browser: bool = False,
    news=None,
    finnhub=None,
) -> None:
    broadcaster.start()
    advice_cache = AdviceCache(broadcaster, finnhub=finnhub)
    httpd = ThreadingHTTPServer((host, port), make_handler(broadcaster, meta, news, advice_cache, finnhub))
    httpd.daemon_threads = True
    url = f"http://{host}:{port}/"
    print(f"看板已启动：{url}    （SSE 推送，Ctrl+C 结束）")
    print(f"刷新节奏：开市 {broadcaster.live_interval:g}s / 休市 {broadcaster.idle_interval:g}s（自适应）")
    if news is not None and news.enabled:
        print(f"新闻催化：已启用（Tavily，{news.ttl:g}s 缓存）")
    else:
        print("新闻催化：未启用（设置 TAVILY_API_KEY 后可开启）")
    if open_browser:
        import threading

        threading.Timer(0.7, lambda: webbrowser.open(url)).start()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\n已停止。")
    finally:
        broadcaster.stop()
        httpd.server_close()