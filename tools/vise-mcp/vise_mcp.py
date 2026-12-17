#!/usr/bin/env python3
"""VISE DevBridge MCP stdio server (zero external dependencies, Python 3.10+).

Connects Model Context Protocol (MCP) clients (Antigravity, Claude Code, Codex,
Cursor, Windsurf, and other stdio JSON-RPC 2.0 hosts) to a running GTA VI + VISE
session over the loopback-only VISE DevBridge HTTP API.

Environment variables:
  VISE_DEV_BRIDGE_URL   Base URL of DevBridge (default: http://127.0.0.1:19660)
  VISE_DEV_BRIDGE_PORT  Fallback port if VISE_DEV_BRIDGE_URL is unset (default: 19660)
  VISE_DEV_BRIDGE_TOKEN Optional bearer token matching [dev_bridge] token in vise.ini
  VISE_GAME_DIR         Optional runner/game directory for local crash & vise.log inspection
"""

from __future__ import annotations

import argparse
import base64
import dataclasses
import json
import os
import pathlib
import re
import socket
import struct
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from typing import Any, BinaryIO, Callable, Optional

SERVER_NAME = "vise-mcp"
SERVER_VERSION = "1.0.0"
DEFAULT_PORT = 19660
DEFAULT_URL = f"http://127.0.0.1:{DEFAULT_PORT}"
DEFAULT_TIMEOUT_S = 5.0
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"

SUPPORTED_PROTOCOL_VERSIONS = (
    "2025-06-18",
    "2025-03-26",
    "2024-11-05",
)
DEFAULT_PROTOCOL_VERSION = "2024-11-05"

VALID_LOG_LEVELS = ("trace", "debug", "info", "warn", "error")
VALID_PERF_SORTS = ("max_us", "p95_us", "avg_us", "hitch_count")

VISE_INI_SETUP_SNIPPET = """\
[dev_bridge]
enabled = true
port = 19660
token = ""
"""

# Known Windows NTSTATUS / SEH exception codes and POSIX signals.
EXCEPTION_CODE_NAMES: dict[str, str] = {
    "0xC0000005": "EXCEPTION_ACCESS_VIOLATION",
    "0xC0000006": "EXCEPTION_IN_PAGE_ERROR",
    "0xC000001D": "EXCEPTION_ILLEGAL_INSTRUCTION",
    "0xC000008C": "EXCEPTION_ARRAY_BOUNDS_EXCEEDED",
    "0xC000008D": "EXCEPTION_FLT_DENORMAL_OPERAND",
    "0xC000008E": "EXCEPTION_FLT_DIVIDE_BY_ZERO",
    "0xC0000090": "EXCEPTION_FLT_INVALID_OPERATION",
    "0xC0000091": "EXCEPTION_FLT_OVERFLOW",
    "0xC0000094": "EXCEPTION_INT_DIVIDE_BY_ZERO",
    "0xC0000095": "EXCEPTION_INT_OVERFLOW",
    "0xC0000096": "EXCEPTION_PRIV_INSTRUCTION",
    "0xC00000FD": "EXCEPTION_STACK_OVERFLOW",
    "0xC0000409": "STATUS_STACK_BUFFER_OVERRUN",
    "0xE06D7363": "MSVC_CPP_EXCEPTION",
    "0x80000003": "EXCEPTION_BREAKPOINT",
    "0x80000004": "EXCEPTION_SINGLE_STEP",
    "0x80000002": "EXCEPTION_DATATYPE_MISALIGNMENT",
}


# ---------------------------------------------------------------------------
# Configuration & Exceptions
# ---------------------------------------------------------------------------


def resolve_default_url() -> str:
    """Resolve default DevBridge base URL from environment variables."""
    env_url = os.environ.get("VISE_DEV_BRIDGE_URL", "").strip()
    if env_url:
        return env_url.rstrip("/")
    env_port = os.environ.get("VISE_DEV_BRIDGE_PORT", "").strip()
    if env_port.isdigit():
        return f"http://127.0.0.1:{env_port}"
    return DEFAULT_URL


def resolve_default_token() -> str:
    """Resolve optional DevBridge bearer token from environment."""
    return os.environ.get("VISE_DEV_BRIDGE_TOKEN", "").strip()


class DevBridgeError(RuntimeError):
    """Base error raised when communicating with VISE DevBridge."""


class DevBridgeOfflineError(DevBridgeError):
    """Raised when the DevBridge loopback server is unreachable."""


class DevBridgeAuthError(DevBridgeError):
    """Raised when DevBridge rejects authentication (HTTP 401/403)."""


