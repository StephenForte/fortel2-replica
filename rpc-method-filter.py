#!/usr/bin/env python3
"""VENDORED from ForteL2 — do not treat this as the canonical copy.

Source: StephenForte/ForteL2 scripts/rpc-method-filter.py
Copied from commit: 21b2bb66ab3d70ca96cad0fc3dfc0745204e7f54
  (merged to ForteL2 main via PR #71 / eb7cdaa02f470f2c406073efd065de05be3dda04)
Includes round-1 chunked-body fix: yes

MR-2 adaptations in this repo (keep in sync when pulling fixes from ForteL2):
  - ALLOWED_METHODS derived from T5-D1 then minus eth_sendRawTransaction (read-only)
    and the eth_newFilter / eth_newBlockFilter family (in-memory EL state)
  - Listen host may be 0.0.0.0 (Render publishes this process; geth stays loopback)
  - Upstream is loopback-only unless L2_RPC_FILTER_REMOTE_UPSTREAM_HOSTS allowlists
    an https host (sequencer-read gateway → fortel2-write.ente.ltd + Access headers)
  - CORS (OPTIONS + ACAO) for browser clients hitting the public Render URL
  - JSON-RPC notifications (no "id") never get a Response object and are never
    forwarded, including allowlisted methods
  - HTTP/1.1 keep-alive: unread/oversize bodies close the connection (no smuggle)
  - Chunk-size lines, trailers, and trailer count share MAX_BODY_BYTES / line caps
  - Upstream response bodies are read with a MAX_RESPONSE_BYTES budget; oversize
    replies and short Content-Length bodies are aborted and never returned as
    a truncated JSON-RPC success
  - fortel2_versions lives in SEQUENCER_HOST_VERSION_METHODS, not ALLOWED_METHODS,
    and is forwarded only when the upstream is remote (sequencer-read). A
    loopback upstream (the replica) rejects it with -32601
  - R-0042 / ForteL2 D-0188 limits. Remote upstream only: an in-flight cap and
    a total deadline per POST. Both doors: a batch cap, a total body-read
    deadline, and an idle timeout. The loopback door is deliberately uncapped.
    A mixed batch to a remote upstream stops sending once less than the
    origin's own deadline is left

Fixes for the filter logic must be applied in BOTH repos (ForteL2 first, then here).

Public read-path JSON-RPC method filter for the fortel2-replica verifier.

Forwards only an explicit allowlist of eth/net/web3 *read* methods to loopback
op-geth (replica) or an allowlisted remote HTTPS JSON-RPC (sequencer-read).
Render's edge dials this process — never op-geth or op-node directly.

Allowlist semantics (fail closed):
  - exact method string match only (no prefix, no case/whitespace normalisation)
  - every element of a JSON-RPC batch is checked independently
  - unknown methods (including invented eth_* names) are rejected

Env:
  L2_RPC_FILTER_LISTEN     host:port (default 0.0.0.0:10000);
                           host must be loopback or 0.0.0.0
  L2_RPC_FILTER_UPSTREAM   http(s) URL of op-geth (default http://127.0.0.1:8546);
                           host must be loopback, or https to a host in
                           L2_RPC_FILTER_REMOTE_UPSTREAM_HOSTS
  L2_RPC_FILTER_REMOTE_UPSTREAM_HOSTS
                           comma-separated exact hostnames allowed as a
                           non-loopback upstream (empty = loopback only)
  CF_ACCESS_CLIENT_ID / CF_ACCESS_CLIENT_SECRET
                           required when upstream is remote; attached as
                           CF-Access-Client-* headers. Never logged.
  L2_RPC_FILTER_MAX_INFLIGHT
                           POSTs with forwarded work in flight at once, remote
                           upstream only (default 4, integer >= 1). Ignored on
                           a loopback upstream.
"""

from __future__ import annotations

import http.client
import io
import json
import os
import re
import socket
import sys
import threading
import time
import urllib.error
import urllib.request
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Iterator, Optional
from urllib.parse import urlparse

# Exact T5-D1 allowlist from ForteL2 @ 21b2bb66ab3d70ca96cad0fc3dfc0745204e7f54.
# Prefix matching is intentionally NOT used (eth_evilMustFail stays rejected).
_T5_D1_ALLOWED_METHODS: frozenset[str] = frozenset(
    {
        # web3
        "web3_clientVersion",
        "web3_sha3",
        # net
        "net_version",
        "net_listening",
        "net_peerCount",
        # eth — read + write surface SOS / wallets need
        "eth_blobBaseFee",
        "eth_blockNumber",
        "eth_call",
        "eth_chainId",
        "eth_createAccessList",
        "eth_estimateGas",
        "eth_feeHistory",
        "eth_gasPrice",
        "eth_getBalance",
        "eth_getBlockByHash",
        "eth_getBlockByNumber",
        "eth_getBlockReceipts",
        "eth_getBlockTransactionCountByHash",
        "eth_getBlockTransactionCountByNumber",
        "eth_getCode",
        "eth_getLogs",
        "eth_getProof",
        "eth_getRawTransactionByBlockHashAndIndex",
        "eth_getRawTransactionByBlockNumberAndIndex",
        "eth_getRawTransactionByHash",
        "eth_getStorageAt",
        "eth_getTransactionByBlockHashAndIndex",
        "eth_getTransactionByBlockNumberAndIndex",
        "eth_getTransactionByHash",
        "eth_getTransactionCount",
        "eth_getTransactionReceipt",
        "eth_getUncleByBlockHashAndIndex",
        "eth_getUncleByBlockNumberAndIndex",
        "eth_getUncleCountByBlockHash",
        "eth_getUncleCountByBlockNumber",
        "eth_maxPriorityFeePerGas",
        "eth_protocolVersion",
        "eth_sendRawTransaction",
        "eth_syncing",
        # eth — log/block filters (operator decision 2026-08-12).
        # Deliberately omitted: eth_newPendingTransactionFilter (mempool surface).
        # Public read drops this family: filters allocate in-memory EL state.
        "eth_newFilter",
        "eth_newBlockFilter",
        "eth_getFilterChanges",
        "eth_getFilterLogs",
        "eth_uninstallFilter",
    }
)

# Public read drops the write method and the filter family. Clients that
# need logs can use eth_getLogs, which does not allocate EL filter state.
_PUBLIC_READ_DROPPED_METHODS: frozenset[str] = frozenset(
    {
        "eth_sendRawTransaction",
        "eth_newFilter",
        "eth_newBlockFilter",
        "eth_getFilterChanges",
        "eth_getFilterLogs",
        "eth_uninstallFilter",
    }
)
ALLOWED_METHODS: frozenset[str] = (
    _T5_D1_ALLOWED_METHODS - _PUBLIC_READ_DROPPED_METHODS
)

# VER-2: sequencer-host component versions. Not part of the public read
# allowlist (the replica's loopback op-reth does not implement it). Forwarded
# only when this process's upstream is remote — the sequencer-read door.
SEQUENCER_HOST_VERSION_METHODS: frozenset[str] = frozenset({"fortel2_versions"})

JSONRPC_METHOD_NOT_FOUND = -32601
JSONRPC_INVALID_REQUEST = -32600
JSONRPC_PARSE_ERROR = -32700
JSONRPC_SERVER_ERROR = -32000

