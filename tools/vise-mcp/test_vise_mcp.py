#!/usr/bin/env python3
"""Comprehensive unit & integration tests for VISE DevBridge MCP server and CLI.

Spins up an in-process loopback HTTP mock DevBridge server (127.0.0.1, ephemeral
port) and verifies:
  - Every MCP JSON-RPC 2.0 lifecycle method & framing mode (JSONL + Content-Length)
  - Every MCP tool (including real PNG image content blocks, Luau eval, grep logs,
    perf sorting, player/anim inspection, and local crash/vise.log parsing)
  - Bearer token forwarding, HTTP 401/503 errors, and offline game handling
  - Every vise_debug.py CLI subcommand (human-readable & --json output)
"""

from __future__ import annotations

import base64
import contextlib
import http.server
import io
import json
import os
import pathlib
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.parse
import zlib
from typing import Any, Optional

TOOL_DIR = pathlib.Path(__file__).resolve().parent
if str(TOOL_DIR) not in sys.path:
    sys.path.insert(0, str(TOOL_DIR))

import vise_debug  # noqa: E402
import vise_mcp  # noqa: E402


# ---------------------------------------------------------------------------
# Real PNG Generator (pure stdlib, valid CRC32 + Adler32 + IHDR/IDAT/IEND)
# ---------------------------------------------------------------------------


