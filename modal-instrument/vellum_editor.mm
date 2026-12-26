#import <Cocoa/Cocoa.h>

#include "modal_instrument.hpp"
#include <pulp/format/contract_editor_session.hpp>
#include <pulp/format/standalone.hpp>
#include <vellum/app_host/application_host.hpp>
#include "../ui/fixed_design_editor.hpp"
#include "../ui/verify_preset_strip.hpp"

#include <array>
#include <complex>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <numbers>
#include <stdexcept>
#include <string_view>

@interface ModalStudioResourceAnchor : NSObject
@end
@implementation ModalStudioResourceAnchor
@end

namespace {
using namespace pulp;

template <typename Apply>
void for_each_parameter(Apply&& apply) {
    apply(examples::kModalHardness, @"hardness");
    apply(examples::kModalStrikePosition, @"strikePoint");
    apply(examples::kModalDecay, @"decay");
    apply(examples::kModalMaterial, @"material");
    apply(examples::kModalWidth, @"width");
    apply(examples::kModalRoom, @"room");
    apply(examples::kModalDistance, @"distance");
    apply(examples::kModalTail, @"tail");
    apply(examples::kModalTuningRatio, @"tuningRatio");
    apply(examples::kModalBarDamping, @"barDamping");
    apply(examples::kModalOvertoneTilt, @"overtoneTilt");
    apply(examples::kModalDetune, @"detune");
    apply(examples::kModalTubeLevel, @"tubeLevel");
    apply(examples::kModalTubeTuning, @"tubeTuning");
    apply(examples::kModalTubeDamping, @"tubeDamping");
    apply(examples::kModalMalletMass, @"malletMass");
    apply(examples::kModalContactTime, @"contactTime");
    apply(examples::kModalDeadStroke, @"deadStroke");
    apply(examples::kModalRollSpeed, @"rollSpeed");
    apply(examples::kModalPitchBend, @"bend");
    apply(examples::kModalModulation, @"modulation");
    apply(examples::kModalLetRing, @"letRing");
}


class ModalEditor final : public examples::FixedDesignEditor {
public:
    ModalEditor(examples::ModalInstrument& processor, format::ParamPort& params)
        : processor_(processor), params_(params) {}
    ~ModalEditor() override { detach(); }

    bool supports_parent(format::NativeParentKind kind) const override {
        return kind == format::NativeParentKind::cocoa_view;
    }

    bool attach(const format::NativeParent& parent) override {
        if (!supports_parent(parent.kind) || !parent.handle || view_) return false;
        NSBundle* bundle = [NSBundle bundleForClass:ModalStudioResourceAnchor.class];
        NSString* path = [bundle pathForResource:@"modal-studio" ofType:@"js"];
        if (!path) return false;
        std::string initial_state;
#ifdef PHYSMOD_HOSTED_VELLUM
        NSString* seed = [bundle pathForResource:@"modal-studio.snapshot" ofType:@"json"];
        NSData* bytes = seed ? [NSData dataWithContentsOfFile:seed] : nil;
        if (!bytes) return false;
        NSDictionary* snapshot = [NSJSONSerialization JSONObjectWithData:bytes
            options:NSJSONReadingMutableContainers error:nil];
        NSMutableDictionary* values = snapshot[@"state"][@"model"][@"parameters"];
        if (![values isKindOfClass:NSMutableDictionary.class]) return false;
        for_each_parameter([&](state::ParamID id, NSString* key) {
            const float value = params_.get_normalized(id);
            previous_editor_values_[id] = value;
            values[key] = @(value);
        });
        NSData* state = [NSJSONSerialization dataWithJSONObject:snapshot options:0 error:nil];
        if (!state.length) return false;
        initial_state.assign(static_cast<const char*>(state.bytes), state.length);
#endif
        auto token = std::make_shared<int>(0);
        std::string error;
        auto* next = vellum::app_host::create_application_view(NSMakeRect(0, 0, 1280, 800),
            path.fileSystemRepresentation, initial_state, [this, weak = std::weak_ptr(token)](std::string_view json) {
                if (!weak.expired()) accept_strike(json);
            }, error);
        if (!next) {
            std::cerr << error << '\n';
            return false;
        }
        lifetime_ = std::move(token);
        view_ = next;
        [attach_canvas((__bridge NSView*)parent.handle) addSubview:view_];
        return true;
    }

    void detach() override {
        lifetime_.reset();
        processor_.release_editor_bar();
        [view_ removeFromSuperview];
        view_ = nil;
        detach_canvas();
        serial_ = 0;
    }

