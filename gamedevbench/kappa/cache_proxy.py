#!/usr/bin/env python3
"""Loopback relay between Codex and the OpenAI Responses API that makes the prompt cache shareable across tasks.

Codex sends `prompt_cache_key = <conversation id>`, so every task starts with a cold cache even when its tools,
base instructions and guidance are byte-identical to the previous task's. This relay replaces that key with a
stable one (optionally one of a few shards, to stay under the provider's per-key request rate) and can log each
request's shape and token usage. It forwards everything else unchanged, through HTTPS_PROXY when one is set, so it
works inside the benchmark's confinement, where the only route out is the provider proxy.

Codex talks to the Responses API over a WebSocket and falls back to HTTP POST. The relay carries both: it passes
WebSocket frames through and rewrites only the key inside each `response.create` message. Keeping the WebSocket
matters: over the HTTP fallback the same prompts produced fewer commands per task and a lower score.

Standard library only. Start it in-process with `CacheKeyProxy(...).start()` or run it as a script for experiments.
"""

from __future__ import annotations

import argparse
import hashlib
import http.client
import json
import os
import socket
import ssl
import struct
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Optional
from urllib.parse import urlsplit

HOP_HEADERS = {"connection", "keep-alive", "proxy-authenticate", "proxy-authorization", "te", "trailers",
               "transfer-encoding", "upgrade", "host", "content-length", "accept-encoding"}


def _read_head(sock) -> tuple:
    """Reads an HTTP head from a socket; returns (head including the blank line, bytes read past it)."""
    data = b""
    while b"\r\n\r\n" not in data:
        chunk = sock.recv(4096)
        if not chunk:
            raise ConnectionError("connection closed while reading headers")
        data += chunk
    head, _, rest = data.partition(b"\r\n\r\n")
    return head + b"\r\n\r\n", rest


