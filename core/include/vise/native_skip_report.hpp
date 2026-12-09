#pragma once

#include <cstddef>
#include <cstdint>
#include <optional>
#include <string>
#include <string_view>
#include <vector>

namespace vise::core {

// Why a native map entry was not registered at its address.
enum class NativeSkipReason : uint8_t {
    outside_image, // the address is past the end of the game image
    hash_mismatch, // the code there does not load the native's hash
};

// What became of a skipped native after the other registration passes.
enum class NativeSkipOutcome : uint8_t {
    not_registered,
    other_entry, // another map entry for the same hash was registered
    pdata_scan,  // the .pdata scan found its handler
};

struct SkippedNative {
    uint64_t hash = 0u;
    std::string_view name; // empty when the map gives none
    NativeSkipReason reason = NativeSkipReason::hash_mismatch;
    NativeSkipOutcome outcome = NativeSkipOutcome::not_registered;
};

// Longest line the native verification lines are kept to; log viewers cut
// longer ones.
inline constexpr std::size_t kNativeReportLineChars = 200u;

// Most per-native debug lines logged; the rest are counted in one line.
inline constexpr std::size_t kNativeReportDetailLines = 256u;

// "NAMESPACE::NAME" when the map names it, else the hash as 0x + 16 hex digits.
std::string native_label(uint64_t hash, std::string_view name);

// "live native handler verification: verified=V, skipped=S", followed when
// any were skipped by what became of them, e.g.
// " (4 found by the .pdata scan, 11 not registered)".
std::string format_native_verification(std::size_t verified,
                                       const std::vector<SkippedNative>& skipped);

// Names the skipped natives that stayed unregistered, as many as fit in
// max_chars, then "and N more". nullopt when every skipped native was
// registered some other way. The first name is always given, even when it
// alone is longer than max_chars.
std::optional<std::string> format_unregistered_natives(const std::vector<SkippedNative>& skipped,
                                                       std::size_t max_chars = kNativeReportLineChars);

// One debug line for a skipped native: its name, hash, reason and outcome.
std::string format_skipped_native(const SkippedNative& native);

} // namespace vise::core