# Cap request bodies — cloudflared may deliver chunked; never read unbounded.
# Size lines and trailers share this budget; a payload-only cap is not enough.
MAX_BODY_BYTES = 1_048_576  # 1 MiB
MAX_LINE_BYTES = 8192  # chunk-size lines and trailer lines
MAX_TRAILER_LINES = 64
# Upstream replies can exceed the request cap (full blocks, eth_getLogs, batches)
# but must stay finite: this process shares a 2 GiB cgroup with op-reth/op-node
# on the replica, and is the whole Web Service on sequencer-read.
MAX_RESPONSE_BYTES = 8 * MAX_BODY_BYTES  # 8 MiB
UPSTREAM_READ_CHUNK = 65_536
DOWNSTREAM_READ_CHUNK = 65_536
DOWNSTREAM_WRITE_CHUNK = 65_536
TLS_RECORD_BYTES = 16_384

# R-0042 / ForteL2 D-0188. The first five apply only to a remote upstream.
DEFAULT_MAX_INFLIGHT = 4
MAX_SLOT_WAITERS = 64
SLOT_WAIT_SECS = 5.0
# Must stay above ORIGIN_DEADLINE_SECS: giving up first frees a slot here while
# the origin is still working on the request.
REQUEST_DEADLINE_SECS = 40.0
# The origin filter's own deadline (ForteL2 RPC-1). It restarts for every item
# of a mixed batch, so an item sent with less than this left could outlive our
# slot.
ORIGIN_DEADLINE_SECS = 30.0
# Loopback upstream: urllib's per-operation timeout, not a total.
LOOPBACK_FORWARD_TIMEOUT_SECS = 60.0
# A floor, not a tunable: gateway/status.html sends batches of exactly 100.
MAX_BATCH_ITEMS = 100
BODY_READ_DEADLINE_SECS = 15.0
IDLE_TIMEOUT_SECS = 120.0

# Before Python 3.10 socket.timeout is not a TimeoutError.
_TIMEOUT_TYPES = (TimeoutError, socket.timeout)

# Sentinel from filter_single: request must not reach upstream and must not
# produce a JSON-RPC Response (notification with absent "id").
OMIT_RESPONSE: object = object()


class UpstreamBodyTooLarge(ValueError):
    """Upstream JSON-RPC body exceeded MAX_RESPONSE_BYTES."""


class UpstreamBodyTruncated(ValueError):
    """Upstream closed before sending its declared Content-Length."""


class UpstreamTimeout(Exception):
    """A forward ran out of time. The upstream may still be working on it."""


class FilterBusy(Exception):
    """No in-flight slot came free in time; nothing was forwarded."""

    def __init__(self, req_id: Any = None) -> None:
        super().__init__("filter busy; request not forwarded")
        self.req_id = req_id


class BodyReadTimeout(ValueError):
    """The client did not deliver its request body within the total deadline."""


class InflightGate:
    """Counting gate with a bounded, time-limited queue (R-0042).

    Bounds concurrency only. It is not a rate limiter and knows nothing about
    clients (R-0003).
    """

    def __init__(self, limit: int) -> None:
        self._limit = limit
        self._active = 0
        self._waiting = 0
        self._cond = threading.Condition()

    @property
    def limit(self) -> int:
        return self._limit

    def acquire(self) -> bool:
        with self._cond:
            # Newcomers queue behind existing waiters instead of barging.
            if self._active < self._limit and self._waiting == 0:
                self._active += 1
                return True
            if self._waiting >= MAX_SLOT_WAITERS:
                return False
            self._waiting += 1
            try:
                if not self._cond.wait_for(
                    lambda: self._active < self._limit, timeout=SLOT_WAIT_SECS
                ):
                    return False
                self._active += 1
                return True
            finally:
                self._waiting -= 1

    def release(self) -> None:
        with self._cond:
            self._active -= 1
            self._cond.notify()


# Match op-geth --http.corsdomain=* so browser SOS / explorer clients work.
CORS_ALLOW_ORIGIN = "*"
CORS_ALLOW_METHODS = "GET, POST, OPTIONS"
CORS_ALLOW_HEADERS = "Content-Type"
CORS_MAX_AGE = "86400"


def _env(name: str, default: str = "") -> str:
    return os.environ.get(name, default).strip()


def is_method_allowed(method: Any) -> bool:
    """True only when method is an exact allowlisted string."""
    return isinstance(method, str) and method in ALLOWED_METHODS


def _remote_upstream() -> bool:
    """True only after startup has classified the upstream as remote."""
    return STATE is not None and STATE.remote


def is_method_forwarded(method: Any) -> bool:
    """Public allowlist always; sequencer-host methods only on a remote upstream.

    Exact string match. Prefix, case, and whitespace variants stay rejected
    on both doors, and the sequencer-host set is never consulted for them.
    """
    if is_method_allowed(method):
        return True
    return (
        isinstance(method, str)
        and method in SEQUENCER_HOST_VERSION_METHODS
        and _remote_upstream()
    )


def is_jsonrpc_notification(obj: Any) -> bool:
    """JSON-RPC 2.0 Notification = Request object with no id member."""
    return isinstance(obj, dict) and "id" not in obj


def reject_response(req_id: Any, message: str, code: int = JSONRPC_METHOD_NOT_FOUND) -> dict:
    return {
        "jsonrpc": "2.0",
        "id": req_id,
        "error": {"code": code, "message": message},
    }


def filter_single(obj: Any) -> Any:
    """
    Classify one JSON-RPC request element.

    Returns:
      None           — forward upstream
      dict           — synthesised JSON-RPC error Response to return
      OMIT_RESPONSE  — do not forward and do not emit a Response (notification)
    """
    if not isinstance(obj, dict):
        return reject_response(None, "invalid request", JSONRPC_INVALID_REQUEST)
    notif = is_jsonrpc_notification(obj)
    # Notifications never produce a Response and must not reach upstream:
    # an allowlisted notification (eth_getLogs, eth_call, …) would otherwise
    # create EL work with no correlated reply.
    if notif:
        return OMIT_RESPONSE
    # id:null is a valid request id and must get a response; only absent id is a notification.
    req_id = obj["id"]
    method = obj.get("method", None)
    if not isinstance(method, str):
        return reject_response(req_id, "invalid request: method must be a string", JSONRPC_INVALID_REQUEST)
    if not is_method_forwarded(method):
        return reject_response(req_id, f"method not allowed: {method}", JSONRPC_METHOD_NOT_FOUND)
    return None


def classify_body(parsed: Any) -> tuple[str, list[Any], list[Any]]:
    """
    Classify a parsed JSON-RPC body.

    Returns (kind, items, rejects) where kind is 'single', 'batch', or 'empty_batch'.
    For 'empty_batch', items is [] and rejects holds a single error Response object
    (JSON-RPC 2.0: empty array → one Response, not []).
    For 'batch'/'single', items and rejects are the same length; each reject entry
    is None (forward), a Response dict, or OMIT_RESPONSE.
    """
    if isinstance(parsed, list):
        if len(parsed) == 0:
            return (
                "empty_batch",
                [],
                [reject_response(None, "empty batch", JSONRPC_INVALID_REQUEST)],
            )
        rejects = [filter_single(item) for item in parsed]
        return "batch", parsed, rejects
    if isinstance(parsed, dict):
        return "single", [parsed], [filter_single(parsed)]
    # Non-object / non-array JSON value
    return "single", [parsed], [reject_response(None, "invalid request", JSONRPC_INVALID_REQUEST)]


def require_listen_host(host: str) -> str:
    """Allow loopback (local/dev) or 0.0.0.0 (Render-published public read door)."""
    if host not in ("127.0.0.1", "localhost", "::1", "0.0.0.0"):
        raise SystemExit(
            f"ERROR: L2_RPC_FILTER_LISTEN host must be loopback or 0.0.0.0 "
            f"(got {host!r})"
        )
    return host


# Back-compat alias for ForteL2 self-test naming; public listen uses require_listen_host.
def require_loopback_listen(host: str) -> str:
    if host not in ("127.0.0.1", "localhost", "::1"):
        raise SystemExit(
            f"ERROR: L2_RPC_FILTER_LISTEN host must be loopback "
            f"(127.0.0.1/localhost/::1), got {host!r}"
        )
    return host


LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})


def require_http_url(name: str, url: str) -> str:
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise SystemExit(f"ERROR: {name} must be an http(s) URL with a host")
    return url


def remote_upstream_hosts() -> frozenset[str]:
    raw = _env("L2_RPC_FILTER_REMOTE_UPSTREAM_HOSTS", "")
    return frozenset(h.strip().lower() for h in raw.split(",") if h.strip())


def require_upstream(url: str) -> str:
    """Loopback always; remote only when the hostname is explicitly allowlisted."""
    url = require_http_url("L2_RPC_FILTER_UPSTREAM", url)
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    if parsed.username is not None or parsed.password is not None:
        raise SystemExit("ERROR: L2_RPC_FILTER_UPSTREAM must not include userinfo")
    if host in LOOPBACK_HOSTS:
        return url
    allowed = remote_upstream_hosts()
    if host not in allowed:
        raise SystemExit(
            f"ERROR: L2_RPC_FILTER_UPSTREAM must be loopback "
            f"or an allowlisted remote host (got host {host!r})"
        )
    if parsed.scheme != "https":
        raise SystemExit("ERROR: remote L2_RPC_FILTER_UPSTREAM must be https")
    if parsed.port not in (None, 443):
        raise SystemExit("ERROR: remote L2_RPC_FILTER_UPSTREAM must use port 443")
    return url


def require_loopback_upstream(url: str) -> str:
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    if host not in LOOPBACK_HOSTS:
        raise SystemExit(
            f"ERROR: L2_RPC_FILTER_UPSTREAM must be loopback "
            f"(got host {host!r})"
        )
    return url


def _transfer_encoding_is_chunked(te_header: str) -> bool:
    # RFC 7230: if Transfer-Encoding is present, chunked is the final encoding.
    parts = [p.strip().lower() for p in te_header.split(",") if p.strip()]
    return bool(parts) and parts[-1] == "chunked"


def _readline_bounded(rfile, max_line: int = MAX_LINE_BYTES) -> bytes:
    """Read one line; reject if it exceeds max_line (including CRLF)."""
    line = rfile.readline(max_line + 1)
    if not line:
        return b""
    if b"\n" not in line or len(line) > max_line:
        raise ValueError(f"header line exceeds max {max_line} bytes")
    return line


def read_chunked_body(rfile, max_bytes: int = MAX_BODY_BYTES) -> bytes:
    """Decode an HTTP/1.1 chunked body; reject if total exceeds max_bytes.

    Size lines, chunk payloads, chunk CRLFs, and trailers all count toward
    max_bytes. Line length and trailer count are capped separately so a
    missing newline cannot grow RSS without bound.
    """
    chunks: list[bytes] = []
    total = 0
    trailer_count = 0
    while True:
        size_line = _readline_bounded(rfile)
        if not size_line:
            raise ValueError("truncated chunked body")
        total += len(size_line)
        if total > max_bytes:
            raise ValueError(f"body exceeds max {max_bytes} bytes")
        size_field = size_line.strip()
        if b";" in size_field:
            size_field = size_field.split(b";", 1)[0].strip()
        try:
            size = int(size_field, 16)
        except ValueError as exc:
            raise ValueError("bad chunk size") from exc
        if size < 0:
            raise ValueError("bad chunk size")
        if size == 0:
            # Consume optional trailers until the terminating blank line.
            while True:
                trailer = _readline_bounded(rfile)
                if not trailer:
                    raise ValueError("truncated chunked trailers")
                total += len(trailer)
                if total > max_bytes:
                    raise ValueError(f"body exceeds max {max_bytes} bytes")
                if trailer in (b"\r\n", b"\n"):
                    break
                trailer_count += 1
                if trailer_count > MAX_TRAILER_LINES:
                    raise ValueError(f"too many trailer lines (max {MAX_TRAILER_LINES})")
            break
        if total + size + 2 > max_bytes:
            raise ValueError(f"body exceeds max {max_bytes} bytes")
        data = rfile.read(size)
        if len(data) < size:
            raise ValueError("truncated chunk")
        chunks.append(data)
        total += size
        crlf = rfile.read(2)
        if crlf != b"\r\n":
            raise ValueError("missing chunk CRLF")
        total += 2
    return b"".join(chunks)


class DeadlineReader:
    """Bound the total time spent reading from a client socket.

    A socket timeout restarts on every recv, so one byte every few seconds
    never trips it. This does at most one recv per step and shrinks the socket
    timeout to the time left before each one. The caller restores the timeout.
    """

    def __init__(self, rfile: Any, sock: Any, seconds: float) -> None:
        self._rfile = rfile
        self._sock = sock
        self._seconds = seconds
        self._deadline = time.monotonic() + seconds

    def _expired(self) -> BodyReadTimeout:
        return BodyReadTimeout(f"body not received within {self._seconds:g} s")

    def _arm(self) -> None:
        remaining = self._deadline - time.monotonic()
        if remaining <= 0:
            raise self._expired()
        self._sock.settimeout(remaining)

    def read(self, size: int) -> bytes:
        chunks: list[bytes] = []
        left = size
        while left > 0:
            self._arm()
            try:
                chunk = self._rfile.read1(min(left, DOWNSTREAM_READ_CHUNK))
            except _TIMEOUT_TYPES:
                raise self._expired() from None
            if not chunk:
                break
            chunks.append(chunk)
            left -= len(chunk)
        return b"".join(chunks)

    def readline(self, limit: int) -> bytes:
        line = b""
        while len(line) < limit:
            self._arm()
            try:
                buffered = self._rfile.peek(1)
            except _TIMEOUT_TYPES:
                raise self._expired() from None
            if not buffered:
                break
            newline = buffered.find(b"\n")
            take = len(buffered) if newline < 0 else newline + 1
            line += self._rfile.read(min(take, limit - len(line)))
            if line.endswith(b"\n"):
                break
        return line


def read_http_body(headers, rfile, max_bytes: int = MAX_BODY_BYTES) -> bytes:
    """
    Read a request body supporting Content-Length and Transfer-Encoding: chunked.

    cloudflared (HTTP/1.1 to origin) often emits chunked when the inbound length
    is unknown — that is the normal SOS path once the tunnel is up.
    """
    te = headers.get("Transfer-Encoding", "") or ""
    if _transfer_encoding_is_chunked(te):
        return read_chunked_body(rfile, max_bytes=max_bytes)
    if te.strip():
        # Non-chunked TE (e.g. gzip alone) is not supported on this door.
        raise ValueError(f"unsupported Transfer-Encoding: {te!r}")
    raw_len = headers.get("Content-Length", "0") or "0"
    try:
        length = int(raw_len)
    except ValueError as exc:
        raise ValueError("bad Content-Length") from exc
    if length < 0:
        raise ValueError("negative Content-Length")
    if length > max_bytes:
        raise ValueError(f"body exceeds max {max_bytes} bytes")
    if length == 0:
        return b""
    data = rfile.read(length)
    if len(data) < length:
        raise ValueError("truncated body")
    return data


STATE: Optional["FilterState"] = None


# urllib's timeout restarts on every socket operation: each address tried, the
# TLS handshake, each send, each recv of the headers or body. The classes below
# give each operation only the time left, so a forward as a whole ends at its
# deadline. They act only on a Request that carries a ``deadline``.


def _time_left(deadline: float) -> float:
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise socket.timeout("timed out")
    return remaining


