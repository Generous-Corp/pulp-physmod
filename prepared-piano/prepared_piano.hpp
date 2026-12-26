#pragma once
#ifndef PHYSMOD_VELLUM_SDK
#include "../physical_studio_view.hpp"
#endif

// PreparedPiano -- a polyphonic prepared-string instrument.
//
// A prepared piano places an object against or through a string. What no sample
// library can hold is that the preparation's TYPE, POSITION and STRENGTH are
// continuous and per-note: sliding a bolt along the string, or pressing it in
// harder, is a physically coherent family of sounds, not a switch between
// recorded takes. This instrument makes those three the knobs.
//
// Each note is a PreparedString -- a linear stiff string plus one lumped
// contact at a movable point. Three preparation types share that one structure:
//
//   * Buzz (a loose bolt): a one-sided collision at the contact point. The
//     string rattles against the object, which transfers energy up the spectrum
//     -- measurably more energy above 2 kHz than the clean string, rising with
//     strike velocity (a bolt rattles more when the string is hit harder), and
//     decaying faster than the fundamental (the rattle also damps the note).
//   * Mute (felt/rubber): raises the decay of the modes with an antinode under
//     the felt, leaving the modes with a node there untouched -- a control-rate
//     edit to each mode's T60, no per-sample collision.
//   * Mass (a screw): shifts the frequency of the modes with an antinode under
//     the mass, leaving node modes put. (On a 1-D string a point mass shifts
//     modes; it does not split them -- true splitting needs a 2-D degeneracy.)
//
// The un-prepared limit (Strength 0) is a clean linear stiff string: every
// prepared render is compared against that baseline.
//
// A fixed one-in/one-out topology with internal polyphony: a Processor, not a
// graph. Nothing is reset on note-on -- a strike adds energy to a still-ringing
// string -- so repeats superpose and two notes ring independently.

#include "prepared_string.hpp"

#include <pulp/audio/buffer.hpp>
#include <pulp/format/processor.hpp>
#include <pulp/midi/buffer.hpp>
#include <pulp/midi/message_collector.hpp>
#include <pulp/signal/classic_reverb.hpp>
#include <pulp/signal/modal_bank.hpp>
#include <pulp/state/store.hpp>

#include <algorithm>
#include <array>
#include <atomic>
#include <bit>
#include <bitset>
#include <cmath>
#include <cstdint>
#include <memory>
#include <vector>

namespace pulp::examples {

enum PreparedPianoParams {
    kPrepLevel = 0,
    kPrepTune = 1,
    kPrepDecay = 2,
    kPrepTone = 3,
    kPrepType = 4,      ///< 0 = Buzz, 1 = Mute, 2 = Mass
    kPrepPosition = 5,
    kPrepStrength = 6,
    kPrepStrikePoint = 7,
    kPrepVelocityCurve = 8,
    kPrepBoltMass = 9,
    kPrepRattle = 10,
    kPrepRubberDamping = 11,
    kPrepOpenMix = 12,
    kPrepInharmonicity = 13,
    kPrepKeyNoise = 14,
    kPrepMicDistance = 15,
    kPrepStereoWidth = 16,
    kPrepRoom = 17,
    kPrepTail = 18,
    kPrepLid = 19,
    kPrepSoftPedal = 20,
    kPrepUnisonDetune = 21,
    kPrepDuplex = 22,
    kPrepSympathetic = 23,
};

enum class PrepType { Buzz = 0, Mute = 1, Mass = 2, Open = 3 };

class PreparedPiano : public format::Processor {
public:
#ifndef PHYSMOD_VELLUM_SDK
    std::unique_ptr<view::View> create_view() override;
#endif

    static constexpr int kNumVoices = 16;
    static constexpr int kNumModes = 48;

    /// MIDI note whose pitch equals the built-in string's mode frequencies:
    /// E2 = 82.41 Hz = MIDI 40.
    static constexpr uint8_t kRootNote = 40;

    /// Default strike and fixed pickup positions along the string.
    static constexpr float kStrikePos = 0.12f;
    static constexpr float kPickupPos = 0.28f;

    format::PluginDescriptor descriptor() const override {
        return {
            .name = "PreparedPiano",
            .manufacturer = "Pulp",
            .bundle_id = "com.pulp.prepared-piano",
            .version = PULP_PHYSMOD_VERSION,
            .category = format::PluginCategory::Instrument,
            .input_buses = {},
            .output_buses = {{"Main Out", 2, false}},
            .accepts_midi = true,
        };
    }

