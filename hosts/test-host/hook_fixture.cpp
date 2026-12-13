#include <vise.hpp>

#include <cstdint>

// Hooks the one function of the plugin manager test's stand-in game image
// (rax = rcx + rdx + r8, at the image's very start) and adds 100 to its result.

namespace {

using SumFn = int64_t(int64_t, int64_t, int64_t);

SumFn* g_original = nullptr;
vise_handle_t g_hook{};

int64_t detour(int64_t a, int64_t b, int64_t c)
{
    return g_original(a, b, c) + 100;
}

} // namespace

VISE_PLUGIN_ENTRY(const vise_host_api_v1* host, vise_plugin_info_v1* info)
{
    const vise::Host api(host);
    if (const auto status = api.check(); status != VISE_OK)
        return status;
    if (const auto status = vise::fill_info(info, "hook-fixture", "1", "VISE"); status != VISE_OK)
        return status;
    return api.register_hook(0u, &detour, &g_original, &g_hook);
}

VISE_PLUGIN_SHUTDOWN(const vise_host_api_v1*)
{
}
