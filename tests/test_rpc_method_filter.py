#!/usr/bin/env python3
"""Tests for the vendored public-read RPC method filter (MR-2)."""

import json
import subprocess
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
FILTER = ROOT / "rpc-method-filter.py"


class RpcMethodFilterTests(unittest.TestCase):
    def test_allowlist_is_byte_identical_to_task7_pin(self):
        """Public read allowlist is the Task 7 pin minus write and filter methods."""
        import importlib.util

        spec = importlib.util.spec_from_file_location("rpc_method_filter", FILTER)
        mod = importlib.util.module_from_spec(spec)
        assert spec.loader is not None
        spec.loader.exec_module(mod)
        # Frozen 2026-09-08 (Task 7 Phase A), then filter methods dropped so
        # unauthenticated batches cannot allocate EL filter state. Clients
        # use eth_getLogs. Update only with an explicit allowlist decision.
        self.assertEqual(
            frozenset(
                {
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
                    "eth_syncing",
                    "net_listening",
                    "net_peerCount",
                    "net_version",
                    "web3_clientVersion",
                    "web3_sha3",
                }
            ),
            mod.ALLOWED_METHODS,
        )
        self.assertNotIn("eth_sendRawTransaction", mod.ALLOWED_METHODS)
        self.assertNotIn("admin_nodeInfo", mod.ALLOWED_METHODS)
        self.assertNotIn("debug_traceTransaction", mod.ALLOWED_METHODS)
        for method in (
            "eth_newFilter",
            "eth_newBlockFilter",
            "eth_getFilterChanges",
            "eth_getFilterLogs",
            "eth_uninstallFilter",
        ):
            self.assertNotIn(method, mod.ALLOWED_METHODS)
            self.assertIn(method, mod._T5_D1_ALLOWED_METHODS)

    def test_self_test_ok(self):
        result = subprocess.run(
            ["python3", str(FILTER), "--self-test"],
            text=True,
            capture_output=True,
            timeout=30,
        )
        self.assertEqual(0, result.returncode, result.stderr + result.stdout)
        self.assertIn("rpc-method-filter self-test ok", result.stdout)

    def test_send_raw_transaction_rejected_in_allowlist(self):
        # Import as a module without starting the server.
        import importlib.util

        spec = importlib.util.spec_from_file_location("rpc_method_filter", FILTER)
        mod = importlib.util.module_from_spec(spec)
        assert spec.loader is not None
        spec.loader.exec_module(mod)
        self.assertIn("eth_sendRawTransaction", mod._T5_D1_ALLOWED_METHODS)
        self.assertNotIn("eth_sendRawTransaction", mod.ALLOWED_METHODS)
        self.assertFalse(mod.is_method_allowed("eth_sendRawTransaction"))
        self.assertFalse(mod.is_method_allowed("eth_newFilter"))
        self.assertTrue(mod.is_method_allowed("eth_getLogs"))
        self.assertFalse(mod.is_method_allowed("eth_newPendingTransactionFilter"))

    def test_mixed_batch_isolates_disallowed(self):
        import importlib.util

        spec = importlib.util.spec_from_file_location("rpc_method_filter", FILTER)
        mod = importlib.util.module_from_spec(spec)
        assert spec.loader is not None
        spec.loader.exec_module(mod)
        kind, _items, rejects = mod.classify_body(
            [
                {"jsonrpc": "2.0", "id": 1, "method": "eth_blockNumber", "params": []},
                {
                    "jsonrpc": "2.0",
                    "id": 2,
                    "method": "eth_sendRawTransaction",
                    "params": ["0x00"],
                },
            ]
        )
        self.assertEqual("batch", kind)
        self.assertIsNone(rejects[0])
        self.assertIsNotNone(rejects[1])
        self.assertEqual(mod.JSONRPC_METHOD_NOT_FOUND, rejects[1]["error"]["code"])
        self.assertIn("eth_sendRawTransaction", rejects[1]["error"]["message"])

    def test_chunked_body_unit(self):
        import importlib.util
        import io

        spec = importlib.util.spec_from_file_location("rpc_method_filter", FILTER)
        mod = importlib.util.module_from_spec(spec)
        assert spec.loader is not None
        spec.loader.exec_module(mod)
        raw = b'{"jsonrpc":"2.0","id":1,"method":"eth_blockNumber","params":[]}'
        chunked = f"{len(raw):x}\r\n".encode() + raw + b"\r\n0\r\n\r\n"
        self.assertEqual(raw, mod.read_chunked_body(io.BytesIO(chunked)))

    def test_disallowed_notification_omits_response(self):
        import importlib.util

        spec = importlib.util.spec_from_file_location("rpc_method_filter", FILTER)
        mod = importlib.util.module_from_spec(spec)
        assert spec.loader is not None
        spec.loader.exec_module(mod)
        self.assertTrue(
            mod.is_jsonrpc_notification(
                {"jsonrpc": "2.0", "method": "admin_peers", "params": []}
            )
        )
        self.assertFalse(
            mod.is_jsonrpc_notification(
                {"jsonrpc": "2.0", "id": None, "method": "admin_peers", "params": []}
            )
        )
        self.assertIs(
            mod.filter_single(
                {"jsonrpc": "2.0", "method": "eth_sendRawTransaction", "params": ["0x"]}
            ),
            mod.OMIT_RESPONSE,
        )
        status, payload, _ctype = mod.handle_jsonrpc_body(
            b'{"jsonrpc":"2.0","method":"eth_sendRawTransaction","params":["0x"]}',
            "application/json",
        )
        self.assertEqual(200, status)
        self.assertEqual(b"", payload)

    def test_mixed_batch_omits_notification_error(self):
        import importlib.util

        spec = importlib.util.spec_from_file_location("rpc_method_filter", FILTER)
        mod = importlib.util.module_from_spec(spec)
        assert spec.loader is not None
        spec.loader.exec_module(mod)
        kind, _items, rejects = mod.classify_body(
            [
                {"jsonrpc": "2.0", "method": "admin_peers", "params": []},
                {
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "eth_sendRawTransaction",
                    "params": ["0x00"],
                },
            ]
        )
        self.assertEqual("batch", kind)
        self.assertIs(rejects[0], mod.OMIT_RESPONSE)
        self.assertIsInstance(rejects[1], dict)
        self.assertIn("eth_sendRawTransaction", rejects[1]["error"]["message"])

    def test_oversize_content_length_does_not_smuggle(self):
        """Pipelined second JSON-RPC after oversize CL must not be a second request."""
        import importlib.util
        import json
        import os
        import socket
        import threading
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

        spec = importlib.util.spec_from_file_location("rpc_method_filter", FILTER)
        mod = importlib.util.module_from_spec(spec)
        assert spec.loader is not None
        spec.loader.exec_module(mod)

        seen: list = []

        class Upstream(BaseHTTPRequestHandler):
            server_version = "test-upstream/1"
            sys_version = ""

            def log_message(self, *_args) -> None:
                return

            def do_POST(self) -> None:
                n = int(self.headers.get("Content-Length", "0"))
                body = self.rfile.read(n)
                seen.append(json.loads(body.decode()))
                payload = b'{"jsonrpc":"2.0","id":1,"result":"0x1"}'
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

        up = ThreadingHTTPServer(("127.0.0.1", 0), Upstream)
        threading.Thread(target=up.serve_forever, daemon=True).start()
        os.environ["L2_RPC_FILTER_UPSTREAM"] = f"http://127.0.0.1:{up.server_address[1]}"
        mod.STATE = mod.FilterState()
        filt = ThreadingHTTPServer(("127.0.0.1", 0), mod.Handler)
        threading.Thread(target=filt.serve_forever, daemon=True).start()
        try:
            second = b'{"jsonrpc":"2.0","id":1,"method":"eth_blockNumber","params":[]}'
            sock = socket.create_connection(("127.0.0.1", filt.server_address[1]), timeout=5)
            sock.sendall(
                b"POST / HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Type: application/json\r\n"
                + f"Content-Length: {mod.MAX_BODY_BYTES + 1}\r\n\r\n".encode()
                + b"POST / HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Type: application/json\r\n"
                + f"Content-Length: {len(second)}\r\n\r\n".encode()
                + second
            )
            data = b""
            while True:
                chunk = sock.recv(4096)
                if not chunk:
                    break
                data += chunk
            sock.close()
            self.assertEqual(1, data.count(b"HTTP/1.1 "), data[:300])
            self.assertIn(b"400", data.split(b"\r\n", 1)[0])
            self.assertIn(b"Connection: close", data)
            self.assertEqual([], seen)
        finally:
            filt.shutdown()
            filt.server_close()
            up.shutdown()
            up.server_close()

    def test_long_chunk_size_line_without_newline_is_capped(self):
        import importlib.util
        import io

        spec = importlib.util.spec_from_file_location("rpc_method_filter", FILTER)
        mod = importlib.util.module_from_spec(spec)
        assert spec.loader is not None
        spec.loader.exec_module(mod)
        buf = io.BytesIO(b"a" * (mod.MAX_LINE_BYTES + 4096))
        with self.assertRaises(ValueError) as ctx:
            mod.read_chunked_body(buf)
        self.assertIn("header line exceeds", str(ctx.exception))
        self.assertLessEqual(buf.tell(), mod.MAX_LINE_BYTES + 1)

    def test_trailer_flood_is_capped(self):
        import importlib.util
        import io

        spec = importlib.util.spec_from_file_location("rpc_method_filter", FILTER)
        mod = importlib.util.module_from_spec(spec)
        assert spec.loader is not None
        spec.loader.exec_module(mod)
        flood = b"0\r\n" + b"x:1\r\n" * (mod.MAX_TRAILER_LINES + 8) + b"\r\n"
        with self.assertRaises(ValueError) as ctx:
            mod.read_chunked_body(io.BytesIO(flood))
        self.assertIn("trailer", str(ctx.exception).lower())

    def test_head_health_returns_200_without_body(self):
        import importlib.util
        import os
        import socket
        import threading
        from http.server import ThreadingHTTPServer

        spec = importlib.util.spec_from_file_location("rpc_method_filter", FILTER)
        mod = importlib.util.module_from_spec(spec)
        assert spec.loader is not None
        spec.loader.exec_module(mod)

        saved = os.environ.get("L2_RPC_FILTER_UPSTREAM")
        os.environ["L2_RPC_FILTER_UPSTREAM"] = "http://127.0.0.1:9"
        mod.STATE = mod.FilterState()
        filt = ThreadingHTTPServer(("127.0.0.1", 0), mod.Handler)
        threading.Thread(target=filt.serve_forever, daemon=True).start()
        try:
            sock = socket.create_connection(("127.0.0.1", filt.server_address[1]), timeout=5)
            sock.sendall(b"HEAD / HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n")
            data = b""
            while b"\r\n\r\n" not in data:
                chunk = sock.recv(4096)
                if not chunk:
                    break
                data += chunk
            sock.close()
            self.assertIn(b"200", data.split(b"\r\n", 1)[0])
            header, _, rest = data.partition(b"\r\n\r\n")
            self.assertEqual(b"", rest)
            self.assertIn(b"Content-Length:", header)
        finally:
            filt.shutdown()
            filt.server_close()
            if saved is None:
                os.environ.pop("L2_RPC_FILTER_UPSTREAM", None)
            else:
                os.environ["L2_RPC_FILTER_UPSTREAM"] = saved

    def test_remote_upstream_requires_access_env(self):
        import importlib.util
        import os

        spec = importlib.util.spec_from_file_location("rpc_method_filter", FILTER)
        mod = importlib.util.module_from_spec(spec)
        assert spec.loader is not None
        spec.loader.exec_module(mod)

        saved = {
            k: os.environ.get(k)
            for k in (
                "L2_RPC_FILTER_UPSTREAM",
                "L2_RPC_FILTER_REMOTE_UPSTREAM_HOSTS",
                "CF_ACCESS_CLIENT_ID",
                "CF_ACCESS_CLIENT_SECRET",
            )
        }
        try:
            os.environ["L2_RPC_FILTER_UPSTREAM"] = "https://fortel2-write.ente.ltd"
            os.environ["L2_RPC_FILTER_REMOTE_UPSTREAM_HOSTS"] = "fortel2-write.ente.ltd"
            os.environ.pop("CF_ACCESS_CLIENT_ID", None)
            os.environ.pop("CF_ACCESS_CLIENT_SECRET", None)
            with self.assertRaises(SystemExit) as ctx:
                mod.FilterState()
            self.assertIn("CF_ACCESS", str(ctx.exception))

            os.environ["CF_ACCESS_CLIENT_ID"] = "id"
            os.environ["CF_ACCESS_CLIENT_SECRET"] = "secret"
            state = mod.FilterState()
            self.assertTrue(state.remote)
            self.assertEqual(state.access_id, "id")
        finally:
            for key, value in saved.items():
                if value is None:
                    os.environ.pop(key, None)
                else:
                    os.environ[key] = value

    def test_loopback_upstream_ignores_access_env(self):
        import importlib.util
        import os

        spec = importlib.util.spec_from_file_location("rpc_method_filter", FILTER)
        mod = importlib.util.module_from_spec(spec)
        assert spec.loader is not None
        spec.loader.exec_module(mod)

        saved = {
            k: os.environ.get(k)
            for k in (
                "L2_RPC_FILTER_UPSTREAM",
                "L2_RPC_FILTER_REMOTE_UPSTREAM_HOSTS",
                "CF_ACCESS_CLIENT_ID",
                "CF_ACCESS_CLIENT_SECRET",
            )
        }
        try:
            os.environ["L2_RPC_FILTER_UPSTREAM"] = "http://127.0.0.1:8546"
            os.environ.pop("L2_RPC_FILTER_REMOTE_UPSTREAM_HOSTS", None)
            os.environ["CF_ACCESS_CLIENT_ID"] = "id"
            os.environ["CF_ACCESS_CLIENT_SECRET"] = "secret"
            state = mod.FilterState()
            self.assertFalse(state.remote)
        finally:
            for key, value in saved.items():
                if value is None:
                    os.environ.pop(key, None)
                else:
                    os.environ[key] = value


