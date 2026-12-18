#!/usr/bin/env python3
"""Standalone zero-dependency CLI for VISE DevBridge live GTA VI debugging.

Shares the DevBridge HTTP client, formatters, and crash log parser with
tools/vise-mcp/vise_mcp.py.

Usage examples:
  python tools/vise-mcp/vise_debug.py status
  python tools/vise-mcp/vise_debug.py screenshot frame.png --max-width 1280
  python tools/vise-mcp/vise_debug.py eval "vise.version()"
  python tools/vise-mcp/vise_debug.py logs --level warn --grep "anim|vfs" --limit 100
  python tools/vise-mcp/vise_debug.py perf --top 10
  python tools/vise-mcp/vise_debug.py scripts
  python tools/vise-mcp/vise_debug.py reload
  python tools/vise-mcp/vise_debug.py crash --game-dir "C:\\path\\to\\runner"
  python tools/vise-mcp/vise_debug.py doctor
"""

from __future__ import annotations

import argparse
import configparser
import json
import pathlib
import sys
from datetime import datetime
from typing import Any, Optional

# Ensure sibling vise_mcp.py is importable regardless of current working directory.
_THIS_DIR = str(pathlib.Path(__file__).resolve().parent)
if _THIS_DIR not in sys.path:
    sys.path.insert(0, _THIS_DIR)

import vise_mcp  # noqa: E402


def _print_json(data: Any) -> None:
    print(json.dumps(data, indent=2, ensure_ascii=False))


def _make_client(args: argparse.Namespace) -> vise_mcp.DevBridgeClient:
    return vise_mcp.DevBridgeClient(
        base_url=getattr(args, "url", None),
        token=getattr(args, "token", None),
        timeout=getattr(args, "timeout", vise_mcp.DEFAULT_TIMEOUT_S),
    )


def _as_json(args: argparse.Namespace) -> bool:
    return bool(getattr(args, "json", False))


def _cmd_status(args: argparse.Namespace) -> int:
    client = _make_client(args)
    health = client.health()
    plugins_data: Optional[dict[str, Any]] = None
    plugins_error: Optional[str] = None
    try:
        plugins_data = client.plugins()
    except vise_mcp.DevBridgeError as exc:
        plugins_error = str(exc)

    if _as_json(args):
        payload: dict[str, Any] = {
            "health": health,
            "plugins": (plugins_data or {}).get("plugins", []),
        }
        if plugins_error:
            payload["plugins_error"] = plugins_error
        _print_json(payload)
    else:
        print(vise_mcp.format_status(health, plugins_data))
        if plugins_error:
            print(f"  (plugins query failed: {plugins_error})")
    return 0


def _cmd_screenshot(args: argparse.Namespace) -> int:
    client = _make_client(args)
    shot = client.screenshot(max_width=args.max_width, fmt=args.format)

    out_path_str: Optional[str] = args.out
    if out_path_str:
        out_path = pathlib.Path(out_path_str).expanduser()
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_bytes(shot.png_bytes)
    elif not _as_json(args):
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        out_path = pathlib.Path(f"vise_screenshot_{stamp}.png")
        out_path.write_bytes(shot.png_bytes)
        out_path_str = str(out_path)

    if _as_json(args):
        payload: dict[str, Any] = {
            "ok": True,
            "width": shot.width,
            "height": shot.height,
            "bytes": len(shot.png_bytes),
            "format": "png",
            "saved_to": out_path_str,
            "base64": shot.base64_data,
        }
        _print_json(payload)
    else:
        print(
            f"Saved screenshot {shot.width}x{shot.height} ({len(shot.png_bytes)} bytes) -> {out_path_str}"
        )
    return 0


def _cmd_eval(args: argparse.Namespace) -> int:
    code: Optional[str] = None
    if args.file:
        if args.file == "-":
            code = sys.stdin.read()
        else:
            code = pathlib.Path(args.file).read_text(encoding="utf-8")
    elif args.code is not None:
        if args.code == "-":
            code = sys.stdin.read()
        else:
            code = args.code

    if not code or not code.strip():
        print("Error: provide a Luau expression/chunk as <code> or via --file.", file=sys.stderr)
        return 2

    client = _make_client(args)
    data = client.eval(code, timeout_ms=args.timeout_ms)
    if _as_json(args):
        _print_json(data)
    else:
        print(vise_mcp.format_eval(data))
    return 0 if data.get("ok", False) else 1


