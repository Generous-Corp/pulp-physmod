#pragma once

#include <pulp/format/processor.hpp>
#include <pulp/midi/message_collector.hpp>

#include <algorithm>
#include <array>
#include <atomic>
#include <cstddef>
#include <cstdint>
#include <memory>
#include <span>
#include <vector>

struct WoodwindEngine;

extern "C" {
WoodwindEngine* physmod_woodwind_create(std::uint8_t profile, double sample_rate);
void physmod_woodwind_destroy(WoodwindEngine* engine);
float physmod_woodwind_get(const WoodwindEngine* engine, std::size_t control);
void physmod_woodwind_set(WoodwindEngine* engine, std::size_t control, float value);
void physmod_woodwind_note(WoodwindEngine* engine, std::uint8_t note, std::uint8_t velocity);
void physmod_woodwind_cc(WoodwindEngine* engine, std::uint8_t cc, std::uint8_t value);
void physmod_woodwind_bend(WoodwindEngine* engine, std::uint16_t value);
void physmod_woodwind_reset(WoodwindEngine* engine);
void physmod_woodwind_render(WoodwindEngine* engine, float* left, float* right, std::size_t frames);
}

namespace pulp::examples {

enum class WoodwindProfile : std::uint8_t {
    flute, piccolo, alto_flute, bass_flute, clarinet, bass_clarinet, soprano_sax,
    alto_sax, tenor_sax, baritone_sax, oboe, english_horn, bassoon, contrabassoon,
};

inline constexpr std::array woodwind_resources{
    "flute", "piccolo", "alto_flute", "bass_flute", "bb_clarinet", "bass_clarinet", "soprano_sax",
    "alto_sax", "tenor_sax", "baritone_sax", "oboe", "english_horn", "bassoon", "contrabassoon",
};

struct WoodwindDescriptor { const char* name; const char* id; };
inline constexpr std::array woodwind_descriptors {
    WoodwindDescriptor{"Flute", "com.pulp.physmod.flute"},
    WoodwindDescriptor{"Piccolo", "com.pulp.physmod.piccolo"},
    WoodwindDescriptor{"Alto Flute", "com.pulp.physmod.alto-flute"},
    WoodwindDescriptor{"Bass Flute", "com.pulp.physmod.bass-flute"},
    WoodwindDescriptor{"Clarinet", "com.pulp.physmod.clarinet"},
    WoodwindDescriptor{"Bass Clarinet", "com.pulp.physmod.bass-clarinet"},
    WoodwindDescriptor{"Soprano Sax", "com.pulp.physmod.soprano-sax"},
    WoodwindDescriptor{"Alto Sax", "com.pulp.physmod.alto-sax"},
    WoodwindDescriptor{"Tenor Sax", "com.pulp.physmod.tenor-sax"},
    WoodwindDescriptor{"Baritone Sax", "com.pulp.physmod.baritone-sax"},
    WoodwindDescriptor{"Oboe", "com.pulp.physmod.oboe"},
    WoodwindDescriptor{"English Horn", "com.pulp.physmod.english-horn"},
    WoodwindDescriptor{"Bassoon", "com.pulp.physmod.bassoon"},
    WoodwindDescriptor{"Contrabassoon", "com.pulp.physmod.contrabassoon"},
};

class WoodwindInstrument : public format::Processor {
public:
    explicit WoodwindInstrument(WoodwindProfile profile, bool selectable = false)
        : profile_(static_cast<std::uint8_t>(profile)), selectable_(selectable),
          active_(profile_), requested_(profile_) {}

    format::PluginDescriptor descriptor() const override {
        const auto& info = woodwind_descriptors[profile_];
        return {.name = info.name, .manufacturer = "Pulp", .bundle_id = info.id,
                .version = PULP_PHYSMOD_VERSION, .category = format::PluginCategory::Instrument,
                .input_buses = {}, .output_buses = {{"Main Out", 2, false}}, .accepts_midi = true};
    }

    void define_parameters(state::StateStore& store) override {
        Engine defaults(physmod_woodwind_create(profile_, 48000.0));
        for (std::size_t i = 0; i < controls.size(); ++i) {
            store.add_parameter({.id = controls[i].id, .name = controls[i].name,
                .range = {0.0f, 1.0f, physmod_woodwind_get(defaults.get(), i), 0.0f}});
        }
    }

    void prepare(const format::PrepareContext& context) override {
        for (std::size_t i = 0; i < engines_.size(); ++i) {
            if (selectable_ || i == profile_)
                engines_[i].reset(physmod_woodwind_create(static_cast<std::uint8_t>(i), context.sample_rate));
        }
        active_ = requested_.load(std::memory_order_acquire);
        process_seconds_ = 0;
        right_scratch_.resize(std::max(1, context.max_buffer_size));
        previous_.fill(-1.0f);
        has_note_ = false;
    }

    void release() override { for (auto& engine : engines_) engine.reset(); }

    WoodwindProfile editor_profile() const {
        return static_cast<WoodwindProfile>(requested_.load(std::memory_order_acquire));
    }

    std::vector<std::uint8_t> serialize_plugin_state() const override {
        if (!selectable_) return {};
        return {static_cast<std::uint8_t>(editor_profile())};
    }

    bool deserialize_plugin_state(std::span<const std::uint8_t> state) override {
        if (state.empty()) return true;
        if (!selectable_ || state.size() != 1 || state.front() >= woodwind_descriptors.size()) return false;
        select_profile(static_cast<WoodwindProfile>(state.front()));
        return true;
    }

    WoodwindProfile declared_profile() const { return static_cast<WoodwindProfile>(profile_); }
    bool supports_profile_selection() const { return selectable_; }

