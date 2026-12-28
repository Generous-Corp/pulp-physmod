// A/B: render each instrument with the Tone knob low (10%) vs the default (50%),
// write both to WAV, and measure, to see where a very dark tone setting struggles.
#include "support/instrument_probe.hpp"

#include "va-drum/va_drum.hpp"
#include "pulp-kit/pulp_kit.hpp"
#include "modal-instrument/modal_instrument.hpp"
#include "prepared-piano/prepared_piano.hpp"
#include "bowed-string/bowed_string_instrument.hpp"
#include "gong/gong_instrument.hpp"

#include <pulp/audio/audio_file.hpp>
#include <charconv>
#include <chrono>
#include <cstdint>
#include <cstdio>
#include <functional>
#include <string>

using namespace physmod::test;

static void write_wav(const std::string& path, const std::vector<float>& x) {
    FILE* f = std::fopen(path.c_str(), "wb");
    if (!f) return;
    uint32_t n = x.size(), sr = uint32_t(kFs), br = sr * 4, dsz = n * 4, rsz = 36 + dsz, s16 = 16;
    uint16_t fmt = 3, ch = 1, ba = 4, bps = 32;
    std::fwrite("RIFF", 1, 4, f); std::fwrite(&rsz, 4, 1, f); std::fwrite("WAVE", 1, 4, f);
    std::fwrite("fmt ", 1, 4, f); std::fwrite(&s16, 4, 1, f); std::fwrite(&fmt, 2, 1, f);
    std::fwrite(&ch, 2, 1, f); std::fwrite(&sr, 4, 1, f); std::fwrite(&br, 4, 1, f);
    std::fwrite(&ba, 2, 1, f); std::fwrite(&bps, 2, 1, f);
    std::fwrite("data", 1, 4, f); std::fwrite(&dsz, 4, 1, f);
    std::fwrite(x.data(), 4, n, f); std::fclose(f);
}

// Render with one parameter overridden before processing.
static std::vector<float> render_param(pulp::format::Processor& proc,
                                       pulp::state::ParamID tone_id, float tone,
                                       std::vector<Note> notes, double seconds) {
    pulp::state::StateStore store;
    proc.set_state_store(&store);
    proc.define_parameters(store);
    store.set_value(tone_id, tone);
    pulp::format::PrepareContext ctx;
    ctx.sample_rate = kFs;
    ctx.max_buffer_size = kBlock;
    proc.prepare(ctx);

    const int total = static_cast<int>(seconds * kFs);
    std::vector<float> out(static_cast<std::size_t>(total), 0.0f);
    std::vector<float> lbuf(kBlock, 0.0f), rbuf(kBlock, 0.0f), zero(kBlock, 0.0f);
    int pos = 0;
    std::size_t ni = 0;
    while (pos < total) {
        const int nn = std::min(kBlock, total - pos);
        // Re-apply Tone every block, as the real Processor reads it per block.
        store.set_value(tone_id, tone);
        float* op[2] = {lbuf.data(), rbuf.data()};
        const float* ip[2] = {zero.data(), zero.data()};
        pulp::audio::BufferView<float> ov(op, 2, nn);
        pulp::audio::BufferView<const float> iv(ip, 2, nn);
        pulp::midi::MidiBuffer min, mout;
        while (ni < notes.size() && notes[ni].sample < pos + nn) {
            auto e = pulp::midi::MidiEvent::note_on(0, uint8_t(notes[ni].note), uint8_t(notes[ni].velocity));
            e.sample_offset = notes[ni].sample - pos;
            min.add(e); ++ni;
        }
        pulp::format::ProcessContext pc; pc.sample_rate = kFs; pc.num_samples = nn;
        proc.process(ov, iv, min, mout, pc);
        for (int i = 0; i < nn; ++i) out[pos + i] = lbuf[i];
        pos += nn;
    }
    return out;
}

struct Case {
    const char* name;
    std::function<std::unique_ptr<pulp::format::Processor>()> make;
    pulp::state::ParamID tone_id;
    float tone_lo, tone_hi;  // "knob at ~10%" and default, in each param's own units
    int note, vel;
    double seconds;
};

