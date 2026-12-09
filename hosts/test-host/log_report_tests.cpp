#include <vise/native_skip_report.hpp>
#include <vise/script_tick_rate.hpp>

#include <chrono>
#include <cstdint>
#include <cstdio>
#include <optional>
#include <string>
#include <string_view>
#include <utility>
#include <vector>

namespace {

using vise::core::LogLine;
using vise::core::NativeSkipOutcome;
using vise::core::NativeSkipReason;
using vise::core::ScriptTickRateWatch;
using vise::core::SkippedNative;

#define CHECK(...)                                                                \
    do {                                                                          \
        if (!(__VA_ARGS__)) {                                                     \
            std::fprintf(stderr, "%s:%d: %s\n", __func__, __LINE__, #__VA_ARGS__); \
            return false;                                                         \
        }                                                                         \
    } while (false)

#define CHECK_TEXT(actual, expected)                                                 \
    do {                                                                             \
        const std::string actual_text = (actual);                                    \
        const std::string expected_text = (expected);                                \
        if (actual_text != expected_text) {                                          \
            std::fprintf(stderr, "%s:%d:\n  got:  %s\n  want: %s\n", __func__, __LINE__, \
                         actual_text.c_str(), expected_text.c_str());                \
            return false;                                                            \
        }                                                                            \
    } while (false)

using TimePoint = ScriptTickRateWatch::TimePoint;

// Feeds `count` ticks spaced evenly so that the last one lands `span` after
// `from`. Returns the time of the last tick; lines go to `out`.
TimePoint feed(ScriptTickRateWatch& watch,
               TimePoint from,
               std::chrono::nanoseconds span,
               int64_t count,
               std::vector<LogLine>& out)
{
    TimePoint now = from;
    for (int64_t i = 1; i <= count; ++i) {
        now = from + std::chrono::nanoseconds(span.count() * i / count);
        if (auto line = watch.on_tick(now))
            out.push_back(std::move(*line));
    }
    return now;
}

// Starts the watch: the first tick only opens the window.
TimePoint start(ScriptTickRateWatch& watch)
{
    const TimePoint t0 = TimePoint{} + std::chrono::seconds(100);
    (void)watch.on_tick(t0);
    return t0;
}

constexpr std::chrono::nanoseconds kTen = std::chrono::seconds(10);

bool test_summary_at_full_rate()
{
    ScriptTickRateWatch watch;
    watch.reset(60u, true);
    for (int i = 0; i < 5; ++i)
        watch.note_passed(); // before the first tick: kept for the first window
    std::vector<LogLine> lines;
    feed(watch, start(watch), kTen, 600, lines);
    CHECK(lines.size() == 1u);
    CHECK(lines[0].level == VISE_LOG_INFO);
    CHECK_TEXT(lines[0].text,
               "script ticks: 600 in the last 10 s (60.0 per second); 5 game script contexts "
               "passed over (no resource container)");
    CHECK(!watch.low());
    return true;
}

bool test_summary_warns_under_half()
{
    // The rate from issue #81: 144 ticks in 10 s against tick_hz=60.
    ScriptTickRateWatch watch;
    watch.reset(60u, true);
    std::vector<LogLine> lines;
    TimePoint now = start(watch);
    now = feed(watch, now, std::chrono::seconds(5), 72, lines);
    for (int i = 0; i < 3326; ++i)
        watch.note_passed();
    feed(watch, now, std::chrono::seconds(5), 72, lines);
    CHECK(lines.size() == 1u);
    CHECK(lines[0].level == VISE_LOG_WARN);
    CHECK_TEXT(lines[0].text,
               "script ticks: 144 in the last 10 s (14.4 per second, under half the configured "
               "tick_hz=60); 3326 game script contexts passed over (no resource container)");
    CHECK(watch.low());
    return true;
}

bool test_half_rate_is_not_low()
{
    ScriptTickRateWatch watch;
    watch.reset(60u, true);
    std::vector<LogLine> lines;
    feed(watch, start(watch), kTen, 300, lines);
    CHECK(lines.size() == 1u);
    CHECK(lines[0].level == VISE_LOG_INFO);
    CHECK(lines[0].text.find("under half") == std::string::npos);
    CHECK(!watch.low());
    return true;
}

bool test_pause_is_left_out_of_the_rate()
{
    // 5 s at 60 Hz, then 20 s without ticks (a loading screen): the window is
    // 25 s long, but the rate counts only the 5 s of ticking.
    ScriptTickRateWatch watch;
    watch.reset(60u, true);
    std::vector<LogLine> lines;
    TimePoint now = feed(watch, start(watch), std::chrono::seconds(5), 300, lines);
    CHECK(lines.empty());
    if (auto line = watch.on_tick(now + std::chrono::seconds(20)))
        lines.push_back(std::move(*line));
    CHECK(lines.size() == 1u);
    CHECK(lines[0].level == VISE_LOG_INFO);
    CHECK_TEXT(lines[0].text,
               "script ticks: 301 in the last 25 s (60.2 per second, not counting 20.0 s without "
               "ticks); 0 game script contexts passed over (no resource container)");
    return true;
}

bool test_short_ticking_is_not_judged()
{
    // 2 s of slow ticks, then a long pause: too little ticking to judge.
    ScriptTickRateWatch watch;
    watch.reset(60u, true);
    std::vector<LogLine> lines;
    TimePoint now = feed(watch, start(watch), std::chrono::seconds(2), 20, lines);
    if (auto line = watch.on_tick(now + std::chrono::seconds(20)))
        lines.push_back(std::move(*line));
    CHECK(lines.size() == 1u);
    CHECK(lines[0].level == VISE_LOG_INFO);
    CHECK(lines[0].text.find("under half") == std::string::npos);
    CHECK(!watch.low());
    return true;
}

bool test_summaries_stop_after_a_minute()
{
    ScriptTickRateWatch watch;
    watch.reset(60u, true);
    std::vector<LogLine> lines;
    TimePoint now = start(watch);
    for (int window = 0; window < 9; ++window)
        now = feed(watch, now, kTen, 600, lines);
    CHECK(lines.size() == ScriptTickRateWatch::kSummaryWindows);
    for (const auto& line : lines)
        CHECK(line.text.rfind("script ticks: 600 in the last 10 s", 0) == 0u);

    // After the summaries, a low window still warns.
    lines.clear();
    feed(watch, now, kTen, 100, lines);
    CHECK(lines.size() == 1u);
    CHECK(lines[0].level == VISE_LOG_WARN);
    CHECK_TEXT(lines[0].text,
               "script ticks ran at 10.0 per second in the last 10 s, under half the configured "
               "tick_hz=60");
    return true;
}

bool test_low_through_the_summaries_is_not_warned_again()
{
    ScriptTickRateWatch watch;
    watch.reset(60u, true);
    std::vector<LogLine> lines;
    TimePoint now = start(watch);
    for (int window = 0; window < 8; ++window)
        now = feed(watch, now, kTen, 100, lines);
    CHECK(lines.size() == ScriptTickRateWatch::kSummaryWindows);
    for (const auto& line : lines)
        CHECK(line.level == VISE_LOG_WARN);

    lines.clear();
    feed(watch, now, kTen, 600, lines);
    CHECK(lines.size() == 1u);
    CHECK(lines[0].level == VISE_LOG_INFO);
    CHECK_TEXT(lines[0].text,
               "script ticks back to 60.0 per second in the last 10 s (configured tick_hz=60)");
    return true;
}

bool test_changes_only_without_summaries()
{
    ScriptTickRateWatch watch;
    watch.reset(60u, false);
    std::vector<LogLine> lines;
    TimePoint now = start(watch);
    now = feed(watch, now, kTen, 600, lines);
    CHECK(lines.empty()); // a good rate says nothing

    now = feed(watch, now, kTen, 100, lines);
    CHECK(lines.size() == 1u);
    CHECK(lines[0].level == VISE_LOG_WARN);

    now = feed(watch, now, kTen, 100, lines);
    CHECK(lines.size() == 1u); // still low: no new line

    // Passed-over contexts are named in a later warning.
    now = feed(watch, now, kTen, 600, lines);
    CHECK(lines.size() == 2u);
    CHECK(lines[1].level == VISE_LOG_INFO);
    for (int i = 0; i < 7; ++i)
        watch.note_passed();
    feed(watch, now, kTen, 100, lines);
    CHECK(lines.size() == 3u);
    CHECK_TEXT(lines[2].text,
               "script ticks ran at 10.0 per second in the last 10 s, under half the configured "
               "tick_hz=60; 7 game script contexts passed over (no resource container)");
    return true;
}

bool test_low_warnings_are_capped()
{
    ScriptTickRateWatch watch;
    watch.reset(60u, false);
    std::vector<LogLine> lines;
    TimePoint now = start(watch);
    for (uint32_t round = 0u; round < ScriptTickRateWatch::kMaxLowWarnings + 3u; ++round) {
        now = feed(watch, now, kTen, 100, lines);
        now = feed(watch, now, kTen, 600, lines);
    }
    // One warning and one recovery per round, up to the cap; nothing after.
    CHECK(lines.size() == ScriptTickRateWatch::kMaxLowWarnings * 2u);
    std::size_t warnings = 0u;
    for (const auto& line : lines) {
        if (line.level == VISE_LOG_WARN)
            ++warnings;
    }
    CHECK(warnings == ScriptTickRateWatch::kMaxLowWarnings);
    const auto& last_warning = lines[lines.size() - 2u];
    CHECK(last_warning.level == VISE_LOG_WARN);
    CHECK(last_warning.text.find("; further low tick rate warnings are not logged") !=
          std::string::npos);
    CHECK(lines[0].text.find("further") == std::string::npos);
    return true;
}

bool test_slow_tick_hz()
{
    // tick_hz=1: gaps up to four ticks (4 s) count as ticking, not a pause.
    ScriptTickRateWatch watch;
    watch.reset(1u, false);
    std::vector<LogLine> lines;
    feed(watch, start(watch), kTen, 4, lines);
    CHECK(lines.size() == 1u);
    CHECK(lines[0].level == VISE_LOG_WARN);
    CHECK_TEXT(lines[0].text,
               "script ticks ran at 0.4 per second in the last 10 s, under half the configured "
               "tick_hz=1");

    // tick_hz 0 is taken as 1.
    ScriptTickRateWatch zero;
    zero.reset(0u, false);
    lines.clear();
    feed(zero, start(zero), kTen, 4, lines);
    CHECK(lines.size() == 1u);
    CHECK(lines[0].text.find("tick_hz=1") != std::string::npos);
    return true;
}

bool test_reset_starts_over()
{
    ScriptTickRateWatch watch;
    watch.reset(60u, false);
    std::vector<LogLine> lines;
    TimePoint now = start(watch);
    feed(watch, now, kTen, 100, lines);
    CHECK(watch.low());

    watch.reset(60u, true);
    CHECK(!watch.low());
    lines.clear();
    feed(watch, start(watch), kTen, 600, lines);
    CHECK(lines.size() == 1u);
    CHECK(lines[0].text.rfind("script ticks: 600 in the last 10 s", 0) == 0u);
    return true;
}

bool tick_rate()
{
    return test_summary_at_full_rate() && test_summary_warns_under_half() &&
           test_half_rate_is_not_low() && test_pause_is_left_out_of_the_rate() &&
           test_short_ticking_is_not_judged() && test_summaries_stop_after_a_minute() &&
           test_low_through_the_summaries_is_not_warned_again() &&
           test_changes_only_without_summaries() && test_low_warnings_are_capped() &&
           test_slow_tick_hz() && test_reset_starts_over();
}

SkippedNative skipped(uint64_t hash,
                      std::string_view name,
                      NativeSkipReason reason,
                      NativeSkipOutcome outcome)
{
    SkippedNative native{};
    native.hash = hash;
    native.name = name;
    native.reason = reason;
    native.outcome = outcome;
    return native;
}

bool test_verification_line()
{
    CHECK_TEXT(vise::core::format_native_verification(6814u, {}),
               "live native handler verification: verified=6814, skipped=0");

    std::vector<SkippedNative> list;
    for (int i = 0; i < 4; ++i) {
        list.push_back(skipped(0x100u + static_cast<uint64_t>(i), "", NativeSkipReason::hash_mismatch,
                               NativeSkipOutcome::pdata_scan));
    }
    for (int i = 0; i < 11; ++i) {
        list.push_back(skipped(0x200u + static_cast<uint64_t>(i), "", NativeSkipReason::hash_mismatch,
                               NativeSkipOutcome::not_registered));
    }
    const std::string line = vise::core::format_native_verification(6814u, list);
    CHECK_TEXT(line,
               "live native handler verification: verified=6814, skipped=15 (4 found by the "
               ".pdata scan, 11 not registered)");
    // Log readers match this start of the line (scripts/vise-manage.py).
    CHECK(line.rfind("live native handler verification: verified=6814, skipped=15", 0) == 0u);

    list.push_back(skipped(0x300u, "", NativeSkipReason::outside_image,
                           NativeSkipOutcome::other_entry));
    CHECK_TEXT(vise::core::format_native_verification(1u, list),
               "live native handler verification: verified=1, skipped=16 (4 found by the .pdata "
               "scan, 1 registered from another map entry, 11 not registered)");

    std::vector<SkippedNative> all_found{
        skipped(0x1u, "A::B", NativeSkipReason::hash_mismatch, NativeSkipOutcome::pdata_scan)};
    CHECK_TEXT(vise::core::format_native_verification(2u, all_found),
               "live native handler verification: verified=2, skipped=1 (1 found by the .pdata "
               "scan)");
    return true;
}

bool test_unregistered_list()
{
    std::vector<SkippedNative> list{
        skipped(0x10u, "PLAYER::GET_PLAYER_PED", NativeSkipReason::hash_mismatch,
                NativeSkipOutcome::not_registered),
        skipped(0x11u, "ENTITY::FOUND_LATER", NativeSkipReason::hash_mismatch,
                NativeSkipOutcome::pdata_scan),
        skipped(0xDEADBEEFu, "", NativeSkipReason::outside_image,
                NativeSkipOutcome::not_registered),
    };
    const auto line = vise::core::format_unregistered_natives(list);
    CHECK(line.has_value());
    CHECK_TEXT(*line,
               "skipped natives not registered: PLAYER::GET_PLAYER_PED, 0x00000000DEADBEEF; "
               "log_level=debug gives the reasons");

    std::vector<SkippedNative> found{
        skipped(0x11u, "ENTITY::FOUND_LATER", NativeSkipReason::hash_mismatch,
                NativeSkipOutcome::pdata_scan),
        skipped(0x12u, "ENTITY::OTHER", NativeSkipReason::hash_mismatch,
                NativeSkipOutcome::other_entry),
    };
    CHECK(!vise::core::format_unregistered_natives(found).has_value());
    CHECK(!vise::core::format_unregistered_natives({}).has_value());
    return true;
}

std::size_t count_names(std::string_view line)
{
    std::size_t names = line.empty() ? 0u : 1u;
    for (std::size_t at = line.find(", "); at != std::string_view::npos; at = line.find(", ", at + 2u))
        ++names;
    return names;
}

bool test_long_list_is_bounded()
{
    std::vector<std::string> names;
    for (int i = 0; i < 100; ++i)
        names.push_back("NAMESPACE::SOME_RATHER_LONG_NATIVE_NAME_" + std::to_string(i));
    std::vector<SkippedNative> list;
    for (std::size_t i = 0u; i < names.size(); ++i) {
        list.push_back(skipped(0x1000u + i, names[i], NativeSkipReason::hash_mismatch,
                               NativeSkipOutcome::not_registered));
    }

    const auto line = vise::core::format_unregistered_natives(list);
    CHECK(line.has_value());
    CHECK(line->size() <= vise::core::kNativeReportLineChars);
    const std::string_view head = "skipped natives not registered: ";
    const std::string_view tail = "; log_level=debug gives the reasons";
    CHECK(line->rfind(head, 0) == 0u);
    CHECK(line->size() > tail.size() &&
          line->compare(line->size() - tail.size(), tail.size(), tail) == 0);

    const std::size_t and_at = line->rfind(" and ");
    CHECK(and_at != std::string::npos);
    const std::string_view listed(line->data() + head.size(), and_at - head.size());
    const std::size_t shown = count_names(listed);
    const std::size_t more = static_cast<std::size_t>(
        std::stoul(line->substr(and_at + 5u, line->find(' ', and_at + 5u) - (and_at + 5u))));
    CHECK(shown >= 1u);
    CHECK(shown + more == names.size());
    CHECK(listed.rfind(names[0], 0) == 0u);

    // A tight limit still gives the first name.
    const auto tight = vise::core::format_unregistered_natives(list, 10u);
    CHECK(tight.has_value());
    CHECK_TEXT(*tight, "skipped natives not registered: " + names[0] +
                           " and 99 more; log_level=debug gives the reasons");
    return true;
}

bool test_detail_lines()
{
    CHECK_TEXT(vise::core::format_skipped_native(
                   skipped(0x1234567890ABCDEFull, "PLAYER::FOO", NativeSkipReason::hash_mismatch,
                           NativeSkipOutcome::pdata_scan)),
               "skipped native PLAYER::FOO (0x1234567890ABCDEF): the code at its address does not "
               "load its hash; registered from the .pdata scan");
    CHECK_TEXT(vise::core::format_skipped_native(skipped(
                   0xABCu, "", NativeSkipReason::outside_image, NativeSkipOutcome::not_registered)),
               "skipped native 0x0000000000000ABC: its address is past the end of the game image; "
               "not registered");
    CHECK_TEXT(vise::core::format_skipped_native(
                   skipped(0x1u, "A::B", NativeSkipReason::hash_mismatch,
                           NativeSkipOutcome::other_entry)),
               "skipped native A::B (0x0000000000000001): the code at its address does not load "
               "its hash; registered from another map entry");
    CHECK_TEXT(vise::core::native_label(0xFFu, ""), "0x00000000000000FF");
    CHECK_TEXT(vise::core::native_label(0xFFu, "X::Y"), "X::Y");
    return true;
}

bool skipped_natives()
{
    return test_verification_line() && test_unregistered_list() && test_long_list_is_bounded() &&
           test_detail_lines();
}

} // namespace

int main(int argc, char** argv)
{
    const std::string_view scenario = argc == 2 ? argv[1] : "";
    if (scenario == "tick_rate")
        return tick_rate() ? 0 : 1;
    if (scenario == "skipped_natives")
        return skipped_natives() ? 0 : 1;
    if (scenario.empty()) {
        if (!tick_rate() || !skipped_natives())
            return 1;
        std::puts("VISE log report tests passed");
        return 0;
    }
    std::fprintf(stderr, "unknown scenario '%.*s'\n", static_cast<int>(scenario.size()),
                 scenario.data());
    return 2;
}
