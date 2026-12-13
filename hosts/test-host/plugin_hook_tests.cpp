#include <vise/offline_core.hpp>
#include <vise.hpp>

#include "hook_test_page.hpp"

#include <array>
#include <cstddef>
#include <cstdint>
#include <cstring>

// ABI 1.6: game function hooks as a plugin sees them, through its host table.

namespace {

using vise::offline::Core;

const vise_host_api_v1* first_api;

vise_status_t VISE_CALL init_first(const vise_host_api_v1* host, vise_plugin_info_v1* info)
{
    first_api = host;
    return vise::fill_info(info, "first", "1", "test");
}

#if VISE_TEST_WIN64

const vise_host_api_v1* second_api;

vise_status_t VISE_CALL init_second(const vise_host_api_v1* host, vise_plugin_info_v1* info)
{
    second_api = host;
    return vise::fill_info(info, "second", "1", "test");
}

using HookSumFn = int64_t(int64_t, int64_t, int64_t);

HookSumFn* g_hook_original = nullptr;
HookSumFn* g_hook_original_second = nullptr;
int g_hook_calls = 0;

int64_t hook_detour(int64_t a, int64_t b, int64_t c)
{
    ++g_hook_calls;
    return g_hook_original(a, b, c) + 100;
}

int64_t hook_detour_second(int64_t a, int64_t b, int64_t c)
{
    return g_hook_original_second(a, b, c) + 1000;
}

void VISE_CALL throwing_tick(void*, double)
{
    throw 66;
}

// A stand-in for the game image: one page of small functions.
struct HookTestImage {
    static constexpr uint8_t sum_code[] = {
        0x48, 0x89, 0xC8, // mov rax, rcx
        0x48, 0x01, 0xD0, // add rax, rdx
        0x4C, 0x01, 0xC0, // add rax, r8
        0xC3,
    };
    static constexpr uint64_t sum_rva = 0x00u;
    static constexpr uint64_t other_rva = 0x40u;
    static constexpr uint64_t thunk_rva = 0x80u;
    static constexpr uint64_t crooked_rva = 0xC4u; // its jump would cross an 8-byte boundary
    static constexpr uint64_t many_rva = 0x400u;   // hook_capacity + 1 functions, 16 bytes apart

    hook_test::CodePage page;
    std::array<uint8_t, hook_test::CodePage::size> pristine{};

    bool build()
    {
        CHECK(page.allocate());
        std::memset(page.bytes, 0xCC, hook_test::CodePage::size);
        for (const uint64_t rva : {sum_rva, other_rva, crooked_rva})
            std::memcpy(page.bytes + rva, sum_code, sizeof(sum_code));
        for (std::size_t i = 0; i <= Core::hook_capacity; ++i)
            std::memcpy(page.bytes + many_rva + 16u * i, sum_code, sizeof(sum_code));
        const uint8_t thunk[] = {0xE9, 0x7B, 0xFF, 0xFF, 0xFF}; // jmp sum
        std::memcpy(page.bytes + thunk_rva, thunk, sizeof(thunk));
        std::memcpy(pristine.data(), page.bytes, pristine.size());
        CHECK(page.protect(0u, hook_test::CodePage::size, PAGE_EXECUTE_READ));
        return true;
    }

    void attach(Core& core) const
    {
        core.set_target_image(reinterpret_cast<uint64_t>(page.bytes), hook_test::CodePage::size,
                              0x1234u, "test");
        core.set_hooks_enabled(true);
    }

    HookSumFn* fn(uint64_t rva) const
    {
        return hook_test::void_to_fn_ptr<HookSumFn*>(page.bytes + rva);
    }

