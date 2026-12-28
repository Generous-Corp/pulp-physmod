#pragma once
#ifndef PHYSMOD_VELLUM_SDK
#include "../physical_studio_view.hpp"
#endif

// ModalInstrument -- one polyphonic, spec-driven modal instrument.
//
// The thesis of the physical-modelling platform made concrete: an instrument
// is a ModalSpec (a data file of modes + excitation + position maps), and this
// one Processor plays any of them. It ships with a tuned-marimba spec built in
// so it makes sound out of the box; load another spec with set_spec().
//
// Polyphony is a fixed pool of ModalVoice, each a modal resonator bank, all
// allocated in prepare(). A note-on picks a free (or stolen) voice, retunes
// the spec's modes to the note's pitch, resolves them at the current
// strike/pickup position, and strikes the voice with an additive contact
// pulse. Nothing is reset on note-on -- a strike adds energy to a body, it
// does not rebuild it -- which is what lets rapid repeats superpose instead of
// machine-gunning, and lets two notes ring on two voices without either
// cutting the other.
//
// A fixed one-in/one-out topology with no runtime routing: a Processor, not a
// graph. The polyphony is internal, which is a Processor concern, not a reason
// to reach for SignalGraph.

#include "modal_voice.hpp"

#include <pulp/audio/buffer.hpp>
#include <pulp/format/processor.hpp>
#include <pulp/midi/buffer.hpp>
#include <pulp/signal/modal_spec.hpp>
#include <pulp/signal/classic_reverb.hpp>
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

enum ModalInstrumentParams {
    kModalStrikePosition = 0,
    kModalPickupPosition = 1,
    kModalLevel = 2,
    kModalHardness = 3,
    kModalDecay = 4,
    kModalMaterial = 5,
    kModalWidth = 6,
    kModalRoom = 7,
    kModalDistance = 8,
    kModalTail = 9,
    kModalTuningRatio = 10,
    kModalBarDamping = 11,
    kModalOvertoneTilt = 12,
    kModalDetune = 13,
    kModalTubeLevel = 14,
    kModalTubeTuning = 15,
    kModalTubeDamping = 16,
    kModalMalletMass = 17,
    kModalContactTime = 18,
    kModalDeadStroke = 19,
    kModalRollSpeed = 20,
    kModalPitchBend = 21,
    kModalModulation = 22,
    kModalLetRing = 23,
};

/// The tuned-marimba default, built in code so the plugin makes sound with no
/// file present. Mirrors examples/modal-specs/marimba-bar-a3.json: A3 = 220 Hz
/// with the arch-tuned bar ratios 1 : 3.9 : 9.2. Use free-free beam shapes
/// as an approximation for position coupling on the undercut bar.
inline signal::ModalSpec default_marimba_spec() {
    signal::ModalSpec spec;
    spec.name = "marimba-bar-a3";
    spec.modes = {
        {220.0f, 1.6f, 1.0f},
        {858.0f, 0.45f, 0.35f},
        {2024.0f, 0.18f, 0.12f},
    };
    // The first three non-rigid roots of cos(b) cosh(b) = 1. Frequencies
    // above remain those of the tuned bar, while these shapes model its nodes.
    constexpr double roots[] = {4.73004074, 7.85320462, 10.99560784};
    constexpr int grid_points = 129;
    spec.strike_map.grid_points = grid_points;
    for (const double root : roots) {
        const double sigma = (std::cosh(root) - std::cos(root)) /
                             (std::sinh(root) - std::sin(root));
        for (int i = 0; i < grid_points; ++i) {
            const double x = root * i / (grid_points - 1);
            const double shape = std::cosh(x) + std::cos(x) -
                                 sigma * (std::sinh(x) + std::sin(x));
            // The free endpoint has amplitude 2 in this normalization.
            spec.strike_map.weights.push_back(static_cast<float>(0.5 * shape));
        }
    }
    spec.pickup_map = spec.strike_map;
    spec.excitation.contact_s = 0.0009;
    spec.excitation.velocity = 1.0;
    spec.tolerances.freq_cents = 5.0;
    spec.tolerances.t60_rel = 0.06;
    spec.tolerances.gain_rel = 0.05;
    spec.tolerances.verify_seconds = 2.0;
    return spec;
}

