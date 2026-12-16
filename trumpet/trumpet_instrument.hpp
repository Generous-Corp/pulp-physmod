#pragma once

#include <pulp/format/processor.hpp>
#include <pulp/midi/message_collector.hpp>

#include <algorithm>
#include <array>
#include <atomic>
#include <cmath>
#include <memory>
#include <vector>

struct TrumpetSynth;

extern "C" {
TrumpetSynth* physmod_trumpet_create(std::uint8_t profile, double sample_rate);
void physmod_trumpet_destroy(TrumpetSynth* engine);
void physmod_trumpet_note(TrumpetSynth* engine, std::uint8_t note, std::uint8_t velocity);
void physmod_trumpet_cc(TrumpetSynth* engine, std::uint8_t cc, std::uint8_t value);
void physmod_trumpet_set_control(TrumpetSynth* engine, std::uint8_t cc, float value);
void physmod_trumpet_bend(TrumpetSynth* engine, std::uint16_t value);
void physmod_trumpet_render(TrumpetSynth* engine, float* left, float* right, std::size_t frames);
}

namespace pulp::examples {
enum class TrumpetProfile : std::uint8_t { bb, c, piccolo, flugelhorn_bb, flugelhorn_eb, horn_f, horn_bb, euphonium, tuba_eb, tuba_bass, trombone_alto, trombone_tenor, trombone_tenor_bass, trombone_bass, trombone_double_bass };

struct TrumpetDescriptor { const char* resource; const char* name; const char* bundle_id; int editor_keyboard_note = 60; };
inline constexpr std::array trumpet_descriptors {
    TrumpetDescriptor{"trumpet-studio", "Trumpet", "com.pulp.physmod.trumpet"},
    TrumpetDescriptor{"c-trumpet", "C Trumpet", "com.pulp.physmod.c-trumpet"},
    TrumpetDescriptor{"piccolo-trumpet", "Piccolo Trumpet", "com.pulp.physmod.piccolo-trumpet"},
    TrumpetDescriptor{"bb-flugelhorn", "B-flat Flugelhorn", "com.pulp.physmod.bb-flugelhorn"},
    TrumpetDescriptor{"eb-flugelhorn", "E-flat Flugelhorn", "com.pulp.physmod.eb-flugelhorn"},
    TrumpetDescriptor{"french-horn-f", "French Horn in F", "com.pulp.physmod.french-horn-f", 48},
    TrumpetDescriptor{"french-horn-bb", "French Horn in B-flat", "com.pulp.physmod.french-horn-bb", 48},
    TrumpetDescriptor{"euphonium", "Euphonium", "com.pulp.physmod.euphonium", 48},
    TrumpetDescriptor{"eb-tuba", "E-flat Tuba", "com.pulp.physmod.eb-tuba", 36},
    TrumpetDescriptor{"bass-tuba", "Bass Tuba", "com.pulp.physmod.bass-tuba", 36},
    TrumpetDescriptor{"alto-trombone", "Alto Trombone", "com.pulp.physmod.alto-trombone", 48},
    TrumpetDescriptor{"tenor-trombone", "Tenor Trombone", "com.pulp.physmod.tenor-trombone", 48},
    TrumpetDescriptor{"tenor-bass-trombone", "Tenor-Bass Trombone", "com.pulp.physmod.tenor-bass-trombone", 36},
    TrumpetDescriptor{"bass-trombone", "Bass Trombone", "com.pulp.physmod.bass-trombone", 36},
    TrumpetDescriptor{"double-bass-trombone", "Double Bass Trombone", "com.pulp.physmod.double-bass-trombone", 36},
};

class TrumpetInstrument : public format::Processor {
public:
    explicit TrumpetInstrument(TrumpetProfile profile = TrumpetProfile::bb, bool variants = false)
        : profile_(profile), variants_(variants), requested_profile_(profile), active_profile_(profile) {}

    format::PluginDescriptor descriptor() const override {
        const auto& instrument = trumpet_descriptors[index(profile_)];
        return {.name = instrument.name, .manufacturer = "Pulp", .bundle_id = instrument.bundle_id,
                .version = PULP_PHYSMOD_VERSION, .category = format::PluginCategory::Instrument,
                .input_buses = {}, .output_buses = {{"Main Out", 2, false}}, .accepts_midi = true};
    }

