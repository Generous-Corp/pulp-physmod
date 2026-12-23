#pragma once
#include "../physical_studio_ui_state.hpp"
#if !defined(PHYSMOD_VELLUM_EDITOR) && !defined(PHYSMOD_VELLUM_SDK)
#include "../physical_studio_view.hpp"
#endif
#include "assets/cello_asset.hpp"

// BowedString -- a polyphonic bowed-string instrument built on Pulp's MSW digital
// waveguide voice. One Processor, a fixed pool of voices,
// all allocated in prepare(). A note-on assigns a free (or stolen) voice, tunes
// it to the note, and starts bowing; note-off lifts the bow and the string
// rings down through the bridge loss. A bow is sustained, so a held note keeps
// speaking -- this is not a struck/one-shot instrument.
//
// Fixed one-in/one-out topology, internal polyphony: a Processor, not a graph.
//
// Uniform control surface (Level/Tune/Decay/Tone) plus the two physically-real
// bow controls (Force, Position). Note-on velocity sets bow speed; CC74 (the
// standard expression "slide") sweeps bow position on the sounding notes, the
// cheap MPE-lite gesture. The continuous, glitch-free retune the waveguide's
// stateless Lagrange fractional delay allows is what makes per-note pitch motion
// (vibrato / bend) clean -- proven directly in the tests.

#include <pulp/signal/physical/bowed_string.hpp>

#include <pulp/signal/classic_reverb.hpp>
#include <pulp/audio/buffer.hpp>
#include <pulp/audio/performance_gesture_adapter.hpp>
#include <pulp/format/processor.hpp>
#include <pulp/midi/buffer.hpp>
#include <pulp/midi/message_collector.hpp>
#include <pulp/runtime/spsc_queue.hpp>
#include <pulp/state/store.hpp>

#include <algorithm>
#include <array>
#include <atomic>
#include <cmath>
#include <cstdint>
#include <memory>
#include <numbers>
#include <vector>

namespace pulp::examples {

inline constexpr std::uint64_t kBowedFingerVariationSeed = 0;

enum BowedStringParams {
    kBowLevel = 0,
    kBowTune = 1,
    kBowDecay = 2,
    kBowTone = 3,
    kBowForce = 4,
    kBowPosition = 5,
    kBowVibrato = 6,
    kBowVibratoRate = 7,
    kBowPortamento = 8,
    kBowExpression = 9,
    kBowSpeed = 10,
    kBowGrip = 11,
    kBowAttack = 12,
    kBowWidth = 13,
    kBowChangeNoise = 14,
    kBowPlayingStyle = 15,
    kBowDistance = 16,
    kBowStereoWidth = 17,
    kBowRoom = 18,
    kBowEarly = 19,
    kBowTail = 20,
    kBowSympathetic = 21,
    kBowStiffness = 22,
    kBowFingerNoise = 23,
    kBowBodySize = 24,
    kBowWood = 25,
    kBowResonance = 26,
    kBowWolf = 27,
};

enum class BowPlayingStyle { arco, pizzicato, tremolo, harmonics };

enum class BowedStringProfile {
    cello, violin, viola, double_bass,
    cello_section, violin_section, viola_section, double_bass_section,
};

struct BowedStringVoicing {
    const char* id;
    const char* name;
    const char* bundle_id;
    float decay;
    float tone;
    float force;
    float position;
    bool section = false;
};

constexpr BowedStringVoicing bowed_string_voicing(BowedStringProfile profile) {
    switch (profile) {
        case BowedStringProfile::violin:
            return {"violin", "Violin", "com.pulp.bowed-string.violin", 49, 68, 20, 19};
        case BowedStringProfile::viola:
            return {"viola", "Viola", "com.pulp.bowed-string.viola", 53, 60, 20, 21};
        case BowedStringProfile::double_bass:
            return {"double-bass", "Double Bass", "com.pulp.bowed-string.double-bass", 61, 46, 23, 27};
        case BowedStringProfile::cello:
            return {"cello", "Cello", "com.pulp.bowed-string", 55, 55, 20, 22};
        case BowedStringProfile::cello_section:
            return {"cello-section", "Cello Section", "com.pulp.bowed-string.cello-section", 80, 55, 20, 22, true};
        case BowedStringProfile::violin_section:
            return {"violin-section", "Violin Section", "com.pulp.bowed-string.violin-section", 80, 68, 20, 19, true};
        case BowedStringProfile::viola_section:
            return {"viola-section", "Viola Section", "com.pulp.bowed-string.viola-section", 80, 60, 20, 21, true};
        case BowedStringProfile::double_bass_section:
            return {"double-bass-section", "Double Bass Section", "com.pulp.bowed-string.double-bass-section", 90, 46, 23, 27, true};
    }
    return bowed_string_voicing(BowedStringProfile::cello);
}

class BowedStringInstrument : public format::Processor {
    static constexpr state::ParamRange kBowSpeedRange{0.07f, 0.57f, 0.31f, 0.001f};
public:
    explicit BowedStringInstrument(BowedStringProfile profile = BowedStringProfile::cello)
        : voicing_(bowed_string_voicing(profile)),
          uses_cello_art_(profile == BowedStringProfile::cello || profile == BowedStringProfile::cello_section),
          requested_profile_(profile), active_profile_(profile),
          ui_state_{.instrument_id = voicing_.id} {}

#if !defined(PHYSMOD_VELLUM_EDITOR) && !defined(PHYSMOD_VELLUM_SDK)
    std::unique_ptr<view::View> create_view() override;
#endif

    BowedStringProfile editor_profile() const {
        return requested_profile_.load(std::memory_order_relaxed);
    }

    std::array<std::uint64_t, 2> editor_sounding_notes() const noexcept {
        return {editor_sounding_notes_[0].load(std::memory_order_relaxed),
                editor_sounding_notes_[1].load(std::memory_order_relaxed)};
    }

    void play_editor_note(int note, float velocity) {
        ui_midi_.push_now(midi::MidiEvent::note_on(0, static_cast<uint8_t>(note),
                                                  static_cast<uint8_t>(velocity * 127.0f)));
    }

    void release_editor_note(int note) {
        ui_midi_.push_now(midi::MidiEvent::note_off(0, static_cast<uint8_t>(note), 0));
    }

    void bend_editor_notes(float position) {
        const auto value = static_cast<uint16_t>(std::round(position * 16383.0f));
        ui_midi_.push_now(midi::MidiEvent::pitch_bend(0, value));
    }

    bool pluck_editor_note(int note, float position) {
        return ui_plucks_.try_push(Pluck{static_cast<uint8_t>(note), position});
    }

    void reset_editor_voices() { switch_requested_.store(true, std::memory_order_release); }

    void set_editor_profile(BowedStringProfile profile) {
        requested_profile_.store(profile, std::memory_order_relaxed);
        reset_editor_voices();
    }

    static constexpr int kNumVoices = 12;
    static constexpr uint8_t kCcSlide = 74;  ///< standard MPE timbre / "slide"

    format::PluginDescriptor descriptor() const override {
        return {
            .name = voicing_.name,
            .manufacturer = "Pulp",
            .bundle_id = voicing_.bundle_id,
            .version = PULP_PHYSMOD_VERSION,
            .category = format::PluginCategory::Instrument,
            .input_buses = {},
            .output_buses = {{"Main Out", 2, false}},
            .accepts_midi = true,
        };
    }

    std::vector<uint8_t> serialize_plugin_state() const override {
        const auto encoded = ui_state_.serialize();
        return std::vector<uint8_t>(encoded.begin(), encoded.end());
    }

    bool deserialize_plugin_state(std::span<const uint8_t> bytes) override {
        if (bytes.empty()) {
            ui_state_ = physical_studio_ui::InstrumentUiState{};
            ui_state_.instrument_id = voicing_.id;
            return true;
        }
        const std::string encoded(reinterpret_cast<const char*>(bytes.data()), bytes.size());
        const auto restored = physical_studio_ui::InstrumentUiState::deserialize(encoded);
        if (!restored || restored->instrument_id != voicing_.id) return false;
        ui_state_ = *restored;
        return true;
    }

