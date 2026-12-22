"""asyncio HTTP server: static pages, WebSocket telemetry/commands, MJPEG debug streams.

Routes
------
/                    -> dashboard
/projector.html      fullscreen projector output (no UI)
/dashboard.html      laptop-only control dashboard
/ws                  WebSocket (JSON messages, see README "Protocol")
/stream/<stage>      MJPEG stream of a processing stage or "mosaic"
/api/state           JSON snapshot (last telemetry + transition history)
"""
from __future__ import annotations

import asyncio
import json
import mimetypes
import os
import threading
import time
from collections import Counter
from typing import Any
from urllib.parse import unquote, urlsplit

import cv2

from . import debugviz
from .config import ROOT, SCHEMA, ConfigStore
from .engine import Engine
from .events import Event, EventBus
from .websocket import WebSocket, handshake_response

WEB_ROOT = os.path.join(ROOT, "web")
mimetypes.add_type("text/javascript", ".js")
mimetypes.add_type("text/css", ".css")


class Client:
    def __init__(self, ws: WebSocket, role: str = "unknown"):
        self.ws = ws
        self.role = role
        self.msgs: list[str] = []
        self.frame: str | None = None
        self.wake = asyncio.Event()

    def push(self, text: str, is_frame: bool = False) -> None:
        if is_frame:
            self.frame = text          # only the newest telemetry matters to a slow client
        else:
            self.msgs.append(text)
            if len(self.msgs) > 500:
                del self.msgs[:100]
        self.wake.set()

    async def writer(self) -> None:
        while not self.ws.closed:
            await self.wake.wait()
            self.wake.clear()
            msgs, self.msgs = self.msgs, []
            frame, self.frame = self.frame, None
            try:
                for m in msgs:
                    await self.ws.send_text(m)
                if frame is not None:
                    await self.ws.send_text(frame)
            except (ConnectionError, OSError):
                return


class StreamHub:
    """Latest JPEG per debug stage; the publisher thread encodes only subscribed stages."""

    def __init__(self):
        self.subs: Counter = Counter()
        self.latest: dict[str, tuple[int, bytes]] = {}
        self.cond: asyncio.Condition | None = None
        self._lock = threading.Lock()

    def wanted(self) -> list[str]:
        with self._lock:
            return [k for k, v in self.subs.items() if v > 0]

    def sub(self, stage: str, delta: int) -> None:
        with self._lock:
            self.subs[stage] += delta

    async def publish(self, stage: str, data: bytes) -> None:
        seq = self.latest.get(stage, (0, b""))[0] + 1
        self.latest[stage] = (seq, data)
        async with self.cond:
            self.cond.notify_all()

    async def next(self, stage: str, seq: int, timeout: float = 3.0) -> tuple[int, bytes] | None:
        async with self.cond:
            try:
                await asyncio.wait_for(self.cond.wait_for(lambda: self.latest.get(stage, (0,))[0] != seq), timeout)
            except asyncio.TimeoutError:
                pass
        return self.latest.get(stage)