class ModalInstrument : public format::Processor {
public:
#ifndef PHYSMOD_VELLUM_SDK
    std::unique_ptr<view::View> create_view() override;
#endif

    static constexpr int kNumVoices = 16;

    /// MIDI note whose pitch equals the spec's authored mode frequencies.
    /// A3 = 220 Hz = MIDI 57 for the marimba default; call set_root_note() when
    /// loading a spec authored at a different pitch (the ideal-string example is
    /// A2 = 110 Hz = MIDI 45).
    static constexpr uint8_t kDefaultRootNote = 57;

    ModalInstrument() : spec_(default_marimba_spec()) {}

    format::PluginDescriptor descriptor() const override {
        return {
            .name = "ModalInstrument",
            .manufacturer = "Pulp",
            .bundle_id = "com.pulp.modal-instrument",
            .version = PULP_PHYSMOD_VERSION,
            .category = format::PluginCategory::Instrument,
            .input_buses = {},
            .output_buses = {{"Main Out", 2, false}},
            .accepts_midi = true,
        };
    }

    void define_parameters(state::StateStore& store) override {
        // Strike and pickup position are the physically-real timbre controls:
        // through a spec's shape maps they weight each mode by phi(position), so
        // striking a mode's node kills it and a pickup at a node mutes it. For a
        // spec with no maps they are inert by construction.
        store.add_parameter({.id = kModalStrikePosition,
                             .name = "Strike Position",
                             .unit = "",
                             .range = {0.0f, 1.0f, 0.5f, 0.001f}});
        store.add_parameter({.id = kModalPickupPosition,
                             .name = "Pickup Position",
                             .unit = "",
                             .range = {0.0f, 1.0f, 0.5f, 0.001f}});
        store.add_parameter({.id = kModalLevel,
                             .name = "Level",
                             .unit = "%",
                             .range = {0.0f, 100.0f, 80.0f, 0.1f}});
        store.add_parameter({.id = kModalHardness, .name = "Hardness",
                             .unit = "", .range = {0.0f, 1.0f, 0.68f, 0.001f}});
        store.add_parameter({.id = kModalDecay, .name = "Decay",
                             .unit = "", .range = {0.0f, 1.0f, 0.52f, 0.001f}});
        store.add_parameter({.id = kModalMaterial, .name = "Material",
                             .unit = "", .range = {0.0f, 1.0f, 0.3f, 0.001f}});
        store.add_parameter({.id = kModalWidth, .name = "Width",
                             .unit = "", .range = {0.0f, 1.0f, 0.0f, 0.001f}});
        store.add_parameter({.id = kModalRoom, .name = "Room",
                             .unit = "", .range = {0.0f, 1.0f, 0.0f, 0.001f}});
        store.add_parameter({.id = kModalDistance, .name = "Distance",
                             .unit = "", .range = {0.0f, 1.0f, 0.4f, 0.001f}});
        store.add_parameter({.id = kModalTail, .name = "Tail",
                             .unit = "", .range = {0.0f, 1.0f, 0.5f, 0.001f}});
        store.add_parameter({.id = kModalTuningRatio, .name = "Tuning ratio",
                             .unit = "", .range = {0.0f, 1.0f, 0.5f, 0.001f}});
        store.add_parameter({.id = kModalBarDamping, .name = "Bar damping",
                             .unit = "", .range = {0.0f, 1.0f, 0.3f, 0.001f}});
        store.add_parameter({.id = kModalOvertoneTilt, .name = "Overtone tilt",
                             .unit = "", .range = {0.0f, 1.0f, 0.55f, 0.001f}});
        store.add_parameter({.id = kModalDetune, .name = "Detune",
                             .unit = "", .range = {0.0f, 1.0f, 0.5f, 0.001f}});
        store.add_parameter({.id = kModalTubeLevel, .name = "Tube level",
                             .unit = "", .range = {0.0f, 1.0f, 0.0f, 0.001f}});
        store.add_parameter({.id = kModalTubeTuning, .name = "Tube tuning",
                             .unit = "", .range = {0.0f, 1.0f, 0.5f, 0.001f}});
        store.add_parameter({.id = kModalTubeDamping, .name = "Tube damping",
                             .unit = "", .range = {0.0f, 1.0f, 0.3f, 0.001f}});
        store.add_parameter({.id = kModalMalletMass, .name = "Mallet mass",
                             .unit = "", .range = {0.0f, 1.0f, 0.45f, 0.001f}});
        store.add_parameter({.id = kModalContactTime, .name = "Contact time",
                             .unit = "", .range = {0.0f, 1.0f, 0.3f, 0.001f}});
        store.add_parameter({.id = kModalDeadStroke, .name = "Dead stroke",
                             .unit = "", .range = {0.0f, 1.0f, 0.0f, 0.001f}});
        store.add_parameter({.id = kModalRollSpeed, .name = "Roll speed",
                             .unit = "", .range = {0.0f, 1.0f, 0.0f, 0.001f}});
        store.add_parameter({.id = kModalPitchBend, .name = "Pitch bend",
                             .unit = "", .range = {0.0f, 1.0f, 0.5f, 0.001f}});
        store.add_parameter({.id = kModalModulation, .name = "Modulation",
                             .unit = "", .range = {0.0f, 1.0f, 0.0f, 0.001f}});
        store.add_parameter({.id = kModalLetRing, .name = "Let ring",
                             .unit = "", .range = {0.0f, 1.0f, 0.0f, 0.001f}});
    }

