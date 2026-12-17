# Live Debugging & MCP Integration (VISE DevBridge)

VISE DevBridge lets local developer tools, terminal scripts, and MCP-compatible
coding assistants connect to a running GTA VI + VISE session to capture live
DX12 screenshots, run Luau inspection snippets on the game script tick thread,
tail host and plugin logs, inspect per-plugin frame budgets, hot-reload Luau
scripts, and triage crash logs offline.

Everything ships with zero external Python dependencies (Python 3.10+ stdlib
only):

- MCP stdio server: [`tools/vise-mcp/vise_mcp.py`](../tools/vise-mcp/vise_mcp.py)
- Standalone CLI: [`tools/vise-mcp/vise_debug.py`](../tools/vise-mcp/vise_debug.py)
- Tool reference: [`tools/vise-mcp/README.md`](../tools/vise-mcp/README.md)

## Security & Privacy Model

- **Opt-in only**: DevBridge is disabled by default (`enabled = false`).
- **Loopback only**: `vise_core.dll` binds strictly to `127.0.0.1` and rejects
  non-loopback addresses so the debug API is never reachable over the network.
- **Optional bearer auth**: Set `token` in `vise.ini` (or `VISE_DEV_BRIDGE_TOKEN`)
  to require `Authorization: Bearer <token>` on every HTTP request.
- **Safe game-thread eval**: Luau evaluation runs inside the standard sandboxed
  Luau VM with instruction-step budgeting and protected calls (`pcall`), so
  syntax errors, runtime errors, or infinite loops return structured JSON errors
  instead of hanging or crashing the game.

## Enabling DevBridge

Add a `[dev_bridge]` section to `vise.ini` in your runner/game directory
(alongside `vise_core.dll` and `plugins/`):

```ini
[dev_bridge]
enabled = true
port = 19660
token = ""
```

To enable screenshots, keep the DX12 overlay enabled (`enable_overlay = true` in
`vise.ini`). To enable live Luau eval, script listing, and hot-reload, make sure
`plugins/vise-luau.asi` is installed (see [Modder Quickstart](modder-quickstart.md)).

### Environment Variable Overrides

You can also enable or override DevBridge for a single launch without editing
`vise.ini`:

| Variable | Side | Purpose |
| --- | --- | --- |
| `VISE_DEV_BRIDGE` | Game / VISE Core | Set to `1` to enable DevBridge for this session |
| `VISE_DEV_BRIDGE_PORT` | Both | Override loopback port (default `19660`) |
| `VISE_DEV_BRIDGE_URL` | MCP / CLI | Full base URL override (default `http://127.0.0.1:19660`) |
| `VISE_DEV_BRIDGE_TOKEN` | Both | Shared bearer token (`Authorization: Bearer <token>`) |
| `VISE_GAME_DIR` | MCP / CLI | Runner/game directory for local crash & `vise.log` inspection |

Run the built-in doctor command while the game is running to verify everything:

```bash
python tools/vise-mcp/vise_debug.py doctor
```

## Connecting MCP Clients

Use the absolute path to `tools/vise-mcp/vise_mcp.py` in your MCP host config.
If you set a bearer token in `vise.ini`, provide the same value in
`VISE_DEV_BRIDGE_TOKEN` (or pass `--token`).

### Antigravity

Add a `vise` entry to your MCP servers configuration:

```json
{
  "mcpServers": {
    "vise": {
      "command": "python",
      "args": ["C:/path/to/VISE/tools/vise-mcp/vise_mcp.py"],
      "env": {
        "VISE_DEV_BRIDGE_URL": "http://127.0.0.1:19660",
        "VISE_DEV_BRIDGE_TOKEN": "",
        "VISE_GAME_DIR": ""
      }
    }
  }
}
```

### Claude Code

Register via the CLI:

```bash
claude mcp add vise -- python /path/to/VISE/tools/vise-mcp/vise_mcp.py
```

Or add `.mcp.json` to your mod workspace:

```json
{
  "mcpServers": {
    "vise": {
      "command": "python",
      "args": ["tools/vise-mcp/vise_mcp.py"],
      "env": {
        "VISE_DEV_BRIDGE_URL": "http://127.0.0.1:19660"
      }
    }
  }
}
```

### Cursor

Create `.cursor/mcp.json` in your project (or global `~/.cursor/mcp.json`):

```json
{
  "mcpServers": {
    "vise": {
      "command": "python",
      "args": ["/path/to/VISE/tools/vise-mcp/vise_mcp.py"],
      "env": {
        "VISE_DEV_BRIDGE_URL": "http://127.0.0.1:19660"
      }
    }
  }
}
```

### Codex

Add to `~/.codex/config.toml`:

```toml
[mcp_servers.vise]
command = "python"
args = ["/path/to/VISE/tools/vise-mcp/vise_mcp.py"]

[mcp_servers.vise.env]
VISE_DEV_BRIDGE_URL = "http://127.0.0.1:19660"
```

### Windsurf & Generic Stdio MCP Hosts

Point any stdio JSON-RPC 2.0 MCP host at `python /path/to/VISE/tools/vise-mcp/vise_mcp.py`.
The server auto-detects both newline-delimited JSON and `Content-Length` framing.

## Available MCP Tools

