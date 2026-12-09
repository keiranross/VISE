# GTA VI Native Catalog Sync (`ragetools/vi-natives`)

VISE's GTA VI **1.0.2.1** native catalog and developer bindings stay synchronized with the community [`ragetools/vi-natives`](https://rage.tools/#/gta6/natives) database while keeping every single handler RVA binary-verified against GTA VI `1.0.2.1`.

## Overview

Running [`scripts/sync-vi-natives.py`](../scripts/sync-vi-natives.py) cross-references `vi-natives.json` against `handlers.tsv` and regenerates three synchronized artifacts in one deterministic step:

| Generated Artifact | Purpose | Scale (Build 1.0.2.1) |
| --- | --- | --- |
| [`profiles/natives.1.0.2.1.json`](../profiles/natives.1.0.2.1.json) | Runtime `vise.native_map.v1` catalog loaded by `vise_core.dll` | 6,829 verified natives across 58 namespaces |
| [`sdk/include/vise_natives.hpp`](../sdk/include/vise_natives.hpp) | Header-only C++20 `inline constexpr std::uint64_t` constants | 6,829 canonical constants + 4 compatibility aliases |
| [`sdk/luau/vise.d.luau`](../sdk/luau/vise.d.luau) | Luau Language Server (`luau-lsp`) global API & native autocomplete | Full `vise.*` / `WAIT` / `require` API + all 6,829 verified 1.0.2.1 natives across 58 namespaces |

Every entry emitted into `profiles/natives.1.0.2.1.json` is gated on two verification layers:

1. **Offline cross-reference:** Only hashes present in `handlers.tsv` with a valid non-zero 32-bit RVA are emitted (6,829 / 6,829 matched, 0 RVA mismatches).
2. **Live memory verification:** At runtime, `vise_core.dll` checks each handler's live executable bytes via `verify_gta6_native_handler()` (verifying the embedded 64-bit native hash inside the mapped image) before registering the handler in `NativeRegistry`.

## Confidence Tiers

Every hash and handler RVA in `profiles/natives.1.0.2.1.json` is binary-verified for build `1.0.2.1`. The *human-readable symbol names* inherited from `ragetools/vi-natives` span three confidence tiers:

| Tier | Upstream `confidence` Labels | Entries | Share |
| --- | --- | ---: | ---: |
| **High / Corroborated / Verified** | `corroborated`, `verified-high`, `verified-medium`, `verified-descriptive`, `inferred-high`, `rage.tools hash-proven`, `rage.tools hash-rdr3-community`, `rage.tools exe-ghidra-consensus*`, `rage.tools exe-ghidra-adjudicated`, `rage.tools exe-ghidra-official`, `rage.tools exe-behaviour`, `rage.tools exe-behaviour+list`, `rage.tools model-verified`, `rage.tools context+layout*`, `rage.tools layout*`, `rage.tools *-high`, `rage.tools *-official` | 2,740 | 40.1% |
| **Medium / Behavioral** | `rage.tools exe-behaviour-medium`, `rage.tools iter1-medium`, `rage.tools iter2-medium`, `rage.tools exe-ghidra-medium`, `rage.tools model-verified-medium`, `rage.tools r1/r2/r3-medium`, `rage.tools exe-behaviour+list-medium`, `rage.tools exe-behaviour+list-signature-differs`, `rage.tools model-listed` | 2,572 | 37.7% |
| **Low / Estimate / Stub** | `rage.tools estimate low`, `rage.tools listing-guess`, `rage.tools iter1/iter2/r1-stub` | 1,517 | 22.2% |
| **Total** | All 58 namespaces | **6,829** | **100.0%** |

