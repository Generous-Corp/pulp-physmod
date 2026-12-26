#import <Cocoa/Cocoa.h>

#include "trumpet_instrument.hpp"
#include <pulp/format/contract_editor_session.hpp>
#include <pulp/format/standalone.hpp>
#include "../ui/profile_application.hpp"
#include "../ui/profile_view_identity.hpp"

#include <chrono>
#include <cstdint>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <stdexcept>
#include <string_view>
#include <unordered_map>
#include <vector>

@interface TrumpetProfilePicker : NSPopUpButton
@property(nonatomic, copy) void (^onSelection)(NSInteger);
- (void)selectInstrument:(id)sender;
@end

@implementation TrumpetProfilePicker
- (void)selectInstrument:(id)sender {
    if (self.onSelection) self.onSelection(self.selectedTag);
}
@end

namespace {
using namespace pulp;
using examples::ProfileUpdate;
using examples::TrumpetProfile;

NSString* profile_bundle(TrumpetProfile profile) {
    const auto& entry = examples::trumpet_descriptors[static_cast<std::size_t>(profile)];
    return [[NSBundle bundleForClass:TrumpetProfilePicker.class] pathForResource:[NSString stringWithUTF8String:entry.resource] ofType:@"js"];
}

// Keep Piccolo last in the verifier so its fourth-valve check can run
// after the shared controls have been exercised on every loaded profile.
constexpr std::array brass_variants{TrumpetProfile::c, TrumpetProfile::flugelhorn_bb,
                                    TrumpetProfile::flugelhorn_eb, TrumpetProfile::piccolo,
                                    TrumpetProfile::horn_f, TrumpetProfile::horn_bb,
                                    TrumpetProfile::euphonium, TrumpetProfile::tuba_eb, TrumpetProfile::tuba_bass,
                                    TrumpetProfile::trombone_alto, TrumpetProfile::trombone_tenor,
                                    TrumpetProfile::trombone_tenor_bass, TrumpetProfile::trombone_bass,
                                    TrumpetProfile::trombone_double_bass};

bool has_variants() {
    return std::any_of(brass_variants.begin(), brass_variants.end(),
                       [](auto profile) { return profile_bundle(profile) != nil; });
}

class TrumpetEditor final : public examples::FixedDesignEditor {
public:
    TrumpetEditor(examples::TrumpetInstrument& instrument, format::ParamPort& params)
        : instrument_(&instrument), params_(params) {}

    bool supports_parent(format::NativeParentKind kind) const override {
        return kind == format::NativeParentKind::cocoa_view;
    }

    bool attach(const format::NativeParent& parent) override {
        if (!supports_parent(parent.kind) || !parent.handle || view_ || !instrument_) return false;
        auto* container = attach_canvas((__bridge NSView*)parent.handle);
        if (!mount_profile(container, instrument_->editor_profile())) {
            detach_canvas();
            return false;
        }
        if (instrument_->supports_profile_selection()) {
            picker_ = [[TrumpetProfilePicker alloc] initWithFrame:NSMakeRect(210,
                container.isFlipped ? 10 : 764, 156, 26) pullsDown:NO];
            picker_.target = picker_;
            picker_.action = @selector(selectInstrument:);
            const auto add_profile = [&](TrumpetProfile profile) {
                const auto& descriptor = examples::trumpet_descriptors[static_cast<std::size_t>(profile)];
                [picker_ addItemWithTitle:[NSString stringWithUTF8String:descriptor.name]];
                picker_.lastItem.tag = static_cast<NSInteger>(profile);
            };
            add_profile(TrumpetProfile::bb);
            for (const auto profile : brass_variants)
                if (profile_bundle(profile)) add_profile(profile);
            [picker_ setAccessibilityLabel:@"Brass model"];
            picker_.onSelection = ^(NSInteger selection) {
                const auto profile = static_cast<TrumpetProfile>(selection);
                if (profile != profile_ && !mount_profile(view_.superview, profile))
                    [picker_ selectItemWithTag:static_cast<NSInteger>(profile_)];
            };
            [picker_ selectItemWithTag:static_cast<NSInteger>(profile_)];
            [container addSubview:picker_];
        }
        return true;
    }

    void detach() override {
        remove_picker();
        lifetime_.reset();
        release_note();
        [view_ removeFromSuperview];
        view_ = nil;
        detach_canvas();
    }

