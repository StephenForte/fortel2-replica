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


if __name__ == "__main__":
    unittest.main()
