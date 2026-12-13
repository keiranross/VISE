// VISE C++20 ABI 1.6 Example: a game function hook
//
// Counts how often the game's own scripts read the game timer, by putting a
// detour in front of the handler of MISC::GET_GAME_TIMER, and logs the count
// every five seconds. The detour changes nothing: it counts and calls the
// original.
//
// Shows the whole life of a hook:
//   - the "hooks" capability check (`has_hooks`), so the plugin still loads in
//     the offline SDK host and on hosts without function hooks
//   - `register_hook` with the function's offset from the game image base, a
//     typed detour, the way to call the original, and the bytes the function
//     must start with
//   - a detour that only touches an atomic, because it runs on a game thread
//   - no `unregister_hook` at shutdown: the host has removed the hook by then

#include <vise.hpp>

#include <atomic>
#include <cstdint>
#include <cstdio>

namespace {

// MISC::GET_GAME_TIMER's handler in game build 1.0.2.1: its offset from the
// image base, and how it starts there (push rsi; sub rsp, 20h; cmp dword ptr
// [rcx+10h], 0; mov rsi, rcx). In any other build the bytes differ and
// register_hook answers VISE_ERR_NOT_FOUND instead of patching the wrong code.
constexpr uint64_t kTimerHandlerRva = 0x03E85810u;
constexpr uint8_t kTimerHandlerStart[] = {
    0x56, 0x48, 0x83, 0xEC, 0x20, 0x83, 0x79, 0x10, 0x00, 0x48, 0x89, 0xCE,
};

// Every native handler has this shape: one pointer to the call's arguments.
using NativeHandler = void(void* call);

constexpr double kReportSeconds = 5.0;

struct ModState {
    vise::Host host{nullptr};
    vise_handle_t hook{};
    vise_handle_t tick{};
    NativeHandler* original = nullptr;
    std::atomic<uint64_t> calls{0};
    double since_report = 0.0;
};

ModState g_mod;

// Runs on whichever game thread calls the native, many times a frame, and
// outside VISE's fault guard. It must not call natives or log.
void on_timer_native(void* call)
{
    g_mod.calls.fetch_add(1u, std::memory_order_relaxed);
    g_mod.original(call);
}

void VISE_CALL on_tick(void*, double dt_seconds)
{
    g_mod.since_report += dt_seconds;
    if (g_mod.since_report < kReportSeconds)
        return;
    g_mod.since_report = 0.0;

    const uint64_t calls = g_mod.calls.exchange(0u, std::memory_order_relaxed);
    char line[96];
    std::snprintf(line, sizeof(line), "cpp-hook-mod: game scripts read the timer %llu times in %.0f s",
                  static_cast<unsigned long long>(calls), kReportSeconds);
    g_mod.host.log(VISE_LOG_INFO, line);
}

const char* why(vise_status_t status)
{
    switch (status) {
    case VISE_ERR_NOT_FOUND:
        return "this is not game build 1.0.2.1 (the function starts with other bytes)";
    case VISE_ERR_NOT_SUPPORTED:
        return "the function cannot be hooked (see the VISE log)";
    case VISE_ERR_ALREADY_REGISTERED:
        return "another plugin already hooks it";
    case VISE_ERR_UNAVAILABLE:
        return "the function is in use right now";
    default:
        return "see the VISE log";
    }
}

} // namespace

VISE_PLUGIN_ENTRY(const vise_host_api_v1* host, vise_plugin_info_v1* info)
{
    const vise::Host api(host);
    if (const auto status = api.check(); status != VISE_OK)
        return status;
    if (g_mod.host)
        return VISE_ERR_ALREADY_REGISTERED;
    if (const auto status = vise::fill_info(info, "cpp-hook-mod", "1.0.0", "VISE");
        status != VISE_OK)
        return status;

    g_mod.host = api;
    g_mod.calls.store(0u, std::memory_order_relaxed);
    g_mod.since_report = 0.0;

    // The offline SDK host, the Linux build and VISE before ABI 1.6 have no hooks.
    if (!api.has_hooks()) {
        api.log(VISE_LOG_INFO, "cpp-hook-mod: this host has no function hooks; nothing to do");
        return VISE_OK;
    }

    // `original` is filled in before the hook goes live, so the detour can
    // call it from its very first run.
    const auto status = api.register_hook(kTimerHandlerRva, &on_timer_native, &g_mod.original,
                                          &g_mod.hook, kTimerHandlerStart);
    if (status != VISE_OK) {
        char line[160];
        std::snprintf(line, sizeof(line), "cpp-hook-mod: no hook, %s", why(status));
        api.log(VISE_LOG_WARN, line);
        return VISE_OK; // stay loaded, do nothing
    }

    (void)api.register_tick(&on_tick, nullptr, &g_mod.tick);
    api.log(VISE_LOG_INFO, "cpp-hook-mod: hooked the MISC::GET_GAME_TIMER handler");
    return VISE_OK;
}

VISE_PLUGIN_SHUTDOWN(const vise_host_api_v1* host)
{
    if (g_mod.host.get() != host)
        return;
    // The host removed the hook before calling this. A call that was already
    // inside the detour may still be finishing, so g_mod stays as it is: the
    // detour only uses `calls` and `original`, and both remain valid.
    (void)g_mod.host.unregister_tick(g_mod.tick);
    g_mod.host.log(VISE_LOG_INFO, "cpp-hook-mod: shutdown");
    g_mod.tick = {};
    g_mod.hook = {};
    g_mod.host = vise::Host(nullptr);
}
