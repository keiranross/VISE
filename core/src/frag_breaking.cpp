#include <vise/frag_breaking.hpp>

#include <cstddef>
#include <cstring>

namespace vise::core {
namespace {

// 1.0.2.1 addresses and the first bytes found there.
constexpr uintptr_t kResolveEntityRva = 0x007BA630u;
constexpr uintptr_t kFragInstanceRva = 0x04E258F0u;
constexpr uintptr_t kDisableBreakingRva = 0x00A0AA20u;
constexpr uintptr_t kDisableFragDamageRva = 0x0268C0F0u;

struct CodeCheck {
    uintptr_t rva;
    unsigned char bytes[16];
};

constexpr CodeCheck kChecks[] = {
    // push rsi; sub rsp,0x20; call ...; test rax,rax; je ...
    {kResolveEntityRva, {0x56, 0x48, 0x83, 0xEC, 0x20, 0xE8, 0x96, 0xCC, 0xC7, 0xFF, 0x48, 0x85,
                         0xC0, 0x74, 0x1E, 0x48}},
    // push rsi; sub rsp,0x20; movzx eax,byte [rcx+0x30]; mov rsi,rcx; and al,0xFE; cmp al,2
    {kFragInstanceRva, {0x56, 0x48, 0x83, 0xEC, 0x20, 0x0F, 0xB6, 0x41, 0x30, 0x48, 0x89, 0xCE,
                        0x24, 0xFE, 0x3C, 0x02}},
    // mov al,[rcx+0x1B8]; shl dl,4; and al,0xCF; or dl,al; or dl,0x20
    {kDisableBreakingRva, {0x8A, 0x81, 0xB8, 0x01, 0x00, 0x00, 0xC0, 0xE2, 0x04, 0x24, 0xCF, 0x08,
                           0xC2, 0x80, 0xCA, 0x20}},
    // mov al,[rcx+0x1B8]; shl dl,6; and al,0x3F; or dl,al; or dl,0x80
    {kDisableFragDamageRva, {0x8A, 0x81, 0xB8, 0x01, 0x00, 0x00, 0xC0, 0xE2, 0x06, 0x24, 0x3F, 0x08,
                             0xC2, 0x80, 0xCA, 0x80}},
};

struct ResolveCall {
    uintptr_t base = 0u;
    bool matches = false;
};

void resolve_thunk(void* user)
{
    auto& call = *static_cast<ResolveCall*>(user);
    for (const auto& check : kChecks) {
        if (std::memcmp(reinterpret_cast<const void*>(call.base + check.rva), check.bytes,
                        sizeof(check.bytes)) != 0)
            return;
    }
    call.matches = true;
}

struct alignas(16) SetCall {
    uint64_t handle[2]{}; // first, so 16-byte aligned like a script handle cell
    FragBreakingNative* native = nullptr;
    bool can_break = true;
    bool applied = false;
};

float* break_scale(void* frag) noexcept
{
    return reinterpret_cast<float*>(static_cast<unsigned char*>(frag) + frag_break_scale_offset);
}

void set_thunk(void* user)
{
    auto& call = *static_cast<SetCall*>(user);
    auto& native = *call.native;
    const FragBreakingGame& game = native.game;
    void* entity = game.resolve_entity(call.handle);
    if (!entity)
        return;
    void* frag = game.frag_instance(entity);
    if (!frag)
        return;
    const bool disabled = !call.can_break;
    game.set_disable_breaking(frag, disabled);
    game.set_disable_frag_damage(frag, disabled);

    // The break scale: remembered when first set to 0, put back after.
    FragBreakingNative::Saved* slot = nullptr;
    FragBreakingNative::Saved* free_slot = nullptr;
    for (auto& s : native.saved) {
        if (s.frag == frag)
            slot = &s;
        else if (!s.frag && !free_slot)
            free_slot = &s;
    }
    float* scale = break_scale(frag);
    if (disabled) {
        if (!slot && free_slot) {
            free_slot->frag = frag;
            free_slot->scale = *scale > 0.0f ? *scale : 1.0f;
        }
        *scale = 0.0f;
    } else {
        *scale = slot ? slot->scale : 1.0f;
        if (slot)
            *slot = {};
    }
    call.applied = true;
}

} // namespace

const char* resolve_frag_breaking(uintptr_t image_base, FragBreakingGame& out) noexcept
{
    if (image_base == 0u)
        return "no image base";
    ResolveCall call{image_base};
    if (invoke_guarded(resolve_thunk, &call).faulted)
        return "the fragment code could not be read";
    if (!call.matches)
        return "the fragment code's bytes differ from 1.0.2.1";
    out = {};
    out.resolve_entity = reinterpret_cast<void* (*)(const void*)>(image_base + kResolveEntityRva);
    out.frag_instance = reinterpret_cast<void* (*)(void*)>(image_base + kFragInstanceRva);
    out.set_disable_breaking = reinterpret_cast<void (*)(void*, bool)>(image_base + kDisableBreakingRva);
    out.set_disable_frag_damage =
        reinterpret_cast<void (*)(void*, bool)>(image_base + kDisableFragDamageRva);
    return nullptr;
}

vise_status_t frag_breaking_native(void* user, NativeCallContext& ctx) noexcept
{
    auto& native = *static_cast<FragBreakingNative*>(user);
    if (native.disabled.load(std::memory_order_acquire) || !native.game.resolve_entity ||
        !native.game.frag_instance || !native.game.set_disable_breaking ||
        !native.game.set_disable_frag_damage)
        return VISE_ERR_UNAVAILABLE;
    if (ctx.arg_count < frag_breaking_native_args)
        return VISE_ERR_INVALID_ARG;
    SetCall call{};
    call.native = &native;
    call.handle[0] = ctx.arg_u64(0);
    call.handle[1] = ctx.arg_u64(1);
    call.can_break = (ctx.arg_u64(2) & 0xFFu) != 0u;
    if (call.handle[0] == 0u) {
        ctx.set_return_i32(0);
        return VISE_OK;
    }
    const FaultReport report = invoke_guarded(set_thunk, &call);
    if (report.faulted) {
        native.disabled.store(true, std::memory_order_release);
        if (native.on_fault)
            native.on_fault(reinterpret_cast<const void*>(native.game.frag_instance), report);
        return VISE_ERR_UNAVAILABLE;
    }
    ctx.set_return_i32(call.applied ? 1 : 0);
    return VISE_OK;
}

} // namespace vise::core
