#include "vicehook_pad.hpp"

#include <vise/compat/vicehook_v010.h>

#include <algorithm>
#include <array>
#include <atomic>
#include <cstdlib>

namespace vise::compat {
namespace {

constexpr WORD kPadNavigation = 0x300Fu; // A, B and d-pad.

struct PadPacket {
    DWORD sequence;
    VhPad pad;
};
static_assert(sizeof(PadPacket) == 16);

template <typename Function>
Function symbol(HMODULE module, const char* name) noexcept
{
    return module ? reinterpret_cast<Function>(GetProcAddress(module, name)) : nullptr;
}

void merge_pad(VhPad& combined, const VhPad& pad) noexcept
{
    const auto strongest = [](SHORT a, SHORT b) {
        return std::abs(static_cast<int>(a)) >= std::abs(static_cast<int>(b)) ? a : b;
    };
    combined.buttons |= pad.buttons;
    combined.leftTrigger = std::max(combined.leftTrigger, pad.leftTrigger);
    combined.rightTrigger = std::max(combined.rightTrigger, pad.rightTrigger);
    combined.thumbLX = strongest(combined.thumbLX, pad.thumbLX);
    combined.thumbLY = strongest(combined.thumbLY, pad.thumbLY);
    combined.thumbRX = strongest(combined.thumbRX, pad.thumbRX);
    combined.thumbRY = strongest(combined.thumbRY, pad.thumbRY);
}

bool pad_in_use(const VhPad& pad) noexcept
{
    return pad.buttons != 0 || pad.leftTrigger != 0 || pad.rightTrigger != 0 ||
           pad.thumbLX != 0 || pad.thumbLY != 0 || pad.thumbRX != 0 || pad.thumbRY != 0;
}

bool read_xinput(VhPad& combined, bool& active) noexcept
{
    active = false;
    using Read = DWORD (WINAPI*)(DWORD, PadPacket*);
    constexpr const wchar_t* names[] = {L"xinput1_4.dll", L"xinput1_3.dll", L"xinput9_1_0.dll"};
    for (const wchar_t* name : names) {
        const auto module = GetModuleHandleW(name);
        auto state = symbol<Read>(module, "vise_xinput_get_compat_state");
        if (!state)
            state = symbol<Read>(module, "XInputGetState");
        if (!state)
            continue;
        bool connected = false;
        for (DWORD index = 0; index < 4; ++index) {
            PadPacket packet{};
            if (state(index, &packet) == ERROR_SUCCESS) {
                if (pad_in_use(packet.pad))
                    active = true;
                merge_pad(combined, packet.pad);
                connected = true;
            }
        }
        if (connected)
            return true;
    }
    return false;
}

bool read_sdl(VhPad& combined, bool& active, int& sdl_type) noexcept
{
    active = false;
    sdl_type = 0;
    const HMODULE module = GetModuleHandleW(L"SDL3.dll");
    const auto enumerate = symbol<uint32_t* (*)(int*)>(module, "SDL_GetGamepads");
    const auto find = symbol<void* (*)(uint32_t)>(module, "SDL_GetGamepadFromID");
    const auto button = symbol<bool (*)(void*, int)>(module, "SDL_GetGamepadButton");
    const auto axis = symbol<int16_t (*)(void*, int)>(module, "SDL_GetGamepadAxis");
    const auto release = symbol<void (*)(void*)>(module, "SDL_free");
    const auto type_of = symbol<int (*)(void*)>(module, "SDL_GetGamepadType");
    if (!enumerate || !find || !button || !axis || !release)
        return false;
    int count = 0;
    auto* pads = enumerate(&count);
    if (!pads)
        return false;
    constexpr std::array<WORD, 15> buttons{
        0x1000, 0x2000, 0x4000, 0x8000, 0x0020, 0x0400, 0x0010, 0x0040,
        0x0080, 0x0100, 0x0200, 0x0001, 0x0002, 0x0004, 0x0008};
    const auto invert = [](int16_t value) { return static_cast<SHORT>(std::min(-value, 32767)); };
    const auto trigger = [](int16_t value) {
        return static_cast<BYTE>(std::max(static_cast<int>(value), 0) * 255 / 32767);
    };
    bool connected = false;
    for (int index = 0; index < count; ++index) {
        // Use the layer's open controllers without acquiring ownership of them.
        auto* device = find(pads[index]);
        if (!device)
            continue;
        VhPad pad{};
        for (int key = 0; key < static_cast<int>(buttons.size()); ++key) {
            if (button(device, key))
                pad.buttons |= buttons[key];
        }
        pad.thumbLX = axis(device, 0);
        pad.thumbLY = invert(axis(device, 1));
        pad.thumbRX = axis(device, 2);
        pad.thumbRY = invert(axis(device, 3));
        pad.leftTrigger = trigger(axis(device, 4));
        pad.rightTrigger = trigger(axis(device, 5));
        const int kind = type_of ? type_of(device) : 0;
        if (pad_in_use(pad)) {
            active = true;
            sdl_type = kind;
        } else if (!active) {
            sdl_type = kind;
        }
        merge_pad(combined, pad);
        connected = true;
    }
    release(pads);
    return connected;
}

std::atomic<int> g_pad_kind{0};

} // namespace

bool read_vicehook_pad(VhPad& pad) noexcept
{
    pad = {};
    bool xinput_active = false;
    bool sdl_active = false;
    int sdl_type = 0;
    const bool xinput = read_xinput(pad, xinput_active);
    const bool sdl = read_sdl(pad, sdl_active, sdl_type);
    const int next = vh_pad_kind_observe(g_pad_kind.load(std::memory_order_relaxed),
                                         xinput, xinput_active, sdl, sdl_active, sdl_type);
    g_pad_kind.store(next, std::memory_order_relaxed);
    return xinput || sdl;
}

int vicehook_pad_kind() noexcept
{
    return g_pad_kind.load(std::memory_order_relaxed);
}

void block_vicehook_pad_navigation(bool block) noexcept
{
    using SetMask = void (WINAPI*)(WORD);
    const auto set_mask = symbol<SetMask>(GetModuleHandleW(L"xinput1_4.dll"),
                                         "vise_xinput_set_compat_suppress_mask");
    if (set_mask)
        set_mask(block ? kPadNavigation : 0);
}

} // namespace vise::compat
