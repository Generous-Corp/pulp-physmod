#import <Cocoa/Cocoa.h>

#include "prepared_piano.hpp"
#include <pulp/format/contract_editor_session.hpp>
#include <pulp/format/standalone.hpp>
#include <vellum/app_host/application_host.hpp>
#include "../ui/fixed_design_editor.hpp"
#include "../ui/verify_preset_strip.hpp"

#include <bitset>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <stdexcept>

@interface PreparedPianoResourceAnchor : NSObject
@end
@implementation PreparedPianoResourceAnchor
@end

namespace {
using namespace pulp;
using examples::PreparedPiano;

NSString* prepared_piano_layout_path() {
    NSURL* support = [NSFileManager.defaultManager URLsForDirectory:NSApplicationSupportDirectory
        inDomains:NSUserDomainMask].firstObject;
    return [support URLByAppendingPathComponent:@"Pulp/PreparedPiano/layout.json"].path;
}

bool unit_number(id value) {
    return [value isKindOfClass:NSNumber.class] && std::isfinite([value doubleValue]) &&
        [value doubleValue] >= 0 && [value doubleValue] <= 1;
}

NSDictionary* read_layout(NSString* path) {
    if (!path) return nil;
    NSDictionary* info = [NSFileManager.defaultManager attributesOfItemAtPath:path error:nil];
    if (![info[NSFileType] isEqual:NSFileTypeRegular] || [info[NSFileSize] unsignedIntegerValue] > 16384)
        return nil;
    NSData* data = [NSData dataWithContentsOfFile:path];
    id value = data ? [NSJSONSerialization JSONObjectWithData:data options:0 error:nil] : nil;
    if (![value isKindOfClass:NSDictionary.class] ||
        (![value[@"version"] isEqual:@1] && ![value[@"version"] isEqual:@2])) return nil;
    return value;
}

std::string restore_layout(NSDictionary* layout) {
    if (!layout || !unit_number(layout[@"hammer"]) || !unit_number(layout[@"strength"]) ||
        ![layout[@"positions"] isKindOfClass:NSDictionary.class]) return {};
    NSString* seed = [[NSBundle bundleForClass:PreparedPianoResourceAnchor.class] pathForResource:@"prepared-studio.snapshot" ofType:@"json"];
    NSData* data = seed ? [NSData dataWithContentsOfFile:seed] : nil;
    if (!data) return {};
    NSMutableDictionary* snapshot = [NSJSONSerialization JSONObjectWithData:data
        options:NSJSONReadingMutableContainers error:nil];
    NSMutableDictionary* model = snapshot[@"state"][@"model"];
    for (NSString* key in @[@"hammer", @"strength"]) model[key] = layout[key];
    id saved_pins = layout[@"pins"];
    NSMutableArray* pins = [NSMutableArray array];
    if ([saved_pins isKindOfClass:NSArray.class]) {
        for (id field in saved_pins) {
            if ([model[@"pinFields"] containsObject:field] && ![pins containsObject:field])
                [pins addObject:field];
            if (pins.count == 3) break;
        }
    } else if ([layout[@"hammerPinned"] isKindOfClass:NSNumber.class] && [layout[@"hammerPinned"] boolValue]) {
        [pins addObject:@"hammer"];
    }
    model[@"pins"] = pins;
    for (NSString* key in @[@"strikePoint", @"velocityCurve", @"boltMass", @"rattle", @"rubberDamping", @"inharmonicity"])
        if (unit_number(layout[key])) model[key] = layout[key];
    model[@"openMix"] = unit_number(layout[@"openMix"]) ? layout[@"openMix"] : @0;
    model[@"keyNoise"] = unit_number(layout[@"keyNoise"]) ? layout[@"keyNoise"] : @0;
    for (NSString* key in @[@"micDistance", @"stereoWidth"])
        model[key] = unit_number(layout[key]) ? layout[key] : @0;
    model[@"room"] = unit_number(layout[@"room"]) ? layout[@"room"] : @0;
    if (unit_number(layout[@"tail"])) model[@"tail"] = layout[@"tail"];
    if (unit_number(layout[@"lid"])) model[@"lid"] = layout[@"lid"];
    model[@"unisonDetune"] = unit_number(layout[@"unisonDetune"]) ? layout[@"unisonDetune"] : @0;
    model[@"duplex"] = unit_number(layout[@"duplex"]) ? layout[@"duplex"] : @0;
    model[@"sympathetic"] = unit_number(layout[@"sympathetic"]) ? layout[@"sympathetic"] : @0;
    if (unit_number(layout[@"softPedal"])) model[@"softPedal"] = layout[@"softPedal"];
    NSNumber* base = layout[@"base"];
    if (base && [@[@24, @36, @48, @60] containsObject:base])
        model[@"base"] = base;
    NSDictionary* positions = layout[@"positions"];
    if ([layout[@"version"] isEqual:@2] && [layout[@"materials"] isKindOfClass:NSDictionary.class]) {
        NSDictionary* material_types = @{@"Bolt": @0, @"Screw": @2, @"Rubber": @1, @"Felt": @1};
        NSMutableArray* restored = [NSMutableArray array];
        NSArray* courses = model[@"courses"];
        NSDictionary* materials = layout[@"materials"];
        for (NSUInteger index = 0; index < courses.count; ++index) {
            NSNumber* note = courses[index];
            NSString* key = note.stringValue;
            NSNumber* position = positions[key];
            id material = materials[key];
            NSNumber* type = [material isKindOfClass:NSString.class] ? material_types[material] : nil;
            if (type && unit_number(position) && position.doubleValue >= 0.08 && position.doubleValue <= 0.92)
                [restored addObject:@{@"course": @(index), @"note": note, @"position": position,
                    @"material": material, @"type": type}];
        }
        model[@"preparations"] = restored;
    } else {
        for (NSMutableDictionary* prep in model[@"preparations"]) {
            NSNumber* position = positions[[prep[@"note"] stringValue]];
            if (unit_number(position) && position.doubleValue >= 0.08 && position.doubleValue <= 0.92)
                prep[@"position"] = position;
        }
    }
    NSData* state = [NSJSONSerialization dataWithJSONObject:snapshot options:0 error:nil];
    return state.length > 0 ? std::string(static_cast<const char*>(state.bytes), state.length) : std::string{};
}

class PreparedPianoEditor final : public examples::FixedDesignEditor {
public:
    PreparedPianoEditor(PreparedPiano& instrument, format::ParamPort& params, NSString* layout_path)
        : instrument_(&instrument), params_(params), layout_path_(layout_path) {}

    bool supports_parent(format::NativeParentKind kind) const override {
        return kind == format::NativeParentKind::cocoa_view;
    }

