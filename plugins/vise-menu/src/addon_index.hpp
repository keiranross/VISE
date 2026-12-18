#pragma once

#include <cstdint>
#include <filesystem>
#include <fstream>
#include <istream>
#include <optional>
#include <string>
#include <string_view>
#include <system_error>
#include <utility>
#include <vector>

// Vehicle Forge install index. Portable C++20: no Windows headers.
// Column layout is id<TAB>16-lowercase-hex<TAB>display name.
namespace forge_index {

inline constexpr std::size_t kMaxAddonPackages = 256;
inline constexpr std::size_t kMaxAddonIdLength = 48;
inline constexpr std::size_t kMaxAddonNameLength = 400;

struct AddonPackage {
    std::string id;
    std::string name;
    std::uint64_t hash = 0;
};

[[nodiscard]] inline std::ifstream open(const std::filesystem::path& local) {
    // An empty current index is authoritative. Never fall back on read errors.
    std::error_code ec;
    const auto current = local / "VehicleForge" / "addons.tsv";
    const auto state = std::filesystem::symlink_status(current, ec);
    if (state.type() == std::filesystem::file_type::not_found &&
        (!ec || ec == std::errc::no_such_file_or_directory)) {
        return std::ifstream(local / "VehicleSDKStudio" / "addons.tsv");
    }
    if (ec || !std::filesystem::is_regular_file(state)) {
        return {};
    }
    return std::ifstream(current);
}

[[nodiscard]] inline bool addon_id_ok(std::string_view id) noexcept {
    if (id.empty() || id.size() > kMaxAddonIdLength) {
        return false;
    }
    return id.find_first_not_of("abcdefghijklmnopqrstuvwxyz0123456789_") == std::string_view::npos;
}

[[nodiscard]] inline std::optional<std::uint64_t> parse_hex64(std::string_view hex) noexcept {
    if (hex.size() != 16) {
        return std::nullopt;
    }
    std::uint64_t value = 0;
    for (const char ch : hex) {
        const auto c = static_cast<unsigned char>(ch);
        std::uint64_t digit = 0;
        if (c >= static_cast<unsigned char>('0') && c <= static_cast<unsigned char>('9')) {
            digit = static_cast<std::uint64_t>(c - static_cast<unsigned char>('0'));
        } else if (c >= static_cast<unsigned char>('a') && c <= static_cast<unsigned char>('f')) {
            digit = static_cast<std::uint64_t>(c - static_cast<unsigned char>('a')) + 10u;
        } else {
            return std::nullopt;
        }
        value = (value << 4u) | digit;
    }
    return value;
}

// Malformed rows are skipped by the caller. A matching model hash is required so a
// hand-edited hex column cannot point at a different vehicle than the id.
template <typename HashFn>
[[nodiscard]] inline std::optional<AddonPackage> parse_addon_line(std::string_view line, HashFn&& hash_fn) {
    constexpr std::size_t kMaxLine = kMaxAddonIdLength + kMaxAddonNameLength + 32u;
    std::string copy(line);
    while (!copy.empty() && copy.back() == '\r') {
        copy.pop_back();
    }
    if (copy.empty() || copy.size() > kMaxLine) {
        return std::nullopt;
    }
    const auto tab1 = copy.find('\t');
    if (tab1 == std::string::npos) {
        return std::nullopt;
    }
    const auto tab2 = copy.find('\t', tab1 + 1u);
    if (tab2 == std::string::npos) {
        return std::nullopt;
    }
    const std::string id = copy.substr(0u, tab1);
    const std::string hex = copy.substr(tab1 + 1u, tab2 - tab1 - 1u);
    std::string name = copy.substr(tab2 + 1u);
    if (!addon_id_ok(id) || name.empty() || name.size() > kMaxAddonNameLength) {
        return std::nullopt;
    }
    const auto hex_hash = parse_hex64(hex);
    if (!hex_hash.has_value()) {
        return std::nullopt;
    }
    const auto hash = static_cast<std::uint64_t>(hash_fn(std::string_view(id)));
    if (hash == 0u || hash != *hex_hash) {
        return std::nullopt;
    }
    return AddonPackage{id, std::move(name), hash};
}

template <typename HashFn>
[[nodiscard]] inline std::vector<AddonPackage> load_addons(std::istream& in, HashFn hash_fn,
                                                           std::size_t limit = kMaxAddonPackages) {
    std::vector<AddonPackage> result;
    if (limit == 0u) {
        return result;
    }
    std::string line;
    while (result.size() < limit && std::getline(in, line)) {
        if (auto parsed = parse_addon_line(line, hash_fn)) {
            result.push_back(std::move(*parsed));
        }
    }
    return result;
}

template <typename HashFn>
[[nodiscard]] inline std::vector<AddonPackage> load_index(const std::filesystem::path& local, HashFn hash_fn) {
    auto in = open(local);
    if (!in) {
        return {};
    }
    return load_addons(in, std::move(hash_fn));
}

} // namespace forge_index