class Fortel2VersionsForwardTests(unittest.TestCase):
    """fortel2_versions follows the upstream mode, not ALLOWED_METHODS."""

    _ENV_KEYS = (
        "L2_RPC_FILTER_UPSTREAM",
        "L2_RPC_FILTER_REMOTE_UPSTREAM_HOSTS",
        "CF_ACCESS_CLIENT_ID",
        "CF_ACCESS_CLIENT_SECRET",
    )

    def _load(self):
        import importlib.util

        spec = importlib.util.spec_from_file_location(
            "rpc_method_filter_ver2", FILTER
        )
        mod = importlib.util.module_from_spec(spec)
        assert spec.loader is not None
        spec.loader.exec_module(mod)
        return mod

    def _armed(self, mod, remote: bool):
        """Set upstream mode and count urlopen calls, then put both back.

        ``mod.urllib.request`` is the process-wide stdlib module. A bare
        assignment would leak the fake into later tests (gateway ``_http``).
        """
        import os
        from contextlib import contextmanager
        from unittest.mock import patch

        @contextmanager
        def _ctx():
            saved = {key: os.environ.get(key) for key in self._ENV_KEYS}
            try:
                if remote:
                    os.environ["L2_RPC_FILTER_UPSTREAM"] = "https://fortel2-write.ente.ltd"
                    os.environ["L2_RPC_FILTER_REMOTE_UPSTREAM_HOSTS"] = (
                        "fortel2-write.ente.ltd"
                    )
                    os.environ["CF_ACCESS_CLIENT_ID"] = "testid"
                    os.environ["CF_ACCESS_CLIENT_SECRET"] = "testsecret"
                else:
                    os.environ["L2_RPC_FILTER_UPSTREAM"] = "http://127.0.0.1:8546"
                    os.environ.pop("L2_RPC_FILTER_REMOTE_UPSTREAM_HOSTS", None)
                    os.environ.pop("CF_ACCESS_CLIENT_ID", None)
                    os.environ.pop("CF_ACCESS_CLIENT_SECRET", None)
                mod.STATE = mod.FilterState()
                calls: list = []

                def fake_urlopen(req, timeout=60):
                    calls.append(req)
                    parsed = json.loads(req.data.decode())
                    if isinstance(parsed, list):
                        out = [
                            {
                                "jsonrpc": "2.0",
                                "id": item.get("id"),
                                "result": {"method": item.get("method")},
                            }
                            for item in parsed
                        ]
                    else:
                        out = {
                            "jsonrpc": "2.0",
                            "id": parsed.get("id"),
                            "result": {"method": parsed.get("method")},
                        }
                    payload = json.dumps(out).encode()

                    class _Resp:
                        status = 200
                        headers = {"Content-Type": "application/json"}

                        def __init__(self):
                            self._buf = payload
                            self._off = 0

                        def read(self, n=-1):
                            if n is None or n < 0:
                                data = self._buf[self._off :]
                                self._off = len(self._buf)
                                return data
                            data = self._buf[self._off : self._off + n]
                            self._off += len(data)
                            return data

                        def __enter__(self):
                            return self

                        def __exit__(self, *_exc):
                            return False

                    return _Resp()

                with patch.object(mod.urllib.request, "urlopen", fake_urlopen):
                    try:
                        yield calls
                    finally:
                        mod.STATE = None
            finally:
                for key, value in saved.items():
                    if value is None:
                        os.environ.pop(key, None)
                    else:
                        os.environ[key] = value

        return _ctx()

    def _post(self, mod, body):
        raw = body if isinstance(body, bytes) else json.dumps(body).encode()
        status, payload, _ctype = mod.handle_jsonrpc_body(raw, "application/json")
        parsed = json.loads(payload.decode()) if payload else None
        return status, parsed

    def test_fortel2_versions_set_is_not_in_the_allowlist(self):
        mod = self._load()
        self.assertEqual(frozenset({"fortel2_versions"}), mod.SEQUENCER_HOST_VERSION_METHODS)
        self.assertNotIn("fortel2_versions", mod.ALLOWED_METHODS)
        self.assertNotIn("fortel2_versions", mod._T5_D1_ALLOWED_METHODS)
        self.assertTrue(mod.SEQUENCER_HOST_VERSION_METHODS.isdisjoint(mod.ALLOWED_METHODS))
        self.assertFalse(mod.is_method_allowed("fortel2_versions"))
        self.assertFalse(mod.is_method_forwarded("fortel2_versions"))

    def test_remote_upstream_forwards_fortel2_versions_alone_and_in_a_batch(self):
        import urllib.request

        mod = self._load()
        original_urlopen = urllib.request.urlopen
        with self._armed(mod, remote=True) as calls:
            self.assertIsNot(urllib.request.urlopen, original_urlopen)
            self.assertTrue(mod.STATE.remote)
            status, parsed = self._post(
                mod,
                {
                    "jsonrpc": "2.0",
                    "id": 3,
                    "method": "fortel2_versions",
                    "params": [],
                },
            )
            self.assertEqual(200, status)
            self.assertEqual(1, len(calls))
            forwarded = json.loads(calls[0].data.decode())
            self.assertEqual("fortel2_versions", forwarded["method"])
            self.assertEqual(3, forwarded["id"])
            self.assertEqual("https://fortel2-write.ente.ltd", calls[0].full_url)
            self.assertEqual("POST", calls[0].get_method())
            self.assertEqual(3, parsed["id"])
            self.assertEqual("fortel2_versions", parsed["result"]["method"])

            calls.clear()
            batch = [
                {
                    "jsonrpc": "2.0",
                    "id": 4,
                    "method": "fortel2_versions",
                    "params": [],
                },
                {
                    "jsonrpc": "2.0",
                    "id": 5,
                    "method": "eth_blockNumber",
                    "params": [],
                },
            ]
            status, parsed = self._post(mod, batch)
            self.assertEqual(200, status)
            self.assertEqual(1, len(calls))
            forwarded_batch = json.loads(calls[0].data.decode())
            self.assertEqual(
                ["fortel2_versions", "eth_blockNumber"],
                [item["method"] for item in forwarded_batch],
            )
            self.assertEqual([4, 5], [item["id"] for item in parsed])
            self.assertEqual(
                ["fortel2_versions", "eth_blockNumber"],
                [item["result"]["method"] for item in parsed],
            )
        self.assertIs(urllib.request.urlopen, original_urlopen)

    def test_loopback_upstream_rejects_fortel2_versions(self):
        mod = self._load()
        with self._armed(mod, remote=False) as calls:
            self.assertFalse(mod.STATE.remote)
            status, parsed = self._post(
                mod,
                {
                    "jsonrpc": "2.0",
                    "id": 6,
                    "method": "fortel2_versions",
                    "params": [],
                },
            )
            self.assertEqual(200, status)
            self.assertEqual([], calls)
            self.assertEqual(mod.JSONRPC_METHOD_NOT_FOUND, parsed["error"]["code"])
            self.assertEqual(
                "method not allowed: fortel2_versions",
                parsed["error"]["message"],
            )

            calls.clear()
            status, parsed = self._post(
                mod,
                [
                    {
                        "jsonrpc": "2.0",
                        "id": 7,
                        "method": "eth_blockNumber",
                        "params": [],
                    },
                    {
                        "jsonrpc": "2.0",
                        "id": 8,
                        "method": "fortel2_versions",
                        "params": [],
                    },
                ],
            )
            self.assertEqual(200, status)
            self.assertEqual(1, len(calls))
            self.assertEqual(
                "eth_blockNumber",
                json.loads(calls[0].data.decode())["method"],
            )
            self.assertEqual("eth_blockNumber", parsed[0]["result"]["method"])
            self.assertEqual(mod.JSONRPC_METHOD_NOT_FOUND, parsed[1]["error"]["code"])
            self.assertEqual(
                "method not allowed: fortel2_versions",
                parsed[1]["error"]["message"],
            )

    def test_version_variants_and_send_raw_rejected_on_both_doors(self):
        methods = (
            "fortel2_versions_extra",
            "Fortel2_versions",
            "fortel2_versions ",
            "eth_sendRawTransaction",
        )
        for remote in (False, True):
            mod = self._load()
            with self._armed(mod, remote=remote) as calls:
                for method in methods:
                    calls.clear()
                    status, parsed = self._post(
                        mod,
                        {
                            "jsonrpc": "2.0",
                            "id": 9,
                            "method": method,
                            "params": [],
                        },
                    )
                    self.assertEqual(200, status, method)
                    self.assertEqual([], calls, method)
                    self.assertEqual(
                        mod.JSONRPC_METHOD_NOT_FOUND,
                        parsed["error"]["code"],
                        method,
                    )
                    self.assertEqual(
                        f"method not allowed: {method}",
                        parsed["error"]["message"],
                        method,
                    )
                    self.assertNotIn(method, mod.SEQUENCER_HOST_VERSION_METHODS)
                    self.assertNotIn(method, mod.ALLOWED_METHODS)