def make_test_png(width: int = 320, height: int = 180) -> bytes:
    """Build a minimal, strictly valid RGBA PNG image of the given dimensions."""

    def _chunk(chunk_type: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(chunk_type + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + chunk_type + data + struct.pack(">I", crc)

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    # Single solid RGBA pixel per column (filter byte 0 + RGBA).
    row = b"\x00" + (b"\x1e\x64\xc8\xff" * width)
    raw_scanlines = row * height
    idat = zlib.compress(raw_scanlines, level=1)
    return (
        vise_mcp.PNG_SIGNATURE
        + _chunk(b"IHDR", ihdr)
        + _chunk(b"IDAT", idat)
        + _chunk(b"IEND", b"")
    )


# ---------------------------------------------------------------------------
# In-Process Loopback Mock DevBridge Server
# ---------------------------------------------------------------------------


class MockDevBridgeState:
    def __init__(self, required_token: str = "") -> None:
        self.required_token = required_token
        self.requests: list[dict[str, Any]] = []
        self.reload_count = 0
        self.screenshot_png = make_test_png(320, 180)
        self.screenshot_width = 320
        self.screenshot_height = 180
        self.overlay_installed = True
        self.luau_eval_ready = True
        self.fail_screenshot_503 = False


class MockDevBridgeHandler(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        return  # Keep test output clean.

    @property
    def state(self) -> MockDevBridgeState:
        return self.server.state  # type: ignore[attr-defined]

    def _send_json(self, status: int, payload: dict[str, Any]) -> None:
        raw = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def _check_auth(self) -> bool:
        expected = self.state.required_token
        if not expected:
            return True
        auth = self.headers.get("Authorization", "")
        if auth == f"Bearer {expected}":
            return True
        self._send_json(401, {"ok": False, "error": "unauthorized: invalid bearer token"})
        return False

    def _record(self, method: str, parsed: urllib.parse.ParseResult, body: Optional[dict[str, Any]] = None) -> None:
        self.state.requests.append(
            {
                "method": method,
                "path": parsed.path,
                "query": urllib.parse.parse_qs(parsed.query),
                "authorization": self.headers.get("Authorization", ""),
                "body": body,
            }
        )

    def do_GET(self) -> None:  # noqa: N802
        parsed = urllib.parse.urlsplit(self.path)
        self._record("GET", parsed)
        if not self._check_auth():
            return

        if parsed.path == "/v1/health":
            self._send_json(
                200,
                {
                    "ok": True,
                    "vise_version": "0.9.5-dev",
                    "build": "1.0.2.1",
                    "uptime_ms": 42150,
                    "tick_count": 2529,
                    "fps": 60.0,
                    "game_thread_ready": True,
                    "overlay_installed": self.state.overlay_installed,
                    "luau_eval_ready": self.state.luau_eval_ready,
                    "plugin_count": 3,
                },
            )
            return

        if parsed.path == "/v1/plugins":
            self._send_json(
                200,
                {
                    "ok": True,
                    "plugins": [
                        {"name": "vise-luau", "version": "1.1.0", "loaded": True},
                        {"name": "vise-menu", "version": "1.1.0", "loaded": True},
                        {"name": "vise-vfs", "version": "1.0.0", "loaded": True},
                    ],
                },
            )
            return

        if parsed.path == "/v1/logs":
            qs = urllib.parse.parse_qs(parsed.query)
            since = int(qs.get("since", ["0"])[0])
            level = qs.get("level", ["info"])[0].lower()
            limit = int(qs.get("limit", ["200"])[0])
            level_rank = {"trace": 0, "debug": 1, "info": 2, "warn": 3, "error": 4}
            min_rank = level_rank.get(level, 2)
            all_entries = [
                {"seq": 10, "timestamp_ms": 1000, "level": "debug", "message": "tick debug trace"},
                {"seq": 11, "timestamp_ms": 1020, "level": "info", "message": "[vise-vfs] registered addon vise_anim_smoke.zcd"},
                {"seq": 12, "timestamp_ms": 1055, "level": "warn", "message": "[vise-menu] Anim did not start: wave_test (0x374F036A)"},
                {"seq": 13, "timestamp_ms": 1100, "level": "error", "message": "[vise-luau] runtime error in test.luau:42"},
            ]
            filtered = [
                e
                for e in all_entries
                if e["seq"] >= since and level_rank[e["level"]] >= min_rank
            ][:limit]
            self._send_json(200, {"ok": True, "next_seq": 14, "entries": filtered})
            return

        if parsed.path == "/v1/perf":
            self._send_json(
                200,
                {
                    "ok": True,
                    "frames": 1800,
                    "last_frame_us": 16420,
                    "frame_hitch_count": 3,
                    "frame_severe_count": 1,
                    "last_hitch": "plugin.vise-menu (18900 us)",
                    "scopes": [
                        {
                            "name": "plugin.vise-luau",
                            "sample_count": 1800,
                            "avg_us": 420,
                            "p95_us": 980,
                            "max_us": 2400,
                            "hitch_count": 0,
                        },
                        {
                            "name": "plugin.vise-menu",
                            "sample_count": 1800,
                            "avg_us": 610,
                            "p95_us": 2100,
                            "max_us": 18900,
                            "hitch_count": 3,
                        },
                        {
                            "name": "core.overlay",
                            "sample_count": 1800,
                            "avg_us": 190,
                            "p95_us": 450,
                            "max_us": 1100,
                            "hitch_count": 1,
                        },
                    ],
                },
            )
            return

        if parsed.path == "/v1/scripts":
            self._send_json(
                200,
                {
                    "ok": True,
                    "scripts": [
                        {
                            "name": "spawn_tools.luau",
                            "path": "scripts/spawn_tools.luau",
                            "active": True,
                            "last_error": "",
                            "memory_bytes": 65536,
                        },
                        {
                            "name": "broken_mod.luau",
                            "path": "scripts/broken_mod.luau",
                            "active": False,
                            "last_error": "syntax error near 'end'",
                            "memory_bytes": 0,
                        },
                    ],
                },
            )
            return

        if parsed.path == "/v1/menu":
            self._send_json(
                200,
                {
                    "ok": True,
                    "menu_open": True,
                    "search_active": False,
                    "current_page": "wardrobe_cat_3",
                    "live_hover_previews": True,
                    "script_ticks": 1234,
                    "hover_preview": {
                        "kind": "wardrobe",
                        "target_hash": "0x12345678",
                        "target_variant": "0x00000000",
                        "phase": "visible",
                        "activated": False,
                        "appearance_collection": "0xE0042",
                        "appearance_changed": True,
                        "release_after_restore": False,
                        "restore_reapply_pending": False,
                        "previewed_categories": 3,
                        "previewed_items": 1,
                        "deferred_collections": 0,
                        "preview_count": 2,
                        "restore_count": 1,
                        "strip_count": 1,
                        "reapply_count": 0,
                    },
                    "wardrobe": {
                        "ped_valid": True,
                        "protagonist_hash": "0xAABBCCDD",
                        "outfit_read_ok": True,
                        "outfit_items": [
                            {"hash": "0x12345678", "name": "Test Hoodie", "category_idx": 3},
                        ],
                    },
                },
            )
            return

        if parsed.path == "/v1/screenshot":
            if self.state.fail_screenshot_503:
                self._send_json(503, {"ok": False, "error": "DX12 overlay not installed"})
                return
            qs = urllib.parse.parse_qs(parsed.query)
            fmt = qs.get("format", ["png"])[0].lower()
            if fmt == "json":
                self._send_json(
                    200,
                    {
                        "ok": True,
                        "width": self.state.screenshot_width,
                        "height": self.state.screenshot_height,
                        "format": "png",
                        "base64": base64.b64encode(self.state.screenshot_png).decode("ascii"),
                    },
                )
                return
            raw = self.state.screenshot_png
            self.send_response(200)
            self.send_header("Content-Type", "image/png")
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("X-Vise-Width", str(self.state.screenshot_width))
            self.send_header("X-Vise-Height", str(self.state.screenshot_height))
            self.end_headers()
            self.wfile.write(raw)
            return

        self._send_json(404, {"ok": False, "error": f"unknown route: {parsed.path}"})

    def do_POST(self) -> None:  # noqa: N802
        parsed = urllib.parse.urlsplit(self.path)
        length = int(self.headers.get("Content-Length", "0") or "0")
        raw_body = self.rfile.read(length) if length > 0 else b"{}"
        body = json.loads(raw_body.decode("utf-8")) if raw_body else {}
        self._record("POST", parsed, body)
        if not self._check_auth():
            return

        if parsed.path == "/v1/reload":
            self.state.reload_count += 1
            self._send_json(
                200,
                {
                    "ok": True,
                    "reloaded": 2,
                    "message": f"rescan #{self.state.reload_count} queued",
                },
            )
            return

        if parsed.path == "/v1/eval":
            code = str(body.get("code", ""))
            if "FAIL_TEST" in code:
                self._send_json(
                    200,
                    {
                        "ok": False,
                        "result": None,
                        "prints": ["before error"],
                        "error": "attempt to index nil with 'foo'",
                        "elapsed_ms": 1.4,
                    },
                )
                return
            if "PLAYER::PLAYER_PED_ID" in code and "ENTITY::GET_ENTITY_COORDS" in code:
                self._send_json(
                    200,
                    {
                        "ok": True,
                        "result": {
                            "available": True,
                            "exists": True,
                            "coords": {"x": 120.5, "y": -44.2, "z": 31.0},
                            "heading": 180.0,
                            "model": "0xC2EF4E3028B7EF11",
                            "health": 200,
                            "max_health": 200,
                            "alive": True,
                            "wanted_level": 2,
                            "in_vehicle": True,
                            "vehicle": {"exists": True, "model": "0x4892BE1F9E76DE37"},
                        },
                        "prints": [],
                        "error": "",
                        "elapsed_ms": 2.1,
                    },
                )
                return
            if "vise.anim.dict_exists" in code:
                self._send_json(
                    200,
                    {
                        "ok": True,
                        "result": {
                            "available": True,
                            "dict": 0x374F036A,
                            "clip": "wave_test",
                            "dict_hash": 0x374F036A,
                            "dict_exists": True,
                            "has_dict_loaded": True,
                            "is_playing": False,
                            "pose_available": True,
                            "custom_pack_count": 1,
                            "custom_packs": [{"name": "vise_anim_smoke.zcd", "addon": True}],
                        },
                        "prints": [],
                        "error": "",
                        "elapsed_ms": 1.8,
                    },
                )
                return
            self._send_json(
                200,
                {
                    "ok": True,
                    "result": {"evaluated": code.strip(), "answer": 42},
                    "prints": ["hello from luau"],
                    "error": "",
                    "elapsed_ms": 0.9,
                },
            )
            return

        self._send_json(404, {"ok": False, "error": f"unknown route: {parsed.path}"})


class RunningMockServer:
    def __init__(self, required_token: str = "") -> None:
        self.state = MockDevBridgeState(required_token=required_token)
        self.httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), MockDevBridgeHandler)
        self.httpd.state = self.state  # type: ignore[attr-defined]
        self.port = self.httpd.server_address[1]
        self.url = f"http://127.0.0.1:{self.port}"
        self._thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)

    def __enter__(self) -> "RunningMockServer":
        self._thread.start()
        return self

    def __exit__(self, *exc: Any) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()
        self._thread.join(timeout=3.0)