    bool attach(const format::NativeParent& parent) override {
        if (!supports_parent(parent.kind) || !parent.handle || !instrument_ || view_) return false;
        NSString* bundle = [[NSBundle bundleForClass:PreparedPianoResourceAnchor.class] pathForResource:@"prepared-studio" ofType:@"js"];
        if (!bundle) return false;
        auto lifetime = std::make_shared<bool>(true);
        std::weak_ptr<bool> active = lifetime;
        std::string error;
        saved_layout_ = read_layout(layout_path_);
#ifdef PHYSMOD_HOSTED_VELLUM
        const std::string initial_state = host_seed();
        if (initial_state.empty()) return false;
#else
        const std::string initial_state = restore_layout(saved_layout_);
#endif
        view_ = vellum::app_host::create_application_view(NSMakeRect(0, 0, 1280, 800),
            bundle.fileSystemRepresentation, initial_state, [this, active](std::string_view json) {
                if (active.lock()) apply(json);
            }, error);
        if (!view_) {
            std::cerr << error << '\n';
            return false;
        }
        lifetime_ = std::move(lifetime);
        NSView* container = attach_canvas((__bridge NSView*)parent.handle);
        [container addSubview:view_];
        [container.window makeFirstResponder:view_];
        return true;
    }

    void detach() override {
        if (instrument_ && view_) {
            release_notes({});
            if (sustain_) instrument_->enqueue_editor_midi(midi::MidiEvent::cc(0, 64, 0));
            if (bend_ != 8192) instrument_->enqueue_editor_midi(midi::MidiEvent::pitch_bend(0, 8192));
            if (modulation_ != 0) instrument_->enqueue_editor_midi(midi::MidiEvent::cc(0, 1, 0));
        }
        sustain_ = false;
        bend_ = 8192;
        modulation_ = 0;
        lifetime_.reset();
        [view_ removeFromSuperview];
        view_ = nil;
        detach_canvas();
        strike_ = 0;
        hammer_ = strength_ = strike_point_ = velocity_curve_ = -1.0f;
        bolt_mass_ = rattle_ = rubber_damping_ = open_mix_ = inharmonicity_ = key_noise_ = -1.0f;
        mic_distance_ = stereo_width_ = room_ = tail_ = lid_ = soft_pedal_ = unison_detune_ = duplex_ = sympathetic_ = -1.0f;
    }

    void invalidate() override { detach(); instrument_ = nullptr; }

    NSView* view() const { return view_; }
    int last_note() const { return last_note_; }
    unsigned long long strike() const { return strike_; }

private:
    void release_notes(const std::bitset<128>& next) {
        const auto released = held_ & ~next;
        if (released.any())
            for (std::size_t note = 0; note < held_.size(); ++note)
                if (released.test(note))
                    instrument_->enqueue_editor_midi(midi::MidiEvent::note_off(0, static_cast<std::uint8_t>(note)));
        held_ = next;
    }

    void save_layout(NSDictionary* model) {
        if (!layout_path_ || model[@"dragging"] != NSNull.null || model[@"dial"] != NSNull.null)
            return;
        NSMutableDictionary* positions = [NSMutableDictionary dictionary];
        NSMutableDictionary* materials = [NSMutableDictionary dictionary];
        for (NSDictionary* prep in model[@"preparations"]) {
            NSString* note = [prep[@"note"] stringValue];
            positions[note] = prep[@"position"];
            materials[note] = prep[@"material"];
        }
        NSDictionary* layout = @{@"version": @2, @"hammer": model[@"hammer"],
            @"strength": model[@"strength"], @"pins": model[@"pins"],
            @"positions": positions, @"materials": materials, @"base": model[@"base"],
            @"strikePoint": model[@"strikePoint"], @"velocityCurve": model[@"velocityCurve"],
            @"boltMass": model[@"boltMass"], @"rattle": model[@"rattle"], @"rubberDamping": model[@"rubberDamping"], @"openMix": model[@"openMix"],
            @"inharmonicity": model[@"inharmonicity"], @"keyNoise": model[@"keyNoise"], @"micDistance": model[@"micDistance"], @"stereoWidth": model[@"stereoWidth"],
            @"room": model[@"room"], @"tail": model[@"tail"], @"lid": model[@"lid"],
            @"softPedal": model[@"softPedal"], @"unisonDetune": model[@"unisonDetune"],
            @"duplex": model[@"duplex"], @"sympathetic": model[@"sympathetic"]};
        if ([saved_layout_ isEqualToDictionary:layout]) return;
        NSData* data = [NSJSONSerialization dataWithJSONObject:layout options:0 error:nil];
        NSError* error = nil;
        if ([NSFileManager.defaultManager createDirectoryAtPath:layout_path_.stringByDeletingLastPathComponent
            withIntermediateDirectories:YES attributes:nil error:&error] &&
            [data writeToFile:layout_path_ options:NSDataWritingAtomic error:&error]) {
            saved_layout_ = layout;
        } else {
            NSLog(@"Prepared Piano layout save failed: %@", error);
        }
    }

    void for_each_parameter(const auto& parameter) {
        parameter(@"hammer", examples::kPrepTone, hammer_);
        parameter(@"strength", examples::kPrepStrength, strength_);
        parameter(@"strikePoint", examples::kPrepStrikePoint, strike_point_);
        parameter(@"velocityCurve", examples::kPrepVelocityCurve, velocity_curve_);
        parameter(@"boltMass", examples::kPrepBoltMass, bolt_mass_);
        parameter(@"rattle", examples::kPrepRattle, rattle_);
        parameter(@"rubberDamping", examples::kPrepRubberDamping, rubber_damping_);
        parameter(@"openMix", examples::kPrepOpenMix, open_mix_);
        parameter(@"inharmonicity", examples::kPrepInharmonicity, inharmonicity_);
        parameter(@"keyNoise", examples::kPrepKeyNoise, key_noise_);
        parameter(@"micDistance", examples::kPrepMicDistance, mic_distance_);
        parameter(@"stereoWidth", examples::kPrepStereoWidth, stereo_width_);
        parameter(@"room", examples::kPrepRoom, room_);
        parameter(@"tail", examples::kPrepTail, tail_);
        parameter(@"lid", examples::kPrepLid, lid_);
        parameter(@"softPedal", examples::kPrepSoftPedal, soft_pedal_);
        parameter(@"unisonDetune", examples::kPrepUnisonDetune, unison_detune_);
        parameter(@"duplex", examples::kPrepDuplex, duplex_);
        parameter(@"sympathetic", examples::kPrepSympathetic, sympathetic_);
    }

#ifdef PHYSMOD_HOSTED_VELLUM
    std::string host_seed() {
        NSBundle* bundle = [NSBundle bundleForClass:PreparedPianoResourceAnchor.class];
        NSString* path = [bundle pathForResource:@"prepared-studio.snapshot" ofType:@"json"];
        NSData* bytes = path ? [NSData dataWithContentsOfFile:path] : nil;
        if (!bytes) return {};
        NSDictionary* envelope = [NSJSONSerialization JSONObjectWithData:bytes
            options:NSJSONReadingMutableContainers error:nil];
        NSMutableDictionary* model = envelope[@"state"][@"model"];
        if (!model) return {};
        for_each_parameter([&](NSString* key, state::ParamID id, float& previous) {
            previous = params_.get_normalized(id);
            model[key] = @(previous);
        });
        NSData* state = [NSJSONSerialization dataWithJSONObject:envelope options:0 error:nil];
        return state.length ? std::string(static_cast<const char*>(state.bytes), state.length) : std::string{};
    }
#endif

