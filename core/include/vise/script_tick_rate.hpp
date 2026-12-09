#pragma once

#include <vise.h>

#include <chrono>
#include <cstdint>
#include <optional>
#include <string>

namespace vise::core {

// One line for the core log.
struct LogLine {
    vise_log_level_t level = VISE_LOG_INFO;
    std::string text;
};

// Counts script ticks in 10 s windows and says when they run at under half
// the configured tick_hz. The script-tick hook calls it under the bridge lock,
// so it has no atomics; reset it with the bridge.
//
// What it logs:
//   - with summaries on, one line per window for the first minute (ticks, rate
//     and game script contexts passed over), a warning when the rate is low;
//   - after that (or with summaries off), a warning when a window's rate drops
//     under half of tick_hz, and a line when it is back. At most
//     kMaxLowWarnings such warnings are logged.
//
// A gap between two ticks of at least kMinStall (or four tick intervals, if
// that is longer) is a pause, such as a loading screen, not slow ticking: its
// time is left out of the rate, and a window that ticked for less than half of
// kWindow is not judged.
class ScriptTickRateWatch {
public:
    using Clock = std::chrono::steady_clock;
    using TimePoint = Clock::time_point;
    using Duration = Clock::duration;

    static constexpr std::chrono::seconds kWindow{10};
    static constexpr std::chrono::seconds kMinStall{1};
    static constexpr uint32_t kSummaryWindows = 6u;
    static constexpr uint32_t kMaxLowWarnings = 5u;

    // tick_hz 0 is taken as 1.
    void reset(uint32_t tick_hz, bool summaries) noexcept;

    // A due tick was passed over: the game script running had no resource
    // container. Shown in the summaries.
    void note_passed() noexcept { ++passed_; }

    // A tick ran at `now`. Returns a line when a window closed and there is
    // something to say. State is updated before the line is built, so a
    // failed allocation loses only that line.
    std::optional<LogLine> on_tick(TimePoint now);

    // True while the last judged window was under half of tick_hz.
    bool low() const noexcept { return low_; }

private:
    struct Window {
        uint64_t ticks = 0u;
        uint64_t passed = 0u;
        Duration elapsed{};
        Duration stalled{};
    };

    Duration stall_gap() const noexcept;
    std::string rate_text(const Window& window, double per_second) const;

    uint32_t tick_hz_ = 60u;
    uint32_t summaries_left_ = 0u;
    uint32_t low_warnings_ = 0u;
    bool low_ = false;
    bool low_logged_ = false;
    bool started_ = false;
    TimePoint window_start_{};
    TimePoint last_tick_{};
    Duration stalled_{};
    uint64_t ticks_ = 0u;
    uint64_t passed_ = 0u;
};

} // namespace vise::core