def _find_unused_loopback_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _write_synthetic_crash_dir(base_dir: pathlib.Path) -> tuple[pathlib.Path, pathlib.Path]:
    crash_log = base_dir / "vise_crash_20261217_230000.log"
    crash_log.write_text(
        "\n".join(
            [
                "VISE Unhandled Exception Report",
                "Timestamp: 2026-12-17T23:00:00Z",
                "ExceptionCode: 0xC0000005",
                "ExceptionAddress: 0x00000001421365CF",
                "Faulting module: game_scarlett_master.exe+0x021365CF",
                "Read access violation at 0x0000000000000040",
                "Callstack:",
                "#0 0x00000001421365CF game_scarlett_master.exe+0x021365CF",
                "#1 0x0000000141F6DCD0 game_scarlett_master.exe+0x01F6DCD0",
                "#2 0x00007FFA12345678 vise_core.dll+0x00014A20",
            ]
        ),
        encoding="utf-8",
    )
    vise_log = base_dir / "vise.log"
    vise_log.write_text(
        "\n".join(
            [
                "[INFO] vise_core bootstrap started; root=C:\\runner",
                "[INFO] [vise-vfs] registered addon vise_anim_smoke.zcd",
                "[WARN] [vise-menu] Anim did not start: wave_test (0x374F036A)",
                "[ERROR] [fault-guard] caught 0xC0000005 in module=game_scarlett_master.exe rva=0x021365CF",
            ]
        ),
        encoding="utf-8",
    )
    return crash_log, vise_log


# ---------------------------------------------------------------------------
# MCP Protocol & Tool Tests
# ---------------------------------------------------------------------------


