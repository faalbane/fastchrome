"""Minimal, zero-dependency Chrome DevTools Protocol (CDP) HTTP & WebSocket client."""

from __future__ import annotations

import base64
import json
import os
import socket
import struct
import time
import urllib.error
import urllib.request
from typing import Any
from urllib.parse import urlparse


class CDPError(RuntimeError):
    """Raised when a CDP command returns an error or transport fails."""


class SimpleWebSocket:
    """RFC 6455 client-side WebSocket over stdlib `socket` for localhost CDP."""

    def __init__(self, ws_url: str, timeout: float = 10.0) -> None:
        parsed = urlparse(ws_url)
        if parsed.scheme != "ws":
            raise CDPError(f"Only ws:// localhost CDP URLs are supported, got: {ws_url}")
        host = parsed.hostname or "127.0.0.1"
        port = parsed.port or 80
        path = parsed.path or "/"
        if parsed.query:
            path = f"{path}?{parsed.query}"

        self._sock = socket.create_connection((host, port), timeout=timeout)
        self._sock.settimeout(timeout)

        key = base64.b64encode(os.urandom(16)).decode("ascii")
        handshake = (
            f"GET {path} HTTP/1.1\r\n"
            f"Host: {host}:{port}\r\n"
            f"Upgrade: websocket\r\n"
            f"Connection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\n"
            f"Sec-WebSocket-Version: 13\r\n"
            f"\r\n"
        )
        self._sock.sendall(handshake.encode("ascii"))

        buf = b""
        while b"\r\n\r\n" not in buf:
            chunk = self._sock.recv(4096)
            if not chunk:
                raise CDPError("WebSocket closed during handshake")
            buf += chunk

        header_bytes, self._extra = buf.split(b"\r\n\r\n", 1)
        status_line = header_bytes.split(b"\r\n", 1)[0].decode("latin1")
        if "101" not in status_line:
            raise CDPError(f"WebSocket upgrade rejected: {status_line}")

    def _recv_exact(self, n: int) -> bytes:
        chunks = []
        remaining = n
        if self._extra:
            take = min(len(self._extra), remaining)
            chunks.append(self._extra[:take])
            self._extra = self._extra[take:]
            remaining -= take
        while remaining > 0:
            data = self._sock.recv(remaining)
            if not data:
                raise CDPError("Unexpected EOF on WebSocket")
            chunks.append(data)
            remaining -= len(data)
        return b"".join(chunks)

    def send_text(self, text: str) -> None:
        payload = text.encode("utf-8")
        mask = os.urandom(4)
        length = len(payload)
        header = bytearray([0x81])  # FIN + text frame
        if length < 126:
            header.append(0x80 | length)
        elif length < 65536:
            header.append(0x80 | 126)
            header.extend(struct.pack("!H", length))
        else:
            header.append(0x80 | 127)
            header.extend(struct.pack("!Q", length))
        header.extend(mask)
        masked = bytes(b ^ mask[i & 3] for i, b in enumerate(payload))
        self._sock.sendall(bytes(header) + masked)

    def recv_text(self) -> str:
        fragments: list[bytes] = []
        while True:
            b1, b2 = self._recv_exact(2)
            fin = (b1 & 0x80) != 0
            opcode = b1 & 0x0F
            masked = (b2 & 0x80) != 0
            length = b2 & 0x7F
            if length == 126:
                length = struct.unpack("!H", self._recv_exact(2))[0]
            elif length == 127:
                length = struct.unpack("!Q", self._recv_exact(8))[0]
            mask_key = self._recv_exact(4) if masked else b""
            payload = self._recv_exact(length)
            if masked:
                payload = bytes(b ^ mask_key[i & 3] for i, b in enumerate(payload))

            if opcode == 0x8:  # Close
                raise CDPError("WebSocket closed by browser")
            if opcode == 0x9:  # Ping -> send Pong
                self._send_pong(payload)
                continue
            if opcode == 0xA:  # Pong
                continue
            fragments.append(payload)
            if fin:
                return b"".join(fragments).decode("utf-8", errors="replace")

    def _send_pong(self, payload: bytes) -> None:
        mask = os.urandom(4)
        length = len(payload)
        header = bytearray([0x8A, 0x80 | min(length, 125)])
        header.extend(mask)
        masked = bytes(b ^ mask[i & 3] for i, b in enumerate(payload[:125]))
        self._sock.sendall(bytes(header) + masked)

    def close(self) -> None:
        try:
            self._sock.close()
        except OSError:
            pass


class CDPClient:
    """Synchronous JSON-RPC session over a CDP WebSocket endpoint."""

    def __init__(self, ws_url: str, timeout: float = 10.0) -> None:
        self._ws = SimpleWebSocket(ws_url, timeout=timeout)
        self._next_id = 1

    def call(
        self,
        method: str,
        params: dict[str, Any] | None = None,
        session_id: str | None = None,
    ) -> dict[str, Any]:
        cmd_id = self._next_id
        self._next_id += 1
        msg: dict[str, Any] = {"id": cmd_id, "method": method}
        if params:
            msg["params"] = params
        if session_id:
            msg["sessionId"] = session_id
        self._ws.send_text(json.dumps(msg))

        while True:
            raw = self._ws.recv_text()
            data = json.loads(raw)
            if data.get("id") == cmd_id:
                if "error" in data:
                    raise CDPError(f"{method} failed: {data['error']}")
                return data.get("result", {})

    def close(self) -> None:
        self._ws.close()

    def __enter__(self) -> "CDPClient":
        return self

    def __exit__(self, *args: object) -> None:
        self.close()


def http_json(port: int, path: str, method: str = "GET", timeout: float = 3.0) -> Any:
    url = f"http://127.0.0.1:{port}{path}"
    req = urllib.request.Request(url, method=method)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read().decode("utf-8", errors="replace")
        return json.loads(raw) if raw.strip().startswith(("{", "[")) else raw


def wait_for_cdp(port: int, timeout: float = 15.0) -> dict[str, Any]:
    """Wait until the browser's CDP HTTP endpoint is responding."""
    deadline = time.monotonic() + timeout
    last_err: Exception | None = None
    while time.monotonic() < deadline:
        try:
            return http_json(port, "/json/version", timeout=1.5)
        except (urllib.error.URLError, OSError, json.JSONDecodeError) as exc:
            last_err = exc
            time.sleep(0.05)
    raise CDPError(f"CDP on port {port} did not become ready in {timeout}s: {last_err}")


def list_targets(port: int) -> list[dict[str, Any]]:
    data = http_json(port, "/json/list", timeout=3.0)
    return data if isinstance(data, list) else []
