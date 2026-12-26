#import <Cocoa/Cocoa.h>

#include "woodwind_instrument.hpp"
#include <pulp/format/contract_editor_session.hpp>
#include <pulp/format/standalone.hpp>
#include "../ui/profile_application.hpp"
#include "../ui/profile_view_identity.hpp"

#include <array>
#include <chrono>
#include <cmath>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <stdexcept>
#include <unordered_map>

@interface WoodwindPicker : NSPopUpButton
@property(nonatomic, copy) void (^onSelection)(NSInteger);
- (void)selectInstrument:(id)sender;
@end

@implementation WoodwindPicker
- (void)selectInstrument:(id)sender {
    if (self.onSelection) self.onSelection(self.selectedTag);
}
@end

namespace {
using namespace pulp;
using examples::ProfileUpdate;
using examples::WoodwindInstrument;
using examples::WoodwindProfile;
using Phase = vellum::app_host::PointerPhase;

class WoodwindEditor final : public examples::FixedDesignEditor {
public:
    WoodwindEditor(WoodwindInstrument& instrument, format::ParamPort& params)
        : instrument_(&instrument), params_(params) {}

    bool supports_parent(format::NativeParentKind kind) const override {
        return kind == format::NativeParentKind::cocoa_view;
    }
    bool attach(const format::NativeParent& parent) override {
        if (!supports_parent(parent.kind) || !parent.handle || view_ || !instrument_) return false;
        auto* container = attach_canvas((__bridge NSView*)parent.handle);
        if (!mount(container, instrument_->editor_profile())) {
            detach_canvas();
            return false;
        }
        if (!instrument_->supports_profile_selection()) return true;
        picker_ = [[WoodwindPicker alloc] initWithFrame:NSMakeRect(265, container.isFlipped ? 10 : 764, 170, 26)
            pullsDown:NO];
        picker_.target = picker_;
        picker_.action = @selector(selectInstrument:);
        [picker_ setAccessibilityLabel:@"Woodwind model"];
        for (std::size_t i = 0; i < examples::woodwind_descriptors.size(); ++i) {
            [picker_ addItemWithTitle:[NSString stringWithUTF8String:examples::woodwind_descriptors[i].name]];
            picker_.lastItem.tag = static_cast<NSInteger>(i);
        }
        picker_.onSelection = ^(NSInteger selected) {
            const auto profile = static_cast<WoodwindProfile>(selected);
            if (profile != profile_ && !mount(view_.superview, profile))
                [picker_ selectItemWithTag:static_cast<NSInteger>(profile_)];
        };
        [picker_ selectItemWithTag:static_cast<NSInteger>(profile_)];
        [container addSubview:picker_];
        return true;
    }
    void detach() override {
        observer_.reset();
        note(-1);
        picker_.onSelection = nil;
        [picker_ removeFromSuperview];
        [view_ removeFromSuperview];
        picker_ = nil;
        view_ = nil;
        detach_canvas();
    }
    void invalidate() override {
        picker_.onSelection = nil;
        observer_.reset();
        instrument_ = nullptr;
        picker_ = nil;
        [view_ removeFromSuperview];
        view_ = nil;
        detach_canvas();
    }
    NSView* view() const { return view_; }
    int playing_note() const { return note_; }
    bool select(std::size_t profile) {
        const examples::ProfileViewIdentity original(view_, picker_);
        if (![picker_ selectItemWithTag:static_cast<NSInteger>(profile)] ||
            ![picker_ sendAction:picker_.action to:picker_.target]) return false;
        return profile_ == static_cast<WoodwindProfile>(profile) && picker_.selectedTag == static_cast<NSInteger>(profile) &&
            original.preserved(view_, picker_);
    }

private:
    struct Observer { bool mounted = false; std::string initial; };

    static constexpr state::ParamID easy_ids[]{1u, 76u, 22u, 20u, 5u};

    static auto pro_controls() {
        return std::to_array<std::pair<NSString*, state::ParamID>>({
            {@"Breath noise",27}, {@"Tongue hardness",18}, {@"Overblow",19}, {@"Flutter rate",12},
            {@"Half hole",71}, {@"Key noise",78}, {@"Growl rate",13},
            {@"Compression",82}, {@"Output level",7}, {@"Distance",93}, {@"Mic spread",94},
            {@"Room",91}, {@"Room size",92},
        });
    }

