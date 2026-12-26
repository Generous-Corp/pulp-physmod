#import <Cocoa/Cocoa.h>

#include "pulp_kit.hpp"
#include <pulp/format/contract_editor_session.hpp>
#include <pulp/format/standalone.hpp>
#include <vellum/app_host/application_host.hpp>
#include "../ui/fixed_design_editor.hpp"
#include "../ui/verify_preset_strip.hpp"

#include <array>
#include <pulp/signal/classic_reverb.hpp>
#include <atomic>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <vector>
#include <stdexcept>
#include <string_view>

@interface StudioKitResourceAnchor : NSObject
@end
@implementation StudioKitResourceAnchor
@end

namespace {
using namespace pulp;

#ifdef PHYSMOD_HOSTED_VELLUM
constexpr state::ParamID kit_room = examples::kPulpKitParamCount;
#endif

template <typename Set>
void apply_kit_controls(NSDictionary* params, NSDictionary* pro, Set&& set) {
    using namespace examples;
    const auto pro_value = [&](NSString* key, float fallback) {
        NSNumber* value = pro[key];
        return [value isKindOfClass:NSNumber.class] ? value.floatValue : fallback;
    };
    set(kPulpKitKickTone, pro_value(@"Beater", .5f));
    set(kPulpKitKickTune, 1.f/3 + (pro_value(@"Kick tension", .4f) - .4f) * .5f);
    set(kPulpKitKickDecay, [params[@"kick"] floatValue] + .6f - pro_value(@"Port", .6f));
    set(kPulpKitSnareTone, [params[@"snare"] floatValue]);
    set(kPulpKitSnareSnappy, pro_value(@"Wires", .7f));
    set(kPulpKitSnareTune, 1.f/3 + (pro_value(@"Snare tension", .6f) - .6f) * .5f);
    set(kPulpKitRimTone, pro_value(@"Rim tone", .3f));
    for (auto base : {kPulpKitLowTomLevel, kPulpKitMidTomLevel, kPulpKitHiTomLevel}) {
        set(base + 1, 1.f/3 + ([params[@"toms"] floatValue] + pro_value(@"Tuning", .5f) - 1.f) * .5f);
        set(base + 2, pro_value(@"Sustain", .55f));
        set(base + 3, pro_value(@"Resonant head", .4f));
    }
#ifdef PHYSMOD_HOSTED_VELLUM
    set(kPulpKitCymbalLevel, [params[@"cymbals"] floatValue]);
    set(kit_room, [params[@"room"] floatValue]);
#else
    set(kPulpKitCymbalLevel, [params[@"cymbals"] floatValue] * .7f);
#endif
    set(kPulpKitCymbalDecay, pro_value(@"Wash", .6f));
    set(kPulpKitOpenHatDecay, pro_value(@"Hi-hat openness", .2f));
}


class StudioKit : public examples::PulpKit {
public:
    format::ViewSize view_size() const override { return {1280, 800, 1280, 800, 1280, 800}; }
#ifdef PHYSMOD_HOSTED_VELLUM
    void define_parameters(state::StateStore& store) override {
        PulpKit::define_parameters(store);
        store.add_parameter({.id = kit_room, .name = "Room", .unit = "%",
                             .range = {0.f, 100.f, 0.f, 0.1f}});
    }
#endif
    void prepare(const format::PrepareContext& ctx) override {
        PulpKit::prepare(ctx);
        const int block = std::max(1, ctx.max_buffer_size);
        room_.prepare(ctx.sample_rate, block);
        room_.set_mode(signal::ClassicReverbT<>::Mode::room);
        room_.snap_parameters();
        wet_l_.resize(block);
        wet_r_.resize(block);
        smooth_ = float(-std::expm1(-1.0 / (.02 * ctx.sample_rate)));
        amount_ = room_amount();
    }

    void process(audio::BufferView<float>& output, const audio::BufferView<const float>& input,
                 midi::MidiBuffer& events, midi::MidiBuffer& out, const format::ProcessContext& ctx) override {
        PulpKit::process(output, input, events, out, ctx);
        if (ctx.should_reset_dsp_state()) room_.reset();
        if (output.num_channels() < 2) return;
        auto l = output.channel(0), r = output.channel(1);
        const float target = room_amount();
        if (amount_ == 0.f && target == 0.f) return;
        for (size_t start = 0; start < l.size(); start += wet_l_.size()) {
            const auto n = std::min(wet_l_.size(), l.size() - start);
            room_.process_block(l.data() + start, r.data() + start, wet_l_.data(), wet_r_.data(), int(n));
            for (size_t i = 0; i < n; ++i) {
                amount_ += (target - amount_) * smooth_;
                l[start+i] += amount_ * wet_l_[i];
                r[start+i] += amount_ * wet_r_[i];
            }
        }
    }
    std::atomic<float> room_level{.45f};
private:
    float room_amount() {
#ifdef PHYSMOD_HOSTED_VELLUM
        return state().get_normalized(kit_room);
#else
        return room_level.load(std::memory_order_relaxed);
#endif
    }
    signal::ClassicReverbT<> room_;
    std::vector<float> wet_l_, wet_r_;
    float amount_ = 0, smooth_ = 0;
};

class KitEditor final : public examples::FixedDesignEditor {
public:
    KitEditor(StudioKit& processor, format::ParamPort& params)
        : processor_(processor), params_(params) {}
    ~KitEditor() override { detach(); }