class _DeadlineRaw(io.RawIOBase):
    """Response stream that re-arms the socket timeout before every recv."""

    def __init__(self, raw: Any, sock: Any, deadline: float) -> None:
        super().__init__()
        self._raw = raw
        self._sock = sock
        self._deadline = deadline

    def readable(self) -> bool:
        return True

    def readinto(self, buffer: Any) -> Any:
        self._sock.settimeout(_time_left(self._deadline))
        return self._raw.readinto(buffer)

    def close(self) -> None:
        self._raw.close()
        super().close()


def _bound_connection(conn: Any, deadline: float) -> Any:
    """Make every socket operation of one http.client connection obey deadline."""

    def connect(address: Any, _timeout: Any = None, source: Any = None) -> Any:
        # Name lookup has no timeout in Python; it is only noticed afterwards.
        host, port = address
        last: Optional[OSError] = None
        for info in socket.getaddrinfo(host, port, 0, socket.SOCK_STREAM):
            try:
                sock = socket.create_connection(
                    info[4][:2], _time_left(deadline), source
                )
            except OSError as exc:
                last = exc
                continue
            # The TLS handshake inherits this timeout and treats it as a total.
            sock.settimeout(_time_left(deadline))
            return sock
        raise last or OSError(f"no address found for {host!r}")

    def send(data: Any) -> None:
        if conn.sock is None:
            conn.connect()
        view = memoryview(data)
        # One TLS record per step: SSLSocket.sendall restarts its timeout for
        # each record.
        for start in range(0, len(view), TLS_RECORD_BYTES):
            conn.sock.settimeout(_time_left(deadline))
            conn.sock.sendall(view[start : start + TLS_RECORD_BYTES])

    def response(sock: Any, *args: Any, **kwargs: Any) -> Any:
        resp = http.client.HTTPResponse(sock, *args, **kwargs)
        resp.fp = io.BufferedReader(_DeadlineRaw(resp.fp.detach(), sock, deadline))
        return resp

    conn._create_connection = connect
    conn.send = send
    conn.response_class = response
    return conn


class _DeadlineMixin:
    def do_open(self, http_class: Any, req: Any, **kwargs: Any) -> Any:
        deadline = getattr(req, "deadline", None)
        if deadline is None:
            return super().do_open(http_class, req, **kwargs)  # type: ignore[misc]

        def bounded(host: str, **conn_kwargs: Any) -> Any:
            return _bound_connection(http_class(host, **conn_kwargs), deadline)

        return super().do_open(bounded, req, **kwargs)  # type: ignore[misc]


class _DeadlineHTTPHandler(_DeadlineMixin, urllib.request.HTTPHandler):
    pass


class _DeadlineHTTPSHandler(_DeadlineMixin, urllib.request.HTTPSHandler):
    pass


class UpstreamRedirect(Exception):
    """A remote forward must never send Access headers to a redirect target."""


class _RemoteErrorProcessor(urllib.request.HTTPErrorProcessor):
    def http_response(self, request: Any, response: Any) -> Any:
        # Intercept before urllib dispatches to HTTPRedirectHandler, which
        # parses Location even before it calls redirect_request.
        if _remote_upstream() and 300 <= response.code < 400:
            response.close()
            raise UpstreamRedirect
        return super().http_response(request, response)

    https_response = http_response


def max_inflight_from_env() -> int:
    raw = _env("L2_RPC_FILTER_MAX_INFLIGHT", str(DEFAULT_MAX_INFLIGHT))
    if not re.fullmatch(r"[0-9]+", raw) or int(raw) < 1:
        raise SystemExit(
            f"ERROR: L2_RPC_FILTER_MAX_INFLIGHT must be an integer >= 1 (got {raw!r})"
        )
    return int(raw)


class FilterState:
    def __init__(self) -> None:
        upstream = _env("L2_RPC_FILTER_UPSTREAM", "http://127.0.0.1:8546")
        self.upstream = require_upstream(upstream)
        host = (urlparse(self.upstream).hostname or "").lower()
        self.remote = host not in LOOPBACK_HOSTS
        self.access_id = _env("CF_ACCESS_CLIENT_ID")
        self.access_secret = _env("CF_ACCESS_CLIENT_SECRET")
        if self.remote and (not self.access_id or not self.access_secret):
            raise SystemExit(
                "ERROR: remote upstream requires CF_ACCESS_CLIENT_ID and "
                "CF_ACCESS_CLIENT_SECRET"
            )
        # None on loopback: SettlementOS reads the replica through that door
        # and its concurrency was never measured.
        self.gate: Optional[InflightGate] = (
            InflightGate(max_inflight_from_env()) if self.remote else None
        )
        if self.remote:
            urllib.request.install_opener(
                urllib.request.build_opener(
                    _DeadlineHTTPHandler,
                    _DeadlineHTTPSHandler,
                    _RemoteErrorProcessor,
                )
            )


def _declared_content_length(headers: Any) -> Optional[int]:
    if headers is None:
        return None
    raw = headers.get("Content-Length")
    if raw is None or raw == "":
        return None
    try:
        length = int(raw)
    except (TypeError, ValueError):
        return None
    if length < 0:
        return None
    return length


def read_upstream_bounded(resp: Any, max_bytes: int = MAX_RESPONSE_BYTES) -> bytes:
    """Read an upstream body with a hard byte budget.

    Streams in chunks instead of resp.read() so a huge reply cannot be
    slurped in one allocation. Stops at max_bytes+1 and raises rather than
    returning a truncated JSON-RPC payload. The caller closes the response
    without draining the remainder.

    HTTPResponse.read(n) returns b"" on premature EOF and does not raise
    IncompleteRead. If Content-Length was declared, require that many bytes
    before accepting EOF.
    """
    declared = _declared_content_length(getattr(resp, "headers", None))
    if declared is not None and declared > max_bytes:
        raise UpstreamBodyTooLarge(
            f"upstream response exceeds max {max_bytes} bytes"
        )
    chunks: list[bytes] = []
    total = 0
    while True:
        want = min(UPSTREAM_READ_CHUNK, max_bytes + 1 - total)
        chunk = resp.read(want)
        if not chunk:
            break
        if isinstance(chunk, str):
            chunk = chunk.encode("utf-8")
        chunks.append(chunk)
        total += len(chunk)
        if total > max_bytes:
            raise UpstreamBodyTooLarge(
                f"upstream response exceeds max {max_bytes} bytes"
            )
    if declared is not None and total != declared:
        raise UpstreamBodyTruncated(
            f"upstream response truncated: got {total} of {declared} bytes"
        )
    return b"".join(chunks)


def _request_id(item: Any) -> Any:
    if isinstance(item, dict) and "id" in item:
        return item.get("id")
    return None


def _upstream_too_large_reply(req_id: Any = None) -> tuple[int, bytes, str]:
    err = reject_response(
        req_id,
        f"upstream response exceeds max {MAX_RESPONSE_BYTES} bytes",
        JSONRPC_SERVER_ERROR,
    )
    return 502, json.dumps(err).encode(), "application/json"


def _upstream_truncated_reply(req_id: Any = None) -> tuple[int, bytes, str]:
    err = reject_response(
        req_id,
        "upstream response truncated",
        JSONRPC_SERVER_ERROR,
    )
    return 502, json.dumps(err).encode(), "application/json"


def _upstream_timeout_reply(req_id: Any = None) -> tuple[int, bytes, str]:
    err = reject_response(req_id, "upstream timeout", JSONRPC_SERVER_ERROR)
    return 502, json.dumps(err).encode(), "application/json"