    void enqueue_editor_midi(midi::MidiEvent event) { editor_midi_.push_now(event); }
    void select_profile(WoodwindProfile profile) {
        if (selectable_) requested_.store(static_cast<std::uint8_t>(profile), std::memory_order_release);
    }

    void process(audio::BufferView<float>& output, const audio::BufferView<const float>&,
                 midi::MidiBuffer& events, midi::MidiBuffer&,
                 const format::ProcessContext& context) override {
        const auto frames = output.num_samples();
        for (std::size_t channel = 0; channel < output.num_channels(); ++channel)
            std::fill_n(output.channel(channel).data(), frames, 0.0f);
        if (!output.num_channels() || !frames) return;

        auto left = output.channel(0);
        const bool stereo = output.num_channels() >= 2;
        auto right = stereo ? output.channel(1) : std::span<float>(right_scratch_);
        if (right.size() < frames) return;
        if (!stereo) std::fill_n(right.data(), frames, 0.0f);
        const auto selected = requested_.load(std::memory_order_acquire);
        if (selected != active_) {
            if (auto* old = engines_[active_].get()) physmod_woodwind_reset(old);
            active_ = selected;
            previous_.fill(-1.0f);
            has_note_ = false;
        }
        auto* engine = engines_[active_].get();
        if (!engine) return;
        editor_midi_.drain_into(events, process_seconds_, static_cast<int>(frames), context.sample_rate);
        process_seconds_ += frames / std::max(context.sample_rate, 1.0);
        if (context.reset_requested) {
            physmod_woodwind_reset(engine);
            previous_.fill(-1.0f);
            has_note_ = false;
        }

        for (std::size_t i = 0; i < controls.size(); ++i) {
            const float value = state().get_normalized(controls[i].id);
            if (previous_[i] != value) {
                physmod_woodwind_set(engine, i, value);
                previous_[i] = value;
            }
        }
        std::size_t cursor = 0;
        const auto render_to = [&](std::size_t end) {
            if (has_note_ && end > cursor)
                physmod_woodwind_render(engine, left.data() + cursor, right.data() + cursor, end - cursor);
            cursor = end;
        };
        for (std::size_t i = 0; i < events.size(); ++i) {
            const auto& event = events[i];
            render_to(static_cast<std::size_t>(std::clamp(event.sample_offset,
                static_cast<int>(cursor), static_cast<int>(frames))));
            if (event.is_note_on()) {
                has_note_ |= event.velocity() != 0;
                physmod_woodwind_note(engine, event.note(), event.velocity());
            } else if (event.is_note_off()) {
                physmod_woodwind_note(engine, event.note(), 0);
            } else if (event.is_cc()) {
                const auto cc = event.cc_number() == 2 ? 11 : event.cc_number();
                const auto control = std::find_if(controls.begin(), controls.end(),
                    [cc](const auto& entry) { return entry.id == cc; });
                if (control != controls.end()) {
                    physmod_woodwind_set(engine, control - controls.begin(), event.cc_value() / 127.0f);
                } else {
                    physmod_woodwind_cc(engine, cc, event.cc_value());
                }
            } else if (event.is_pitch_bend()) {
                physmod_woodwind_bend(engine, event.message.getPitchWheelValue());
            }
        }
        render_to(frames);
        if (!stereo)
            for (std::size_t i = 0; i < frames; ++i) left[i] = 0.5f * (left[i] + right[i]);
    }

private:
    struct EngineDeleter {
        void operator()(WoodwindEngine* engine) const { physmod_woodwind_destroy(engine); }
    };
    using Engine = std::unique_ptr<WoodwindEngine, EngineDeleter>;
    struct Control { state::ParamID id; const char* name; };
    static constexpr std::array controls{
        Control{11, "Breath"}, Control{18, "Tongue Hardness"}, Control{91, "Room"}, Control{93, "Distance"},
        Control{1, "Vibrato"}, Control{76, "Vibrato Speed"}, Control{22, "Growl"}, Control{20, "Flutter"},
        Control{5, "Portamento"}, Control{27, "Breath Noise"}, Control{19, "Overblow"}, Control{12, "Flutter Rate"},
        Control{71, "Half Hole"}, Control{78, "Key Noise"}, Control{13, "Growl Rate"}, Control{82, "Compression"},
        Control{7, "Output Level"}, Control{94, "Mic Spread"}, Control{92, "Room Size"},
    };
    std::uint8_t profile_;
    bool selectable_;
    std::uint8_t active_;
    std::atomic<std::uint8_t> requested_;
    std::array<Engine, woodwind_descriptors.size()> engines_;
    midi::MidiMessageCollector<> editor_midi_;
    double process_seconds_ = 0;
    std::vector<float> right_scratch_;
    std::array<float, controls.size()> previous_{};
    bool has_note_ = false;
};

#ifdef PHYSMOD_WOODWIND_VELLUM_EDITOR
format::EditorFactory* woodwind_editor_factory();

class WoodwindWithEditor final : public WoodwindInstrument {
public:
    explicit WoodwindWithEditor(WoodwindProfile profile, bool selectable = false)
        : WoodwindInstrument(profile, selectable) {}
    format::EditorFactory* editor_factory() override { return woodwind_editor_factory(); }
};
#endif

template <WoodwindProfile profile>
std::unique_ptr<format::Processor> create_woodwind() {
#ifdef PHYSMOD_WOODWIND_VELLUM_EDITOR
    return std::make_unique<WoodwindWithEditor>(profile);
#else
    return std::make_unique<WoodwindInstrument>(profile);
#endif
}

}