    void invalidate() override {
        remove_picker();
        lifetime_.reset();
        instrument_ = nullptr;
        [view_ removeFromSuperview];
        view_ = nil;
        detach_canvas();
    }

    NSView* view() const { return view_; }
    int note() const { return note_; }
    float bend() const { return bend_; }
    bool has_picker() const { return picker_ != nil; }
    bool verify_selection(TrumpetProfile profile) {
        if (!picker_) return false;
        const examples::ProfileViewIdentity original(view_, picker_);
        if (![picker_ selectItemWithTag:static_cast<NSInteger>(profile)] ||
            ![picker_ sendAction:picker_.action to:picker_.target]) return false;
        return profile_ == profile && picker_.selectedTag == static_cast<NSInteger>(profile) &&
            original.preserved(view_, picker_);
    }

private:
    void remove_picker() {
        picker_.onSelection = nil;
        [picker_ removeFromSuperview];
        picker_ = nil;
    }

    void release_note() {
        if (instrument_ && note_ >= 0)
            instrument_->enqueue_editor_midi(midi::MidiEvent::note_off(0, note_, 0));
        note_ = -1;
    }

    struct ObserverState { bool mounted = false; std::string initial_model; };

    struct ProParameter { NSString* name; state::ParamID id; float default_value; };
    static auto pro_controls() {
        return std::to_array<ProParameter>({
            {@"Breath noise",27,0.25f}, {@"Lip tension",14,0.6f},
            {@"Overblow",29,0.3f}, {@"Bore",100,0.5f}, {@"Bell flare",19,0.55f},
            {@"Valve noise",31,0.2f}, {@"Half valve",23,0.0f}, {@"Mute type",26,0.0f},
            {@"Mute depth",28,0.5f}, {@"Distance",12,0.45f},
            {@"Bell direction",13,0.7f}, {@"Tail",90,0.55f}, {@"Room",91,0.4f},
            {@"Output level",7,0.7874016f},
        });
    }

    static constexpr state::ParamID easy_ids[]{1u, 22u, 20u, 5u};

    NSData* host_seed(NSString* path) const {
        NSData* bytes = [NSData dataWithContentsOfFile:[path stringByAppendingString:@".snapshot.json"]];
        if (!bytes) return nil;
        NSDictionary* envelope = [NSJSONSerialization JSONObjectWithData:bytes
            options:NSJSONReadingMutableContainers error:nil];
        NSMutableDictionary* state = envelope[@"state"];
        NSMutableDictionary* model = state[@"model"];
        if (!model) return nil;
        NSMutableDictionary* easy = model[@"parameters"];
        NSMutableDictionary* pro = model[@"proValues"];
        for (const auto id : easy_ids) easy[[@(id) stringValue]] = @(params_.get_normalized(id));
        const float hz = 3.0f + 6.0f * params_.get_normalized(76);
        easy[@"76"] = @(hz <= 5.0f ? (hz - 3.0f) / 4.0f : (hz - 1.0f) / 8.0f);
        for (const auto& control : pro_controls()) pro[control.name] = @(params_.get_normalized(control.id));
        pro[@"Attack"] = @(params_.get_normalized(16));
        model[@"pressure"] = @(params_.get_normalized(11));
        return [NSJSONSerialization dataWithJSONObject:@{
            @"protocol": envelope[@"protocol"], @"kind": @"model-seed",
            @"state": @{@"application_id": state[@"application_id"],
                       @"application_state_version": state[@"application_state_version"],
                       @"model": model}
        } options:0 error:nil];
    }