def _forward(
    body: bytes,
    content_type: str,
    deadline: Optional[float] = None,
    *,
    req_id: Any = None,
) -> tuple[int, bytes, str]:
    """POST once upstream; never retried. Any timeout becomes UpstreamTimeout."""
    try:
        return _forward_once(body, content_type, deadline)
    except UpstreamRedirect:
        err = reject_response(req_id, "upstream redirect refused", JSONRPC_SERVER_ERROR)
        return 502, json.dumps(err).encode(), "application/json"
    except _TIMEOUT_TYPES:
        raise UpstreamTimeout("upstream timeout") from None
    except urllib.error.URLError as exc:
        if isinstance(exc.reason, _TIMEOUT_TYPES):
            raise UpstreamTimeout("upstream timeout") from None
        raise


def _forward_once(
    body: bytes, content_type: str, deadline: Optional[float]
) -> tuple[int, bytes, str]:
    assert STATE is not None
    headers = {
        "Content-Type": content_type or "application/json",
        "User-Agent": "fortel2-rpc-method-filter/1",
    }
    if STATE.remote:
        headers["CF-Access-Client-Id"] = STATE.access_id
        headers["CF-Access-Client-Secret"] = STATE.access_secret
    req = urllib.request.Request(
        STATE.upstream,
        data=body,
        method="POST",
        headers=headers,
    )
    timeout = LOOPBACK_FORWARD_TIMEOUT_SECS
    if deadline is not None:
        timeout = deadline - time.monotonic()
        if timeout <= 0:
            raise UpstreamTimeout("upstream timeout")
        req.deadline = deadline
    try:
        # nosemgrep: python.lang.security.audit.dynamic-urllib-use-detected.dynamic-urllib-use-detected
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            payload = read_upstream_bounded(resp, MAX_RESPONSE_BYTES)
            ctype = resp.headers.get("Content-Type", "application/json")
            return resp.status, payload, ctype
    except urllib.error.HTTPError as err:
        try:
            payload = read_upstream_bounded(err, MAX_RESPONSE_BYTES)
            ctype = err.headers.get("Content-Type", "application/json")
            return err.code, payload, ctype
        finally:
            err.close()


@contextmanager
def _forwarding_slot(req_id: Any = None) -> Iterator[Optional[float]]:
    """Hold one in-flight slot; yield the deadline for all work done under it.

    Loopback upstream: no slot and no deadline (yields None).
    """
    assert STATE is not None
    gate = STATE.gate
    if gate is None:
        yield None
        return
    if not gate.acquire():
        raise FilterBusy(req_id)
    try:
        yield time.monotonic() + REQUEST_DEADLINE_SECS
    finally:
        gate.release()


def _exception_text(exc: BaseException) -> str:
    """Exception text that is safe to return to a client.

    http.client quotes a malformed header value in its ValueError, which here
    could be an Access credential. Socket and TLS errors never carry headers.
    """
    if isinstance(exc, OSError) or not _remote_upstream():
        return str(exc)
    return type(exc).__name__


def _add_cors_headers(handler: BaseHTTPRequestHandler) -> None:
    handler.send_header("Access-Control-Allow-Origin", CORS_ALLOW_ORIGIN)
    handler.send_header("Access-Control-Allow-Methods", CORS_ALLOW_METHODS)
    handler.send_header("Access-Control-Allow-Headers", CORS_ALLOW_HEADERS)
    handler.send_header("Access-Control-Max-Age", CORS_MAX_AGE)


def _write_json(
    handler: BaseHTTPRequestHandler,
    status: int,
    payload: bytes,
    ctype: str = "application/json",
    close: bool = False,
    retry_after: Optional[int] = None,
) -> None:
    handler.send_response(status)
    _add_cors_headers(handler)
    if retry_after is not None:
        handler.send_header("Retry-After", str(retry_after))
    if close:
        # RFC 9112 §9.6: a server that does not consume the entire request
        # body MUST close rather than reuse the connection. Keep-alive after
        # an unread oversize/chunked error desyncs the next request (smuggle).
        handler.send_header("Connection", "close")
        handler.close_connection = True
    handler.send_header("Content-Type", ctype)
    handler.send_header("Content-Length", str(len(payload)))
    handler.end_headers()
    # sendall treats the socket timeout as a total. Writing in pieces keeps it
    # an idle limit, so a slow client can still take a full 8 MiB reply.
    view = memoryview(payload)
    for start in range(0, len(view), DOWNSTREAM_WRITE_CHUNK):
        handler.wfile.write(view[start : start + DOWNSTREAM_WRITE_CHUNK])


def _empty_rpc_reply() -> tuple[int, bytes, str]:
    """No JSON-RPC Response object to return (notifications-only / omitted)."""
    return 200, b"", "text/plain"


def handle_jsonrpc_body(body: bytes, content_type: str) -> tuple[int, bytes, str]:
    """Pure-ish entry: filter then forward. Returns (http_status, body, content_type)."""
    try:
        parsed = json.loads(body.decode("utf-8") if body else "null")
    except (UnicodeDecodeError, json.JSONDecodeError):
        err = reject_response(None, "parse error", JSONRPC_PARSE_ERROR)
        return 200, json.dumps(err).encode(), "application/json"

    if isinstance(parsed, list) and len(parsed) > MAX_BATCH_ITEMS:
        err = reject_response(
            None, f"batch exceeds max {MAX_BATCH_ITEMS} items", JSONRPC_INVALID_REQUEST
        )
        return 200, json.dumps(err).encode(), "application/json"

    kind, items, rejects = classify_body(parsed)

    if kind == "empty_batch":
        # Do not zip([], [err]) — that silently drops the synthesised error.
        return 200, json.dumps(rejects[0]).encode(), "application/json"

    if kind == "single":
        reject = rejects[0]
        if reject is OMIT_RESPONSE:
            return _empty_rpc_reply()
        if reject is not None:
            return 200, json.dumps(reject).encode(), "application/json"
        req_id = _request_id(items[0])
        try:
            with _forwarding_slot(req_id) as deadline:
                return _forward(body, content_type, deadline, req_id=req_id)
        except UpstreamBodyTooLarge:
            return _upstream_too_large_reply(req_id)
        except UpstreamBodyTruncated:
            return _upstream_truncated_reply(req_id)
        except UpstreamTimeout:
            return _upstream_timeout_reply(req_id)

    # Batch: if every element is allowed, forward the original body unchanged.
    # Notifications are OMIT_RESPONSE, so an all-allowed batch has no
    # notification elements.
    if all(r is None for r in rejects):
        try:
            with _forwarding_slot() as deadline:
                return _forward(body, content_type, deadline)
        except UpstreamBodyTooLarge:
            return _upstream_too_large_reply()
        except UpstreamBodyTruncated:
            return _upstream_truncated_reply()
        except UpstreamTimeout:
            return _upstream_timeout_reply()

    if any(r is None for r in rejects):
        with _forwarding_slot() as deadline:
            return _assemble_batch(items, rejects, deadline)
    return _assemble_batch(items, rejects, None)


