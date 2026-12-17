#include "directory_watch.hpp"

#include <algorithm>
#include <chrono>
#include <cmath>
#include <fstream>
#include <utility>

#if !defined(_WIN32)
#include <cerrno>
#include <fcntl.h>
#include <sys/stat.h>
#include <unistd.h>
#endif

namespace vise::luau {

namespace {
constexpr double poll_seconds = 0.25;
constexpr auto stamp_settle_time = std::chrono::seconds(2);
constexpr std::size_t min_directory_limit = 64;

std::filesystem::path normalize_watch_directory(std::filesystem::path dir)
{
    if (dir.empty())
        return dir;
    dir = dir.lexically_normal();
    while (!dir.has_filename() && dir.has_relative_path()) {
        std::filesystem::path parent = dir.parent_path();
        if (parent == dir)
            break;
        dir = std::move(parent);
    }
    return dir;
}
}

std::optional<FileStamp> read_file_stamp(const std::filesystem::path& path) noexcept
{
    try {
        std::error_code error;
        const std::filesystem::directory_entry entry(path, error);
        if (error)
            return std::nullopt;
        FileStamp stamp;
        stamp.size = entry.file_size(error);
        if (error)
            return std::nullopt;
        stamp.modified = entry.last_write_time(error);
        if (error)
            return std::nullopt;
        return stamp;
    } catch (...) {
        return std::nullopt;
    }
}

bool file_stamp_settled(const FileStamp& stamp) noexcept
{
    const auto now = std::filesystem::file_time_type::clock::now();
    return stamp.modified <= now && now - stamp.modified > stamp_settle_time;
}

DirectoryWatch::DirectoryWatch(std::filesystem::path directory, std::size_t max_scripts,
                               std::size_t max_source_bytes)
    : directory_(normalize_watch_directory(std::move(directory))),
      max_scripts_(std::clamp(max_scripts, min_max_scripts, upper_max_scripts)),
      max_source_bytes_(
          std::clamp(max_source_bytes, min_max_source_bytes, upper_max_source_bytes))
{
}

const DirectoryWatch::Names& DirectoryWatch::oversized() const noexcept
{
    static const Names none;
    return observed_ ? observed_->oversized : none;
}

std::size_t DirectoryWatch::entry_limit() const noexcept
{
    return std::max(min_directory_limit, max_scripts_ * 4u);
}

std::optional<DirectoryWatch::Snapshot> DirectoryWatch::read_snapshot()
{
    unavailable_ = Unavailable::unreadable;
    std::error_code error;
    if (!std::filesystem::is_directory(std::filesystem::symlink_status(directory_, error)) || error)
        return std::nullopt;

    std::filesystem::directory_iterator it(directory_, error), end;
    if (error)
        return std::nullopt;
    Snapshot snapshot;
    Sources& sources = snapshot.sources;
    std::size_t scanned = 0;
    std::size_t loadable = 0;
    std::size_t scripts = 0;
    const std::size_t directory_limit = entry_limit();
    const std::size_t serial = ++poll_serial_;
    const std::size_t verify_at =
        scripts_last_poll_ != 0u ? verify_cursor_++ % scripts_last_poll_ : 0u;
    auto& contents = read_buffer_;
    for (; !error && it != end; it.increment(error)) {
        if (++scanned > directory_limit) {
            unavailable_ = Unavailable::too_many_entries;
            return std::nullopt;
        }
        const auto& path = it->path();
        if (path.extension() != ".luau")
            continue;

        const auto status = it->symlink_status(error);
        if (error)
            return std::nullopt;
        if (!std::filesystem::is_regular_file(status))
            continue;

        // The directory entry's own size and write time: no file is opened to learn them.
        std::u8string name = path.filename().u8string();
        std::optional<FileStamp> stamp;
        {
            std::error_code stamp_error;
            FileStamp read;
            read.size = it->file_size(stamp_error);
            if (!stamp_error)
                read.modified = it->last_write_time(stamp_error);
            if (!stamp_error)
                stamp = read;
        }
        const bool verify = scripts++ == verify_at;
        if (const auto cached = cache_.find(name); cached != cache_.end()) {
            if (stamp && !verify && cached->second.stamp == *stamp) {
                cached->second.seen = serial;
                if (cached->second.oversized) {
                    snapshot.oversized.insert(std::move(name));
                    continue;
                }
                if (++loadable > max_scripts_)
                    continue;
                sources.emplace(std::move(name), cached->second.source);
                continue;
            }
            cache_.erase(cached);
        }
        // Kept only when the stamp is settled: a file still being written is read each poll.
        const bool keep = stamp && file_stamp_settled(*stamp);
        // Reuse the bounded buffer across polls. Empty folders never need it.
        if (contents.empty())
            contents.resize(max_source_bytes_ + 1u);
#if !defined(_WIN32)
        const int fd = ::open(path.c_str(), O_RDONLY | O_NOFOLLOW | O_NONBLOCK | O_CLOEXEC);
        if (fd < 0) {
            if (errno == ELOOP)
                continue;
            return std::nullopt;
        }
        struct stat st{};
        if (::fstat(fd, &st) != 0) {
            ::close(fd);
            return std::nullopt;
        }
        if (!S_ISREG(st.st_mode)) {
            ::close(fd);
            continue;
        }
        std::size_t total_read = 0u;
        bool read_ok = true;
        while (total_read < contents.size()) {
            const ssize_t n =
                ::read(fd, contents.data() + total_read, contents.size() - total_read);
            if (n > 0) {
                total_read += static_cast<std::size_t>(n);
            } else if (n == 0) {
                break;
            } else if (errno == EINTR) {
                continue;
            } else {
                read_ok = false;
                break;
            }
        }
        ::close(fd);
        if (!read_ok)
            return std::nullopt;
        if (total_read > max_source_bytes_) {
            if (keep)
                cache_[name] = Cached{*stamp, true, {}, serial};
            snapshot.oversized.insert(std::move(name));
            continue;
        }
        // Keep counting past the limit so the log can say how many scripts the folder has.
        if (++loadable > max_scripts_)
            continue;

        std::string source(contents.data(), total_read);
        if (keep)
            cache_[name] = Cached{*stamp, false, source, serial};
        sources.emplace(std::move(name), std::move(source));
#else
        std::ifstream file(path, std::ios::binary);
        if (!file.is_open())
            return std::nullopt;
        file.read(contents.data(), static_cast<std::streamsize>(contents.size()));
        if (file.bad())
            return std::nullopt;
        if (!file.eof() || file.gcount() > static_cast<std::streamsize>(max_source_bytes_)) {
            if (keep)
                cache_[name] = Cached{*stamp, true, {}, serial};
            snapshot.oversized.insert(std::move(name));
            continue;
        }
        // Keep counting past the limit so the log can say how many scripts the folder has.
        if (++loadable > max_scripts_)
            continue;

        std::string source(contents.data(), static_cast<std::size_t>(file.gcount()));
        if (keep)
            cache_[name] = Cached{*stamp, false, source, serial};
        sources.emplace(std::move(name), std::move(source));
#endif
    }
    scripts_last_poll_ = scripts;
    std::erase_if(cache_, [serial](const auto& entry) { return entry.second.seen != serial; });
    if (error)
        return std::nullopt;
    if (loadable > max_scripts_) {
        unavailable_ = Unavailable::too_many_scripts;
        scripts_found_ = loadable;
        return std::nullopt;
    }
    unavailable_ = Unavailable::no;
    return snapshot;
}

const DirectoryWatch::Sources* DirectoryWatch::poll(double seconds, bool include_unchanged)
{
    if (std::isfinite(seconds) && seconds > 0)
        until_poll_ -= seconds;
    if (until_poll_ > 0)
        return nullptr;
    until_poll_ = poll_seconds;

    auto next = read_snapshot();
    if (!next) {
        // A scan that stopped part way dropped nothing from the cache. Over the script
        // limit the scan did finish, and the cache keeps the polls cheap.
        if (unavailable_ != Unavailable::too_many_scripts)
            cache_.clear();
        observed_.reset();
        pending_ = false;
        return nullptr;
    }
    if (!observed_ || *observed_ != *next) {
        // The next poll confirms an edit from the file, not from the bytes just kept.
        std::erase_if(cache_, [&](const auto& entry) {
            if (!observed_)
                return false;
            const auto before = observed_->sources.find(entry.first);
            const auto after = next->sources.find(entry.first);
            const bool same_source =
                before == observed_->sources.end()
                    ? after == next->sources.end()
                    : after != next->sources.end() && before->second == after->second;
            return !same_source || observed_->oversized.contains(entry.first) !=
                                       next->oversized.contains(entry.first);
        });
        observed_ = std::move(next);
        pending_ = true;
        return nullptr;
    }
    if (!std::exchange(pending_, false) && !include_unchanged)
        return nullptr;

    return &observed_->sources;
}

} // namespace vise::luau