def _cmd_logs(args: argparse.Namespace) -> int:
    client = _make_client(args)
    data = client.logs(since=args.since, level=args.level, limit=args.limit)
    text, filtered = vise_mcp.format_logs(data, grep=args.grep)
    if _as_json(args):
        _print_json(filtered)
    else:
        print(text)
    return 0


def _cmd_perf(args: argparse.Namespace) -> int:
    client = _make_client(args)
    data = client.perf()
    if _as_json(args):
        _print_json(data)
    else:
        print(vise_mcp.format_perf(data, top=args.top, sort_by=args.sort))
    return 0


def _cmd_scripts(args: argparse.Namespace) -> int:
    client = _make_client(args)
    data = client.scripts()
    if _as_json(args):
        _print_json(data)
    else:
        print(vise_mcp.format_scripts(data))
    return 0


def _cmd_menu(args: argparse.Namespace) -> int:
    client = _make_client(args)
    data = client.menu_state()
    if _as_json(args):
        _print_json(data)
    else:
        print(vise_mcp.format_menu_state(data))
    return 0 if data.get("ok", True) else 1


def _cmd_reload(args: argparse.Namespace) -> int:
    client = _make_client(args)
    data = client.reload()
    if _as_json(args):
        _print_json(data)
    else:
        reloaded = data.get("reloaded", 0)
        message = data.get("message", "")
        out = f"Reloaded {reloaded} script(s)."
        if message:
            out += f" {message}"
        print(out)
    return 0 if data.get("ok", True) else 1


def _cmd_crash(args: argparse.Namespace) -> int:
    report = vise_mcp.collect_crash_report(
        args.game_dir,
        tail_lines=args.tail,
    )
    if _as_json(args):
        _print_json(report)
    else:
        print(vise_mcp.format_crash_report(report))
    return 0 if report.get("ok", False) else 1


def _inspect_local_vise_ini(game_dir: Optional[str]) -> dict[str, Any]:
    """Check whether a local vise.ini exists and has [dev_bridge] enabled."""
    dirs = vise_mcp.discover_game_dirs(game_dir)
    for d in dirs:
        ini_path = d / "vise.ini"
        if not ini_path.is_file():
            continue
        parser = configparser.ConfigParser(interpolation=None)
        try:
            parser.read(ini_path, encoding="utf-8")
        except (OSError, configparser.Error) as exc:
            return {"found": True, "path": str(ini_path), "parse_error": str(exc)}
        has_section = parser.has_section("dev_bridge")
        enabled = False
        port: Optional[int] = None
        token_configured = False
        if has_section:
            raw_enabled = parser.get("dev_bridge", "enabled", fallback="false").strip().lower()
            enabled = raw_enabled in ("true", "1", "yes", "on")
            raw_port = parser.get("dev_bridge", "port", fallback="19660").strip()
            if raw_port.isdigit():
                port = int(raw_port)
            raw_token = parser.get("dev_bridge", "token", fallback="").strip().strip('"').strip("'")
            token_configured = bool(raw_token)
        return {
            "found": True,
            "path": str(ini_path),
            "has_dev_bridge_section": has_section,
            "enabled": enabled,
            "port": port,
            "token_configured": token_configured,
        }
    return {"found": False, "path": None}