def _assemble_batch(
    items: list[Any], rejects: list[Any], deadline: Optional[float]
) -> tuple[int, bytes, str]:
    """Mixed / all-rejected batch: check each element independently.

    Forward allowed calls one-by-one; synthesise errors for the rest.
    Preserve request order among Response objects; omit notifications entirely.
    After one forward times out, the remaining allowed calls are not sent.
    Nor are they once less than ORIGIN_DEADLINE_SECS is left before deadline.
    """
    out: list[Any] = []
    http_status = 200
    assembled = 0
    stop_sending = False
    for item, reject in zip(items, rejects):
        if reject is OMIT_RESPONSE:
            continue
        if reject is None and (
            stop_sending
            or (
                deadline is not None
                and deadline - time.monotonic() < ORIGIN_DEADLINE_SECS
            )
        ):
            stop_sending = True
            http_status = 502 if http_status == 200 else http_status
            reject = reject_response(
                _request_id(item),
                "not executed: request deadline exceeded",
                JSONRPC_SERVER_ERROR,
            )
        if reject is not None:
            encoded = json.dumps(reject).encode()
            assembled += len(encoded)
            if assembled > MAX_RESPONSE_BYTES:
                return _upstream_too_large_reply()
            out.append(reject)
            continue
        try:
            status, payload, _ctype = _forward(
                json.dumps(item).encode(),
                "application/json",
                deadline,
                req_id=_request_id(item),
            )
        except UpstreamTimeout:
            stop_sending = True
            err = reject_response(
                _request_id(item), "upstream timeout", JSONRPC_SERVER_ERROR
            )
            assembled += len(json.dumps(err).encode())
            if assembled > MAX_RESPONSE_BYTES:
                return _upstream_too_large_reply()
            if http_status == 200:
                http_status = 502
            out.append(err)
            continue
        except UpstreamBodyTooLarge:
            err = reject_response(
                _request_id(item),
                f"upstream response exceeds max {MAX_RESPONSE_BYTES} bytes",
                JSONRPC_SERVER_ERROR,
            )
            encoded = json.dumps(err).encode()
            assembled += len(encoded)
            if assembled > MAX_RESPONSE_BYTES:
                return _upstream_too_large_reply()
            if http_status == 200:
                http_status = 502
            out.append(err)
            continue
        except UpstreamBodyTruncated:
            err = reject_response(
                _request_id(item),
                "upstream response truncated",
                JSONRPC_SERVER_ERROR,
            )
            encoded = json.dumps(err).encode()
            assembled += len(encoded)
            if assembled > MAX_RESPONSE_BYTES:
                return _upstream_too_large_reply()
            if http_status == 200:
                http_status = 502
            out.append(err)
            continue
        assembled += len(payload)
        if assembled > MAX_RESPONSE_BYTES:
            return _upstream_too_large_reply()
        # Propagate the first non-2xx upstream status (matches single-call
        # passthrough). Later differing codes are ignored so clients still see
        # *a* failure rather than a silent HTTP 200 wrapping upstream 429/5xx.
        if not (200 <= status < 300) and http_status == 200:
            http_status = status
        try:
            out.append(json.loads(payload.decode("utf-8")))
        except (UnicodeDecodeError, json.JSONDecodeError):
            out.append(
                reject_response(
                    _request_id(item),
                    f"upstream returned non-JSON (HTTP {status})",
                    JSONRPC_SERVER_ERROR,
                )
            )
    if not out:
        # JSON-RPC 2.0: if a batch yields no Response objects, return nothing.
        return _empty_rpc_reply()
    encoded_out = json.dumps(out).encode()
    if len(encoded_out) > MAX_RESPONSE_BYTES:
        return _upstream_too_large_reply()
    return http_status, encoded_out, "application/json"


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    # Suppress "Server: BaseHTTP/0.6 Python/x.y" on a tunnel-facing door.
    server_version = "fortel2-rpc-filter/1"
    sys_version = ""
    # Applied to the client socket by StreamRequestHandler.setup().
    timeout = IDLE_TIMEOUT_SECS

    def log_message(self, fmt: str, *args) -> None:  # noqa: A003
        sys.stderr.write("%s - %s\n" % (self.address_string(), fmt % args))

    def do_OPTIONS(self) -> None:  # noqa: N802
        # Browser preflight for cross-origin application/json POSTs.
        self.send_response(204)
        _add_cors_headers(self)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_POST(self) -> None:  # noqa: N802
        reader = DeadlineReader(self.rfile, self.connection, BODY_READ_DEADLINE_SECS)
        try:
            try:
                body = read_http_body(self.headers, reader)
            finally:
                self.connection.settimeout(self.timeout)
        except ValueError as exc:
            msg = reject_response(None, f"bad request body: {exc}", JSONRPC_INVALID_REQUEST)
            _write_json(self, 400, json.dumps(msg).encode(), close=True)
            return
        ctype = self.headers.get("Content-Type", "application/json")
        try:
            status, payload, out_ctype = handle_jsonrpc_body(body, ctype)
        except FilterBusy as exc:
            msg = reject_response(exc.req_id, str(exc), JSONRPC_SERVER_ERROR)
            _write_json(self, 503, json.dumps(msg).encode(), retry_after=1)
            return
        except Exception as exc:  # noqa: BLE001
            msg = reject_response(
                None, f"filter error: {_exception_text(exc)}", JSONRPC_SERVER_ERROR
            )
            _write_json(self, 502, json.dumps(msg).encode())
            return
        _write_json(self, status, payload, out_ctype)

    def _health_body(self) -> bytes:
        assert STATE is not None
        return (
            f'{{"ok":true,"upstream":"{STATE.upstream}",'
            f'"allowed":{len(ALLOWED_METHODS)}}}\n'
        ).encode()

    def do_GET(self) -> None:  # noqa: N802
        _write_json(self, 200, self._health_body())

    def do_HEAD(self) -> None:  # noqa: N802
        # Render's default health probe is HEAD /. BaseHTTPRequestHandler 501s
        # unknown methods, which shows up as a failed deploy even when GET works.
        body = self._health_body()
        self.send_response(200)
        _add_cors_headers(self)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()


