"""Minimal RFC 6455 WebSocket server-side implementation on asyncio streams (stdlib only)."""
from __future__ import annotations

import asyncio
import base64
import hashlib
import struct

GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
OP_CONT, OP_TEXT, OP_BIN, OP_CLOSE, OP_PING, OP_PONG = 0x0, 0x1, 0x2, 0x8, 0x9, 0xA
MAX_MESSAGE = 4 * 1024 * 1024


def accept_key(key: str) -> str:
    return base64.b64encode(hashlib.sha1((key + GUID).encode()).digest()).decode()


def handshake_response(key: str) -> bytes:
    return ("HTTP/1.1 101 Switching Protocols\r\n"
            "Upgrade: websocket\r\nConnection: Upgrade\r\n"
            f"Sec-WebSocket-Accept: {accept_key(key)}\r\n\r\n").encode()


def encode_frame(payload: bytes, opcode: int = OP_TEXT) -> bytes:
    n = len(payload)
    head = bytes([0x80 | opcode])
    if n < 126:
        head += bytes([n])
    elif n < 65536:
        head += bytes([126]) + struct.pack("!H", n)
    else:
        head += bytes([127]) + struct.pack("!Q", n)
    return head + payload


def _unmask(data: bytes, mask: bytes) -> bytes:
    n = len(data)
    if n == 0:
        return data
    reps = (n + 3) // 4
    m = int.from_bytes((mask * reps)[:n], "big")
    return (int.from_bytes(data, "big") ^ m).to_bytes(n, "big")


class WebSocket:
    def __init__(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
        self.reader = reader
        self.writer = writer
        self.closed = False
        self._lock = asyncio.Lock()

    async def send_text(self, text: str) -> None:
        await self._send(encode_frame(text.encode("utf-8"), OP_TEXT))

    async def _send(self, data: bytes) -> None:
        if self.closed:
            raise ConnectionError("websocket closed")
        async with self._lock:
            self.writer.write(data)
            await self.writer.drain()

    async def recv(self) -> str | None:
        """Next text message, or None when the connection closes."""
        buf = b""
        while True:
            try:
                b1, b2 = await self.reader.readexactly(2)
                opcode = b1 & 0x0F
                fin = bool(b1 & 0x80)
                n = b2 & 0x7F
                if n == 126:
                    n = struct.unpack("!H", await self.reader.readexactly(2))[0]
                elif n == 127:
                    n = struct.unpack("!Q", await self.reader.readexactly(8))[0]
                if n > MAX_MESSAGE:
                    await self.close(1009)
                    return None
                mask = await self.reader.readexactly(4) if b2 & 0x80 else None
                payload = await self.reader.readexactly(n)
            except (asyncio.IncompleteReadError, ConnectionError, OSError):
                self.closed = True
                return None
            if mask:
                payload = _unmask(payload, mask)
            if opcode == OP_CLOSE:
                await self.close()
                return None
            if opcode == OP_PING:
                try:
                    await self._send(encode_frame(payload, OP_PONG))
                except ConnectionError:
                    return None
                continue
            if opcode == OP_PONG:
                continue
            buf += payload
            if fin:
                return buf.decode("utf-8", errors="replace")

    async def close(self, code: int = 1000) -> None:
        if self.closed:
            return
        try:
            await self._send(encode_frame(struct.pack("!H", code), OP_CLOSE))
        except (ConnectionError, OSError):
            pass
        self.closed = True
        try:
            self.writer.close()
        except OSError:
            pass