    void define_parameters(state::StateStore& store) override {
        // The uniform four, matching the kit convention.
        store.add_parameter({.id = kPrepLevel, .name = "Level", .unit = "%",
                             .range = {0.0f, 100.0f, 80.0f, 0.1f}});
        store.add_parameter({.id = kPrepTune, .name = "Tune", .unit = "x",
                             .range = {0.5f, 2.0f, 1.0f, 0.01f}});
        store.add_parameter({.id = kPrepDecay, .name = "Decay", .unit = "%",
                             .range = {0.0f, 100.0f, 50.0f, 0.1f}});
        // Tone is the mallet hardness: it sets the strike contact duration, and
        // a shorter contact has a flatter spectrum that reaches the high modes.
        store.add_parameter({.id = kPrepTone, .name = "Tone", .unit = "%",
                             .range = {0.0f, 100.0f, 60.0f, 0.1f}});
        // The three preparation controls -- the physically-real, per-note,
        // continuous surface a sample library cannot hold.
        store.add_parameter({.id = kPrepType, .name = "Prep Type", .unit = "",
                             .range = {0.0f, 2.0f, 0.0f, 1.0f}});
        store.add_parameter({.id = kPrepPosition, .name = "Prep Position", .unit = "",
                             .range = {0.0f, 1.0f, 0.28f, 0.001f}});
        store.add_parameter({.id = kPrepStrength, .name = "Prep Strength", .unit = "%",
                             .range = {0.0f, 100.0f, 0.0f, 0.1f}});
        store.add_parameter({.id = kPrepStrikePoint, .name = "Strike Point", .unit = "",
                             .range = {0.03f, 0.33f, kStrikePos, 0.0f}});
        store.add_parameter({.id = kPrepVelocityCurve, .name = "Velocity Curve", .unit = "",
                             .range = {0.0f, 1.0f, 0.5f, 0.0f}});
        store.add_parameter({.id = kPrepBoltMass, .name = "Bolt Mass", .unit = "g",
                             .range = {0.0f, 18.0f / 0.55f, 18.0f, 0.0f}});
        store.add_parameter({.id = kPrepRattle, .name = "Rattle", .unit = "%",
                             .range = {0.0f, 100.0f, 40.0f, 0.0f}});
        store.add_parameter({.id = kPrepRubberDamping, .name = "Rubber Damping", .unit = "%",
                             .range = {0.0f, 100.0f, 70.0f, 0.0f}});
        store.add_parameter({.id = kPrepOpenMix, .name = "Mix with Open", .unit = "%",
                             .range = {0.0f, 100.0f, 0.0f, 0.0f}});
        store.add_parameter({.id = kPrepInharmonicity, .name = "Inharmonicity", .unit = "%",
                             .range = {0.0f, 100.0f, 35.0f, 0.0f}});
        store.add_parameter({.id = kPrepKeyNoise, .name = "Key Noise", .unit = "%",
                             .range = {0.0f, 100.0f, 0.0f, 0.0f}});
        store.add_parameter({.id = kPrepMicDistance, .name = "Mic Distance", .unit = "m",
                             .range = {0.3f, 2.55f, 0.3f, 0.0f}});
        store.add_parameter({.id = kPrepStereoWidth, .name = "Stereo Width", .unit = "%",
                             .range = {0.0f, 100.0f, 0.0f, 0.0f}});
        store.add_parameter({.id = kPrepRoom, .name = "Room", .unit = "%",
                             .range = {0.0f, 100.0f, 0.0f, 0.0f}});
        store.add_parameter({.id = kPrepTail, .name = "Tail", .unit = "s",
                             .range = {0.25f, 3.25f, 1.6f, 0.0f}});
        store.add_parameter({.id = kPrepLid, .name = "Lid", .unit = "%",
                             .range = {0.0f, 100.0f, 80.0f, 0.0f}});
        store.add_parameter({.id = kPrepSoftPedal, .name = "Soft Pedal", .unit = "%",
                             .range = {0.0f, 100.0f, 0.0f, 0.0f}});
        store.add_parameter({.id = kPrepUnisonDetune, .name = "Unison Detune", .unit = "ct",
                             .range = {0.0f, 10.0f, 0.0f, 0.0f}});
        store.add_parameter({.id = kPrepDuplex, .name = "Duplex", .unit = "%",
                             .range = {0.0f, 100.0f, 0.0f, 0.0f}});
        store.add_parameter({.id = kPrepSympathetic, .name = "Sympathetic", .unit = "%",
                             .range = {0.0f, 100.0f, 0.0f, 0.0f}});
    }

    // The editor publishes type and position together. The audio thread
    // samples them at the next strike, leaving ringing voices untouched.
    bool set_note_preparation(int note, PrepType type, float position) noexcept {
        if (note < 0 || note >= static_cast<int>(note_preparations_.size()) ||
            !std::isfinite(position) ||
            (type != PrepType::Buzz && type != PrepType::Mute && type != PrepType::Mass && type != PrepType::Open)) {
            return false;
        }
        const auto type_word = static_cast<std::uint64_t>(type) + 1;
        const auto position_word = std::bit_cast<std::uint32_t>(std::clamp(position, 0.0f, 1.0f));
        note_preparations_[note].store((type_word << 32) | position_word, std::memory_order_relaxed);
        return true;
    }

    void clear_note_preparation(int note) noexcept {
        if (note >= 0 && note < static_cast<int>(note_preparations_.size()))
            note_preparations_[note].store(0, std::memory_order_relaxed);
    }

    void enqueue_editor_midi(midi::MidiEvent event) { editor_midi_.push_now(event); }
    void enable_keyboard_dampers() noexcept { keyboard_dampers_ = true; }

