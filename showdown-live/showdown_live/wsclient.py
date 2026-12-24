"""A small WebSocket client (standard library only) for the Python side of the bot: probing whether the bot is
online, reading the server's version and format rules, and the login test. It connects to the address it is given
and nothing else; callers only ever give it 127.0.0.1 (or, in live mode, the address the person named)."""
from __future__ import annotations

import base64
import os
import socket
import ssl
import struct
import time
from urllib.parse import urlsplit


class WsError(RuntimeError):
    pass


class WsClient:
    def __init__(self, url: str, timeout: float = 10.0):
        u = urlsplit(url)
        if u.scheme not in ("ws", "wss"):
            raise WsError(f"only ws:// and wss:// addresses are handled here, not {url!r}")
        self.sock = socket.create_connection((u.hostname, u.port or (443 if u.scheme == "wss" else 80)),
                                             timeout=timeout)
        if u.scheme == "wss":
            self.sock = ssl.create_default_context().wrap_socket(self.sock, server_hostname=u.hostname)
        key = base64.b64encode(os.urandom(16)).decode()
        path = u.path or "/"
        req = (f"GET {path} HTTP/1.1\r\nHost: {u.netloc}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
               f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n")
        self.sock.sendall(req.encode())
        buf = b""
        while b"\r\n\r\n" not in buf:
            chunk = self.sock.recv(4096)
            if not chunk:
                raise WsError("the server closed the connection during the handshake")
            buf += chunk
        head, _, self._buf = buf.partition(b"\r\n\r\n")
        if b" 101 " not in head.split(b"\r\n")[0]:
            raise WsError(f"handshake refused: {head.split(chr(13).encode())[0]!r}")
        self._frag = b""

    def send(self, text: str) -> None:
        data = text.encode()
        n = len(data)
        head = bytearray([0x81])
        if n < 126:
            head.append(0x80 | n)
        elif n < 65536:
            head += bytes([0x80 | 126]) + struct.pack(">H", n)
        else:
            head += bytes([0x80 | 127]) + struct.pack(">Q", n)
        mask = os.urandom(4)
        head += mask
        self.sock.sendall(bytes(head) + bytes(b ^ mask[i % 4] for i, b in enumerate(data)))

    def _need(self, n: int, deadline: float) -> bytes:
        while len(self._buf) < n:
            left = deadline - time.time()
            if left <= 0:
                raise TimeoutError
            self.sock.settimeout(left)
            try:
                chunk = self.sock.recv(65536)
            except socket.timeout:
                raise TimeoutError from None
            if not chunk:
                raise WsError("the server closed the connection")
            self._buf += chunk
        out, self._buf = self._buf[:n], self._buf[n:]
        return out

    def recv(self, timeout: float = 10.0) -> str | None:
        """The next text message, or None when nothing arrives within `timeout` seconds."""
        deadline = time.time() + timeout
        try:
            while True:
                b0, b1 = self._need(2, deadline)
                op, fin, n = b0 & 0x0F, b0 & 0x80, b1 & 0x7F
                if n == 126:
                    n = struct.unpack(">H", self._need(2, deadline))[0]
                elif n == 127:
                    n = struct.unpack(">Q", self._need(8, deadline))[0]
                payload = self._need(n, deadline)
                if op == 0x8:
                    raise WsError("the server closed the connection")
                if op == 0x9:
                    self.sock.sendall(b"\x8a\x80\x00\x00\x00\x00")   # pong, masked, empty
                    continue
                if op == 0xA:
                    continue
                self._frag += payload
                if fin:
                    msg, self._frag = self._frag, b""
                    return msg.decode("utf-8", "replace")
        except TimeoutError:
            return None

    def wait_for(self, predicate, timeout: float = 30.0):
        """Messages are read until predicate(message) is truthy; that message is returned (None on timeout)."""
        end = time.time() + timeout
        while time.time() < end:
            m = self.recv(max(0.05, end - time.time()))
            if m is not None and predicate(m):
                return m
        return None

    def close(self) -> None:
        try:
            self.sock.sendall(b"\x88\x80\x00\x00\x00\x00")
        except OSError:
            pass
        try:
            self.sock.close()
        except OSError:
            pass