def _mask(data: bytes, key: bytes) -> bytes:
    size = len(data)
    if not size:
        return b""
    pad = (key * (size // 4 + 1))[:size]
    return (int.from_bytes(data, "big") ^ int.from_bytes(pad, "big")).to_bytes(size, "big")


def _read_frame(read) -> tuple:
    """One WebSocket frame from `read(n)` (exactly n bytes): (fin, opcode, unmasked payload)."""
    first, second = read(2)
    size = second & 0x7F
    if size == 126:
        size = struct.unpack("!H", read(2))[0]
    elif size == 127:
        size = struct.unpack("!Q", read(8))[0]
    key = read(4) if second & 0x80 else None
    payload = read(size) if size else b""
    return bool(first & 0x80), first & 0x0F, _mask(payload, key) if key else payload


def _frame(opcode: int, payload: bytes, masked: bool, fin: bool = True) -> bytes:
    head = bytes([(0x80 if fin else 0) | opcode])
    size, flag = len(payload), 0x80 if masked else 0
    if size < 126:
        head += bytes([flag | size])
    elif size < 65536:
        head += bytes([flag | 126]) + struct.pack("!H", size)
    else:
        head += bytes([flag | 127]) + struct.pack("!Q", size)
    if not masked:
        return head + payload
    key = os.urandom(4)
    return head + key + _mask(payload, key)


def _exact_reader(stream, prefix: bytes = b""):
    """`read(n)` over a file-like stream that first drains bytes already taken off the socket."""
    pending = [prefix]

    def read(count: int) -> bytes:
        out = b""
        if pending[0]:
            out, pending[0] = pending[0][:count], pending[0][count:]
        while len(out) < count:
            chunk = stream.read(count - len(out))
            if not chunk:
                raise EOFError("stream closed")
            out += chunk
        return out
    return read


def _digest(value) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:12]


class CacheKeyProxy:
    def __init__(self, upstream: str = "https://api.openai.com", cache_key: Optional[str] = None, shards: int = 1,
                 log_path: Optional[str] = None, dump_dir: Optional[str] = None, port: int = 0,
                 retention: Optional[str] = None, shared_head: Optional[str] = None,
                 shared_end: Optional[str] = None):
        self.upstream = urlsplit(upstream)
        self.cache_key, self.shards, self.retention = cache_key, max(1, shards), retention
        self.log_path, self.dump_dir = log_path, dump_dir
        # A user message that starts with `shared_head` is split after the first `shared_end`, and the first part is
        # marked as an explicit cache breakpoint, so text shared by every task is cached although it is not in the
        # system part. (Implicit breakpoints only cover the system block and the end of the latest message.)
        self.shared_head, self.shared_end = shared_head, shared_end
        self._lock = threading.Lock()
        self._count = 0
        self._usage_log: list = []
        self.first_shape: Optional[list] = None
        self.transports = {"websocket": 0, "http": 0}
        proxy = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *args):  # quiet
                pass

            def _relay(self):
                if (self.headers.get("Upgrade") or "").lower() == "websocket":
                    self.close_connection = True
                    try:
                        proxy._websocket(self)
                    except (OSError, EOFError, ssl.SSLError) as error:
                        proxy._log({"t": round(time.time(), 3), "websocket_error": repr(error)})
                    return
                length = int(self.headers.get("Content-Length") or 0)
                body = self.rfile.read(length) if length else b""
                record = {"t": round(time.time(), 3), "method": self.command, "path": self.path}
                if self.command == "POST" and self.path.split("?")[0].endswith("/responses") and body:
                    body = proxy._rewrite(body, record)
                headers = {k: v for k, v in self.headers.items() if k.lower() not in HOP_HEADERS}
                headers["Accept-Encoding"] = "identity"
                try:
                    connection = proxy._connect()
                    connection.request(self.command, proxy.upstream.path.rstrip("/") + self.path, body=body or None,
                                       headers=headers)
                    response = connection.getresponse()
                except Exception as error:
                    record["error"] = repr(error)
                    proxy._log(record)
                    self.send_error(502, f"upstream error: {error}")
                    return
                self.send_response(response.status, response.reason)
                for key, value in response.getheaders():
                    if key.lower() not in HOP_HEADERS:
                        self.send_header(key, value)
                self.send_header("Transfer-Encoding", "chunked")
                self.send_header("Connection", "close")
                self.end_headers()
                tail = b""
                try:
                    while True:
                        chunk = response.read1(65536)
                        if not chunk:
                            break
                        self.wfile.write(f"{len(chunk):x}\r\n".encode() + chunk + b"\r\n")
                        self.wfile.flush()
                        tail = (tail + chunk)[-262144:]
                    self.wfile.write(b"0\r\n\r\n")
                    self.wfile.flush()
                except (BrokenPipeError, ConnectionResetError):
                    pass
                finally:
                    connection.close()
                    self.close_connection = True
                record["status"] = response.status
                if "model" in record:
                    proxy._usage(tail, record)
                    with proxy._lock:
                        proxy.transports["http"] += 1
                        proxy._usage_log.append([record.get("input"), record.get("cached")])
                proxy._log(record)

            do_GET = do_POST = do_PUT = do_DELETE = do_PATCH = _relay

        self.server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
        self.server.daemon_threads = True
        self.port = self.server.server_address[1]
        self._thread: Optional[threading.Thread] = None

    # ------------------------------------------------------------------ plumbing
    def _connect(self) -> http.client.HTTPConnection:
        host, port = self.upstream.hostname, self.upstream.port or (443 if self.upstream.scheme == "https" else 80)
        tunnel = os.environ.get("HTTPS_PROXY") or os.environ.get("https_proxy")
        if self.upstream.scheme != "https":
            return http.client.HTTPConnection(host, port, timeout=600)
        if tunnel:
            via = urlsplit(tunnel)
            connection = http.client.HTTPSConnection(via.hostname, via.port or 3128, timeout=600)
            connection.set_tunnel(host, port)
            return connection
        return http.client.HTTPSConnection(host, port, timeout=600)

    def _upstream_socket(self):
        host, port = self.upstream.hostname, self.upstream.port or (443 if self.upstream.scheme == "https" else 80)
        tunnel = os.environ.get("HTTPS_PROXY") or os.environ.get("https_proxy")
        if tunnel and self.upstream.scheme == "https":
            via = urlsplit(tunnel)
            sock = socket.create_connection((via.hostname, via.port or 3128), timeout=30)
            sock.sendall(f"CONNECT {host}:{port} HTTP/1.1\r\nHost: {host}:{port}\r\n\r\n".encode())
            head, _ = _read_head(sock)
            if head.split(b"\r\n", 1)[0].split(b" ")[1:2] != [b"200"]:
                raise ConnectionError(f"proxy refused the tunnel: {head[:80]!r}")
        else:
            sock = socket.create_connection((host, port), timeout=30)
        if self.upstream.scheme == "https":
            sock = ssl.create_default_context().wrap_socket(sock, server_hostname=host)
        return sock

    def _websocket(self, handler) -> None:
        """Carries one WebSocket connection, rewriting the cache key in the client's JSON messages."""
        upstream = self._upstream_socket()
        client = handler.connection
        try:
            lines = [f"GET {self.upstream.path.rstrip('/') + handler.path} HTTP/1.1", f"Host: {self.upstream.hostname}"]
            # Without the compression offer both sides send plain frames, which is what lets the key be rewritten.
            lines += [f"{key}: {value}" for key, value in handler.headers.items()
                      if key.lower() not in ("host", "sec-websocket-extensions")]
            upstream.sendall(("\r\n".join(lines) + "\r\n\r\n").encode())
            head, rest = _read_head(upstream)
            client.sendall(head)
            if head.split(b" ", 2)[1:2] != [b"101"]:
                upstream.settimeout(5)
                try:
                    while rest:
                        client.sendall(rest)
                        rest = upstream.recv(65536)
                except OSError:
                    pass
                self._log({"t": round(time.time(), 3), "websocket_refused": head.split(b"\r\n", 1)[0].decode("latin1")})
                return
            upstream.settimeout(None)

            def downstream():  # provider -> Codex: frames unchanged, usage read on the way
                read, message = _exact_reader(upstream.makefile("rb"), rest), b""
                try:
                    while True:
                        fin, opcode, payload = _read_frame(read)
                        client.sendall(_frame(opcode, payload, masked=False, fin=fin))
                        if opcode in (0, 1):
                            message += payload
                            if fin:
                                if b'"response.completed"' in message[:200]:
                                    record = {}
                                    self._usage(message, record)
                                    if (record.get("input") or 0) > 16:  # skip the connection's warm-up request
                                        with self._lock:
                                            self.transports["websocket"] += 1
                                            self._usage_log.append([record.get("input"), record.get("cached")])
                                        self._log(dict(record, t=round(time.time(), 3), transport="websocket"))
                                message = b""
                        if opcode == 8:
                            break
                except (OSError, EOFError, ssl.SSLError):
                    pass
                finally:
                    for sock in (client, upstream):
                        try:
                            sock.shutdown(socket.SHUT_RDWR)
                        except OSError:
                            pass

            pump = threading.Thread(target=downstream, daemon=True)
            pump.start()
            read, message, kind = _exact_reader(handler.rfile), b"", 1
            try:
                while True:  # Codex -> provider
                    fin, opcode, payload = _read_frame(read)
                    if opcode >= 8:
                        upstream.sendall(_frame(opcode, payload, masked=True))
                        if opcode == 8:
                            break
                        continue
                    kind = opcode or kind
                    message += payload
                    if not fin:
                        continue
                    if kind == 1 and b'"prompt_cache_key"' in message:
                        record = {"t": round(time.time(), 3), "transport": "websocket"}
                        message = self._rewrite(message, record)
                        self._log(record)
                    upstream.sendall(_frame(kind, message, masked=True))
                    message = b""
            except (OSError, EOFError, ssl.SSLError):
                pass
            pump.join(timeout=5)
        finally:
            upstream.close()

    def _rewrite(self, body: bytes, record: dict) -> bytes:
        try:
            payload = json.loads(body)
        except ValueError:
            record["unparsed"] = len(body)
            return body
        original = payload.get("prompt_cache_key")
        record.update(model=payload.get("model"), key_in=original, items=len(payload.get("input") or []),
                      instructions=_digest(payload.get("instructions")), tools=_digest(payload.get("tools")),
                      first_input=_digest((payload.get("input") or [None])[0]), bytes=len(body),
                      fields=sorted(payload.keys()))
        with self._lock:
            self._count += 1
            number = self._count
            if self.first_shape is None and payload.get("input"):  # not the WebSocket warm-up, which is empty
                # [kind, characters] of each part of the first request: what a new conversation has to send.
                self.first_shape = [[f"{item.get('type')}:{item.get('role') or ''}", len(json.dumps(item))]
                                    for item in payload.get("input") or [] if isinstance(item, dict)]
                self.first_shape += [[f"top:{name}", len(json.dumps(payload[name]))]
                                     for name in ("instructions", "tools") if payload.get(name)]
        if self.dump_dir:
            os.makedirs(self.dump_dir, exist_ok=True)
            with open(os.path.join(self.dump_dir, f"request_{os.getpid()}_{number:04d}.json"), "wb") as handle:
                handle.write(body)
        changed = self._mark_shared(payload)
        if self.cache_key:
            shard = int(hashlib.sha256(str(original).encode()).hexdigest(), 16) % self.shards
            payload["prompt_cache_key"] = self.cache_key if self.shards == 1 else f"{self.cache_key}-{shard}"
            changed = True
        if self.retention:
            payload["prompt_cache_retention"] = self.retention
            changed = True
        record["key_out"] = payload.get("prompt_cache_key")
        return json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode() if changed else body

    def _mark_shared(self, payload: dict) -> bool:
        if not (self.shared_head and self.shared_end):
            return False
        changed = False
        for item in payload.get("input") or []:
            content = item.get("content") if isinstance(item, dict) else None
            if not (item and item.get("type") == "message" and item.get("role") == "user" and isinstance(content, list)
                    and len(content) == 1 and content[0].get("type") == "input_text"):
                continue
            text = content[0].get("text") or ""
            cut = text.find(self.shared_end)
            if not text.startswith(self.shared_head) or cut < 0:
                continue
            cut += len(self.shared_end)
            item["content"] = [dict(content[0], text=text[:cut], prompt_cache_breakpoint={"mode": "explicit"}),
                               dict(content[0], text=text[cut:])]
            changed = True
        return changed

    @staticmethod
    def _usage(tail: bytes, record: dict) -> None:
        marker = tail.rfind(b'"usage"')
        while marker != -1:
            start = tail.find(b"{", marker)
            try:
                usage, _ = json.JSONDecoder().raw_decode(tail[start:].decode("utf-8", "ignore"))
            except ValueError:
                usage = None
            if isinstance(usage, dict) and "input_tokens" in usage:
                record["input"] = usage.get("input_tokens")
                record["cached"] = (usage.get("input_tokens_details") or {}).get("cached_tokens")
                record["output"] = usage.get("output_tokens")
                record["reasoning"] = (usage.get("output_tokens_details") or {}).get("reasoning_tokens")
                return
            marker = tail.rfind(b'"usage"', 0, marker)

    def _log(self, record: dict) -> None:
        if not self.log_path:
            return
        with self._lock, open(self.log_path, "a", encoding="utf-8") as handle:
            handle.write(json.dumps(record) + "\n")

    def take_usage(self) -> list:
        """[input, cached] of every model request since the last call."""
        with self._lock:
            taken, self._usage_log = self._usage_log, []
        return taken

    # ------------------------------------------------------------------ lifecycle
    def start(self) -> "CacheKeyProxy":
        self._thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self._thread.start()
        return self

    def stop(self) -> None:
        self.server.shutdown()
        self.server.server_close()

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self.port}/v1"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--port", type=int, default=8791)
    parser.add_argument("--key", help="stable prompt_cache_key to send instead of the conversation id")
    parser.add_argument("--shards", type=int, default=1)
    parser.add_argument("--retention")
    parser.add_argument("--log")
    parser.add_argument("--dump")
    arguments = parser.parse_args()
    proxy = CacheKeyProxy(cache_key=arguments.key, shards=arguments.shards, log_path=arguments.log,
                          dump_dir=arguments.dump, port=arguments.port, retention=arguments.retention)
    print(proxy.base_url, flush=True)
    proxy.server.serve_forever()


if __name__ == "__main__":
    main()
