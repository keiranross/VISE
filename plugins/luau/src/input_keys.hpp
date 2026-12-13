#pragma once

#include <string_view>

namespace vise::luau {

// Resolves a case-insensitive friendly key name (e.g. "F7", "W", "SPACE", "SHIFT",
// "NUMPAD5", "CTRL", "ENTER") to a Win32 virtual-key code in [0, 255], or -1 if unknown.
int resolve_virtual_key(std::string_view name) noexcept;

// Dynamically resolves user32.dll (GetAsyncKeyState + GetForegroundWindow +
// GetWindowThreadProcessId) via KERNEL32.dll on Windows so vise-luau.asi keeps
// strictly KERNEL32.dll-only static imports. On Linux, queries the opt-in
// zero-X11 evdev input backend (controlled by VISE_LINUX_INPUT /
// VISE_LINUX_INPUT_DEV) and safely returns false when disabled or unreadable.
bool is_virtual_key_down_foreground(int vk) noexcept;
// Test keys (vise_luau_set_test_key, for offline test hosts such as vise-mod-test): once
// turned on, is_virtual_key_down_foreground answers from these instead of the keyboard, so a
// key pressed on the real keyboard cannot change a test. reset_test_keys turns them on with
// every key up.
void reset_test_keys() noexcept;
void set_test_key(int vk, bool down) noexcept;

// Polls platform input state once per tick (no-op on Windows; drains pending
// non-blocking Linux evdev events when active).
void poll_input_backend() noexcept;

// Releases any platform input resources on plugin shutdown (no-op on Windows;
// closes open Linux evdev file descriptors and clears tracked key state).
void shutdown_input_backend() noexcept;

} // namespace vise::luau