def _cmd_doctor(args: argparse.Namespace) -> int:
    client = _make_client(args)
    ini_info = _inspect_local_vise_ini(args.game_dir)
    result: dict[str, Any] = {
        "url": client.base_url,
        "token_provided": bool(client.token),
        "reachable": False,
        "auth_ok": False,
        "health": None,
        "vise_ini": ini_info,
        "recommendations": [],
    }

    exit_code = 0
    try:
        health = client.health()
        result["reachable"] = True
        result["auth_ok"] = True
        result["health"] = health
        if not health.get("overlay_installed", False):
            result["recommendations"].append(
                "DX12 overlay is not active (overlay_installed=false): screenshots require "
                "enable_overlay = true in vise.ini."
            )
        if not health.get("luau_eval_ready", False):
            result["recommendations"].append(
                "Luau eval is not ready (luau_eval_ready=false): ensure plugins/vise-luau.asi "
                "is installed and loaded."
            )
    except vise_mcp.DevBridgeAuthError as exc:
        result["reachable"] = True
        result["auth_ok"] = False
        result["error"] = str(exc)
        result["recommendations"].append(
            "Set VISE_DEV_BRIDGE_TOKEN or pass --token matching [dev_bridge] token in vise.ini."
        )
        exit_code = 1
    except vise_mcp.DevBridgeError as exc:
        result["reachable"] = False
        result["error"] = str(exc)
        result["recommendations"].append(
            "Enable DevBridge in vise.ini ([dev_bridge] enabled = true) or launch with "
            "VISE_DEV_BRIDGE=1, then start GTA VI with VISE."
        )
        exit_code = 1

    if _as_json(args):
        _print_json(result)
        return exit_code

    print(f"VISE DevBridge Doctor ({client.base_url})")
    print(f"  Reachable:  {'YES' if result['reachable'] else 'NO'}")
    if result["reachable"] and result["auth_ok"]:
        h = result["health"] or {}
        print(f"  Auth:       OK ({'bearer token' if client.token else 'no token'})")
        print(
            f"  VISE Core:  v{h.get('vise_version', '?')} (build {h.get('build', '?')}, "
            f"fps={h.get('fps', 0)}, ticks={h.get('tick_count', 0)})"
        )
        print(
            f"  Features:   game_thread={h.get('game_thread_ready')} | "
            f"overlay(screenshots)={h.get('overlay_installed')} | "
            f"luau_eval={h.get('luau_eval_ready')}"
        )
    elif result["reachable"] and not result["auth_ok"]:
        print("  Auth:       FAILED (HTTP 401/403)")
        print(f"  Detail:     {result.get('error', '')}")
    else:
        print(f"  Error:      {result.get('error', '')}")

    if ini_info.get("found"):
        print(
            f"  vise.ini:   {ini_info['path']} "
            f"(dev_bridge enabled={ini_info.get('enabled')}, port={ini_info.get('port')}, "
            f"token={'set' if ini_info.get('token_configured') else 'empty'})"
        )
    else:
        print("  vise.ini:   (not found locally; pass --game-dir PATH to inspect)")

    if result["recommendations"]:
        print("\nNext steps:")
        for rec in result["recommendations"]:
            print(f"  - {rec}")

    if not result["reachable"]:
        print("\nAdd this section to vise.ini in your runner/game folder:")
        print("")
        for line in vise_mcp.VISE_INI_SETUP_SNIPPET.rstrip().splitlines():
            print(f"  {line}")
        print("\nOr enable temporarily via environment variable before launching the runner:")
        print("  VISE_DEV_BRIDGE=1  (optional: VISE_DEV_BRIDGE_PORT=19660, VISE_DEV_BRIDGE_TOKEN=secret)")

    return exit_code


def _build_global_parent() -> argparse.ArgumentParser:
    parent = argparse.ArgumentParser(add_help=False)
    parent.add_argument(
        "--url",
        default=argparse.SUPPRESS,
        help=f"DevBridge base URL (default: $VISE_DEV_BRIDGE_URL or {vise_mcp.DEFAULT_URL})",
    )
    parent.add_argument(
        "--token",
        default=argparse.SUPPRESS,
        help="Optional bearer token (default: $VISE_DEV_BRIDGE_TOKEN)",
    )
    parent.add_argument(
        "--timeout",
        type=float,
        default=argparse.SUPPRESS,
        help=f"HTTP timeout in seconds (default: {vise_mcp.DEFAULT_TIMEOUT_S})",
    )
    parent.add_argument(
        "--json",
        action="store_true",
        default=argparse.SUPPRESS,
        help="Emit raw JSON output",
    )
    return parent