    bool untouched() const
    {
        return std::memcmp(page.bytes, pristine.data(), pristine.size()) == 0;
    }
};

bool g_failed_start_hooked = false;

// Hooks from its init, the usual place, and then reports that it cannot start.
vise_status_t VISE_CALL init_hook_then_fail(const vise_host_api_v1* host,
                                            vise_plugin_info_v1* info)
{
    (void)vise::fill_info(info, "fails", "1", "test");
    vise_handle_t handle{};
    g_failed_start_hooked =
        vise::Host(host).register_hook(HookTestImage::sum_rva, &hook_detour, &g_hook_original,
                                       &handle) == VISE_OK;
    return VISE_ERR_UNAVAILABLE;
}

struct HookShutdownState {
    vise_handle_t handle{};
    HookSumFn* fn = nullptr;
    int64_t sum_seen = 0;
    vise_status_t unregister_status = VISE_OK;
    bool ran = false;
};
HookShutdownState* g_hook_shutdown = nullptr;

void VISE_CALL hook_shutdown(const vise_host_api_v1* host)
{
    auto& state = *g_hook_shutdown;
    state.ran = true;
    state.sum_seen = state.fn(1, 2, 3);
    state.unregister_status = vise::Host(host).unregister_hook(state.handle);
}

bool hooks_on_windows()
{
    constexpr auto sum_rva = HookTestImage::sum_rva;
    constexpr auto other_rva = HookTestImage::other_rva;

    // 1. Descriptor checks, refusals, and the whole life of a hook across two plugins.
    {
        HookTestImage image;
        CHECK(image.build());
        Core core;
        Core::Plugin plugin(core);
        Core::Plugin other(core);
        CHECK(plugin.start(init_first) == VISE_OK);
        CHECK(other.start(init_second) == VISE_OK);
        const vise::Host api(first_api);
        const vise::Host api2(second_api);

        // A target image alone is not enough: the host has to turn hooks on.
        core.set_target_image(reinterpret_cast<uint64_t>(image.page.bytes),
                              hook_test::CodePage::size, 0x1234u, "test");
        vise_handle_t h{7u, 7u};
        CHECK(!api.has_hooks());
        CHECK(api.register_hook(sum_rva, &hook_detour, &g_hook_original, &h) ==
              VISE_ERR_NOT_SUPPORTED);
        CHECK(!vise_handle_valid(h));
        image.attach(core);
        CHECK(api.has_hooks() && api2.has_hooks());

        HookSumFn* const sum = image.fn(sum_rva);
        CHECK(sum(1, 2, 3) == 6);

        vise_hook_desc_v1 desc{};
        CHECK(api.register_hook(nullptr, &h) == VISE_ERR_INVALID_ARG);
        CHECK(api.register_hook(&desc, &h) == VISE_ERR_INVALID_ARG); // size 0
        desc.size = sizeof(desc);
        desc.target_rva = sum_rva;
        desc.detour = hook_test::fn_ptr_to_void(&hook_detour);
        CHECK(api.register_hook(&desc, nullptr) == VISE_ERR_INVALID_ARG);
        // Otherwise complete, but from a struct smaller than this ABI's.
        desc.size = sizeof(desc) - 1u;
        CHECK(api.register_hook(&desc, &h) == VISE_ERR_INVALID_ARG);
        desc.size = sizeof(desc);
        desc.flags = 1u;
        CHECK(api.register_hook(&desc, &h) == VISE_ERR_INVALID_ARG);
        desc.flags = 0u;
        desc.reserved = 1u;
        CHECK(api.register_hook(&desc, &h) == VISE_ERR_INVALID_ARG);
        desc.reserved = 0u;
        desc.detour = nullptr;
        CHECK(api.register_hook(&desc, &h) == VISE_ERR_INVALID_ARG);
        int not_code = 0;
        desc.detour = &not_code;
        CHECK(api.register_hook(&desc, &h) == VISE_ERR_INVALID_ARG);
        desc.detour = hook_test::fn_ptr_to_void(&hook_detour);
        for (const uint64_t outside : {uint64_t{hook_test::CodePage::size},
                                       uint64_t{hook_test::CodePage::size} - 4u,
                                       ~uint64_t{0}}) {
            desc.target_rva = outside;
            CHECK(api.register_hook(&desc, &h) == VISE_ERR_INVALID_ARG);
        }
        desc.target_rva = sum_rva;
        desc.expected_len = 4u; // a length with no bytes
        CHECK(api.register_hook(&desc, &h) == VISE_ERR_INVALID_ARG);
        desc.expected = HookTestImage::sum_code;
        desc.expected_len = VISE_HOOK_MAX_EXPECTED_BYTES + 1u;
        CHECK(api.register_hook(&desc, &h) == VISE_ERR_INVALID_ARG);

        // The function is not the one the plugin expects.
        std::array<uint8_t, sizeof(HookTestImage::sum_code)> wrong{};
        std::memcpy(wrong.data(), HookTestImage::sum_code, wrong.size());
        wrong[1] ^= 0x01u;
        CHECK(api.register_hook(sum_rva, &hook_detour, &g_hook_original, &h, wrong) ==
              VISE_ERR_NOT_FOUND);
        // Functions whose start cannot be moved.
        CHECK(api.register_hook(HookTestImage::thunk_rva, &hook_detour, &g_hook_original, &h) ==
              VISE_ERR_NOT_SUPPORTED);
        CHECK(api.register_hook(HookTestImage::crooked_rva, &hook_detour, &g_hook_original, &h) ==
              VISE_ERR_NOT_SUPPORTED);
        CHECK(!vise_handle_valid(h) && g_hook_original == nullptr);
        CHECK(core.hook_count() == 0u && !plugin.used_hooks() && image.untouched());

        // Install, with the expected bytes this time.
        g_hook_calls = 0;
        CHECK(api.register_hook(sum_rva, &hook_detour, &g_hook_original, &h,
                                HookTestImage::sum_code) == VISE_OK);
        CHECK(vise_handle_valid(h) && core.hook_count() == 1u);
        CHECK(plugin.used_hooks() && !other.used_hooks());
        CHECK(sum(1, 2, 3) == 106 && g_hook_calls == 1);
        CHECK(g_hook_original != nullptr && g_hook_original(1, 2, 3) == 6 && g_hook_calls == 1);

        // One hook per function, whoever asks; the loser's output is left alone.
        vise_handle_t dup{};
        CHECK(api.register_hook(sum_rva, &hook_detour_second, &g_hook_original_second, &dup) ==
              VISE_ERR_ALREADY_REGISTERED);
        CHECK(api2.register_hook(sum_rva, &hook_detour_second, &g_hook_original_second, &dup) ==
              VISE_ERR_ALREADY_REGISTERED);
        CHECK(!vise_handle_valid(dup) && g_hook_original_second == nullptr);
        // A hook belongs to the plugin that made it.
        CHECK(api2.unregister_hook(h) == VISE_ERR_NOT_FOUND && sum(1, 2, 3) == 106);

        // The other plugin hooks another function, with no original asked for.
        vise_handle_t h2{};
        CHECK(api2.register_hook(other_rva, &hook_detour, nullptr, &h2) == VISE_OK);
        CHECK(core.hook_count() == 2u && other.used_hooks());
        CHECK(h2.id != h.id);
        CHECK(image.fn(other_rva)(1, 2, 3) == 106);

        // Remove: the function is itself again, the handle is stale, and the
        // original can still be called.
        CHECK(api.unregister_hook(h) == VISE_OK);
        CHECK(sum(1, 2, 3) == 6 && core.hook_count() == 1u);
        CHECK(api.unregister_hook(h) == VISE_ERR_NOT_FOUND);
        CHECK(g_hook_original(1, 2, 3) == 6);

        // The slot's next hook has a handle of its own.
        vise_handle_t again{};
        CHECK(api.register_hook(sum_rva, &hook_detour, &g_hook_original, &again) == VISE_OK);
        CHECK(again.id == h.id && again.generation != h.generation);
        CHECK(api.unregister_hook(h) == VISE_ERR_NOT_FOUND && sum(1, 2, 3) == 106);

        // Stopping a plugin removes its hooks and nobody else's.
        plugin.stop();
        CHECK(sum(1, 2, 3) == 6 && core.hook_count() == 1u);
        CHECK(image.fn(other_rva)(1, 2, 3) == 106);
        CHECK(plugin.used_hooks()); // its module still has to stay loaded
        CHECK(api2.unregister_hook(again) == VISE_ERR_NOT_FOUND);
        other.stop();
        CHECK(core.hook_count() == 0u && image.untouched());
        g_hook_original = nullptr;
    }

    // 2. Hooks are gone before vise_plugin_shutdown runs.
    {
        HookTestImage image;
        CHECK(image.build());
        Core core;
        image.attach(core);
        HookShutdownState state;
        state.fn = image.fn(sum_rva);
        g_hook_shutdown = &state;
        Core::Plugin plugin(core);
        CHECK(plugin.start(init_first, hook_shutdown) == VISE_OK);
        const vise::Host api(first_api);
        CHECK(api.register_hook(sum_rva, &hook_detour, &g_hook_original, &state.handle) ==
              VISE_OK);
        CHECK(state.fn(1, 2, 3) == 106);
        plugin.stop();
        g_hook_shutdown = nullptr;
        CHECK(state.ran && state.sum_seen == 6);
        CHECK(state.unregister_status == VISE_ERR_NOT_FOUND);
        // Nothing can be hooked through a stopped plugin's table.
        vise_handle_t late{};
        CHECK(api.register_hook(sum_rva, &hook_detour, &g_hook_original, &late) ==
              VISE_ERR_UNAVAILABLE);
        CHECK(core.hook_count() == 0u && image.untouched());
    }

    // 3. A plugin that faults is quarantined and loses its hooks.
    {
        HookTestImage image;
        CHECK(image.build());
        Core core;
        image.attach(core);
        Core::Plugin plugin(core);
        CHECK(plugin.start(init_first) == VISE_OK);
        const vise::Host api(first_api);
        vise_handle_t h{};
        vise_handle_t tick{};
        CHECK(api.register_hook(sum_rva, &hook_detour, &g_hook_original, &h) == VISE_OK);
        CHECK(api.register_tick(throwing_tick, nullptr, &tick) == VISE_OK);
        CHECK(image.fn(sum_rva)(1, 2, 3) == 106);
        (void)core.dispatch(0.016);
        CHECK(plugin.faulted() && plugin.used_hooks());
        CHECK(core.hook_count() == 0u && image.untouched());
        CHECK(image.fn(sum_rva)(1, 2, 3) == 6);
    }

    // 4. Something else writes over a hook: it cannot be removed, so it stays.
    {
        HookTestImage image;
        CHECK(image.build());
        Core core;
        image.attach(core);
        Core::Plugin plugin(core);
        Core::Plugin other(core);
        CHECK(plugin.start(init_first) == VISE_OK);
        CHECK(other.start(init_second) == VISE_OK);
        const vise::Host api(first_api);
        const vise::Host api2(second_api);
        vise_handle_t h{};
        CHECK(api.register_hook(sum_rva, &hook_detour, &g_hook_original, &h) == VISE_OK);

        uint8_t* const jump_end = image.page.bytes + sum_rva + 4u;
        const uint8_t jump_byte = *jump_end;
        CHECK(hook_test::write_code_byte(jump_end, static_cast<uint8_t>(jump_byte ^ 0x01u)));
        CHECK(api.unregister_hook(h) == VISE_ERR_UNAVAILABLE);
        CHECK(core.hook_count() == 1u && *jump_end == (jump_byte ^ 0x01u));
        // Put right again, the same handle removes it.
        CHECK(hook_test::write_code_byte(jump_end, jump_byte));
        CHECK(api.unregister_hook(h) == VISE_OK && image.untouched());

        // The same at plugin stop: the hook is left in place, owned by no one,
        // and new calls skip the stopped plugin's detour. A new install has a
        // new stub, so its jump has its own last byte.
        CHECK(api.register_hook(sum_rva, &hook_detour, &g_hook_original, &h) == VISE_OK);
        const uint8_t jump_byte2 = *jump_end;
        CHECK(hook_test::write_code_byte(jump_end, static_cast<uint8_t>(jump_byte2 ^ 0x01u)));
        plugin.stop();
        CHECK(core.hook_count() == 0u && *jump_end == (jump_byte2 ^ 0x01u));
        CHECK(api.unregister_hook(h) == VISE_ERR_NOT_FOUND);
        vise_handle_t h2{};
        CHECK(api2.register_hook(sum_rva, &hook_detour_second, &g_hook_original_second, &h2) ==
              VISE_ERR_ALREADY_REGISTERED);
        // Once the function can be restored, the next plugin to ask gets it.
        CHECK(hook_test::write_code_byte(jump_end, jump_byte2));
        CHECK(image.fn(sum_rva)(1, 2, 3) == 6);
        CHECK(api2.register_hook(sum_rva, &hook_detour_second, &g_hook_original_second, &h2) ==
              VISE_OK);
        CHECK(image.fn(sum_rva)(1, 2, 3) == 1006 && core.hook_count() == 1u);
        other.stop();
        CHECK(image.untouched());
        g_hook_original_second = nullptr;
    }

    // 5. Every slot in use.
    {
        HookTestImage image;
        CHECK(image.build());
        Core core;
        image.attach(core);
        Core::Plugin plugin(core);
        CHECK(plugin.start(init_first) == VISE_OK);
        const vise::Host api(first_api);
        std::array<vise_handle_t, Core::hook_capacity> handles{};
        for (std::size_t i = 0; i < handles.size(); ++i) {
            CHECK(api.register_hook(HookTestImage::many_rva + 16u * i, &hook_detour,
                                    &g_hook_original_second, &handles[i]) == VISE_OK);
        }
        CHECK(core.hook_count() == Core::hook_capacity);
        vise_handle_t extra{};
        const uint64_t last_rva = HookTestImage::many_rva + 16u * Core::hook_capacity;
        CHECK(api.register_hook(last_rva, &hook_detour, &g_hook_original_second, &extra) ==
              VISE_ERR_OUT_OF_MEMORY);
        CHECK(api.unregister_hook(handles[3]) == VISE_OK);
        CHECK(api.register_hook(last_rva, &hook_detour, &g_hook_original_second, &extra) ==
              VISE_OK);
        CHECK(extra.id == handles[3].id && extra.generation != handles[3].generation);
        plugin.stop();
        CHECK(core.hook_count() == 0u && image.untouched());
        g_hook_original_second = nullptr;
    }

    // 6. A larger descriptor, as a later ABI may send, is read as this one.
    {
        HookTestImage image;
        CHECK(image.build());
        Core core;
        image.attach(core);
        Core::Plugin plugin(core);
        CHECK(plugin.start(init_first) == VISE_OK);
        const vise::Host api(first_api);
        struct {
            vise_hook_desc_v1 desc;
            uint64_t later[2];
        } bigger{};
        bigger.desc.size = sizeof(bigger);
        bigger.desc.target_rva = sum_rva;
        bigger.desc.detour = hook_test::fn_ptr_to_void(&hook_detour);
        bigger.desc.original = reinterpret_cast<void**>(&g_hook_original);
        vise_handle_t h{};
        CHECK(api.register_hook(&bigger.desc, &h) == VISE_OK);
        CHECK(image.fn(sum_rva)(1, 2, 3) == 106);
        plugin.stop();
        CHECK(core.hook_count() == 0u && image.untouched());
        g_hook_original = nullptr;
    }

    // 7. A plugin that hooks from its init and then fails to start leaves no hook.
    {
        HookTestImage image;
        CHECK(image.build());
        Core core;
        image.attach(core);
        Core::Plugin plugin(core);
        g_failed_start_hooked = false;
        CHECK(plugin.start(init_hook_then_fail) == VISE_ERR_UNAVAILABLE);
        CHECK(g_failed_start_hooked && plugin.used_hooks());
        CHECK(core.hook_count() == 0u && image.untouched());
        CHECK(image.fn(sum_rva)(1, 2, 3) == 6);
        g_hook_original = nullptr;
    }
    return true;
}

#endif // VISE_TEST_WIN64

bool abi_16_hooks()
{
    // Off by default, and off without a game image.
    {
        Core core;
        Core::Plugin plugin(core);
        CHECK(plugin.start(init_first) == VISE_OK);
        const vise::Host api(first_api);
        CHECK(!core.hooks_enabled() && !api.has_hooks());

        int stand_in = 0;
        vise_hook_desc_v1 desc{};
        desc.size = sizeof(desc);
        desc.target_rva = 0x10u;
        desc.detour = &stand_in;
        vise_handle_t h{7u, 7u};
        CHECK(api.register_hook(&desc, &h) == VISE_ERR_NOT_SUPPORTED);
        CHECK(!vise_handle_valid(h));
        core.set_hooks_enabled(true);
        CHECK(!core.hooks_enabled() && !api.has_hooks());
        h = {7u, 7u};
        CHECK(api.register_hook(&desc, &h) == VISE_ERR_NOT_SUPPORTED);
        CHECK(!vise_handle_valid(h));
        CHECK(api.unregister_hook({200u, 1u}) == VISE_ERR_NOT_FOUND);
        CHECK(api.unregister_hook({}) == VISE_ERR_NOT_FOUND);
        CHECK(core.hook_count() == 0u && !plugin.used_hooks());

#if !VISE_TEST_WIN64
        // Function hooks exist on Windows x64 only.
        core.set_target_image(0x140000000u, 0x1000u, 0x1234u, "test");
        CHECK(!core.hooks_enabled() && !api.has_hooks());
        CHECK(api.register_hook(&desc, &h) == VISE_ERR_NOT_SUPPORTED);
#endif
        plugin.stop();
    }

    // A host table from before ABI 1.6 has no hook functions.
    {
        Core core;
        Core::Plugin plugin(core);
        CHECK(plugin.start(init_first) == VISE_OK);
        vise_host_api_v1 older = *first_api;
        older.size = static_cast<uint32_t>(offsetof(vise_host_api_v1, register_hook));
        const vise::Host api(&older);
        vise_hook_desc_v1 desc{};
        vise_handle_t h{};
        CHECK(api.register_hook(&desc, &h) == VISE_ERR_NOT_SUPPORTED);
        CHECK(api.unregister_hook(h) == VISE_ERR_NOT_SUPPORTED);
        plugin.stop();
    }

#if VISE_TEST_WIN64
    return hooks_on_windows();
#else
    return true;
#endif
}

} // namespace

int main()
{
    if (!abi_16_hooks())
        return 1;
#if !VISE_TEST_WIN64
    std::puts("Windows x64 plugin hook execution tests skipped");
#endif
    std::puts("VISE plugin hook tests passed");
    return 0;
}