    /// Replace the loaded spec. Loader thread only (re-sizes scratch and, if
    /// already prepared, re-prepares the voice pool for the new mode count).
    void set_spec(signal::ModalSpec spec) {
        spec_ = std::move(spec);
        if (sample_rate_ > 0.0) allocate(sample_rate_, prepared_block_);
    }

    /// Set the MIDI note whose pitch matches the spec's authored frequencies.
    void set_root_note(uint8_t note) { root_note_ = note; }

    const signal::ModalSpec& spec() const noexcept { return spec_; }

    /// Enqueue a one-shot stage strike from the editor thread. Its position
    /// travels with the note rather than changing the host's strike parameter.
    bool strike_editor_bar(int note, float position, bool held = false) {
        if (note < 0 || note > 127 || !std::isfinite(position)) return false;
        const auto strike = StageStrike{static_cast<uint8_t>(note),
                                        std::clamp(position, 0.0f, 1.0f), held};
        if (!held) return stage_strikes_.try_push(strike);
        move_editor_roll(position);
        const bool was_held = roll_held_.exchange(true, std::memory_order_acq_rel);
        if (stage_strikes_.try_push(strike)) return true;
        roll_held_.store(was_held, std::memory_order_release);
        return false;
    }

    void move_editor_roll(float position) {
        if (std::isfinite(position))
            roll_position_.store(std::clamp(position, 0.0f, 1.0f), std::memory_order_relaxed);
    }

    // Release bypasses the strike queue so it cannot be dropped when full.
    void release_editor_bar() { roll_held_.store(false, std::memory_order_release); }

    void prepare(const format::PrepareContext& ctx) override {
        allocate(ctx.sample_rate, ctx.max_buffer_size);
    }

