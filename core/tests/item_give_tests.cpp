#include <vise/item_give.hpp>

#include <csignal>
#include <cstdint>
#include <cstdio>
#include <string>

namespace {

int g_failures = 0;

void check(bool condition, const char* expr, int line)
{
    if (!condition) {
        std::fprintf(stderr, "FAIL [line %d]: %s\n", line, expr);
        ++g_failures;
    }
}

#define CHECK(expr) check((expr), #expr, __LINE__)

void trigger_fault()
{
#if defined(_WIN32)
    const volatile uintptr_t addr = 0x40u;
    *reinterpret_cast<volatile int*>(addr) = 1;
#else
    std::raise(SIGSEGV);
#endif
}

int g_dispatch_calls = 0;
uint32_t g_dispatch_arg_count = 0u;
uint64_t g_dispatch_args[32]{};
uint64_t g_dispatch_result = 0x28400000u;
vise_status_t g_dispatch_status = VISE_OK;
uint32_t g_fake_token = 0x5678u;

vise_status_t fake_dispatch_give(void*, vise::core::NativeCallContext& ctx) noexcept
{
    ++g_dispatch_calls;
    g_dispatch_arg_count = ctx.arg_count;
    for (uint32_t i = 0u; i < ctx.arg_count && i < 32u; ++i)
        g_dispatch_args[i] = ctx.args[i];
    if (g_dispatch_status != VISE_OK)
        return g_dispatch_status;
    ctx.set_return_u64(g_dispatch_result);
    return VISE_OK;
}

uint32_t fake_find_token() noexcept
{
    return g_fake_token;
}

int g_pin_calls = 0;
uint32_t g_pin_handle_seq = 0u;
uint64_t g_pinned_task = 0u;
bool g_pin_write_handle = false;

void fake_pin_task(void* holder, void* task)
{
    ++g_pin_calls;
    g_pinned_task = static_cast<uint64_t>(reinterpret_cast<uintptr_t>(task));
    if (g_pin_write_handle)
        *static_cast<uint32_t*>(holder) = ++g_pin_handle_seq;
}

void fault_pin_task(void*, void*)
{
    trigger_fault();
}

uint32_t g_unpin_calls = 0u;
uint32_t g_complete_handle = 0u;
uintptr_t g_collector_owner = 1u;
bool g_thread_is_ready = true;

void fake_unpin_task(void* holder, void*)
{
    if (*static_cast<uint32_t*>(holder) != 0u)
        ++g_unpin_calls;
}

void fault_unpin_task(void*, void*)
{
    trigger_fault();
}

bool thread_ready() noexcept
{
    return g_thread_is_ready;
}

bool thread_not_ready() noexcept
{
    return false;
}

uintptr_t fake_collector() noexcept
{
    return g_collector_owner;
}

bool fake_finished(uintptr_t, uint32_t handle) noexcept
{
    return handle != 0u && handle <= g_complete_handle;
}

std::string g_last_fault_step;
int g_fault_callbacks = 0;

void record_fault(const char* step, const void*, const vise::core::FaultReport&) noexcept
{
    ++g_fault_callbacks;
    g_last_fault_step = step ? step : "";
}

void reset_fakes()
{
    g_dispatch_calls = 0;
    g_dispatch_arg_count = 0u;
    for (auto& arg : g_dispatch_args)
        arg = 0u;
    g_dispatch_result = 0x28400000u;
    g_dispatch_status = VISE_OK;
    g_fake_token = 0x5678u;
    g_pin_calls = 0;
    g_pin_handle_seq = 0u;
    g_pinned_task = 0u;
    g_pin_write_handle = false;
    g_unpin_calls = 0u;
    g_complete_handle = 0u;
    g_collector_owner = 1u;
    g_thread_is_ready = true;
    g_last_fault_step.clear();
    g_fault_callbacks = 0;
}

vise::core::NativeCallContext make_call(uint64_t ped_lo, uint64_t ped_hi, uint32_t item,
                                        int32_t count)
{
    vise::core::NativeCallContext ctx{};
    ctx.push_u64(ped_lo);
    ctx.push_u64(ped_hi);
    ctx.push_u64(item);
    ctx.push_u64(static_cast<uint64_t>(static_cast<uint32_t>(count)));
    return ctx;
}

void wire(vise::core::ItemGiveNative& native, vise::core::NativeRegistry& registry)
{
    native.natives = &registry;
    native.find_vehicle_task_token = &fake_find_token;
    native.thread_ready = &thread_ready;
    native.pin_task = &fake_pin_task;
}

void test_dispatches_with_token_and_pins()
{
    reset_fakes();
    vise::core::NativeRegistry registry;
    CHECK(registry.register_native(vise::core::item_give_game_native_hash, &fake_dispatch_give) ==
          VISE_OK);
    vise::core::ItemGiveNative native{};
    wire(native, registry);

    auto ctx = make_call(0x1122334455667788u, 0x99AAu, 0x1B06D571u, 1);
    CHECK(vise::core::item_give_native(&native, ctx) == VISE_OK);
    CHECK(ctx.return_i32() == 1);
    CHECK(g_dispatch_calls == 1);
    CHECK(g_dispatch_arg_count == 10u);
    CHECK(g_dispatch_args[0] == 0x1122334455667788u); // ped, low cell
    CHECK(g_dispatch_args[1] == 0x99AAu);             // ped, high cell
    CHECK(g_dispatch_args[2] == 0u);
    CHECK(g_dispatch_args[3] == 0u);
    CHECK(g_dispatch_args[4] == 0x1B06D571u);
    CHECK(g_dispatch_args[5] == (1u | (0xFFFFFFFFull << 32u)));
    CHECK(g_dispatch_args[6] == (0xE4DF46D5ull << 32u));
    CHECK(g_dispatch_args[7] == (1u | (2ull << 32u))); // default fit: swap, remove the old
    CHECK(g_dispatch_args[8] == 0u);
    CHECK(g_dispatch_args[9] == 0x5678u); // vehicle task token
    CHECK(g_pin_calls == 1);
    CHECK(g_pinned_task == 0x28400000u);

    auto many = make_call(7u, 0u, 0xAABBCCDDu, 250);
    CHECK(vise::core::item_give_native(&native, many) == VISE_OK);
    CHECK(many.return_i32() == 1);
    CHECK(g_dispatch_args[5] == (250u | (0xFFFFFFFFull << 32u)));

    // The fit cell, as the title's own menu fills it.
    const uint64_t cells[4] = {0u, 1u | (1ull << 32u), 1u | (2ull << 32u), 2u};
    for (uint32_t fit = 0u; fit < 4u; ++fit) {
        auto with_fit = make_call(7u, 0u, 0x1B06D571u, 1);
        with_fit.push_u64(fit);
        CHECK(vise::core::item_give_native(&native, with_fit) == VISE_OK);
        CHECK(with_fit.return_i32() == 1);
        CHECK(g_dispatch_arg_count == 10u);
        CHECK(g_dispatch_args[7] == cells[fit]);
    }
}

void test_refuses_without_task_token()
{
    reset_fakes();
    g_fake_token = 0u;
    vise::core::NativeRegistry registry;
    CHECK(registry.register_native(vise::core::item_give_game_native_hash, &fake_dispatch_give) ==
          VISE_OK);
    vise::core::ItemGiveNative native{};
    wire(native, registry);

    auto ctx = make_call(7u, 0u, 0x1B06D571u, 1);
    CHECK(vise::core::item_give_native(&native, ctx) == VISE_OK);
    CHECK(ctx.return_i32() == 0);
    CHECK(g_dispatch_calls == 0);
    CHECK(g_pin_calls == 0);
}

void test_rejects_bad_input_without_calling_game()
{
    reset_fakes();
    vise::core::NativeRegistry registry;
    CHECK(registry.register_native(vise::core::item_give_game_native_hash, &fake_dispatch_give) ==
          VISE_OK);
    vise::core::ItemGiveNative native{};
    wire(native, registry);

    auto no_ped = make_call(0u, 0u, 0x1B06D571u, 1);
    CHECK(vise::core::item_give_native(&native, no_ped) == VISE_ERR_INVALID_ARG);
    auto no_item = make_call(7u, 0u, 0u, 1);
    CHECK(vise::core::item_give_native(&native, no_item) == VISE_ERR_INVALID_ARG);
    auto none = make_call(7u, 0u, 0x1B06D571u, 0);
    CHECK(vise::core::item_give_native(&native, none) == VISE_ERR_INVALID_ARG);
    auto negative = make_call(7u, 0u, 0x1B06D571u, -3);
    CHECK(vise::core::item_give_native(&native, negative) == VISE_ERR_INVALID_ARG);
    auto too_many = make_call(7u, 0u, 0x1B06D571u, 65536);
    CHECK(vise::core::item_give_native(&native, too_many) == VISE_ERR_INVALID_ARG);
    auto short_call = make_call(7u, 0u, 0x1B06D571u, 1);
    short_call.arg_count = 3u;
    CHECK(vise::core::item_give_native(&native, short_call) == VISE_ERR_INVALID_ARG);
    auto bad_fit = make_call(7u, 0u, 0x1B06D571u, 1);
    bad_fit.push_u64(4u);
    CHECK(vise::core::item_give_native(&native, bad_fit) == VISE_ERR_INVALID_ARG);
    auto long_call = make_call(7u, 0u, 0x1B06D571u, 1);
    long_call.push_u64(0u);
    long_call.push_u64(0u);
    CHECK(vise::core::item_give_native(&native, long_call) == VISE_ERR_INVALID_ARG);
    CHECK(g_dispatch_calls == 0);

    auto most = make_call(7u, 0u, 0x1B06D571u, 65535);
    CHECK(vise::core::item_give_native(&native, most) == VISE_OK);
    CHECK(most.return_i32() == 1);
    CHECK(g_dispatch_calls == 1);
}

void test_reports_dispatcher_refusal_and_no_task()
{
    reset_fakes();
    g_dispatch_status = VISE_ERR_UNAVAILABLE;
    vise::core::NativeRegistry registry;
    CHECK(registry.register_native(vise::core::item_give_game_native_hash, &fake_dispatch_give) ==
          VISE_OK);
    vise::core::ItemGiveNative native{};
    wire(native, registry);

    auto ctx = make_call(7u, 0u, 0x1B06D571u, 1);
    CHECK(vise::core::item_give_native(&native, ctx) == VISE_OK);
    CHECK(ctx.return_i32() == 0);
    CHECK(g_dispatch_calls == 1);
    CHECK(g_pin_calls == 0);

    // The game took the call but gave back no task object.
    g_dispatch_status = VISE_OK;
    g_dispatch_result = 0u;
    auto zero = make_call(7u, 0u, 0x1B06D571u, 1);
    CHECK(vise::core::item_give_native(&native, zero) == VISE_OK);
    CHECK(zero.return_i32() == 0);
    g_dispatch_result = 0x1234u;
    auto small = make_call(7u, 0u, 0x1B06D571u, 1);
    CHECK(vise::core::item_give_native(&native, small) == VISE_OK);
    CHECK(small.return_i32() == 0);
    CHECK(g_pin_calls == 0);
    CHECK(!native.disabled.load());

    // A game function the core could not find: the dispatcher refuses.
    reset_fakes();
    vise::core::NativeRegistry empty;
    vise::core::ItemGiveNative unregistered{};
    wire(unregistered, empty);
    auto missing = make_call(7u, 0u, 0x1B06D571u, 1);
    CHECK(vise::core::item_give_native(&unregistered, missing) == VISE_OK);
    CHECK(missing.return_i32() == 0);
}

void test_holder_exhaustion_collection_recycle_and_shutdown()
{
    reset_fakes();
    g_pin_write_handle = true;
    vise::core::NativeRegistry registry;
    CHECK(registry.register_native(vise::core::item_give_game_native_hash, &fake_dispatch_give) ==
          VISE_OK);
    vise::core::ItemGiveNative state{};
    wire(state, registry);
    state.collector = &fake_collector;
    state.finished = &fake_finished;
    state.unpin_task = &fake_unpin_task;

    for (unsigned i = 0u; i < 32u; ++i) {
        auto ctx = make_call(100u + i, 0u, 0x1B06D571u, 1);
        CHECK(vise::core::item_give_native(&state, ctx) == VISE_OK);
        CHECK(ctx.return_i32() == 1);
    }
    CHECK(state.pending.load() == 32u);
    CHECK(g_pin_calls == 32);

    // A 33rd give while all 32 holders are in flight is refused cleanly.
    auto full_ctx = make_call(999u, 0u, 0x1B06D571u, 1);
    CHECK(vise::core::item_give_native(&state, full_ctx) == VISE_OK);
    CHECK(full_ctx.return_i32() == 0);
    CHECK(g_dispatch_calls == 32);

    // Another collector, or off the script thread: nothing is released.
    g_complete_handle = 1u;
    g_collector_owner = 2u;
    vise::core::collect_item_tasks(state);
    CHECK(g_unpin_calls == 0u);
    g_collector_owner = 1u;
    g_thread_is_ready = false;
    vise::core::collect_item_tasks(state);
    CHECK(g_unpin_calls == 0u);

    // The next give collects the finished first holder and reuses it.
    g_thread_is_ready = true;
    auto recycled = make_call(1000u, 0u, 0x1B06D571u, 1);
    CHECK(vise::core::item_give_native(&state, recycled) == VISE_OK);
    CHECK(recycled.return_i32() == 1);
    CHECK(g_unpin_calls == 1u);
    CHECK(state.pending.load() == 32u);

    // Stopping refuses new gives while the finished ones drain to zero.
    state.stopping.store(true);
    g_complete_handle = g_pin_handle_seq;
    vise::core::collect_item_tasks(state);
    CHECK(state.pending.load() == 0u);
    CHECK(g_unpin_calls == g_pin_handle_seq);
    auto stopped = make_call(1001u, 0u, 0x1B06D571u, 1);
    CHECK(vise::core::item_give_native(&state, stopped) == VISE_ERR_UNAVAILABLE);
}

void test_finished_at_once_leaves_no_holder()
{
    // The pin helper writes no handle for a give the game finished at once:
    // nothing to collect, the holder stays free, the native stays on.
    reset_fakes();
    g_pin_write_handle = false;
    vise::core::NativeRegistry registry;
    CHECK(registry.register_native(vise::core::item_give_game_native_hash, &fake_dispatch_give) ==
          VISE_OK);
    vise::core::ItemGiveNative state{};
    wire(state, registry);
    state.collector = &fake_collector;
    state.finished = &fake_finished;
    state.unpin_task = &fake_unpin_task;

    for (unsigned i = 0u; i < 40u; ++i) {
        auto ctx = make_call(100u + i, 0u, 0x1B06D571u, 1);
        CHECK(vise::core::item_give_native(&state, ctx) == VISE_OK);
        CHECK(ctx.return_i32() == 1);
    }
    CHECK(state.pending.load() == 0u);
    CHECK(g_pin_calls == 40);
    CHECK(!state.disabled.load());
}

void test_faults_disable_native()
{
    reset_fakes();
    {
        vise::core::NativeRegistry registry;
        CHECK(registry.register_native(vise::core::item_give_game_native_hash,
                                       &fake_dispatch_give) == VISE_OK);
        vise::core::ItemGiveNative native{};
        wire(native, registry);
        native.pin_task = &fault_pin_task;
        native.on_fault = &record_fault;

        auto ctx = make_call(7u, 0u, 0x1B06D571u, 1);
        CHECK(vise::core::item_give_native(&native, ctx) == VISE_ERR_INTERNAL);
        CHECK(native.disabled.load());
        CHECK(g_last_fault_step == "pin_task");
        auto again = make_call(7u, 0u, 0x1B06D571u, 1);
        CHECK(vise::core::item_give_native(&native, again) == VISE_ERR_UNAVAILABLE);
        CHECK(g_dispatch_calls == 1);
    }

    reset_fakes();
    g_pin_write_handle = true;
    {
        vise::core::NativeRegistry registry;
        CHECK(registry.register_native(vise::core::item_give_game_native_hash,
                                       &fake_dispatch_give) == VISE_OK);
        vise::core::ItemGiveNative native{};
        wire(native, registry);
        native.collector = &fake_collector;
        native.finished = &fake_finished;
        native.unpin_task = &fault_unpin_task;
        native.on_fault = &record_fault;

        auto ctx = make_call(7u, 0u, 0x1B06D571u, 1);
        CHECK(vise::core::item_give_native(&native, ctx) == VISE_OK);
        CHECK(native.pending.load() == 1u);
        g_complete_handle = g_pin_handle_seq;
        vise::core::collect_item_tasks(native);
        CHECK(native.pending.load() == 0u);
        CHECK(native.disabled.load());
        CHECK(g_last_fault_step == "unpin_task");
    }
}

void test_refuses_off_thread_and_missing_parts()
{
    reset_fakes();
    auto ctx = make_call(7u, 0u, 0x1B06D571u, 1);
    CHECK(vise::core::item_give_native(nullptr, ctx) == VISE_ERR_INTERNAL);

    vise::core::NativeRegistry registry;
    CHECK(registry.register_native(vise::core::item_give_game_native_hash, &fake_dispatch_give) ==
          VISE_OK);

    vise::core::ItemGiveNative off_thread{};
    wire(off_thread, registry);
    off_thread.thread_ready = &thread_not_ready;
    CHECK(vise::core::item_give_native(&off_thread, ctx) == VISE_ERR_UNAVAILABLE);

    vise::core::ItemGiveNative no_thread_cb{};
    wire(no_thread_cb, registry);
    no_thread_cb.thread_ready = nullptr;
    CHECK(vise::core::item_give_native(&no_thread_cb, ctx) == VISE_ERR_UNAVAILABLE);

    vise::core::ItemGiveNative no_registry{};
    wire(no_registry, registry);
    no_registry.natives = nullptr;
    CHECK(vise::core::item_give_native(&no_registry, ctx) == VISE_ERR_INTERNAL);

    vise::core::ItemGiveNative no_token_finder{};
    wire(no_token_finder, registry);
    no_token_finder.find_vehicle_task_token = nullptr;
    CHECK(vise::core::item_give_native(&no_token_finder, ctx) == VISE_ERR_INTERNAL);

    vise::core::ItemGiveNative half_unpin{};
    wire(half_unpin, registry);
    half_unpin.unpin_task = &fake_unpin_task; // no `finished`
    CHECK(vise::core::item_give_native(&half_unpin, ctx) == VISE_ERR_UNAVAILABLE);

    CHECK(g_dispatch_calls == 0);
}

} // namespace

int main()
{
    test_dispatches_with_token_and_pins();
    test_refuses_without_task_token();
    test_rejects_bad_input_without_calling_game();
    test_reports_dispatcher_refusal_and_no_task();
    test_holder_exhaustion_collection_recycle_and_shutdown();
    test_finished_at_once_leaves_no_holder();
    test_faults_disable_native();
    test_refuses_off_thread_and_missing_parts();
    if (g_failures != 0) {
        std::fprintf(stderr, "%d failure(s)\n", g_failures);
        return 1;
    }
    std::printf("item give tests passed\n");
    return 0;
}