class UpstreamResponseCapTests(unittest.TestCase):
    """Unbounded upstream reads must not buffer a multi-megabyte body."""

    def _load(self):
        import importlib.util

        spec = importlib.util.spec_from_file_location(
            "rpc_method_filter_cap", FILTER
        )
        mod = importlib.util.module_from_spec(spec)
        assert spec.loader is not None
        spec.loader.exec_module(mod)
        return mod

    def _serve(self, handler_cls):
        import threading
        from http.server import ThreadingHTTPServer

        server = ThreadingHTTPServer(("127.0.0.1", 0), handler_cls)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        return server

    def test_read_upstream_bounded_stops_after_budget(self):
        import io

        mod = self._load()
        oversize = b"x" * (mod.MAX_RESPONSE_BYTES + 50)
        buf = io.BytesIO(oversize)
        with self.assertRaises(mod.UpstreamBodyTooLarge):
            mod.read_upstream_bounded(buf, mod.MAX_RESPONSE_BYTES)
        # Must not drain the remainder after the budget is exceeded.
        self.assertLessEqual(buf.tell(), mod.MAX_RESPONSE_BYTES + mod.UPSTREAM_READ_CHUNK)

    def test_declared_content_length_over_cap_does_not_read_body(self):
        mod = self._load()

        class _Resp:
            headers = {"Content-Length": str(mod.MAX_RESPONSE_BYTES + 1)}

            def read(self, _n=-1):
                raise AssertionError("oversize Content-Length must not read the body")

        with self.assertRaises(mod.UpstreamBodyTooLarge):
            mod.read_upstream_bounded(_Resp(), mod.MAX_RESPONSE_BYTES)

    def test_oversize_upstream_success_is_not_returned_as_jsonrpc_success(self):
        import os
        from http.server import BaseHTTPRequestHandler

        mod = self._load()
        huge = b'{"jsonrpc":"2.0","id":1,"result":"' + (
            b"a" * (mod.MAX_RESPONSE_BYTES + 8)
        ) + b'"}'

        class Upstream(BaseHTTPRequestHandler):
            def log_message(self, *_args) -> None:
                return

            def do_POST(self) -> None:
                n = int(self.headers.get("Content-Length", "0"))
                self.rfile.read(n)
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(huge)))
                self.end_headers()
                try:
                    self.wfile.write(huge)
                except (BrokenPipeError, ConnectionResetError):
                    return

        up = self._serve(Upstream)
        saved = os.environ.get("L2_RPC_FILTER_UPSTREAM")
        try:
            os.environ["L2_RPC_FILTER_UPSTREAM"] = (
                f"http://127.0.0.1:{up.server_address[1]}"
            )
            mod.STATE = mod.FilterState()
            status, payload, _ctype = mod.handle_jsonrpc_body(
                b'{"jsonrpc":"2.0","id":11,"method":"eth_blockNumber","params":[]}',
                "application/json",
            )
            self.assertEqual(502, status)
            parsed = json.loads(payload)
            self.assertEqual(11, parsed["id"])
            self.assertEqual(mod.JSONRPC_SERVER_ERROR, parsed["error"]["code"])
            self.assertIn("exceeds max", parsed["error"]["message"])
            self.assertNotIn(b'"result"', payload)
            self.assertLess(len(payload), 1024)
        finally:
            up.shutdown()
            up.server_close()
            mod.STATE = None
            if saved is None:
                os.environ.pop("L2_RPC_FILTER_UPSTREAM", None)
            else:
                os.environ["L2_RPC_FILTER_UPSTREAM"] = saved

    def test_oversize_chunked_upstream_without_content_length_is_capped(self):
        import os
        from http.server import BaseHTTPRequestHandler

        mod = self._load()
        huge = b"z" * (mod.MAX_RESPONSE_BYTES + 64)

        class Upstream(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *_args) -> None:
                return

            def do_POST(self) -> None:
                n = int(self.headers.get("Content-Length", "0"))
                self.rfile.read(n)
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Transfer-Encoding", "chunked")
                self.end_headers()
                # One large chunk so the filter must stop mid-stream.
                try:
                    self.wfile.write(
                        f"{len(huge):x}\r\n".encode() + huge + b"\r\n0\r\n\r\n"
                    )
                except (BrokenPipeError, ConnectionResetError):
                    return

        up = self._serve(Upstream)
        saved = os.environ.get("L2_RPC_FILTER_UPSTREAM")
        try:
            os.environ["L2_RPC_FILTER_UPSTREAM"] = (
                f"http://127.0.0.1:{up.server_address[1]}"
            )
            mod.STATE = mod.FilterState()
            status, payload, _ctype = mod.handle_jsonrpc_body(
                b'{"jsonrpc":"2.0","id":13,"method":"eth_getLogs","params":[{}]}',
                "application/json",
            )
            self.assertEqual(502, status)
            parsed = json.loads(payload)
            self.assertEqual(13, parsed["id"])
            self.assertIn("exceeds max", parsed["error"]["message"])
            self.assertLess(len(payload), 1024)
        finally:
            up.shutdown()
            up.server_close()
            mod.STATE = None
            if saved is None:
                os.environ.pop("L2_RPC_FILTER_UPSTREAM", None)
            else:
                os.environ["L2_RPC_FILTER_UPSTREAM"] = saved

    def test_oversize_upstream_http_error_is_not_returned_as_success(self):
        import os
        from http.server import BaseHTTPRequestHandler

        mod = self._load()
        huge = b"e" * (mod.MAX_RESPONSE_BYTES + 32)

        class Upstream(BaseHTTPRequestHandler):
            def log_message(self, *_args) -> None:
                return

            def do_POST(self) -> None:
                n = int(self.headers.get("Content-Length", "0"))
                self.rfile.read(n)
                self.send_response(503)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(huge)))
                self.end_headers()
                try:
                    self.wfile.write(huge)
                except (BrokenPipeError, ConnectionResetError):
                    return

        up = self._serve(Upstream)
        saved = os.environ.get("L2_RPC_FILTER_UPSTREAM")
        try:
            os.environ["L2_RPC_FILTER_UPSTREAM"] = (
                f"http://127.0.0.1:{up.server_address[1]}"
            )
            mod.STATE = mod.FilterState()
            status, payload, _ctype = mod.handle_jsonrpc_body(
                b'{"jsonrpc":"2.0","id":12,"method":"eth_chainId","params":[]}',
                "application/json",
            )
            self.assertEqual(502, status)
            parsed = json.loads(payload)
            self.assertEqual(12, parsed["id"])
            self.assertEqual(mod.JSONRPC_SERVER_ERROR, parsed["error"]["code"])
            self.assertNotEqual(huge[:32], payload[:32])
        finally:
            up.shutdown()
            up.server_close()
            mod.STATE = None
            if saved is None:
                os.environ.pop("L2_RPC_FILTER_UPSTREAM", None)
            else:
                os.environ["L2_RPC_FILTER_UPSTREAM"] = saved

    def test_filter_batch_and_allowed_notification_never_reach_upstream(self):
        import os
        from http.server import BaseHTTPRequestHandler

        mod = self._load()
        seen: list = []

        class Upstream(BaseHTTPRequestHandler):
            def log_message(self, *_args) -> None:
                return

            def do_POST(self) -> None:
                n = int(self.headers.get("Content-Length", "0"))
                body = self.rfile.read(n)
                seen.append(json.loads(body.decode()))
                payload = b'{"jsonrpc":"2.0","id":1,"result":"0x1"}'
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

        up = self._serve(Upstream)
        saved = os.environ.get("L2_RPC_FILTER_UPSTREAM")
        try:
            os.environ["L2_RPC_FILTER_UPSTREAM"] = (
                f"http://127.0.0.1:{up.server_address[1]}"
            )
            mod.STATE = mod.FilterState()
            batch = [
                {
                    "jsonrpc": "2.0",
                    "id": i,
                    "method": "eth_newFilter",
                    "params": [{"fromBlock": "0x0", "toBlock": "latest"}],
                }
                for i in range(8)
            ]
            status, payload, _ctype = mod.handle_jsonrpc_body(
                json.dumps(batch).encode(),
                "application/json",
            )
            self.assertEqual(200, status)
            parsed = json.loads(payload)
            self.assertEqual(8, len(parsed))
            self.assertTrue(
                all(
                    item["error"]["code"] == mod.JSONRPC_METHOD_NOT_FOUND
                    for item in parsed
                )
            )
            self.assertEqual([], seen)

            status, payload, _ctype = mod.handle_jsonrpc_body(
                b'{"jsonrpc":"2.0","method":"eth_getLogs","params":[{}]}',
                "application/json",
            )
            self.assertEqual(200, status)
            self.assertEqual(b"", payload)
            self.assertEqual([], seen)
        finally:
            up.shutdown()
            up.server_close()
            mod.STATE = None
            if saved is None:
                os.environ.pop("L2_RPC_FILTER_UPSTREAM", None)
            else:
                os.environ["L2_RPC_FILTER_UPSTREAM"] = saved

    def test_short_content_length_is_not_returned_as_jsonrpc_success(self):
        """Premature EOF before Content-Length must fail closed, not HTTP 200."""
        import os
        import socket
        import threading

        mod = self._load()
        full = b'{"jsonrpc":"2.0","id":1,"result":"0x354"}'
        partial = full[:20]

        srv = socket.socket()
        srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        srv.bind(("127.0.0.1", 0))
        srv.listen(1)
        port = srv.getsockname()[1]

        def serve() -> None:
            conn, _addr = srv.accept()
            data = b""
            while b"\r\n\r\n" not in data:
                chunk = conn.recv(4096)
                if not chunk:
                    break
                data += chunk
            conn.sendall(
                b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\n"
                + f"Content-Length: {len(full)}\r\nConnection: close\r\n\r\n".encode()
                + partial
            )
            conn.shutdown(socket.SHUT_WR)
            conn.close()
            srv.close()

        threading.Thread(target=serve, daemon=True).start()
        saved = os.environ.get("L2_RPC_FILTER_UPSTREAM")
        try:
            os.environ["L2_RPC_FILTER_UPSTREAM"] = f"http://127.0.0.1:{port}"
            mod.STATE = mod.FilterState()
            status, payload, _ctype = mod.handle_jsonrpc_body(
                b'{"jsonrpc":"2.0","id":1,"method":"eth_chainId","params":[]}',
                "application/json",
            )
            self.assertEqual(502, status)
            parsed = json.loads(payload)
            self.assertEqual(1, parsed["id"])
            self.assertEqual(mod.JSONRPC_SERVER_ERROR, parsed["error"]["code"])
            self.assertEqual("upstream response truncated", parsed["error"]["message"])
            self.assertNotEqual(partial, payload)
            self.assertNotIn(b'"result"', payload)
        finally:
            mod.STATE = None
            if saved is None:
                os.environ.pop("L2_RPC_FILTER_UPSTREAM", None)
            else:
                os.environ["L2_RPC_FILTER_UPSTREAM"] = saved

    def test_read_upstream_bounded_rejects_short_declared_length(self):
        mod = self._load()

        class _Resp:
            headers = {"Content-Length": "41"}

            def __init__(self) -> None:
                self._buf = b'{"jsonrpc":"2.0","id"'
                self._off = 0

            def read(self, n=-1):
                if self._off >= len(self._buf):
                    return b""
                if n is None or n < 0:
                    data = self._buf[self._off :]
                    self._off = len(self._buf)
                    return data
                data = self._buf[self._off : self._off + n]
                self._off += len(data)
                return data

        with self.assertRaises(mod.UpstreamBodyTruncated):
            mod.read_upstream_bounded(_Resp(), mod.MAX_RESPONSE_BYTES)