    void define_parameters(state::StateStore& store) override {
        // The section cello body needs a broader, darker radiation profile in
        // its low-mid register. Keep the authored defaults for individual
        // strings and the other sections, where the existing balance is tuned.
        const float body_size_default = voicing_.section &&
            voicing_.id == std::string_view{"cello-section"} ? 70.0f : 60.0f;
        const float wood_default = voicing_.section &&
            voicing_.id == std::string_view{"cello-section"} ? 25.0f : 45.0f;
        const float resonance_default = voicing_.section &&
            voicing_.id == std::string_view{"cello-section"} ? 75.0f : 55.0f;
        store.add_parameter({.id = kBowLevel, .name = "Level", .unit = "%",
                             .range = {0.0f, 100.0f, 80.0f, 0.1f}});
        store.add_parameter({.id = kBowTune, .name = "Tune", .unit = "st",
                             .range = {-12.0f, 12.0f, 0.0f, 0.01f}});
        store.add_parameter({.id = kBowDecay, .name = "Decay", .unit = "%",
                             .range = {0.0f, 100.0f, voicing_.decay, 0.1f}});
        store.add_parameter({.id = kBowTone, .name = "Tone", .unit = "%",
                             .range = {0.0f, 100.0f, voicing_.tone, 0.1f}});
        // The two physically-real bow controls.
        store.add_parameter({.id = kBowForce, .name = "Bow Force", .unit = "%",
                             .range = {0.0f, 100.0f, voicing_.force, 0.1f}});
        store.add_parameter({.id = kBowPosition, .name = "Bow Position", .unit = "%",
                             .range = {0.0f, 100.0f, voicing_.position, 0.1f}});
        store.add_parameter({.id = kBowVibrato, .name = "Vibrato", .unit = "%",
                             .range = {0.0f, 100.0f, 0.0f, 0.1f}});
        store.add_parameter({.id = kBowVibratoRate, .name = "Vibrato Speed", .unit = "Hz",
                             .range = {1.8f, 9.0f, 5.4f, 0.01f}});
        store.add_parameter({.id = kBowPortamento, .name = "Portamento", .unit = "ms",
                             .range = {0.0f, 400.0f, 0.0f, 1.0f}});
        store.add_parameter({.id = kBowExpression, .name = "Expression", .unit = "%",
                             .range = {0.0f, 100.0f, 60.0f, 0.1f}});
        store.add_parameter({.id = kBowSpeed, .name = "Bow Speed", .unit = "m/s",
                             .range = kBowSpeedRange});
        store.add_parameter({.id = kBowGrip, .name = "Rosin Grip", .unit = "",
                             .range = {0.0f, 1.0f, 0.8f, 0.001f}});
        store.add_parameter({.id = kBowAttack, .name = "Bow Attack", .unit = "ms",
                             .range = {3.0f, 33.0f, 12.0f, 0.1f}});
        store.add_parameter({.id = kBowWidth, .name = "Bow Width", .unit = "mm",
                             .range = {6.0f, 30.0f, 18.0f, 0.1f}});
        store.add_parameter({.id = kBowChangeNoise, .name = "Bow Change Noise", .unit = "%",
                             .range = {0.0f, 100.0f, 22.0f, 0.1f}});
        store.add_parameter({.id = kBowPlayingStyle, .name = "Playing Style", .unit = "",
                             .range = {0.0f, 3.0f, 0.0f, 1.0f}});
        store.add_parameter({.id = kBowDistance, .name = "Distance", .unit = "m",
                             .range = {0.3f, 6.3f, 2.4f, 0.01f}});
        store.add_parameter({.id = kBowStereoWidth, .name = "Stereo Width", .unit = "%",
                             .range = {0.0f, 100.0f, 60.0f, 0.1f}});
        store.add_parameter({.id = kBowRoom, .name = "Room", .unit = "%",
                             .range = {0.0f, 100.0f, 0.0f, 0.1f}});
        store.add_parameter({.id = kBowEarly, .name = "Early Reflections", .unit = "%",
                             .range = {0.0f, 100.0f, 40.0f, 0.1f}});
        store.add_parameter({.id = kBowTail, .name = "Tail", .unit = "s",
                             .range = {0.3f, 3.9f, 2.1f, 0.01f}});
        store.add_parameter({.id = kBowSympathetic, .name = "Sympathetic Ring", .unit = "%",
                             .range = {0.0f, 100.0f, 0.0f, 0.1f}});
        store.add_parameter({.id = kBowStiffness, .name = "String Stiffness", .unit = "%",
                             .range = {0.0f, 100.0f, 0.0f, 0.1f}});
        store.add_parameter({.id = kBowFingerNoise, .name = "Finger Noise", .unit = "%",
                             .range = {0.0f, 100.0f, 0.0f, 0.1f}});
        store.add_parameter({.id = kBowBodySize, .name = "Body Size", .unit = "%",
                             .range = {0.0f, 100.0f, body_size_default, 0.1f}});
        store.add_parameter({.id = kBowWood, .name = "Wood", .unit = "%",
                             .range = {0.0f, 100.0f, wood_default, 0.1f}});
        store.add_parameter({.id = kBowResonance, .name = "Resonance", .unit = "%",
                             .range = {0.0f, 100.0f, resonance_default, 0.1f}});
        store.add_parameter({.id = kBowWolf, .name = "Wolf Tone", .unit = "%",
                             .range = {0.0f, 100.0f, 10.0f, 0.1f}});
    }

    void prepare(const format::PrepareContext& ctx) override {
        sample_rate_ = ctx.sample_rate;
        reset_pickup();
        expression_smoothing_ = static_cast<float>(-std::expm1(-1.0 / (0.04 * sample_rate_)));
        last_pedal_ = state().get_value(kBowExpression);
        expression_target_ = expression_gain_ = expression_gain(last_pedal_ / 100.0f);
        prepared_block_ = std::max(ctx.max_buffer_size, 1);
        voices_.resize(kNumVoices);
        notes_.assign(kNumVoices, kNoNote);
        host_held_notes_ = {};
        publish_editor_notes();
        ages_.assign(kNumVoices, 0);
        next_age_ = 1;
        process_time_seconds_ = 0.0;
        vibrato_phase_ = 0.0;
        glides_.fill({});
        finger_transients_.fill({});
        for (auto& v : voices_) v.prepare(sample_rate_);
        mix_.assign(static_cast<std::size_t>(prepared_block_), 0.0f);
        for (auto& wet : room_wet_) wet.assign(mix_.size(), 0.0f);
        early_delay_[0] = std::max(1, static_cast<int>(sample_rate_ * 0.012));
        early_delay_[1] = std::max(1, static_cast<int>(sample_rate_ * 0.019));
        early_ring_.assign(static_cast<size_t>(early_delay_[1] + 1), 0.0f);
        room_.prepare(sample_rate_, prepared_block_);
        room_.set_mode(signal::ClassicReverbT<>::Mode::room);
        reset_room();
        for (auto& members : side_voices_) {
            members.resize(kNumVoices);
            for (auto& member : members) member.prepare(sample_rate_);
        }
        for (auto& side : side_mix_) side.assign(mix_.size(), 0.0f);
        for (auto& mix : bass_upper_mix_) mix.assign(mix_.size(), 0.0f);
        bass_upper_state_ = {};
        bass_upper_lowpass_ = {};
        bass_upper_coefficient_ = static_cast<float>(
            -std::expm1(-2.0 * std::numbers::pi * 470.0 / sample_rate_));
        active_profile_ = requested_profile_.load(std::memory_order_relaxed);
        section_ = bowed_string_voicing(active_profile_).section;
        prepare_sympathetic_strings();
        section_radiation_ = {};
        reset_body();
        // Trapezoidal state-variable filter for a violin body mode.
        body_g_ = static_cast<float>(std::tan(std::numbers::pi * 445.0 / sample_rate_));
        body_norm_ = 1.0f / (1.0f + body_g_ * (body_g_ + 0.08f));
        violin_stop_g_ = static_cast<float>(std::tan(std::numbers::pi * 220.0 / sample_rate_));
        violin_stop_norm_ = 1.0f / (1.0f + violin_stop_g_ * (violin_stop_g_ + 0.18f));
        cello_g_ = static_cast<float>(std::tan(std::numbers::pi * 116.0 / sample_rate_));
        cello_norm_ = 1.0f / (1.0f + cello_g_ * (cello_g_ + 0.27f));
        pickup_dc_ = static_cast<float>(-std::expm1(-2.0 * std::numbers::pi * 18.0 / sample_rate_));
        // Fixed body resonances follow the bridge, independent of the string pitch.
        cello_modes_[0].prepare(sample_rate_, 455., 3., 4.);
        cello_modes_[1].prepare(sample_rate_, 670., 4., -2.4);
        cello_modes_[2].prepare(sample_rate_, 1200., 2., -3.);
        cello_modes_[3].prepare(sample_rate_, 2520., 2.2, 3.);
        cello_bridge_g_ = static_cast<float>(std::tan(std::numbers::pi * 1550.0 / sample_rate_));
        cello_bridge_norm_ = 1.0f / (1.0f + cello_bridge_g_ * (cello_bridge_g_ + 0.55f));
        cello_presence_g_ = static_cast<float>(std::tan(std::numbers::pi *
            std::min(3550.0, 0.4 * sample_rate_) / sample_rate_));
        cello_presence_norm_ = 1.0f / (1.0f + cello_presence_g_ * (cello_presence_g_ + 0.55f));
        cello_treble_ = static_cast<float>(-std::expm1(-2.0 * std::numbers::pi * 930.0 / sample_rate_));
        bass_radiation_ = static_cast<float>(
            -std::expm1(-2.0 * std::numbers::pi * 105.0 / sample_rate_));
        constexpr double radiation_cutoff_hz = 1500.0;
        radiation_coefficient_ = static_cast<float>(
            -std::expm1(-2.0 * std::numbers::pi * radiation_cutoff_hz / sample_rate_));
    }