    void prepare(const format::PrepareContext& ctx) override {
        allocate(ctx.sample_rate, ctx.max_buffer_size);
        process_seconds_ = 0.0;
        sustain_.fill(false);
        soft_pedal_.fill(0.0f);
        received_pedal_.fill(false);
        keys_down_.fill({});
        pitch_.fill({});
        wheel_sample_ = 0;
        center_filtered_ = side_filtered_ = lid_center_ = lid_side_ = 0.0f;
        width_ = 0.0f;
        distance_mix_ = room_mix_ = 0.0f;
        lid_initialized_ = false;
        room_.prepare(ctx.sample_rate, ctx.max_buffer_size);
        room_.set_mode(signal::ClassicReverbT<>::Mode::room);
        room_.set_parameter(signal::ClassicReverbT<>::Param::decay, state().get_value(kPrepTail));
        room_.snap_parameters();
    }

    void process(audio::BufferView<float>& output,
                 const audio::BufferView<const float>&,
                 midi::MidiBuffer& midi_in,
                 midi::MidiBuffer&,
                 const format::ProcessContext& ctx) override {
        const auto n_samples = static_cast<int>(output.num_samples());
        if (n_samples <= 0) return;

        // The one time to clear the ringing strings: a timeline discontinuity.
        // A note-on is never this.
        const float tail = state().get_value(kPrepTail);
        constexpr auto decay_parameter = signal::ClassicReverbT<>::Param::decay;
        if (tail != room_.parameter(decay_parameter)) room_.set_parameter(decay_parameter, tail);
        if (ctx.should_reset_dsp_state()) {
            room_.reset();
            keys_down_.fill({});
            for (auto& wheel : pitch_) {
                wheel.bend_now = wheel.bend;
                wheel.mod_now = wheel.mod;
                wheel.ratio = std::exp2(wheel.bend / 12.0);
            }
            wheel_sample_ = 0;
            room_mix_ = 0.0f;
            lid_initialized_ = false;
            center_filtered_ = side_filtered_ = lid_center_ = lid_side_ = 0.0f;
            for (auto& v : voices_) {
                v.str.reset();
                v.open.reset();
                v.unison.reset();
                v.duplex.reset();
                for (auto& string : v.sympathetic) string.reset();
                v.noise_remaining = 0;
            }
        }

        const float level = state().get_value(kPrepLevel) / 100.0f;
        const float tune = state().get_value(kPrepTune);
        const float decay = state().get_value(kPrepDecay) / 100.0f;
        const float tone = state().get_value(kPrepTone) / 100.0f;
        const float soft_pedal = state().get_value(kPrepSoftPedal) / 100.0f;
        const float strike_position = state().get_value(kPrepStrikePoint);
        const float velocity_curve = state().get_value(kPrepVelocityCurve);
        const float velocity_exponent = std::exp2(1.0f - 2.0f * velocity_curve);
        const auto type = static_cast<PrepType>(
            std::clamp(static_cast<int>(std::lround(state().get_value(kPrepType))), 0, 2));
        const float position = std::clamp(state().get_value(kPrepPosition), 0.0f, 1.0f);
        const float strength = std::clamp(state().get_value(kPrepStrength) / 100.0f, 0.0f, 1.0f);
        const PreparationResponse response{
            state().get_value(kPrepBoltMass) / 18.0f,
            std::min(1.0f, strength * (state().get_value(kPrepRattle) / 40.0f)),
            state().get_value(kPrepRubberDamping) / 70.0f,
            std::clamp(state().get_value(kPrepOpenMix) / 100.0f, 0.0f, 1.0f),
            kB * (state().get_value(kPrepInharmonicity) / 35.0),
            state().get_value(kPrepKeyNoise) / 100.0f,
            state().get_value(kPrepUnisonDetune),
            state().get_value(kPrepDuplex) / 100.0f,
            state().get_value(kPrepSympathetic) / 100.0f,
        };

        const int block = std::min(n_samples, static_cast<int>(mix_.size()));
        std::fill(mix_.begin(), mix_.begin() + block, 0.0f);
        const bool stereo = output.num_channels() > 1;
        const float width_target = stereo ? state().get_value(kPrepStereoWidth) / 100.0f : 0.0f;
        const bool spatial = stereo && (width_target > 0.0f || width_ > 0.0f);
        if (spatial) std::fill_n(side_mix_.data(), block, 0.0f);
        editor_midi_.drain_into(midi_in, process_seconds_, block, sample_rate_);
        process_seconds_ += block / std::max(sample_rate_, 1.0);

        int cursor = 0;
        const auto event_count = static_cast<int>(midi_in.size());
        for (int e = 0; e < event_count; ++e) {
            const auto& event = midi_in[static_cast<std::size_t>(e)];
            const int offset = std::clamp(event.sample_offset, cursor, block);
            render_segment(cursor, offset - cursor, spatial);
            cursor = offset;
            if (event.is_note_on() && event.velocity() > 0) {
                const auto note = event.note();
                keys_down_[event.channel()].set(note & 0x7f);
                const auto preparation = note < note_preparations_.size()
                    ? note_preparations_[note].load(std::memory_order_relaxed) : 0;
                const auto note_type = preparation != 0
                    ? static_cast<PrepType>((preparation >> 32) - 1) : type;
                const auto note_position = preparation != 0
                    ? std::bit_cast<float>(static_cast<std::uint32_t>(preparation)) : position;
                const float velocity = static_cast<float>(event.velocity()) / 127.0f;
                const float excitation = velocity_curve == 0.5f ? velocity :
                    std::pow(velocity, velocity_exponent);
                // Una corda reduces hammer energy and lengthens contact on the next strike.
                const float soft = std::max(soft_pedal, soft_pedal_[event.channel()]);
                trigger(note, event.channel(), excitation * (1.0f - 0.32f * soft), tune, decay,
                        std::max(0.0f, tone - 0.4f * soft), strike_position,
                        note_type, note_position, strength, response);
            } else if (event.is_cc() && event.cc_number() == 64) {
                const auto channel = event.channel();
                sustain_[channel] = event.cc_value() >= 64;
                received_pedal_[channel] = true;
                if (!sustain_[channel]) {
                    for (auto& voice : voices_)
                        if (voice.channel == channel && voice.released) voice.damp();
                    damp_sympathetic(channel);
                }
            } else if (event.is_pitch_bend()) {
                pitch_[event.channel()].bend = (event.message.getPitchWheelValue() - 8192) * (2.0 / 8192.0);
            } else if (event.is_cc() && event.cc_number() == 1) {
                pitch_[event.channel()].mod = event.cc_value() / 127.0;
            } else if (event.is_cc() && event.cc_number() == 67) {
                soft_pedal_[event.channel()] = event.cc_value() / 127.0f;
            } else if (event.is_note_off() || event.is_note_on()) {
                const auto channel = event.channel();
                keys_down_[channel].reset(event.note() & 0x7f);
                if (!sustain_[channel]) damp_sympathetic(channel);
                for (auto& voice : voices_) {
                    if (voice.note != event.note() || voice.channel != channel) continue;
                    voice.released = true;
                    if ((keyboard_dampers_ || received_pedal_[channel]) && !sustain_[channel])
                        voice.damp();
                }
            }
        }
        render_segment(cursor, block - cursor, spatial);

        auto left = output.channel(0);
        auto right = output.channel(stereo ? 1 : 0);
        const float distance = state().get_value(kPrepMicDistance) - 0.3f;
        const float distance_target = distance / 2.25f;
        const float lid_target = state().get_value(kPrepLid) / 100.0f - 0.8f;
        if (!lid_initialized_) {
            lid_ = lid_target;
            lid_initialized_ = true;
        }
        const float filter = 1.0f - static_cast<float>(std::exp(
            -6.283185307179586 * 18000.0 / (std::max(sample_rate_, 1.0) * (1.0 + 1.5 * distance))));
        for (int i = 0; i < block; ++i) {
            width_ = approach(width_, width_target);
            distance_mix_ = approach(distance_mix_, distance_target);
            float center = mix_[static_cast<std::size_t>(i)];
            float side = spatial ? side_mix_[static_cast<std::size_t>(i)] : 0.0f;
            center_filtered_ += filter * (center - center_filtered_);
            side_filtered_ += filter * (side - side_filtered_);
            if (distance_mix_ > 0.0f) {
                const float attenuation = 1.0f / (1.0f + 2.925f * distance_mix_);
                center = std::lerp(center, center_filtered_, distance_mix_) * attenuation;
                side = std::lerp(side, side_filtered_, distance_mix_) * attenuation;
            }
            // The lid changes upper-band radiation before the room response.
            lid_ = approach(lid_, lid_target);
            lid_center_ += lid_filter_ * (center - lid_center_);
            lid_side_ += lid_filter_ * (side - lid_side_);
            if (lid_ != 0.0f) {
                center += lid_ * (center - lid_center_);
                side += lid_ * (side - lid_side_);
            }
            const float level_center = center * level * kOutputTrim;
            const float level_side = side * width_ * level * kOutputTrim;
            left[static_cast<std::size_t>(i)] = level_center - level_side;
            if (stereo) right[static_cast<std::size_t>(i)] = level_center + level_side;
        }
        const float room_target = state().get_value(kPrepRoom) / 100.0f;
        if (room_target > 0.0f || room_mix_ > 0.0f) {
            if (room_mix_ == 0.0f) room_.snap_parameters();
            room_.process_block(left.data(), right.data(), wet_left_.data(), wet_right_.data(), block);
            for (int i = 0; i < block; ++i) {
                room_mix_ = approach(room_mix_, room_target);
                if (stereo) {
                    left[i] += room_mix_ * wet_left_[i];
                    right[i] += room_mix_ * wet_right_[i];
                } else {
                    left[i] += room_mix_ * 0.5f * (wet_left_[i] + wet_right_[i]);
                }
            }
            if (room_mix_ == 0.0f) room_.reset();
        }
        for (int i = block; i < n_samples; ++i) {
            left[static_cast<std::size_t>(i)] = 0.0f;
            if (stereo) right[static_cast<std::size_t>(i)] = 0.0f;
        }
    }

