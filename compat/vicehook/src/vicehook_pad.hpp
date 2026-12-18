#pragma once

#include <vicehook/main.h>

namespace vise::compat {

bool read_vicehook_pad(VhPad& pad) noexcept;
int vicehook_pad_kind() noexcept;
void block_vicehook_pad_navigation(bool block) noexcept;

} // namespace vise::compat