    void process(audio::BufferView<float>& output,
                 const audio::BufferView<const float>&,
                 midi::MidiBuffer& midi_in,
                 midi::MidiBuffer&,
                 const format::ProcessContext& ctx) override {
        const int n_samples = static_cast<int>(output.num_samples());
        if (n_samples <= 0) return;

        const bool instrument_switched = switch_requested_.exchange(false, std::memory_order_acq_rel);
        if (ctx.should_reset_dsp_state() || instrument_switched) {
            active_profile_ = requested_profile_.load(std::memory_order_relaxed);
            section_ = bowed_string_voicing(active_profile_).section;
            prepare_sympathetic_strings();
            pitch_bend_semitones_ = 0.0;
            last_pedal_ = state().get_value(kBowExpression);
            expression_target_ = expression_gain_ = expression_gain(last_pedal_ / 100.0f);
            reset_pickup();
            reset_room();
            section_radiation_ = {};
            reset_body();
            bass_upper_state_ = {};
            bass_upper_lowpass_ = {};
            for (auto& v : voices_) v.reset();
            for (auto& members : side_voices_) for (auto& member : members) member.reset();
            std::fill(notes_.begin(), notes_.end(), kNoNote);
            glides_.fill({});
            finger_transients_.fill({});
            next_age_ = 1;
            std::fill(ages_.begin(), ages_.end(), 0);
            host_held_notes_ = {};
        }

        // The editor already paints its own held notes. Publish only the
        // incoming host notes before merging the editor's MIDI queue.
        for (std::size_t i = 0; i < midi_in.size(); ++i) {
            const auto& event = midi_in[i];
            if (!event.is_note_on() && !event.is_note_off()) continue;
            const auto note = event.note();
            const auto bit = std::uint64_t{1} << (note % 64);
            auto& mask = host_held_notes_[note / 64];
            if (event.is_note_on() && event.velocity() > 0) mask |= bit;
            else mask &= ~bit;
        }
        if (midi_in.size() || ctx.should_reset_dsp_state() || instrument_switched)
            publish_editor_notes();

        ui_midi_.drain_into(midi_in, process_time_seconds_, n_samples,
                            ctx.sample_rate);
        process_time_seconds_ += n_samples / std::max(ctx.sample_rate, 1.0);

        // Control-rate parameter snapshot, applied to every voice this block.
        const float level = state().get_value(kBowLevel) / 100.0f;
        // A host or editor move takes over from the last MIDI pedal event.
        const float pedal = state().get_value(kBowExpression);
        if (pedal != last_pedal_) {
            last_pedal_ = pedal;
            expression_target_ = expression_gain(pedal / 100.0f);
        }
        tune_semitones_ = state().get_value(kBowTune);
        const double decay = state().get_value(kBowDecay) / 100.0;
        current_decay_ = decay;
        const double tone = state().get_value(kBowTone) / 100.0;
        constexpr audio::PerformanceGestureAdapter gesture_adapter;
        auto gesture = gesture_adapter.apply("bow-pressure", state().get_normalized(kBowForce));
        gesture = gesture_adapter.apply("bow-position", state().get_normalized(kBowPosition), gesture);
        gesture = gesture_adapter.apply("bow-speed", state().get_normalized(kBowSpeed), gesture);
        const double speed_scale = kBowSpeedRange.denormalize(gesture.speed) / kBowSpeedRange.default_value;
        const double grip = state().get_value(kBowGrip);
        const double width = state().get_value(kBowWidth);
        const double change = state().get_value(kBowChangeNoise);
        const double stiffness = state().get_value(kBowStiffness) / 100.0;
        finger_noise_ = state().get_value(kBowFingerNoise) / 100.0f;
        playing_style_ = static_cast<BowPlayingStyle>(
            std::clamp(static_cast<int>(std::lround(state().get_value(kBowPlayingStyle))), 0, 3));
        const double attack = state().get_value(kBowAttack);
        const double force = gesture.pressure;
        position_ = gesture.position;
        // At positions with weaker coupling to the fundamental, fade out the
        // body cancellation to keep the played pitch present through the sweep.
        const auto offset = static_cast<float>((position_ - 0.19) / 0.085);
        const float span = std::max(0.0f, 1.0f - offset * offset);
        violin_stop_depth_ = playing_style_ == BowPlayingStyle::pizzicato ? 0.0f : 0.82f * span * span;
        cello_pressure_ = static_cast<float>(force);
        glide_samples_ = static_cast<int>(state().get_value(kBowPortamento) * sample_rate_ / 1000.0);
        const double vibrato_depth = state().get_value(kBowVibrato) / 100.0;
        const double vibrato_rate = state().get_value(kBowVibratoRate);
        vibrato_semitones_ = 0.5 * vibrato_depth * std::sin(vibrato_phase_);
        constexpr double full_cycle = 2.0 * std::numbers::pi;
        vibrato_phase_ = std::fmod(vibrato_phase_ + full_cycle * vibrato_rate *
            n_samples / std::max(ctx.sample_rate, 1.0), full_cycle);
        // Tone% -> bridge damping: up = brighter (less HF loss).
        const double damping = kDampMax - (kDampMax - kDampMin) * tone;
        for (int i = 0; i < kNumVoices; ++i) {
            const double release = voices_[i].is_bowing() ? decay : release_decay(last_note_[i]);
            voices_[i].set_decay(release);
            voices_[i].set_tone(damping);
            voices_[i].set_bow_force(force);
            voices_[i].set_stiffness(stiffness);
            voices_[i].set_contact(width, change);
            voices_[i].set_bow_response(speed_scale, grip, attack);
            if (section_) {
                for (std::size_t side = 0; side < side_voices_.size(); ++side) {
                    auto& member = side_voices_[side][i];
                    member.set_decay(release);
                    member.set_tone(std::clamp(damping + kSectionOffsets[side] * 0.06, 0.0, 1.0));
                    member.set_bow_force(force);
                    member.set_stiffness(stiffness);
                    member.set_contact(width, change);
                    member.set_bow_response(speed_scale, grip, attack);
                }
            }
            if (notes_[i] != kNoNote) apply_voice_pitch_position(i);
        }

        Pluck pluck{};
        while (ui_plucks_.try_pop(pluck)) {
            const int voice = pick_voice();
            notes_[voice] = kNoNote;
            last_note_[voice] = pluck.note;
            harmonic_[voice] = false;
            bowed_register_gain_[voice] = 1.0f;
            ages_[voice] = next_age_++;
            glides_[voice] = {};
            finger_transients_[voice] = {};
            apply_voice_pitch_position(voice);
            voices_[voice].set_bow_position(pluck.position);
            voices_[voice].pluck(0.8);
            if (section_) for (auto& members : side_voices_) {
                members[voice].set_bow_position(pluck.position);
                members[voice].pluck(0.8);
            }
        }

        const int block = std::min(n_samples, static_cast<int>(mix_.size()));
        std::fill(mix_.begin(), mix_.begin() + block, 0.0f);
        if (section_) for (auto& side : side_mix_) std::fill_n(side.begin(), block, 0.0f);

        const bool bass = active_profile_ == BowedStringProfile::double_bass_section;
        if (bass) for (auto& mix : bass_upper_mix_) std::fill_n(mix.begin(), block, 0.0f);

        int cursor = 0;
        const int event_count = static_cast<int>(midi_in.size());
        for (int e = 0; e < event_count; ++e) {
            const auto& ev = midi_in[static_cast<std::size_t>(e)];
            const int offset = std::clamp(ev.sample_offset, cursor, block);
            render_segment(cursor, offset - cursor);
            cursor = offset;
            handle_event(ev);
        }
        render_segment(cursor, block - cursor);

        auto left = output.channel(0);
        const bool stereo = output.num_channels() > 1;
        auto right = output.channel(stereo ? 1 : 0);
        // Apply CC11 at its sample offset in the output gain stage. The
        // waveguide renders ahead of this pass, including note events.
        const float distance = state().get_value(kBowDistance) - 2.4f;
        const float distance_gain = 1.0f / std::max(0.72f, 1.0f + distance * 0.32f);
        const float stereo_width = state().get_value(kBowStereoWidth) / 60.0f;
        int event = 0;
        for (int i = 0; i < block; ++i) {
            while (event < event_count && midi_in[event].sample_offset <= i) {
                const auto& ev = midi_in[event++];
                if (ev.is_cc() && ev.cc_number() == 11)
                    expression_target_ = expression_gain(ev.cc_value() / 127.0f);
            }
            const auto index = static_cast<std::size_t>(i);
            expression_gain_ += (expression_target_ - expression_gain_) * expression_smoothing_;
            const float gain = level * expression_gain_;
            const float center = mix_[index] * gain;
            // The physical loop can produce a useful, high-energy bow attack
            // at extreme force settings. Keep that expressiveness while
            // guaranteeing a host-safe output envelope.
            if (section_) {
                const float l = side_mix_[0][index] * gain;
                const float r = side_mix_[1][index] * gain;
                const float left_sum = 0.5f * center + 0.4f * l + 0.1f * r;
                const float right_sum = 0.5f * center + 0.1f * l + 0.4f * r;
                left[index] = radiate_section(0, stereo ? left_sum : (left_sum + right_sum) * 0.5f);
                if (stereo) {
                    right[index] = radiate_section(1, right_sum);
                    if (bass) {
                        const float crossfeed = 0.17f * (left[index] - right[index]);
                        left[index] -= crossfeed;
                        right[index] += crossfeed;
                    }
                    if (active_profile_ == BowedStringProfile::cello_section) {
                        const float crossfeed = 0.15f * (left[index] - right[index]);
                        left[index] -= crossfeed;
                        right[index] += crossfeed;
                    }
                }
                if (bass) {
                    const float upper_center = bass_upper_mix_[0][index];
                    const float upper_left = bass_upper_mix_[1][index];
                    const float upper_right = bass_upper_mix_[2][index];
                    const float mid = 0.5f * upper_center + 0.25f * (upper_left + upper_right);
                    const float side = 0.15f * (upper_left - upper_right);
                    left[index] = std::clamp(left[index] +
                        radiate_bass_upper(0, gain * (stereo ? mid + side : mid)), -1.0f, 1.0f);
                    if (stereo) right[index] = std::clamp(right[index] +
                        radiate_bass_upper(1, gain * (mid - side)), -1.0f, 1.0f);
                }
            } else {
                const float s = std::tanh(center);
                left[index] = s;
                if (stereo) right[index] = s;
            }
            pickup_gain_ += (distance_gain - pickup_gain_) * expression_smoothing_;
            pickup_width_ += (stereo_width - pickup_width_) * expression_smoothing_;
            const float mid = stereo ? 0.5f * (left[index] + right[index]) : left[index];
            if (stereo && pickup_width_ != 1.0f) {
                float side = 0.5f * (left[index] - right[index]) * pickup_width_;
                if (!section_ && pickup_width_ > 1.0f) {
                    // Give the single string two slightly different pickup positions.
                    side += (pickup_width_ - 1.0f) * (mid - pickup_memory_) * 0.4f;
                }
                left[index] = std::clamp(mid + side, -1.0f, 1.0f);
                right[index] = std::clamp(mid - side, -1.0f, 1.0f);
            }
            pickup_memory_ = mid;
            if (pickup_gain_ != 1.0f) {
                left[index] = std::clamp(left[index] * pickup_gain_, -1.0f, 1.0f);
                if (stereo) right[index] = std::clamp(right[index] * pickup_gain_, -1.0f, 1.0f);
            }
        }
        render_sympathetic_strings(left.data(), right.data(), block, stereo);
        render_body(left.data(), right.data(), block, stereo);
        render_room(left.data(), right.data(), block, stereo);
        for (int i = block; i < n_samples; ++i) {
            left[static_cast<std::size_t>(i)] = 0.0f;
            if (stereo) right[static_cast<std::size_t>(i)] = 0.0f;
        }

        for (auto& v : voices_) v.snap_denormals();
        if (section_) {
            for (auto& members : side_voices_) for (auto& member : members) member.snap_denormals();
            for (auto& channel : section_radiation_)
                for (float& memory : channel)
                    if (std::abs(memory) < 1e-20f) memory = 0.0f;
        }
    }