    NSData* host_seed(NSBundle* bundle, NSString* resource) const {
        NSString* snapshot = [bundle pathForResource:[resource stringByAppendingString:@".js.snapshot"]
                                              ofType:@"json"];
        if (!snapshot) return nil;
        NSData* bytes = [NSData dataWithContentsOfFile:snapshot];
        if (!bytes) return nil;
        NSDictionary* envelope = [NSJSONSerialization JSONObjectWithData:bytes
            options:NSJSONReadingMutableContainers error:nil];
        NSMutableDictionary* state = envelope[@"state"];
        NSMutableDictionary* model = state[@"model"];
        if (!model) return nil;
        NSMutableDictionary* easy = model[@"parameters"];
        NSMutableDictionary* pro = model[@"proValues"];
        for (const auto id : easy_ids) easy[[@(id) stringValue]] = @(params_.get_normalized(id));
        for (const auto& [name, id] : pro_controls()) pro[name] = @(params_.get_normalized(id));
        model[@"pressure"] = @(params_.get_normalized(11));
        return [NSJSONSerialization dataWithJSONObject:@{
            @"protocol": envelope[@"protocol"], @"kind": @"model-seed",
            @"state": @{@"application_id": state[@"application_id"],
                       @"application_state_version": state[@"application_state_version"],
                       @"model": model}
        } options:0 error:nil];
    }

    bool mount(NSView* container, WoodwindProfile profile) {
        NSString* resource = [NSString stringWithUTF8String:
            examples::woodwind_resources[static_cast<std::size_t>(profile)]];
        NSBundle* bundle = [NSBundle bundleForClass:WoodwindPicker.class];
        NSString* path = [bundle pathForResource:resource ofType:@"js"];
        if (!container || !path) return false;
        std::string_view initial;
        __attribute__((objc_precise_lifetime)) NSData* seed = nil;
#ifdef PHYSMOD_WOODWIND_AU
        const bool use_host_parameters = true;
#else
        const bool use_host_parameters = !instrument_->supports_profile_selection();
#endif
        if (use_host_parameters) {
            seed = host_seed(bundle, resource);
            if (!seed) return false;
            initial = {static_cast<const char*>(seed.bytes), seed.length};
        }
        auto state = std::make_shared<Observer>();
        const std::weak_ptr<Observer> active = state;
        std::string error;
        auto* next = examples::load_profile_view(view_, path, initial,
            [this, active](std::string_view snapshot) {
                if (const auto observer = active.lock()) {
                    if (observer->mounted) apply(snapshot);
                    else {
                        apply(snapshot, ProfileUpdate::validate);
                        observer->initial = snapshot;
                    }
                }
            }, error);
        if (!next || state->initial.empty()) {
            std::cerr << error << '\n';
            return false;
        }
        finish_control_drag();
        observer_.reset();
        note(-1);
        profile_ = profile;
        instrument_->select_profile(profile);
        bend_ = 0.5f;
        last_model_values_.clear();
        apply(state->initial, use_host_parameters ? ProfileUpdate::preserve_host : ProfileUpdate::apply);
        state->initial.clear();
        state->mounted = true;
        observer_ = std::move(state);
        view_ = next;
        examples::attach_profile_view(container, view_, picker_);
        set_profile_window_title(examples::woodwind_descriptors[static_cast<std::size_t>(profile)].name);
        return true;
    }

    void note(int next) {
        if (next == note_) return;
        if (instrument_) {
            if (next >= 0) instrument_->enqueue_editor_midi(midi::MidiEvent::note_on(0, next, 100));
            if (note_ >= 0) instrument_->enqueue_editor_midi(midi::MidiEvent::note_off(0, note_, 0));
        }
        note_ = next;
    }

    void apply(std::string_view snapshot, ProfileUpdate update = ProfileUpdate::apply) {
        auto* data = [NSData dataWithBytes:snapshot.data() length:snapshot.size()];
        NSDictionary* envelope = [NSJSONSerialization JSONObjectWithData:data options:0 error:nil];
        NSDictionary* model = envelope[@"state"][@"model"];
        if (update != ProfileUpdate::validate) observe_control_drag(model);
        NSDictionary* easy = model[@"parameters"];
        NSDictionary* pro = model[@"proValues"];
        const auto set = [&](state::ParamID id, NSNumber* value) {
            if (![value isKindOfClass:NSNumber.class] || !std::isfinite(value.floatValue) ||
                value.floatValue < 0 || value.floatValue > 1)
                throw std::runtime_error("Invalid Woodwind control " + std::to_string(id));
            if (update == ProfileUpdate::validate) return;
            const float next = value.floatValue;
            const auto previous = last_model_values_.find(id);
            if (previous != last_model_values_.end() && previous->second == next) return;
            last_model_values_.insert_or_assign(id, next);
            if (update == ProfileUpdate::apply && params_.get_normalized(id) != next)
                set_control(params_, id, next);
        };
        for (const auto id : easy_ids) set(id, easy[[@(id) stringValue]]);
        set(11, [model[@"blowing"] boolValue] ? model[@"stagePressure"] : model[@"pressure"]);
        for (const auto& [name, id] : pro_controls()) set(id, pro[name]);
        const int next = examples::wind_note(model[@"note"]);
        if (update == ProfileUpdate::validate) return;
        const float bend = [model[@"bend"] floatValue];
        if (std::isfinite(bend) && bend >= 0 && bend <= 1 && bend != bend_) {
            bend_ = bend;
            instrument_->enqueue_editor_midi(midi::MidiEvent::pitch_bend(0,
                static_cast<std::uint16_t>(std::lround(16383 * bend))));
        }
        note(next);
    }