class _FakeUpstream:
    """Fake origin/EL that records what reached it and how much overlapped.

    ``respond(handler, parsed)`` may block or write its own reply; returning
    True means it already replied.
    """

    def __init__(self, respond=None) -> None:
        import threading
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

        self.lock = threading.Lock()
        self.seen: list = []
        self.headers: list = []
        self.active = 0
        self.peak = 0
        outer = self

        class Upstream(BaseHTTPRequestHandler):
            def log_message(self, *_args) -> None:
                return

            def do_GET(self) -> None:
                # urllib can turn a redirected POST into a GET.
                with outer.lock:
                    outer.seen.append(self.path)
                    outer.headers.append(dict(self.headers.items()))
                outer.send(self, 200, b'{"unexpected":"GET"}')

            def do_POST(self) -> None:
                n = int(self.headers.get("Content-Length", "0"))
                parsed = json.loads(self.rfile.read(n).decode())
                with outer.lock:
                    outer.seen.append(parsed)
                    outer.headers.append(dict(self.headers.items()))
                    outer.active += 1
                    outer.peak = max(outer.peak, outer.active)
                try:
                    done = respond(self, parsed) if respond else False
                finally:
                    # Before the reply: the filter may send its next forward
                    # as soon as it has the bytes.
                    with outer.lock:
                        outer.active -= 1
                if done:
                    return
                try:
                    outer.reply(self, parsed)
                except (BrokenPipeError, ConnectionResetError):
                    return

        class Server(ThreadingHTTPServer):
            request_queue_size = 256

        self.server = Server(("127.0.0.1", 0), Upstream)
        threading.Thread(
            target=self.server.serve_forever, args=(0.01,), daemon=True
        ).start()
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"

    @staticmethod
    def result(item: dict) -> dict:
        return {"jsonrpc": "2.0", "id": item["id"], "result": f"r{item['id']}"}

    def reply(self, handler, parsed) -> None:
        if isinstance(parsed, list):
            out: object = [self.result(item) for item in parsed]
        else:
            out = self.result(parsed)
        self.send(handler, 200, json.dumps(out).encode())

    @staticmethod
    def send(handler, status: int, payload: bytes) -> None:
        handler.send_response(status)
        handler.send_header("Content-Type", "application/json")
        handler.send_header("Content-Length", str(len(payload)))
        handler.end_headers()
        handler.wfile.write(payload)

    def count(self) -> int:
        with self.lock:
            return len(self.seen)

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()