    /// @internal Test hook: voices currently sounding.
    int active_voice_count() const {
        int n = 0;
        for (const auto& v : voices_) n += v.is_silent() ? 0 : 1;
        return n;
    }

private:
    void publish_editor_notes() noexcept {
        // The editor can tolerate independent snapshots of each half. No
        // other audio-thread state is read by the editor.
        for (std::size_t i = 0; i < host_held_notes_.size(); ++i)
            editor_sounding_notes_[i].store(host_held_notes_[i], std::memory_order_relaxed);
    }

    struct SympatheticString {
        double cosine = 0, sine = 0, drive = 0;
        double x = 0, y = 0;
    };

    void prepare_sympathetic_strings() {
        constexpr std::array<std::array<int, 4>, 4> open_notes{{
            {36, 43, 50, 57}, {55, 62, 69, 76},
            {48, 55, 62, 69}, {28, 33, 38, 43},
        }};
        const auto& notes = open_notes[static_cast<std::size_t>(active_profile_) % open_notes.size()];
        for (std::size_t i = 0; i < notes.size(); ++i) {
            const double frequency = 440.0 * std::exp2((notes[i] - 69.0) / 12.0);
            for (int harmonic = 1; harmonic <= 2; ++harmonic) {
                const double decay = harmonic == 1 ? 2.4 : 1.6;
                const double radius = std::exp(-std::log(1000.0) / (decay * sample_rate_));
                const double angle = 2.0 * std::numbers::pi * harmonic * frequency / sample_rate_;
                const double coupling = harmonic == 1 ? 0.72 : 0.34;
                sympathetic_[i * 2 + harmonic - 1] = {
                    radius * std::cos(angle), radius * std::sin(angle), coupling * (1.0 - radius), 0, 0,
                };
            }
        }
        sympathetic_mix_ = 0.0f;
    }

    void render_sympathetic_strings(float* left, float* right, int block, bool stereo) {
        const float target = state().get_value(kBowSympathetic) / 100.0f;
        if (target == 0 && sympathetic_mix_ == 0) return;
        for (int i = 0; i < block; ++i) {
            const float input = stereo ? 0.5f * (left[i] + right[i]) : left[i];
            double sum = 0;
            for (auto& string : sympathetic_) {
                const double x = string.cosine * string.x - string.sine * string.y;
                string.y = string.sine * string.x + string.cosine * string.y;
                string.x = x + string.drive * input;
                sum += string.y;
            }
            sympathetic_mix_ += (target - sympathetic_mix_) * expression_smoothing_;
            const float ring = sympathetic_mix_ * static_cast<float>(sum);
            left[i] = std::clamp(left[i] + ring, -1.0f, 1.0f);
            if (stereo) right[i] = std::clamp(right[i] + ring, -1.0f, 1.0f);
        }
        for (auto& string : sympathetic_) {
            if (std::abs(string.x) < 1e-20) string.x = 0;
            if (std::abs(string.y) < 1e-20) string.y = 0;
        }
        if (target == 0 && sympathetic_mix_ < 1e-5f) {
            sympathetic_mix_ = 0;
            for (auto& string : sympathetic_) string.x = string.y = 0;
        }
    }

    void reset_room() {
        room_.reset();
        std::fill(early_ring_.begin(), early_ring_.end(), 0.0f);
        early_index_ = 0;
        room_mix_ = 0.0f;
        room_early_ = state().get_value(kBowEarly) / 100.0f;
    }

    void render_room(float* left, float* right, int block, bool stereo) {
        const float target = state().get_value(kBowRoom) / 100.0f;
        if (target == 0 && room_mix_ == 0) return;
        constexpr auto decay = signal::ClassicReverbT<>::Param::decay;
        const float tail = state().get_value(kBowTail);
        if (room_.parameter(decay) != tail) room_.set_parameter(decay, tail);
        if (room_mix_ == 0.0f) room_.snap_parameters();
        const float early = state().get_value(kBowEarly) / 100.0f;
        room_.process_block(left, right, room_wet_[0].data(), room_wet_[1].data(), block);
        const auto length = early_ring_.size();
        for (int i = 0; i < block; ++i) {
            room_mix_ += (target - room_mix_) * expression_smoothing_;
            room_early_ += (early - room_early_) * expression_smoothing_;
            const float echo_l = early_ring_[(early_index_ + length - early_delay_[0]) % length];
            const float echo_r = early_ring_[(early_index_ + length - early_delay_[1]) % length];
            early_ring_[early_index_] = 0.5f * (left[i] + right[i]);
            early_index_ = (early_index_ + 1) % length;
            const float wet_l = room_wet_[0][i] * 0.65f + room_early_ * echo_l * 0.35f;
            const float wet_r = room_wet_[1][i] * 0.65f + room_early_ * echo_r * 0.35f;
            left[i] = std::clamp(left[i] + room_mix_ * (stereo ? wet_l : 0.5f * (wet_l + wet_r)), -1.0f, 1.0f);
            if (stereo) right[i] = std::clamp(right[i] + room_mix_ * wet_r, -1.0f, 1.0f);
        }
        if (target == 0 && room_mix_ < 1e-5f) reset_room();
    }

