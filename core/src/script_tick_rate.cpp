#include <vise/script_tick_rate.hpp>

#include <cmath>

namespace vise::core {

namespace {

double to_seconds(ScriptTickRateWatch::Duration duration) noexcept
{
    return std::chrono::duration<double>(duration).count();
}

// Integer formatting, so the decimal point does not follow the C locale.
std::string one_decimal(double value)
{
    if (!(value > 0.0))
        value = 0.0;
    if (value > 1e15)
        value = 1e15;
    const long long tenths = std::llround(value * 10.0);
    return std::to_string(tenths / 10) + "." + std::to_string(tenths % 10);
}

std::string whole_seconds(ScriptTickRateWatch::Duration duration)
{
    return std::to_string(std::llround(to_seconds(duration)));
}

} // namespace

void ScriptTickRateWatch::reset(uint32_t tick_hz, bool summaries) noexcept
{
    tick_hz_ = tick_hz == 0u ? 1u : tick_hz;
    summaries_left_ = summaries ? kSummaryWindows : 0u;
    low_warnings_ = 0u;
    low_ = false;
    low_logged_ = false;
    started_ = false;
    window_start_ = TimePoint{};
    last_tick_ = TimePoint{};
    stalled_ = Duration::zero();
    ticks_ = 0u;
    passed_ = 0u;
}

ScriptTickRateWatch::Duration ScriptTickRateWatch::stall_gap() const noexcept
{
    const auto four_ticks = std::chrono::duration_cast<Duration>(
        std::chrono::duration<double>(4.0 / static_cast<double>(tick_hz_)));
    const auto floor = std::chrono::duration_cast<Duration>(kMinStall);
    return four_ticks > floor ? four_ticks : floor;
}

std::string ScriptTickRateWatch::rate_text(const Window& window, double per_second) const
{
    std::string text = one_decimal(per_second) + " per second";
    if (window.stalled > Duration::zero())
        text += ", not counting " + one_decimal(to_seconds(window.stalled)) + " s without ticks";
    return text;
}

std::optional<LogLine> ScriptTickRateWatch::on_tick(TimePoint now)
{
    if (!started_) {
        // Contexts passed over before the first tick stay in the first window.
        started_ = true;
        window_start_ = now;
        last_tick_ = now;
        stalled_ = Duration::zero();
        ticks_ = 0u;
        return std::nullopt;
    }

    if (now < last_tick_)
        now = last_tick_;
    const Duration gap = now - last_tick_;
    if (gap >= stall_gap())
        stalled_ += gap;
    last_tick_ = now;
    ++ticks_;

    const Duration elapsed = now - window_start_;
    if (elapsed < kWindow)
        return std::nullopt;

    Window window{};
    window.ticks = ticks_;
    window.passed = passed_;
    window.elapsed = elapsed;
    window.stalled = stalled_ < elapsed ? stalled_ : elapsed;
    window_start_ = now;
    stalled_ = Duration::zero();
    ticks_ = 0u;
    passed_ = 0u;

    const Duration active = window.elapsed - window.stalled;
    const double active_seconds = to_seconds(active);
    const double per_second =
        active_seconds > 0.0 ? static_cast<double>(window.ticks) / active_seconds : 0.0;
    const bool judged = active * 2 >= kWindow;
    const bool low = judged && per_second * 2.0 < static_cast<double>(tick_hz_);
    const std::string configured = "tick_hz=" + std::to_string(tick_hz_);

    if (summaries_left_ > 0u) {
        --summaries_left_;
        if (judged) {
            low_ = low;
            low_logged_ = low;
        }
        LogLine line{};
        line.level = low ? VISE_LOG_WARN : VISE_LOG_INFO;
        line.text = "script ticks: " + std::to_string(window.ticks) + " in the last " +
                    whole_seconds(window.elapsed) + " s (" + rate_text(window, per_second) +
                    (low ? ", under half the configured " + configured : std::string{}) + "); " +
                    std::to_string(window.passed) +
                    " game script contexts passed over (no resource container)";
        return line;
    }

    if (!judged || low == low_)
        return std::nullopt;

    low_ = low;
    if (low) {
        if (low_warnings_ >= kMaxLowWarnings)
            return std::nullopt;
        ++low_warnings_;
        low_logged_ = true;
        LogLine line{};
        line.level = VISE_LOG_WARN;
        line.text = "script ticks ran at " + rate_text(window, per_second) + " in the last " +
                    whole_seconds(window.elapsed) + " s, under half the configured " + configured;
        if (window.passed > 0u) {
            line.text += "; " + std::to_string(window.passed) +
                         " game script contexts passed over (no resource container)";
        }
        if (low_warnings_ == kMaxLowWarnings)
            line.text += "; further low tick rate warnings are not logged";
        return line;
    }

    if (!low_logged_)
        return std::nullopt;
    low_logged_ = false;
    LogLine line{};
    line.level = VISE_LOG_INFO;
    line.text = "script ticks back to " + rate_text(window, per_second) + " in the last " +
                whole_seconds(window.elapsed) + " s (configured " + configured + ")";
    return line;
}

} // namespace vise::core