    WoodwindInstrument* instrument_;
    format::ParamPort& params_;
    std::unordered_map<state::ParamID, float> last_model_values_;
    NSView* view_ = nil;
    WoodwindPicker* picker_ = nil;
    std::shared_ptr<Observer> observer_;
    WoodwindProfile profile_ = WoodwindProfile::flute;
    int note_ = -1;
    float bend_ = 0.5f;
};

class WoodwindFactory final : public format::EditorFactory {
public:
    bool supports(format::EditorRole role) const override { return role == format::EditorRole::editor; }
    std::unique_ptr<format::Editor> create(format::Processor& processor,
        format::EditorContext& context, format::EditorRole role) override {
        if (!supports(role)) return nullptr;
        return std::make_unique<WoodwindEditor>(static_cast<WoodwindInstrument&>(processor), context.params());
    }
};

#ifdef PHYSMOD_WOODWIND_STANDALONE
class VellumWoodwind final : public WoodwindInstrument {
public:
    VellumWoodwind() : WoodwindInstrument(WoodwindProfile::flute, true) {}
    format::EditorFactory* editor_factory() override { return &factory_; }
private:
    WoodwindFactory factory_;
};

int verify(const char* output_path) {
    @autoreleasepool {
        [[NSApplication sharedApplication] setActivationPolicy:NSApplicationActivationPolicyProhibited];
        VellumWoodwind processor;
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
            throw std::runtime_error("Could not mount the native Woodwind editor");
        auto& editor = static_cast<WoodwindEditor&>(*session->editor());
        if (output_path) std::filesystem::create_directories(output_path);

        using Clock = std::chrono::steady_clock;
        struct Slice { Phase phase; std::int64_t start, duration; };
        std::vector<Slice> trace;
        const auto epoch = Clock::now();
        const auto us = [](auto duration) {
            return std::chrono::duration_cast<std::chrono::microseconds>(duration).count();
        };
        const auto pointer = [&](Phase phase, float x, float y) {
            const auto start = Clock::now();
            std::string error;
            if (!vellum::app_host::dispatch_application_pointer(editor.view(), phase, x, y, error))
                throw std::runtime_error(error);
            trace.push_back({phase, us(start - epoch), us(Clock::now() - start)});
        };
        const auto click = [&](float x, float y) {
            pointer(Phase::down, x, y);
            pointer(Phase::up, x, y);
        };
        const auto capture = [&](std::string name = {}) {
            std::vector<std::uint8_t> png;
            std::string error;
            if (!vellum::app_host::capture_application_view(editor.view(), png, error))
                throw std::runtime_error(error);
            if (output_path && !name.empty()) {
                std::ofstream file(std::filesystem::path(output_path) / (name + ".png"), std::ios::binary);
                file.write(reinterpret_cast<const char*>(png.data()), static_cast<std::streamsize>(png.size()));
                if (!file) throw std::runtime_error("Could not write Woodwind frame");
            }
            return png;
        };
        const auto render = [&](int blocks) {
            std::array<float, 512> left{}, right{};
            float* channels[] = {left.data(), right.data()};
            audio::BufferView<float> output(channels, 2, left.size());
            format::ProcessContext context;
            context.sample_rate = 48000;
            context.num_samples = 512;
            float peak = 0;
            for (int block = 0; block < blocks; ++block) {
                midi::MidiBuffer input, midi_out;
                processor.process(output, {}, input, midi_out, context);
                for (const auto channel : {std::span<const float>(left), std::span<const float>(right)}) {
                    for (const float sample : channel) {
                        if (!std::isfinite(sample)) throw std::runtime_error("Non-finite Woodwind audio");
                        peak = std::max(peak, std::abs(sample));
                    }
                }
            }
            return peak;
        };
        const auto key = [&](NSEventType type) {
            return [NSEvent keyEventWithType:type location:NSZeroPoint modifierFlags:0 timestamp:0
                windowNumber:window.windowNumber context:nil characters:@"a"
                charactersIgnoringModifiers:@"a" isARepeat:NO keyCode:0];
        };
        struct Tab { float x; const char* name; std::array<unsigned, 4> params; };
        const std::array tabs{
            Tab{78, "breath", {27,18,19,12}}, Tab{160, "resonance", {71,78,13,0}},
            Tab{260, "performance", {82,7,0,0}}, Tab{345, "space", {93,94,91,92}},
        };
        std::vector<std::uint8_t> last_plate;
        for (std::size_t i = 0; i < examples::woodwind_resources.size(); ++i) {
            const std::string name = examples::woodwind_resources[i];
            if (!editor.select(i) || editor.playing_note() >= 0 || render(2) != 0.0f)
                throw std::runtime_error(name + " failed to select or carried over a note");
            if (params.open_gesture_count())
                throw std::runtime_error(name + " retained an open knob gesture");
            if (i) {
                const float loaded_vibrato = params.get_normalized(1);
                pointer(Phase::move, 89, 520);
                pointer(Phase::up, 89, 520);
                if (params.open_gesture_count() || params.get_normalized(1) != loaded_vibrato)
                    throw std::runtime_error(name + " inherited a drag from the previous profile");
            }
            if (![window.title isEqual:[NSString stringWithFormat:@"%s — Standalone", examples::woodwind_descriptors[i].name]])
                throw std::runtime_error("Standalone title did not follow the woodwind profile");
            const auto plate = capture(name + "-easy");
            if (plate == last_plate) throw std::runtime_error(name + " did not repaint");
            const float original_room = params.get_normalized(91);
            const float original_noise = params.get_normalized(27);
            const auto check_preset = [&](float x, float room, float noise) {
                click(x, 26);
                if (!(std::abs(params.get_normalized(91) - room) < 0.001f &&
                      std::abs(params.get_normalized(27) - noise) < 0.001f))
                    throw std::runtime_error("Preset did not change room and breath noise");
            };
            check_preset(776, 0.65f, 0.38f);
            check_preset(640, 0.08f, 0.12f);
            check_preset(504, 0.65f, 0.38f);
            check_preset(504, original_room, original_noise);
            last_plate = plate;
            const std::array easy_ids{1u, 76u, 22u, 20u, 5u};
            auto before_knob = plate;
            for (std::size_t knob = 0; knob < easy_ids.size(); ++knob) {
                const auto id = easy_ids[knob];
                const float original = params.get_normalized(id);
                const float x = 89 + 100 * knob;
                pointer(Phase::down, x, 570);
                pointer(Phase::move, x, 530);
                pointer(Phase::up, x, 530);
                const auto moved = capture();
                if (std::abs(params.get_normalized(id) - original - 0.2f) > 0.002f || moved == before_knob)
                    throw std::runtime_error(name + " Easy knob did not update: " + std::to_string(id));
                before_knob = moved;
            }
            const auto before_tongue = capture();
            click(731, 596);
            if (std::abs(params.get_normalized(18) - 0.15f) > 0.001f || capture() == before_tongue)
                throw std::runtime_error(name + " Soft tonguing did not change the control and paint");
            const float starting_pedal = params.get_normalized(11);
            pointer(Phase::down, 107, 738);
            pointer(Phase::move, 107, 683);
            pointer(Phase::up, 107, 683);
            if (params.get_normalized(11) <= starting_pedal)
                throw std::runtime_error(name + " breath pedal did not respond to drag");
            [editor.view() keyDown:key(NSEventTypeKeyDown)];
            const int keyboard_note = editor.playing_note();
            const float peak = render(48);
            [editor.view() keyUp:key(NSEventTypeKeyUp)];
            if (keyboard_note < 0 || peak < 0.001f || editor.playing_note() >= 0)
                throw std::runtime_error(name + " QWERTY playback or release failed");
            const float pedal = params.get_normalized(11);
            pointer(Phase::down, 640, 320);
            const int stage_note = editor.playing_note();
            const float stage_breath = params.get_normalized(11);
            pointer(Phase::move, 640, 225);
            if (stage_note != keyboard_note || editor.playing_note() != stage_note ||
                params.get_normalized(11) <= stage_breath || render(32) < 0.001f)
                throw std::runtime_error(name + " stage breath did not play and swell on one pitch");
            pointer(Phase::up, 640, 225);
            if (editor.playing_note() >= 0 || params.get_normalized(11) != pedal)
                throw std::runtime_error(name + " stage breath did not release and restore the pedal");
            pointer(Phase::down, 509, 765);
            if (editor.playing_note() < 0 || render(32) < 0.001f)
                throw std::runtime_error(name + " mouse key did not play");
            pointer(Phase::up, 509, 765);
            if (editor.playing_note() >= 0) throw std::runtime_error(name + " mouse key stayed down");
            click(581, 575);
            for (const auto& tab : tabs) {
                click(tab.x, 578);
                auto before = capture(name + "-pro-" + tab.name);
                for (std::size_t row = 0; row < tab.params.size(); ++row) {
                    const auto id = tab.params[row];
                    if (!id) continue;
                    const float x = row % 2 ? 850 : 229;
                    const float y = row < 2 ? 626 : 672;
                    pointer(Phase::down, x, y);
                    pointer(Phase::move, x + 180, y);
                    pointer(Phase::up, x + 180, y);
                    const auto after = capture();
                    const auto value = params.get_normalized(id);
                    if (value < 0.65f || value > 0.82f || after == before)
                        throw std::runtime_error(name + " Pro slider failed: " + std::to_string(id));
                    before = after;
                }
            }
            const auto custom_tongue = params.get_normalized(18);
            click(1142, 26);
            const auto custom_tongue_frame = capture(name + "-custom-tongue");
            click(731, 596);
            if (std::abs(custom_tongue - 0.15f) < 0.01f ||
                std::abs(params.get_normalized(18) - 0.15f) > 0.001f ||
                capture(name + "-soft-tongue") == custom_tongue_frame)
                throw std::runtime_error(name + " custom tongue and Soft had the same highlight");
            click(581, 575);
            click(78, 578);
            const auto before_pin = capture();
            click(604, 626);
            if (capture(name + "-pro-breath-pinned") == before_pin)
                throw std::runtime_error(name + " pin did not repaint Pro Studio");
            click(1142, 26);
            const auto pinned = capture(name + "-pinned");
            const float old_noise = params.get_normalized(27);
            pointer(Phase::down, 588, 570);
            pointer(Phase::move, 588, 610);
            pointer(Phase::up, 588, 610);
            if (params.get_normalized(27) >= old_noise || capture() == pinned)
                throw std::runtime_error(name + " pinned Breath Noise failed");
            if (i + 1 < examples::woodwind_resources.size()) {
                [editor.view() keyDown:key(NSEventTypeKeyDown)];
                if (editor.playing_note() < 0 || render(36) < 0.001f)
                    throw std::runtime_error(name + " could not play before switching models");
                pointer(Phase::down, 89, 570);
                pointer(Phase::move, 89, params.get_normalized(1) < 0.5f ? 550 : 590);
                if (!params.gesture_open(1) || params.open_gesture_count() != 1)
                    throw std::runtime_error(name + " did not start a knob gesture before switching");
            }
            std::cout << name << ": knobs, mouse and QWERTY, breath stage, 13 Pro sliders and pin; peak " << peak << '\n';
        }
        render(320);
        if (render(8) > 0.001f) throw std::runtime_error("Woodwind does not decay after release");
        if (output_path) {
            std::ofstream file(std::filesystem::path(output_path) / "perfetto-interaction.json");
            file << "{\"traceEvents\":[";
            const char* separator = "";
            for (const auto& slice : trace) {
                const auto name = slice.phase == Phase::down ? "pointerDown" :
                    slice.phase == Phase::move ? "pointerDrag" : "pointerUp";
                file << separator << "{\"name\":\"" << name
                     << "\",\"cat\":\"Woodwind verifier\",\"ph\":\"X\",\"pid\":1,\"tid\":1,\"ts\":"
                     << slice.start << ",\"dur\":" << slice.duration << '}';
                separator = ",";
            }
            file << "]}\n";
            if (!file) throw std::runtime_error("Could not write Woodwind trace");
        }
        return 0;
    }
}
#endif
}

pulp::format::EditorFactory* pulp::examples::woodwind_editor_factory() {
    static WoodwindFactory factory;
    return &factory;
}

#ifdef PHYSMOD_WOODWIND_STANDALONE
int run_woodwind(int argc, char** argv) {
    if ((argc == 2 || argc == 3) && std::string_view(argv[1]) == "--verify-imported-ui") {
        try { return verify(argc == 3 ? argv[2] : nullptr); }
        catch (const std::exception& e) { std::cerr << e.what() << '\n'; return 1; }
    }
    pulp::format::StandaloneApp app([]() -> std::unique_ptr<pulp::format::Processor> {
        return std::make_unique<VellumWoodwind>();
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
#endif
