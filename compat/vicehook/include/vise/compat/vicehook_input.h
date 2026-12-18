#pragma once

/*
 * Shared input decisions for the ViceHook 0.12 pad/mouse surface.
 * Included from vicehook_v010.h after VH_PAD_* and VH_BLOCK_MOUSE.
 */

#ifdef __cplusplus

namespace vise::compat {

/* ViceHook pollPads: an XInput pad claims Xbox when it is used, or when nothing
   has been seen yet. An SDL pad claims PlayStation for types 4..6 (PS3/PS4/PS5)
   and Other otherwise, on the same rule. Idle pads do not replace a kind already chosen. */
inline int vh_pad_kind_observe(int current, bool xinput_connected, bool xinput_active,
                               bool sdl_connected, bool sdl_active, int sdl_type) noexcept
{
    int kind = current;
    if (xinput_connected && (xinput_active || kind == 0))
        kind = VH_PAD_XBOX;
    if (sdl_connected && (sdl_active || kind == 0))
        kind = (sdl_type >= 4 && sdl_type <= 6) ? VH_PAD_PLAYSTATION : VH_PAD_OTHER;
    return kind;
}

inline void vh_mouse_set_button(uint32_t& buttons, uint32_t bit, bool down) noexcept
{
    if (bit == 0u)
        return;
    if (down)
        buttons |= bit;
    else
        buttons &= ~bit;
}

inline void vh_mouse_add_wheel(int32_t& wheel, int32_t delta) noexcept
{
    wheel += delta;
}

inline void vh_mouse_note_game_saw(uint32_t& saw, uint32_t bit, bool down) noexcept
{
    if (bit == 0u)
        return;
    if (down)
        saw |= bit;
    else
        saw &= ~bit;
}

/* Clicks and wheel over the game window are eaten while VH_BLOCK_MOUSE is set.
   A release whose press the game already saw still goes through. */
inline bool vh_mouse_eat(uint32_t block_flags, bool over_game, uint32_t bit, bool down,
                         uint32_t game_saw) noexcept
{
    if ((block_flags & VH_BLOCK_MOUSE) == 0u || !over_game)
        return false;
    if (bit != 0u && !down && (game_saw & bit) != 0u)
        return false;
    return true;
}

inline uint32_t vh_mouse_buttons_from_async() noexcept
{
    uint32_t bits = 0u;
    const auto down = [](int vk) noexcept {
        return (static_cast<unsigned short>(GetAsyncKeyState(vk)) & 0x8000u) != 0u;
    };
    if (down(VK_LBUTTON))
        bits |= 1u;
    if (down(VK_RBUTTON))
        bits |= 2u;
    if (down(VK_MBUTTON))
        bits |= 4u;
    return bits;
}

} // namespace vise::compat

#endif /* __cplusplus */