    void process(audio::BufferView<float>& output,
                 const audio::BufferView<const float>&,
                 midi::MidiBuffer& midi_in,
                 midi::MidiBuffer&,
                 const format::ProcessContext& ctx) override {
        const auto n_samples = static_cast<int>(output.num_samples());
        if (n_samples <= 0) return;

        // A timeline discontinuity is the one time the ringing bodies should be
        // cleared: the host jumped elsewhere and the tails belong to a moment no
        // longer playing. A note-on is categorically not this and never resets.
        if (ctx.should_reset_dsp_state()) {
            for (auto& v : voices_) v.reset();
            room_.reset();
            roll_.held = false;
        }

        const float strike_pos = state().get_value(kModalStrikePosition);
        const float pickup_pos = state().get_value(kModalPickupPosition);
        const float level = state().get_value(kModalLevel) / 100.0f;

        const auto hardness = std::clamp(state().get_value(kModalHardness), 0.0f, 1.0f);
        const auto material = std::clamp(state().get_value(kModalMaterial), 0.0f, 1.0f);
        const auto decay = std::clamp(state().get_value(kModalDecay), 0.0f, 1.0f);
        // Harder mallets transfer energy in less time. The factors are unity
        // at the defaults so a custom spec retains its authored contact and decay.
        const float contact_time = state().get_value(kModalContactTime);
        const double contact_scale = std::exp2(4.0 * (static_cast<double>(0.68f) - hardness)) *
            (1.0 + 2.5 * (contact_time - static_cast<double>(0.3f)));
        // A dead stroke leaves the mallet on the bar, shortening its ring
        // and reducing the energy that reaches the air column.
        const double choke = std::exp2(-5.0 * state().get_value(kModalDeadStroke));
        const float let_ring = state().get_value(kModalLetRing);
        const double decay_scale = std::exp2(3.0 * (decay - static_cast<double>(0.52f)) + let_ring) * choke;
        const float impulse_scale = 1.0f + 0.6f * (state().get_value(kModalMalletMass) - 0.45f);
        const int contact = std::max(1, static_cast<int>(std::round(
            spec_.excitation.contact_s * sample_rate_ * contact_scale)));

        const int block = std::min(n_samples, static_cast<int>(mix_.size()));
        std::fill_n(mix_.data(), block, 0.0f);
        const bool stereo = output.num_channels() > 1;
        const float width = stereo ? std::clamp(state().get_value(kModalWidth), 0.0f, 1.0f) : 0;
        const float wet = std::clamp(state().get_value(kModalRoom), 0.0f, 1.0f) * 0.3f;
        const double tail = 0.3 + 3.0 * state().get_value(kModalTail);
        const auto decay_param = signal::ClassicReverbT<>::Param::decay;
        if (tail != room_.parameter(decay_param)) room_.set_parameter(decay_param, tail);
        const float distance = state().get_value(kModalDistance);
        // Normalize around the authored 1.5 m reference. A finite source
        // radius limits gain at the near end of the control.
        const float gain = std::sqrt(1.5f / (0.5f + 2.5f * distance));
        const bool spatial = stereo && (width > 0 || current_width_ > 0);
        if (spatial) std::fill_n(side_.data(), block, 0.0f);

        const ResonatorControls bar{
            std::exp2(0.5 * (state().get_value(kModalTuningRatio) - 0.5f)),
            std::exp2(3.0 * (static_cast<double>(0.3f) - state().get_value(kModalBarDamping))),
            std::exp2(2.0 * (state().get_value(kModalOvertoneTilt) - static_cast<double>(0.55f))),
            std::exp2((state().get_value(kModalDetune) - 0.5f) * 0.05 +
                (state().get_value(kModalPitchBend) - 0.5f) / 3.0),
            0.25f * state().get_value(kModalTubeLevel) * static_cast<float>(std::sqrt(choke)),
            std::exp2((state().get_value(kModalTubeTuning) - 0.5f) / 6.0),
            1.4 * std::exp2(-4.0 * state().get_value(kModalTubeDamping)) * choke,
        };
        const float roll_rate = 24.0f * state().get_value(kModalRollSpeed);
        const int roll_period = roll_rate >= 1.0f
            ? std::max(1, static_cast<int>(std::round(sample_rate_ / roll_rate))) : 0;
        const auto strike_bar = [&](StageStrike strike, uint8_t velocity) {
            trigger(strike.note, velocity, strike.position, pickup_pos, contact, decay_scale, material, impulse_scale, bar);
        };
        StageStrike strike{};
        while (stage_strikes_.try_pop(strike)) {
            strike_bar(strike, 100);
            if (strike.held) {
                roll_ = strike;
                roll_remaining_ = roll_period;
            }
        }
        if (!roll_held_.load(std::memory_order_acquire)) roll_.held = false;

        const auto render_with_roll = [&](int begin, int end) {
            if (!roll_.held || roll_period == 0) {
                roll_remaining_ = 0;
                render_segment(begin, end - begin, spatial);
                return;
            }
            while (begin < end) {
                if (roll_remaining_ == 0) {
                    // Softer repeating strokes keep a roll below the initial accent.
                    roll_.position = roll_position_.load(std::memory_order_relaxed);
                    strike_bar(roll_, 28);
                    roll_remaining_ = roll_period;
                }
                const int count = std::min(end - begin, roll_remaining_);
                render_segment(begin, count, spatial);
                roll_remaining_ -= count;
                begin += count;
            }
        };

        // Sample-accurate synth loop: render every voice up to each event's
        // offset, then act on the event, so a note lands on the sample the host
        // timestamped and a mid-block strike injects its pulse at that offset.
        int cursor = 0;
        const auto event_count = static_cast<int>(midi_in.size());
        for (int e = 0; e < event_count; ++e) {
            const auto& event = midi_in[static_cast<std::size_t>(e)];
            const int offset = std::clamp(event.sample_offset, cursor, block);
            render_with_roll(cursor, offset);
            cursor = offset;
            if (event.is_note_on() && event.velocity() > 0)
                trigger(event.note(), event.velocity(), strike_pos, pickup_pos, contact, decay_scale, material, impulse_scale, bar);
        }
        render_with_roll(cursor, block);

        auto left = output.channel(0);
        auto right = output.channel(stereo ? 1 : 0);
        const auto smooth = [step = static_cast<float>(1.0 / (0.02 * sample_rate_))](float current, float target) {
            return current + std::clamp(target - current, -step, step);
        };
        const float modulation = state().get_value(kModalModulation);
        const bool tremolo = modulation > 0 || current_modulation_ > 0;
        constexpr double cycle = 2.0 * std::numbers::pi;
        const double modulation_step = cycle * 5.0 / sample_rate_;
        for (int i = 0; i < block; ++i) {
            current_width_ = smooth(current_width_, width);
            current_distance_gain_ = smooth(current_distance_gain_, gain);
            float volume = level * current_distance_gain_;
            if (tremolo) {
                current_modulation_ = smooth(current_modulation_, modulation);
                volume *= 1.0f - 0.45f * current_modulation_ *
                    static_cast<float>(0.5 + 0.5 * std::sin(modulation_phase_));
                modulation_phase_ += modulation_step;
                if (modulation_phase_ >= cycle) modulation_phase_ -= cycle;
            }
            const float mid = mix_[i] * volume;
            const float side = spatial ? side_[i] * current_width_ * volume : 0;
            left[i] = mid - side;
            if (stereo) right[i] = mid + side;
        }
        if (wet > 0 || current_wet_ > 0) {
            if (current_wet_ == 0) room_.snap_parameters();
            room_.process_block(left.data(), right.data(), wet_left_.data(), wet_right_.data(), block);
            for (int i = 0; i < block; ++i) {
                current_wet_ = smooth(current_wet_, wet);
                if (stereo) {
                    left[i] += current_wet_ * wet_left_[i];
                    right[i] += current_wet_ * wet_right_[i];
                } else {
                    left[i] += current_wet_ * 0.5f * (wet_left_[i] + wet_right_[i]);
                }
            }
            if (current_wet_ == 0) room_.reset();
        }
        // A block larger than the prepared max is a host-contract violation, but
        // never emit uninitialized samples for the untouched tail if it happens.
        for (int i = block; i < n_samples; ++i) {
            left[static_cast<std::size_t>(i)] = 0.0f;
            if (stereo) right[static_cast<std::size_t>(i)] = 0.0f;
        }
    }