class DoorLimitTests(unittest.TestCase):
    """R-0042: bounds on the work one door can put on its upstream.

    The remote door is a real FilterState built from the sequencer-read env,
    then pointed at a loopback fake. Nothing leaves this machine.
    """

    ID = "test-access-id"
    SECRET = "test-access-secret"

    def _door(self, *, remote, respond=None, env=None, **limits):
        import importlib.util
        import os
        import threading
        from http.server import ThreadingHTTPServer
        from unittest.mock import patch

        spec = importlib.util.spec_from_file_location("rpc_method_filter_lim", FILTER)
        mod = importlib.util.module_from_spec(spec)
        assert spec.loader is not None
        spec.loader.exec_module(mod)
        for name, value in limits.items():
            self.assertTrue(hasattr(mod, name), name)
            setattr(mod, name, value)
        up = _FakeUpstream(respond)
        self.addCleanup(up.close)
        base = {"L2_RPC_FILTER_UPSTREAM": up.url}
        if remote:
            base = {
                "L2_RPC_FILTER_UPSTREAM": "https://fortel2-write.ente.ltd",
                "L2_RPC_FILTER_REMOTE_UPSTREAM_HOSTS": "fortel2-write.ente.ltd",
                "CF_ACCESS_CLIENT_ID": self.ID,
                "CF_ACCESS_CLIENT_SECRET": self.SECRET,
            }
        base.update(env or {})
        clean = {
            k: v
            for k, v in os.environ.items()
            if not k.startswith(("L2_RPC_FILTER_", "CF_ACCESS_"))
        }
        with patch.dict(os.environ, {**clean, **base}, clear=True):
            mod.STATE = mod.FilterState()
        self.assertIs(remote, mod.STATE.remote)
        mod.STATE.upstream = up.url
        self.log: list = []
        mod.Handler.log_message = lambda _h, fmt, *args: self.log.append(fmt % args)

        class Server(ThreadingHTTPServer):
            request_queue_size = 256

            def handle_error(self, *_args) -> None:
                return

        filt = Server(("127.0.0.1", 0), mod.Handler)
        threading.Thread(
            target=filt.serve_forever, args=(0.01,), daemon=True
        ).start()
        self.addCleanup(filt.server_close)
        self.addCleanup(filt.shutdown)
        return mod, up, filt.server_address[1]

    @staticmethod
    def _call(req_id, method="eth_blockNumber") -> dict:
        return {"jsonrpc": "2.0", "id": req_id, "method": method, "params": []}

    def _http(self, port, body=None, verb="POST", timeout=15):
        import http.client

        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=timeout)
        try:
            data = None if body is None else json.dumps(body).encode()
            conn.request(verb, "/", data, {"Content-Type": "application/json"})
            resp = conn.getresponse()
            raw = resp.read()
            return resp.status, resp.headers, json.loads(raw) if raw else None
        finally:
            conn.close()

    def _raw(self, port, payload: bytes, rcvbuf=None):
        import socket

        sock = socket.socket()
        self.addCleanup(sock.close)
        if rcvbuf:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, rcvbuf)
        sock.settimeout(15)
        sock.connect(("127.0.0.1", port))
        sock.sendall(
            b"POST / HTTP/1.1\r\nHost: x\r\nContent-Type: application/json\r\n"
            + f"Content-Length: {len(payload)}\r\n\r\n".encode()
            + payload
        )
        return sock

    def _parallel(self, count, fn):
        from concurrent.futures import ThreadPoolExecutor

        with ThreadPoolExecutor(max_workers=count) as pool:
            return list(pool.map(fn, range(count)))

    def _until(self, predicate, message, timeout=10.0):
        import time

        end = time.monotonic() + timeout
        while not predicate():
            if time.monotonic() > end:
                self.fail(message)
            time.sleep(0.005)

    def _fill(self, up, port, count, hold):
        """Occupy ``count`` slots with calls the fake holds until ``hold``."""
        import threading

        for i in range(count):
            thread = threading.Thread(
                target=self._http, args=(port, self._call(1000 + i)), daemon=True
            )
            thread.start()
            self.addCleanup(thread.join, 10)
        self.addCleanup(hold.set)
        self._until(lambda: up.count() == count, "slots were not filled")

    def _assert_all_slots_free(self, mod):
        self._until(
            lambda: mod.STATE.gate._active == 0 and mod.STATE.gate._waiting == 0,
            "a slot leaked",
        )

    # --- the numbers -----------------------------------------------------

    def test_limits_match_the_decision(self):
        mod, _up, _port = self._door(remote=True)
        self.assertEqual(4, mod.STATE.gate.limit)
        self.assertEqual(64, mod.MAX_SLOT_WAITERS)
        self.assertEqual(5, mod.SLOT_WAIT_SECS)
        self.assertEqual(40, mod.REQUEST_DEADLINE_SECS)
        self.assertEqual(30, mod.ORIGIN_DEADLINE_SECS)
        self.assertEqual(60, mod.LOOPBACK_FORWARD_TIMEOUT_SECS)
        self.assertEqual(100, mod.MAX_BATCH_ITEMS)
        self.assertEqual(15, mod.BODY_READ_DEADLINE_SECS)
        self.assertEqual(120, mod.Handler.timeout)

    def test_bad_max_inflight_is_rejected_at_startup(self):
        for bad in ("0", "-1", "4.5", "four", "1_0", "\u0664", ""):
            with self.subTest(value=bad), self.assertRaises(SystemExit) as ctx:
                self._door(remote=True, env={"L2_RPC_FILTER_MAX_INFLIGHT": bad})
            self.assertIn("L2_RPC_FILTER_MAX_INFLIGHT", str(ctx.exception))
        mod, _up, _port = self._door(
            remote=True, env={"L2_RPC_FILTER_MAX_INFLIGHT": "7"}
        )
        self.assertEqual(7, mod.STATE.gate.limit)

    # --- in-flight cap ---------------------------------------------------

    def test_remote_peak_concurrency_never_exceeds_the_cap(self):
        import time

        mod, up, port = self._door(
            remote=True, respond=lambda *_a: time.sleep(0.03)
        )
        replies = self._parallel(24, lambda i: self._http(port, self._call(i)))
        self.assertEqual([200] * 24, [r[0] for r in replies])
        self.assertEqual(list(range(24)), [r[2]["id"] for r in replies])
        self.assertEqual(24, up.count())
        self.assertEqual(mod.DEFAULT_MAX_INFLIGHT, up.peak)
        self._assert_all_slots_free(mod)

    def test_remote_mixed_batch_uses_one_slot_and_never_overlaps_itself(self):
        mod, up, port = self._door(remote=True)
        acquired: list = []
        original = mod.STATE.gate.acquire
        mod.STATE.gate.acquire = lambda: acquired.append(1) or original()
        batch = [self._call(0, "admin_peers")] + [self._call(i) for i in range(1, 100)]
        status, _headers, parsed = self._http(port, batch)
        self.assertEqual(200, status)
        self.assertEqual(list(range(100)), [item["id"] for item in parsed])
        self.assertEqual(-32601, parsed[0]["error"]["code"])
        self.assertEqual(list(range(1, 100)), [item["id"] for item in up.seen])
        self.assertEqual(1, up.peak)
        self.assertEqual(1, len(acquired))
        self._assert_all_slots_free(mod)

    def test_loopback_door_is_not_capped(self):
        import threading

        count = 12
        everyone = threading.Barrier(count)
        mod, up, port = self._door(
            remote=False,
            respond=lambda *_a: everyone.wait(timeout=5) and False,
            env={"L2_RPC_FILTER_MAX_INFLIGHT": "1"},
            SLOT_WAIT_SECS=0.2,
        )
        self.assertGreater(count, mod.DEFAULT_MAX_INFLIGHT)
        self.assertIsNone(mod.STATE.gate)
        replies = self._parallel(count, lambda i: self._http(port, self._call(i)))
        self.assertEqual([200] * count, [r[0] for r in replies])
        self.assertEqual(count, up.peak)

    def test_local_answers_need_no_slot(self):
        import threading

        hold = threading.Event()
        mod, up, port = self._door(
            remote=True,
            respond=lambda *_a: hold.wait(10) and False,
            SLOT_WAIT_SECS=30.0,
        )
        self._fill(up, port, mod.DEFAULT_MAX_INFLIGHT, hold)
        notification = {"jsonrpc": "2.0", "method": "eth_getLogs", "params": [{}]}
        denied = self._call(1, "eth_sendRawTransaction")
        # A queued request would hit this client timeout, not the 30 s wait.
        for verb, body, want in (
            ("GET", None, 200),
            ("HEAD", None, 200),
            ("OPTIONS", None, 204),
            ("POST", denied, 200),
            ("POST", notification, 200),
            ("POST", [denied, notification], 200),
            ("POST", [], 200),
            ("POST", [self._call(i) for i in range(101)], 200),
        ):
            with self.subTest(verb=verb, body=str(body)[:60]):
                status, headers, _parsed = self._http(port, body, verb, timeout=3)
                self.assertEqual(want, status)
                self.assertEqual("*", headers["Access-Control-Allow-Origin"])
        self.assertEqual(mod.DEFAULT_MAX_INFLIGHT, up.count())

    def test_busy_reply_has_cors_and_forwards_nothing(self):
        import threading

        hold = threading.Event()
        mod, up, port = self._door(
            remote=True,
            respond=lambda *_a: hold.wait(10) and False,
            SLOT_WAIT_SECS=0.1,
        )
        self._fill(up, port, mod.DEFAULT_MAX_INFLIGHT, hold)
        for body, want_id in (
            (self._call(7), 7),
            (self._call(8, "fortel2_versions"), 8),
            ([self._call(1), self._call(2)], None),
            ([self._call(1), self._call(2, "admin_peers")], None),
        ):
            with self.subTest(body=str(body)[:60]):
                status, headers, parsed = self._http(port, body)
                self.assertEqual(503, status)
                self.assertEqual("1", headers["Retry-After"])
                for name in ("Origin", "Methods", "Headers"):
                    self.assertIn(f"Access-Control-Allow-{name}", headers)
                self.assertEqual(want_id, parsed["id"])
                self.assertEqual(-32000, parsed["error"]["code"])
                self.assertEqual(
                    "filter busy; request not forwarded", parsed["error"]["message"]
                )
        self.assertEqual(mod.DEFAULT_MAX_INFLIGHT, up.count())
        hold.set()
        self._assert_all_slots_free(mod)
        self.assertEqual(200, self._http(port, self._call(9))[0])

    def test_wait_queue_is_bounded_and_waiters_get_freed_slots(self):
        import threading

        hold = threading.Event()
        mod, up, port = self._door(
            remote=True,
            respond=lambda *_a: hold.wait(10) and False,
            env={"L2_RPC_FILTER_MAX_INFLIGHT": "1"},
            SLOT_WAIT_SECS=10.0,
            MAX_SLOT_WAITERS=2,
        )
        self._fill(up, port, 1, hold)
        waiting: list = []
        threads = [
            threading.Thread(
                target=lambda i=i: waiting.append(self._http(port, self._call(i))[0])
            )
            for i in range(2)
        ]
        for thread in threads:
            thread.start()
        self._until(lambda: mod.STATE.gate._waiting == 2, "queue did not fill")
        # Full queue: refused at once instead of after the 10 s wait.
        self.assertEqual(503, self._http(port, self._call(9), timeout=3)[0])
        self.assertEqual(1, up.count())
        hold.set()
        for thread in threads:
            thread.join(10)
        self.assertEqual([200, 200], waiting)
        self.assertEqual(1, up.peak)
        self._assert_all_slots_free(mod)

    def test_client_that_never_reads_does_not_hold_a_slot(self):
        big = b'{"jsonrpc":"2.0","id":1,"result":"' + b"a" * (7 << 20) + b'"}'

        def respond(handler, parsed):
            if parsed["id"] == 1:
                _FakeUpstream.send(handler, 200, big)
                return True
            return False

        mod, up, port = self._door(
            remote=True,
            respond=respond,
            env={"L2_RPC_FILTER_MAX_INFLIGHT": "1"},
            SLOT_WAIT_SECS=1.0,
        )
        stalled = self._raw(port, json.dumps(self._call(1)).encode(), rcvbuf=4096)
        # First bytes arrived, so the filter is now inside the response write.
        self.assertEqual(b"HTTP/1.1 200", stalled.recv(12))
        self.assertEqual(200, self._http(port, self._call(2))[0])
        self.assertEqual(2, up.count())

    def test_slots_return_after_every_outcome(self):
        import threading

        hold = threading.Event()
        self.addCleanup(hold.set)

        def respond(handler, parsed):
            kind = parsed["id"]
            if kind == "http-error":
                _FakeUpstream.send(handler, 500, b'{"boom":1}')
            elif kind == "oversize":
                handler.send_response(200)
                handler.send_header("Content-Length", str((8 << 20) + 1))
                handler.end_headers()
            elif kind == "truncated":
                handler.send_response(200)
                handler.send_header("Content-Length", "50")
                handler.end_headers()
                handler.wfile.write(b"{")
            elif kind == "dropped":
                handler.close_connection = True
            elif kind in ("timeout", "disconnect"):
                hold.wait(0.6 if kind == "timeout" else 10)
            else:
                return False
            return True

        mod, up, port = self._door(
            remote=True,
            respond=respond,
            env={"L2_RPC_FILTER_MAX_INFLIGHT": "1"},
            REQUEST_DEADLINE_SECS=0.3,
            ORIGIN_DEADLINE_SECS=0.0,
        )
        for kind, want in (
            ("success", 200),
            ("http-error", 500),
            ("oversize", 502),
            ("truncated", 502),
            ("dropped", 502),
            ("timeout", 502),
        ):
            for body in (self._call(kind), [self._call(kind), self._call(0, "nope")]):
                with self.subTest(kind=kind, batch=isinstance(body, list)):
                    self.assertEqual(want, self._http(port, body)[0])
                    self._assert_all_slots_free(mod)
        mod.REQUEST_DEADLINE_SECS = 10.0
        before = up.count()
        gone = self._raw(port, json.dumps(self._call("disconnect")).encode())
        self._until(lambda: up.count() == before + 1, "never forwarded")
        self.assertEqual(1, mod.STATE.gate._active)
        gone.close()
        hold.set()
        self._assert_all_slots_free(mod)
        self.assertEqual(200, self._http(port, self._call("success"))[0])

    # --- request deadline ------------------------------------------------

    def test_mixed_batch_deadline_keeps_results_and_never_sends_the_rest(self):
        import time

        delays = {1: 0.0, 2: 0.7, 3: 0.7}
        mod, up, port = self._door(
            remote=True,
            respond=lambda _h, item: time.sleep(delays.get(item["id"], 0)),
            REQUEST_DEADLINE_SECS=1.1,
            ORIGIN_DEADLINE_SECS=0.2,
        )
        batch = [
            self._call(0, "admin_peers"),
            self._call(1),
            self._call(2),
            self._call(3),
            self._call(4),
            {"jsonrpc": "2.0", "method": "eth_call", "params": []},
            self._call(5, "txpool_status"),
            self._call(6),
        ]
        status, _headers, parsed = self._http(port, batch)
        self.assertEqual(502, status)
        self.assertEqual([0, 1, 2, 3, 4, 5, 6], [item["id"] for item in parsed])
        self.assertEqual("r1", parsed[1]["result"])
        self.assertEqual("r2", parsed[2]["result"])
        self.assertEqual(
            {"code": -32000, "message": "upstream timeout"}, parsed[3]["error"]
        )
        for i in (4, 6):
            self.assertEqual(
                {"code": -32000, "message": "not executed: request deadline exceeded"},
                parsed[i]["error"],
            )
        for i in (0, 5):
            self.assertEqual(-32601, parsed[i]["error"]["code"])
        self.assertEqual([1, 2, 3], [item["id"] for item in up.seen])
        self._assert_all_slots_free(mod)

    def _clocked_door(self, remote, item_secs):
        """A door on a fake clock that each upstream call moves by item_secs."""
        import types

        clock = [1000.0]

        def respond(_handler, item):
            clock[0] += item_secs.get(item["id"], 0.0)

        mod, up, port = self._door(remote=remote, respond=respond)
        mod.time = types.SimpleNamespace(monotonic=lambda: clock[0])
        return mod, up, port

    def test_mixed_batch_sends_nothing_with_under_30_s_left(self):
        batch = [
            self._call(1),
            self._call(0, "admin_peers"),
            self._call(2),
            self._call(3),
            {"jsonrpc": "2.0", "method": "eth_call", "params": []},
            self._call(4),
        ]
        stopped = {"code": -32000, "message": "not executed: request deadline exceeded"}
        # Item 1 leaves 34 s of the 40 s. Item 2 decides what item 3 sees.
        for item_two, want_sent in ((4.0, [1, 2, 3, 4]), (4.25, [1, 2])):
            with self.subTest(left_before_item_three=34 - item_two):
                mod, up, port = self._clocked_door(True, {1: 6.0, 2: item_two})
                status, _headers, parsed = self._http(port, batch)
                self.assertEqual(want_sent, [item["id"] for item in up.seen])
                self.assertEqual([1, 0, 2, 3, 4], [item["id"] for item in parsed])
                self.assertEqual("r1", parsed[0]["result"])
                self.assertEqual(-32601, parsed[1]["error"]["code"])
                self.assertEqual("r2", parsed[2]["result"])
                if want_sent == [1, 2]:
                    self.assertEqual(502, status)
                    self.assertEqual([stopped] * 2, [i["error"] for i in parsed[3:]])
                else:
                    self.assertEqual(200, status)
                    self.assertEqual(["r3", "r4"], [i["result"] for i in parsed[3:]])
                self._assert_all_slots_free(mod)

    def test_loopback_mixed_batch_has_no_send_cutoff(self):
        _mod, up, port = self._clocked_door(False, {1: 35.0, 2: 35.0})
        batch = [self._call(0, "nope")] + [self._call(i) for i in (1, 2, 3)]
        status, _headers, parsed = self._http(port, batch)
        self.assertEqual(200, status)
        self.assertEqual(["r1", "r2", "r3"], [item["result"] for item in parsed[1:]])
        self.assertEqual([1, 2, 3], [item["id"] for item in up.seen])

    def test_mixed_batches_never_exceed_the_cap_at_the_origin(self):
        """The origin keeps working after this door gives up on an item."""
        import time

        # 1/20 scale: 40 s -> 2.0 and 30 s -> 1.5. Item 2 starts at about 12 s
        # and would run to 41 s, past the end of this door's slot.
        secs = {1: 0.6, 2: 1.45}
        mod, up, port = self._door(
            remote=True,
            respond=lambda _h, item: time.sleep(secs[item["id"]]),
            SLOT_WAIT_SECS=10.0,
            REQUEST_DEADLINE_SECS=2.0,
            ORIGIN_DEADLINE_SECS=1.5,
        )
        batch = [self._call(0, "nope"), self._call(1), self._call(2)]
        self._parallel(12, lambda _i: self._http(port, batch))
        self.assertEqual(mod.DEFAULT_MAX_INFLIGHT, up.peak)
        self.assertEqual({1}, {item["id"] for item in up.seen})

    def test_slot_wait_does_not_count_against_the_deadline(self):
        import time

        _mod, up, port = self._door(
            remote=True,
            respond=lambda *_a: time.sleep(0.6),
            env={"L2_RPC_FILTER_MAX_INFLIGHT": "1"},
            REQUEST_DEADLINE_SECS=1.0,
        )
        replies = self._parallel(3, lambda i: self._http(port, self._call(i)))
        self.assertEqual([200, 200, 200], [r[0] for r in replies])
        self.assertEqual(1, up.peak)

    def test_trickling_upstream_cannot_outlast_the_deadline(self):
        """Every phase of the reply shares one deadline, not one each."""
        import time

        ok = b"HTTP/1.1 200 OK\r\n"
        chunked = ok + b"Transfer-Encoding: chunked\r\n\r\n"
        cases = {
            "status-line": (b"", b"HTTP/1.1 200 " + b"O" * 100),
            "headers": (ok, b"X-Pad: 1\r\n" * 20),
            "body": (ok + b"Content-Length: 1000\r\n\r\n", b" " * 100),
            "chunk-size": (chunked, b"0" * 100),
            "chunk-payload": (chunked + b"64\r\n", b" " * 100),
            "chunk-trailers": (chunked + b"0\r\n", b"a: b\r\n" * 20),
            "http-error-body": (
                b"HTTP/1.1 500 No\r\nContent-Length: 1000\r\n\r\n",
                b" " * 100,
            ),
        }
        for name, (first, drip) in cases.items():

            def respond(handler, _parsed, first=first, drip=drip):
                handler.close_connection = True
                try:
                    handler.wfile.write(first)
                    for i in range(len(drip)):
                        handler.wfile.write(drip[i : i + 1])
                        time.sleep(0.03)
                except (BrokenPipeError, ConnectionResetError):
                    pass
                return True

            mod, up, port = self._door(
                remote=True, respond=respond, REQUEST_DEADLINE_SECS=0.4
            )
            with self.subTest(phase=name):
                start = time.monotonic()
                status, _headers, parsed = self._http(port, self._call(5))
                self.assertLess(time.monotonic() - start, 1.2)
                self.assertEqual(502, status)
                self.assertEqual(5, parsed["id"])
                self.assertEqual("upstream timeout", parsed["error"]["message"])
                self.assertEqual(1, up.count())
                self._assert_all_slots_free(mod)

    def test_unreachable_addresses_share_one_deadline(self):
        import socket
        import time
        from unittest.mock import patch

        mod, _up, _port = self._door(remote=True, REQUEST_DEADLINE_SECS=0.4)
        mod.STATE.upstream = "http://origin.test"
        given: list = []

        def unreachable(_address, timeout=None, _source=None):
            given.append(timeout)
            time.sleep(min(timeout, 0.15))
            raise socket.timeout("timed out")

        infos = [(2, 1, 6, "", (f"192.0.2.{i}", 80)) for i in range(1, 9)]
        start = time.monotonic()
        with patch.object(socket, "getaddrinfo", return_value=infos), patch.object(
            socket, "create_connection", unreachable
        ):
            status, payload, _ctype = mod.handle_jsonrpc_body(
                json.dumps(self._call(5)).encode(), "application/json"
            )
        self.assertLess(time.monotonic() - start, 1.0)
        self.assertEqual(502, status)
        self.assertEqual("upstream timeout", json.loads(payload)["error"]["message"])
        self.assertEqual(sorted(given, reverse=True), given)
        self.assertEqual(3, len(given))

    @staticmethod
    def _redirect(handler, status, location):
        handler.send_response(status)
        if location is not None:
            handler.send_header("Location", location)
        handler.send_header("Content-Length", "0")
        handler.end_headers()
        return True

    @staticmethod
    def _refusal(req_id):
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "error": {"code": -32000, "message": "upstream redirect refused"},
        }

    def test_remote_redirect_refused_without_second_request(self):
        from contextlib import redirect_stderr
        from io import StringIO

        target = _FakeUpstream()
        self.addCleanup(target.close)

        def respond(handler, _parsed):
            return self._redirect(handler, code, location)

        mod, up, port = self._door(remote=True, respond=respond)
        other = target.url.replace("127.0.0.1", "localhost")
        cases = [
            (status, base + "/login?token=private-marker")
            for base in (other, up.url)
            for status in (301, 302, 303, 307, 308)
        ]
        cases.extend([
            (302, None), (302, "http://[bad"), (302, "file:///private-marker"),
            (300, "/private-marker"), (304, None), (399, "/private-marker"),
        ])
        for code, location in cases:
            with self.subTest(code=code, location=location):
                before = up.count()
                target_before = target.count()
                stderr = StringIO()
                with redirect_stderr(stderr):
                    status, headers, reply = self._http(port, self._call("caller"))
                self.assertEqual(target_before, target.count())
                self.assertEqual(before + 1, up.count())
                self.assertEqual(502, status)
                self.assertEqual(self._refusal("caller"), reply)
                self.assertEqual("*", headers["Access-Control-Allow-Origin"])
                visible = (
                    str(headers) + json.dumps(reply) + str(self.log) + stderr.getvalue()
                )
                for marker in (self.SECRET, self.ID, "private-marker", location):
                    if marker:
                        self.assertNotIn(marker, visible)
                self._assert_all_slots_free(mod)

    def test_redirect_refusal_covers_https(self):
        """urllib calls a separate hook for HTTPS, which production uses."""
        from types import SimpleNamespace

        mod, _up, _port = self._door(remote=True)
        response = SimpleNamespace(code=302, close=lambda: None)
        for hook in ("http_response", "https_response"):
            with self.subTest(hook=hook), self.assertRaises(mod.UpstreamRedirect):
                getattr(mod._RemoteErrorProcessor(), hook)(None, response)

    def test_remote_redirect_batch_ids_and_first_failure(self):
        def respond(handler, parsed):
            if isinstance(parsed, list) or parsed["id"] == 2:
                return self._redirect(handler, 302, "/login")
            if parsed["id"] == 4:
                payload = json.dumps(_FakeUpstream.result(parsed)).encode()
                _FakeUpstream.send(handler, 429, payload)
                return True
            return False

        mod, up, port = self._door(remote=True, respond=respond)
        allowed = [self._call(1), self._call(2)]
        status, _, reply = self._http(port, allowed)
        self.assertEqual((502, self._refusal(None)), (status, reply))
        self.assertEqual([allowed], up.seen)
        for first, expected in ((1, 502), (4, 429)):
            with self.subTest(first=first):
                calls = [self._call(i) for i in (first, 2, 3)]
                before = up.count()
                status, _, reply = self._http(port, [self._call(0, "nope")] + calls)
                self.assertEqual(expected, status)
                self.assertEqual(calls, up.seen[before:])
                self.assertEqual(0, reply[0]["id"])
                self.assertEqual(-32601, reply[0]["error"]["code"])
                self.assertEqual(
                    [up.result(calls[0]), self._refusal(2), up.result(calls[2])],
                    reply[1:],
                )
                self._assert_all_slots_free(mod)

    def test_remote_http_errors_pass_through(self):
        def respond(handler, parsed):
            _FakeUpstream.send(handler, parsed["id"], b'{"error":"original"}')
            return True

        _, up, port = self._door(remote=True, respond=respond)
        for code in (403, 429, 503):
            with self.subTest(code=code):
                status, _, reply = self._http(port, self._call(code))
                self.assertEqual((code, {"error": "original"}), (status, reply))
        self.assertEqual(3, up.count())

    def test_large_bodies_survive_the_bounded_connection(self):
        """Near-limit request and multi-megabyte chunked reply, byte for byte."""
        big = "b" * (3 << 20)

        def respond(handler, parsed):
            out = json.dumps(
                {"jsonrpc": "2.0", "id": 1, "result": [len(parsed["params"][0]), big]}
            ).encode()
            handler.protocol_version = "HTTP/1.1"
            handler.send_response(200)
            handler.send_header("Transfer-Encoding", "chunked")
            handler.send_header("Connection", "close")
            handler.end_headers()
            for start in range(0, len(out), 100_000):
                part = out[start : start + 100_000]
                handler.wfile.write(f"{len(part):x}\r\n".encode() + part + b"\r\n")
            handler.wfile.write(b"0\r\n\r\n")
            return True

        _mod, up, port = self._door(remote=True, respond=respond)
        call = self._call(1)
        call["params"] = ["a" * 1_000_000]
        status, _headers, parsed = self._http(port, call)
        self.assertEqual(200, status)
        self.assertEqual([1_000_000, big], parsed["result"])
        self.assertEqual([call], up.seen)

    def test_every_timeout_type_is_a_timeout_and_is_not_retried(self):
        import socket
        import urllib.error
        from unittest.mock import patch

        for remote in (True, False):
            mod, _up, _port = self._door(remote=remote)
            for exc in (
                TimeoutError("timed out"),
                socket.timeout("timed out"),
                urllib.error.URLError(socket.timeout("timed out")),
                urllib.error.URLError(TimeoutError("timed out")),
            ):
                with self.subTest(remote=remote, exc=repr(exc)), patch.object(
                    mod.urllib.request, "urlopen", side_effect=exc
                ) as opened:
                    for body, want_id in (
                        (self._call(3), 3),
                        ([self._call(3), self._call(4)], None),
                    ):
                        opened.reset_mock()
                        status, payload, _ctype = mod.handle_jsonrpc_body(
                            json.dumps(body).encode(), "application/json"
                        )
                        self.assertEqual(502, status)
                        self.assertEqual(
                            {
                                "jsonrpc": "2.0",
                                "id": want_id,
                                "error": {
                                    "code": -32000,
                                    "message": "upstream timeout",
                                },
                            },
                            json.loads(payload),
                        )
                        self.assertEqual(1, opened.call_count)
            with patch.object(
                mod.urllib.request,
                "urlopen",
                side_effect=urllib.error.URLError(ConnectionRefusedError("refused")),
            ), self.assertRaises(urllib.error.URLError):
                mod.handle_jsonrpc_body(
                    json.dumps(self._call(3)).encode(), "application/json"
                )

    def test_loopback_has_a_per_forward_timeout_and_no_request_deadline(self):
        import time

        _mod, up, port = self._door(
            remote=False,
            respond=lambda _h, item: time.sleep(2.0 if item["id"] == 9 else 0.3),
            REQUEST_DEADLINE_SECS=0.1,
            LOOPBACK_FORWARD_TIMEOUT_SECS=0.8,
        )
        denied = self._call(0, "nope")
        status, _headers, parsed = self._http(
            port, [denied] + [self._call(i) for i in (1, 2, 3, 4)]
        )
        self.assertEqual(200, status)
        self.assertEqual(["r1", "r2", "r3", "r4"], [i["result"] for i in parsed[1:]])
        up.seen.clear()
        status, _headers, parsed = self._http(
            port, [denied, self._call(1), self._call(9), self._call(2)]
        )
        self.assertEqual(502, status)
        self.assertEqual("r1", parsed[1]["result"])
        self.assertEqual("upstream timeout", parsed[2]["error"]["message"])
        self.assertEqual(
            "not executed: request deadline exceeded", parsed[3]["error"]["message"]
        )
        self.assertEqual([1, 9], [item["id"] for item in up.seen])

    # --- batch cap -------------------------------------------------------

    def test_batch_of_100_passes_and_101_forwards_nothing_on_both_doors(self):
        for remote in (True, False):
            with self.subTest(remote=remote):
                _mod, up, port = self._door(remote=remote)
                hundred = [self._call(i) for i in range(100)]
                status, _headers, parsed = self._http(port, hundred)
                self.assertEqual(200, status)
                self.assertEqual(list(range(100)), [item["id"] for item in parsed])
                self.assertEqual([hundred], up.seen)
                up.seen.clear()
                notification = {"jsonrpc": "2.0", "method": "eth_call", "params": []}
                for extra in (self._call(100), self._call(100, "nope"), notification):
                    status, headers, parsed = self._http(port, hundred + [extra])
                    self.assertEqual(200, status)
                    self.assertIn("Access-Control-Allow-Origin", headers)
                    self.assertEqual(
                        {
                            "jsonrpc": "2.0",
                            "id": None,
                            "error": {
                                "code": -32600,
                                "message": "batch exceeds max 100 items",
                            },
                        },
                        parsed,
                    )
                self.assertEqual([], up.seen)

    # --- client socket limits --------------------------------------------

    def _trickle(self, port, head: bytes, first: bytes, drip: bytes):
        """Send ``drip`` one byte at a time; return (reply, seconds open)."""
        import select
        import socket
        import time

        sock = socket.create_connection(("127.0.0.1", port), timeout=5)
        self.addCleanup(sock.close)
        sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        start = time.monotonic()
        sock.sendall(b"POST / HTTP/1.1\r\nHost: x\r\n" + head + b"\r\n" + first)
        for i in range(len(drip)):
            sock.sendall(drip[i : i + 1])
            if select.select([sock], [], [], 0.05)[0]:
                break
        else:
            self.fail("the whole body was accepted one byte at a time")
        data = b""
        try:
            while True:
                chunk = sock.recv(4096)
                if not chunk:
                    break
                data += chunk
        except ConnectionResetError:
            pass
        return data, time.monotonic() - start

    def test_trickled_body_is_cut_off_at_the_total_deadline(self):
        chunked = b"Transfer-Encoding: chunked\r\n"
        cases = {
            "content-length": (b"Content-Length: 100\r\n", b"", b" " * 100),
            "chunk-payload": (chunked, b"64\r\n", b" " * 100),
            "chunk-size-line": (chunked, b"", b"0" * 100),
            "chunk-trailers": (chunked, b"0\r\n", b"a:b\r\n" * 20),
        }
        for remote in (True, False):
            mod, up, port = self._door(remote=remote, BODY_READ_DEADLINE_SECS=0.5)
            for name, (head, first, drip) in cases.items():
                with self.subTest(remote=remote, case=name):
                    data, elapsed = self._trickle(port, head, first, drip)
                    self.assertGreaterEqual(elapsed, 0.45)
                    self.assertLess(elapsed, 2.0)
                    self.assertIn(b" 400 ", data.split(b"\r\n", 1)[0])
                    self.assertIn(b"Connection: close", data)
                    self.assertIn(b"Access-Control-Allow-Origin: *", data)
                    self.assertIn(b"body not received within 0.5 s", data)
            self.assertEqual([], up.seen)

    def test_body_deadline_does_not_leak_into_keep_alive(self):
        import http.client
        import time

        mod, up, port = self._door(remote=True, BODY_READ_DEADLINE_SECS=0.2)
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        self.addCleanup(conn.close)
        socks = []
        for i in range(2):
            conn.request("POST", "/", json.dumps(self._call(i)).encode())
            socks.append(conn.sock)
            resp = conn.getresponse()
            self.assertEqual(i, json.loads(resp.read())["id"])
            time.sleep(0.5)
        self.assertIsNotNone(socks[0])
        self.assertIs(socks[0], socks[1])
        self.assertEqual(2, up.count())

    def test_idle_connection_is_closed(self):
        import time

        mod, _up, port = self._door(remote=False)
        mod.Handler.timeout = 0.3
        sock = self._raw(port, json.dumps(self._call(1)).encode())
        start = time.monotonic()
        data = b""
        while True:
            chunk = sock.recv(4096)
            if not chunk:
                break
            data += chunk
        self.assertIn(b'"r1"', data)
        self.assertGreaterEqual(time.monotonic() - start, 0.25)
        self.assertLess(time.monotonic() - start, 3.0)

    def test_idle_timeout_does_not_cut_off_a_slow_reader(self):
        """Slower than the idle timeout in total, but always making progress."""
        import time

        size = 7 << 20
        body = b'{"result":"' + b"a" * size + b'"}'

        def respond(handler, _parsed):
            _FakeUpstream.send(handler, 200, body)
            return True

        mod, _up, port = self._door(remote=False, respond=respond)
        mod.Handler.timeout = 0.5
        sock = self._raw(port, json.dumps(self._call(1)).encode(), rcvbuf=65536)
        start = time.monotonic()
        got = 0
        while got < size:
            chunk = sock.recv(131072)
            if not chunk:
                break
            got += len(chunk)
            time.sleep(0.01)
        self.assertGreater(time.monotonic() - start, 0.5)
        self.assertGreaterEqual(got, size)

    # --- secrets ---------------------------------------------------------

    def test_access_credentials_never_reach_a_client_or_the_log(self):
        import io
        from contextlib import redirect_stderr

        # http.client refuses this header and quotes its value in the error.
        broken = "sekret-front\nsekret-back"
        mod, up, port = self._door(
            remote=True, env={"CF_ACCESS_CLIENT_SECRET": broken}
        )
        err = io.StringIO()
        with redirect_stderr(err):
            status, _headers, parsed = self._http(port, self._call(1))
            batch = self._http(port, [self._call(1), self._call(2, "nope")])
        self.assertEqual(502, status)
        self.assertEqual("filter error: ValueError", parsed["error"]["message"])
        for text in (json.dumps(parsed), json.dumps(batch[2]), err.getvalue(), *self.log):
            self.assertNotIn("sekret", text)
            self.assertNotIn(self.ID, text)
        self.assertEqual([], up.seen)
        self._assert_all_slots_free(mod)

        _mod, up, port = self._door(remote=True)
        self.assertEqual(200, self._http(port, self._call(1))[0])
        sent = {k.lower(): v for k, v in up.headers[0].items()}
        self.assertEqual(self.ID, sent["cf-access-client-id"])
        self.assertEqual(self.SECRET, sent["cf-access-client-secret"])


if __name__ == "__main__":
    unittest.main()