def self_test() -> None:
    """Property checks for test-helpers.sh (no live op-geth required)."""
    import io
    import json
    import socket
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    assert "fortel2_versions" not in ALLOWED_METHODS
    assert "fortel2_versions" not in _T5_D1_ALLOWED_METHODS
    assert SEQUENCER_HOST_VERSION_METHODS == frozenset({"fortel2_versions"})
    assert is_method_allowed("fortel2_versions") is False
    assert is_method_forwarded("fortel2_versions") is False
    assert is_method_allowed("eth_blockNumber") is True
    # MR-2: write method present in T5-D1 source set, stripped for public reads.
    assert "eth_sendRawTransaction" in _T5_D1_ALLOWED_METHODS
    assert is_method_allowed("eth_sendRawTransaction") is False
    for m in (
        "eth_newFilter",
        "eth_newBlockFilter",
        "eth_getFilterChanges",
        "eth_getFilterLogs",
        "eth_uninstallFilter",
    ):
        assert m in _T5_D1_ALLOWED_METHODS, m
        assert is_method_allowed(m) is False, m
    assert is_method_allowed("eth_getLogs") is True
    assert is_method_allowed("eth_newPendingTransactionFilter") is False  # mempool
    assert is_method_allowed("eth_newFilterEvil") is False  # prefix trap after #6
    assert is_method_allowed("admin_peers") is False
    assert is_method_allowed("debug_traceBlockByNumber") is False
    assert is_method_allowed("miner_start") is False
    assert is_method_allowed("txpool_status") is False
    assert is_method_allowed("foo_bar") is False
    assert is_method_allowed("eth_evilMustFail") is False  # prefix trap
    assert is_method_allowed("Eth_blockNumber") is False  # case
    assert is_method_allowed("eth_blockNumber ") is False  # whitespace
    assert is_method_allowed(None) is False
    assert require_listen_host("0.0.0.0") == "0.0.0.0"
    assert require_listen_host("127.0.0.1") == "127.0.0.1"
    try:
        require_listen_host("1.2.3.4")
        raise AssertionError("require_listen_host should have exited")
    except SystemExit as exc:
        assert "0.0.0.0" in str(exc) or "loopback" in str(exc).lower()

    assert require_upstream("http://127.0.0.1:8546") == "http://127.0.0.1:8546"
    try:
        require_upstream("https://fortel2-write.ente.ltd")
        raise AssertionError("require_upstream should have exited")
    except SystemExit as exc:
        assert "allowlisted" in str(exc) or "loopback" in str(exc).lower()
    prev_hosts = os.environ.get("L2_RPC_FILTER_REMOTE_UPSTREAM_HOSTS")
    os.environ["L2_RPC_FILTER_REMOTE_UPSTREAM_HOSTS"] = "fortel2-write.ente.ltd"
    try:
        assert (
            require_upstream("https://fortel2-write.ente.ltd")
            == "https://fortel2-write.ente.ltd"
        )
        try:
            require_upstream("http://fortel2-write.ente.ltd")
            raise AssertionError("http remote should have exited")
        except SystemExit as exc:
            assert "https" in str(exc)
        try:
            require_upstream("https://evil.example")
            raise AssertionError("non-allowlisted host should have exited")
        except SystemExit as exc:
            assert "allowlisted" in str(exc) or "loopback" in str(exc).lower()
    finally:
        if prev_hosts is None:
            os.environ.pop("L2_RPC_FILTER_REMOTE_UPSTREAM_HOSTS", None)
        else:
            os.environ["L2_RPC_FILTER_REMOTE_UPSTREAM_HOSTS"] = prev_hosts

    kind, _items, rejects = classify_body(
        [
            {"jsonrpc": "2.0", "id": 1, "method": "eth_blockNumber", "params": []},
            {"jsonrpc": "2.0", "id": 2, "method": "admin_peers", "params": []},
        ]
    )
    assert kind == "batch"
    assert rejects[0] is None
    assert rejects[1] is not None and rejects[1]["error"]["code"] == JSONRPC_METHOD_NOT_FOUND
    assert "admin_peers" in rejects[1]["error"]["message"]

    # Empty batch → single -32600 object (not []).
    kind, items, rejects = classify_body([])
    assert kind == "empty_batch" and items == []
    status, payload, _ctype = handle_jsonrpc_body(b"[]", "application/json")
    assert status == 200
    empty_resp = json.loads(payload)
    assert isinstance(empty_resp, dict)
    assert empty_resp["error"]["code"] == JSONRPC_INVALID_REQUEST

    # Chunked body decoding (unit).
    raw = b'{"jsonrpc":"2.0","id":1,"method":"eth_blockNumber","params":[]}'
    chunked = f"{len(raw):x}\r\n".encode() + raw + b"\r\n0\r\n\r\n"
    assert read_chunked_body(io.BytesIO(chunked)) == raw

    class _Hdr(dict):
        def get(self, k, default=None):  # noqa: A003
            for key, val in self.items():
                if key.lower() == k.lower():
                    return val
            return default

    assert (
        read_http_body(_Hdr({"Transfer-Encoding": "chunked"}), io.BytesIO(chunked)) == raw
    )

    # Unbounded chunk-size line (no newline) must reject without slurping the rest.
    long_line = io.BytesIO(b"a" * (MAX_LINE_BYTES + 64))
    try:
        read_chunked_body(long_line)
        raise AssertionError("oversize chunk-size line should have failed")
    except ValueError as exc:
        assert "header line exceeds" in str(exc)
    assert long_line.tell() <= MAX_LINE_BYTES + 1

    # Trailer flood: many short lines stay under MAX_BODY_BYTES but must still cap.
    flood = b"0\r\n" + b"x:1\r\n" * (MAX_TRAILER_LINES + 5) + b"\r\n"
    try:
        read_chunked_body(io.BytesIO(flood))
        raise AssertionError("trailer flood should have failed")
    except ValueError as exc:
        assert "trailer" in str(exc).lower()

    seen: list[Any] = []
    upstream_status = {"code": 200}

    class Upstream(BaseHTTPRequestHandler):
        server_version = "test-upstream/1"
        sys_version = ""

        def log_message(self, *_args) -> None:  # noqa: A003
            return

        def do_POST(self) -> None:  # noqa: N802
            n = int(self.headers.get("Content-Length", "0"))
            body = self.rfile.read(n)
            seen.append(json.loads(body.decode()))
            code = upstream_status["code"]
            if code == 200:
                payload = b'{"jsonrpc":"2.0","id":1,"result":"0x1"}'
            else:
                payload = b'{"jsonrpc":"2.0","id":1,"error":{"code":-32000,"message":"busy"}}'
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

    up = ThreadingHTTPServer(("127.0.0.1", 0), Upstream)
    up_port = up.server_address[1]
    threading.Thread(target=up.serve_forever, daemon=True).start()

    global STATE
    os.environ["L2_RPC_FILTER_UPSTREAM"] = f"http://127.0.0.1:{up_port}"
    STATE = FilterState()

    status, payload, _ctype = handle_jsonrpc_body(
        b'{"jsonrpc":"2.0","id":9,"method":"foo_bar","params":[]}',
        "application/json",
    )
    assert status == 200
    assert json.loads(payload)["error"]["code"] == JSONRPC_METHOD_NOT_FOUND
    assert seen == []

    # Loopback upstream (this self-test's op-reth stand-in) must not see it.
    status, payload, _ctype = handle_jsonrpc_body(
        b'{"jsonrpc":"2.0","id":8,"method":"fortel2_versions","params":[]}',
        "application/json",
    )
    assert status == 200
    denied_versions = json.loads(payload)
    assert denied_versions["error"]["code"] == JSONRPC_METHOD_NOT_FOUND
    assert denied_versions["error"]["message"] == "method not allowed: fortel2_versions"
    assert seen == []

    status, payload, _ctype = handle_jsonrpc_body(
        json.dumps(
            [
                {"jsonrpc": "2.0", "id": 1, "method": "eth_blockNumber", "params": []},
                {"jsonrpc": "2.0", "id": 2, "method": "admin_peers", "params": []},
            ]
        ).encode(),
        "application/json",
    )
    resp = json.loads(payload)
    assert status == 200
    assert isinstance(resp, list) and len(resp) == 2
    assert resp[0].get("result") == "0x1"
    assert resp[1]["error"]["code"] == JSONRPC_METHOD_NOT_FOUND
    assert len(seen) == 1
    assert seen[0]["method"] == "eth_blockNumber"

    # Mixed batch must surface upstream non-2xx (not collapse to HTTP 200).
    seen.clear()
    upstream_status["code"] = 503
    status, payload, _ctype = handle_jsonrpc_body(
        json.dumps(
            [
                {"jsonrpc": "2.0", "id": 1, "method": "eth_blockNumber", "params": []},
                {"jsonrpc": "2.0", "id": 2, "method": "admin_peers", "params": []},
            ]
        ).encode(),
        "application/json",
    )
    assert status == 503, status
    mixed = json.loads(payload)
    assert mixed[1]["error"]["code"] == JSONRPC_METHOD_NOT_FOUND
    upstream_status["code"] = 200

    try:
        require_loopback_listen("0.0.0.0")
        raise AssertionError("require_loopback_listen should have exited")
    except SystemExit as exc:
        assert "loopback" in str(exc).lower() or "127.0.0.1" in str(exc)

    # End-to-end: chunked allowed reaches upstream; chunked denied is filtered.
    filt = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    filt_port = filt.server_address[1]
    threading.Thread(target=filt.serve_forever, daemon=True).start()

    def _raw_post(port: int, headers: bytes, body_payload: bytes) -> tuple[bytes, bytes]:
        s = socket.create_connection(("127.0.0.1", port), timeout=5)
        s.sendall(
            b"POST / HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Type: application/json\r\n"
            + headers
            + b"\r\n"
            + body_payload
        )
        data = b""
        while b"\r\n\r\n" not in data or (
            b"Content-Length:" in data
            and len(data.split(b"\r\n\r\n", 1)[1])
            < int(
                [
                    l.split(b":", 1)[1].strip()
                    for l in data.split(b"\r\n\r\n", 1)[0].split(b"\r\n")
                    if l.lower().startswith(b"content-length:")
                ][0]
            )
        ):
            chunk = s.recv(4096)
            if not chunk:
                break
            data += chunk
        s.close()
        hdr, body = data.split(b"\r\n\r\n", 1)
        return hdr, body

    seen.clear()
    allow_body = b'{"jsonrpc":"2.0","id":1,"method":"eth_blockNumber","params":[]}'
    allow_chunk = f"{len(allow_body):x}\r\n".encode() + allow_body + b"\r\n0\r\n\r\n"
    hdr, body = _raw_post(filt_port, b"Transfer-Encoding: chunked\r\n", allow_chunk)
    assert b"Python/" not in hdr  # banner suppressed
    assert b"BaseHTTP/" not in hdr
    assert json.loads(body).get("result") == "0x1"
    assert len(seen) == 1 and seen[0]["method"] == "eth_blockNumber"

    seen.clear()
    deny_body = b'{"jsonrpc":"2.0","id":1,"method":"admin_peers","params":[]}'
    deny_chunk = f"{len(deny_body):x}\r\n".encode() + deny_body + b"\r\n0\r\n\r\n"
    deny_hdr, body = _raw_post(filt_port, b"Transfer-Encoding: chunked\r\n", deny_chunk)
    assert json.loads(body)["error"]["code"] == JSONRPC_METHOD_NOT_FOUND
    assert seen == []  # must still filter after reading chunked body
    # CORS on every JSON response (browser clients on the public URL).
    assert b"Access-Control-Allow-Origin: *" in hdr
    assert b"Access-Control-Allow-Origin: *" in deny_hdr

    # Notifications (no id): rejected single emits no Response and never hits upstream.
    seen.clear()
    status, payload, _ctype = handle_jsonrpc_body(
        b'{"jsonrpc":"2.0","method":"admin_peers","params":[]}',
        "application/json",
    )
    assert status == 200 and payload == b""
    assert seen == []
    assert (
        filter_single({"jsonrpc": "2.0", "method": "admin_peers", "params": []})
        is OMIT_RESPONSE
    )
    # Allowlisted notifications are also omitted and never forwarded.
    seen.clear()
    status, payload, _ctype = handle_jsonrpc_body(
        b'{"jsonrpc":"2.0","method":"eth_blockNumber","params":[]}',
        "application/json",
    )
    assert status == 200 and payload == b""
    assert seen == []
    assert (
        filter_single({"jsonrpc": "2.0", "method": "eth_blockNumber", "params": []})
        is OMIT_RESPONSE
    )
    # Filter methods are rejected on the public read door.
    seen.clear()
    status, payload, _ctype = handle_jsonrpc_body(
        b'{"jsonrpc":"2.0","id":1,"method":"eth_newFilter","params":[{}]}',
        "application/json",
    )
    assert status == 200
    assert json.loads(payload)["error"]["code"] == JSONRPC_METHOD_NOT_FOUND
    assert seen == []
    # id:null is a request id, not a notification — still gets an error Response.
    null_id_reject = filter_single(
        {"jsonrpc": "2.0", "id": None, "method": "admin_peers", "params": []}
    )
    assert isinstance(null_id_reject, dict)
    assert null_id_reject["error"]["code"] == JSONRPC_METHOD_NOT_FOUND
    assert null_id_reject["id"] is None

    # Mixed batch: omit notifications; keep correlated Responses only.
    seen.clear()
    status, payload, _ctype = handle_jsonrpc_body(
        json.dumps(
            [
                {"jsonrpc": "2.0", "method": "admin_peers", "params": []},
                {"jsonrpc": "2.0", "method": "eth_blockNumber", "params": []},
                {"jsonrpc": "2.0", "id": 1, "method": "eth_blockNumber", "params": []},
                {"jsonrpc": "2.0", "id": 2, "method": "txpool_status", "params": []},
            ]
        ).encode(),
        "application/json",
    )
    assert status == 200
    mixed_notif = json.loads(payload)
    assert isinstance(mixed_notif, list) and len(mixed_notif) == 2
    assert mixed_notif[0].get("result") == "0x1"
    assert mixed_notif[1]["error"]["code"] == JSONRPC_METHOD_NOT_FOUND
    assert len(seen) == 1 and seen[0]["method"] == "eth_blockNumber"

    # OPTIONS preflight for cross-origin application/json POSTs.
    s = socket.create_connection(("127.0.0.1", filt_port), timeout=5)
    s.sendall(
        b"OPTIONS / HTTP/1.1\r\nHost: 127.0.0.1\r\n"
        b"Origin: https://example.com\r\n"
        b"Access-Control-Request-Method: POST\r\n"
        b"Access-Control-Request-Headers: content-type\r\n"
        b"\r\n"
    )
    opt_data = b""
    while b"\r\n\r\n" not in opt_data:
        chunk = s.recv(4096)
        if not chunk:
            break
        opt_data += chunk
    s.close()
    opt_hdr = opt_data.split(b"\r\n\r\n", 1)[0]
    assert b"204" in opt_hdr.split(b"\r\n", 1)[0]
    assert b"Access-Control-Allow-Origin: *" in opt_hdr
    assert b"Access-Control-Allow-Methods:" in opt_hdr
    assert b"POST" in opt_hdr
    assert b"Access-Control-Allow-Headers:" in opt_hdr

    # Keep-alive desync: oversize Content-Length 400 must close; a pipelined
    # second POST on the same socket must not be handled as another request.
    seen.clear()
    second = b'{"jsonrpc":"2.0","id":1,"method":"eth_blockNumber","params":[]}'
    smuggle = socket.create_connection(("127.0.0.1", filt_port), timeout=5)
    smuggle.sendall(
        b"POST / HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Type: application/json\r\n"
        + f"Content-Length: {MAX_BODY_BYTES + 1}\r\n\r\n".encode()
        + b"POST / HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Type: application/json\r\n"
        + f"Content-Length: {len(second)}\r\n\r\n".encode()
        + second
    )
    smuggled = b""
    while True:
        chunk = smuggle.recv(4096)
        if not chunk:
            break
        smuggled += chunk
    smuggle.close()
    assert smuggled.count(b"HTTP/1.1 ") == 1, smuggled[:200]
    assert b"400" in smuggled.split(b"\r\n", 1)[0]
    assert b"Connection: close" in smuggled
    assert seen == []  # second POST must not reach upstream

    filt.shutdown()
    up.shutdown()
    print("rpc-method-filter self-test ok", flush=True)


def main() -> int:
    global STATE
    if len(sys.argv) > 1 and sys.argv[1] == "--self-test":
        self_test()
        return 0

    listen = _env("L2_RPC_FILTER_LISTEN", "0.0.0.0:10000")
    if ":" not in listen:
        raise SystemExit(f"ERROR: L2_RPC_FILTER_LISTEN must be host:port (got {listen!r})")
    host, port_s = listen.rsplit(":", 1)
    host = require_listen_host(host)
    try:
        port = int(port_s)
    except ValueError as exc:
        raise SystemExit(f"ERROR: bad L2_RPC_FILTER_LISTEN port in {listen!r}") from exc
    if port < 1 or port > 65535:
        raise SystemExit(f"ERROR: L2_RPC_FILTER_LISTEN port out of range: {port}")

    STATE = FilterState()
    print(
        f"rpc-method-filter: listening on http://{host}:{port} "
        f"upstream={STATE.upstream} remote={STATE.remote} "
        f"allowlist={len(ALLOWED_METHODS)} methods "
        f"max_inflight={STATE.gate.limit if STATE.gate else 'uncapped'}",
        flush=True,
    )
    server = ThreadingHTTPServer((host, port), Handler)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