    void define_parameters(state::StateStore& store) override {
        for (const auto& control : controls)
            store.add_parameter({.id = control.cc, .name = control.name,
                                 .range = {0.0f, 1.0f, control.initial, 0.0f}});
    }

    void prepare(const format::PrepareContext& context) override {
        for (std::size_t i = 0; i < engines_.size(); ++i) {
            if (variants_ || index(profile_) == i)
                engines_[i].reset(physmod_trumpet_create(static_cast<std::uint8_t>(i), context.sample_rate));
        }
        active_profile_ = requested_profile_.load(std::memory_order_acquire);
        await_note_ = true;
        right_scratch_.assign(std::max(1, context.max_buffer_size), 0.0f);
        last_values_.fill(-1.0f);
        process_seconds_ = 0.0;
    }

    void release() override { for (auto& engine : engines_) engine.reset(); }

    void enqueue_editor_midi(midi::MidiEvent event) { editor_midi_.push_now(event); }
    void select_editor_profile(TrumpetProfile profile) {
        if (variants_) requested_profile_.store(profile, std::memory_order_release);
    }

    void process(audio::BufferView<float>& output, const audio::BufferView<const float>&,
                 midi::MidiBuffer& events, midi::MidiBuffer&,
                 const format::ProcessContext& context) override {
        const auto frames = output.num_samples();
        if (frames == 0 || output.num_channels() == 0) return;
        auto left = output.channel(0);
        const bool stereo = output.num_channels() >= 2;
        auto right = stereo ? output.channel(1) : std::span<float>(right_scratch_);
        for (std::size_t channel = 0; channel < output.num_channels(); ++channel)
            std::fill_n(output.channel(channel).data(), frames, 0.0f);
        const auto selected = requested_profile_.load(std::memory_order_acquire);
        if (selected != active_profile_) {
            if (auto* previous = engines_[index(active_profile_)].get())
                physmod_trumpet_cc(previous, 123, 0);
            active_profile_ = selected;
            if (auto* next = engines_[index(active_profile_)].get())
                physmod_trumpet_bend(next, 8192);
            last_values_.fill(-1.0f);
            await_note_ = true;
        }
        auto* engine = engines_[index(active_profile_)].get();
        if (!engine || right.size() < frames) return;
        if (!stereo) std::fill_n(right.data(), frames, 0.0f);
        editor_midi_.drain_into(events, process_seconds_, static_cast<int>(frames), context.sample_rate);
        process_seconds_ += frames / std::max(context.sample_rate, 1.0);
        if (context.reset_requested) {
            physmod_trumpet_cc(engine, 123, 0);
            physmod_trumpet_bend(engine, 8192);
            last_values_.fill(-1.0f);
            await_note_ = true;
        }

        for (std::size_t index = 0; index < controls.size(); ++index) {
            const auto cc = controls[index].cc;
            const float value = state().get_normalized(cc);
            if (value != last_values_[index]) {
                physmod_trumpet_set_control(engine, cc, value);
                last_values_[index] = value;
            }
        }

        std::size_t cursor = 0;
        const auto render_to = [&](std::size_t end) {
            if (cursor < end && !await_note_)
                physmod_trumpet_render(engine, left.data()+cursor, right.data()+cursor, end-cursor);
            cursor = end;
        };
        for (std::size_t i = 0; i < events.size(); ++i) {
            const auto& event = events[i];
            render_to(static_cast<std::size_t>(std::clamp(event.sample_offset,
                static_cast<int>(cursor), static_cast<int>(frames))));
            if (event.is_note_on()) {
                if (event.velocity() > 0) await_note_ = false;
                physmod_trumpet_note(engine, event.note(), event.velocity());
            } else if (event.is_note_off())
                physmod_trumpet_note(engine, event.note(), 0);
            else if (event.is_cc())
                physmod_trumpet_cc(engine, event.cc_number() == 2 ? 11 : event.cc_number(), event.cc_value());
            else if (event.is_pitch_bend())
                physmod_trumpet_bend(engine, event.message.getPitchWheelValue());
        }
        render_to(frames);
        if (!stereo)
            for (std::size_t i = 0; i < frames; ++i) left[i] = (left[i] + right[i]) * 0.5f;
    }

private:
    static constexpr std::size_t index(TrumpetProfile profile) { return static_cast<std::size_t>(profile); }
    struct EngineDeleter {
        void operator()(TrumpetSynth* engine) const { physmod_trumpet_destroy(engine); }
    };
    struct Control { std::uint8_t cc; const char* name; float initial; };
    static constexpr std::array controls{
        Control{11,"Breath",0.65f}, Control{1,"Vibrato",0.22f},
        Control{76,"Vibrato Speed",1.0f/3.0f}, Control{22,"Growl",0.12f},
        Control{20,"Flutter",0.0f}, Control{5,"Portamento",0.2f},
        Control{26,"Mute",0.0f}, Control{27,"Breath Noise",0.25f},
        Control{16,"Tongue",0.35f}, Control{14,"Lip Tension",0.6f},
        Control{19,"Bell Flare",0.55f}, Control{31,"Valve Noise",0.2f},
        Control{23,"Half Valve",0.0f}, Control{28,"Mute Depth",0.5f},
        Control{12,"Distance",0.45f}, Control{13,"Bell Direction",0.7f},
        Control{91,"Room",0.4f}, Control{7,"Level",0.7874016f}, Control{88,"Fall / Doit",0.5f},
        Control{29,"Overblow",0.3f}, Control{100,"Bore",0.5f}, Control{90,"Tail",0.55f},
    };