> **Tip:** All 6,829 natives are callable by name in both C++ and Luau. Always verify exact parameter and return slot layouts (see [`docs/natives-verified-1.0.2.1.md`](natives-verified-1.0.2.1.md) and [`rage.tools/#/gta6/natives`](https://rage.tools/#/gta6/natives)) before calling medium- or low-confidence natives in live sessions.

## Name Compatibility with `rage.tools` & Legacy VISE Scripts

VISE preserves 100% `NAMESPACE::NAME` compatibility with `rage.tools/#/gta6/natives` across 6,822 of 6,829 entries in `profiles/natives.1.0.2.1.json`. It keeps four legacy VISE runtime names pinned so existing CTests and example scripts remain backward-compatible without breaking existing modders, and corrects three upstream names that the 1.0.2.1 executable contradicts.

Legacy VISE names (`COMPAT_JSON_NAME_OVERRIDES`):

| Hash | `profiles/natives.1.0.2.1.json` Name | Upstream `rage.tools` Name |
| --- | --- | --- |
| `0x3C0878C4D64CF2F8` | `MAP::_GET_WAYPOINT_COORDS` | `MAP::_GET_ACTIVE_WAYPOINT_COORDS` |
| `0x88C97E5E37D82C5F` | `PLAYER::SET_PLAYER_WANTED_LEVEL` | `PLAYER::_SET_WANTED_LEVEL_FOR_PED` |
| `0xB97496400434A90C` | `WEAPON::_SET_PED_INFINITE_AMMO_ALL` | `WEAPON::_SET_PED_INVENTORY_INFINITE_AMMO` |
| `0x494358BE0455E1F9` | `WEAPON::_SET_PED_INFINITE_AMMO_CLIP` | `WEAPON::SET_PED_INFINITE_AMMO_CLIP` |

In C++20 (`sdk/include/vise_natives.hpp`), **both** the upstream `rage.tools` constant and the legacy VISE alias are exported inside their respective namespaces.

Executable-verified name corrections (`EXE_NAME_CORRECTIONS`) replace the upstream name everywhere, with no alias, because the upstream name belongs to a different handler. A corrected name always stays on its own hash. If a later upstream snapshot gives that name to another hash, that entry gets the usual hash suffix (for example `_3707`), and the sync prints a warning naming both hashes so the conflict can be checked against the executable.

| Hash | `profiles/natives.1.0.2.1.json` Name | Upstream `rage.tools` Name |
| --- | --- | --- |
| `0x53852E42645E00E9` | `VEHICLE::IS_THIS_MODEL_A_CAR` | `VEHICLE::_IS_THIS_MODEL_A_BUS` |
| `0x6241EB3F464A92E9` | `VEHICLE::IS_THIS_MODEL_A_HELI` | `VEHICLE::IS_THIS_MODEL_A_CAR` |
| `0xB9874E62FB539C94` | `VEHICLE::IS_THIS_MODEL_A_JETSKI` | `VEHICLE::IS_THIS_MODEL_A_HELI` |

The `IS_THIS_MODEL_A_*` handlers are laid out in name order and each compares the vehicle type at `CVehicleModelInfo + 0x1DC`: `0x04A89840` tests type 0 (car), `0x04A898A0` type 5 (helicopter), and `0x04A89900` boat types 9-11 plus a jetski flag. Upstream's extra `_IS_THIS_MODEL_A_BUS` shifted `CAR` and `HELI` one slot ([#80](https://github.com/letilav0/VISE/issues/80)).

## Using the Generated Developer Bindings

### C++20 (`sdk/include/vise_natives.hpp`)

`vise_natives.hpp` is header-only, has zero external dependencies (`<cstddef>` and `<cstdint>` only), and is verified warning-free under MSVC `/W4 /WX /std:c++20` even when included after `<Windows.h>`.

```cpp
#include <vise.hpp>
#include <vise_natives.hpp>

void set_godmode(vise::Host host, bool enabled) noexcept
{
    vise::NativeCall get_ped{};
    if (host.invoke_native(vise::natives::PLAYER::PLAYER_PED_ID, get_ped) != VISE_OK)
        return;

    const vise::NativeHandle ped = get_ped.return_handle(0u);
    if (!ped.valid())
        return;

    vise::NativeCall inv{};
    inv.push_handle(ped);
    inv.push_bool(enabled);
    host.invoke_native(vise::natives::ENTITY::SET_ENTITY_INVINCIBLE, inv);
}
```

### Luau LSP (`sdk/luau/vise.d.luau`)

Configure the [Luau Language Server](https://marketplace.visualstudio.com/items?itemName=JohnnyMorganz.luau-lsp) extension in VS Code by adding `sdk/luau/vise.d.luau` to `.vscode/settings.json`:

```json
{
  "luau-lsp.types.definitionFiles": [
    "sdk/luau/vise.d.luau"
  ]
}
```

This enables full hover docs, type checking, and autocomplete for `vise.log`, `vise.on_tick`, `vise.wait`, `WAIT`, `vise.joaat`, `vise.native.*`, `vise.input.*`, `vise.ui.*`, and 2,273 high-confidence native identifiers across 18 core namespaces.

## Re-Running the Sync

When a newer snapshot of `ragetools/vi-natives` is available:

```powershell
python scripts/sync-vi-natives.py `
  --vi-natives path\to\vi-natives.json `
  --handlers path\to\handlers.tsv
```

Use `--check` in CI or local verification to assert that all three generated files match the current inputs without modifying disk:

```powershell
python scripts/sync-vi-natives.py --check
```

## Upstreaming Verified `1.0.2.1` ABI Fixes (`ragetools/vi-natives`)

In addition to pulling upstream catalog metadata into VISE, our 100.0% static x64 disassembly audit of all **6,829 / 6,829** GTA VI `1.0.2.1` (`xboxsx-930`, `game_scarlett_master.exe`) native handlers across all 58 namespaces is packaged in both human-reviewable and machine-importable formats for upstream PRs to `ragetools/vi-natives`:

| Artifact | Format / Schema | Contents |
| --- | --- | --- |
| [`docs/ragetools-diff-report.md`](ragetools-diff-report.md) | Markdown report | Complete engineering breakdown of all **1,051** verified ABI discrepancies (**598** structural + **453** pure `Any` -> concrete x64 type upgrades), all **11 / 11** resolved `signature-differs` entries, and **10** shared-implementation alias groups (**23** natives). |
| [`docs/ragetools-pr-patches.json`](ragetools-pr-patches.json) | `vise.vi-natives-abi-audit.v1` | Deterministic, deduplicated JSON patch file containing all **1,051** verified fixes sorted by severity (`45` `critical_crash_hazard`, `192` `high_abi_mismatch`, `361` `medium_behavior_stub`, `453` `info_any_upgrade`), with `hash`, `rva`, `namespace`, `name`, `upstream_confidence`, `severity`, `categories`, `upstream_sig`, `verified_x64_sig`, `impl_va` (when non-NOOP), and concise x64 evidence notes. |
| [`scripts/export-vi-natives-patch.py`](../scripts/export-vi-natives-patch.py) | Python 3 CLI | Reproducible exporter that merges `vi-natives.json`, `handlers.tsv`, and all 15 disassembly shards, cross-validates every category and per-namespace count 100% against `docs/ragetools-diff-report.md`, and regenerates `docs/ragetools-pr-patches.json`. |

To regenerate or verify the upstream patch export deterministically:

```powershell
python scripts/export-vi-natives-patch.py `
  --vi-natives path\to\vi-natives.json `
  --handlers path\to\handlers.tsv `
  --shards-dir path\to\shards

python scripts/export-vi-natives-patch.py --check
```

## Credits & Attribution

- **[`ragetools/vi-natives`](https://rage.tools/#/gta6/natives)** — Community-maintained GTA VI native database, namespaces, parameter metadata, and confidence classifications.
- **[`reditec`](https://github.com/reditec)** (`SparkIV` & `openrage`) — Foundational GTA VI native hash research and early 1.0.2.1 mappings.