    void reset_pickup() {
        pickup_memory_ = 0.0f;
        pickup_gain_ = pickup_width_ = 1.0f;
    }

    struct BodyBand {
        float band = 0, low = 0;

        float process(float input, float g, float damping) noexcept {
            const float band_now = (band + g * (input - low)) / (1 + g * (g + damping));
            const float low_now = low + g * band_now;
            band = 2 * band_now - band;
            low = 2 * low_now - low;
            return damping * band_now;
        }
    };

    struct BodyChannel {
        BodyBand resonance, wolf;
        float wood_low = 0;
    };

    void reset_body() noexcept {
        body_channels_ = {};
        body_controls_ = {};
        wolf_phase_ = 0;
        body_initialized_ = false;
    }

    void render_body(float* left, float* right, int count, bool stereo) {
        // Offsets from the authored defaults keep the existing voicings
        // intact. This stage shapes the radiation outside the pitch loop.
        const std::array<float, 4> target{
            (state().get_value(kBowBodySize) - 60.0f) / 100.0f,
            (state().get_value(kBowWood) - 45.0f) / 100.0f,
            (state().get_value(kBowResonance) - 55.0f) / 100.0f,
            (state().get_value(kBowWolf) - 10.0f) / 100.0f,
        };
        constexpr std::array<float, 4> neutral{};
        if (!body_initialized_) {
            body_controls_ = target;
            body_initialized_ = true;
        }
        if (target == neutral && body_controls_ == neutral) return;

        float center = 230;
        switch (active_profile_) {
            case BowedStringProfile::violin:
            case BowedStringProfile::violin_section: center = 440; break;
            case BowedStringProfile::viola:
            case BowedStringProfile::viola_section: center = 330; break;
            case BowedStringProfile::double_bass:
            case BowedStringProfile::double_bass_section: center = 116; break;
            default: break;
        }
        const auto band_g = [&](float hz) {
            return static_cast<float>(std::tan(std::numbers::pi *
                std::min(static_cast<double>(hz) / sample_rate_, 0.4)));
        };
        const float resonance_g = band_g(center * (1.0f - body_controls_[0] * 0.75f));
        const float wolf_g = band_g(center * 0.8f);
        const float wood_coefficient = radiation_coefficient_;

        const auto process = [&](BodyChannel& channel, float input, float beating) {
            const float resonant = channel.resonance.process(input, resonance_g, 0.54f);
            const float wolf = channel.wolf.process(input, wolf_g, 0.18f);
            channel.wood_low += wood_coefficient * (input - channel.wood_low);
            const float edge = input - channel.wood_low;
            return std::clamp(input
                + body_controls_[0] * 0.42f * (channel.wood_low - edge)
                + body_controls_[1] * 0.55f * edge
                + body_controls_[2] * 0.90f * resonant
                + body_controls_[3] * 1.20f * beating * wolf, -1.0f, 1.0f);
        };
        constexpr double cycle = 2.0 * std::numbers::pi;
        const double phase_step = cycle * 6.1 / sample_rate_;
        for (int i = 0; i < count; ++i) {
            for (std::size_t c = 0; c < target.size(); ++c)
                body_controls_[c] += (target[c] - body_controls_[c]) * expression_smoothing_;
            const float beating = static_cast<float>(std::sin(wolf_phase_));
            wolf_phase_ += phase_step;
            if (wolf_phase_ >= cycle) wolf_phase_ -= cycle;
            left[i] = process(body_channels_[0], left[i], beating);
            if (stereo) right[i] = process(body_channels_[1], right[i], beating);
        }
        if (target == neutral && std::all_of(body_controls_.begin(), body_controls_.end(),
                [](float value) { return std::abs(value) < 1e-6f; }))
            reset_body();
        for (auto& channel : body_channels_)
            for (float* state : {&channel.resonance.band, &channel.resonance.low,
                                 &channel.wolf.band, &channel.wolf.low, &channel.wood_low})
                if (std::abs(*state) < 1e-20f) *state = 0;
    }

    float radiate_bass_upper(std::size_t channel, float input) {
        float signal = std::tanh(input);
        for (float& low : bass_upper_state_[channel]) {
            low += bass_upper_coefficient_ * (signal - low);
            if (std::abs(low) < 1e-20f) low = 0.0f;
            signal -= low;
        }
        auto& lowpass = bass_upper_lowpass_[channel];
        for (float& low : lowpass) {
            low += radiation_coefficient_ * (signal - low);
            if (std::abs(low) < 1e-20f) low = 0.0f;
            signal = low;
        }
        return signal;
    }

    float radiate_section(std::size_t channel, float mix) {
        // A broad body rolloff shapes the radiated signal outside the
        // waveguide. It adds no loss or phase shift to the string loop.
        auto& stages = section_radiation_[channel];
        const float pickup = std::tanh(mix);
        if (active_profile_ == BowedStringProfile::double_bass_section) {
            // Remove the pickup's steady bias and roll off upper partials
            // outside the string loop. This leaves tuning and damping intact.
            stages[2] += pickup_dc_ * (pickup - stages[2]);
            const float ac = pickup - stages[2];
            const float coefficient = bass_radiation_ *
                std::clamp(0.8f + 0.17f * expression_gain_, 0.8f, 1.3f);
            stages[0] += coefficient * (ac - stages[0]);
            stages[1] += coefficient * (stages[0] - stages[1]);
            return std::tanh(2.1f * stages[1]);
        }
        const bool violin = active_profile_ == BowedStringProfile::violin_section;
        float ac_pickup = pickup;
        if (violin) {
            // Reject steady bow bias before exciting the bridge radiation.
            stages[4] += pickup_dc_ * (pickup - stages[4]);
            ac_pickup -= stages[4];
        }
        const float coefficient = violin ? radiation_coefficient_ * (1.08f + 0.40f * expression_gain_)
                                         : radiation_coefficient_;
        stages[0] += coefficient * (ac_pickup - stages[0]);
        stages[1] += coefficient * (stages[0] - stages[1]);
        if (violin) {
            // Blend the resonant band continuously as bow energy rises.
            const float band = body_norm_ * (stages[2] + body_g_ * (stages[1] - stages[3]));
            const float low = stages[3] + body_g_ * band;
            stages[2] = 2.0f * band - stages[2];
            stages[3] = 2.0f * low - stages[3];
            const float resonance = 1.3f + 1.8f * expression_gain_;
            const float output = stages[1] + resonance * (0.08f * band - stages[1]) / (1.0f + resonance);
            const float stopped_band = violin_stop_norm_ *
                (stages[5] + violin_stop_g_ * (output - stages[6]));
            const float stopped_low = stages[6] + violin_stop_g_ * stopped_band;
            stages[5] = 2.0f * stopped_band - stages[5];
            stages[6] = 2.0f * stopped_low - stages[6];
            stages[7] += (violin_stop_depth_ - stages[7]) * expression_smoothing_;
            const float radiated = output - (stages[7] * 0.18f) * stopped_band;
            return std::tanh(radiated * (1.45f + 0.55f * expression_gain_));
        }
        if (active_profile_ == BowedStringProfile::cello_section) {
            // Remove pickup bias before exciting the low air mode. The contact
            // point controls how strongly this mode projects relative to the
            // direct string sound. Smooth that balance across host blocks.
            stages[4] += pickup_dc_ * (stages[1] - stages[4]);
            const float dry = stages[1] - stages[4];
            const float band = cello_norm_ * (stages[2] + cello_g_ * (dry - stages[3]));
            const float low = stages[3] + cello_g_ * band;
            stages[2] = 2.0f * band - stages[2];
            stages[3] = 2.0f * low - stages[3];
            stages[5] += cello_treble_ * (dry - stages[5]);
            stages[6] += expression_smoothing_ * (static_cast<float>(position_) - stages[6]);
            // Increased bow force transfers more energy to the upper partials.
            stages[7] += expression_smoothing_ * (cello_pressure_ - stages[7]);
            const float coupling = std::max(0.18f, 0.68f - 0.83f * stages[6]);
            // Moderate pressure adds edge. Near maximum pressure a longer
            // sticking phase damps the higher partials. At wider bow positions
            // the direct path carries more of the radiated sound.
            const float pressure = stages[7];
            const float choke = std::clamp((pressure - 0.70f) / 0.20f, 0.0f, 1.0f);
            const float openness = std::clamp((stages[6] - 0.19f) * 4.0f, 0.0f, 1.0f);
            // Near the midpoint the bow damps the even modes more strongly.
            const float midpoint = std::clamp((stages[6] - 0.69f) * 6.0f, 0.0f, 1.0f);
            const float direct = (0.061f + 0.165f * pressure * pressure + 0.123f * openness)
                * (1.0f - 0.88f * choke) * (1.0f - 0.44f * midpoint);
            const float radiation = direct * dry + coupling * (1.0f + 0.42f * choke + 0.38f * midpoint) * band +
                                    direct * (dry - stages[5]);
            // Dampen the nasal bridge band without rolling off the bow noise above it.
            const float bridge_band = cello_bridge_norm_ *
                (stages[8] + cello_bridge_g_ * (radiation - stages[9]));
            const float bridge_low = stages[9] + cello_bridge_g_ * bridge_band;
            stages[8] = 2.0f * bridge_band - stages[8];
            stages[9] = 2.0f * bridge_low - stages[9];
            const float presence = cello_presence_norm_ *
                (stages[10] + cello_presence_g_ * (radiation - stages[11]));
            const float presence_low = stages[11] + cello_presence_g_ * presence;
            stages[10] = 2.0f * presence - stages[10];
            stages[11] = 2.0f * presence_low - stages[11];
            float output = 1.05f * radiation - 0.30f * bridge_band + 0.19f * presence;
            for (std::size_t i = 0; i < cello_modes_.size(); ++i)
                output = cello_modes_[i].process(output, stages[12 + 2*i], stages[13 + 2*i]);
            return std::tanh(output);
        }
        return active_profile_ == BowedStringProfile::viola_section
            ? 0.40f * stages[1] : stages[1];
    }