    void apply(std::string_view json) {
        NSData* data = [NSData dataWithBytes:json.data() length:json.size()];
        NSDictionary* envelope = [NSJSONSerialization JSONObjectWithData:data options:0 error:nil];
        NSDictionary* model = envelope[@"state"][@"model"];
        observe_control_drag(model);
        const auto parameter = [&](NSString* key, state::ParamID id, float& previous) {
            NSNumber* number = model[key];
            if (![number isKindOfClass:NSNumber.class]) return;
            const float value = number.floatValue;
            if (std::isfinite(value) && value >= 0 && value <= 1 && previous != value) {
                set_control(params_, id, value);
                previous = value;
            }
        };
        for_each_parameter(parameter);
        NSMutableDictionary* by_note = [NSMutableDictionary dictionary];
        for (NSDictionary* prep in model[@"preparations"]) by_note[prep[@"note"]] = prep;
        for (NSNumber* note in model[@"courses"]) {
            NSDictionary* prep = by_note[note];
            const auto type = prep ? static_cast<examples::PrepType>([prep[@"type"] intValue])
                                   : examples::PrepType::Open;
            instrument_->set_note_preparation(note.intValue, type, [prep[@"position"] floatValue]);
        }
        const bool sustain = [model[@"sustain"] doubleValue] >= 0.5;
        if (sustain_ != sustain) {
            instrument_->enqueue_editor_midi(midi::MidiEvent::cc(0, 64, sustain ? 127 : 0));
            sustain_ = sustain;
        }
        const auto wheel_value = [&](NSString* key, int scale, int previous) {
            NSNumber* value = model[key];
            return unit_number(value) ? std::min(scale - 1, static_cast<int>(std::lround(value.doubleValue * scale)))
                                      : previous;
        };
        const int bend = wheel_value(@"bend", 16384, bend_);
        if (bend != bend_) {
            instrument_->enqueue_editor_midi(midi::MidiEvent::pitch_bend(0, bend));
            bend_ = bend;
        }
        const int modulation = wheel_value(@"modulation", 128, modulation_);
        if (modulation != modulation_) {
            instrument_->enqueue_editor_midi(midi::MidiEvent::cc(0, 1, modulation));
            modulation_ = modulation;
        }
        std::bitset<128> held;
        const auto mark = [&](id value) {
            if ([value isKindOfClass:NSNumber.class] && [value intValue] >= 0 && [value intValue] < 128)
                held.set([value intValue]);
        };
        for (id note in [model[@"keyNotes"] allValues]) mark(note);
        mark(model[@"pointerNote"]);
        release_notes(held);
        const auto next = [model[@"strike"] unsignedLongLongValue];
        NSNumber* note = model[@"note"];
        if (next > strike_ && [note isKindOfClass:NSNumber.class] && note.intValue >= 0 && note.intValue < 128) {
            strike_ = next;
            last_note_ = note.intValue;
            instrument_->enqueue_editor_midi(midi::MidiEvent::note_on(0, static_cast<std::uint8_t>(last_note_), 100));
        }
        save_layout(model);
    }