    /// @internal Test hook: number of voices currently ringing.
    int active_voice_count() const {
        int n = 0;
        for (const auto& v : voices_) n += v.active() ? 1 : 0;
        return n;
    }

private:
    void allocate(double sample_rate, int max_block) {
        sample_rate_ = sample_rate;
        prepared_block_ = std::max(max_block, 1);
        const int max_modes = static_cast<int>(spec_.modes.size()) + 1;
        const int max_contact = std::max(1, static_cast<int>(std::ceil(
            spec_.excitation.contact_s * sample_rate * std::exp2(4.0 * 0.68f) * 2.75)));
        voices_.resize(kNumVoices);
        for (auto& v : voices_)
            v.prepare(sample_rate, max_modes, max_contact, prepared_block_);
        resolved_.reserve(static_cast<std::size_t>(max_modes));
        resolved_.assign(spec_.modes.size(), signal::ModalMode{});
        for (auto* buffer : {&mix_, &side_, &voice_mix_, &wet_left_, &wet_right_})
            buffer->assign(static_cast<std::size_t>(prepared_block_), 0.0f);
        room_.prepare(sample_rate, prepared_block_);
        room_.set_mode(signal::ClassicReverbT<>::Mode::room);
        current_width_ = current_wet_ = 0;
        current_distance_gain_ = 1.0f;
        current_modulation_ = 0;
        modulation_phase_ = 0;
        roll_.held = false;
        roll_remaining_ = 0;
    }