class DevBridgeHttpError(DevBridgeError):
    """Raised on non-2xx HTTP responses from DevBridge."""

    def __init__(
        self,
        status_code: int,
        message: str,
        payload: Optional[dict[str, Any]] = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.payload = payload or {}


# ---------------------------------------------------------------------------
# PNG Utilities
# ---------------------------------------------------------------------------


def parse_png_dimensions(data: bytes) -> tuple[int, int]:
    """Extract (width, height) from a valid PNG byte buffer, or (0, 0)."""
    if len(data) < 24 or data[:8] != PNG_SIGNATURE:
        return 0, 0
    chunk_type = data[12:16]
    if chunk_type != b"IHDR":
        return 0, 0
    width, height = struct.unpack(">II", data[16:24])
    return int(width), int(height)


@dataclasses.dataclass(frozen=True)
class ScreenshotResult:
    """Captured live screenshot frame returned by GET /v1/screenshot."""

    png_bytes: bytes
    width: int
    height: int
    base64_data: str
    content_type: str = "image/png"


# ---------------------------------------------------------------------------
# Shared DevBridge HTTP Client
# ---------------------------------------------------------------------------


class DevBridgeClient:
    """Zero-dependency HTTP client for the VISE DevBridge v1 loopback protocol."""

    def __init__(
        self,
        base_url: Optional[str] = None,
        token: Optional[str] = None,
        timeout: float = DEFAULT_TIMEOUT_S,
    ) -> None:
        resolved_url = (base_url if base_url is not None else resolve_default_url()).strip()
        if not resolved_url:
            resolved_url = DEFAULT_URL
        if "://" not in resolved_url:
            resolved_url = f"http://{resolved_url}"
        self.base_url = resolved_url.rstrip("/")
        self.token = (token if token is not None else resolve_default_token()).strip()
        self.timeout = max(0.5, float(timeout))

    def _headers(self, extra: Optional[dict[str, str]] = None) -> dict[str, str]:
        headers: dict[str, str] = {
            "User-Agent": f"{SERVER_NAME}/{SERVER_VERSION}",
            "Accept": "application/json, image/png;q=0.9, */*;q=0.5",
        }
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        if extra:
            headers.update(extra)
        return headers

    def _request_raw(
        self,
        method: str,
        path: str,
        *,
        params: Optional[dict[str, Any]] = None,
        json_body: Optional[dict[str, Any]] = None,
        timeout: Optional[float] = None,
    ) -> tuple[int, dict[str, str], bytes]:
        url = f"{self.base_url}{path}"
        if params:
            filtered = {k: v for k, v in params.items() if v is not None}
            if filtered:
                url = f"{url}?{urllib.parse.urlencode(filtered)}"

        body_bytes: Optional[bytes] = None
        extra_headers: dict[str, str] = {}
        if json_body is not None:
            body_bytes = json.dumps(json_body, separators=(",", ":")).encode("utf-8")
            extra_headers["Content-Type"] = "application/json; charset=utf-8"

        req = urllib.request.Request(
            url,
            data=body_bytes,
            headers=self._headers(extra_headers),
            method=method,
        )
        eff_timeout = self.timeout if timeout is None else max(0.5, float(timeout))

        try:
            with urllib.request.urlopen(req, timeout=eff_timeout) as resp:
                status = int(resp.getcode() or 200)
                resp_headers = {k.lower(): v for k, v in resp.headers.items()}
                raw = resp.read()
                return status, resp_headers, raw
        except urllib.error.HTTPError as exc:
            status = int(exc.code)
            raw_err = b""
            try:
                raw_err = exc.read()
            except OSError:
                pass
            parsed_err: dict[str, Any] = {}
            err_detail = ""
            if raw_err:
                try:
                    decoded = json.loads(raw_err.decode("utf-8", errors="replace"))
                    if isinstance(decoded, dict):
                        parsed_err = decoded
                        err_detail = str(
                            decoded.get("error")
                            or decoded.get("message")
                            or decoded.get("detail")
                            or ""
                        ).strip()
                except json.JSONDecodeError:
                    err_detail = raw_err.decode("utf-8", errors="replace").strip()[:300]

            if status in (401, 403):
                hint = (
                    "DevBridge rejected authentication (HTTP "
                    f"{status}). Set VISE_DEV_BRIDGE_TOKEN or --token to match "
                    "[dev_bridge] token in vise.ini."
                )
                if err_detail:
                    hint = f"{hint} Server detail: {err_detail}"
                raise DevBridgeAuthError(hint) from exc

            msg = f"DevBridge HTTP {status} on {method} {path}"
            if err_detail:
                msg = f"{msg}: {err_detail}"
            elif status == 503:
                msg = (
                    f"{msg}: subsystem unavailable (check overlay_installed / "
                    "luau_eval_ready via /v1/health)"
                )
            raise DevBridgeHttpError(status, msg, parsed_err) from exc
        except (urllib.error.URLError, TimeoutError, socket.timeout, ConnectionError, OSError) as exc:
            reason = getattr(exc, "reason", exc)
            raise DevBridgeOfflineError(
                f"Cannot reach VISE DevBridge at {self.base_url} ({reason}). "
                "Make sure GTA VI + VISE is running and DevBridge is enabled "
                "in vise.ini ([dev_bridge] enabled = true) or via VISE_DEV_BRIDGE=1."
            ) from exc

    def _request_json(
        self,
        method: str,
        path: str,
        *,
        params: Optional[dict[str, Any]] = None,
        json_body: Optional[dict[str, Any]] = None,
        timeout: Optional[float] = None,
    ) -> dict[str, Any]:
        _, _, raw = self._request_raw(
            method, path, params=params, json_body=json_body, timeout=timeout
        )
        if not raw:
            return {"ok": True}
        try:
            data = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise DevBridgeError(
                f"DevBridge returned invalid JSON on {method} {path}: {exc}"
            ) from exc
        if not isinstance(data, dict):
            return {"ok": True, "data": data}
        return data

    def health(self) -> dict[str, Any]:
        return self._request_json("GET", "/v1/health")

    def plugins(self) -> dict[str, Any]:
        return self._request_json("GET", "/v1/plugins")

    def logs(
        self,
        *,
        since: int = 0,
        level: str = "info",
        limit: int = 200,
    ) -> dict[str, Any]:
        norm_level = level.strip().lower() or "info"
        if norm_level not in VALID_LOG_LEVELS:
            raise ValueError(
                f"Invalid log level {level!r}; expected one of: {', '.join(VALID_LOG_LEVELS)}"
            )
        clamped_since = max(0, int(since))
        clamped_limit = max(1, min(5000, int(limit)))
        return self._request_json(
            "GET",
            "/v1/logs",
            params={"since": clamped_since, "level": norm_level, "limit": clamped_limit},
        )

    def perf(self) -> dict[str, Any]:
        return self._request_json("GET", "/v1/perf")

    def scripts(self) -> dict[str, Any]:
        return self._request_json("GET", "/v1/scripts")

    def reload(self) -> dict[str, Any]:
        return self._request_json("POST", "/v1/reload", json_body={})

    def eval(self, code: str, *, timeout_ms: int = 2000) -> dict[str, Any]:
        if not isinstance(code, str) or not code.strip():
            raise ValueError("Luau 'code' must be a non-empty string.")
        clamped_ms = max(50, min(10000, int(timeout_ms)))
        http_timeout = max(self.timeout, (clamped_ms / 1000.0) + 3.0)
        return self._request_json(
            "POST",
            "/v1/eval",
            json_body={"code": code, "timeout_ms": clamped_ms},
            timeout=http_timeout,
        )

    def screenshot(
        self,
        *,
        max_width: int = 1280,
        fmt: str = "png",
    ) -> ScreenshotResult:
        clamped_w = max(64, min(7680, int(max_width)))
        norm_fmt = fmt.strip().lower() or "png"
        if norm_fmt not in ("png", "json"):
            raise ValueError(f"Unsupported screenshot format {fmt!r}; expected 'png' or 'json'.")

        _, headers, raw = self._request_raw(
            "GET",
            "/v1/screenshot",
            params={"max_width": clamped_w, "format": norm_fmt},
            timeout=max(self.timeout, 8.0),
        )
        ctype = headers.get("content-type", "").lower()

        if norm_fmt == "json" or "application/json" in ctype:
            try:
                payload = json.loads(raw.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                raise DevBridgeError(f"Invalid JSON screenshot payload: {exc}") from exc
            if not isinstance(payload, dict) or not payload.get("base64"):
                err = payload.get("error") if isinstance(payload, dict) else "missing base64"
                raise DevBridgeError(f"Screenshot failed: {err}")
            b64 = str(payload["base64"]).strip()
            try:
                png_bytes = base64.b64decode(b64, validate=True)
            except Exception as exc:
                raise DevBridgeError(f"Invalid base64 PNG data from DevBridge: {exc}") from exc
            if not png_bytes.startswith(PNG_SIGNATURE):
                raise DevBridgeError("Decoded screenshot bytes are not a valid PNG image.")
            ihdr_w, ihdr_h = parse_png_dimensions(png_bytes)
            width = int(payload.get("width") or ihdr_w)
            height = int(payload.get("height") or ihdr_h)
            return ScreenshotResult(
                png_bytes=png_bytes,
                width=width,
                height=height,
                base64_data=b64,
                content_type="image/png",
            )

        if not raw.startswith(PNG_SIGNATURE):
            raise DevBridgeError(
                f"Expected PNG image bytes from /v1/screenshot, got {len(raw)} bytes "
                f"(content-type: {ctype or 'unknown'})."
            )
        ihdr_w, ihdr_h = parse_png_dimensions(raw)
        hdr_w = headers.get("x-vise-width", "")
        hdr_h = headers.get("x-vise-height", "")
        width = int(hdr_w) if hdr_w.isdigit() else ihdr_w
        height = int(hdr_h) if hdr_h.isdigit() else ihdr_h
        b64 = base64.b64encode(raw).decode("ascii")
        return ScreenshotResult(
            png_bytes=raw,
            width=width,
            height=height,
            base64_data=b64,
            content_type="image/png",
        )


# ---------------------------------------------------------------------------
# Luau Inspection Snippets (verified GTA VI 1.0.2.1 natives & VISE Luau API)
# ---------------------------------------------------------------------------


def _luau_quote(value: str) -> str:
    """Safely serialize a Python string as a Luau double-quoted string literal."""
    escaped = (
        value.replace("\\", "\\\\")
        .replace('"', '\\"')
        .replace("\n", "\\n")
        .replace("\r", "\\r")
        .replace("\t", "\\t")
        .replace("\0", "\\0")
    )
    return f'"{escaped}"'


def _luau_hash_or_str(value: str | int) -> str:
    """Serialize a dict/clip identifier (string name, 0x hex string, or u32 int) for Luau."""
    if isinstance(value, int) and not isinstance(value, bool):
        return str(value)
    text = str(value).strip()
    if re.fullmatch(r"0[xX][0-9A-Fa-f]{1,8}", text):
        return str(int(text, 16))
    return _luau_quote(text)


def build_inspect_player_luau() -> str:
    """Build a compact Luau snippet that inspects the local player ped safely."""
    return """\
local ok_mod, mod = pcall(require, "debug_inspect")
if ok_mod and type(mod) == "table" and type(mod.player) == "function" then
    local ok_p, res = pcall(mod.player)
    if ok_p and type(res) == "table" then
        return res
    end
end
local ok_ped, ped = pcall(vise.native.call, "PLAYER::PLAYER_PED_ID", "->h")
if not ok_ped or ped == nil then
    return { available = false, error = tostring(ped) }
end
local ok_ex, exists = pcall(vise.native.call, "ENTITY::DOES_ENTITY_EXIST", "h->b", ped)
if not ok_ex or not exists then
    return { available = false, exists = false }
end
local ok_c, x, y, z = pcall(vise.native.call, "ENTITY::GET_ENTITY_COORDS", "h,b->v3", ped, true)
local ok_hdg, heading = pcall(vise.native.call, "ENTITY::GET_ENTITY_HEADING", "h->f32", ped)
local ok_m, model = pcall(vise.native.call, "ENTITY::GET_ENTITY_MODEL", "h->u64", ped)
local ok_hp, health = pcall(vise.native.call, "ENTITY::GET_ENTITY_HEALTH", "h->i32", ped)
local ok_mhp, max_health = pcall(vise.native.call, "ENTITY::GET_ENTITY_MAX_HEALTH", "h->i32", ped)
local ok_d, dead = pcall(vise.native.call, "ENTITY::IS_ENTITY_DEAD", "h->b", ped)
local ok_w, wanted = pcall(vise.native.call, "PLAYER::GET_PLAYER_WANTED_LEVEL", "h->i32", ped)
local ok_iv, in_veh = pcall(vise.native.call, "PED::IS_PED_IN_ANY_VEHICLE", "h,b,b,b->b", ped, true, false, false)
local veh_info = nil
if ok_iv and in_veh then
    local ok_v, veh = pcall(vise.native.call, "PED::GET_VEHICLE_PED_IS_USING", "h,b->h", ped, false)
    if ok_v and veh ~= nil then
        local ok_ve, v_exists = pcall(vise.native.call, "ENTITY::DOES_ENTITY_EXIST", "h->b", veh)
        if ok_ve and v_exists then
            local ok_vm, v_model = pcall(vise.native.call, "ENTITY::GET_ENTITY_MODEL", "h->u64", veh)
            veh_info = {
                exists = true,
                model = if ok_vm then v_model else nil,
            }
        end
    end
end
return {
    available = true,
    exists = true,
    coords = if ok_c then { x = x, y = y, z = z } else nil,
    heading = if ok_hdg then heading else nil,
    model = if ok_m then model else nil,
    health = if ok_hp then health else nil,
    max_health = if ok_mhp then max_health else nil,
    alive = if ok_d then (not dead) else nil,
    wanted_level = if ok_w then wanted else nil,
    in_vehicle = if ok_iv then in_veh else false,
    vehicle = veh_info,
}
"""


def build_inspect_anim_luau(
    dict_name: Optional[str | int] = None,
    clip_name: Optional[str | int] = None,
) -> str:
    """Build a compact Luau snippet inspecting animation dict/clip state & custom packs."""
    dict_expr = _luau_hash_or_str(dict_name) if dict_name is not None and str(dict_name).strip() != "" else "nil"
    clip_expr = _luau_hash_or_str(clip_name) if clip_name is not None and str(clip_name).strip() != "" else "nil"
    return f"""\
local dict_arg = {dict_expr}
local clip_arg = {clip_expr}
if dict_arg ~= nil and clip_arg ~= nil then
    local ok_mod, mod = pcall(require, "debug_inspect")
    if ok_mod and type(mod) == "table" and type(mod.anim) == "function" then
        local ok_a, res = pcall(mod.anim, dict_arg, clip_arg)
        if ok_a and type(res) == "table" then
            return res
        end
    end
end
if type(vise.anim) ~= "table" then
    return {{ available = false, error = "vise.anim API unavailable" }}
end
local out = {{
    available = true,
    dict = dict_arg,
    clip = clip_arg,
    pose_available = false,
    custom_packs = {{}},
}}
if type(vise.anim.pose) == "table" and type(vise.anim.pose.is_available) == "function" then
    local ok_p, avail = pcall(vise.anim.pose.is_available)
    out.pose_available = if ok_p then (avail == true) else false
end
if type(vise.anim.list_custom) == "function" then
    local ok_lc, packs = pcall(vise.anim.list_custom)
    if ok_lc and type(packs) == "table" then
        out.custom_packs = packs
        out.custom_pack_count = #packs
    end
end
if dict_arg ~= nil then
    local ok_h, h = pcall(vise.anim.hash, dict_arg)
    if ok_h then out.dict_hash = h end
    local ok_ex, exists = pcall(vise.anim.dict_exists, dict_arg)
    if ok_ex then out.dict_exists = exists end
    local ok_ld, loaded = pcall(vise.anim.has_dict_loaded, dict_arg)
    if ok_ld then out.has_dict_loaded = loaded end
    if clip_arg ~= nil then
        local ok_ch, ch = pcall(vise.anim.hash, clip_arg)
        if ok_ch then out.clip_hash = ch end
        local ok_ped, ped = pcall(vise.native.call, "PLAYER::PLAYER_PED_ID", "->h")
        if ok_ped and ped ~= nil then
            local ok_pl, playing = pcall(vise.anim.is_playing, ped, dict_arg, clip_arg)
            if ok_pl then out.is_playing = playing end
        end
    end
end
return out
"""


# ---------------------------------------------------------------------------
# Local Crash Log & vise.log Discovery / Parsing (works offline!)
# ---------------------------------------------------------------------------

RE_EXCEPTION_CODE = re.compile(
    r"(?:exception[_\s-]*code|code|status)\s*[:=]\s*(0x[0-9A-Fa-f]{8})\b"
    r"|\b(0x(?:C000|8000|E06D)[0-9A-Fa-f]{4})\b",
    re.IGNORECASE,
)
RE_SIGNAL = re.compile(r"\b(SIGSEGV|SIGABRT|SIGILL|SIGBUS|SIGFPE|SIGTRAP)\b")
RE_MODULE_RVA = re.compile(
    r"\b([A-Za-z0-9_.\-]+\.(?:exe|dll|asi|so))\s*\+\s*(0x[0-9A-Fa-f]{1,16})\b",
    re.IGNORECASE,
)
RE_MODULE_AND_RVA_FIELDS = re.compile(
    r"module\s*=\s*['\"]?([^'\"\s,;]+)['\"]?[^\n]*?\brva\s*=\s*(0x[0-9A-Fa-f]{1,16})",
    re.IGNORECASE,
)
RE_FAULT_IP = re.compile(
    r"\b(?:fault[_\s-]*ip|exception[_\s-]*address|rip|pc)\s*[:=]\s*(0x[0-9A-Fa-f]{6,16})\b",
    re.IGNORECASE,
)
RE_FAULT_ADDR = re.compile(
    r"\b(?:fault[_\s-]*addr(?:ess)?|access(?:ing)?\s+(?:read|write|execute)\s+at)\s*[:=]?\s*(0x[0-9A-Fa-f]{1,16})\b",
    re.IGNORECASE,
)
RE_ACCESS_TYPE = re.compile(
    r"\b(read|write|execute|dep)\s+(?:access\s+)?(?:violation|at)\s+(0x[0-9A-Fa-f]{1,16})\b",
    re.IGNORECASE,
)
RE_STACK_LINE = re.compile(
    r"^\s*(?:#\d+\b|\[\d+\]\s|0x[0-9A-Fa-f]{8,16}\b.*(?:\+0x|!)|frame\s+\d+)",
    re.IGNORECASE,
)
RE_LOG_ERROR_LINE = re.compile(
    r"\[(?:ERROR|FATAL|CRASH|FAULT)\]|exception|access violation|segfault|unhandled|faulted",
    re.IGNORECASE,
)


def discover_game_dirs(explicit_dir: Optional[str] = None) -> list[pathlib.Path]:
    """Return ordered candidate runner/game directories for crash & vise.log discovery."""
    candidates: list[pathlib.Path] = []
    seen: set[str] = set()

    def _add(p: pathlib.Path) -> None:
        try:
            resolved = p.expanduser().resolve()
        except OSError:
            return
        key = str(resolved).lower() if os.name == "nt" else str(resolved)
        if key not in seen and resolved.is_dir():
            seen.add(key)
            candidates.append(resolved)

    if explicit_dir and explicit_dir.strip():
        _add(pathlib.Path(explicit_dir.strip()))
        return candidates

    env_dir = os.environ.get("VISE_GAME_DIR", "").strip()
    if env_dir:
        _add(pathlib.Path(env_dir))

    # Standard VIctory-Bogdy launcher version directories on Windows.
    local_app_data = os.environ.get("LOCALAPPDATA", "").strip()
    if local_app_data:
        bogdy_root = pathlib.Path(local_app_data) / "VIctoryBogdy" / "launcher"
        versions_dir = bogdy_root / "versions"
        config_path = bogdy_root / "config.json"
        if config_path.is_file():
            try:
                cfg = json.loads(config_path.read_text(encoding="utf-8", errors="replace"))
                selected = (
                    cfg.get("selectedVersion")
                    or cfg.get("selected_version")
                    or cfg.get("activeVersion")
                    or ""
                )
                if isinstance(selected, str) and selected.strip():
                    _add(versions_dir / selected.strip())
            except (OSError, json.JSONDecodeError):
                pass
        if versions_dir.is_dir():
            try:
                version_subdirs = [d for d in versions_dir.iterdir() if d.is_dir()]
                version_subdirs.sort(key=lambda d: d.stat().st_mtime, reverse=True)
                for subdir in version_subdirs:
                    _add(subdir)
            except OSError:
                pass
        _add(bogdy_root)

    # Check common Linux / Proton runner locations & CWD.
    home = pathlib.Path.home()
    for rel in (
        pathlib.Path.cwd(),
        home / "Games",
        home / ".local" / "share" / "VIctoryBogdy" / "launcher",
    ):
        if (rel / "vise.log").is_file() or (rel / "vise.ini").is_file():
            _add(rel)

    return candidates


def _find_newest_file(
    search_dirs: list[pathlib.Path],
    patterns: tuple[str, ...],
    *,
    exclude_names: frozenset[str] = frozenset(),
) -> Optional[pathlib.Path]:
    """Find the most recently modified file matching any glob pattern across search dirs."""
    matches: list[pathlib.Path] = []
    subdirs = ("", "logs", "crashes", "crash", "mods")
    for base in search_dirs:
        for sub in subdirs:
            folder = base / sub if sub else base
            if not folder.is_dir():
                continue
            for pat in patterns:
                try:
                    for fp in folder.glob(pat):
                        if fp.is_file() and fp.name.lower() not in exclude_names:
                            matches.append(fp)
                except OSError:
                    continue
    if not matches:
        return None
    matches.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    return matches[0]


def parse_crash_text(text: str, *, tail_lines: int = 60) -> dict[str, Any]:
    """Extract exception code, faulting module/RVA, fault IP, stack frames, and tail lines."""
    lines = text.splitlines()
    exception_code: Optional[str] = None
    exception_name: Optional[str] = None
    fault_module: Optional[str] = None
    fault_rva: Optional[str] = None
    fault_ip: Optional[str] = None
    fault_address: Optional[str] = None
    access_type: Optional[str] = None
    stack_frames: list[str] = []
    error_highlights: list[str] = []

    for line in lines:
        if exception_code is None:
            m_code = RE_EXCEPTION_CODE.search(line)
            if m_code:
                raw_code = (m_code.group(1) or m_code.group(2)).upper()
                norm_code = "0x" + raw_code[2:]
                exception_code = norm_code
                exception_name = EXCEPTION_CODE_NAMES.get(norm_code)
            else:
                m_sig = RE_SIGNAL.search(line)
                if m_sig:
                    exception_code = m_sig.group(1)
                    exception_name = m_sig.group(1)

        if fault_module is None or fault_rva is None:
            m_mr = RE_MODULE_RVA.search(line)
            if m_mr:
                fault_module = m_mr.group(1)
                fault_rva = "0x" + m_mr.group(2)[2:].upper()
            else:
                m_fields = RE_MODULE_AND_RVA_FIELDS.search(line)
                if m_fields:
                    fault_module = m_fields.group(1)
                    fault_rva = "0x" + m_fields.group(2)[2:].upper()

        if fault_ip is None:
            m_ip = RE_FAULT_IP.search(line)
            if m_ip:
                fault_ip = "0x" + m_ip.group(1)[2:].upper()

        if access_type is None:
            m_acc = RE_ACCESS_TYPE.search(line)
            if m_acc:
                access_type = m_acc.group(1).lower()
                fault_address = "0x" + m_acc.group(2)[2:].upper()
        if fault_address is None:
            m_fa = RE_FAULT_ADDR.search(line)
            if m_fa:
                fault_address = "0x" + m_fa.group(1)[2:].upper()

        if RE_STACK_LINE.match(line) and len(stack_frames) < 32:
            stack_frames.append(line.strip())

        if RE_LOG_ERROR_LINE.search(line):
            error_highlights.append(line.strip())

    clamped_tail = max(5, min(500, int(tail_lines)))
    return {
        "line_count": len(lines),
        "exception_code": exception_code,
        "exception_name": exception_name,
        "fault_module": fault_module,
        "fault_rva": fault_rva,
        "fault_ip": fault_ip,
        "access_type": access_type,
        "fault_address": fault_address,
        "stack_frames": stack_frames,
        "error_highlights": error_highlights[-25:],
        "tail": lines[-clamped_tail:],
    }


def _file_meta(path: pathlib.Path) -> dict[str, Any]:
    st = path.stat()
    mtime_iso = datetime.fromtimestamp(st.st_mtime, tz=timezone.utc).strftime(
        "%Y-%m-%dT%H:%M:%SZ"
    )
    return {
        "path": str(path),
        "size_bytes": st.st_size,
        "modified_utc": mtime_iso,
    }


def collect_crash_report(
    game_dir: Optional[str] = None,
    *,
    tail_lines: int = 60,
) -> dict[str, Any]:
    """Locate and parse the newest VISE/runner crash log and vise.log."""
    dirs = discover_game_dirs(game_dir)
    if not dirs:
        return {
            "ok": False,
            "error": (
                "No game/runner directory found. Pass game_dir or set VISE_GAME_DIR "
                "to the folder containing vise.log / crash logs."
            ),
            "searched_dirs": [game_dir] if game_dir else [],
            "crash_log": None,
            "vise_log": None,
        }

    crash_patterns = (
        "vise_crash*.log",
        "vise_crash*.txt",
        "*crash*.log",
        "*crash*.txt",
        "exception*.log",
        "fault*.log",
        "minidump*.txt",
    )
    crash_file = _find_newest_file(dirs, crash_patterns, exclude_names=frozenset({"vise.log"}))
    vise_log_file = _find_newest_file(dirs, ("vise.log",))

    crash_section: Optional[dict[str, Any]] = None
    if crash_file is not None:
        text = crash_file.read_text(encoding="utf-8", errors="replace")
        crash_section = {**_file_meta(crash_file), **parse_crash_text(text, tail_lines=tail_lines)}

    vise_section: Optional[dict[str, Any]] = None
    if vise_log_file is not None:
        text = vise_log_file.read_text(encoding="utf-8", errors="replace")
        vise_section = {**_file_meta(vise_log_file), **parse_crash_text(text, tail_lines=tail_lines)}

    # Build top-level summary preferring dedicated crash log, falling back to vise.log.
    primary = crash_section or vise_section or {}
    fallback = vise_section or {}
    summary = {
        "exception_code": primary.get("exception_code") or fallback.get("exception_code"),
        "exception_name": primary.get("exception_name") or fallback.get("exception_name"),
        "fault_module": primary.get("fault_module") or fallback.get("fault_module"),
        "fault_rva": primary.get("fault_rva") or fallback.get("fault_rva"),
        "fault_ip": primary.get("fault_ip") or fallback.get("fault_ip"),
        "access_type": primary.get("access_type") or fallback.get("access_type"),
        "fault_address": primary.get("fault_address") or fallback.get("fault_address"),
        "stack_frames": primary.get("stack_frames") or fallback.get("stack_frames") or [],
    }

    return {
        "ok": (crash_section is not None or vise_section is not None),
        "searched_dirs": [str(d) for d in dirs],
        "summary": summary,
        "crash_log": crash_section,
        "vise_log": vise_section,
    }


# ---------------------------------------------------------------------------
# Human-Readable Formatters (shared by MCP text blocks & CLI)
# ---------------------------------------------------------------------------


def format_status(health: dict[str, Any], plugins_data: Optional[dict[str, Any]]) -> str:
    lines = [
        f"VISE DevBridge: {'ONLINE' if health.get('ok', True) else 'DEGRADED'}",
        f"  Version:      {health.get('vise_version', 'unknown')} (build {health.get('build', 'unknown')})",
        f"  FPS / Ticks:  {health.get('fps', 0)} FPS | ticks={health.get('tick_count', 0)} | uptime_ms={health.get('uptime_ms', 0)}",
        f"  Subsystems:   game_thread={health.get('game_thread_ready')} | overlay={health.get('overlay_installed')} | luau_eval={health.get('luau_eval_ready')}",
    ]
    plugins_list = (plugins_data or {}).get("plugins")
    if isinstance(plugins_list, list):
        lines.append(f"  Plugins ({len(plugins_list)}):")
        for p in plugins_list:
            if isinstance(p, dict):
                state = "loaded" if p.get("loaded", True) else "unloaded"
                lines.append(
                    f"    - {p.get('name', '?')} v{p.get('version', '?')} [{state}]"
                )
    else:
        lines.append(f"  Plugin count: {health.get('plugin_count', 0)}")
    return "\n".join(lines)


def format_logs(
    data: dict[str, Any],
    *,
    grep: Optional[str] = None,
) -> tuple[str, dict[str, Any]]:
    raw_entries = data.get("entries") or []
    entries: list[dict[str, Any]] = [e for e in raw_entries if isinstance(e, dict)]
    pattern: Optional[re.Pattern[str]] = None
    if grep:
        try:
            pattern = re.compile(grep, re.IGNORECASE)
        except re.error as exc:
            raise ValueError(f"Invalid grep regex {grep!r}: {exc}") from exc
        entries = [
            e
            for e in entries
            if pattern.search(str(e.get("message", "")))
            or pattern.search(str(e.get("level", "")))
        ]

    next_seq = data.get("next_seq", 0)
    header = f"VISE Logs ({len(entries)} shown, next_seq={next_seq}"
    if grep:
        header += f", grep={grep!r}"
    header += ")"
    lines = [header]
    for e in entries:
        seq = e.get("seq", "?")
        ts = e.get("timestamp_ms", 0)
        lvl = str(e.get("level", "INFO")).upper()
        msg = str(e.get("message", ""))
        lines.append(f"[{seq}] [{ts}ms] [{lvl}] {msg}")
    filtered_payload = {
        "ok": bool(data.get("ok", True)),
        "next_seq": next_seq,
        "matched_count": len(entries),
        "total_fetched": len(raw_entries),
        "entries": entries,
    }
    return "\n".join(lines), filtered_payload


def format_perf(
    data: dict[str, Any],
    *,
    top: int = 15,
    sort_by: str = "max_us",
) -> str:
    if sort_by not in VALID_PERF_SORTS:
        raise ValueError(
            f"Invalid sort_by {sort_by!r}; expected one of: {', '.join(VALID_PERF_SORTS)}"
        )
    lines = [
        "VISE Frame & Plugin Performance Budget:",
        f"  Frames:        {data.get('frames', 0)}",
        f"  Last frame:    {data.get('last_frame_us', 0)} us",
        f"  Hitches:       {data.get('frame_hitch_count', 0)} (severe: {data.get('frame_severe_count', 0)})",
    ]
    last_hitch = data.get("last_hitch")
    if last_hitch:
        lines.append(f"  Last hitch:    {last_hitch}")

    scopes = [s for s in (data.get("scopes") or []) if isinstance(s, dict)]
    scopes.sort(key=lambda s: float(s.get(sort_by, 0) or 0), reverse=True)
    shown = scopes[: max(1, int(top))]
    if shown:
        lines.append(f"  Top scopes (sorted by {sort_by}):")
        lines.append(
            f"    {'Scope':<32} {'Avg(us)':>9} {'P95(us)':>9} {'Max(us)':>9} {'Hitches':>8} {'Samples':>8}"
        )
        for s in shown:
            name = str(s.get("name", "?"))[:32]
            avg_us = s.get("avg_us", 0)
            p95_us = s.get("p95_us", 0)
            max_us = s.get("max_us", 0)
            hitches = s.get("hitch_count", 0)
            samples = s.get("sample_count", 0)
            lines.append(
                f"    {name:<32} {avg_us:>9} {p95_us:>9} {max_us:>9} {hitches:>8} {samples:>8}"
            )
    else:
        lines.append("  No perf scopes recorded yet.")
    return "\n".join(lines)


def format_scripts(data: dict[str, Any]) -> str:
    scripts = [s for s in (data.get("scripts") or []) if isinstance(s, dict)]
    lines = [f"VISE Luau Scripts ({len(scripts)}):"]
    for s in scripts:
        status = "active" if s.get("active", False) else "inactive"
        mem = s.get("memory_bytes", 0)
        line = f"  - {s.get('name', '?')} [{status}] ({mem} B) :: {s.get('path', '')}"
        last_err = str(s.get("last_error") or "").strip()
        if last_err:
            line += f"\n      last_error: {last_err}"
        lines.append(line)
    if not scripts:
        lines.append("  (none)")
    return "\n".join(lines)


def format_eval(data: dict[str, Any]) -> str:
    ok = bool(data.get("ok", False))
    elapsed = data.get("elapsed_ms", 0)
    lines = [f"Luau Eval: {'OK' if ok else 'ERROR'} ({elapsed} ms)"]
    prints = data.get("prints") or []
    if prints:
        lines.append("Prints:")
        for p in prints:
            lines.append(f"  {p}")
    if ok:
        lines.append("Result:")
        lines.append(json.dumps(data.get("result"), indent=2, ensure_ascii=False))
    else:
        lines.append(f"Error: {data.get('error', 'unknown error')}")
    return "\n".join(lines)


def format_crash_report(report: dict[str, Any]) -> str:
    if not report.get("ok"):
        return str(report.get("error") or "No crash logs or vise.log found.")
    summary = report.get("summary") or {}
    lines = ["VISE Crash & Log Diagnostic Report:"]
    exc_code = summary.get("exception_code")
    exc_name = summary.get("exception_name")
    if exc_code:
        label = f"{exc_code} ({exc_name})" if exc_name and exc_name != exc_code else exc_code
        lines.append(f"  Exception:     {label}")
    if summary.get("fault_module") or summary.get("fault_rva"):
        mod = summary.get("fault_module") or "unknown"
        rva = summary.get("fault_rva") or "?"
        lines.append(f"  Faulting RVA:  {mod}+{rva}")
    if summary.get("fault_ip"):
        lines.append(f"  Fault IP:      {summary['fault_ip']}")
    if summary.get("fault_address"):
        acc = summary.get("access_type") or "access"
        lines.append(f"  Fault Address: {acc} @ {summary['fault_address']}")

    crash_log = report.get("crash_log")
    if isinstance(crash_log, dict):
        lines.append(
            f"  Crash Log:     {crash_log['path']} "
            f"({crash_log['size_bytes']} B, {crash_log['modified_utc']})"
        )
    else:
        lines.append("  Crash Log:     (none found)")

    vise_log = report.get("vise_log")
    if isinstance(vise_log, dict):
        lines.append(
            f"  vise.log:      {vise_log['path']} "
            f"({vise_log['size_bytes']} B, {vise_log['modified_utc']})"
        )
    else:
        lines.append("  vise.log:      (none found)")

    frames = summary.get("stack_frames") or []
    if frames:
        lines.append("Stack Frames:")
        for f in frames[:16]:
            lines.append(f"  {f}")

    if isinstance(crash_log, dict) and crash_log.get("tail"):
        lines.append("--- Crash Log Tail ---")
        lines.extend(crash_log["tail"][-30:])

    if isinstance(vise_log, dict):
        errs = vise_log.get("error_highlights") or []
        if errs:
            lines.append("--- vise.log Error/Fault Highlights ---")
            lines.extend(errs[-15:])
        tail = vise_log.get("tail") or []
        if tail:
            lines.append("--- vise.log Tail ---")
            lines.extend(tail[-25:])

    return "\n".join(lines)


# ---------------------------------------------------------------------------
# MCP Tool Registry & Dispatch
# ---------------------------------------------------------------------------

TOOL_DEFINITIONS: list[dict[str, Any]] = [
    {
        "name": "vise_status",
        "description": (
            "Check live GTA VI + VISE DevBridge health (version, build, FPS, tick count, "
            "game thread, DX12 overlay, Luau eval readiness) and list loaded plugins."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {},
            "additionalProperties": False,
        },
    },
    {
        "name": "vise_screenshot",
        "description": (
            "Capture a live screenshot from GTA VI's DX12 swapchain and return it as a PNG "
            "image block (plus dimensions) so multimodal agents can inspect the game frame."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "max_width": {
                    "type": "integer",
                    "description": "Maximum output width in pixels (default 1280).",
                    "default": 1280,
                    "minimum": 64,
                    "maximum": 7680,
                },
                "save_path": {
                    "type": "string",
                    "description": "Optional local file path to save the captured PNG.",
                },
                "format": {
                    "type": "string",
                    "enum": ["png", "json"],
                    "description": "Transport wire format from DevBridge (default 'png').",
                    "default": "png",
                },
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "vise_eval",
        "description": (
            "Evaluate a Luau expression or multi-line script safely on GTA VI's script tick "
            "thread. Returns serialized JSON result, captured print() lines, and any error."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "code": {
                    "type": "string",
                    "description": "Luau expression or chunk to execute on the game thread.",
                },
                "timeout_ms": {
                    "type": "integer",
                    "description": "Execution timeout in milliseconds (50..10000, default 2000).",
                    "default": 2000,
                    "minimum": 50,
                    "maximum": 10000,
                },
            },
            "required": ["code"],
            "additionalProperties": False,
        },
    },
    {
        "name": "vise_logs",
        "description": (
            "Read live VISE host/plugin/Luau logs from the in-memory ring buffer, with "
            "cursor-based pagination (since), minimum level filter, and optional regex grep."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "since": {
                    "type": "integer",
                    "description": "Return log entries with seq >= since (default 0).",
                    "default": 0,
                    "minimum": 0,
                },
                "level": {
                    "type": "string",
                    "enum": list(VALID_LOG_LEVELS),
                    "description": "Minimum log level to include (default 'info').",
                    "default": "info",
                },
                "limit": {
                    "type": "integer",
                    "description": "Maximum number of log entries to return (default 200).",
                    "default": 200,
                    "minimum": 1,
                    "maximum": 5000,
                },
                "grep": {
                    "type": "string",
                    "description": "Optional case-insensitive regex filter applied to messages.",
                },
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "vise_perf",
        "description": (
            "Inspect VISE frame timing, hitch counts, and top per-plugin/subsystem "
            "performance budget offenders."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "top": {
                    "type": "integer",
                    "description": "Number of top offending scopes to list (default 15).",
                    "default": 15,
                    "minimum": 1,
                    "maximum": 200,
                },
                "sort_by": {
                    "type": "string",
                    "enum": list(VALID_PERF_SORTS),
                    "description": "Metric to sort scopes by (default 'max_us').",
                    "default": "max_us",
                },
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "vise_scripts",
        "description": "List all active and watched Luau mod scripts, memory usage, and errors.",
        "inputSchema": {
            "type": "object",
            "properties": {},
            "additionalProperties": False,
        },
    },
    {
        "name": "vise_reload",
        "description": "Trigger an immediate hot-reload of watched Luau scripts in VISE.",
        "inputSchema": {
            "type": "object",
            "properties": {},
            "additionalProperties": False,
        },
    },
    {
        "name": "vise_inspect_player",
        "description": (
            "Inspect the live local player ped (coords, heading, 64-bit model hash, health, "
            "max health, alive state, wanted level, and current vehicle) via Luau eval."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "timeout_ms": {
                    "type": "integer",
                    "description": "Eval timeout in milliseconds (default 2000).",
                    "default": 2000,
                    "minimum": 50,
                    "maximum": 10000,
                },
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "vise_inspect_anim",
        "description": (
            "Inspect animation dictionary existence, load state, active clip playback on "
            "the player ped, pose override service availability, and custom streamed .zcd packs."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "dict": {
                    "type": ["string", "integer"],
                    "description": "Animation dictionary name or 32-bit hash (e.g. '0x374F036A').",
                },
                "clip": {
                    "type": ["string", "integer"],
                    "description": "Optional animation clip name or 32-bit hash.",
                },
                "timeout_ms": {
                    "type": "integer",
                    "description": "Eval timeout in milliseconds (default 2000).",
                    "default": 2000,
                    "minimum": 50,
                    "maximum": 10000,
                },
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "vise_crash_report",
        "description": (
            "Locate the newest VISE/runner crash log and vise.log on disk (works even when "
            "the game is offline/crashed) and extract exception code, faulting module+RVA, "
            "stack frames, and recent log tail."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "game_dir": {
                    "type": "string",
                    "description": "Optional runner/game directory override (else VISE_GAME_DIR or auto-discovered).",
                },
                "tail_lines": {
                    "type": "integer",
                    "description": "Number of tail lines to include (default 60).",
                    "default": 60,
                    "minimum": 5,
                    "maximum": 500,
                },
            },
            "additionalProperties": False,
        },
    },
]


class ViseMcpServer:
    """JSON-RPC 2.0 MCP server exposing VISE DevBridge tools over stdio."""

    def __init__(
        self,
        client: DevBridgeClient,
        *,
        default_game_dir: Optional[str] = None,
    ) -> None:
        self.client = client
        self.default_game_dir = default_game_dir
        self._tool_handlers: dict[str, Callable[[dict[str, Any]], dict[str, Any]]] = {
            "vise_status": self._tool_status,
            "vise_screenshot": self._tool_screenshot,
            "vise_eval": self._tool_eval,
            "vise_logs": self._tool_logs,
            "vise_perf": self._tool_perf,
            "vise_scripts": self._tool_scripts,
            "vise_reload": self._tool_reload,
            "vise_inspect_player": self._tool_inspect_player,
            "vise_inspect_anim": self._tool_inspect_anim,
            "vise_crash_report": self._tool_crash_report,
        }

    # --- Tool Implementations ---

    def _tool_status(self, _args: dict[str, Any]) -> dict[str, Any]:
        health = self.client.health()
        plugins_data: Optional[dict[str, Any]] = None
        plugins_error: Optional[str] = None
        try:
            plugins_data = self.client.plugins()
        except DevBridgeError as exc:
            plugins_error = str(exc)

        text = format_status(health, plugins_data)
        if plugins_error:
            text += f"\n  (plugins query failed: {plugins_error})"
        combined = {
            "health": health,
            "plugins": (plugins_data or {}).get("plugins", []),
        }
        if plugins_error:
            combined["plugins_error"] = plugins_error
        return {
            "content": [
                {"type": "text", "text": f"{text}\n\n```json\n{json.dumps(combined, indent=2)}\n```"}
            ],
            "isError": False,
        }

    def _tool_screenshot(self, args: dict[str, Any]) -> dict[str, Any]:
        max_width = int(args.get("max_width", 1280))
        fmt = str(args.get("format", "png"))
        save_path = args.get("save_path")

        shot = self.client.screenshot(max_width=max_width, fmt=fmt)
        saved_note = ""
        if save_path:
            out_path = pathlib.Path(str(save_path)).expanduser()
            out_path.parent.mkdir(parents=True, exist_ok=True)
            out_path.write_bytes(shot.png_bytes)
            saved_note = f", saved to {out_path}"

        summary = (
            f"Captured live GTA VI frame: {shot.width}x{shot.height} PNG "
            f"({len(shot.png_bytes)} bytes{saved_note})"
        )
        return {
            "content": [
                {
                    "type": "image",
                    "data": shot.base64_data,
                    "mimeType": "image/png",
                },
                {
                    "type": "text",
                    "text": summary,
                },
            ],
            "isError": False,
        }

    def _tool_eval(self, args: dict[str, Any]) -> dict[str, Any]:
        code = args.get("code")
        if not isinstance(code, str) or not code.strip():
            raise ValueError("Missing required string parameter 'code'.")
        timeout_ms = int(args.get("timeout_ms", 2000))
        data = self.client.eval(code, timeout_ms=timeout_ms)
        text = format_eval(data)
        return {
            "content": [{"type": "text", "text": text}],
            "isError": not bool(data.get("ok", False)),
        }

    def _tool_logs(self, args: dict[str, Any]) -> dict[str, Any]:
        since = int(args.get("since", 0))
        level = str(args.get("level", "info"))
        limit = int(args.get("limit", 200))
        grep = args.get("grep")
        grep_str = str(grep) if grep is not None and str(grep) != "" else None

        data = self.client.logs(since=since, level=level, limit=limit)
        text, _ = format_logs(data, grep=grep_str)
        return {
            "content": [{"type": "text", "text": text}],
            "isError": False,
        }

    def _tool_perf(self, args: dict[str, Any]) -> dict[str, Any]:
        top = int(args.get("top", 15))
        sort_by = str(args.get("sort_by", "max_us"))
        data = self.client.perf()
        text = format_perf(data, top=top, sort_by=sort_by)
        return {
            "content": [
                {"type": "text", "text": f"{text}\n\n```json\n{json.dumps(data, indent=2)}\n```"}
            ],
            "isError": False,
        }

    def _tool_scripts(self, _args: dict[str, Any]) -> dict[str, Any]:
        data = self.client.scripts()
        text = format_scripts(data)
        return {
            "content": [{"type": "text", "text": text}],
            "isError": False,
        }

    def _tool_reload(self, _args: dict[str, Any]) -> dict[str, Any]:
        data = self.client.reload()
        reloaded = data.get("reloaded", 0)
        message = data.get("message", "")
        summary = f"Reloaded {reloaded} script(s)."
        if message:
            summary += f" {message}"
        return {
            "content": [{"type": "text", "text": f"{summary}\n{json.dumps(data, indent=2)}"}],
            "isError": not bool(data.get("ok", True)),
        }

    def _tool_inspect_player(self, args: dict[str, Any]) -> dict[str, Any]:
        timeout_ms = int(args.get("timeout_ms", 2000))
        data = self.client.eval(build_inspect_player_luau(), timeout_ms=timeout_ms)
        text = format_eval(data)
        return {
            "content": [{"type": "text", "text": text}],
            "isError": not bool(data.get("ok", False)),
        }

    def _tool_inspect_anim(self, args: dict[str, Any]) -> dict[str, Any]:
        dict_arg = args.get("dict")
        clip_arg = args.get("clip")
        timeout_ms = int(args.get("timeout_ms", 2000))
        code = build_inspect_anim_luau(dict_arg, clip_arg)
        data = self.client.eval(code, timeout_ms=timeout_ms)
        text = format_eval(data)
        return {
            "content": [{"type": "text", "text": text}],
            "isError": not bool(data.get("ok", False)),
        }

    def _tool_crash_report(self, args: dict[str, Any]) -> dict[str, Any]:
        game_dir = args.get("game_dir") or self.default_game_dir
        tail_lines = int(args.get("tail_lines", 60))
        report = collect_crash_report(
            str(game_dir) if game_dir else None,
            tail_lines=tail_lines,
        )
        text = format_crash_report(report)
        return {
            "content": [{"type": "text", "text": text}],
            "isError": not bool(report.get("ok", False)),
        }

    # --- JSON-RPC 2.0 Protocol Handler ---

    @staticmethod
    def _error_response(
        req_id: Any, code: int, message: str, data: Optional[Any] = None
    ) -> dict[str, Any]:
        err: dict[str, Any] = {"code": code, "message": message}
        if data is not None:
            err["data"] = data
        return {"jsonrpc": "2.0", "id": req_id, "error": err}

    @staticmethod
    def _ok_response(req_id: Any, result: dict[str, Any]) -> dict[str, Any]:
        return {"jsonrpc": "2.0", "id": req_id, "result": result}

    def handle_message(self, message: dict[str, Any]) -> Optional[dict[str, Any]]:
        """Process a single JSON-RPC 2.0 message and return a response dict (or None for notifications)."""
        if not isinstance(message, dict):
            return self._error_response(None, -32600, "Invalid Request: expected JSON object")

        method = message.get("method")
        has_id = "id" in message
        req_id = message.get("id")
        params = message.get("params")
        if params is None:
            params = {}

        if not isinstance(method, str) or not method:
            if not has_id:
                return None
            return self._error_response(req_id, -32600, "Invalid Request: missing 'method'")

        # Notifications (no id) must never produce a JSON-RPC response.
        if not has_id or method.startswith("notifications/"):
            return None

        if method == "initialize":
            client_version = (
                params.get("protocolVersion") if isinstance(params, dict) else None
            )
            negotiated = (
                client_version
                if isinstance(client_version, str)
                and client_version in SUPPORTED_PROTOCOL_VERSIONS
                else DEFAULT_PROTOCOL_VERSION
            )
            return self._ok_response(
                req_id,
                {
                    "protocolVersion": negotiated,
                    "capabilities": {
                        "tools": {"listChanged": False},
                    },
                    "serverInfo": {
                        "name": SERVER_NAME,
                        "version": SERVER_VERSION,
                    },
                    "instructions": (
                        "VISE DevBridge MCP server for live GTA VI debugging. "
                        "Use vise_status to verify connection, vise_screenshot to inspect "
                        "the live DX12 frame, vise_eval / vise_inspect_player / vise_inspect_anim "
                        "to run Luau diagnostics on the game thread, vise_logs & vise_perf for "
                        "telemetry, vise_reload for hot-reload, and vise_crash_report for offline "
                        "crash triage."
                    ),
                },
            )

        if method == "ping":
            return self._ok_response(req_id, {})

        if method == "shutdown":
            return self._ok_response(req_id, {})

        if method == "tools/list":
            return self._ok_response(req_id, {"tools": TOOL_DEFINITIONS})

        if method == "resources/list":
            return self._ok_response(req_id, {"resources": []})

        if method == "prompts/list":
            return self._ok_response(req_id, {"prompts": []})

        if method == "tools/call":
            if not isinstance(params, dict):
                return self._error_response(req_id, -32602, "Invalid params: expected object")
            tool_name = params.get("name")
            tool_args = params.get("arguments")
            if tool_args is None:
                tool_args = {}
            if not isinstance(tool_name, str) or tool_name not in self._tool_handlers:
                return self._error_response(
                    req_id, -32602, f"Unknown tool: {tool_name!r}"
                )
            if not isinstance(tool_args, dict):
                return self._error_response(
                    req_id, -32602, "Invalid tool arguments: expected object"
                )
            try:
                result = self._tool_handlers[tool_name](tool_args)
            except (DevBridgeError, ValueError, OSError) as exc:
                result = {
                    "content": [{"type": "text", "text": str(exc)}],
                    "isError": True,
                }
            except Exception as exc:  # pragma: no cover - defensive fallback
                result = {
                    "content": [{"type": "text", "text": f"Internal tool error: {exc}"}],
                    "isError": True,
                }
            return self._ok_response(req_id, result)

        return self._error_response(req_id, -32601, f"Method not found: {method}")


# ---------------------------------------------------------------------------
# Stdio Transport (tolerant of both newline-delimited JSON and Content-Length)
# ---------------------------------------------------------------------------


def read_framed_message(stream: BinaryIO) -> tuple[Optional[bytes], str]:
    """Read one JSON-RPC message from a binary stream.

    Returns (payload_bytes, framing_style) where framing_style is either
    'jsonl' (newline-delimited JSON) or 'content-length' (LSP-style headers).
    Returns (None, 'eof') on EOF.
    """
    while True:
        line = stream.readline()
        if not line:
            return None, "eof"
        stripped = line.strip()
        if not stripped:
            continue

        # Newline-delimited JSON (standard MCP stdio transport).
        if stripped.startswith((b"{", b"[")):
            return stripped, "jsonl"

        # Content-Length header framing.
        lower = stripped.lower()
        if lower.startswith(b"content-length:"):
            length_str = stripped.split(b":", 1)[1].strip()
            try:
                content_length = int(length_str)
            except ValueError as exc:
                raise ValueError(f"Invalid Content-Length header: {stripped!r}") from exc
            if content_length < 0 or content_length > 64 * 1024 * 1024:
                raise ValueError(f"Content-Length out of bounds: {content_length}")

            # Consume remaining headers until blank line.
            while True:
                hdr = stream.readline()
                if not hdr or hdr in (b"\r\n", b"\n"):
                    break

            payload = stream.read(content_length)
            if len(payload) < content_length:
                return None, "eof"
            return payload, "content-length"

        # Ignore unknown leading header lines until Content-Length or JSON arrives.
        if b":" in stripped:
            continue
        return stripped, "jsonl"


def write_framed_message(
    stream: BinaryIO,
    message: dict[str, Any],
    *,
    framing: str = "jsonl",
) -> None:
    """Write one JSON-RPC response using the selected framing style and flush."""
    encoded = json.dumps(message, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    if framing == "content-length":
        header = f"Content-Length: {len(encoded)}\r\n\r\n".encode("ascii")
        stream.write(header)
        stream.write(encoded)
    else:
        stream.write(encoded + b"\n")
    stream.flush()


def serve_stdio(
    server: ViseMcpServer,
    in_stream: Optional[BinaryIO] = None,
    out_stream: Optional[BinaryIO] = None,
) -> int:
    """Run the MCP JSON-RPC stdio event loop until EOF."""
    stdin_buf = in_stream if in_stream is not None else sys.stdin.buffer
    stdout_buf = out_stream if out_stream is not None else sys.stdout.buffer

    while True:
        try:
            raw_payload, framing = read_framed_message(stdin_buf)
        except ValueError as exc:
            err = ViseMcpServer._error_response(None, -32700, f"Framing error: {exc}")
            write_framed_message(stdout_buf, err, framing="jsonl")
            continue

        if raw_payload is None:
            break

        try:
            msg = json.loads(raw_payload.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            err = ViseMcpServer._error_response(None, -32700, f"Parse error: {exc}")
            write_framed_message(stdout_buf, err, framing=framing)
            continue

        response = server.handle_message(msg)
        if response is not None:
            write_framed_message(stdout_buf, response, framing=framing)

    return 0


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="vise_mcp.py",
        description="VISE DevBridge MCP stdio server for live GTA VI debugging and vision.",
    )
    parser.add_argument(
        "--url",
        default=None,
        help=f"DevBridge base URL (default: $VISE_DEV_BRIDGE_URL or {DEFAULT_URL})",
    )
    parser.add_argument(
        "--token",
        default=None,
        help="Optional bearer token (default: $VISE_DEV_BRIDGE_TOKEN)",
    )
    parser.add_argument(
        "--game-dir",
        default=None,
        help="Default game/runner directory for vise_crash_report (default: $VISE_GAME_DIR)",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=DEFAULT_TIMEOUT_S,
        help=f"HTTP timeout in seconds (default: {DEFAULT_TIMEOUT_S})",
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"{SERVER_NAME} {SERVER_VERSION}",
    )
    return parser


def main(argv: Optional[list[str]] = None) -> int:
    args = build_arg_parser().parse_args(argv)
    client = DevBridgeClient(
        base_url=args.url,
        token=args.token,
        timeout=args.timeout,
    )
    server = ViseMcpServer(client, default_game_dir=args.game_dir)
    return serve_stdio(server)


if __name__ == "__main__":
    raise SystemExit(main())