    static float expression_gain(float value) {
        // Expand the quiet range and soften the upper end of the pedal.
        // Preserve the authored 60% level and allow silence at heel-down.
        constexpr auto curve = [](float x) {
            const float square = x * x;
            return square * std::sqrt(x) / (1.0f + 1.5f * square * square);
        };
        return curve(value) / curve(0.60f);
    }

    static constexpr uint8_t kNoNote = 255;
    static constexpr double kDampMin = 0.015; // Tone 100% -> bright
    static constexpr double kDampMax = 0.55;  // Tone 0%   -> dark

    void handle_event(const midi::MidiEvent& ev) {
        if (ev.is_note_on() && ev.velocity() > 0) {
            note_on(ev.note(), ev.velocity());
        } else if (ev.is_note_off()) {
            note_off(ev.note());
        } else if (ev.is_cc() && ev.cc_number() == kCcSlide) {
            // MPE-lite: slide sweeps bow position toward the bridge as it rises.
            slide_ = ev.cc_value() / 127.0;
            for (int i = 0; i < kNumVoices; ++i)
                if (notes_[i] != kNoNote) apply_voice_pitch_position(i);
        } else if (ev.is_pitch_bend()) {
            // Treat the MIDI bend range as two semitones, matching the default
            // MPE setup. Applying it to every active voice keeps channel-wide
            // bends continuous while preserving the existing polyphonic path.
            const auto value = static_cast<double>(ev.message.getPitchWheelValue());
            pitch_bend_semitones_ = (value - 8192.0) * (2.0 / 8192.0);
            for (int i = 0; i < kNumVoices; ++i)
                if (notes_[i] != kNoNote) apply_voice_pitch_position(i);
        }
    }

    void note_on(uint8_t note, uint8_t velocity) {
        int source = -1;
        if (glide_samples_ > 0) {
            for (int i = 0; i < kNumVoices; ++i) {
                if (notes_[i] != kNoNote && (source < 0 || ages_[i] > ages_[source])) source = i;
            }
        }
        const int idx = pick_voice();
        const double initial_delta = source < 0 ? 0 : pitched_note(source) - note;
        glides_[idx] = {initial_delta, initial_delta == 0 ? 0 : glide_samples_, glide_samples_};
        notes_[idx] = note;
        harmonic_[idx] = playing_style_ == BowPlayingStyle::harmonics;
        bowed_register_gain_[idx] = 1.0f;
        if (active_profile_ == BowedStringProfile::violin_section) {
            // A broad reduction around E4 matches the quieter middle register
            // without discontinuous gain changes between neighboring notes.
            const double distance = (static_cast<double>(note) - 64.5) / 4.3;
            const double attenuation_db = 5.6 * std::exp(-0.5 * distance * distance);
            bowed_register_gain_[idx] = static_cast<float>(std::pow(10.0, -attenuation_db / 20.0));
        }
        ages_[idx] = next_age_++;
        const float strength = static_cast<float>(velocity) / 127.0f;
        const int contact_samples = std::max(1, static_cast<int>(sample_rate_ * (0.024 + 0.018 * strength)));
        constexpr audio::VoiceVariation finger_variation{kBowedFingerVariationSeed};
        // Give each contact a repeatable nonzero seed without changing the
        // per-sample noise filter or tying the result to callback boundaries.
        const auto finger_seed = static_cast<std::uint32_t>(
            finger_variation.value(idx, ages_[idx]) * 16777215.0f) | 1u;
        finger_transients_[idx] = {
            finger_seed,
            finger_noise_ > 0 ? contact_samples : 0,
            contact_samples, 0, finger_noise_ * (0.025f + 0.07f * strength),
        };
        apply_voice_pitch_position(idx);
        if (playing_style_ == BowPlayingStyle::pizzicato) {
            notes_[idx] = kNoNote;
            glides_[idx] = {};
            voices_[idx].set_decay(current_decay_);
            voices_[idx].pluck(velocity / 127.0);
            if (section_) for (auto& members : side_voices_) {
                members[idx].set_decay(current_decay_);
                members[idx].pluck(velocity / 127.0);
            }
            return;
        }
        const bool tremolo = playing_style_ == BowPlayingStyle::tremolo;
        voices_[idx].set_tremolo(tremolo);
        // Velocity -> bow speed: harder = faster bow = louder, quicker onset.
        const double lower = low_cello_contact(last_note_[idx]);
        const double open_g = lower * std::clamp((last_note_[idx] - 36.0) / 7.0, 0.0, 1.0);
        const double speed = (kMinBowSpeed +
            (kMaxBowSpeed - kMinBowSpeed) * (velocity / 127.0)) * (1.0 - 0.12 * (lower - open_g));
        voices_[idx].set_bow_velocity(speed);
        voices_[idx].set_decay(current_decay_);
        const bool viola_section = active_profile_ == BowedStringProfile::viola_section;
        const bool violin_section = active_profile_ == BowedStringProfile::violin_section;
        if (active_profile_ == BowedStringProfile::cello_section || viola_section || violin_section) {
            const double motion_depth = violin_section ? 0.018 : viola_section ? 0.012 : 0.0;
            // Leave the initial Violin contact to the attack and bow-change controls.
            const double motion_delay = violin_section ? 0.12 : 0.0;
            const double bridge_pickup_mix = violin_section ? 0.38 : 0.0;
            const double bow_motion_range = viola_section ? 0.27 : 0.085;
            const auto stroke = static_cast<std::uint32_t>(ages_[idx]) * 0x9e3779b9u;
            voices_[idx].begin_stroke_motion((stroke ^ 0x6134e521u) | 1u,
                                             motion_depth, motion_delay, bridge_pickup_mix, bow_motion_range);
            side_voices_[0][idx].begin_stroke_motion((stroke ^ 0x85ebca6bu) | 1u,
                                                  motion_depth, motion_delay, bridge_pickup_mix, bow_motion_range);
            side_voices_[1][idx].begin_stroke_motion((stroke ^ 0xc2b2ae35u) | 1u,
                                                  motion_depth, motion_delay, bridge_pickup_mix, bow_motion_range);
        }
        const bool cello_section = active_profile_ == BowedStringProfile::cello_section;
        // Around open G, give the pickup more time to radiate the initial
        // stroke without lengthening the underlying string's attack.
        const double projection_rise = cello_section ? 0.050 - 0.024 * lower + 0.025 * open_g : 0.0;
        const double development = cello_section ? 0.165 - 0.035 * open_g : 0.165;
        // Low strings already project strongly away from the bridge.
        // Retain the contact transient near the bridge across all registers.
        const double low_string = std::clamp((50.0 - last_note_[idx]) / 7.0, 0.0, 1.0);
        const double off_bridge = std::clamp((voices_[idx].bow_position() - 0.13) / 0.08, 0.0, 1.0);
        const double contact_gain = cello_section ? (3.0 + 2.2 * lower) * (1.0 - 0.85 * low_string * off_bridge * (1.0 - lower)) : 0.0;
        voices_[idx].bow_on(projection_rise, contact_gain, development, 0.025 - 0.015 * lower);
        if (section_) for (std::size_t side = 0; side < side_voices_.size(); ++side) {
            auto& member = side_voices_[side][idx];
            member.set_bow_velocity(speed * (1.0 + kSectionOffsets[side] * 0.08));
            member.set_decay(current_decay_);
            member.set_tremolo(tremolo);
            // Different contact times spread the initial bow transient across the section.
            const double stroke = development + open_g * (side == 0 ? -0.055 : 0.12);
            member.bow_on(projection_rise, contact_gain, stroke, 0.025 - 0.015 * lower, side == 0 ? 0.28 * open_g : 0.0);
        }
    }