    bool supports_parent(format::NativeParentKind kind) const override {
        return kind == format::NativeParentKind::cocoa_view;
    }

    bool attach(const format::NativeParent& parent) override {
        if (!supports_parent(parent.kind) || !parent.handle || view_) return false;
        NSBundle* bundle = [NSBundle bundleForClass:StudioKitResourceAnchor.class];
        NSString* path = [bundle pathForResource:@"kit-studio" ofType:@"js"];
        if (!path) return false;
        std::string initial_state;
#ifdef PHYSMOD_HOSTED_VELLUM
        initial_state = host_seed(bundle);
        if (initial_state.empty()) return false;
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
#ifdef PHYSMOD_HOSTED_VELLUM
    std::string host_seed(NSBundle* bundle) {
        using namespace examples;
        NSString* path = [bundle pathForResource:@"kit-studio.snapshot" ofType:@"json"];
        NSData* bytes = path ? [NSData dataWithContentsOfFile:path] : nil;
        if (!bytes) return {};
        NSDictionary* snapshot = [NSJSONSerialization JSONObjectWithData:bytes
            options:NSJSONReadingMutableContainers error:nil];
        NSDictionary* model = snapshot[@"state"][@"model"];
        NSMutableDictionary* params = model[@"parameters"];
        NSMutableDictionary* pro = model[@"proValues"];
        if (![params isKindOfClass:NSMutableDictionary.class] ||
            ![pro isKindOfClass:NSMutableDictionary.class]) return {};
        const auto value = [&](state::ParamID id) { return params_.get_normalized(id); };
        const auto tune_position = [&](state::ParamID id, float center) {
            return std::clamp(center + 2.f * (value(id) - 1.f/3), 0.f, 1.f);
        };
        params[@"kick"] = @(value(kPulpKitKickDecay));
        params[@"snare"] = @(value(kPulpKitSnareTone));
        params[@"toms"] = @(tune_position(kPulpKitMidTomTune, .5f));
        params[@"cymbals"] = @(value(kPulpKitCymbalLevel));
        params[@"room"] = @(value(kit_room));
        pro[@"Beater"] = @(value(kPulpKitKickTone));
        pro[@"Kick tension"] = @(tune_position(kPulpKitKickTune, .4f));
        pro[@"Wires"] = @(value(kPulpKitSnareSnappy));
        pro[@"Snare tension"] = @(tune_position(kPulpKitSnareTune, .6f));
        pro[@"Rim tone"] = @(value(kPulpKitRimTone));
        pro[@"Sustain"] = @(value(kPulpKitMidTomDecay));
        pro[@"Resonant head"] = @(value(kPulpKitMidTomTone));
        pro[@"Wash"] = @(value(kPulpKitCymbalDecay));
        pro[@"Hi-hat openness"] = @(value(kPulpKitOpenHatDecay));
        apply_kit_controls(params, pro, [&](state::ParamID id, float next) {
            previous_editor_values_[id] = std::clamp(next, 0.f, 1.f);
        });
        NSData* state = [NSJSONSerialization dataWithJSONObject:snapshot options:0 error:nil];
        return state.length ? std::string(static_cast<const char*>(state.bytes), state.length) : std::string{};
    }
#endif

    void accept_strike(std::string_view json) {
        auto* data = [NSData dataWithBytes:json.data() length:json.size()];
        NSDictionary* envelope = [NSJSONSerialization JSONObjectWithData:data options:0 error:nil];
        NSDictionary* model = envelope[@"state"][@"model"];
        observe_control_drag(model);

        NSDictionary* params = model[@"parameters"];
        NSDictionary* pro = model[@"proValues"];
        if (![params isKindOfClass:NSDictionary.class]) return;
#ifndef PHYSMOD_HOSTED_VELLUM
        processor_.room_level.store([params[@"room"] floatValue], std::memory_order_relaxed);
#endif
        apply_kit_controls(params, pro, [&](state::ParamID id, float value) {
            if (!std::isfinite(value)) return;
            value = std::clamp(value, 0.f, 1.f);
#ifdef PHYSMOD_HOSTED_VELLUM
            if (previous_editor_values_[id] == value) return;
            previous_editor_values_[id] = value;
#endif
            if (params_.get_normalized(id) != value) set_control(params_, id, value);
        });
        id value = model[@"strike"];
        if (![value isKindOfClass:NSDictionary.class]) return;
        NSDictionary* strike = value;
        NSNumber* serial = strike[@"serial"];
        NSNumber* note = strike[@"note"];
        if (![serial isKindOfClass:NSNumber.class] || ![note isKindOfClass:NSNumber.class] ||
            serial.unsignedLongLongValue <= serial_) return;
        NSString* stick = model[@"stick"];
        float velocity = [stick isEqual:@"Brushes"] ? 52 : [stick isEqual:@"Rods"] ? 78 :
                         [stick isEqual:@"Mallets"] ? 88 : 100;
        if (note.intValue == 53) velocity *= 0.6f + ([pro[@"Bell level"] isKindOfClass:NSNumber.class] ? [pro[@"Bell level"] floatValue] : .4f);
        velocity *= 1.f - .25f * [strike[@"radius"] floatValue];
        if (processor_.strike_editor_pad(note.intValue, std::clamp(int(velocity), 1, 127))) {
            last_note_ = note.intValue;
            serial_ = serial.unsignedLongLongValue;
        }
    }


    StudioKit& processor_;
    format::ParamPort& params_;
#ifdef PHYSMOD_HOSTED_VELLUM
    std::array<float, kit_room + 1> previous_editor_values_{};
#endif
    NSView* view_ = nil;
    std::shared_ptr<int> lifetime_;
    std::uint64_t serial_ = 0;
    int last_note_ = -1;
};

class KitEditorFactory final : public format::EditorFactory {
public:
    bool supports(format::EditorRole role) const override { return role == format::EditorRole::editor; }
    std::unique_ptr<format::Editor> create(format::Processor& processor, format::EditorContext& context,
                                         format::EditorRole role) override {
        if (!supports(role)) return nullptr;
        return std::make_unique<KitEditor>(static_cast<StudioKit&>(processor), context.params());
    }
};

class VellumKit final : public StudioKit {
public:
    format::EditorFactory* editor_factory() override { return pulp::examples::pulp_kit_editor_factory(); }
};

void verify_kit(const std::filesystem::path& evidence) {
    VellumKit processor;
    state::StateStore params;
    processor.set_state_store(&params);
    processor.define_parameters(params);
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
        throw std::runtime_error("Could not mount the packaged Studio Kit editor");
    auto& editor = static_cast<KitEditor&>(*session->editor());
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
    const auto write_frame = [](const std::filesystem::path& file, const auto& png) {
        std::ofstream image(file, std::ios::binary);
        image.write(reinterpret_cast<const char*>(png.data()), static_cast<std::streamsize>(png.size()));
        if (!image) throw std::runtime_error("Could not write Studio Kit evidence frame");
    };
    std::array<float, 512> left{}, right{};
    float* channels[] = {left.data(), right.data()};
    audio::BufferView<float> output(channels, 2, left.size());
    format::ProcessContext context;
    context.sample_rate = 48000;
    context.num_samples = 512;

    if (!evidence.empty()) write_frame(evidence / "easy.png", idle);
    physmod::qa::verify_preset_strip(pointer, [&] { return params.get_normalized(examples::kPulpKitKickDecay); },
                                      0.75f, 0.38f);
    const auto click = [&](float x, float y, int expected) {
        const auto serial = editor.strike_serial();
        const auto before = capture();
        pointer(Phase::down, x, y);
        const auto struck = capture();
        pointer(Phase::up, x, y);
        if (!evidence.empty()) write_frame(evidence / (std::to_string(expected) + (y > 600 ? "-key.png" : ".png")), struck);
        if (editor.strike_serial() != serial + 1 || editor.last_note() != expected || before == struck)
            throw std::runtime_error("Hit failed for MIDI " + std::to_string(expected) +
                " got " + std::to_string(editor.last_note()));
        // Status text alone cannot prove a pad or key was painted.
        const auto bitmap = [](const auto& bytes) {
            return [NSBitmapImageRep imageRepWithData:[NSData dataWithBytes:bytes.data() length:bytes.size()]];
        };
        NSBitmapImageRep* a = bitmap(before);
        NSBitmapImageRep* b = bitmap(struck);
        int changed = 0;
        for (int dy = -6; dy <= 6; ++dy) for (int dx = -6; dx <= 6; ++dx) {
            const int px = int((x + dx) * a.pixelsWide / 1280);
            const int py = int((y + dy) * a.pixelsHigh / 800);
            if (![[a colorAtX:px y:py] isEqual:[b colorAtX:px y:py]]) ++changed;
        }
        if (changed < 30) throw std::runtime_error("No local highlight for MIDI " + std::to_string(expected));
        midi::MidiBuffer input, midi_out;
        processor.process(output, {}, input, midi_out, context);
        float peak = 0;
        for (float v : left) {
            if (!std::isfinite(v)) throw std::runtime_error("Non-finite hit");
            peak = std::max(peak, std::abs(v));
        }
        if (peak < .001f) throw std::runtime_error("Silent hit");
        std::cout << expected << " peak " << peak << '\n';
        processor.prepare(prepare);
    };
    click(297, 196, 53);
    click(397, 196, 59);
    click(677, 368, 36);
    click(892, 312, 38);
    click(595, 170, 48);
    click(753, 170, 45);
    click(459, 325, 41);
    click(499, 104, 49);
    click(1028, 239, 42);
    click(425, 745, 36); // C2
    const auto key_event = [&](NSEventType type) {
        return [NSEvent keyEventWithType:type location:NSZeroPoint modifierFlags:0 timestamp:0
            windowNumber:window.windowNumber context:nil characters:@"a"
            charactersIgnoringModifiers:@"a" isARepeat:NO keyCode:0];
    };
    const auto serial = editor.strike_serial();
    const auto rest = capture();
    [editor.view() keyDown:key_event(NSEventTypeKeyDown)];
    const auto key_frame = capture();
    [editor.view() keyUp:key_event(NSEventTypeKeyUp)];
    if (editor.strike_serial() != serial + 1 || editor.last_note() != 36 || key_frame == rest || capture() != rest)
        throw std::runtime_error("QWERTY strike or release failed");
    if (!evidence.empty()) write_frame(evidence / "key.png", key_frame);
    const auto drag = [&](float x, float y, float dx, float dy) {
        const auto before = capture();
        pointer(Phase::down, x, y);
        pointer(Phase::move, x + dx, y + dy);
        pointer(Phase::up, x + dx, y + dy);
        if (capture() == before) throw std::runtime_error("No visual drag response at " + std::to_string(x));
    };
    using namespace examples;
    const std::array ids{kPulpKitKickDecay, kPulpKitSnareTone, kPulpKitLowTomTune, kPulpKitCymbalLevel};
    for (size_t i = 0; i < ids.size(); ++i) {
        const float old = params.get_value(ids[i]);
        drag(89 + i*100, 577, 0, -40);
        if (params.get_value(ids[i]) <= old) throw std::runtime_error("Dial did not update processor");
    }
    drag(489, 577, 0, -40);
    if (processor.room_level.load() < .64f) throw std::runtime_error("Room dial did not reach reverb");
    const auto tap = [&](float x, float y) {
        pointer(Phase::down, x, y);
        pointer(Phase::up, x, y);
    };
    tap(1215, 26);
    if (!evidence.empty()) write_frame(evidence / "pro.png", capture());
    drag(235, 626, 180, 0);
    if (params.get_value(kPulpKitKickTone) < 65) throw std::runtime_error("Pro Beater slider failed");
    tap(604, 626);
    tap(1140, 26);
    if (!evidence.empty()) write_frame(evidence / "pinned.png", capture());
    const float old = params.get_value(kPulpKitKickTone);
    drag(589, 577, 0, 40);
    if (params.get_value(kPulpKitKickTone) >= old) throw std::runtime_error("Pinned Beater failed");
    std::cout << "Mouse and QWERTY, five Easy dials, Pro slider and pinned Beater passed\n";
}
} // namespace

int run_kit(int argc, char** argv) {
    if ((argc == 2 || argc == 3) && std::string_view(argv[1]) == "--verify-imported-ui") {
        @autoreleasepool {
            try {
                [NSApplication sharedApplication];
                const std::filesystem::path directory = argc == 3 ? argv[2] : "";
                if (!directory.empty()) std::filesystem::create_directories(directory);
                verify_kit(directory);
                return 0;
            } catch (const std::exception& error) {
                std::cerr << error.what() << '\n';
                return 1;
            }
        }
    }
    pulp::format::StandaloneApp app([]() -> std::unique_ptr<pulp::format::Processor> {
        return std::make_unique<VellumKit>();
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
std::unique_ptr<pulp::format::Processor> pulp::examples::create_pulp_kit() {
    return std::make_unique<VellumKit>();
}
#endif

pulp::format::EditorFactory* pulp::examples::pulp_kit_editor_factory() {
    static KitEditorFactory factory;
    return &factory;
}