    void invalidate() override { detach(); }

    NSView* view() const { return view_; }
    std::uint64_t strike_serial() const { return serial_; }
    int last_note() const { return last_note_; }

private:
    void accept_strike(std::string_view json) {
        auto* data = [NSData dataWithBytes:json.data() length:json.size()];
        NSDictionary* envelope = [NSJSONSerialization JSONObjectWithData:data options:0 error:nil];
        NSDictionary* model = envelope[@"state"][@"model"];
        observe_control_drag(model);
        NSDictionary* values = model[@"parameters"];
        const auto apply = [&](state::ParamID id, NSString* key) {
            NSNumber* value = values[key];
            if (![value isKindOfClass:NSNumber.class]) return;
            const float position = value.floatValue;
            if (!std::isfinite(position) || position < 0 || position > 1) return;
#ifdef PHYSMOD_HOSTED_VELLUM
            // Full snapshots also contain stale values for parameters automated by the host.
            if (previous_editor_values_[id] == position) return;
            previous_editor_values_[id] = position;
#endif
            if (params_.get_normalized(id) != position) set_control(params_, id, position);
        };
        for_each_parameter(apply);
        const bool stage_held = [model[@"pressedBar"] isKindOfClass:NSNumber.class];
        if (!stage_held) processor_.release_editor_bar();
        else {
            NSNumber* contact = model[@"rollContact"];
            if ([contact isKindOfClass:NSNumber.class]) processor_.move_editor_roll(contact.floatValue);
        }
        id value = model[@"strike"];
        if (![value isKindOfClass:NSDictionary.class]) return;
        NSDictionary* strike = value;
        NSNumber* serial = strike[@"serial"];
        NSNumber* note = strike[@"note"];
        NSNumber* position = strike[@"position"];
        if (![serial isKindOfClass:NSNumber.class] || ![note isKindOfClass:NSNumber.class] ||
            ![position isKindOfClass:NSNumber.class] || serial.unsignedLongLongValue <= serial_)
            return;
        serial_ = serial.unsignedLongLongValue;
        const bool hold = stage_held && [strike[@"fromStage"] boolValue];
        if (processor_.strike_editor_bar(note.intValue, position.floatValue, hold))
            last_note_ = note.intValue;
    }