// Brightness proxy: RMS of the first difference over RMS of the signal. A
// first difference is a crude high-pass, so more high-frequency content raises
// it. Monotonic and robust -- unlike a hand-rolled DFT centroid.
static double brightness(const std::vector<float>& x) {
    double sig = 0.0, diff = 0.0;
    for (std::size_t i = 1; i < x.size(); ++i) {
        sig += double(x[i]) * x[i];
        const double d = double(x[i]) - x[i - 1];
        diff += d * d;
    }
    return sig > 0.0 ? std::sqrt(diff / sig) : 0.0;
}

static int render_sections(const std::string& out, int decay_override, uint8_t note) {
    using namespace pulp::examples;
    constexpr int sample_rate = 48000;
    constexpr int block_size = 512;
    constexpr int frames = 10 * sample_rate;
    constexpr int note_off = 5 * sample_rate;
    for (const auto profile : {BowedStringProfile::cello_section, BowedStringProfile::violin_section,
                               BowedStringProfile::viola_section, BowedStringProfile::double_bass_section}) {
        BowedStringInstrument instrument(profile);
        pulp::state::StateStore state;
        instrument.set_state_store(&state);
        instrument.define_parameters(state);
        if (decay_override >= 0) state.set_value(kBowDecay, static_cast<float>(decay_override));
        pulp::format::PrepareContext prepare;
        prepare.sample_rate = sample_rate;
        prepare.max_buffer_size = block_size;
        instrument.prepare(prepare);
        pulp::audio::AudioFileData audio;
        audio.sample_rate = sample_rate;
        audio.channels.assign(2, std::vector<float>(frames));
        std::vector<double> block_costs;
        block_costs.reserve((frames + block_size - 1) / block_size);
        pulp::format::ProcessContext context;
        context.sample_rate = sample_rate;
        pulp::midi::MidiBuffer midi_out;
        for (int pos = -block_size; pos < frames; pos += block_size) {
            const int count = std::min(block_size, frames - pos);
            std::array<float, block_size> left{}, right{};
            float* channels[] = {left.data(), right.data()};
            pulp::audio::BufferView<float> output(channels, 2, count);
            pulp::midi::MidiBuffer midi_in;
            if (pos < 0) {
                for (const uint8_t controller : {7, 11, 2})
                    midi_in.add(pulp::midi::MidiEvent::cc(0, controller, 100));
            } else if (pos == 0) {
                midi_in.add(pulp::midi::MidiEvent::note_on(0, note, 100));
            } else if (pos <= note_off && note_off < pos + count) {
                auto event = pulp::midi::MidiEvent::note_off(0, note, 0);
                event.sample_offset = note_off - pos;
                midi_in.add(event);
            }
            context.num_samples = count;
            const auto start = std::chrono::steady_clock::now();
            instrument.process(output, {}, midi_in, midi_out, context);
            const auto elapsed = std::chrono::duration<double, std::micro>(
                std::chrono::steady_clock::now() - start).count();
            if (pos < 0) continue;
            if (pos < note_off) block_costs.push_back(elapsed);
            std::copy_n(left.begin(), count, audio.channels[0].begin() + pos);
            std::copy_n(right.begin(), count, audio.channels[1].begin() + pos);
        }
        const auto voicing = bowed_string_voicing(profile);
        for (const auto& channel : audio.channels) {
            if (!all_finite(channel) || peak(channel) <= 0.001 || peak(channel) >= 1.0) {
                std::fprintf(stderr, "%s produced invalid audio\n", voicing.name);
                return 1;
            }
        }
        if (!pulp::audio::write_wav_file(out + "/" + voicing.id + ".wav", audio,
                                         pulp::audio::WavBitDepth::Float32)) return 1;
        std::sort(block_costs.begin(), block_costs.end());
        std::printf("%s hold p95 %.1f us, max %.1f us (%zu blocks)\n", voicing.name,
                    block_costs[block_costs.size() * 95 / 100], block_costs.back(), block_costs.size());
    }
    return 0;
}

