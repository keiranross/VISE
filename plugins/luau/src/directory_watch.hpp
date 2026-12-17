#pragma once

#include "luau_config.hpp"

#include <cstddef>
#include <cstdint>
#include <filesystem>
#include <map>
#include <optional>
#include <set>
#include <string>
#include <vector>

namespace vise::luau {

// A file's size and write time. When neither has changed since the file was read, and the
// write time was already old then, the file still holds the bytes that were read.
struct FileStamp {
    std::uintmax_t size = 0;
    std::filesystem::file_time_type modified{};

    bool operator==(const FileStamp&) const = default;
};

std::optional<FileStamp> read_file_stamp(const std::filesystem::path& path) noexcept;
// False for a file written within the last seconds (or stamped in the future): a second
// write could still carry the same time on a filesystem with coarse timestamps, so such a
// file is read again instead of trusted.
bool file_stamp_settled(const FileStamp& stamp) noexcept;

class DirectoryWatch {
public:
    using Sources = std::map<std::u8string, std::string>;
    using Names = std::set<std::u8string>;
    // Why the last poll() could not use the folder.
    enum class Unavailable { no, unreadable, too_many_scripts, too_many_entries };

    explicit DirectoryWatch(std::filesystem::path directory,
                            std::size_t max_scripts = default_max_scripts,
                            std::size_t max_source_bytes = default_max_source_bytes);
    const std::filesystem::path& directory() const noexcept { return directory_; }
    std::size_t max_scripts() const noexcept { return max_scripts_; }
    std::size_t max_source_bytes() const noexcept { return max_source_bytes_; }
    // Module consumers also need stable polls when no entry script changed.
    const Sources* poll(double seconds, bool include_unchanged = false);
    // The `.luau` files of the snapshot poll() last returned that are over max_source_bytes.
    // They are not in its Sources; a change to this set alone also makes a new snapshot.
    const Names& oversized() const noexcept;
    void accept() noexcept { pending_ = false; }
    // Makes the next poll read every file, whatever its size and write time say.
    void forget() noexcept { cache_.clear(); }
    bool unavailable() const noexcept { return unavailable_ != Unavailable::no; }
    Unavailable unavailable_reason() const noexcept { return unavailable_; }
    // The loadable `.luau` files the last poll() found when it reported too_many_scripts.
    std::size_t scripts_found() const noexcept { return scripts_found_; }
    // Directory entries (of any kind) scanned before the folder counts as too_many_entries.
    std::size_t entry_limit() const noexcept;

private:
    struct Snapshot {
        Sources sources;
        Names oversized;

        bool operator==(const Snapshot&) const = default;
    };

    // What the last read of a script file found. poll() runs on the host's tick, so a file
    // whose stamp is settled and unchanged is not opened again: its bytes come from here.
    struct Cached {
        FileStamp stamp;
        bool oversized = false;
        std::string source;
        std::size_t seen = 0;
    };

    std::optional<Snapshot> read_snapshot();

    std::filesystem::path directory_;
    std::size_t max_scripts_ = default_max_scripts;
    std::size_t max_source_bytes_ = default_max_source_bytes;
    std::optional<Snapshot> observed_;
    std::vector<char> read_buffer_;
    std::map<std::u8string, Cached> cache_;
    // One file a poll is read whatever its stamp says, in turn: an edit that kept both the
    // size and the write time is still found, a little later.
    std::size_t verify_cursor_ = 0;
    std::size_t scripts_last_poll_ = 0;
    std::size_t poll_serial_ = 0;
    double until_poll_ = 0;
    bool pending_ = false;
    Unavailable unavailable_ = Unavailable::no;
    std::size_t scripts_found_ = 0;
};

} // namespace vise::luau