    /// @internal Test hook.
    int active_voice_count() const {
        int n = 0;
        for (const auto& v : voices_) n += v.ringing() ? 1 : 0;
        return n;
    }

private:
    static constexpr std::array kSympatheticIntervals{12, 19, 24};

    struct Voice {
        PreparedString str;
        PreparedString open;
        PreparedString unison;
        PreparedString duplex;
        std::array<PreparedString, kSympatheticIntervals.size()> sympathetic;
        float open_mix = 0.0f;
        uint64_t age = 0;
        uint8_t note = 0;
        uint8_t channel = 0;
        bool released = false;
        std::uint32_t noise_seed = 0;
        int noise_remaining = 0;
        float noise_gain = 0.0f;
        float noise_low = 0.0f;
        float noise_body = 0.0f;

        bool ringing() const noexcept {
            return str.active() || open.active() || unison.active() || duplex.active() ||
                   std::any_of(sympathetic.begin(), sympathetic.end(),
                               [](const auto& string) { return string.active(); });
        }

        void damp() noexcept {
            str.damp();
            open.damp();
            unison.damp();
        }
    };

    void damp_sympathetic(uint8_t channel) {
        for (auto& voice : voices_) {
            if (voice.channel != channel) continue;
            for (std::size_t i = 0; i < voice.sympathetic.size(); ++i) {
                const int note = voice.note + kSympatheticIntervals[i];
                if (note <= 108 && !keys_down_[channel][note]) voice.sympathetic[i].damp();
            }
        }
    }