int main(int argc, char** argv) {
    using namespace pulp::examples;
    if (argc >= 2 && std::string_view(argv[1]) == "--sections") {
        int decay = -1;
        int note = 60;
        if (argc == 4 || argc == 5) {
            const std::string_view value = argv[3];
            if (value != "default") {
                const auto [end, error] = std::from_chars(value.data(), value.data() + value.size(), decay);
                if (error != std::errc{} || end != value.data() + value.size() || decay < 0 || decay > 100) {
                    std::fprintf(stderr, "Section decay must be an integer from 0 to 100, or default\n");
                    return 1;
                }
            }
            if (argc == 5) {
                const std::string_view midi_note = argv[4];
                const auto [end, error] = std::from_chars(midi_note.data(), midi_note.data() + midi_note.size(), note);
                if (error != std::errc{} || end != midi_note.data() + midi_note.size() || note < 0 || note > 127) {
                    std::fprintf(stderr, "MIDI note must be an integer from 0 to 127\n");
                    return 1;
                }
            }
        } else if (argc != 3) {
            std::fprintf(stderr, "Usage: %s --sections OUTPUT_DIRECTORY [DECAY_PERCENT|default [MIDI_NOTE]]\n", argv[0]);
            return 1;
        }
        return render_sections(argv[2], decay, static_cast<uint8_t>(note));
    }
    const std::string out = argc > 1 ? argv[1] : "/tmp/physmod-tone-ab";
    // Only instruments with a Tone control (the ModalInstrument uses strike/
    // pickup position instead, so it has no Tone knob to sweep).
    // tone_lo = knob at ~10% of range; tone_hi = the default. Gong's Tone is a
    // 0..1 control; the rest are 0..100.
    const std::vector<Case> cases = {
        {"VaDrum",        create_va_drum,        kVaDrumTone,      10.0f, 50.0f, 36, 110, 1.5},
        {"PulpKit-kick",  create_pulp_kit,       kPulpKitKickTone, 10.0f, 50.0f, 36, 120, 1.5},
        {"PreparedPiano", create_prepared_piano, kPrepTone,        10.0f, 60.0f, 60, 110, 1.5},
        {"BowedString",   create_bowed_string,   kBowTone,         10.0f, 55.0f, 57, 100, 2.0},
        {"Violin", [] { return std::make_unique<BowedStringInstrument>(BowedStringProfile::violin); },
                   kBowTone, 10.0f, bowed_string_voicing(BowedStringProfile::violin).tone, 67, 100, 2.0},
        {"Viola", [] { return std::make_unique<BowedStringInstrument>(BowedStringProfile::viola); },
                  kBowTone, 10.0f, bowed_string_voicing(BowedStringProfile::viola).tone, 60, 100, 2.0},
        {"DoubleBass", [] { return std::make_unique<BowedStringInstrument>(BowedStringProfile::double_bass); },
                       kBowTone, 10.0f, bowed_string_voicing(BowedStringProfile::double_bass).tone, 43, 100, 2.0},
        {"Gong",          create_gong,           kGongTone,         0.1f,  0.5f, 48, 120, 2.0},
    };
    std::printf("%-16s %8s %8s %10s %10s\n", "instrument", "tone", "peak", "rms", "bright");
    for (const auto& c : cases) {
        for (float tone : {c.tone_lo, c.tone_hi}) {
            auto p = c.make();
            auto y = render_param(*p, c.tone_id, tone, {{int(0.01 * kFs), c.note, c.vel}}, c.seconds);
            const double pk = peak(y), rm = rms(y, 0.05, c.seconds - 0.1), br = brightness(y);
            const char* tag = (tone == c.tone_lo) ? "lo(~10%)" : "default";
            std::printf("%-16s %8s %8.4f %10.5f %10.4f\n", c.name, tag, pk, rm, br);
            write_wav(out + "/" + c.name + "_tone_" + tag + ".wav", y);
        }
    }
    std::printf("\nWAVs written to %s/\n", out.c_str());
    return 0;
}