    TrumpetProfile profile_;
    bool variants_;
    std::atomic<TrumpetProfile> requested_profile_;
    TrumpetProfile active_profile_;
    bool await_note_ = true;
    std::array<std::unique_ptr<TrumpetSynth, EngineDeleter>, trumpet_descriptors.size()> engines_;
    std::array<float, controls.size()> last_values_{};
    std::vector<float> right_scratch_;
    midi::MidiMessageCollector<> editor_midi_;
    double process_seconds_ = 0.0;
};

inline std::unique_ptr<format::Processor> create_trumpet() {
    return std::make_unique<TrumpetInstrument>();
}
inline std::unique_ptr<format::Processor> create_c_trumpet() {
    return std::make_unique<TrumpetInstrument>(TrumpetProfile::c);
}
inline std::unique_ptr<format::Processor> create_piccolo_trumpet() {
    return std::make_unique<TrumpetInstrument>(TrumpetProfile::piccolo);
}
inline std::unique_ptr<format::Processor> create_bb_flugelhorn() {
    return std::make_unique<TrumpetInstrument>(TrumpetProfile::flugelhorn_bb);
}
inline std::unique_ptr<format::Processor> create_eb_flugelhorn() {
    return std::make_unique<TrumpetInstrument>(TrumpetProfile::flugelhorn_eb);
}
inline std::unique_ptr<format::Processor> create_horn_f() {
    return std::make_unique<TrumpetInstrument>(TrumpetProfile::horn_f);
}
inline std::unique_ptr<format::Processor> create_horn_bb() {
    return std::make_unique<TrumpetInstrument>(TrumpetProfile::horn_bb);
}
inline std::unique_ptr<format::Processor> create_euphonium() {
    return std::make_unique<TrumpetInstrument>(TrumpetProfile::euphonium);
}
inline std::unique_ptr<format::Processor> create_tuba_eb() {
    return std::make_unique<TrumpetInstrument>(TrumpetProfile::tuba_eb);
}
inline std::unique_ptr<format::Processor> create_tuba_bass() {
    return std::make_unique<TrumpetInstrument>(TrumpetProfile::tuba_bass);
}
inline std::unique_ptr<format::Processor> create_trombone_alto() {
    return std::make_unique<TrumpetInstrument>(TrumpetProfile::trombone_alto);
}
inline std::unique_ptr<format::Processor> create_trombone_tenor() {
    return std::make_unique<TrumpetInstrument>(TrumpetProfile::trombone_tenor);
}
inline std::unique_ptr<format::Processor> create_trombone_tenor_bass() {
    return std::make_unique<TrumpetInstrument>(TrumpetProfile::trombone_tenor_bass);
}
inline std::unique_ptr<format::Processor> create_trombone_bass() {
    return std::make_unique<TrumpetInstrument>(TrumpetProfile::trombone_bass);
}
inline std::unique_ptr<format::Processor> create_trombone_double_bass() {
    return std::make_unique<TrumpetInstrument>(TrumpetProfile::trombone_double_bass);
}


}