    // ── The built-in string: a stiff steel string at E2. ────────────────────
    // f_n = n * f0 * sqrt(1 + B n^2) is the stiff-string dispersion law; the top
    // partials ride progressively sharp of the harmonic series, which a render
    // recovers as B ~ 2e-4. T60 falls with partial number and gain ~ 1/sqrt(n).
    // Mode i carries index n = i + 1, so phi_n(x) = sin(n*pi*x) is analytic.
    static constexpr double kF0 = 82.4069;   // E2
    static constexpr double kB = 2.0e-4;     // inharmonicity coefficient

    static double base_freq(int n, double stiffness) {
        const double dispersion = std::sqrt(1.0 + stiffness * static_cast<double>(n) * n);
        // Stretch the partials while keeping the fundamental at its
        // calibrated pitch. Keep the nominal bank's arithmetic unchanged.
        const double normalization = stiffness == kB ? 1.0 :
            std::sqrt((1.0 + kB) / (1.0 + stiffness));
        return n * kF0 * dispersion * normalization;
    }
    static double base_t60(int n) { return 4.0 * std::pow(static_cast<double>(n), -0.7); }
    static double base_gain(int n) { return 1.0 / std::sqrt(static_cast<double>(n)); }
    static double phi(int n, double x) {
        return std::sin(3.14159265358979323846 * static_cast<double>(n) * x);
    }

    void allocate(double sample_rate, int max_block) {
        sample_rate_ = sample_rate;
        prepared_block_ = std::max(max_block, 1);
        // Longest strike contact the Tone knob can ask for, plus headroom.
        const int max_contact = std::max(contact_samples(0.0f), 1) + 4;
        voices_.resize(kNumVoices);
        for (auto& v : voices_) {
            v.str.prepare(sample_rate, kNumModes, max_contact, prepared_block_);
            v.open.prepare(sample_rate, kNumModes, max_contact, prepared_block_);
            v.unison.prepare(sample_rate, kNumModes, max_contact, prepared_block_);
            v.duplex.prepare(sample_rate, 3, max_contact, prepared_block_);
            for (auto& string : v.sympathetic) string.prepare(sample_rate, 1, max_contact, prepared_block_);
            v.str.reset();
            v.open.reset();
            v.open_mix = 0.0f;
            v.noise_remaining = 0;
        }
        // Two low-pass poles form a short band-limited mechanical thump.
        const double omega = 6.283185307179586 / std::max(sample_rate_, 1.0);
        key_noise_low_ = static_cast<float>(1.0 - std::exp(-omega * 260.0));
        key_noise_high_ = static_cast<float>(1.0 - std::exp(-omega * 3100.0));
        key_noise_samples_ = std::max(1, static_cast<int>(0.014 * sample_rate_));
        next_age_ = 1;
        modes_.assign(kNumModes, signal::ModalMode{});
        strike_w_.assign(kNumModes, 0.0f);
        pickup_w_.assign(kNumModes, 0.0f);
        contact_w_.assign(kNumModes, 0.0f);
        mix_.assign(static_cast<std::size_t>(prepared_block_), 0.0f);
        side_mix_.assign(mix_.size(), 0.0f);
        wet_left_.resize(mix_.size());
        wet_right_.resize(mix_.size());
        voice_mix_.assign(mix_.size(), 0.0f);
        lid_filter_ = 1.0f - static_cast<float>(std::exp(-omega * 1600.0));
        space_smoothing_ = 1.0f - static_cast<float>(std::exp(-1.0 / (0.008 * std::max(sample_rate_, 1.0))));
    }

    float approach(float current, float target) const {
        const float step = (target - current) * space_smoothing_;
        return std::abs(target - current) < 1e-5f ? target : current + step;
    }

    /// Strike contact duration in samples. Tone 1 (bright) is the shortest
    /// contact (~0.15 ms); Tone 0 (dull) the longest (~2.5 ms), which rolls the
    /// high modes off. Duration in seconds so it is sample-rate independent.
    int contact_samples(float tone) const {
        const double ms = 2.5 - 2.35 * static_cast<double>(std::clamp(tone, 0.0f, 1.0f));
        return std::max(1, static_cast<int>(ms * 1.0e-3 * sample_rate_ + 0.5));
    }