class TestViseMcpServer(unittest.TestCase):
    def setUp(self) -> None:
        self.mock = RunningMockServer()
        self.mock.__enter__()
        self.client = vise_mcp.DevBridgeClient(base_url=self.mock.url)
        self.server = vise_mcp.ViseMcpServer(self.client)

    def tearDown(self) -> None:
        self.mock.__exit__(None, None, None)

    def _call_tool(self, name: str, arguments: Optional[dict[str, Any]] = None) -> dict[str, Any]:
        resp = self.server.handle_message(
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {"name": name, "arguments": arguments or {}},
            }
        )
        self.assertIsNotNone(resp)
        assert resp is not None
        self.assertNotIn("error", resp)
        return resp["result"]

    def test_lifecycle_and_tools_list(self) -> None:
        init = self.server.handle_message(
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {"protocolVersion": "2025-03-26", "clientInfo": {"name": "test"}},
            }
        )
        self.assertIsNotNone(init)
        assert init is not None
        self.assertEqual(init["result"]["protocolVersion"], "2025-03-26")
        self.assertEqual(init["result"]["serverInfo"]["name"], "vise-mcp")

        # notifications/initialized must return None (no response).
        notif = self.server.handle_message(
            {"jsonrpc": "2.0", "method": "notifications/initialized", "params": {}}
        )
        self.assertIsNone(notif)

        ping = self.server.handle_message({"jsonrpc": "2.0", "id": 2, "method": "ping"})
        self.assertEqual(ping, {"jsonrpc": "2.0", "id": 2, "result": {}})

        listed = self.server.handle_message({"jsonrpc": "2.0", "id": 3, "method": "tools/list"})
        assert listed is not None
        names = {t["name"] for t in listed["result"]["tools"]}
        expected = {
            "vise_status",
            "vise_screenshot",
            "vise_eval",
            "vise_logs",
            "vise_perf",
            "vise_scripts",
            "vise_menu_state",
            "vise_reload",
            "vise_inspect_player",
            "vise_inspect_anim",
            "vise_crash_report",
            "vise_search_assets",
        }
        self.assertEqual(names, expected)

    def test_menu_state_tool_and_cli(self) -> None:
        res = self._call_tool("vise_menu_state")
        self.assertFalse(res["isError"])
        text = res["content"][0]["text"]
        self.assertIn("wardrobe_cat_3", text)
        self.assertIn("Test Hoodie", text)
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = vise_debug.main(["--url", self.mock.url, "menu"])
        self.assertEqual(rc, 0)
        self.assertIn("HoverPreview: kind=wardrobe", buf.getvalue())

    def test_unknown_method_and_tool_errors(self) -> None:
        bad_method = self.server.handle_message({"jsonrpc": "2.0", "id": 9, "method": "nope/foo"})
        assert bad_method is not None
        self.assertEqual(bad_method["error"]["code"], -32601)

        bad_tool = self.server.handle_message(
            {
                "jsonrpc": "2.0",
                "id": 10,
                "method": "tools/call",
                "params": {"name": "vise_nonexistent", "arguments": {}},
            }
        )
        assert bad_tool is not None
        self.assertEqual(bad_tool["error"]["code"], -32602)

    def test_stdio_framing_jsonl_and_content_length(self) -> None:
        # 1) Newline-delimited JSON framing
        req1 = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "ping"}).encode("utf-8") + b"\n"
        notif = json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}).encode("utf-8") + b"\n"
        req2 = json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list"}).encode("utf-8") + b"\n"
        out_jsonl = io.BytesIO()
        vise_mcp.serve_stdio(self.server, io.BytesIO(req1 + notif + req2), out_jsonl)
        lines = [ln for ln in out_jsonl.getvalue().decode("utf-8").splitlines() if ln.strip()]
        self.assertEqual(len(lines), 2)
        self.assertEqual(json.loads(lines[0])["id"], 1)
        self.assertEqual(json.loads(lines[1])["id"], 2)

        # 2) Content-Length framing
        body = json.dumps({"jsonrpc": "2.0", "id": 77, "method": "ping"}).encode("utf-8")
        cl_in = f"Content-Length: {len(body)}\r\nContent-Type: application/vscode-jsonrpc\r\n\r\n".encode("ascii") + body
        cl_out = io.BytesIO()
        vise_mcp.serve_stdio(self.server, io.BytesIO(cl_in), cl_out)
        cl_out.seek(0)
        resp_bytes, framing = vise_mcp.read_framed_message(cl_out)
        self.assertEqual(framing, "content-length")
        assert resp_bytes is not None
        self.assertEqual(json.loads(resp_bytes.decode("utf-8"))["id"], 77)

    def test_subprocess_mcp_stdio(self) -> None:
        proc = subprocess.Popen(
            [sys.executable, str(TOOL_DIR / "vise_mcp.py"), "--url", self.mock.url],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        assert proc.stdin is not None and proc.stdout is not None
        msgs = [
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2024-11-05"}},
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "vise_status", "arguments": {}}},
        ]
        payload = "".join(json.dumps(m) + "\n" for m in msgs).encode("utf-8")
        stdout_data, stderr_data = proc.communicate(payload, timeout=10)
        self.assertEqual(proc.returncode, 0, msg=stderr_data.decode("utf-8", errors="replace"))
        responses = [json.loads(line) for line in stdout_data.decode("utf-8").splitlines() if line.strip()]
        self.assertEqual(len(responses), 2)
        self.assertEqual(responses[0]["id"], 1)
        self.assertEqual(responses[1]["id"], 2)
        self.assertFalse(responses[1]["result"]["isError"])
        self.assertIn("vise-luau", responses[1]["result"]["content"][0]["text"])

    def test_tool_status(self) -> None:
        res = self._call_tool("vise_status")
        self.assertFalse(res["isError"])
        text = res["content"][0]["text"]
        self.assertIn("0.9.5-dev", text)
        self.assertIn("1.0.2.1", text)
        self.assertIn("vise-menu", text)

    def test_tool_screenshot_png_and_save_and_json_format(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            save_path = pathlib.Path(tmp) / "nested" / "live.png"
            res = self._call_tool(
                "vise_screenshot",
                {"max_width": 640, "save_path": str(save_path)},
            )
            self.assertFalse(res["isError"])
            self.assertEqual(len(res["content"]), 2)
            img_block, txt_block = res["content"]
            self.assertEqual(img_block["type"], "image")
            self.assertEqual(img_block["mimeType"], "image/png")
            decoded = base64.b64decode(img_block["data"])
            self.assertTrue(decoded.startswith(vise_mcp.PNG_SIGNATURE))
            self.assertEqual(vise_mcp.parse_png_dimensions(decoded), (320, 180))
            self.assertIn("320x180", txt_block["text"])
            self.assertTrue(save_path.is_file())
            self.assertEqual(save_path.read_bytes(), decoded)

            # Also verify format=json wire mode produces identical MCP image block.
            res_json = self._call_tool("vise_screenshot", {"max_width": 640, "format": "json"})
            self.assertFalse(res_json["isError"])
            decoded_json = base64.b64decode(res_json["content"][0]["data"])
            self.assertEqual(decoded_json, decoded)

    def test_tool_screenshot_503_error(self) -> None:
        self.mock.state.fail_screenshot_503 = True
        res = self._call_tool("vise_screenshot")
        self.assertTrue(res["isError"])
        self.assertIn("503", res["content"][0]["text"])
        self.assertIn("DX12 overlay not installed", res["content"][0]["text"])

    def test_tool_eval_success_and_error(self) -> None:
        ok_res = self._call_tool("vise_eval", {"code": "return 42", "timeout_ms": 1500})
        self.assertFalse(ok_res["isError"])
        text = ok_res["content"][0]["text"]
        self.assertIn("hello from luau", text)
        self.assertIn('"answer": 42', text)

        err_res = self._call_tool("vise_eval", {"code": "FAIL_TEST()"})
        self.assertTrue(err_res["isError"])
        err_text = err_res["content"][0]["text"]
        self.assertIn("before error", err_text)
        self.assertIn("attempt to index nil", err_text)

    def test_tool_logs_and_regex_grep(self) -> None:
        res = self._call_tool(
            "vise_logs",
            {"since": 10, "level": "info", "limit": 50, "grep": r"wave_test|runtime"},
        )
        self.assertFalse(res["isError"])
        text = res["content"][0]["text"]
        self.assertIn("wave_test", text)
        self.assertIn("runtime error", text)
        self.assertNotIn("vise_anim_smoke.zcd", text)
        self.assertIn("next_seq=14", text)

        bad_rx = self._call_tool("vise_logs", {"grep": "[unclosed"})
        self.assertTrue(bad_rx["isError"])
        self.assertIn("Invalid grep regex", bad_rx["content"][0]["text"])

    def test_tool_perf(self) -> None:
        res = self._call_tool("vise_perf", {"top": 2, "sort_by": "max_us"})
        self.assertFalse(res["isError"])
        text = res["content"][0]["text"]
        self.assertIn("plugin.vise-menu", text)
        self.assertIn("18900", text)
        # plugin.vise-menu (18900) must appear before plugin.vise-luau (2400).
        self.assertLess(text.index("plugin.vise-menu"), text.index("plugin.vise-luau"))

    def test_tool_scripts_and_reload(self) -> None:
        s_res = self._call_tool("vise_scripts")
        self.assertFalse(s_res["isError"])
        s_text = s_res["content"][0]["text"]
        self.assertIn("spawn_tools.luau", s_text)
        self.assertIn("syntax error near 'end'", s_text)

        r_res = self._call_tool("vise_reload")
        self.assertFalse(r_res["isError"])
        self.assertEqual(self.mock.state.reload_count, 1)
        self.assertIn("Reloaded 2 script(s)", r_res["content"][0]["text"])

    def test_tool_inspect_player_and_anim(self) -> None:
        p_res = self._call_tool("vise_inspect_player")
        self.assertFalse(p_res["isError"])
        p_text = p_res["content"][0]["text"]
        self.assertIn("0xC2EF4E3028B7EF11", p_text)
        self.assertIn("0x4892BE1F9E76DE37", p_text)

        a_res = self._call_tool("vise_inspect_anim", {"dict": "0x374F036A", "clip": "wave_test"})
        self.assertFalse(a_res["isError"])
        a_text = a_res["content"][0]["text"]
        self.assertIn("vise_anim_smoke.zcd", a_text)
        self.assertIn('"dict_exists": true', a_text)
        # Verify the Luau snippet converted hex string 0x374F036A to integer literal.
        eval_reqs = [r for r in self.mock.state.requests if r["path"] == "/v1/eval"]
        self.assertIn(str(0x374F036A), eval_reqs[-1]["body"]["code"])

    def test_tool_crash_report(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            _write_synthetic_crash_dir(root)
            res = self._call_tool("vise_crash_report", {"game_dir": str(root), "tail_lines": 20})
            self.assertFalse(res["isError"])
            text = res["content"][0]["text"]
            self.assertIn("0xC0000005", text)
            self.assertIn("EXCEPTION_ACCESS_VIOLATION", text)
            self.assertIn("game_scarlett_master.exe+0x021365CF", text)
            self.assertIn("0x0000000000000040", text)
            self.assertIn("vise_core.dll+0x00014A20", text)
            self.assertIn("vise.log", text)

            # Empty directory yields clean error result.
            empty = root / "empty"
            empty.mkdir()
            empty_res = self._call_tool("vise_crash_report", {"game_dir": str(empty)})
            self.assertTrue(empty_res["isError"])

    def test_bearer_auth_forwarding_and_rejection(self) -> None:
        with RunningMockServer(required_token="super-secret-token") as auth_mock:
            # Missing token -> 401 -> MCP isError with actionable hint
            unauth_srv = vise_mcp.ViseMcpServer(vise_mcp.DevBridgeClient(base_url=auth_mock.url))
            resp_bad = unauth_srv.handle_message(
                {
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "tools/call",
                    "params": {"name": "vise_status", "arguments": {}},
                }
            )
            assert resp_bad is not None
            self.assertTrue(resp_bad["result"]["isError"])
            self.assertIn("401", resp_bad["result"]["content"][0]["text"])
            self.assertIn("VISE_DEV_BRIDGE_TOKEN", resp_bad["result"]["content"][0]["text"])

            # Correct token -> succeeds and forwards exact Bearer header
            auth_srv = vise_mcp.ViseMcpServer(
                vise_mcp.DevBridgeClient(base_url=auth_mock.url, token="super-secret-token")
            )
            resp_ok = auth_srv.handle_message(
                {
                    "jsonrpc": "2.0",
                    "id": 2,
                    "method": "tools/call",
                    "params": {"name": "vise_status", "arguments": {}},
                }
            )
            assert resp_ok is not None
            self.assertFalse(resp_ok["result"]["isError"])
            self.assertEqual(
                auth_mock.state.requests[-1]["authorization"],
                "Bearer super-secret-token",
            )

    def test_offline_game_error_handling(self) -> None:
        closed_port = _find_unused_loopback_port()
        offline_srv = vise_mcp.ViseMcpServer(
            vise_mcp.DevBridgeClient(base_url=f"http://127.0.0.1:{closed_port}", timeout=0.6)
        )
        resp = offline_srv.handle_message(
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {"name": "vise_status", "arguments": {}},
            }
        )
        assert resp is not None
        self.assertTrue(resp["result"]["isError"])
        msg = resp["result"]["content"][0]["text"]
        self.assertIn("Cannot reach VISE DevBridge", msg)
        self.assertIn("vise.ini", msg)

    def test_search_assets_categories(self) -> None:
        prop = vise_mcp.search_assets("prop_am_beach_bag_01a", category="prop", limit=5)
        self.assertGreaterEqual(prop["total_matches"], 1)
        beach = next(row for row in prop["results"] if row["extra"]["model"] == "prop_am_beach_bag_01a")
        self.assertEqual(beach["category"], "prop")
        self.assertEqual(beach["name"], "Beach Bag 01A")
        self.assertEqual(beach["hash"], "0x54D3A6BA1BF1A5F2")
        self.assertEqual(beach["extra"]["group"], "Beach & Water")

        weapon = vise_mcp.search_assets("Duke 1922", category="weapon")
        duke = next(
            row for row in weapon["results"] if row["name"] == "Duke 1922" and row["extra"].get("kind") == "catalog"
        )
        self.assertEqual(duke["hash"], "0x63701876")
        self.assertEqual(duke["extra"]["group"], "weap_cat_pistols")
        variant = vise_mcp.search_assets("Assassin Nipper", category="weapon")
        self.assertTrue(any(row["extra"].get("kind") == "variant" for row in variant["results"]))
        coil = vise_mcp.search_assets("F591E1D5", category="weapon")
        self.assertTrue(any(row["name"] == "Coil Shocker" for row in coil["results"]))

        vehicle = vise_mcp.search_assets("Obey Animus", category="vehicle")
        self.assertEqual(vehicle["results"][0]["extra"]["model"], "animus")
        self.assertEqual(vehicle["results"][0]["hash"], "0xDA58F0E6EFC40711")

        ped = vise_mcp.search_assets("ag_beu_player01_m_00", category="ped")
        self.assertEqual(ped["results"][0]["name"], "ag_beu_player01_m_00")
        self.assertEqual(ped["results"][0]["hash"], "0x682F75490EDA43FB")
        self.assertEqual(ped["results"][0]["extra"]["group"], "Player & Protagonists")

        anim = vise_mcp.search_assets("stand_dance_hiphop_high", category="anim")
        self.assertEqual(anim["results"][0]["name"], "Dance: Hip-Hop (High Energy)")
        self.assertEqual(anim["results"][0]["hash"], "0xA9227024")
        self.assertEqual(anim["results"][0]["extra"]["tag"], "DANCE")

        wardrobe = vise_mcp.search_assets("247 Big Chug", category="wardrobe")
        self.assertGreater(wardrobe["total_matches"], 0)
        self.assertTrue(any("247 Big Chug" in row["name"] for row in wardrobe["results"]))
        self.assertTrue(any("(Light Pink)" in row["name"] for row in wardrobe["results"]))

        native = vise_mcp.search_assets("ped::_send_signal_to_ped", category="natives")
        self.assertEqual(native["total_matches"], 1)
        self.assertEqual(native["results"][0]["name"], "PED::_SEND_SIGNAL_TO_PED")
        self.assertEqual(native["results"][0]["hash"], "0x78C7A7C05A6882F3")
        self.assertEqual(native["results"][0]["extra"]["namespace"], "PED")

        self.assertEqual(vise_mcp.search_assets("ag_beu_player01_m_00", category="weapon")["total_matches"], 0)
        everyone = vise_mcp.search_assets("PED::_SEND_SIGNAL_TO_PED", category="all", limit=5)
        self.assertGreaterEqual(everyone["total_matches"], 1)
        self.assertTrue(any(row["category"] == "natives" for row in everyone["results"]))

        bare = vise_mcp.search_assets("63701876", category="weapon")
        prefixed = vise_mcp.search_assets("0x63701876", category="weapon")
        upper = vise_mcp.search_assets("0X63701876", category="weapon")
        self.assertGreaterEqual(bare["total_matches"], 1)
        self.assertEqual(bare["total_matches"], prefixed["total_matches"])
        self.assertEqual(bare["total_matches"], upper["total_matches"])

    def test_search_assets_empty_query_and_limit(self) -> None:
        for query in ("", "   ", "\t\n"):
            empty = vise_mcp.search_assets(query, category="all", limit=25)
            self.assertEqual(empty["query"], "")
            self.assertEqual(empty["total_matches"], 0)
            self.assertEqual(empty["results"], [])

        missing = vise_mcp.search_assets("zzz_no_such_asset_qqq", category="all")
        self.assertEqual(missing["total_matches"], 0)
        self.assertEqual(missing["results"], [])

        with self.assertRaises(ValueError):
            vise_mcp.search_assets("duke", category="nope")

        wide = vise_mcp.search_assets("a", category="ped", limit=10**9)
        self.assertLessEqual(len(wide["results"]), 100)
        self.assertGreater(wide["total_matches"], len(wide["results"]))
        self.assertEqual(len(wide["results"]), 100)

        negative = vise_mcp.search_assets("Duke 1922", category="weapon", limit=-5)
        self.assertEqual(len(negative["results"]), 1)
        self.assertGreaterEqual(negative["total_matches"], 1)
        zero = vise_mcp.search_assets("Duke 1922", category="weapon", limit=0)
        self.assertEqual(len(zero["results"]), 1)
        self.assertGreaterEqual(zero["total_matches"], len(zero["results"]) or 1)

        res = self._call_tool(
            "vise_search_assets",
            {"query": "PED::_SEND_SIGNAL_TO_PED", "category": "natives", "limit": 5},
        )
        self.assertFalse(res["isError"])
        payload = json.loads(res["content"][0]["text"])
        self.assertEqual(payload["results"][0]["hash"], "0x78C7A7C05A6882F3")
        self.assertEqual(payload["category"], "natives")

        bad = self._call_tool("vise_search_assets", {"query": "x", "category": "nope"})
        self.assertTrue(bad["isError"])
        self.assertIn("Unknown asset category", bad["content"][0]["text"])

        omitted = self._call_tool("vise_search_assets", {})
        self.assertTrue(omitted["isError"])
        self.assertIn("query", omitted["content"][0]["text"])


# ---------------------------------------------------------------------------
# CLI (vise_debug.py) Tests
# ---------------------------------------------------------------------------


class TestViseDebugCli(unittest.TestCase):
    def setUp(self) -> None:
        self.mock = RunningMockServer(required_token="cli-token-123")
        self.mock.__enter__()

    def tearDown(self) -> None:
        self.mock.__exit__(None, None, None)

    def _run_cli(self, argv: list[str]) -> tuple[int, str, str]:
        out = io.StringIO()
        err = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = vise_debug.main(argv)
        return rc, out.getvalue(), err.getvalue()

    def test_all_online_subcommands(self) -> None:
        base = ["--url", self.mock.url, "--token", "cli-token-123"]

        # status (global flags BEFORE subcommand)
        rc, out, err = self._run_cli([*base, "status"])
        self.assertEqual(rc, 0, err)
        self.assertIn("ONLINE", out)
        self.assertIn("vise-luau", out)

        # status --json (global flags AFTER subcommand)
        rc, out, err = self._run_cli(["status", *base, "--json"])
        self.assertEqual(rc, 0, err)
        parsed = json.loads(out)
        self.assertEqual(parsed["health"]["build"], "1.0.2.1")
        self.assertEqual(len(parsed["plugins"]), 3)

        # screenshot
        with tempfile.TemporaryDirectory() as tmp:
            shot_file = pathlib.Path(tmp) / "shot.png"
            rc, out, err = self._run_cli(["screenshot", str(shot_file), "--max-width", "800", *base])
            self.assertEqual(rc, 0, err)
            self.assertIn("320x180", out)
            self.assertTrue(shot_file.is_file())
            self.assertTrue(shot_file.read_bytes().startswith(vise_mcp.PNG_SIGNATURE))

            # screenshot --json without file path
            rc, out, err = self._run_cli(["screenshot", "--format", "json", "--json", *base])
            self.assertEqual(rc, 0, err)
            shot_json = json.loads(out)
            self.assertEqual(shot_json["width"], 320)
            self.assertTrue(base64.b64decode(shot_json["base64"]).startswith(vise_mcp.PNG_SIGNATURE))

        # eval (inline + error)
        rc, out, err = self._run_cli(["eval", "return 1 + 1", *base])
        self.assertEqual(rc, 0, err)
        self.assertIn("hello from luau", out)

        rc, out, err = self._run_cli(["eval", "FAIL_TEST()", *base])
        self.assertEqual(rc, 1)
        self.assertIn("attempt to index nil", out)

        # eval --file
        with tempfile.TemporaryDirectory() as tmp:
            luau_file = pathlib.Path(tmp) / "probe.luau"
            luau_file.write_text("return 99", encoding="utf-8")
            rc, out, err = self._run_cli(["eval", "--file", str(luau_file), "--json", *base])
            self.assertEqual(rc, 0, err)
            self.assertTrue(json.loads(out)["ok"])

        # logs
        rc, out, err = self._run_cli(
            ["logs", "--since", "11", "--level", "warn", "--grep", "wave_test", "--limit", "50", *base]
        )
        self.assertEqual(rc, 0, err)
        self.assertIn("wave_test", out)
        self.assertNotIn("runtime error", out)

        # perf
        rc, out, err = self._run_cli(["perf", "--top", "2", "--sort", "hitch_count", *base])
        self.assertEqual(rc, 0, err)
        self.assertIn("plugin.vise-menu", out)

        # scripts
        rc, out, err = self._run_cli(["scripts", *base])
        self.assertEqual(rc, 0, err)
        self.assertIn("spawn_tools.luau", out)

        # reload
        rc, out, err = self._run_cli(["reload", *base])
        self.assertEqual(rc, 0, err)
        self.assertIn("Reloaded 2 script(s)", out)

        # doctor (online & healthy)
        rc, out, err = self._run_cli(["doctor", *base])
        self.assertEqual(rc, 0, err)
        self.assertIn("Reachable:  YES", out)
        self.assertIn("Auth:       OK", out)

    def test_crash_and_doctor_offline(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            _write_synthetic_crash_dir(root)
            (root / "vise.ini").write_text("[dev_bridge]\nenabled = false\nport = 19660\n", encoding="utf-8")

            # crash subcommand (works completely offline)
            rc, out, err = self._run_cli(["crash", "--game-dir", str(root)])
            self.assertEqual(rc, 0, err)
            self.assertIn("0xC0000005", out)
            self.assertIn("game_scarlett_master.exe+0x021365CF", out)

            rc, out, err = self._run_cli(["crash", "--game-dir", str(root), "--json"])
            self.assertEqual(rc, 0, err)
            report = json.loads(out)
            self.assertEqual(report["summary"]["exception_code"], "0xC0000005")
            self.assertEqual(report["summary"]["fault_module"], "game_scarlett_master.exe")
            self.assertEqual(report["summary"]["fault_rva"], "0x021365CF")

            # doctor offline -> exits 1 and prints exact vise.ini setup snippet
            closed_port = _find_unused_loopback_port()
            rc, out, err = self._run_cli(
                [
                    "doctor",
                    "--url",
                    f"http://127.0.0.1:{closed_port}",
                    "--timeout",
                    "0.6",
                    "--game-dir",
                    str(root),
                ]
            )
            self.assertEqual(rc, 1)
            self.assertIn("Reachable:  NO", out)
            self.assertIn("[dev_bridge]", out)
            self.assertIn("enabled = true", out)
            self.assertIn("port = 19660", out)
            self.assertIn("dev_bridge enabled=False", out)

            # doctor with bad token -> exits 1 and explains auth failure
            rc, out, err = self._run_cli(["doctor", "--url", self.mock.url, "--token", "wrong"])
            self.assertEqual(rc, 1)
            self.assertIn("Auth:       FAILED", out)

    def test_victory_bogdy_auto_discovery(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            local_app = pathlib.Path(tmp)
            ver_dir = local_app / "VIctoryBogdy" / "launcher" / "versions" / "v2.5.0"
            ver_dir.mkdir(parents=True)
            (local_app / "VIctoryBogdy" / "launcher" / "config.json").write_text(
                json.dumps({"selectedVersion": "v2.5.0"}), encoding="utf-8"
            )
            _write_synthetic_crash_dir(ver_dir)

            old_local = os.environ.get("LOCALAPPDATA")
            old_gdir = os.environ.get("VISE_GAME_DIR")
            try:
                os.environ["LOCALAPPDATA"] = str(local_app)
                os.environ.pop("VISE_GAME_DIR", None)
                report = vise_mcp.collect_crash_report()
                self.assertTrue(report["ok"])
                self.assertEqual(report["summary"]["exception_code"], "0xC0000005")
                self.assertIn("v2.5.0", report["crash_log"]["path"])
            finally:
                if old_local is None:
                    os.environ.pop("LOCALAPPDATA", None)
                else:
                    os.environ["LOCALAPPDATA"] = old_local
                if old_gdir is not None:
                    os.environ["VISE_GAME_DIR"] = old_gdir


if __name__ == "__main__":
    unittest.main(verbosity=2)
