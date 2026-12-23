#include "bowed_string_instrument.hpp"
#include <pulp/format/standalone.hpp>
#include <pulp/audio/audio_file.hpp>
#include <pulp/audio/rolling_audio_capture_buffer.hpp>
#include <cstdlib>
#include <pulp/runtime/log.hpp>
#include <algorithm>
#include <atomic>
#include <csignal>
#include <chrono>
#include <charconv>
#include <span>
#include <iostream>
#include <filesystem>
#include <thread>
#include <string_view>
#include <vector>

namespace { std::atomic<bool> quit{false}; void stop(int) { quit.store(true); } }
#ifdef PHYSMOD_VELLUM_EDITOR
#include "vellum_editor.hpp"

namespace { pulp::audio::RollingAudioCaptureBuffer* keyboard_capture = nullptr; }
namespace {
void configure_offscreen_verification(const char* output_directory) {
    std::filesystem::create_directories(output_directory);
    ::setenv("PULP_HEADLESS", "1", 1);
    ::setenv("PULP_AUDIO_DEVICE", "null", 1);
    const auto screenshot = std::filesystem::path(output_directory) / "screenshot.png";
    ::setenv("PULP_SCREENSHOT", screenshot.c_str(), 1);
}
}
namespace pulp::examples {
int verify_vellum_editor(const char* output_directory, std::span<const uint8_t> section_notes = {}, bool dynamics = false, bool presentation = false, bool burst = false, bool controls = false, bool cello_sweep = false, bool sustained = false);
}
#endif