    void render_segment(int offset, int count, bool spatial) {
        const auto controlled = [](const auto& wheel) {
            return wheel.bend != 0.0 || wheel.bend_now != 0.0 || wheel.mod != 0.0 || wheel.mod_now != 0.0;
        };
        if (std::none_of(pitch_.begin(), pitch_.end(), controlled)) {
            render_voices(offset, count, spatial);
            wheel_sample_ += count;
            return;
        }

        while (count > 0) {
            const int chunk = std::min(count, 64);
            const double dt = chunk / sample_rate_;
            const double bend_step = -std::expm1(-dt / 0.020);
            const double mod_step = -std::expm1(-dt / 0.050);
            constexpr double cycle = 2.0 * 3.14159265358979323846;
            const double phase = std::sin(cycle * 5.4 * wheel_sample_ / sample_rate_);
            for (auto& wheel : pitch_) {
                if (!controlled(wheel)) continue;
                wheel.bend_now += (wheel.bend - wheel.bend_now) * bend_step;
                wheel.mod_now += (wheel.mod - wheel.mod_now) * mod_step;
                if (std::abs(wheel.bend - wheel.bend_now) < 1e-5) wheel.bend_now = wheel.bend;
                if (std::abs(wheel.mod - wheel.mod_now) < 1e-5) wheel.mod_now = wheel.mod;
                wheel.ratio = std::exp2(wheel.bend_now / 12.0) * (1.0 + 0.009 * wheel.mod_now * phase);
            }
            render_voices(offset, chunk, spatial);
            wheel_sample_ += chunk;
            offset += chunk;
            count -= chunk;
        }
    }

    void render_voices(int offset, int count, bool spatial) {
        if (count <= 0) return;
        float* out = mix_.data() + offset;
        for (auto& voice : voices_) {
            if (!voice.ringing() && voice.noise_remaining == 0) continue;
            float* destination = out;
            if (spatial) {
                destination = voice_mix_.data();
                std::fill_n(destination, count, 0.0f);
            }
            const double ratio = pitch_[voice.channel].ratio;
            voice.str.set_pitch_ratio(ratio);
            voice.open.set_pitch_ratio(ratio);
            voice.unison.set_pitch_ratio(ratio);
            voice.duplex.set_pitch_ratio(ratio);
            for (auto& string : voice.sympathetic) string.set_pitch_ratio(ratio);
            voice.str.render(destination, count, 1.0f - voice.open_mix);
            voice.unison.render(destination, count, 1.0f - voice.open_mix);
            if (voice.open_mix > 0.0f) voice.open.render(destination, count, voice.open_mix);
            voice.duplex.render(destination, count);
            for (auto& string : voice.sympathetic) string.render(destination, count);
            render_key_noise(voice, destination, count);
            if (spatial) {
                // Preserve the centered signal in mono. The side contribution
                // places low and high strings on opposite sides of the piano.
                const float pan = 0.8f * std::clamp((voice.note - 64.5f) / 43.5f, -1.0f, 1.0f);
                for (int i = 0; i < count; ++i) {
                    out[i] += destination[i];
                    side_mix_[static_cast<std::size_t>(offset + i)] += pan * destination[i];
                }
            }
        }
    }

    void render_key_noise(Voice& voice, float* out, int count) const {
        const int samples = std::min(count, voice.noise_remaining);
        for (int i = 0; i < samples; ++i) {
            voice.noise_seed = 1664525u * voice.noise_seed + 1013904223u;
            const float excitation = static_cast<float>(voice.noise_seed >> 16) / 32768.0f - 1.0f;
            voice.noise_low += key_noise_low_ * (excitation - voice.noise_low);
            voice.noise_body += key_noise_high_ * (excitation - voice.noise_body);
            const float age = static_cast<float>(key_noise_samples_ - voice.noise_remaining) / key_noise_samples_;
            const float attack = std::min(1.0f, age * 24.0f);
            const float tail = 1.0f - age;
            out[i] += (voice.noise_body - voice.noise_low) * voice.noise_gain * attack * tail * tail;
            --voice.noise_remaining;
        }
    }

    struct PreparationResponse {
        float mass_ratio;
        float contact_depth;
        float damping_ratio;
        float open_mix;
        double stiffness;
        float key_noise;
        float unison_cents;
        float duplex;
        float sympathetic;
    };