    bool mount_profile(NSView* container, TrumpetProfile profile) {
        NSString* path = profile_bundle(profile);
        if (!container || !path) return false;
        std::string_view initial;
        __attribute__((objc_precise_lifetime)) NSData* seed = nil;
#ifdef PHYSMOD_TRUMPET_AU
        const bool use_host_parameters = true;
#else
        const bool use_host_parameters = !instrument_->supports_profile_selection();
#endif
        if (use_host_parameters) {
            seed = host_seed(path);
            if (!seed) return false;
            initial = {static_cast<const char*>(seed.bytes), seed.length};
        }
        auto state = std::make_shared<ObserverState>();
        const std::weak_ptr<ObserverState> active = state;
        std::string error;
        auto* next = examples::load_profile_view(view_, path, initial,
            [this, active](std::string_view model) {
                if (const auto observer = active.lock()) {
                    if (observer->mounted) apply(model);
                    else {
                        apply(model, ProfileUpdate::validate);
                        observer->initial_model = model;
                    }
                }
            }, error);
        if (!next || state->initial_model.empty()) {
            std::cerr << error << '\n';
            return false;
        }
        finish_control_drag();
        lifetime_.reset();
        release_note();
        instrument_->select_editor_profile(profile);
        profile_ = profile;
        bend_ = 0.5f;
        state->mounted = true;
        last_model_values_.clear();
        apply(state->initial_model, use_host_parameters ? ProfileUpdate::preserve_host : ProfileUpdate::apply);
        state->initial_model.clear();
        lifetime_ = std::move(state);
        view_ = next;
        examples::attach_profile_view(container, view_, picker_);
        set_profile_window_title(examples::trumpet_descriptors[static_cast<std::size_t>(profile)].name);
        return true;
    }

    void apply(std::string_view json, ProfileUpdate update = ProfileUpdate::apply) {
        auto* data = [NSData dataWithBytes:json.data() length:json.size()];
        NSDictionary* envelope = [NSJSONSerialization JSONObjectWithData:data options:0 error:nil];
        NSDictionary* model = envelope[@"state"][@"model"];
        if (update != ProfileUpdate::validate) observe_control_drag(model);
        NSDictionary* values = model[@"parameters"];
        if (![values isKindOfClass:NSDictionary.class]) throw std::runtime_error("Invalid Trumpet model");
        const auto parameter = [&](state::ParamID id, NSNumber* value) {
            if (![value isKindOfClass:NSNumber.class] || !std::isfinite(value.floatValue) ||
                value.floatValue < 0 || value.floatValue > 1)
                throw std::runtime_error("Invalid Trumpet parameter");
            if (update == ProfileUpdate::validate) return;
            const float next = value.floatValue;
            const auto previous = last_model_values_.find(id);
            if (previous != last_model_values_.end() && previous->second == next) return;
            last_model_values_.insert_or_assign(id, next);
            if (update == ProfileUpdate::apply && params_.get_normalized(id) != next)
                set_control(params_, id, next);
        };
        for (const auto id : easy_ids)
            parameter(id, values[[@(id) stringValue]]);
        const float rate = [values[@"76"] floatValue];
        const float hertz = rate <= 0.5f ? 3.0f + 4.0f * rate : 1.0f + 8.0f * rate;
        parameter(76, @((hertz - 3.0f) / 6.0f));
        const bool blowing = [model[@"blowing"] boolValue];
        parameter(11, (blowing ? model[@"stagePressure"] : nil) ?: model[@"pressure"]);
        NSDictionary* pro = model[@"proValues"];
        for (const auto& control : pro_controls())
            parameter(control.id, pro[control.name] ?: @(control.default_value));
        NSString* articulation = model[@"articulation"];
        parameter(16, pro[@"Attack"] ?: ([articulation isEqualToString:@"Legato"] ? @0.0 : @0.35));
        parameter(88, [articulation isEqualToString:@"Fall"] ? @0.25 :
            [articulation isEqualToString:@"Doit"] ? @0.75 : @0.5);
        const int next = examples::wind_note(model[@"note"]);
        if (update == ProfileUpdate::validate) return;
        const float bend = [model[@"bend"] floatValue];
        if (std::isfinite(bend) && bend >= 0 && bend <= 1 && bend != bend_) {
            bend_ = bend;
            instrument_->enqueue_editor_midi(midi::MidiEvent::pitch_bend(
                0, static_cast<std::uint16_t>(std::lround(bend * 16383.0f))));
        }
        if (next == note_) return;
        // Send the new note before releasing the previous one so the PMS
        // monophonic voice uses its legato transition on a moving breath gesture.
        if (next >= 0) instrument_->enqueue_editor_midi(midi::MidiEvent::note_on(0, next, 100));
        if (note_ >= 0) instrument_->enqueue_editor_midi(midi::MidiEvent::note_off(0, note_, 0));
        note_ = next;
    }