    // Crossfade the long-string radiation response as the bow moves away
    // from the bridge. Preserve the original near-bridge response.
    double low_cello_contact(double note) const {
        if (active_profile_ != BowedStringProfile::cello_section) return 0.0;
        const double reach = std::clamp((position_ - 0.22) / 0.18, 0.0, 1.0);
        return reach * reach * (3.0 - 2.0 * reach) * std::clamp((45.0 - note) / 2.0, 0.0, 1.0);
    }

    double release_decay(uint8_t note) const {
        if (active_profile_ == BowedStringProfile::cello_section) {
            // Compensate for faster loss on short strings and a softer off-bridge spectrum.
            const double upper = std::clamp((note - 50.0) / 10.0, 0.0, 1.0);
            const double off_bridge = std::clamp((position_ - 0.22) / 0.20, 0.0, 1.0);
            return std::min(1.0, current_decay_ * (0.85 + 0.15 * upper + 0.12 * off_bridge + 0.17 * off_bridge * low_cello_contact(note)));
        }
        if (active_profile_ == BowedStringProfile::viola_section) {
            // The upper register keeps radiating after the bow lifts.
            const double upper_ring = 0.23 * std::clamp((note - 57.0) / 12.0, 0.0, 1.0);
            return std::min(1.0, current_decay_ + upper_ring);
        }
        if (active_profile_ == BowedStringProfile::double_bass_section) {
            // At the middle strings the bridge dissipates energy faster.
            // Higher stopped notes need more ring to carry their release.
            const double distance = (static_cast<double>(note) - 50.0) / 3.0;
            const double middle_loss = 0.17 * std::exp(-0.5 * distance * distance);
            const double upper_ring = 0.095 * std::clamp((note - 54.0) / 10.0, 0.0, 1.0);
            return std::clamp(current_decay_ - middle_loss + upper_ring, 0.0, 1.0);
        }
        return current_decay_;
    }

    void note_off(uint8_t note) {
        for (int i = 0; i < kNumVoices; ++i)
            if (notes_[i] == note) {
                const double decay = release_decay(note);
                voices_[i].set_decay(decay);
                if (section_) for (auto& members : side_voices_) members[i].set_decay(decay);
                voices_[i].bow_off();
                if (section_) for (auto& members : side_voices_) members[i].bow_off();
                notes_[i] = kNoNote;  // free for stealing; it rings down on its own
            }
    }

    double pitched_note(int idx) const {
        const auto& glide = glides_[idx];
        return notes_[idx] + (glide.remaining > 0
            ? glide.delta * glide.remaining / glide.duration : 0.0);
    }

    void apply_voice_pitch_position(int idx) {
        const uint8_t note = notes_[idx] == kNoNote ? last_note_[idx] : notes_[idx];
        last_note_[idx] = note;
        const double f0 = 440.0 *
            std::pow(2.0, ((notes_[idx] == kNoNote ? note : pitched_note(idx)) - 69.0 + tune_semitones_ +
                            pitch_bend_semitones_ + vibrato_semitones_ + (harmonic_[idx] ? 12.0 : 0.0)) / 12.0);
        const bool bass = active_profile_ == BowedStringProfile::double_bass_section;
        const bool viola = active_profile_ == BowedStringProfile::viola_section;
        const double bass_amount = bass ? 0.43 * std::clamp((45.0 - note) / 7.0, 0.0, 1.0) : 0.0;
        // A narrow body resonance supports notes close to the viola's A string.
        const double distance_from_a = (note - 69.0) / 0.85;
        const double viola_amount = viola ? 0.22 * std::exp(-0.5 * distance_from_a * distance_from_a) : 0.0;
        const bool cello = active_profile_ == BowedStringProfile::cello_section;
        const double contact = low_cello_contact(note);
        const double near_amount = 0.30 * std::clamp((45.0 - note) / 9.0, 0.0, 1.0);
        const double cello_amount = cello ? std::lerp(near_amount, 0.44, contact) : 0.0;
        const double body_amount = bass_amount + viola_amount + cello_amount;
        // Blend the direct pickup back in above the lowest cello notes.
        const double direct_reduction = cello ? std::lerp(0.20 * std::clamp((39.0 - note) / 3.0, 0.0, 1.0), 0.55, contact) : 0.68;
        const double body_frequency = cello ? std::lerp(340.0, 230.0, contact) : viola ? 445.0 :
            std::clamp(121.0 + (note - 31.0) * 3, 121.0, 146.0);
        double pickup_tilt = 0.0;
        if (active_profile_ == BowedStringProfile::violin_section) {
            // Interpolate the lower-string body balance into the brighter
            // upper-string radiation, outside the feedback loop.
            const double low = (note - 60.0) / 1.3;
            const double high = (note - 64.0) / 0.60;
            pickup_tilt = 1.10 * std::exp(-0.5 * high * high) -
                          0.65 * std::exp(-0.5 * low * low);
        } else if (viola && notes_[idx] != kNoNote && playing_style_ != BowPlayingStyle::pizzicato) {
            // Shorter strings radiate more upper partials. Shape each voice
            // before the section is mixed so lower notes retain their balance.
            const double upper = std::clamp((note - 64.0) / 6.0, 0.0, 1.0);
            pickup_tilt = 0.85 * upper;
        }
        voices_[idx].set_pickup_tilt(pickup_tilt);
        voices_[idx].set_low_body_mode(body_frequency, body_amount, direct_reduction);
        voices_[idx].set_frequency(f0);
        // Bow position knob and the slide gesture combine; slide biases toward
        // the bridge (brighter). beta in [0.02, 0.5].
        double pos = std::clamp(position_ - 0.35 * slide_, 0.0, 1.0);
        // Keep the bow in the bridge-side playing region on long cello strings.
        // A quarter-length contact suppresses the fourth partial on the low C.
        if (cello && !harmonic_[idx]) {
            const double low = std::clamp((45.0 - note) / 2.0, 0.0, 1.0);
            pos -= low * (0.945 + 0.025 * std::clamp((note - 36.0) / 7.0, 0.0, 1.0)) * std::max(0.0, pos - 0.22);
        }
        double beta = kBetaMin + (kBetaMax - kBetaMin) * pos;
        voices_[idx].set_bow_position(beta);
        // Let the longest strings use a wider bow spread. Taper it back to
        // the usual spacing by the open G and keep near-bridge notes unchanged.
        const double low_c_spread = std::clamp((43.0 - note) / 7.0, 0.0, 1.0) * contact;
        double section_detune = 0.055;
        if (bass && note > 35) {
            // Reduce the beating between bass players near the open D.
            // Bring the usual spread back toward the lower strings.
            const double overlap = std::clamp((note - 35.0) / 2.0, 0.0, 1.0);
            const double coupling = overlap * overlap * (3.0 - 2.0 * overlap);
            const double distance_from_d = (note - 38.0) / 4.0;
            section_detune -= 0.012 * coupling * std::exp(-0.5 * distance_from_d * distance_from_d);
        }
        if (section_) for (std::size_t side = 0; side < side_voices_.size(); ++side) {
            auto& member = side_voices_[side][idx];
            const double offset = kSectionOffsets[side];
            member.set_pickup_tilt(pickup_tilt);
            member.set_low_body_mode(body_frequency, body_amount, direct_reduction);
            member.set_frequency(f0 * std::exp2(offset * section_detune / 12.0));
            const double spacing = 0.012 + 0.020 * low_c_spread;
            member.set_bow_position(std::clamp(beta + offset * spacing, kBetaMin, kBetaMax));
        }
    }

    /// Prefer a free (silent) voice; else steal the oldest.
    int pick_voice() {
        int oldest = 0;
        for (int i = 0; i < kNumVoices; ++i) {
            if (notes_[i] == kNoNote && voice_silent(i)) return i;
            if (ages_[i] < ages_[oldest]) oldest = i;
        }
        return oldest;
    }

    bool voice_silent(int voice) const {
        return voices_[voice].is_silent() && (!section_ ||
            (side_voices_[0][voice].is_silent() && side_voices_[1][voice].is_silent()));
    }

    struct FingerTransient {
        std::uint32_t seed = 0;
        int remaining = 0;
        int length = 1;
        float previous = 0;
        float gain = 0;

        float next_sample() {
            const float t = static_cast<float>(remaining--) / length;
            seed ^= seed << 13;
            seed ^= seed >> 17;
            seed ^= seed << 5;
            const float noise = static_cast<float>(seed >> 8) / 8388608.0f - 1.0f;
            const float contact = noise - previous;
            previous = noise;
            return gain * (4.0f * t * (1.0f - t)) * contact;
        }
    };