    void trigger(uint8_t note, uint8_t channel, float excitation, float tune, float decay, float tone,
                 float strike_position, PrepType type, float position, float strength,
                 const PreparationResponse& response) {
        const double pitch_ratio =
            std::pow(2.0, (static_cast<int>(note) - static_cast<int>(kRootNote)) / 12.0) *
            static_cast<double>(tune);
        // Decay knob scales every mode's T60 around the authored value.
        const double decay_scale = kDecayMin + (kDecayMax - kDecayMin) *
                                                    static_cast<double>(decay);

        Voice& voice = pick_voice();
        voice.open_mix = type == PrepType::Open || strength == 0.0f ? 0.0f : response.open_mix;
        const int contact = contact_samples(tone);
        const float area = contact > 1 ? 2.0f / static_cast<float>(contact) : 1.0f;
        const float amp = excitation * area;
        voice.open.reset();
        if (voice.open_mix == 1.0f) {
            voice.open_mix = 0.0f;
            type = PrepType::Open;
        }
        voice.unison.reset();
        // The lowest wound courses have one string. Above E2, model a paired
        // course split symmetrically in cents, with the same total strike impulse.
        if (note > kRootNote && response.unison_cents > 0.0f) {
            const double spread = std::exp2(response.unison_cents / 2400.0);
            arm_string(voice.str, pitch_ratio / spread, decay_scale, strike_position, type,
                       position, strength, response, 0.5f * amp, contact);
            arm_string(voice.unison, pitch_ratio * spread, decay_scale, strike_position, type,
                       position, strength, response, 0.5f * amp, contact);
        } else {
            arm_string(voice.str, pitch_ratio, decay_scale, strike_position, type, position, strength,
                       response, amp, contact);
        }
        if (voice.open_mix > 0.0f)
            arm_string(voice.open, pitch_ratio, decay_scale, strike_position, PrepType::Open,
                       position, strength, response, amp, contact);
        // The bridge excites the undamped short segment on treble courses.
        // Approximate that transfer with a short pulse into three weak modes.
        voice.duplex.reset();
        if (note >= 53 && response.duplex > 0.0f) {
            const double fundamental = base_freq(1, response.stiffness) * pitch_ratio;
            std::array<signal::ModalMode, 3> modes{{
                {static_cast<float>(fundamental * 2.027), 0.80f, 0.085f},
                {static_cast<float>(fundamental * 3.047), 0.52f, 0.048f},
                {static_cast<float>(fundamental * 4.072), 0.34f, 0.028f},
            }};
            for (auto& mode : modes)
                if (mode.freq_hz >= 0.49 * sample_rate_) mode.gain = 0.0f;
            voice.duplex.set_modes(modes, {}, {}, {});
            const int pulse = std::min(contact, std::max(1, static_cast<int>(0.0003 * sample_rate_)));
            const float pulse_area = pulse > 1 ? 2.0f / pulse : 1.0f;
            voice.duplex.arm(excitation * response.duplex * pulse_area, pulse, 0.80);
        }
        // A lifted damper lets an upper course ring from a nearby partial
        // of the struck string. Approximate bridge transfer as a weak impulse.
        for (std::size_t i = 0; i < voice.sympathetic.size(); ++i) {
            auto& string = voice.sympathetic[i];
            string.reset();
            const int target = note + kSympatheticIntervals[i];
            if (response.sympathetic == 0.0f || target > 108 ||
                (!sustain_[channel] && !keys_down_[channel][target]))
                continue;
            const double frequency = base_freq(1, response.stiffness) * pitch_ratio *
                                     std::exp2(kSympatheticIntervals[i] / 12.0);
            if (frequency >= 0.49 * sample_rate_) continue;
            const float damping = 2.2f - 0.4f * static_cast<float>(i);
            const float strength = 0.045f / static_cast<float>(i + 1);
            const std::array<signal::ModalMode, 1> mode{{{static_cast<float>(frequency), damping, strength}}};
            string.set_modes(mode, {}, {}, {});
            string.arm(excitation * response.sympathetic, 1, damping);
        }
        voice.noise_seed = 0x9e3779b9u ^ static_cast<std::uint32_t>(note);
        voice.noise_remaining = response.key_noise > 0.0f ? key_noise_samples_ : 0;
        voice.noise_gain = 0.16f * response.key_noise * excitation;
        voice.noise_low = voice.noise_body = 0.0f;
        voice.note = note;
        voice.channel = channel;
        voice.released = false;
        voice.age = next_age_++;
    }

    void arm_string(PreparedString& string, double pitch_ratio, double decay_scale,
                    float strike_position, PrepType type, float position, float strength,
                    const PreparationResponse& response, float amp, int contact) {
        double max_t60 = 0.0;
        for (int i = 0; i < kNumModes; ++i) {
            const int n = i + 1;
            double freq = base_freq(n, response.stiffness) * pitch_ratio;
            double t60 = base_t60(n) * decay_scale;

            if (type == PrepType::Mute) {
                // Add damping in proportion to phi(prep)^2: sigma -> sigma + d.
                // sigma = ln(10^3)/T60 (T60 is the -60 dB time).
                const double p = phi(n, position);
                const double sigma = 6.907755 / std::max(t60, 1.0e-4) +
                                     static_cast<double>(strength) * response.damping_ratio * kDampMax * p * p;
                t60 = 6.907755 / sigma;
            } else if (type == PrepType::Mass) {
                // Point mass lowers the modes with an antinode under it.
                const double p = phi(n, position);
                freq *= 1.0 - static_cast<double>(strength) * response.mass_ratio * kMassMax * p * p;
            } else if (type == PrepType::Buzz && response.mass_ratio != 1.0f) {
                // The nominal bolt is already represented by the calibrated
                // string. Vary the point load relative to that nominal mass.
                const double p = phi(n, position);
                freq *= 1.0 - static_cast<double>(strength) * (response.mass_ratio - 1.0f) * kMassMax * p * p;
            }

            modes_[static_cast<std::size_t>(i)] = {static_cast<float>(freq),
                                                   static_cast<float>(t60),
                                                   static_cast<float>(base_gain(n))};
            strike_w_[static_cast<std::size_t>(i)] = static_cast<float>(phi(n, strike_position));
            pickup_w_[static_cast<std::size_t>(i)] = static_cast<float>(phi(n, kPickupPos));
            // The contact couples through phi at the preparation position (buzz).
            contact_w_[static_cast<std::size_t>(i)] =
                static_cast<float>(phi(n, position));
            max_t60 = std::max(max_t60, t60);
        }

        string.set_modes(modes_, strike_w_, pickup_w_, contact_w_);

        // Buzz: a one-sided contact whose gap drops as Strength rises (the bolt
        // pressed closer to the string). Mute/Mass disable the contact.
        if (type == PrepType::Buzz && response.contact_depth > 0.0f) {
            const double gap = kGapOpen +
                               (kGapClosed - kGapOpen) * static_cast<double>(response.contact_depth);
            string.set_contact(gap, kContactStiffness);
        } else {
            string.set_contact(1.0e30, 0.0);
        }

        string.arm(amp, contact, max_t60);
    }