    examples::ModalInstrument& processor_;
    format::ParamPort& params_;
#ifdef PHYSMOD_HOSTED_VELLUM
    std::array<float, examples::kModalLetRing + 1> previous_editor_values_{};
#endif
    NSView* view_ = nil;
    std::shared_ptr<int> lifetime_;
    std::uint64_t serial_ = 0;
    int last_note_ = -1;
};

class ModalEditorFactory final : public format::EditorFactory {
public:
    bool supports(format::EditorRole role) const override { return role == format::EditorRole::editor; }
    std::unique_ptr<format::Editor> create(format::Processor& processor, format::EditorContext& context,
                                         format::EditorRole role) override {
        if (!supports(role)) return nullptr;
        return std::make_unique<ModalEditor>(static_cast<examples::ModalInstrument&>(processor), context.params());
    }
};

class VellumModal final : public examples::ModalInstrument {
public:
    format::EditorFactory* editor_factory() override { return pulp::examples::modal_editor_factory(); }
};

struct StrikeResult {
    float peak = 0;
    double second_mode_db = 0;
};

StrikeResult verify_strike(float y, const std::filesystem::path& evidence) {
    VellumModal processor;
    state::StateStore params;
    processor.set_state_store(&params);
    processor.define_parameters(params);
    params.set_value(examples::kModalPickupPosition, 0.05f);
    format::PrepareContext prepare;
    prepare.sample_rate = 48000;
    prepare.max_buffer_size = 512;
    processor.prepare(prepare);
    auto session = format::ContractEditorSession::create(processor, params, *processor.editor_factory(),
        {.offscreen = true}, format::ContractEditorSession::IdleSource::host_driven);
    const NSRect frame = NSMakeRect(0, 0, 1280, 800);
    auto* window = [[NSWindow alloc] initWithContentRect:frame styleMask:NSWindowStyleMaskTitled
        backing:NSBackingStoreBuffered defer:NO];
    auto* container = [[NSView alloc] initWithFrame:frame];
    window.contentView = container;
    if (!session || !session->attach({format::NativeParentKind::cocoa_view, (__bridge void*)container}))
        throw std::runtime_error("Could not mount the packaged Modal Bars editor");
    auto& editor = static_cast<ModalEditor&>(*session->editor());
    std::string error;
    const auto capture = [&] {
        std::vector<std::uint8_t> png;
        if (!vellum::app_host::capture_application_view(editor.view(), png, error))
            throw std::runtime_error(error);
        return png;
    };
    const auto idle = capture();
    using Phase = vellum::app_host::PointerPhase;
    const auto pointer = [&](Phase phase, float x, float y) {
        if (!vellum::app_host::dispatch_application_pointer(editor.view(), phase, x, y, error))
            throw std::runtime_error(error + " at " + std::to_string(x) + "," + std::to_string(y));
    };
    pointer(Phase::down, 333, y); // gap between the first two bars
    pointer(Phase::up, 333, y);
    if (editor.strike_serial() != 0) throw std::runtime_error("Gap triggered a note");
    pointer(Phase::down, 289, y); // authored A3 bar
    const auto struck = capture();
    pointer(Phase::up, 289, y);
    if (editor.strike_serial() != 1 || struck == idle || capture() != idle)
        throw std::runtime_error("Expected one strike, a visible outline, and release");
    const auto write_frame = [](const std::filesystem::path& file, const auto& png) {
        std::ofstream image(file, std::ios::binary);
        image.write(reinterpret_cast<const char*>(png.data()), static_cast<std::streamsize>(png.size()));
        if (!image) throw std::runtime_error("Could not write Modal Bars evidence frame");
    };
    if (!evidence.empty()) write_frame(evidence, struck);


    std::array<float, 512> left{}, right{};
    float* channels[] = {left.data(), right.data()};
    audio::BufferView<float> output(channels, 2, left.size());
    format::ProcessContext context;
    context.sample_rate = 48000;
    context.num_samples = 512;
    StrikeResult result;
    std::complex<double> fundamental, overtone;
    for (int block = 0; block < 5; ++block) {
        midi::MidiBuffer input, midi_out;
        processor.process(output, {}, input, midi_out, context);
        for (std::size_t i = 0; i < left.size(); ++i) {
            const int t = block * 512 + static_cast<int>(i);
            if (!std::isfinite(left[i])) throw std::runtime_error("Non-finite Modal Bars audio");
            result.peak = std::max(result.peak, std::abs(left[i]));
            if (t < 50 || t >= 2450) continue;
            const double tau = 2 * std::numbers::pi;
            const double weight = 0.5 - 0.5 * std::cos(tau * (t - 50) / 2399);
            fundamental += left[i] * weight * std::exp(std::complex<double>(0, -tau * 220 * t / 48000));
            overtone += left[i] * weight * std::exp(std::complex<double>(0, -tau * 858 * t / 48000));
        }
    }
    if (result.peak < 0.01f || result.peak >= 1.0f)
        throw std::runtime_error("Silent or clipped Modal Bars strike");
    result.second_mode_db = 20 * std::log10(std::abs(overtone) / std::abs(fundamental));
    if (evidence.filename() == "bar-end.png") {
        const auto directory = evidence.parent_path();
        write_frame(directory / "easy.png", idle);
        const auto click = [&](float x, float y) {
            pointer(Phase::down, x, y);
            pointer(Phase::up, x, y);
        };
        click(1215, 26);
        write_frame(directory / "mallet.png", capture());
        click(137, 578);
        write_frame(directory / "bars.png", capture());
        click(215, 578);
        write_frame(directory / "resonators.png", capture());
        click(295, 578);
        write_frame(directory / "space.png", capture());
        click(1225, 626);
        click(1140, 26);
        write_frame(directory / "pinned.png", capture());
        click(1215, 26);
        click(1225, 626);
        click(78, 578);
        click(1140, 26);
        if (capture() != idle) throw std::runtime_error("Visual capture did not return to idle Easy");
    }

    // Reset the engine between gestures so a previous ringing bar cannot
    // make a silent keyboard path appear to work.
    const auto keyboard_peak = [&] {
        float peak = 0;
        for (int block = 0; block < 5; ++block) {
            midi::MidiBuffer input, midi_out;
            processor.process(output, {}, input, midi_out, context);
            for (float sample : left) peak = std::max(peak, std::abs(sample));
        }
        return peak;
    };
    processor.prepare(prepare);
    pointer(Phase::down, 708, 753); // white C4 key, below the black keys
    if (editor.strike_serial() != 2 || editor.last_note() != 60 || capture() == idle || keyboard_peak() < 0.01f)
        throw std::runtime_error("Imported mouse key did not highlight and play");
    pointer(Phase::up, 708, 753);
    if (capture() != idle) throw std::runtime_error("Imported mouse key stayed highlighted");

    const auto key_event = [&](NSEventType type) {
        return [NSEvent keyEventWithType:type location:NSZeroPoint modifierFlags:0 timestamp:0
            windowNumber:window.windowNumber context:nil characters:@"a"
            charactersIgnoringModifiers:@"a" isARepeat:NO keyCode:0];
    };
    processor.prepare(prepare);
    [editor.view() keyDown:key_event(NSEventTypeKeyDown)];
    if (editor.strike_serial() != 3 || capture() == idle || keyboard_peak() < 0.01f)
        throw std::runtime_error("Imported QWERTY key did not highlight and play");
    [editor.view() keyUp:key_event(NSEventTypeKeyUp)];
    if (capture() != idle) throw std::runtime_error("Imported QWERTY key stayed highlighted");
    pointer(Phase::down, 980, 658); // octave up
    pointer(Phase::up, 980, 658);
    if (capture() == idle) throw std::runtime_error("Octave change did not redraw the keyboard");
    pointer(Phase::down, 708, 753);
    pointer(Phase::up, 708, 753);
    if (editor.strike_serial() != 4 || editor.last_note() != 72)
        throw std::runtime_error("Octave up produced strike " + std::to_string(editor.strike_serial()) +
                                 " note " + std::to_string(editor.last_note()));
    pointer(Phase::down, 510, 657); // range map returns to C2–C6
    pointer(Phase::up, 510, 657);
    if (capture() != idle) throw std::runtime_error("Range map did not restore the keyboard");
    pointer(Phase::down, 708, 753);
    pointer(Phase::up, 708, 753);
    if (editor.strike_serial() != 5 || editor.last_note() != 60)
        throw std::runtime_error("Range map did not restore the mouse note");
    const auto check_dial = [&](float x, state::ParamID id, float initial) {
        const auto before = capture();
        pointer(Phase::down, x, 577);
        pointer(Phase::move, x, 537);
        pointer(Phase::up, x, 537);
        if (params.get_value(id) < initial + 0.15f || capture() == before)
            throw std::runtime_error("Dragging the Modal Bars knob did not update its parameter and dial");
    };
    check_dial(89, examples::kModalHardness, 0.68f);
    check_dial(189, examples::kModalStrikePosition, 0.5f);
    check_dial(289, examples::kModalDecay, 0.52f);
    check_dial(389, examples::kModalMaterial, 0.3f);
    check_dial(489, examples::kModalTubeLevel, 0.0f);
    const auto click = [&](float x, float y) {
        pointer(Phase::down, x, y);
        pointer(Phase::up, x, y);
    };
    physmod::qa::verify_preset_strip(pointer, [&] { return params.get_normalized(examples::kModalMalletMass); },
                                      0.76f, 0.24f);
    const auto before_mallet = capture();
    click(721, 595); // Yarn
    if (std::abs(params.get_value(examples::kModalHardness) - 0.2f) > 0.001f || capture() == before_mallet)
        throw std::runtime_error("Yarn mallet did not change the selection and hardness");
    click(1165, 595); // Brass
    if (params.get_value(examples::kModalHardness) < 0.99f)
        throw std::runtime_error("Brass mallet did not change the hardness");
    click(1215, 26); // Pro Studio
    click(295, 578); // Space
    const auto slider = [&](float x, float y, state::ParamID id) {
        const auto before = capture();
        pointer(Phase::down, x, y);
        pointer(Phase::move, x + 180, y);
        pointer(Phase::up, x + 180, y);
        if (params.get_value(id) < 0.65f || capture() == before)
            throw std::runtime_error("Pro slider did not update");
    };
    slider(235, 626, examples::kModalRoom);
    slider(855, 626, examples::kModalDistance);
    slider(235, 672, examples::kModalWidth);
    slider(855, 672, examples::kModalTail);

    click(137, 578); // Bars
    slider(235, 626, examples::kModalTuningRatio);
    slider(855, 626, examples::kModalBarDamping);
    slider(235, 672, examples::kModalOvertoneTilt);
    slider(855, 672, examples::kModalDetune);
    click(215, 578); // Resonators
    slider(235, 626, examples::kModalTubeLevel);
    slider(855, 626, examples::kModalTubeTuning);
    slider(235, 672, examples::kModalTubeDamping);
    click(78, 578); // Mallet
    slider(235, 626, examples::kModalMalletMass);
    slider(855, 626, examples::kModalContactTime);
    slider(855, 672, examples::kModalDeadStroke);
    slider(235, 672, examples::kModalRollSpeed);
    click(295, 578); // Space
    click(1225, 626); // Pin Distance
    click(1140, 26); // Easy
    const auto pinned = capture();
    const float before_distance = params.get_value(examples::kModalDistance);
    pointer(Phase::down, 589, 577);
    pointer(Phase::move, 589, 617);
    pointer(Phase::up, 589, 617);
    if (params.get_value(examples::kModalDistance) > before_distance - 0.15f || capture() == pinned)
        throw std::runtime_error("Pinned Distance dial did not change the engine and dial: " +
            std::to_string(before_distance) + " -> " + std::to_string(params.get_value(examples::kModalDistance)));
    click(1215, 26);
    click(1225, 626); // Unpin Distance
    click(1140, 26);
    if (capture() == pinned) throw std::runtime_error("Distance remained pinned");
    // Verify that a held stage press generates more than one audio voice,
    // then release it and check that a tail remains without new strikes.
    processor.prepare(prepare);
    pointer(Phase::down, 289, y);
    const float roll_peak = std::max(keyboard_peak(), keyboard_peak());
    if (roll_peak < 0.01f || processor.active_voice_count() < 2)
        throw std::runtime_error("Roll Speed did not retrigger the held bar");
    pointer(Phase::up, 289, y);
    const auto voices_at_release = processor.active_voice_count();
    const float released_peak = std::max(keyboard_peak(), keyboard_peak());
    if (released_peak < 0.001f || processor.active_voice_count() > voices_at_release)
        throw std::runtime_error("Roll failed to stop retriggering on release");
    const auto check_performance = [&](float x, state::ParamID id, bool spring_back) {
        const auto idle_wheel = capture();
        pointer(Phase::down, x, 745);
        pointer(Phase::move, x, 690);
        if (params.get_value(id) < 0.7f || capture() == idle_wheel)
            throw std::runtime_error("Performance gesture did not move its control and parameter");
        pointer(Phase::up, x, 690);
        const float actual = params.get_value(id);
        if ((spring_back && std::abs(actual - 0.5f) > 0.001f) || (!spring_back && actual < 0.7f))
            throw std::runtime_error("Performance gesture release did not preserve its expected state");
    };
    check_performance(32, examples::kModalPitchBend, true);
    check_performance(67, examples::kModalModulation, false);
    check_performance(106, examples::kModalLetRing, false);
    return result;
}
} // namespace

