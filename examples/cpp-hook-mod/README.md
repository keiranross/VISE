# VISE C++20 Game Function Hook Example (`cpp_hook_mod.asi`)

A small **C++20 `.asi` plugin** that hooks a function of the game through VISE's **C ABI 1.6** hook API (`register_hook`, `"hooks"` capability). See [Game function hooks](../../docs/hooks.md) for the full reference.

## What It Does

It puts a detour in front of the handler of `MISC::GET_GAME_TIMER` and counts how often the game's own scripts call it. Every five seconds it writes one line to `vise.log`:

```text
cpp-hook-mod: game scripts read the timer 1840 times in 5 s
```

The detour changes nothing in the game: it counts, then calls the original.

## What It Demonstrates

- **Capability check** (`vise::Host::has_hooks`): the plugin still loads, and does nothing, in `vise-sdk-host.exe`, on Linux and on hosts older than ABI 1.6.
- **`register_hook` by image offset**: the function is named by its offset from the game image base (`0x03E85810` in build `1.0.2.1`), never by a pointer.
- **Expected bytes**: the first twelve bytes of the function are passed along, so a different game build gets `VISE_ERR_NOT_FOUND` instead of a patch on the wrong code.
- **A typed detour and original**: `register_hook<Fn>` takes the detour and the pointer that receives the original with the same function type.
- **A detour that is safe on a game thread**: it only touches an atomic. The log line is written from a tick callback.
- **Automatic removal**: VISE removes the hook before `vise_plugin_shutdown` runs, so there is no `unregister_hook` call. If something else has patched over it by then, VISE leaves it in place but sends new calls to the original function.

## Build Instructions (Windows x64)

```powershell
cmake -S examples/cpp-hook-mod -B build/cpp-hook-mod -A x64
cmake --build build/cpp-hook-mod --config Release
```

The built plugin is emitted to `build/cpp-hook-mod/modules/Release/cpp_hook_mod.asi`. Copy it into the game's `plugins/` folder.

## Offline Check

```powershell
$asi = (Resolve-Path .\build\cpp-hook-mod\modules\Release\cpp_hook_mod.asi).Path
.\build\luau-x64\hosts\offline-demo\Release\vise-sdk-host.exe $asi
```

The offline host has no game to hook, so the plugin logs `this host has no function hooks; nothing to do` and exits cleanly.