| Tool | Description |
| --- | --- |
| `vise_status` | Calls `GET /v1/health` and `GET /v1/plugins` to report version, build, FPS, tick count, subsystem readiness, and loaded plugins |
| `vise_screenshot` | Calls `GET /v1/screenshot`, optionally saves the PNG to disk (`save_path`), and returns an MCP `image` content block (`image/png`) plus frame dimensions |
| `vise_eval` | Calls `POST /v1/eval` to run a Luau expression or multi-line chunk on the game thread and returns the serialized result, captured `print()` lines, elapsed time, and any error |
| `vise_logs` | Calls `GET /v1/logs` (`since`, `level`, `limit`) with optional client-side regex `grep` filtering and `next_seq` cursor tracking |
| `vise_perf` | Calls `GET /v1/perf` and ranks top per-plugin/subsystem budget offenders by `max_us`, `p95_us`, `avg_us`, or `hitch_count` |
| `vise_scripts` | Calls `GET /v1/scripts` to list active/watched Luau scripts, memory usage, and last errors |
| `vise_reload` | Calls `POST /v1/reload` to trigger an immediate rescan and hot-reload of watched scripts |
| `vise_inspect_player` | Runs a verified GTA VI 1.0.2.1 Luau snippet via `/v1/eval` to read local ped coordinates, heading, 64-bit model hash, health, alive state, wanted level, and current vehicle |
| `vise_inspect_anim` | Runs a Luau snippet via `/v1/eval` to inspect animation dictionary existence, load state, clip playback on the player ped, pose override availability, and custom streamed `.zcd` packs |
| `vise_crash_report` | Inspects the newest local crash log and `vise.log` on disk (works even after a crash when DevBridge is offline) and extracts exception code, faulting module+RVA, stack frames, and recent log lines |

## Standalone CLI Quick Reference

Every DevBridge capability is also available directly from your terminal via
[`tools/vise-mcp/vise_debug.py`](../tools/vise-mcp/vise_debug.py):

```bash
# Check connectivity, auth, overlay/Luau readiness, and local vise.ini
python tools/vise-mcp/vise_debug.py doctor

# Show live core health and loaded plugins
python tools/vise-mcp/vise_debug.py status

# Capture a live DX12 screenshot scaled to max 1280px wide
python tools/vise-mcp/vise_debug.py screenshot live.png --max-width 1280

# Run a Luau expression or script file on the game thread
python tools/vise-mcp/vise_debug.py eval "vise.version()"
python tools/vise-mcp/vise_debug.py eval --file scripts/my_probe.luau

# Tail logs with level and regex filtering
python tools/vise-mcp/vise_debug.py logs --since 0 --level info --grep "vise-vfs|anim" --limit 100

# Inspect frame hitches and per-plugin budget offenders
python tools/vise-mcp/vise_debug.py perf --top 10 --sort max_us

# List watched scripts and trigger a hot-reload
python tools/vise-mcp/vise_debug.py scripts
python tools/vise-mcp/vise_debug.py reload

# Analyze the latest local crash report and vise.log (works offline)
python tools/vise-mcp/vise_debug.py crash
python tools/vise-mcp/vise_debug.py crash --game-dir "C:\Users\<you>\AppData\Local\VIctoryBogdy\launcher\versions\v2.5.0"
```

Add `--json` to any subcommand for machine-readable output, or `--url` / `--token`
to target a non-default port or authenticated session.

## Example Debugging Workflows

### 1. Visual UI or World Verification

1. Edit your Luau script in `scripts/`.
2. Call `vise_reload` (or `vise_debug.py reload`) to hot-reload immediately.
3. Call `vise_logs` with `grep: "error|warn"` to verify clean load.
4. Call `vise_screenshot` to visually inspect the rendered HUD, menu, or spawned entity.

### 2. Custom Animation & Streaming Diagnostics

1. Call `vise_inspect_anim` with `dict: "0x374F036A"` and `clip: "wave_test"` to check
   `dict_exists`, `has_dict_loaded`, `is_playing`, `pose_available`, and registered custom
   `.zcd` packs (see [Custom Animations](custom-animations.md)).
2. Call `vise_logs` with `grep: "vise-vfs|anim"` to confirm addon registration and clip startup.

### 3. Frame Hitch & Performance Triage

1. Call `vise_perf` sorted by `max_us` or `hitch_count` to identify which plugin or
   core subsystem exceeded its per-frame budget.
2. Pair with `vise_scripts` to check script memory growth or runtime errors.

### 4. Post-Crash Triage (Offline)

When the game exits unexpectedly, DevBridge is no longer running — call
`vise_crash_report` (or `vise_debug.py crash`). It automatically checks
`game_dir`, `VISE_GAME_DIR`, and standard `VIctoryBogdy` launcher directories to
surface the exception code (for example `0xC0000005`), faulting `module+RVA`,
stack frames, and the final lines of `vise.log`.

## HTTP Wire Protocol Reference

All endpoints live under `http://127.0.0.1:<port>/v1` (default port `19660`):

- `GET /v1/health` — core version, build, uptime, tick count, FPS, subsystem flags
- `GET /v1/logs?since=0&level=info&limit=200` — live `LogHistory` ring buffer entries
- `GET /v1/perf` — frame timing summary and per-scope `PerfBudget` statistics
- `GET /v1/plugins` — loaded plugin inventory
- `GET /v1/scripts` — active and watched Luau scripts (HTTP `503` if `vise-luau.asi` is unavailable)
- `POST /v1/reload` — queues immediate Luau script rescan/reload
- `POST /v1/eval` — JSON body `{"code": "...", "timeout_ms": 2000}`
- `GET /v1/screenshot?max_width=1280&format=png` — returns `image/png` with `X-Vise-Width` and `X-Vise-Height` headers, or `format=json` with base64 PNG data (HTTP `503` if DX12 overlay is inactive)

## Related Docs

- [Modder Quickstart](modder-quickstart.md)
- [Modder Developer Experience](modder-dx.md)
- [Luau Cookbook](luau-cookbook.md)
- [Native Console](native-console.md)
- [Custom Animations](custom-animations.md)
- [Installer CLI](installer-cli.md)
