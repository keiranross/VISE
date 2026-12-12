#include "../src/spatial_audio.hpp"

#include <cmath>
#include <cstddef>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <limits>
#include <string_view>
#include <vector>

// vise.audio.play_at: how loud, how far left or right and how bright a sound
// is from where the ears are, and the WAV reader every sound goes through.

namespace {

int g_failures = 0;

void check_impl(bool condition, const char* expr, int line)
{
    if (!condition) {
        std::fprintf(stderr, "FAIL [spatial_audio_tests.cpp:%d]: %s\n", line, expr);
        ++g_failures;
    }
}

#define CHECK(expr) check_impl(static_cast<bool>(expr), #expr, __LINE__)

bool near_to(double a, double b, double within = 0.01)
{
    return std::fabs(a - b) <= within;
}

using vise::luau::Ears;
using vise::luau::Reach;
using vise::luau::SpatialMix;
using vise::luau::spatial_mix;

constexpr double kPi = 3.14159265358979323846;

// Ears at the origin facing north (+Y), the game's heading 0.
const Ears north{0.0, 0.0, 0.0, 0.0};
const Reach reach{2.0, 40.0, 1.0};

void test_left_and_right()
{
    // Straight ahead: both speakers alike, at constant power.
    const SpatialMix ahead = spatial_mix(north, 0.0, 5.0, 0.0, reach);
    CHECK(near_to(ahead.left, ahead.right, 0.001));
    CHECK(near_to(ahead.left * ahead.left + ahead.right * ahead.right, 1.0));

    // East is on the right when facing north; west on the left.
    const SpatialMix east = spatial_mix(north, 5.0, 0.0, 0.0, reach);
    CHECK(east.right > 0.9f && east.left < 0.35f);
    CHECK(near_to(east.left * east.left + east.right * east.right, 1.0));
    const SpatialMix west = spatial_mix(north, -5.0, 0.0, 0.0, reach);
    CHECK(west.left > 0.9f && west.right < 0.35f);
    // The far ear still hears a little.
    CHECK(east.left > 0.05f && west.right > 0.05f);

    // Heading pi/2 (radians, as the game gives it) faces west (-X): north is
    // then on the right, south on the left.
    const Ears west_facing{0.0, 0.0, 0.0, kPi / 2.0};
    const SpatialMix north_of = spatial_mix(west_facing, 0.0, 5.0, 0.0, reach);
    CHECK(north_of.right > 0.9f && north_of.left < 0.35f);
    const SpatialMix south_of = spatial_mix(west_facing, 0.0, -5.0, 0.0, reach);
    CHECK(south_of.left > 0.9f && south_of.right < 0.35f);
    // Headings wrap: 5 pi/2 and -3 pi/2 are pi/2.
    const SpatialMix wrapped = spatial_mix(Ears{0.0, 0.0, 0.0, 2.5 * kPi}, 0.0, 5.0, 0.0, reach);
    CHECK(near_to(wrapped.right, north_of.right, 0.001));
    const SpatialMix negative = spatial_mix(Ears{0.0, 0.0, 0.0, -1.5 * kPi}, 0.0, 5.0, 0.0, reach);
    CHECK(near_to(negative.right, north_of.right, 0.001));

    // Ears away from the origin: only the difference counts.
    const SpatialMix moved = spatial_mix(Ears{100.0, -50.0, 7.0, 0.0}, 105.0, -50.0, 7.0, reach);
    CHECK(near_to(moved.right, east.right, 0.001) && near_to(moved.gain, east.gain, 0.001));

    // Right on top of the ears, or straight above them: no side to pan to.
    const SpatialMix same = spatial_mix(north, 0.0, 0.0, 0.0, reach);
    CHECK(near_to(same.left, same.right, 0.001) && near_to(same.gain, 1.0));
    const SpatialMix above = spatial_mix(north, 0.0, 0.0, 3.0, reach);
    CHECK(near_to(above.left, above.right, 0.001));
}

void test_distance()
{
    // Full volume within `near`, nothing from `far` on, quieter all the way between.
    CHECK(near_to(spatial_mix(north, 0.0, 1.0, 0.0, reach).gain, 1.0));
    CHECK(near_to(spatial_mix(north, 0.0, 2.0, 0.0, reach).gain, 1.0));
    CHECK(spatial_mix(north, 0.0, 40.0, 0.0, reach).gain == 0.0f);
    CHECK(spatial_mix(north, 0.0, 400.0, 0.0, reach).gain == 0.0f);
    float last = 2.0f;
    for (double d = 2.0; d <= 40.0; d += 0.5) {
        const float g = spatial_mix(north, 0.0, d, 0.0, reach).gain;
        CHECK(g <= last && g >= 0.0f);
        last = g;
    }
    // Inverse distance until the last stretch: twice as far, half as loud.
    CHECK(near_to(spatial_mix(north, 0.0, 4.0, 0.0, reach).gain, 0.5));
    CHECK(near_to(spatial_mix(north, 0.0, 8.0, 0.0, reach).gain, 0.25));
    // Height counts toward the distance.
    CHECK(near_to(spatial_mix(north, 0.0, 0.0, 4.0, reach).gain, 0.5));

    // The script's volume scales it.
    const Reach quiet{2.0, 40.0, 0.5};
    CHECK(near_to(spatial_mix(north, 0.0, 4.0, 0.0, quiet).gain, 0.25));
    CHECK(near_to(spatial_mix(north, 0.0, 1.0, 0.0, quiet).gain, 0.5));
}

void test_brightness()
{
    // Close and in front: open; far: dull; behind: duller and a little quieter.
    const SpatialMix close = spatial_mix(north, 0.0, 1.5, 0.0, reach);
    CHECK(close.cutoff_hz >= 15000.0f);
    const SpatialMix mid = spatial_mix(north, 0.0, 20.0, 0.0, reach);
    const SpatialMix far = spatial_mix(north, 0.0, 39.0, 0.0, reach);
    CHECK(mid.cutoff_hz < close.cutoff_hz && far.cutoff_hz < mid.cutoff_hz);
    CHECK(far.cutoff_hz >= 2000.0f && far.cutoff_hz <= 4000.0f);
    const SpatialMix behind = spatial_mix(north, 0.0, -20.0, 0.0, reach);
    CHECK(behind.cutoff_hz < mid.cutoff_hz);
    CHECK(behind.gain < mid.gain && behind.gain > mid.gain * 0.7f);
    CHECK(near_to(behind.left, behind.right, 0.001));
}

void test_bad_input()
{
    // Numbers a script should not pass give silence, never NaN.
    const double nan = std::numeric_limits<double>::quiet_NaN();
    const double inf = std::numeric_limits<double>::infinity();
    for (const SpatialMix m : {spatial_mix(north, nan, 0.0, 0.0, reach),
                               spatial_mix(north, inf, 0.0, 0.0, reach),
                               spatial_mix(Ears{0.0, 0.0, 0.0, nan}, 1.0, 0.0, 0.0, reach),
                               spatial_mix(north, 0.0, 5.0, 0.0, Reach{nan, 40.0, 1.0}),
                               spatial_mix(north, 0.0, 5.0, 0.0, Reach{2.0, 1.0, 1.0}),
                               spatial_mix(north, 0.0, 5.0, 0.0, Reach{0.0, 40.0, 1.0}),
                               spatial_mix(north, 0.0, 5.0, 0.0, Reach{2.0, 40.0, -1.0})}) {
        CHECK(m.gain == 0.0f);
        CHECK(std::isfinite(m.left) && std::isfinite(m.right) && std::isfinite(m.cutoff_hz));
    }
}

void test_filter_frequency()
{
    using vise::luau::filter_frequency;
    // XAudio2's state-variable low-pass: 2 sin(pi f / rate), at most 1 (open).
    CHECK(near_to(filter_frequency(1000.0f, 48000u), 2.0 * std::sin(3.14159265358979 * 1000.0 / 48000.0), 1e-5));
    CHECK(filter_frequency(20000.0f, 48000u) == 1.0f);
    CHECK(filter_frequency(8000.0f, 48000u) == 1.0f); // a sixth of the rate or more is open
    CHECK(filter_frequency(7000.0f, 48000u) < 1.0f);
    CHECK(filter_frequency(0.0f, 48000u) == 0.0f);
    CHECK(filter_frequency(1000.0f, 0u) == 1.0f);
}

void put_u16(std::vector<std::uint8_t>& out, std::uint16_t v)
{
    out.push_back(static_cast<std::uint8_t>(v & 0xFFu));
    out.push_back(static_cast<std::uint8_t>(v >> 8));
}

void put_u32(std::vector<std::uint8_t>& out, std::uint32_t v)
{
    put_u16(out, static_cast<std::uint16_t>(v & 0xFFFFu));
    put_u16(out, static_cast<std::uint16_t>(v >> 16));
}

void put_tag(std::vector<std::uint8_t>& out, std::string_view tag)
{
    for (const char c : tag)
        out.push_back(static_cast<std::uint8_t>(c));
}

struct WavSpec {
    std::uint16_t tag = 1;
    std::uint16_t channels = 1;
    std::uint32_t rate = 48000;
    std::uint16_t bits = 16;
    std::uint16_t align = 0; // 0: channels * bits / 8
    std::uint32_t data = 8;  // bytes of samples
    std::uint32_t data_says = 0xFFFFFFFFu; // the size the chunk claims; all ones: `data`
    std::size_t fmt_size = 16;
    bool junk_first = false; // an odd-sized chunk (padded) before "fmt "
    bool extensible = false;
};

std::vector<std::uint8_t> wav(const WavSpec& s)
{
    std::vector<std::uint8_t> body;
    put_tag(body, "WAVE");
    if (s.junk_first) {
        put_tag(body, "LIST");
        put_u32(body, 3u);
        body.insert(body.end(), {1, 2, 3, 0}); // 3 bytes and the pad byte
    }
    put_tag(body, "fmt ");
    const std::size_t fmt_size = s.extensible ? 40u : s.fmt_size;
    put_u32(body, static_cast<std::uint32_t>(fmt_size));
    const std::uint16_t align = s.align != 0 ? s.align : static_cast<std::uint16_t>(s.channels * s.bits / 8u);
    put_u16(body, s.extensible ? std::uint16_t{0xFFFE} : s.tag);
    put_u16(body, s.channels);
    put_u32(body, s.rate);
    put_u32(body, s.rate * align);
    put_u16(body, align);
    put_u16(body, s.bits);
    if (s.extensible) {
        put_u16(body, 22u);
        put_u16(body, s.bits);
        put_u32(body, s.channels == 2 ? 3u : 4u);
        put_u16(body, s.tag); // the sub-format GUID starts with the format tag
        body.insert(body.end(), {0x00, 0x00, 0x00, 0x00, 0x10, 0x00, 0x80, 0x00, 0x00, 0xAA, 0x00, 0x38, 0x9B, 0x71});
    } else {
        for (std::size_t i = 16; i < fmt_size; ++i)
            body.push_back(0);
    }
    put_tag(body, "data");
    put_u32(body, s.data_says == 0xFFFFFFFFu ? s.data : s.data_says);
    for (std::uint32_t i = 0; i < s.data; ++i)
        body.push_back(static_cast<std::uint8_t>(i));
    std::vector<std::uint8_t> file;
    put_tag(file, "RIFF");
    put_u32(file, static_cast<std::uint32_t>(body.size()));
    file.insert(file.end(), body.begin(), body.end());
    return file;
}

void test_wav_reader()
{
    using vise::luau::parse_wav;
    const auto read = [](const WavSpec& s) { return parse_wav(wav(s)); };

    const auto mono = read(WavSpec{});
    CHECK(mono.has_value());
    CHECK(mono->channels == 1 && mono->sample_rate == 48000u && mono->bits == 16 && !mono->is_float);
    CHECK(mono->block_align == 2 && mono->data_bytes == 8u && mono->data_offset == 44u);

    const auto stereo8 = read(WavSpec{.channels = 2, .rate = 22050, .bits = 8});
    CHECK(stereo8.has_value() && stereo8->channels == 2 && stereo8->bits == 8 && stereo8->block_align == 2);

    const auto floats = read(WavSpec{.tag = 3, .bits = 32, .data = 16});
    CHECK(floats.has_value() && floats->is_float && floats->bits == 32 && floats->data_bytes == 16u);

    const auto ext = read(WavSpec{.channels = 2, .data = 16, .extensible = true});
    CHECK(ext.has_value() && ext->channels == 2 && ext->bits == 16 && !ext->is_float);
    const auto ext_float = read(WavSpec{.tag = 3, .bits = 32, .data = 16, .extensible = true});
    CHECK(ext_float.has_value() && ext_float->is_float);

    // A chunk before "fmt " is skipped, its pad byte too.
    const auto junk = read(WavSpec{.junk_first = true});
    CHECK(junk.has_value() && junk->data_offset == 56u);
    // A longer fmt chunk (18 bytes, cbSize) is fine.
    CHECK(read(WavSpec{.fmt_size = 18}).has_value());

    // A part frame at the end is left out.
    const auto ragged = read(WavSpec{.data = 9});
    CHECK(ragged.has_value() && ragged->data_bytes == 8u);

    // Refused: no samples, a data chunk longer than the file, other formats,
    // three channels, odd sizes, rates XAudio2 does not take, broken headers.
    CHECK(!read(WavSpec{.data = 0}));
    CHECK(!read(WavSpec{.data = 1}));
    CHECK(!read(WavSpec{.data_says = 100}));
    CHECK(!read(WavSpec{.tag = 2}));                        // ADPCM
    CHECK(!read(WavSpec{.tag = 3, .bits = 16}));            // float must be 32-bit
    CHECK(!read(WavSpec{.bits = 24, .data = 6}));
    CHECK(!read(WavSpec{.channels = 3, .data = 6}));
    CHECK(!read(WavSpec{.channels = 0}));
    CHECK(!read(WavSpec{.align = 3}));
    CHECK(!read(WavSpec{.rate = 500}));
    CHECK(!read(WavSpec{.rate = 300000}));
    CHECK(!read(WavSpec{.fmt_size = 14}));
    std::vector<std::uint8_t> file = wav(WavSpec{});
    CHECK(parse_wav(file).has_value());
    for (const std::size_t at : {std::size_t{0}, std::size_t{8}, std::size_t{12}, std::size_t{36}}) {
        std::vector<std::uint8_t> bad = file;
        bad[at] ^= 0x20u; // breaks "RIFF", "WAVE", "fmt " or "data"
        CHECK(!parse_wav(bad));
    }
    for (std::size_t cut = 0; cut < 44u; ++cut)
        CHECK(!parse_wav(std::span<const std::uint8_t>(file.data(), cut)));
    CHECK(!parse_wav({}));
    // A chunk size that runs past the end of the file.
    std::vector<std::uint8_t> long_fmt = file;
    long_fmt[16] = 0xFF;
    long_fmt[17] = 0xFF;
    long_fmt[18] = 0xFF;
    long_fmt[19] = 0x7F;
    CHECK(!parse_wav(long_fmt));
}

// Room for one more sound, and the plugin's shutdown: it lets go of every
// sound and of XAudio2 (its callbacks live in this module), and the next sound
// opens XAudio2 again.
void test_room_and_shutdown()
{
    using namespace vise::luau;
#if defined(_WIN32)
    CHECK(spatial_has_room()); // nothing plays yet
#else
    CHECK(!spatial_has_room()); // no sounds off Windows
#endif
    spatial_shutdown(); // nothing open yet: harmless
    if (!spatial_audio_available())
        return; // no sound device here (CI): the rest needs one
    int owner = 0;
    WavSpec second;
    second.data = 96000u; // a second of 48 kHz mono, played at volume 0
    const std::vector<std::uint8_t> one = wav(second);
    const Reach silent{2.0, 40.0, 0.0};
    const std::uint32_t id = spatial_play(&owner, one, 0.0, 0.0, 0.0, silent);
    CHECK(id != 0u);
    CHECK(spatial_playing(&owner, id));
    spatial_shutdown();
    CHECK(!spatial_playing(&owner, id));
    CHECK(spatial_has_room());
    const std::uint32_t again = spatial_play(&owner, one, 0.0, 0.0, 0.0, silent);
    CHECK(again != 0u);
    CHECK(spatial_playing(&owner, again));
    spatial_stop_all(&owner);
    CHECK(!spatial_playing(&owner, again));
}

} // namespace

int main()
{
    test_left_and_right();
    test_distance();
    test_brightness();
    test_bad_input();
    test_filter_frequency();
    test_wav_reader();
    test_room_and_shutdown();
    if (g_failures != 0) {
        std::fprintf(stderr, "spatial_audio_tests: %d check(s) failed\n", g_failures);
        return 1;
    }
    std::puts("spatial_audio_tests: all checks passed");
    return 0;
}