def build_parser() -> argparse.ArgumentParser:
    root_parent = _build_global_parent()
    parser = argparse.ArgumentParser(
        prog="vise_debug.py",
        description="VISE DevBridge standalone CLI for live GTA VI debugging and inspection.",
        parents=[root_parent],
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_status = sub.add_parser("status", parents=[_build_global_parent()], help="Show DevBridge health & plugins")
    p_status.set_defaults(func=_cmd_status)

    p_shot = sub.add_parser("screenshot", parents=[_build_global_parent()], help="Capture a live PNG screenshot")
    p_shot.add_argument("out", nargs="?", default=None, help="Output PNG file path")
    p_shot.add_argument("--max-width", type=int, default=1280, help="Max width in pixels (default 1280)")
    p_shot.add_argument(
        "--format",
        choices=("png", "json"),
        default="png",
        help="HTTP response format (default: png)",
    )
    p_shot.set_defaults(func=_cmd_screenshot)

    p_eval = sub.add_parser("eval", parents=[_build_global_parent()], help="Run Luau code on the game thread")
    p_eval.add_argument("code", nargs="?", default=None, help="Luau code (or '-' to read stdin)")
    p_eval.add_argument("--file", default=None, help="Read Luau code from file (or '-' for stdin)")
    p_eval.add_argument(
        "--timeout-ms",
        type=int,
        default=2000,
        help="Execution timeout in ms (50..10000, default 2000)",
    )
    p_eval.set_defaults(func=_cmd_eval)

    p_logs = sub.add_parser("logs", parents=[_build_global_parent()], help="Fetch live VISE logs")
    p_logs.add_argument("--since", type=int, default=0, help="Minimum log sequence number (default 0)")
    p_logs.add_argument(
        "--level",
        choices=vise_mcp.VALID_LOG_LEVELS,
        default="info",
        help="Minimum log level (default: info)",
    )
    p_logs.add_argument("--grep", default=None, help="Case-insensitive regex filter")
    p_logs.add_argument("--limit", type=int, default=200, help="Max log lines (default 200)")
    p_logs.set_defaults(func=_cmd_logs)

    p_perf = sub.add_parser("perf", parents=[_build_global_parent()], help="Show frame & plugin perf budgets")
    p_perf.add_argument("--top", type=int, default=15, help="Top N scopes to show (default 15)")
    p_perf.add_argument(
        "--sort",
        choices=vise_mcp.VALID_PERF_SORTS,
        default="max_us",
        help="Sort scopes by metric (default: max_us)",
    )
    p_perf.set_defaults(func=_cmd_perf)

    p_scripts = sub.add_parser("scripts", parents=[_build_global_parent()], help="List active & watched Luau scripts")
    p_scripts.set_defaults(func=_cmd_scripts)

    p_menu = sub.add_parser("menu", parents=[_build_global_parent()], help="Inspect live VISE Menu, HoverPreview, and ped outfit items")
    p_menu.set_defaults(func=_cmd_menu)

    p_reload = sub.add_parser("reload", parents=[_build_global_parent()], help="Hot-reload watched Luau scripts")
    p_reload.set_defaults(func=_cmd_reload)

    p_crash = sub.add_parser(
        "crash",
        parents=[_build_global_parent()],
        help="Inspect newest local crash log and vise.log (works offline)",
    )
    p_crash.add_argument("--game-dir", default=None, help="Runner/game directory override")
    p_crash.add_argument("--tail", type=int, default=60, help="Tail line count (default 60)")
    p_crash.set_defaults(func=_cmd_crash)

    p_doctor = sub.add_parser(
        "doctor",
        parents=[_build_global_parent()],
        help="Check DevBridge reachability, auth, and vise.ini setup",
    )
    p_doctor.add_argument("--game-dir", default=None, help="Optional runner/game directory to inspect vise.ini")
    p_doctor.set_defaults(func=_cmd_doctor)

    return parser


def main(argv: Optional[list[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except (vise_mcp.DevBridgeError, ValueError, OSError) as exc:
        if getattr(args, "json", False):
            _print_json({"ok": False, "error": str(exc)})
        else:
            print(f"Error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