    void render_segment(int offset, int count, bool spatial) {
        if (count <= 0) return;
        float* out = mix_.data() + offset;
        for (auto& voice : voices_) {
            if (!voice.active()) continue;
            if (!spatial) {
                voice.render(out, count);
                continue;
            }
            // Pan the low and high ends of the playable bar row left and right.
            // Add an equal amount to opposite sides so folding to mono keeps the dry sound.
            const float pan = 0.55f * std::clamp((voice.note() - 65.5f) / 8.5f, -1.0f, 1.0f);
            std::fill_n(voice_mix_.data(), count, 0.0f);
            voice.render(voice_mix_.data(), count);
            for (int i = 0; i < count; ++i) {
                out[i] += voice_mix_[i];
                side_[offset + i] += pan * voice_mix_[i];
            }
        }
    }

    struct ResonatorControls {
        double overtone_ratio;
        double overtone_decay;
        double overtone_gain;
        double tuning;
        float tube_level;
        double tube_tuning;
        double tube_decay;
    };

    void trigger(uint8_t note, uint8_t velocity, float strike_pos, float pickup_pos,
                 int contact, double decay_scale, float material, float impulse_scale,
                 const ResonatorControls& bar) {
        // Resolve the spec at the current strike/pickup position (bakes the
        // phi(strike) * phi(pickup) mode coupling into each gain), then retune
        // every mode to the note's pitch by the equal-tempered ratio from root.
        signal::resolve_modes(spec_, strike_pos, pickup_pos, resolved_);
        const double ratio =
            std::pow(2.0, (static_cast<int>(note) - static_cast<int>(root_note_)) / 12.0);
        // Use the authored marimba and aluminium vibraphone specs' gain
        // and damping ratios as material endpoints. Leave tuning to the bar
        // geometry and keep the fundamental's initial gain constant.
        constexpr std::array<double, 3> material_decay{5.0 / 1.6, 2.0 / 0.45, 0.9 / 0.18};
        constexpr std::array<double, 3> material_gain{1.0, 0.5 / 0.35, 0.18 / 0.12};
        const double blend = (material - 0.3f) / (1.0 - 0.3f);
        double max_t60 = 0;
        for (std::size_t i = 0; i < resolved_.size(); ++i) {
            auto& mode = resolved_[i];
            const auto band = std::min(i, material_decay.size() - 1);
            mode.freq_hz = static_cast<float>(mode.freq_hz * ratio * bar.tuning *
                (i == 0 ? 1 : bar.overtone_ratio));
            mode.t60_s = static_cast<float>(mode.t60_s * decay_scale * std::pow(material_decay[band], blend) *
                (i == 0 ? 1 : bar.overtone_decay));
            mode.gain *= static_cast<float>(std::pow(material_gain[band], blend) *
                (i == 0 ? 1 : bar.overtone_gain));
            max_t60 = std::max(max_t60, static_cast<double>(mode.t60_s));
        }

        // Approximate the air column as a lightly coupled mode excited by the
        // bar's fundamental. Store it in the same prepared bank as the bar.
        if (bar.tube_level > 0.0f && !resolved_.empty()) {
            const auto& fundamental = resolved_.front();
            resolved_.push_back({
                static_cast<float>(fundamental.freq_hz * bar.tube_tuning),
                static_cast<float>(bar.tube_decay),
                fundamental.gain * bar.tube_level,
            });
            max_t60 = std::max(max_t60, bar.tube_decay);
        }

        ModalVoice& v = pick_voice();
        v.set_modes(resolved_);
        // Normalize the contact pulse to unit area so its DURATION shapes the
        // excitation spectrum (a long contact rolls off the high modes) without
        // also changing loudness: a raised cosine over n samples sums to n/2, so
        // scaling the peak by 2/n makes the injected impulse area equal the
        // velocity-scaled strike force regardless of contact length. This keeps
        // the instrument near unity out of the box instead of clipping.
        const float area_norm = contact > 1 ? 2.0f / static_cast<float>(contact) : 1.0f;
        const float amp = static_cast<float>(spec_.excitation.velocity) *
                          (static_cast<float>(velocity) / 127.0f) * area_norm * impulse_scale;
        v.arm(amp, contact, note, next_age_++, max_t60);
    }