int run_modal(int argc, char** argv) {
    if ((argc == 2 || argc == 3) && std::string_view(argv[1]) == "--verify-imported-ui") {
        @autoreleasepool {
            try {
                [NSApplication sharedApplication];
                const std::filesystem::path directory = argc == 3 ? argv[2] : "";
                if (!directory.empty()) std::filesystem::create_directories(directory);
                const auto near_end = verify_strike(106, directory.empty() ? directory : directory / "bar-end.png");
                const auto center = verify_strike(268, directory.empty() ? directory : directory / "bar-center.png");
                if (!(near_end.second_mode_db - center.second_mode_db > 20))
                    throw std::runtime_error("Stage position did not change the overtone level");
                std::cout << "Modal Bars A3 native end / center peaks " << near_end.peak << " / "
                          << center.peak << "; relative second mode " << near_end.second_mode_db
                          << " / " << center.second_mode_db << " dB\n"
                          << "Mouse and QWERTY keyboard highlighted, sounded, and released; octave and range map transposed the mouse key\n"
                          << "All five authored Easy dials and mallet choices updated the processor\n"
                          << "Fifteen Pro sliders updated; Distance pin dragged and removed; held roll repeated and release stopped it\n"
                          << "Pitch bend, modulation and Let Ring changed control and processor state\n";
                return 0;
            } catch (const std::exception& error) {
                std::cerr << error.what() << '\n';
                return 1;
            }
        }
    }
    pulp::format::StandaloneApp app([]() -> std::unique_ptr<pulp::format::Processor> {
        return std::make_unique<VellumModal>();
    });
    pulp::format::StandaloneConfig config;
    config.sample_rate = 48000;
    config.buffer_size = 256;
    config.output_channels = 2;
    config.input_channels = 0;
    config.supports_audio_input = false;
    config.enable_musical_typing_keyboard = true;
    app.set_config(config);
    return app.run_with_editor(false) ? 0 : 1;
}

#ifdef PHYSMOD_HOSTED_VELLUM
std::unique_ptr<pulp::format::Processor> pulp::examples::create_modal_instrument() {
    return std::make_unique<VellumModal>();
}
#endif

pulp::format::EditorFactory* pulp::examples::modal_editor_factory() {
    static ModalEditorFactory factory;
    return &factory;
}