    PreparedPiano* instrument_;
    format::ParamPort& params_;
    NSString* layout_path_;
    NSDictionary* saved_layout_ = nil;
    float hammer_ = -1.0f;
    float strength_ = -1.0f;
    float strike_point_ = -1.0f;
    float velocity_curve_ = -1.0f;
    float bolt_mass_ = -1.0f;
    float rattle_ = -1.0f;
    float rubber_damping_ = -1.0f;
    float open_mix_ = -1.0f;
    float inharmonicity_ = -1.0f;
    float key_noise_ = -1.0f;
    float mic_distance_ = -1.0f;
    float stereo_width_ = -1.0f;
    float room_ = -1.0f;
    float tail_ = -1.0f;
    float lid_ = -1.0f;
    float soft_pedal_ = -1.0f;
    float unison_detune_ = -1.0f;
    float duplex_ = -1.0f;
    float sympathetic_ = -1.0f;
    NSView* view_ = nil;
    std::shared_ptr<bool> lifetime_;
    unsigned long long strike_ = 0;
    int last_note_ = -1;
    std::bitset<128> held_;
    bool sustain_ = false;
    int bend_ = 8192;
    int modulation_ = 0;
};

class PreparedPianoEditorFactory final : public format::EditorFactory {
public:
    explicit PreparedPianoEditorFactory(NSString* layout_path) : layout_path_(layout_path) {}
    bool supports(format::EditorRole role) const override { return role == format::EditorRole::editor; }
    std::unique_ptr<format::Editor> create(format::Processor& processor,
        format::EditorContext& context, format::EditorRole role) override {
        if (!supports(role)) return nullptr;
        return std::make_unique<PreparedPianoEditor>(
            static_cast<PreparedPiano&>(processor), context.params(), layout_path_);
    }
private:
    NSString* layout_path_;
};

class VellumPreparedPiano final : public PreparedPiano {
public:
    explicit VellumPreparedPiano(NSString* layout_path) : factory_(layout_path) { enable_keyboard_dampers(); }
    format::EditorFactory* editor_factory() override { return &factory_; }
private:
    PreparedPianoEditorFactory factory_;
};

void verify_prepared_piano(const char* directory) {
    [NSApplication sharedApplication];
    NSString* layout_path = nil;
    if (directory) {
        NSString* evidence = [NSString stringWithUTF8String:directory];
        layout_path = [evidence stringByAppendingPathComponent:
            [NSString stringWithFormat:@"layout-%@.json", NSUUID.UUID.UUIDString]];
    }
    VellumPreparedPiano processor(layout_path);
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
        throw std::runtime_error("Could not mount the Prepared Piano import");
    auto& editor = static_cast<PreparedPianoEditor&>(*session->editor());
    if (directory) std::filesystem::create_directories(directory);
    const auto capture = [&](const char* name) {
        std::vector<std::uint8_t> png;
        std::string error;
        if (!vellum::app_host::capture_application_view(editor.view(), png, error))
            throw std::runtime_error(error);
        if (directory) {
            std::ofstream output(std::filesystem::path(directory) / name, std::ios::binary);
            output.write(reinterpret_cast<const char*>(png.data()), static_cast<std::streamsize>(png.size()));
            if (!output) throw std::runtime_error("Could not write Prepared Piano capture");
        }
        return png;
    };
    const auto pointer = [&](vellum::app_host::PointerPhase phase, float x, float y) {
        std::string error;
        if (!vellum::app_host::dispatch_application_pointer(editor.view(), phase, x, y, error))
            throw std::runtime_error(error);
    };
    const auto render_for = [](PreparedPiano& target, std::vector<float>* right_signal = nullptr, int blocks = 8) {
        std::array<float, 512> left{}, right{};
        float* channels[] = {left.data(), right.data()};
        audio::BufferView<float> output(channels, 2, left.size());
        format::ProcessContext context;
        context.sample_rate = 48000;
        context.num_samples = left.size();
        std::vector<float> signal;
        for (int block = 0; block < blocks; ++block) {
            midi::MidiBuffer in, out;
            target.process(output, {}, in, out, context);
            if (right_signal) right_signal->insert(right_signal->end(), right.begin(), right.end());
            for (float sample : left) {
                if (!std::isfinite(sample)) throw std::runtime_error("Non-finite piano audio");
                signal.push_back(sample);
            }
        }
        return signal;
    };
    const auto render = [&] { return render_for(processor); };
    const auto audible = [](const auto& signal) {
        return std::any_of(signal.begin(), signal.end(), [](float sample) { return std::abs(sample) > 0.01f; });
    };
    using Phase = vellum::app_host::PointerPhase;
    const auto rest = capture("rest.png");
    pointer(Phase::down, 430, 162.4f);
    pointer(Phase::up, 430, 162.4f);
    const auto before = render();
    if (editor.last_note() != 38 || !audible(before)) throw std::runtime_error("String tap did not sound");
    pointer(Phase::down, 514.5f, 162.4f);
    pointer(Phase::move, 606.5f, 162.4f);
    if (editor.strike() != 1 || capture("drag.png") == rest)
        throw std::runtime_error("Bolt did not move independently of a strike");
    // Reset only the audio history so the next D2 can be compared sample-for-sample.
    processor.prepare(prepare);
    pointer(Phase::up, 606.5f, 162.4f);
    const auto after = render();
    if (editor.strike() != 2 || editor.last_note() != 38 || !audible(after) || before == after)
        throw std::runtime_error("Bolt release did not sound the edited D2");
    capture("released.png");
    const auto type_key = [&](NSString* character, unsigned short code) {
        const auto event = [&](NSEventType type) {
            return [NSEvent keyEventWithType:type location:NSZeroPoint modifierFlags:0
                timestamp:0 windowNumber:window.windowNumber context:nil characters:character
                charactersIgnoringModifiers:character isARepeat:NO keyCode:code];
        };
        [editor.view() keyDown:event(NSEventTypeKeyDown)];
        [editor.view() keyUp:event(NSEventTypeKeyUp)];
    };
    type_key(@"a", 0);
    if (editor.strike() != 3 || editor.last_note() != 48 || !audible(render()))
        throw std::runtime_error("QWERTY did not strike C3");
    processor.prepare(prepare);
    pointer(Phase::down, 438, 752);
    pointer(Phase::up, 438, 752);
    if (editor.strike() != 4 || editor.last_note() != 48 || !audible(render()))
        throw std::runtime_error("Mouse keyboard did not strike C3");
    const auto click = [&](float x, float y) {
        pointer(Phase::down, x, y);
        pointer(Phase::up, x, y);
    };
    physmod::qa::verify_preset_strip(pointer, [&] { return params.get_normalized(examples::kPrepTone); },
                                      0.82f, 0.21f);
    const auto lid_initial = capture("lid-easy-before.png");
    pointer(Phase::down, 489, 570);
    pointer(Phase::move, 489, 750);
    pointer(Phase::up, 489, 750);
    if (params.get_normalized(examples::kPrepLid) != 0.0f ||
        capture("lid-easy-closed.png") == lid_initial)
        throw std::runtime_error("Easy Lid dial did not close the lid");
    click(1211, 26);
    click(328, 578);
    pointer(Phase::down, 210, 626);
    pointer(Phase::move, 200, 626);
    pointer(Phase::up, 200, 626);
    click(84, 578);
    click(1141, 26);
    if (params.get_normalized(examples::kPrepRoom) > 0.005f)
        throw std::runtime_error("Pro Room did not bypass the reverb");
    const auto keyboard_at_base = capture("keyboard-base.png");
    processor.prepare(prepare);
    click(106, 680);
    if (capture("sustain-down.png") == keyboard_at_base)
        throw std::runtime_error("Sustain pedal did not repaint");
    click(438, 752);
    for (int block = 0; block < 4; ++block) (void)render();
    const auto sustained = render();
    if (!audible(sustained)) throw std::runtime_error("Sustain pedal did not hold released C3");
    click(106, 771);
    for (int block = 0; block < 3; ++block) (void)render();
    const auto damped = render();
    if (std::any_of(damped.begin(), damped.end(), [](float value) { return std::abs(value) > 1e-6f; }))
        throw std::runtime_error("Lifting the pedal did not damp released C3");
    capture("sustain-up.png");
    click(968, 658);
    if (capture("keyboard-octave-up.png") == keyboard_at_base)
        throw std::runtime_error("Octave up did not repaint the keyboard");
    processor.prepare(prepare);
    click(438, 752);
    if (editor.last_note() != 60 || !audible(render()))
        throw std::runtime_error("Octave up mouse key did not play C4");
    click(925, 658);
    capture("keyboard-range-high.png");
    processor.prepare(prepare);
    type_key(@"a", 0);
    if (editor.last_note() != 72 || !audible(render()))
        throw std::runtime_error("Range strip did not move QWERTY to C5");
    click(144, 658);
    type_key(@"z", 6);
    processor.prepare(prepare);
    click(438, 752);
    if (editor.last_note() != 48 || !audible(render()))
        throw std::runtime_error("Octave down and Z did not restore C3");
    const auto drag_dial = [&](float x, float dy) {
        pointer(Phase::down, x, 570);
        pointer(Phase::move, x, 570 + dy);
        pointer(Phase::up, x, 570 + dy);
    };
    const auto dominant_pitch = [](const std::vector<float>& samples) {
        int best = 0;
        double max_power = 0.0;
        for (int hz = 385; hz <= 510; ++hz) {
            const double coeff = 2.0 * std::cos(2.0 * 3.14159265358979323846 * hz / 48000.0);
            double last = 0.0, older = 0.0;
            for (std::size_t i = samples.size() - 8192; i < samples.size(); ++i) {
                const double next = samples[i] + coeff * last - older;
                older = last;
                last = next;
            }
            const double power = last * last + older * older - coeff * last * older;
            if (power > max_power) {
                max_power = power;
                best = hz;
            }
        }
        return best;
    };
    processor.prepare(prepare);
    const auto centered_wheel = capture("pitch-wheel-centered.png");
    processor.enqueue_editor_midi(midi::MidiEvent::note_on(0, 69, 100));
    const int centered_pitch = dominant_pitch(render_for(processor, nullptr, 48));
    pointer(Phase::down, 32, 722);
    pointer(Phase::move, 32, 666);
    if (capture("pitch-wheel-bent.png") == centered_wheel)
        throw std::runtime_error("Pitch wheel did not repaint during drag");
    const int bent_pitch = dominant_pitch(render_for(processor, nullptr, 48));
    pointer(Phase::up, 32, 666);
    const int recovered_pitch = dominant_pitch(render_for(processor, nullptr, 48));
    if (std::abs(centered_pitch - 440) > 2 || std::abs(bent_pitch - 494) > 2 ||
        recovered_pitch != centered_pitch || capture("pitch-wheel-released.png") != centered_wheel)
        throw std::runtime_error("Pitch wheel did not bend and restore a ringing A4");
    processor.prepare(prepare);
    processor.enqueue_editor_midi(midi::MidiEvent::note_on(0, 69, 100));
    const auto straight = render_for(processor, nullptr, 48);
    processor.prepare(prepare);
    click(64, 676);
    processor.enqueue_editor_midi(midi::MidiEvent::note_on(0, 69, 100));
    const auto modulated = render_for(processor, nullptr, 48);
    const auto modulation_frame = capture("modulation-wheel-latched.png");
    // Start on the wheel and drag through its lower stop. The bottom edge
    // shifts with the label font, and a click below the track misses it.
    pointer(Phase::down, 64, 688);
    pointer(Phase::move, 64, 782);
    pointer(Phase::up, 64, 782);
    const auto reset_wheel = capture("modulation-wheel-reset.png");
    if (straight == modulated || !audible(modulated) ||
        modulation_frame == reset_wheel || reset_wheel != centered_wheel)
        throw std::runtime_error("Modulation wheel did not latch or change the ringing pitch");
    std::cout << "Held A4 pitch wheel: " << centered_pitch << " -> " << bent_pitch
              << " -> " << recovered_pitch << " Hz\n";
    const auto strike_d2 = [&] {
        processor.prepare(prepare);
        click(430, 162.4f);
        return render();
    };
    const auto sustain_strike = [&] {
        processor.prepare(prepare);
        click(106, 680);
        click(430, 162.4f);
        auto result = render();
        click(106, 771);
        return result;
    };
    drag_dial(289, 100);
    const auto no_resonance = sustain_strike();
    const auto no_resonance_frame = capture("sympathetic-off.png");
    const auto closed_dampers = strike_d2();
    drag_dial(289, -180);
    const auto resonance = sustain_strike();
    if (std::abs(params.get_normalized(examples::kPrepSympathetic) - 0.9f) > 0.002f ||
        resonance == no_resonance || !audible(resonance) || strike_d2() != closed_dampers ||
        capture("sympathetic-on.png") == no_resonance_frame)
        throw std::runtime_error("Sympathetic dial did not ring only with lifted dampers");
    const auto original = strike_d2();
    const auto controls = capture("controls-before.png");
    drag_dial(89, -30);
    if (std::abs(params.get_normalized(examples::kPrepTone) - 0.85f) > 0.001f ||
        capture("hammer-after.png") == controls)
        throw std::runtime_error("Hammer knob did not update the processor and frame");
    const auto hard = strike_d2();
    if (!audible(hard) || hard == original) throw std::runtime_error("Hammer did not change D2 audio");

    const auto strength_before = capture("strength-before.png");
    drag_dial(189, 126);
    if (std::abs(params.get_normalized(examples::kPrepStrength) - 0.01f) > 0.001f ||
        capture("strength-after.png") == strength_before)
        throw std::runtime_error("Preparation knob did not update the processor and frame");
    const auto light = strike_d2();
    if (!audible(light) || light == hard) throw std::runtime_error("Preparation did not change D2 audio");
    const auto pedal_up = capture("soft-pedal-up.png");
    drag_dial(389, -210);
    const auto softened = strike_d2();
    if (params.get_normalized(examples::kPrepSoftPedal) != 1.0f || !audible(softened) ||
        capture("soft-pedal-down.png") == pedal_up)
        throw std::runtime_error("Soft Pedal did not update the dial and processor");
    const auto attack_energy = [](const auto& signal) {
        double energy = 0.0;
        for (float sample : signal) energy += sample * sample;
        return energy;
    };
    if (attack_energy(softened) >= 0.65 * attack_energy(light))
        throw std::runtime_error("Soft Pedal did not reduce hammer energy");
    drag_dial(389, 210);
    if (params.get_normalized(examples::kPrepSoftPedal) != 0.0f || strike_d2() != light)
        throw std::runtime_error("Releasing Soft Pedal did not restore the previous strike");
    processor.prepare(prepare);
    processor.enqueue_editor_midi(midi::MidiEvent::cc(0, 67, 127));
    click(430, 162.4f);
    if (render() != softened)
        throw std::runtime_error("CC67 did not reproduce the Soft Pedal sound");
    processor.prepare(prepare);
    processor.enqueue_editor_midi(midi::MidiEvent::cc(1, 67, 127));
    click(430, 162.4f);
    if (render() != light)
        throw std::runtime_error("CC67 changed a strike on a different channel");
    std::cout << "Soft Pedal attack energy ratio: " << attack_energy(softened) / attack_energy(light) << '\n';
    click(1211, 26);
    const auto pro = capture("pro-hammer.png");
    if (pro == strength_before) throw std::runtime_error("Pro Studio did not open");
    pointer(Phase::down, 444, 626);
    pointer(Phase::move, 350, 626);
    pointer(Phase::up, 350, 626);
    const float hardness = params.get_normalized(examples::kPrepTone);
    if (hardness < 0.50f || hardness > 0.53f || capture("pro-hammer-edited.png") == pro)
        throw std::runtime_error("Hammer hardness slider did not update");
    const auto before_strike_point = strike_d2();
    const auto before_strike_frame = capture("strike-point-before.png");
    pointer(Phase::down, 912, 626);
    pointer(Phase::move, 1034, 626);
    pointer(Phase::up, 1034, 626);
    if (std::abs(params.get_normalized(examples::kPrepStrikePoint) - 0.738f) > 0.005f ||
        capture("strike-point-after.png") == before_strike_frame)
        throw std::runtime_error("Strike point slider did not update");
    const auto moved_strike = strike_d2();
    if (!audible(moved_strike) || moved_strike == before_strike_point)
        throw std::runtime_error("Strike point did not change D2 audio");
    const auto before_velocity_frame = capture("velocity-curve-before.png");
    pointer(Phase::down, 967, 672);
    pointer(Phase::move, 1034, 672);
    pointer(Phase::up, 1034, 672);
    if (std::abs(params.get_normalized(examples::kPrepVelocityCurve) - 0.738f) > 0.005f ||
        capture("velocity-curve-after.png") == before_velocity_frame)
        throw std::runtime_error("Velocity curve slider did not update");
    const auto curved = strike_d2();
    if (!audible(curved) || curved == moved_strike)
        throw std::runtime_error("Velocity curve did not change D2 audio");
    const auto key_before = capture("key-noise-before.png");
    pointer(Phase::down, 263, 672);
    pointer(Phase::move, 450, 672);
    pointer(Phase::up, 450, 672);
    const auto noisy = strike_d2();
    if (std::abs(params.get_normalized(examples::kPrepKeyNoise) - 243.0f / 279.0f) > 0.003f ||
        capture("key-noise-after.png") == key_before || noisy == curved ||
        !std::equal(noisy.begin() + 960, noisy.end(), curved.begin() + 960))
        throw std::runtime_error("Key noise did not change only the D2 attack");
    click(604, 626);
    click(1141, 26);
    const auto pinned = capture("hammer-pinned.png");
    drag_dial(589, -20);
    if (std::abs(params.get_normalized(examples::kPrepTone) - hardness - 0.1f) > 0.002f ||
        capture("hammer-pinned-edited.png") == pinned)
        throw std::runtime_error("Pinned Hammer hardness did not update");
    click(1211, 26);
    capture("pro-hammer-after-pin-edit.png");
    click(604, 626);
    click(1141, 26);
    if (std::abs(params.get_normalized(examples::kPrepTone) - hardness - 0.1f) > 0.002f ||
        capture("easy-return.png") == pinned)
        throw std::runtime_error("Unpin did not preserve Hammer hardness");

    click(1211, 26);
    click(604, 626);
    click(1225, 626);
    click(604, 672);
    click(1225, 672); // The fourth pin is rejected at the authored limit.
    click(1141, 26);
    const auto three_pins = capture("easy-three-pins.png");
    const float strike_point = params.get_normalized(examples::kPrepStrikePoint);
    const float key_noise = params.get_normalized(examples::kPrepKeyNoise);
    drag_dial(689, 20);
    drag_dial(789, 20);
    if (std::abs(params.get_normalized(examples::kPrepStrikePoint) - strike_point + 0.1f) > 0.003f ||
        std::abs(params.get_normalized(examples::kPrepKeyNoise) - key_noise + 0.1f) > 0.003f ||
        capture("easy-three-pins-edited.png") == three_pins)
        throw std::runtime_error("Pinned Strike point and Key noise did not edit their parameters");
    click(1211, 26);
    click(604, 626);
    click(1225, 626);
    click(604, 672);
    click(1141, 26);
    capture("easy-no-pins.png");

    drag_dial(189, -126);
    click(1211, 26);
    click(175, 578);
    const auto preparation_before = capture("pro-preparations-before.png");
    const auto bolt_before = strike_d2();
    const auto move_pro_slider = [&](float from, float to, float y) {
        pointer(Phase::down, from, y);
        pointer(Phase::move, to, y);
        pointer(Phase::up, to, y);
    };
    move_pro_slider(360, 445, 626);
    const auto heavier_bolt = strike_d2();
    if (std::abs(params.get_normalized(examples::kPrepBoltMass) - 238.0f / 279.0f) > 0.003f ||
        heavier_bolt == bolt_before || !audible(heavier_bolt))
        throw std::runtime_error("Bolt mass did not affect the bolted string");
    move_pro_slider(940, 1079, 626);
    const auto louder_rattle = strike_d2();
    if (std::abs(params.get_normalized(examples::kPrepRattle) - 251.0f / 279.0f) > 0.003f ||
        louder_rattle == heavier_bolt || !audible(louder_rattle))
        throw std::runtime_error("Rattle did not affect the bolted string");
    const auto strike_rubber_string = [&] {
        processor.prepare(prepare);
        click(430, 215);
        if (editor.last_note() != 43) throw std::runtime_error("Expected G2 on the rubber-damped string");
        return render();
    };
    const auto damped_before = strike_rubber_string();
    move_pro_slider(402, 248, 672);
    const auto damped_after = strike_rubber_string();
    if (std::abs(params.get_normalized(examples::kPrepRubberDamping) - 41.0f / 279.0f) > 0.003f ||
        damped_before == damped_after || !audible(damped_after) ||
        strike_d2() != louder_rattle || capture("pro-preparations-after.png") == preparation_before)
        throw std::runtime_error("Rubber damping did not affect only the damped string");
    move_pro_slider(898, 820, 672);
    const auto prepared_only = strike_d2();
    move_pro_slider(831, 1120, 672);
    const auto open_only = strike_d2();
    move_pro_slider(1104, 967.5f, 672);
    const auto blended = strike_d2();
    if (!audible(prepared_only) || !audible(open_only) || prepared_only == open_only ||
        std::abs(params.get_normalized(examples::kPrepOpenMix) - 0.5f) > 0.002f)
        throw std::runtime_error("Mix with open did not produce distinct responses");
    for (std::size_t i = 0; i < blended.size(); ++i) {
        if (std::abs(blended[i] - 0.5f * (prepared_only[i] + open_only[i])) > 1e-6f)
            throw std::runtime_error("Mix with open was not a 50/50 audio blend");
    }
    capture("pro-preparations-open-mix.png");
    move_pro_slider(968, 897.75f, 672);
    click(259, 578);
    const auto string_setup = capture("strings-before.png");
    const auto nominal_string = strike_d2();
    move_pro_slider(305, 458, 626);
    const auto stretched_string = strike_d2();
    if (std::abs(params.get_normalized(examples::kPrepInharmonicity) - 251.0f / 279.0f) > 0.003f ||
        !audible(stretched_string) || stretched_string == nominal_string ||
        capture("strings-after.png") == string_setup)
        throw std::runtime_error("Inharmonicity did not update the slider and D2 sound");
    const auto strike_c3 = [&] {
        processor.prepare(prepare);
        click(430, 258.4f);
        if (editor.last_note() != 48) throw std::runtime_error("Unison test missed C3");
        return render();
    };
    move_pro_slider(884, 820, 626);
    const auto in_tune = strike_c3();
    const auto before_unison = capture("unison-detune-before.png");
    move_pro_slider(831, 1095, 626);
    const auto detuned = strike_c3();
    if (std::abs(params.get_normalized(examples::kPrepUnisonDetune) - 267.0f / 279.0f) > 0.003f ||
        !audible(detuned) || detuned == in_tune || strike_d2() != stretched_string ||
        capture("unison-detune-after.png") == before_unison)
        throw std::runtime_error("Unison detune did not change C3 while preserving the single D2 course");
    const auto strike_g3 = [&] {
        processor.prepare(prepare);
        click(430, 347.2f);
        if (editor.last_note() != 55) throw std::runtime_error("Duplex test missed G3");
        return render();
    };
    move_pro_slider(911, 820, 672);
    const auto dry_duplex = strike_g3();
    const auto duplex_before = capture("duplex-before.png");
    move_pro_slider(831, 1060, 672);
    const auto live_duplex = strike_g3();
    if (!audible(live_duplex) || live_duplex == dry_duplex ||
        strike_d2() != stretched_string || capture("duplex-after.png") == duplex_before)
        throw std::runtime_error("Duplex did not add a treble resonance while preserving D2");
    click(1225, 672);
    click(1141, 26);
    const auto duplex_pin = capture("duplex-pinned.png");
    drag_dial(589, 20);
    if (std::abs(params.get_normalized(examples::kPrepDuplex) - (232.0f / 279.0f - 0.1f)) > 0.003f ||
        capture("duplex-pinned-drag.png") == duplex_pin)
        throw std::runtime_error("Pinned Duplex dial did not preserve its Pro binding");
    click(1211, 26);
    click(1225, 672);
    click(328, 578);
    const auto space = capture("space-before.png");
    move_pro_slider(305, 200, 626);
    move_pro_slider(1023, 820, 672);
    move_pro_slider(319, 200, 672);
    auto stereo_strike = [&] {
        processor.prepare(prepare);
        click(430, 162.4f);
        std::vector<float> right;
        auto left = render_for(processor, &right);
        return std::pair{std::move(left), std::move(right)};
    };
    const auto [center_left, center_right] = stereo_strike();
    move_pro_slider(831, 1060, 672);
    const auto [wide_left, wide_right] = stereo_strike();
    if (center_left != center_right || !audible(center_left) || wide_left == wide_right ||
        std::abs(params.get_normalized(examples::kPrepStereoWidth) - 232.0f / 279.0f) > 0.003f)
        throw std::runtime_error("Stereo width did not spread the Prepared Piano");
    for (std::size_t i = 0; i < center_left.size(); ++i) {
        if (std::abs(center_left[i] - 0.5f * (wide_left[i] + wide_right[i])) > 1e-6f)
            throw std::runtime_error("Stereo width changed the mono sum");
    }
    move_pro_slider(211, 465, 672);
    const auto [far_left, far_right] = stereo_strike();
    const auto energy = [](const auto& signal) {
        double sum = 0;
        for (float sample : signal) sum += sample * sample;
        return sum;
    };
    if (std::abs(params.get_normalized(examples::kPrepMicDistance) - 258.0f / 279.0f) > 0.003f ||
        !audible(far_left) || energy(far_left) >= energy(wide_left) * 0.7 ||
        capture("space-after.png") == space)
        throw std::runtime_error("Mic distance did not attenuate the far pickup");
    const auto room_strike = [&] {
        processor.prepare(prepare);
        click(430, 162.4f);
        return render_for(processor, nullptr, 200);
    };
    const auto closed_lid = room_strike();
    move_pro_slider(831, 1107, 626);
    const auto open_lid = room_strike();
    const auto high_frequency_energy = [](const auto& samples) {
        double sum = 0.0;
        for (std::size_t i = 1; i < samples.size(); ++i) {
            const double difference = samples[i] - samples[i - 1];
            sum += difference * difference;
        }
        return sum;
    };
    if (params.get_normalized(examples::kPrepLid) < 0.99f ||
        high_frequency_energy(open_lid) <= 1.2 * high_frequency_energy(closed_lid))
        throw std::runtime_error("Opening the lid did not increase high-frequency radiation");
    const auto dry_room = room_strike();
    move_pro_slider(332, 465, 626);
    move_pro_slider(330, 215, 718);
    const auto short_room = room_strike();
    move_pro_slider(215, 478, 718);
    const auto long_room = room_strike();
    const auto reflected_energy = [&](const auto& wet, std::size_t start) {
        double sum = 0;
        for (std::size_t i = start; i < wet.size(); ++i) {
            const double reflected = wet[i] - dry_room[i];
            sum += reflected * reflected;
        }
        return sum;
    };
    const double short_tail = reflected_energy(short_room, 48000);
    const double long_tail = reflected_energy(long_room, 48000);
    if (std::abs(params.get_normalized(examples::kPrepRoom) - 258.0f / 279.0f) > 0.003f ||
        std::abs(params.get_normalized(examples::kPrepTail) - 271.0f / 279.0f) > 0.003f ||
        reflected_energy(short_room, 0) < 1e-4 || long_tail < 2 * short_tail ||
        capture("space-room-tail.png") == space)
        throw std::runtime_error("Room and Tail did not change reflected energy and decay");
    std::cout << "Prepared Piano late reflected energy: " << short_tail << " -> " << long_tail << '\n';
    click(84, 578);
    click(1141, 26);
    processor.prepare(prepare);
    click(430, 136);
    const auto open_c2 = render();
    const auto open_frame = capture("preparation-open.png");
    click(833, 594);
    processor.prepare(prepare);
    click(430, 136);
    const auto screw_c2 = render();
    if (editor.last_note() != 36 || !audible(screw_c2) || screw_c2 == open_c2 ||
        capture("preparation-screw.png") == open_frame)
        throw std::runtime_error("Screw selection did not prepare C2");
    click(1180, 594);
    processor.prepare(prepare);
    click(430, 136);
    if (editor.last_note() != 36 || render() != open_c2)
        throw std::runtime_error("None did not restore open C2");
    capture("preparation-removed.png");
    click(833, 594);
    click(430, 136);
    (void)render();
    if (layout_path) {
        const auto saved_audio = strike_d2();
        click(925, 658);
        click(1211, 26);
        click(604, 626);
        click(1225, 626);
        click(604, 672);
        click(1141, 26);
        const auto persisted = read_layout(layout_path);
        const float expected_hammer = params.get_normalized(examples::kPrepTone);
        const float expected_strength = params.get_normalized(examples::kPrepStrength);
        if (![persisted[@"pins"] isEqual:@[@"hammer", @"strikePoint", @"keyNoise"]] || ![persisted[@"materials"][@"36"] isEqual:@"Screw"] ||
            std::abs([persisted[@"positions"][@"38"] floatValue] - 0.4426f) > 0.002f)
            throw std::runtime_error("Edited layout was not saved");
        session->detach();

        VellumPreparedPiano reopened(layout_path);
        state::StateStore reopened_params;
        reopened.set_state_store(&reopened_params);
        reopened.define_parameters(reopened_params);
        reopened.prepare(prepare);
        auto restored = format::ContractEditorSession::create(reopened, reopened_params,
            *reopened.editor_factory(), {.offscreen = true}, format::ContractEditorSession::IdleSource::host_driven);
        if (!restored || !restored->attach({format::NativeParentKind::cocoa_view, (__bridge void*)container}))
            throw std::runtime_error("Could not reopen saved Prepared Piano layout");
        auto& resumed = static_cast<PreparedPianoEditor&>(*restored->editor());
        if (resumed.strike() != 0 ||
            std::abs(reopened_params.get_normalized(examples::kPrepSympathetic) - 0.9f) > 0.002f ||
            std::abs(reopened_params.get_normalized(examples::kPrepDuplex) - (232.0f / 279.0f - 0.1f)) > 0.003f ||
            std::abs(reopened_params.get_normalized(examples::kPrepUnisonDetune) - 267.0f / 279.0f) > 0.003f ||
            reopened_params.get_normalized(examples::kPrepLid) < 0.99f ||
            std::abs(reopened_params.get_normalized(examples::kPrepRoom) - 258.0f / 279.0f) > 0.003f ||
            std::abs(reopened_params.get_normalized(examples::kPrepTail) - 271.0f / 279.0f) > 0.003f ||
            std::abs(reopened_params.get_normalized(examples::kPrepTone) - expected_hammer) > 0.002f ||
            std::abs(reopened_params.get_normalized(examples::kPrepStrength) - expected_strength) > 0.002f)
            throw std::runtime_error("Reopening replayed a note or lost knob values");
        const auto send = [&](Phase phase, float x, float y) {
            std::string error;
            if (!vellum::app_host::dispatch_application_pointer(resumed.view(), phase, x, y, error))
                throw std::runtime_error(error);
        };
        send(Phase::down, 606.5f, 162.4f);
        if (resumed.strike() != 0) throw std::runtime_error("Restored bolt was not hit at its saved position");
        send(Phase::up, 606.5f, 162.4f);
        if (resumed.strike() != 1 || resumed.last_note() != 38 || !audible(saved_audio) ||
            render_for(reopened) != saved_audio)
            throw std::runtime_error("Restored bolt did not reproduce the saved D2");
        reopened.prepare(prepare);
        send(Phase::down, 430, 136);
        send(Phase::up, 430, 136);
        if (resumed.last_note() != 36 || render_for(reopened) != screw_c2)
            throw std::runtime_error("New screw did not restore its saved sound");
        send(Phase::down, 589, 570);
        send(Phase::move, 589, 550);
        send(Phase::up, 589, 550);
        if (std::abs(reopened_params.get_normalized(examples::kPrepTone) - expected_hammer - 0.1f) > 0.002f)
            throw std::runtime_error("Pinned dial did not restore to the Easy page");
        const float restored_strike_point = reopened_params.get_normalized(examples::kPrepStrikePoint);
        send(Phase::down, 689, 570);
        send(Phase::move, 689, 550);
        send(Phase::up, 689, 550);
        if (std::abs(reopened_params.get_normalized(examples::kPrepStrikePoint) - restored_strike_point - 0.1f) > 0.002f)
            throw std::runtime_error("Second pinned dial did not restore to the Easy page");
        send(Phase::down, 438, 752);
        send(Phase::up, 438, 752);
        if (resumed.last_note() != 72) throw std::runtime_error("Saved keyboard range did not restore");
        restored->detach();
        std::cout << "Fresh processor restored preparation position, knob values, pin and keyboard range without replaying notes; restored D2 matched sample for sample\n";
    } else {
        session->detach();
    }
    std::cout << "Stage tap sounded D2; drag moved the bolt; release sounded the edited D2; "
                 "mouse and QWERTY sounded C3; Hammer and Preparation changed paint, parameters, and audio; "
                 "Hammer hardness slider, pin, pinned drag and unpin shared the processor parameter; "
                 "octave controls and range strip played the displayed register; "
                 "Screw changed C2 and None restored the open string; "
                 "Strike point and Velocity curve changed the Pro sliders, parameters and audio; "
                 "Bolt mass and Rattle changed D2, Rubber damping changed G2 and left D2 sample-identical; "
                 "Mix with open rendered both endpoints and their 50/50 audio blend; "
                 "Inharmonicity changed paint, processor value and D2 audio; "
                 "Sustain pedal held and damped a released C3; Key noise changed the D2 attack only; "
                 "three pins shared their Pro controls and a fourth pin was rejected; "
                 "Stereo width spread D2 without changing the mono sum and Mic distance attenuated the pickup\n";
}
}

int run_prepared_piano(int argc, char** argv) {
    if ((argc == 2 || argc == 3) && std::string_view(argv[1]) == "--verify-imported-ui") {
        @autoreleasepool {
            try { verify_prepared_piano(argc == 3 ? argv[2] : nullptr); }
            catch (const std::exception& error) { std::cerr << error.what() << '\n'; return 1; }
        }
        return 0;
    }
    format::StandaloneApp app([]() -> std::unique_ptr<format::Processor> {
        return std::make_unique<VellumPreparedPiano>(prepared_piano_layout_path());
    });
    format::StandaloneConfig config;
    config.sample_rate = 48000;
    config.buffer_size = 256;
    config.output_channels = 2;
    config.supports_audio_input = false;
    app.set_config(config);
    return app.run_with_editor(false) ? 0 : 1;
}

#ifdef PHYSMOD_HOSTED_VELLUM
std::unique_ptr<pulp::format::Processor> pulp::examples::create_prepared_piano() {
    return std::make_unique<VellumPreparedPiano>(nil);
}
#endif

pulp::format::EditorFactory* pulp::examples::prepared_piano_editor_factory() {
    static PreparedPianoEditorFactory factory{nil};
    return &factory;
}
