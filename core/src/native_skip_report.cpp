#include <vise/native_skip_report.hpp>

namespace vise::core {

namespace {

std::string hex_u64(uint64_t value)
{
    static constexpr char digits[] = "0123456789ABCDEF";
    std::string out = "0x0000000000000000";
    for (std::size_t i = 0u; i < 16u; ++i) {
        const unsigned shift = static_cast<unsigned>((15u - i) * 4u);
        out[2u + i] = digits[(value >> shift) & 0x0Fu];
    }
    return out;
}

std::string_view reason_text(NativeSkipReason reason) noexcept
{
    switch (reason) {
    case NativeSkipReason::outside_image:
        return "its address is past the end of the game image";
    case NativeSkipReason::hash_mismatch:
        return "the code at its address does not load its hash";
    }
    return "unknown reason";
}

std::string_view outcome_text(NativeSkipOutcome outcome) noexcept
{
    switch (outcome) {
    case NativeSkipOutcome::not_registered:
        return "not registered";
    case NativeSkipOutcome::other_entry:
        return "registered from another map entry";
    case NativeSkipOutcome::pdata_scan:
        return "registered from the .pdata scan";
    }
    return "unknown outcome";
}

} // namespace

std::string native_label(uint64_t hash, std::string_view name)
{
    if (!name.empty())
        return std::string(name);
    return hex_u64(hash);
}

std::string format_native_verification(std::size_t verified,
                                       const std::vector<SkippedNative>& skipped)
{
    std::string line = "live native handler verification: verified=" + std::to_string(verified) +
                       ", skipped=" + std::to_string(skipped.size());
    if (skipped.empty())
        return line;

    std::size_t pdata = 0u;
    std::size_t other = 0u;
    std::size_t missing = 0u;
    for (const auto& native : skipped) {
        switch (native.outcome) {
        case NativeSkipOutcome::pdata_scan:
            ++pdata;
            break;
        case NativeSkipOutcome::other_entry:
            ++other;
            break;
        case NativeSkipOutcome::not_registered:
            ++missing;
            break;
        }
    }

    std::string parts;
    const auto add = [&parts](std::size_t count, std::string_view what) {
        if (count == 0u)
            return;
        if (!parts.empty())
            parts += ", ";
        parts += std::to_string(count);
        parts += ' ';
        parts += what;
    };
    add(pdata, "found by the .pdata scan");
    add(other, "registered from another map entry");
    add(missing, "not registered");
    line += " (" + parts + ")";
    return line;
}

std::optional<std::string> format_unregistered_natives(const std::vector<SkippedNative>& skipped,
                                                       std::size_t max_chars)
{
    std::vector<std::string> labels;
    for (const auto& native : skipped) {
        if (native.outcome == NativeSkipOutcome::not_registered)
            labels.push_back(native_label(native.hash, native.name));
    }
    if (labels.empty())
        return std::nullopt;

    static constexpr std::string_view tail = "; log_level=debug gives the reasons";
    std::string line = "skipped natives not registered: ";
    std::size_t shown = 0u;
    for (std::size_t i = 0u; i < labels.size(); ++i) {
        const std::size_t rest = labels.size() - (i + 1u);
        const std::string more = rest > 0u ? " and " + std::to_string(rest) + " more" : std::string{};
        const std::size_t length =
            line.size() + (shown > 0u ? 2u : 0u) + labels[i].size() + more.size() + tail.size();
        if (shown > 0u && length > max_chars)
            break;
        if (shown > 0u)
            line += ", ";
        line += labels[i];
        ++shown;
    }
    if (shown < labels.size())
        line += " and " + std::to_string(labels.size() - shown) + " more";
    line += tail;
    return line;
}

std::string format_skipped_native(const SkippedNative& native)
{
    std::string line = "skipped native " + native_label(native.hash, native.name);
    if (!native.name.empty())
        line += " (" + hex_u64(native.hash) + ")";
    line += ": ";
    line += reason_text(native.reason);
    line += "; ";
    line += outcome_text(native.outcome);
    return line;
}

} // namespace vise::core