    examples::TrumpetInstrument* instrument_;
    format::ParamPort& params_;
    std::unordered_map<state::ParamID, float> last_model_values_;
    NSView* view_ = nil;
    std::shared_ptr<ObserverState> lifetime_;
    TrumpetProfile profile_ = TrumpetProfile::bb;
    TrumpetProfilePicker* picker_ = nil;
    int note_ = -1;
    float bend_ = 0.5f;
};

class TrumpetEditorFactory final : public format::EditorFactory {
public:
    bool supports(format::EditorRole role) const override { return role == format::EditorRole::editor; }
    std::unique_ptr<format::Editor> create(format::Processor& processor,
        format::EditorContext& context, format::EditorRole role) override {
        if (!supports(role)) return nullptr;
        return std::make_unique<TrumpetEditor>(
            static_cast<examples::TrumpetInstrument&>(processor), context.params());
    }
};

#ifdef PHYSMOD_TRUMPET_STANDALONE
class VellumTrumpet final : public examples::TrumpetInstrument {
public:
    VellumTrumpet() : TrumpetInstrument(TrumpetProfile::bb, has_variants()) {}
    format::EditorFactory* editor_factory() override { return &factory_; }
private:
    TrumpetEditorFactory factory_;
};

int verify_trumpet(const char* evidence_directory) {
    @autoreleasepool {
        [NSApplication sharedApplication];
        VellumTrumpet processor;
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
            throw std::runtime_error("Could not mount the native Trumpet editor");
        auto& editor = static_cast<TrumpetEditor&>(*session->editor());

        using Clock = std::chrono::steady_clock;
        struct TraceSlice { const char* name; std::int64_t start_us; std::int64_t duration_us; };
        std::vector<TraceSlice> trace;
        const auto trace_epoch = Clock::now();
        const auto pointer = [&](vellum::app_host::PointerPhase phase, float x, float y) {
            const auto start = Clock::now();
            std::string error;
            if (!vellum::app_host::dispatch_application_pointer(editor.view(), phase, x, y, error))
                throw std::runtime_error(error);
            const auto micros = [](auto duration) {
                return std::chrono::duration_cast<std::chrono::microseconds>(duration).count();
            };
            const auto name = phase == vellum::app_host::PointerPhase::down ? "pointerDown"
                : phase == vellum::app_host::PointerPhase::move ? "pointerDrag" : "pointerUp";
            trace.push_back({name, micros(start - trace_epoch), micros(Clock::now() - start)});
        };
        if (evidence_directory) std::filesystem::create_directories(evidence_directory);
        const auto capture = [&](const char* name = nullptr) {
            std::vector<std::uint8_t> png;
            std::string error;
            if (!vellum::app_host::capture_application_view(editor.view(), png, error))
                throw std::runtime_error(error);
            if (name && evidence_directory) {
                std::ofstream image(std::filesystem::path(evidence_directory) / name, std::ios::binary);
                image.write(reinterpret_cast<const char*>(png.data()), static_cast<std::streamsize>(png.size()));
                if (!image) throw std::runtime_error("Could not write Trumpet evidence frame");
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
                for (float sample : left) {
                    if (!std::isfinite(sample)) throw std::runtime_error("Non-finite Trumpet audio");
                    peak = std::max(peak, std::abs(sample));
                }
            }
            return peak;
        };
        using Phase = vellum::app_host::PointerPhase;
        const auto idle = capture("easy.png");
        pointer(Phase::down, 89, 570);
        pointer(Phase::move, 89, 530);
        pointer(Phase::up, 89, 530);
        if (std::abs(params.get_normalized(1) - 0.42f) > 0.001f || capture() == idle)
            throw std::runtime_error("Trumpet vibrato knob did not change");
        const auto after_knob = capture();
        pointer(Phase::down, 572, 179);
        pointer(Phase::up, 572, 179);
        if (editor.note() >= 0 || capture() == after_knob)
            throw std::runtime_error("Trumpet valve did not move independently of note-on");
        pointer(Phase::down, 1066, 280);
        pointer(Phase::up, 1066, 280);
        if (std::abs(params.get_normalized(26) - 0.125f) > 0.001f)
            throw std::runtime_error("Bell click did not select straight mute");
        pointer(Phase::down, 760, 285);
        const int initial_note = editor.note();
        const auto held_peak = render(48);
        pointer(Phase::move, 760, 150);
        if (initial_note < 0 || editor.note() <= initial_note || held_peak <= 0.001f)
            throw std::runtime_error("Trumpet breath gesture did not play and change partials");
        pointer(Phase::up, 760, 150);
        if (editor.note() >= 0) throw std::runtime_error("Trumpet breath note stuck");
        render(256);
        if (render(8) >= 0.001f) throw std::runtime_error("Trumpet did not return to silence");
        const auto key = [&](NSEventType type) {
            return [NSEvent keyEventWithType:type location:NSZeroPoint modifierFlags:0 timestamp:0
                windowNumber:window.windowNumber context:nil characters:@"a"
                charactersIgnoringModifiers:@"a" isARepeat:NO keyCode:0];
        };
        [editor.view() keyDown:key(NSEventTypeKeyDown)];
        if (editor.note() != 60 || render(48) <= 0.001f)
            throw std::runtime_error("Trumpet QWERTY note did not sound");
        const auto before_pedal = capture();
        pointer(Phase::down, 106, 740);
        pointer(Phase::move, 106, 700);
        pointer(Phase::up, 106, 700);
        if (params.get_normalized(11) < 0.7f || params.get_normalized(11) > 0.75f ||
            capture() == before_pedal || editor.note() != 60)
            throw std::runtime_error("Trumpet breath pedal did not change pressure on the held note");
        pointer(Phase::down, 32, 725);
        pointer(Phase::move, 32, 683);
        if (editor.bend() < 0.75f) throw std::runtime_error("Trumpet pitch wheel did not move");
        pointer(Phase::up, 32, 683);
        if (editor.bend() != 0.5f) throw std::runtime_error("Trumpet pitch wheel did not center");
        [editor.view() keyUp:key(NSEventTypeKeyUp)];
        if (editor.note() >= 0) throw std::runtime_error("Trumpet QWERTY note stuck");
        pointer(Phase::down, 509, 765);
        if (editor.note() < 0 || render(48) <= 0.001f)
            throw std::runtime_error("Trumpet mouse key did not sound");
        pointer(Phase::up, 509, 765);
        if (editor.note() >= 0) throw std::runtime_error("Trumpet mouse key stuck");
        const auto click = [&](float x, float y) {
            pointer(Phase::down, x, y);
            pointer(Phase::up, x, y);
        };
        const auto verify_studio = [&](std::string_view prefix) {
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
            click(1000, 596);
            const auto fall = capture((std::string(prefix) + "fall-articulation.png").c_str());
            if (std::abs(params.get_normalized(88) - 0.25f) > 0.001f)
                throw std::runtime_error("Trumpet Fall articulation did not update its parameter");
            click(875, 596);
            const auto easy = capture((std::string(prefix) + "tongued-articulation.png").c_str());
            if (std::abs(params.get_normalized(88) - 0.5f) > 0.001f || easy == fall)
                throw std::runtime_error("Trumpet Tongued articulation did not update parameter and paint");
            click(581, 580);
            if (capture() == easy) throw std::runtime_error("Trumpet Add control did not open Pro Studio");
            struct StudioTab {
                float x;
                const char* filename;
                std::array<unsigned, 5> params;
            };
            for (const auto& tab : {
                StudioTab{80,"pro-breath.png",{27,16,14,29}},
                StudioTab{143,"pro-tube.png",{100,19,31,23}},
                StudioTab{203,"pro-mute.png",{26,28,0,0}},
                StudioTab{266,"pro-space.png",{91,12,13,90,7}},
            }) {
                click(tab.x, 579);
                auto current = capture((std::string(prefix) + tab.filename).c_str());
                for (std::size_t row = 0; row < tab.params.size(); ++row) {
                    const auto id = tab.params[row];
                    if (!id) continue;
                    const float x = row % 2 ? 850 : 229;
                    const float y = 626 + 46 * (row / 2);
                    pointer(Phase::down, x, y);
                    pointer(Phase::move, x + 211, y);
                    pointer(Phase::up, x + 211, y);
                    const float value = params.get_normalized(id);
                    const auto moved = capture();
                    if (value < 0.8f || value > 0.87f || moved == current)
                        throw std::runtime_error("Trumpet Pro slider did not update paint and parameter " + std::to_string(id));
                    current = moved;
                }
            }
            if (prefix.empty()) {
                const auto level_peak = [&](float level) {
                    click(207 + 279 * level, 718);
                    if (std::abs(params.get_normalized(7) - level) > 0.005f)
                        throw std::runtime_error("Trumpet Output level slider missed the processor");
                    processor.prepare(prepare);
                    processor.enqueue_editor_midi(midi::MidiEvent::note_on(0, 57, 100));
                    const auto peak = render(40);
                    processor.enqueue_editor_midi(midi::MidiEvent::note_off(0, 57, 0));
                    render(4);
                    return peak;
                };
                const auto quiet = level_peak(0.2f);
                const auto loud = level_peak(0.8f);
                if (quiet < 0.001f || loud < quiet * 3.0f || loud > quiet * 5.0f)
                    throw std::runtime_error("Trumpet Output level did not scale the rendered audio");
                std::cout << "Output level sweep peaks " << quiet << " and " << loud << '\n';
            }
            click(604, 718);
            click(1142, 26);
            const auto level_pinned = capture((std::string(prefix) + "output-level-pinned.png").c_str());
            const float previous_level = params.get_normalized(7);
            pointer(Phase::down, 588, 570);
            pointer(Phase::move, 588, 610);
            pointer(Phase::up, 588, 610);
            if (std::abs(params.get_normalized(7) - (previous_level - 0.2f)) > 0.005f ||
                capture() == level_pinned)
                throw std::runtime_error("Pinned Output level did not change its processor parameter and frame");
            click(1212, 26);
            click(266, 579);
            click(604, 718);
            click(207 + 279 * 0.7874016f, 718);
            click(80, 579);
            click(604, 626);
            click(1225, 626);
            click(604, 672);
            click(1225, 672); // At the authored three-pin limit.
            click(1142, 26);
            const auto pinned = capture((std::string(prefix) + "pinned.png").c_str());
            if (pinned == easy) throw std::runtime_error("Trumpet pins did not appear in Easy");
            const float old_noise = params.get_normalized(27);
            pointer(Phase::down, 588, 570);
            pointer(Phase::move, 588, 613);
            pointer(Phase::up, 588, 613);
            if (std::abs(params.get_normalized(27) - (old_noise - 43.0f / 200.0f)) > 0.002f ||
                capture((std::string(prefix) + "pinned-after-drag.png").c_str()) == pinned)
                throw std::runtime_error("Pinned Breath Noise did not reach the processor");
            click(1212, 26);
            click(604, 626);
            click(1225, 626);
            click(604, 672);
            click(1142, 26);
            if (capture((std::string(prefix) + "easy-unpinned.png").c_str()) == pinned)
                throw std::runtime_error("Trumpet controls did not unpin");
        };
        verify_studio("");
        if (editor.has_picker()) {
            auto before = capture();
            [editor.view() keyDown:key(NSEventTypeKeyDown)];
            if (render(32) <= 0.001f) throw std::runtime_error("Profile switch needs a sounding note");
            for (const auto profile : brass_variants) {
                if (!profile_bundle(profile)) continue;
                pointer(Phase::down, 89, 570);
                pointer(Phase::move, 89, params.get_normalized(1) < 0.5f ? 550 : 590);
                if (!params.gesture_open(1) || params.open_gesture_count() != 1)
                    throw std::runtime_error("Brass switch needs an active knob gesture");
                const auto& info = examples::trumpet_descriptors[static_cast<std::size_t>(profile)];
                if (!editor.verify_selection(profile) || editor.note() >= 0 || render(2) > 0.001f)
                    throw std::runtime_error("The previous Trumpet voice survived a profile switch");
                if (params.open_gesture_count())
                    throw std::runtime_error("Brass switch left an edit open");
                const float loaded_vibrato = params.get_normalized(1);
                pointer(Phase::move, 89, 520);
                pointer(Phase::up, 89, 520);
                if (params.open_gesture_count() || params.get_normalized(1) != loaded_vibrato)
                    throw std::runtime_error("A stale drag changed the new brass profile");
                if (![window.title isEqual:[NSString stringWithFormat:@"%s — Standalone", info.name]])
                    throw std::runtime_error("Standalone title did not follow the brass profile");
                const auto frame = capture((std::string(info.resource) + ".png").c_str());
                if (frame == before) throw std::runtime_error("Trumpet profile did not change the plate");
                before = frame;
                verify_studio(std::string(info.resource) + "-");
                if (profile == TrumpetProfile::horn_f || profile == TrumpetProfile::horn_bb) {
                    pointer(Phase::down, 760, 285);
                    const int open_note = editor.note();
                    pointer(Phase::up, 760, 285);
                    const auto before_rotor = capture();
                    click(profile == TrumpetProfile::horn_f ? 539 : 527, 292);
                    const auto rotor = capture((std::string(info.resource) + "-rotor.png").c_str());
                    if (open_note < 0 || editor.note() >= 0 || rotor == before_rotor)
                        throw std::runtime_error("Horn rotor did not toggle independently of note-on");
                    pointer(Phase::down, 760, 285);
                    if (editor.note() != open_note - 2 || render(40) <= 0.001f)
                        throw std::runtime_error("Horn rotor did not lower the stage note by a whole tone");
                    pointer(Phase::up, 760, 285);
                    if (editor.note() >= 0) throw std::runtime_error("Horn stage note survived release");
                    if (profile == TrumpetProfile::horn_bb) {
                        click(527, 292);
                        click(642, 292);
                        capture("french-horn-bb-attachment.png");
                        pointer(Phase::down, 760, 285);
                        if (editor.note() != open_note - 5 || render(40) <= 0.001f)
                            throw std::runtime_error("B-flat horn attachment did not lower the stage note a fourth");
                        pointer(Phase::up, 760, 285);
                    }
                }
                if (profile == TrumpetProfile::euphonium || profile == TrumpetProfile::tuba_eb ||
                    profile == TrumpetProfile::tuba_bass) {
                    // The Pro slider check leaves a mute selected.
                    click(700, 142);
                    if (editor.note() >= 0 || params.get_normalized(26) != 0.0f)
                        throw std::runtime_error("Upright bell did not clear the selected Pro mute");
                    click(700, 142);
                    if (editor.note() >= 0 || std::abs(params.get_normalized(26) - 0.125f) > 0.001f)
                        throw std::runtime_error("Upright bell did not toggle mute independently of note-on");
                    capture((std::string(info.resource) + "-mute.png").c_str());
                    click(700, 142);
                    pointer(Phase::down, 760, 285);
                    const int open_note = editor.note();
                    pointer(Phase::up, 760, 285);
                    const float fourth_x = profile == TrumpetProfile::euphonium ? 673 :
                        profile == TrumpetProfile::tuba_eb ? 669 : 656;
                    const float fourth_y = profile == TrumpetProfile::tuba_bass ? 306 : 232;
                    click(fourth_x, fourth_y);
                    capture((std::string(info.resource) + "-fourth-valve.png").c_str());
                    pointer(Phase::down, 760, 285);
                    if (open_note < 0 || editor.note() != open_note - 5 || render(40) <= 0.001f)
                        throw std::runtime_error("Low brass fourth valve did not lower the stage note a fourth");
                    pointer(Phase::up, 760, 285);
                    if (editor.note() >= 0) throw std::runtime_error("Low brass stage note survived release");
                }
                if (profile >= TrumpetProfile::trombone_alto) {
                    // Restore open bell after exercising the Pro mute setting.
                    click(700, 235);
                    if (editor.note() >= 0 || params.get_normalized(26) != 0.0f)
                        throw std::runtime_error("Trombone bell did not clear the selected Pro mute");
                    if (profile >= TrumpetProfile::trombone_tenor_bass) {
                        pointer(Phase::down, 700, 335);
                        const int open_note = editor.note();
                        pointer(Phase::up, 700, 335);
                        const float rotor_y = profile == TrumpetProfile::trombone_double_bass ? 359 : 353;
                        click(340, rotor_y);
                        if (editor.note() >= 0)
                            throw std::runtime_error("Trombone attachment triggered a stage note");
                        pointer(Phase::down, 700, 335);
                        const int interval = profile == TrumpetProfile::trombone_double_bass ? 3 : 5;
                        if (open_note < 0 || editor.note() != open_note - interval)
                            throw std::runtime_error("Trombone attachment did not lower the stage note");
                        pointer(Phase::up, 700, 335);
                        click(340, rotor_y);
                    }
                    const float x = profile == TrumpetProfile::trombone_alto ? 714 :
                        profile == TrumpetProfile::trombone_double_bass ? 806 : 794;
                    const auto pedal_pressure = params.get_normalized(11);
                    const auto retracted = capture();
                    pointer(Phase::down, x, 335);
                    const int start_note = editor.note();
                    const auto initial_slide = capture();
                    pointer(Phase::move, x + 210, 335);
                    const auto extended = capture((std::string(info.resource) + "-slide.png").c_str());
                    if (start_note < 0 || editor.note() != start_note - 6 ||
                        extended == initial_slide || render(64) <= 0.001f)
                        throw std::runtime_error("Trombone slide did not move and sound through six semitones");
                    pointer(Phase::up, x + 210, 335);
                    if (editor.note() >= 0) throw std::runtime_error("Trombone slide note survived release");
                    if (params.get_normalized(11) != pedal_pressure)
                        throw std::runtime_error("Trombone slide changed the keyboard breath setting");
                    const auto resting_extended = capture(
                        (std::string(info.resource) + "-slide-extended-resting.png").c_str());
                    if (resting_extended == retracted)
                        throw std::runtime_error("Trombone slide artwork did not stay extended after release");
                }
                [editor.view() keyDown:key(NSEventTypeKeyDown)];
                const auto peak = render(40);
                if (editor.note() != info.editor_keyboard_note || peak <= 0.001f)
                    throw std::runtime_error(std::string(info.name) + " keyboard: expected MIDI " +
                        std::to_string(info.editor_keyboard_note) + ", got " +
                        std::to_string(editor.note()) + ", peak " + std::to_string(peak));
                std::cout << info.name << " profile passed 15 Pro sliders, pin editing and playback at peak " << peak << '\n';
            }
            [editor.view() keyUp:key(NSEventTypeKeyUp)];
            if (profile_bundle(TrumpetProfile::piccolo)) {
                if (!editor.verify_selection(TrumpetProfile::piccolo))
                    throw std::runtime_error("Could not remount Piccolo for fourth valve verification");
                const auto open_frame = capture();
                pointer(Phase::down, 760, 285);
                const int open_note = editor.note();
                pointer(Phase::up, 760, 285);
                click(653, 191);
                const auto fourth = capture("piccolo-fourth-valve.png");
                pointer(Phase::down, 760, 285);
                if (fourth == open_frame || editor.note() != open_note - 5 || render(40) <= 0.001f)
                    throw std::runtime_error("Piccolo's fourth valve did not lower the note a fourth");
                pointer(Phase::up, 760, 285);
                if (editor.note() >= 0) throw std::runtime_error("Piccolo stage note survived release");
            }
            if (!editor.verify_selection(TrumpetProfile::bb) || render(2) > 0.001f)
                throw std::runtime_error("Could not return safely to B-flat Trumpet");
            std::cout << "Piccolo fourth valve lowered the stage note by five semitones\n";
        }
        if (evidence_directory) {
            std::ofstream timing(std::filesystem::path(evidence_directory) / "perfetto-interaction.json");
            timing << "{\"traceEvents\":[";
            const char* separator = "";
            for (const auto& slice : trace) {
                timing << separator << "{\"name\":\"" << slice.name
                       << "\",\"cat\":\"Trumpet verifier\",\"ph\":\"X\",\"pid\":1,\"tid\":1,\"ts\":"
                       << slice.start_us << ",\"dur\":" << slice.duration_us << '}';
                separator = ",";
            }
            timing << "]}\n";
            if (!timing) throw std::runtime_error("Could not write Trumpet interaction trace");
        }
        std::cout << "Native knob, valve, mute, pitch wheel and breath pedal respond; breath note " << initial_note
                  << " sounded at peak " << held_peak << "; mouse and QWERTY notes released; "
                  << "all 15 Pro sliders updated their parameters; pin drag and removal passed\n";
        return 0;
    }
}
#endif
} // namespace

pulp::format::EditorFactory* pulp::examples::trumpet_editor_factory() {
    static TrumpetEditorFactory factory;
    return &factory;
}

#ifdef PHYSMOD_TRUMPET_STANDALONE
int run_trumpet(int argc, char** argv) {
    if ((argc == 2 || argc == 3) && std::string_view(argv[1]) == "--verify-imported-ui") {
        try { return verify_trumpet(argc == 3 ? argv[2] : nullptr); }
        catch (const std::exception& error) { std::cerr << error.what() << '\n'; return 1; }
    }
    pulp::format::StandaloneApp app([]() -> std::unique_ptr<pulp::format::Processor> {
        return std::make_unique<VellumTrumpet>();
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