int main(int argc, char** argv) {
    if (argc >= 2 && std::string_view(argv[1]) == "--help") {
        std::cout << "BowedString standalone\n"
                     "  --help                         show this help\n"
                     "  --verify-bow-controls DIR      run the off-screen verifier\n"
                     "  --verify-imported-ui DIR       verify the imported editor\n";
#ifndef PHYSMOD_VELLUM_EDITOR
        std::cout << "  (verification requires a Vellum editor bundle in this build)\n";
#endif
        return 0;
    }
#ifndef PHYSMOD_VELLUM_EDITOR
    if (argc >= 2 && (std::string_view(argv[1]) == "--verify-bow-controls" ||
                      std::string_view(argv[1]) == "--verify-imported-ui" ||
                      std::string_view(argv[1]) == "--trace-drag-offscreen" ||
                      std::string_view(argv[1]) == "--trace-drag" ||
                      std::string_view(argv[1]) == "--trace-bow")) {
        std::cerr << "This standalone was built without a Vellum editor bundle. "
                     "Refusing to launch the normal window for an off-screen verifier.\n";
        return 2;
    }
#endif
#ifndef PHYSMOD_VELLUM_EDITOR
    // A processor-only build is not an interactive Physical Studio standalone.
    // Refuse to open a misleading window when the imported Vellum editor was
    // omitted from the build.  QA and users must receive the real editor or a
    // clear configuration error, never a static/non-interactive fallback.
    std::cerr << "BowedString was built without the Vellum editor bundle; "
                 "reconfigure with PHYSMOD_VELLUM_BUNDLE before launching.\n";
    return 2;
#endif
#ifdef PHYSMOD_VELLUM_EDITOR
    if (argc >= 2 && std::string_view(argv[1]) == "--render-cello-controls") {
        if (argc != 3 && argc != 4) {
            std::cerr << "Usage: --render-cello-controls <directory> [MIDI note]\n";
            return 2;
        }
        int note = 45;
        if (argc == 4) {
            const std::string_view token(argv[3]);
            const auto end = token.data() + token.size();
            const auto parsed = std::from_chars(token.data(), end, note);
            if (parsed.ec != std::errc{} || parsed.ptr != end || note < 0 || note > 127) {
                std::cerr << "Invalid MIDI note for --render-cello-controls: " << token << '\n';
                return 2;
            }
        }
        const uint8_t notes[] = {static_cast<uint8_t>(note)};
        return pulp::examples::verify_vellum_editor(argv[2], notes, true, false, false, false, true);
    }
    if (argc == 3 && std::string_view(argv[1]) == "--verify-bow-controls") {
        configure_offscreen_verification(argv[2]);
        return pulp::examples::verify_vellum_editor(argv[2], {}, false, false, false, true);
    }
    if (argc == 3 && std::string_view(argv[1]) == "--trace-drag-offscreen") {
        configure_offscreen_verification(argv[2]);
        return pulp::examples::verify_vellum_editor(argv[2], {}, false, true, true);
    }
    if (argc == 3 && std::string_view(argv[1]) == "--verify-sustained-bow") {
        configure_offscreen_verification(argv[2]);
        return pulp::examples::verify_vellum_editor(argv[2], {}, false, true, true, false, false, true);
    }
    if (argc == 3 && std::string_view(argv[1]) == "--trace-bow") {
        configure_offscreen_verification(argv[2]);
        return pulp::examples::verify_vellum_editor(argv[2], {}, false, true, false, false, false, true);
    }
    if (argc == 3 && std::string_view(argv[1]) == "--trace-drag") {
        configure_offscreen_verification(argv[2]);
        return pulp::examples::verify_vellum_editor(argv[2], {}, false, true);
    }
    if (argc == 3 && std::string_view(argv[1]) == "--verify-imported-ui") {
        configure_offscreen_verification(argv[2]);
        return pulp::examples::verify_vellum_editor(argv[2]);
    }
    const bool dynamics = argc >= 3 && std::string_view(argv[1]) == "--render-section-dynamics";
    if (dynamics || (argc >= 3 && std::string_view(argv[1]) == "--render-section-ab")) {
        std::vector<uint8_t> notes;
        if (argc == 3) notes = {57, 60, 62};
        for (int i = 3; i < argc; ++i) {
            const std::string_view token(argv[i]);
            int note = 0;
            const auto end = token.data() + token.size();
            const auto parsed = std::from_chars(token.data(), end, note);
            if (parsed.ec != std::errc{} || parsed.ptr != end || note < 0 || note > 127) {
                std::cerr << "Invalid MIDI note for --render-section-ab: " << token << '\n';
                return 2;
            }
            if (std::find(notes.begin(), notes.end(), note) == notes.end())
                notes.push_back(static_cast<uint8_t>(note));
        }
        return pulp::examples::verify_vellum_editor(argv[2], notes, dynamics);
    }
#else
    (void)argc;
    (void)argv;
#endif
    std::signal(SIGINT, stop);
    std::signal(SIGTERM, stop);
#ifdef PHYSMOD_VELLUM_EDITOR
    constexpr std::uint64_t capture_frames = 16384;
    constexpr std::uint64_t capture_capacity = 8 * 48000;
    const char* capture_path = std::getenv("PHYSMOD_KEYBOARD_TEST_WAV");
    pulp::audio::RollingAudioCaptureBuffer capture;
    if (capture_path && !capture.prepare({2, capture_capacity})) return 1;
    if (capture_path) keyboard_capture = &capture;
    pulp::format::StandaloneApp app([] {
        return pulp::examples::create_vellum_bowed_string(keyboard_capture);
    });
#else
    pulp::format::StandaloneApp app(pulp::examples::create_bowed_string);
#endif
    pulp::format::StandaloneConfig config;
    config.sample_rate = 48000.0;
    config.buffer_size = 256;
    config.output_channels = 2;
    config.input_channels = 0;
    config.supports_audio_input = false;
    config.enable_musical_typing_keyboard = true;
#ifdef PHYSMOD_VELLUM_EDITOR
    if (capture_path) {
        config.headless = true;
        config.audio_device_id = "null";
        config.screenshot_keeps_audio = true;
    }
#endif
    app.set_config(config);
    if (!app.run_with_editor(false)) return 1;
#ifdef PHYSMOD_VELLUM_EDITOR
    if (capture_path) {
        // The standalone host has stopped its audio thread before returning.
        pulp::audio::AudioFileData samples;
        samples.sample_rate = 48000;
        const auto snapshot = capture.snapshot_last(capture_capacity);
        if (snapshot.frame_count < capture_frames) return 1;
        samples.channels.assign(2, std::vector<float>(snapshot.frame_count));
        float* channels[]{samples.channels[0].data(), samples.channels[1].data()};
        const auto result = capture.materialize_quiescent(snapshot,
            pulp::audio::BufferView<float>(channels, 2, snapshot.frame_count));
        if (result.frames_copied != snapshot.frame_count) return 1;

        // Preserve the key sequence even when screenshot capture waits through
        // the release tail. A peak in either channel also survives the idle check.
        std::size_t peak_frame = 0;
        float peak = 0.0f;
        for (const auto& channel : samples.channels) {
            for (std::size_t i = 0; i < channel.size(); ++i) {
                const float amplitude = std::abs(channel[i]);
                if (amplitude <= peak) continue;
                peak_frame = i;
                peak = amplitude;
            }
        }
        const auto start = std::min<std::size_t>(peak_frame > capture_frames / 2
            ? peak_frame - capture_frames / 2 : 0, snapshot.frame_count - capture_frames);
        for (auto& channel : samples.channels) {
            std::move(channel.begin() + start, channel.begin() + start + capture_frames,
                      channel.begin());
            channel.resize(capture_frames);
        }
        if (!pulp::audio::write_wav_file(capture_path, samples, pulp::audio::WavBitDepth::Int24))
            return 1;
    }
#endif
    return 0;
}