    void render_segment(int offset, int count) {
        if (count <= 0) return;
        float* out = mix_.data() + offset;
        for (int voice = 0; voice < kNumVoices; ++voice) {
            auto& v = voices_[voice];
            if (voice_silent(voice)) continue;
            const float register_gain = bowed_register_gain_[voice];
            const bool bass = active_profile_ == BowedStringProfile::double_bass_section;
            const float note = last_note_[voice];
            // Bring back the upper body response over the tenor register.
            const float upper = bass ? std::clamp((note - 47.0f) / 10.0f, 0.0f, 1.0f) *
                0.40f : 0.0f;
            // Spread the upper cello players while keeping the low register centered.
            // Apply equal and opposite gains per voice so chords retain their mono sum.
            const float spread = active_profile_ == BowedStringProfile::cello_section
                ? 0.35f * std::clamp((note - 43.0f) / 14.0f, 0.0f, 1.0f) + 0.19f * static_cast<float>(low_cello_contact(note)) : 0.0f;
            auto& finger = finger_transients_[voice];
            const auto render_span = [&](int begin, int end) {
                for (int sample = begin; sample < end && finger.remaining > 0; ++sample)
                    out[sample] += finger.next_sample();
                if (!v.is_silent()) for (int sample = begin; sample < end; ++sample) {
                    const float pickup = register_gain * static_cast<float>(v.process());
                    out[sample] += pickup;
                    if (upper > 0) bass_upper_mix_[0][offset + sample] += upper * pickup;
                }
                if (section_) for (std::size_t side = 0; side < side_voices_.size(); ++side) {
                    auto& member = side_voices_[side][voice];
                    if (member.is_silent()) continue;
                    float* destination = side_mix_[side].data() + offset;
                    for (int sample = begin; sample < end; ++sample) {
                        const float pickup = register_gain * static_cast<float>(member.process());
                        destination[sample] += pickup;
                        if (spread > 0.0f) {
                            const float difference = spread * pickup;
                            destination[sample] += difference;
                            side_mix_[1 - side][offset + sample] -= difference;
                        }
                        if (upper > 0) bass_upper_mix_[side + 1][offset + sample] += upper * pickup;
                    }
                }
            };
            auto& glide = glides_[voice];
            int sample = 0;
            while (notes_[voice] != kNoNote && glide.remaining > 0 && sample < count) {
                const int span = std::min({32, glide.remaining, count - sample});
                render_span(sample, sample + span);
                sample += span;
                glide.remaining -= span;
                apply_voice_pitch_position(voice);
            }
            render_span(sample, count);
        }
    }

    static constexpr double kBetaMin = 0.02;
    static constexpr double kBetaMax = 0.5;
    static constexpr double kMinBowSpeed = 0.05;
    static constexpr double kMaxBowSpeed = 0.16;
    static constexpr std::array<double, 2> kSectionOffsets{-1.0, 1.0};

    struct Glide {
        double delta = 0.0;
        int remaining = 0;
        int duration = 0;
    };

    std::array<FingerTransient, kNumVoices> finger_transients_{};
    float finger_noise_ = 0;
    std::array<Glide, kNumVoices> glides_{};
    int glide_samples_ = 0;
    std::vector<signal::physical::BowedString> voices_;
    std::array<std::vector<signal::physical::BowedString>, 2> side_voices_;
    std::array<std::uint64_t, 2> host_held_notes_{};
    std::array<std::atomic<std::uint64_t>, 2> editor_sounding_notes_{};
    std::vector<uint8_t> notes_;      ///< current note per voice, or kNoNote
    std::vector<uint64_t> ages_;
    uint8_t last_note_[kNumVoices] = {};  ///< last note a voice held (for retune of a releasing tail)
    std::array<std::vector<float>, 3> bass_upper_mix_;
    std::array<std::array<float, 5>, 2> bass_upper_state_{};
    std::array<std::array<float, 2>, 2> bass_upper_lowpass_{};
    float bass_upper_coefficient_ = 0;
    std::vector<float> mix_;
    std::array<std::vector<float>, 2> side_mix_;
    const BowedStringVoicing voicing_;
    const bool uses_cello_art_;
    std::atomic<BowedStringProfile> requested_profile_;
    BowedStringProfile active_profile_;
    std::array<float, kNumVoices> bowed_register_gain_{};
    float body_g_ = 0, body_norm_ = 0;
    float violin_stop_g_ = 0, violin_stop_norm_ = 0, violin_stop_depth_ = 0;
    std::array<BodyChannel, 2> body_channels_{};
    std::array<float, 4> body_controls_{};
    double wolf_phase_ = 0;
    bool body_initialized_ = false;
    std::array<SympatheticString, 8> sympathetic_{};
    float sympathetic_mix_ = 0;
    signal::ClassicReverbT<> room_;
    std::array<std::vector<float>, 2> room_wet_;
    std::vector<float> early_ring_;
    std::array<int, 2> early_delay_{};
    size_t early_index_ = 0;
    float room_mix_ = 0, room_early_ = 0;
    float pickup_gain_ = 1, pickup_width_ = 1, pickup_memory_ = 0;
    BowPlayingStyle playing_style_ = BowPlayingStyle::arco;
    std::array<bool, kNumVoices> harmonic_{};
    double current_decay_ = 0;
    float cello_pressure_ = 0;
    float cello_g_ = 0, cello_norm_ = 0, pickup_dc_ = 0, cello_treble_ = 0;
    float cello_bridge_g_ = 0, cello_bridge_norm_ = 0;
    float cello_presence_g_ = 0, cello_presence_norm_ = 0;
    struct BodyMode {
        float g{}, norm{}, mix{};
        void prepare(double rate, double hz, double q, double gain_db) {
            g = static_cast<float>(std::tan(std::numbers::pi * std::min(hz, 0.4 * rate) / rate));
            norm = 1.0f / (1.0f + g * (g + static_cast<float>(1.0 / q)));
            mix = static_cast<float>((std::pow(10.0, gain_db / 20.0) - 1.0) / q);
        }
        float process(float x, float& s1, float& s2) const noexcept {
            const float band = norm * (s1 + g * (x - s2));
            const float low = s2 + g * band;
            s1 = 2.0f * band - s1;
            s2 = 2.0f * low - s2;
            return x + mix * band;
        }
    };
    std::array<BodyMode, 4> cello_modes_{};
    std::array<std::array<float, 12 + 2 * 4>, 2> section_radiation_{};
    float bass_radiation_ = 0.0f;
    float radiation_coefficient_ = 0.0f;
    bool section_ = false;
    float last_pedal_ = 60.0f;
    float expression_target_ = 1.0f;
    float expression_gain_ = 1.0f;
    float expression_smoothing_ = 0.0f;
    physical_studio_ui::InstrumentUiState ui_state_;
    midi::MidiMessageCollector<> ui_midi_;
    struct Pluck {
        uint8_t note;
        float position;
    };
    runtime::SpscQueue<Pluck, 32> ui_plucks_;
    std::atomic<bool> switch_requested_{false};
    double process_time_seconds_ = 0.0;

    double sample_rate_ = 48000.0;
    double tune_semitones_ = 0.0;
    double pitch_bend_semitones_ = 0.0;
    double vibrato_phase_ = 0.0;
    double vibrato_semitones_ = 0.0;
    double position_ = 0.22;
    double slide_ = 0.0;
    int prepared_block_ = 512;
    uint64_t next_age_ = 1;
};

inline std::unique_ptr<format::Processor> create_bowed_string() {
    return std::make_unique<BowedStringInstrument>();
}


}  // namespace pulp::examples

namespace pulp::examples {
#if !defined(PHYSMOD_VELLUM_EDITOR) && !defined(PHYSMOD_VELLUM_SDK)
inline std::unique_ptr<view::View> BowedStringInstrument::create_view() {
    return std::make_unique<physical_studio_ui::InstrumentEditor>(state(), voicing_.name, std::initializer_list<physical_studio_ui::Control>{
        {kBowLevel, "Level"}, {kBowTune, "Tune"}, {kBowDecay, "Decay"}, {kBowTone, "Tone"}, {kBowForce, "Bow Force"}, {kBowPosition, "Bow Position"}
    }, uses_cello_art_ ? bowed_string_assets::cello_physical_studio_png : nullptr,
       uses_cello_art_ ? bowed_string_assets::cello_physical_studio_png_size : 0,
       [this](int note, float velocity) { play_editor_note(note, velocity); },
       [this](int note) { release_editor_note(note); },
       voicing_.id, ui_state_,
       [this](const physical_studio_ui::InstrumentUiState& state) {
           ui_state_ = state;
       });
}
#endif
}  // namespace pulp::examples