    /// Prefer a free voice; otherwise steal the oldest ringing one. Round-robin
    /// over free voices spreads rapid repeats across the pool so they superpose.
    ModalVoice& pick_voice() {
        ModalVoice* oldest = &voices_[0];
        for (auto& v : voices_) {
            if (!v.active()) return v;
            if (v.age() < oldest->age()) oldest = &v;
        }
        return *oldest;
    }

    struct StageStrike {
        uint8_t note;
        float position;
        bool held;
    };
    runtime::SpscQueue<StageStrike, 32> stage_strikes_;
    std::atomic<bool> roll_held_{false};
    std::atomic<float> roll_position_{0.5f};
    StageStrike roll_{};
    int roll_remaining_ = 0;
    signal::ModalSpec spec_;
    std::vector<ModalVoice> voices_;
    std::vector<signal::ModalMode> resolved_;  ///< pre-sized retune scratch
    std::vector<float> mix_;
    std::vector<float> side_;
    std::vector<float> voice_mix_;
    std::vector<float> wet_left_;
    std::vector<float> wet_right_;
    signal::ClassicReverbT<> room_;
    float current_width_ = 0;
    float current_wet_ = 0;
    float current_distance_gain_ = 1.0f;
    float current_modulation_ = 0;
    double modulation_phase_ = 0;
    double sample_rate_ = 0.0;
    int prepared_block_ = 512;
    uint8_t root_note_ = kDefaultRootNote;
    uint64_t next_age_ = 1;
};

#ifdef PHYSMOD_HOSTED_VELLUM
std::unique_ptr<format::Processor> create_modal_instrument();
#else
inline std::unique_ptr<format::Processor> create_modal_instrument() {
    return std::make_unique<ModalInstrument>();
}
#endif


}  // namespace pulp::examples

#ifndef PHYSMOD_VELLUM_SDK
namespace pulp::examples {
inline std::unique_ptr<view::View> ModalInstrument::create_view() {
    return std::make_unique<physical_studio_ui::InstrumentEditor>(state(), "Modal Instrument", std::initializer_list<physical_studio_ui::Control>{
        {kModalStrikePosition, "Strike Position"}, {kModalPickupPosition, "Pickup Position"}, {kModalLevel, "Level"}
    });
}
}  // namespace pulp::examples
#endif