    Voice& pick_voice() {
        Voice* oldest = &voices_[0];
        for (auto& v : voices_) {
            if (!v.ringing() && v.noise_remaining == 0) return v;
            if (v.age < oldest->age) oldest = &v;
        }
        return *oldest;
    }

    // Contact + preparation calibration (built-in string, displacement peak ~1.9
    // at velocity 1). Gap in the string's displacement units: at full Strength
    // the bolt sits just above rest so the string rattles it every swing; open,
    // it clears any normal strike. Stiffness is well into the rigid regime, so
    // the closed-form solve behaves as a hard barrier.
    static constexpr double kGapOpen = 1.4;
    static constexpr double kGapClosed = 0.05;
    static constexpr double kContactStiffness = 8000.0;
    // Mute: sigma added at a full-strength antinode (Np/s). Mass: max fractional
    // frequency drop at a full-strength antinode.
    static constexpr double kDampMax = 45.0;
    static constexpr double kMassMax = 0.09;
    // Decay knob maps to a T60 scale in [kDecayMin, kDecayMax].
    static constexpr double kDecayMin = 0.35;
    static constexpr double kDecayMax = 1.6;
    // Keeps the summed modal output near unity out of the box.
    static constexpr float kOutputTrim = 0.6f;

    // Zero means inherit the global preparation. The upper word stores
    // type plus one and the lower word stores the exact float position.
    static_assert(std::atomic<std::uint64_t>::is_always_lock_free);
    std::array<std::atomic<std::uint64_t>, 128> note_preparations_{};
    midi::MidiMessageCollector<> editor_midi_;
    struct PitchWheels {
        double bend = 0.0;
        double bend_now = 0.0;
        double mod = 0.0;
        double mod_now = 0.0;
        double ratio = 1.0;
    };
    std::array<PitchWheels, 16> pitch_{};
    std::uint64_t wheel_sample_ = 0;
    std::array<bool, 16> sustain_{};
    std::array<std::bitset<128>, 16> keys_down_{};
    std::array<float, 16> soft_pedal_{};
    std::array<bool, 16> received_pedal_{};
    bool keyboard_dampers_ = false;
    float key_noise_low_ = 0.0f;
    float key_noise_high_ = 0.0f;
    int key_noise_samples_ = 1;
    double process_seconds_ = 0.0;
    std::vector<Voice> voices_;
    std::vector<signal::ModalMode> modes_;   ///< per-note retune scratch
    std::vector<float> strike_w_, pickup_w_, contact_w_;
    std::vector<float> mix_, side_mix_, voice_mix_;
    float center_filtered_ = 0.0f;
    float side_filtered_ = 0.0f;
    float width_ = 0.0f;
    float distance_mix_ = 0.0f;
    signal::ClassicReverbT<> room_;
    std::vector<float> wet_left_, wet_right_;
    float room_mix_ = 0.0f;
    bool lid_initialized_ = false;
    float lid_ = 0.0f;
    float lid_center_ = 0.0f;
    float lid_side_ = 0.0f;
    float lid_filter_ = 0.0f;
    float space_smoothing_ = 0.0f;
    double sample_rate_ = 0.0;
    int prepared_block_ = 512;
    uint64_t next_age_ = 1;
};

#ifdef PHYSMOD_HOSTED_VELLUM
std::unique_ptr<format::Processor> create_prepared_piano();
#else
inline std::unique_ptr<format::Processor> create_prepared_piano() {
    return std::make_unique<PreparedPiano>();
}
#endif


}  // namespace pulp::examples

#ifndef PHYSMOD_VELLUM_SDK
namespace pulp::examples {
inline std::unique_ptr<view::View> PreparedPiano::create_view() {
    return std::make_unique<physical_studio_ui::InstrumentEditor>(state(), "Prepared Piano", std::initializer_list<physical_studio_ui::Control>{
        {kPrepLevel, "Level"}, {kPrepTune, "Tune"}, {kPrepDecay, "Decay"}, {kPrepTone, "Tone"}, {kPrepType, "Preparation"}, {kPrepPosition, "Position"}, {kPrepStrength, "Strength"}
    });
}
}  // namespace pulp::examples
#endif