class Server:
    def __init__(self, engine: Engine, cfg: ConfigStore, bus: EventBus, host: str, port: int):
        self.engine, self.cfg, self.bus = engine, cfg, bus
        self.host, self.port = host, port
        self.clients: set[Client] = set()
        self.streams = StreamHub()
        self.loop: asyncio.AbstractEventLoop | None = None
        self._stop = threading.Event()

    # ------------------------------------------------------------- engine -> clients
    def on_telemetry(self, text: str) -> None:
        if self.loop:
            self.loop.call_soon_threadsafe(self._broadcast, text, True)

    def on_event(self, ev: Event) -> None:
        if self.loop:
            msg = json.dumps({"type": "event", "event": ev.to_dict(), "history": self.engine.history()[-12:]})
            self.loop.call_soon_threadsafe(self._broadcast, msg, False)

    def on_config(self) -> None:
        if self.loop:
            self.loop.call_soon_threadsafe(self._broadcast_config)

    def _broadcast(self, text: str, is_frame: bool) -> None:
        for c in list(self.clients):
            c.push(text, is_frame)

    def _broadcast_config(self) -> None:
        self._broadcast(json.dumps({"type": "config", "config": self.cfg.snapshot()}), False)

    def _broadcast_clients(self) -> None:
        roles = Counter(c.role for c in self.clients)
        self._broadcast(json.dumps({"type": "clients", "roles": dict(roles)}), False)

    # ------------------------------------------------------------- debug publisher thread
    def _debug_publisher(self) -> None:
        last_bundle = None
        while not self._stop.is_set():
            fps = max(1, int(self.cfg.get("debug.stream_fps", 12)))
            self._stop.wait(1.0 / fps)
            wanted = self.streams.wanted()
            bundle = self.engine.debug_bundle
            if not wanted or not bundle or bundle is last_bundle:
                continue
            last_bundle = bundle
            q = [int(cv2.IMWRITE_JPEG_QUALITY), int(self.cfg.get("debug.jpeg_quality", 70))]
            for stage in wanted:
                try:
                    img = debugviz.mosaic(bundle) if stage == "mosaic" else debugviz.render_stage(stage, bundle)
                    if img is None:
                        continue
                    ok, enc = cv2.imencode(".jpg", img, q)
                except cv2.error as exc:
                    print(f"[debug] {stage}: {exc}")
                    continue
                if ok and self.loop:
                    asyncio.run_coroutine_threadsafe(self.streams.publish(stage, enc.tobytes()), self.loop)

    # ------------------------------------------------------------- HTTP
    async def handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), 10)
        except (asyncio.IncompleteReadError, asyncio.LimitOverrunError, asyncio.TimeoutError, ConnectionError):
            writer.close()
            return
        lines = head.decode("latin-1").split("\r\n")
        try:
            method, target, _ = lines[0].split(" ", 2)
        except ValueError:
            writer.close()
            return
        headers = {}
        for ln in lines[1:]:
            if ":" in ln:
                k, v = ln.split(":", 1)
                headers[k.strip().lower()] = v.strip()
        path = unquote(urlsplit(target).path)
        try:
            if path == "/ws" and headers.get("upgrade", "").lower() == "websocket":
                await self._websocket(reader, writer, headers)
            elif path.startswith("/stream/"):
                await self._mjpeg(writer, path[len("/stream/"):])
            elif path == "/api/state":
                body = json.dumps({"telemetry": self.engine.last_telemetry, "history": self.engine.history(),
                                   "events": [e.to_dict() for e in list(self.bus.history)[-50:]]}).encode()
                await self._respond(writer, 200, body, "application/json")
            elif method != "GET":
                await self._respond(writer, 405, b"method not allowed")
            else:
                await self._static(writer, path)
        except (ConnectionError, OSError, asyncio.CancelledError):
            pass
        finally:
            try:
                writer.close()
            except OSError:
                pass

    async def _respond(self, writer, code: int, body: bytes, ctype: str = "text/plain", extra: str = "") -> None:
        reason = {200: "OK", 302: "Found", 400: "Bad Request", 404: "Not Found",
                  405: "Method Not Allowed"}.get(code, "OK")
        writer.write((f"HTTP/1.1 {code} {reason}\r\nContent-Type: {ctype}\r\nContent-Length: {len(body)}\r\n"
                      f"Cache-Control: no-cache\r\nConnection: close\r\n{extra}\r\n").encode() + body)
        await writer.drain()

    async def _static(self, writer, path: str) -> None:
        if path in ("/", ""):
            await self._respond(writer, 302, b"", extra="Location: /dashboard.html\r\n")
            return
        if path in ("/projector", "/dashboard"):
            path += ".html"
        full = os.path.normpath(os.path.join(WEB_ROOT, path.lstrip("/")))
        if not full.startswith(os.path.normpath(WEB_ROOT) + os.sep) or not os.path.isfile(full):
            await self._respond(writer, 404, b"not found")
            return
        with open(full, "rb") as f:
            body = f.read()
        ctype = mimetypes.guess_type(full)[0] or "application/octet-stream"
        if ctype.startswith("text/"):
            ctype += "; charset=utf-8"
        await self._respond(writer, 200, body, ctype)

    async def _mjpeg(self, writer, stage: str) -> None:
        if stage != "mosaic" and stage not in debugviz.STAGE_NAMES:
            await self._respond(writer, 404, b"unknown stage")
            return
        writer.write(b"HTTP/1.1 200 OK\r\nContent-Type: multipart/x-mixed-replace; boundary=frame\r\n"
                     b"Cache-Control: no-cache\r\nConnection: close\r\n\r\n")
        await writer.drain()
        self.streams.sub(stage, +1)
        try:
            seq = 0                      # 0 = "nothing published yet": wait for the first frame
            while True:
                item = await self.streams.next(stage, seq)
                if item is None:
                    await asyncio.sleep(0.1)     # never spin without yielding to the event loop
                    continue
                seq, data = item
                writer.write(b"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: "
                             + str(len(data)).encode() + b"\r\n\r\n" + data + b"\r\n")
                await writer.drain()
        finally:
            self.streams.sub(stage, -1)

    async def _websocket(self, reader, writer, headers) -> None:
        key = headers.get("sec-websocket-key")
        if not key:
            await self._respond(writer, 400, b"bad websocket request")
            return
        writer.write(handshake_response(key))
        await writer.drain()
        ws = WebSocket(reader, writer)
        client = Client(ws)
        self.clients.add(client)
        wtask = asyncio.create_task(client.writer())
        client.push(json.dumps({
            "type": "hello", "config": self.cfg.snapshot(), "schema": SCHEMA, "stages": debugviz.STAGES,
            "history": self.engine.history(), "events": [e.to_dict() for e in list(self.bus.history)[-40:]],
        }))
        try:
            while True:
                text = await ws.recv()
                if text is None:
                    break
                try:
                    msg = json.loads(text)
                except ValueError:
                    continue
                self._on_message(client, msg)
        finally:
            self.clients.discard(client)
            wtask.cancel()
            await ws.close()
            self._broadcast_clients()

    def _on_message(self, client: Client, msg: dict[str, Any]) -> None:
        typ = msg.get("type")
        if typ == "hello":
            client.role = str(msg.get("role", "unknown"))
            self._broadcast_clients()
        elif typ == "cmd":
            self.engine.post(msg)
        elif typ == "set":
            try:
                self.cfg.set(str(msg["path"]), msg.get("value"))
            except (KeyError, TypeError, ValueError) as exc:
                client.push(json.dumps({"type": "notice", "text": f"set failed: {exc}"}))
                return
            if msg.get("persist"):
                try:
                    self.cfg.save_paths([str(msg["path"])])
                except OSError as exc:
                    client.push(json.dumps({"type": "notice", "text": f"save failed: {exc}"}))
            self._broadcast_config()
        elif typ == "projector":
            # dashboard -> projector pages (e.g. {"action": "edit"} toggles the projection-area editor)
            self._broadcast(json.dumps({"type": "projector", "action": str(msg.get("action", ""))}), False)
        elif typ == "save":
            try:
                path = self.cfg.save()
                client.push(json.dumps({"type": "notice", "text": f"saved to {path}"}))
            except OSError as exc:
                client.push(json.dumps({"type": "notice", "text": f"save failed: {exc}"}))
        elif typ == "render_stats":
            n = sum(1 for c in self.clients if c.role == "projector")
            self.engine.post({"cmd": "render_stats", "fps": msg.get("fps"), "width": msg.get("width"),
                              "height": msg.get("height"), "clients": n})

    # ------------------------------------------------------------- run
    async def serve(self) -> None:
        self.loop = asyncio.get_running_loop()
        self.streams.cond = asyncio.Condition()
        self.engine.on_telemetry = self.on_telemetry
        self.engine.on_config = self.on_config
        self.bus.subscribe("*", self.on_event)
        threading.Thread(target=self._debug_publisher, name="debug-publisher", daemon=True).start()
        srv = await asyncio.start_server(self.handle, self.host, self.port, limit=1 << 16)
        async with srv:
            await srv.serve_forever()

    def stop(self) -> None:
        self._stop.set()
