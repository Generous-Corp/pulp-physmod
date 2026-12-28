#import <Cocoa/Cocoa.h>
#import <QuartzCore/CAMetalLayer.h>
#import <objc/runtime.h>
#include <mutex>
#include <algorithm>

#include <pulp/audio/audio_file.hpp>
#include <pulp/audio/rolling_audio_capture_buffer.hpp>
#include <pulp/format/editor_automation.hpp>
#include <pulp/format/contract_editor_session.hpp>
#include "../ui/profile_application.hpp"
#include "../ui/profile_view_identity.hpp"

#include "bowed_string_instrument.hpp"
#include "vellum_editor.hpp"

#include <array>
#include <bit>
#include <chrono>
#include <thread>
#include <fstream>
#include <iostream>
#include <optional>
#include <stdexcept>
#include <span>

@interface PhysicalStudioInstrumentPicker : NSButton
@property(nonatomic, copy) void (^onSelection)(NSInteger);
@property(nonatomic, readonly) NSInteger selectedTag;
@property(nonatomic, readonly) NSInteger numberOfItems;
@property(nonatomic, readonly) NSArray<NSMenuItem*>* itemArray;
- (void)addItemWithTitle:(NSString*)title;
- (void)setLastItemTag:(NSInteger)tag;
- (BOOL)selectItemWithTag:(NSInteger)tag;
- (void)openInstrumentMenu:(id)sender;
@end

@implementation PhysicalStudioInstrumentPicker {
    NSMutableArray<NSMenuItem*>* items_;
    NSInteger selectedTag_;
    NSTrackingArea* hoverArea_;
    BOOL hovered_;
}
@synthesize onSelection;

- (instancetype)initWithFrame:(NSRect)frame {
    self = [super initWithFrame:frame];
    if (self) {
        items_ = [NSMutableArray array];
        selectedTag_ = -1;
        self.bordered = NO;
        self.focusRingType = NSFocusRingTypeNone;
        self.appearance = [NSAppearance appearanceNamed:NSAppearanceNameDarkAqua];
        self.target = self;
        self.action = @selector(openInstrumentMenu:);
    }
    return self;
}
- (void)updateTrackingAreas {
    [super updateTrackingAreas];
    if (hoverArea_) [self removeTrackingArea:hoverArea_];
    hoverArea_ = [[NSTrackingArea alloc] initWithRect:NSZeroRect
        options:NSTrackingMouseEnteredAndExited | NSTrackingActiveInKeyWindow | NSTrackingInVisibleRect
        owner:self userInfo:nil];
    [self addTrackingArea:hoverArea_];
}
- (void)mouseEntered:(NSEvent*)event {
    (void)event;
    hovered_ = YES;
    self.needsDisplay = YES;
}
- (void)mouseExited:(NSEvent*)event {
    (void)event;
    hovered_ = NO;
    self.needsDisplay = YES;
}
- (BOOL)becomeFirstResponder {
    const BOOL accepted = [super becomeFirstResponder];
    self.needsDisplay = YES;
    return accepted;
}
- (BOOL)resignFirstResponder {
    const BOOL accepted = [super resignFirstResponder];
    self.needsDisplay = YES;
    return accepted;
}
- (void)drawRect:(NSRect)dirtyRect {
    (void)dirtyRect;
    if (!hovered_ && self.window.firstResponder != self) return;
    [[NSColor colorWithWhite:1.0 alpha:0.12] setFill];
    [[NSBezierPath bezierPathWithRoundedRect:NSInsetRect(self.bounds, 1, 1)
        xRadius:5 yRadius:5] fill];
    const CGFloat x = NSMaxX(self.bounds) - 7;
    const CGFloat y = NSMidY(self.bounds);
    auto* chevron = [NSBezierPath bezierPath];
    [chevron moveToPoint:NSMakePoint(x - 3, y + 1)];
    [chevron lineToPoint:NSMakePoint(x, y - 2)];
    [chevron lineToPoint:NSMakePoint(x + 3, y + 1)];
    [[NSColor colorWithWhite:1.0 alpha:0.75] setStroke];
    [chevron stroke];
}
- (NSInteger)selectedTag { return selectedTag_; }
- (NSInteger)numberOfItems { return items_.count; }
- (NSArray<NSMenuItem*>*)itemArray { return [items_ copy]; }
- (void)addItemWithTitle:(NSString*)title {
    NSMenuItem* item = [[NSMenuItem alloc] initWithTitle:title action:@selector(selectMenuItem:) keyEquivalent:@""];
    item.target = self;
    [items_ addObject:item];
    NSMenu* menu = self.menu ?: [[NSMenu alloc] initWithTitle:@"Instrument"];
    menu.autoenablesItems = NO;
    [menu addItem:item];
    self.menu = menu;
}
- (void)setLastItemTag:(NSInteger)tag {
    items_.lastObject.tag = tag;
}
- (BOOL)selectItemWithTag:(NSInteger)tag {
    for (NSMenuItem* item in items_) {
        if (item.tag == tag) {
            selectedTag_ = tag;
            self.title = item.title;
            for (NSMenuItem* candidate in items_)
                candidate.state = candidate == item ? NSControlStateValueOn : NSControlStateValueOff;
            return YES;
        }
    }
    return NO;
}
- (void)selectMenuItem:(NSMenuItem*)sender {
    [self selectItemWithTag:sender.tag];
    if (self.onSelection) self.onSelection(self.selectedTag);
}
- (void)openInstrumentMenu:(id)sender {
    (void)sender;
    [self.menu popUpMenuPositioningItem:nil atLocation:NSMakePoint(0, NSMinY(self.bounds)) inView:self];
}
@end

// Substitute only the blocking AppKit menu presentation in the off-screen replay.
@interface PhysicalStudioPickerReplayMenu : NSMenu
@property(nonatomic) BOOL opened;
@end

@implementation PhysicalStudioPickerReplayMenu
- (BOOL)popUpMenuPositioningItem:(NSMenuItem*)item
                      atLocation:(NSPoint)location
                          inView:(NSView*)view {
    (void)item;
    (void)location;
    (void)view;
    self.opened = YES;
    return YES;
}
@end

namespace pulp::examples {
namespace {

NSBundle* studio_bundle() {
    return [NSBundle bundleForClass:PhysicalStudioInstrumentPicker.class];
}

NSDictionary* dictionary(NSData* bytes, NSJSONReadingOptions options = 0) {
    id value = bytes ? [NSJSONSerialization JSONObjectWithData:bytes options:options error:nullptr] : nil;
    return [value isKindOfClass:NSDictionary.class] ? value : nil;
}

class StudioEditor final : public FixedDesignEditor, public format::EditorAutomation {
public:
    StudioEditor(BowedStringInstrument& instrument, format::ParamPort& params)
        : instrument_(&instrument), params_(params), active_profile_(instrument.editor_profile()) {}

    bool supports_parent(format::NativeParentKind kind) const override {
        return kind == format::NativeParentKind::cocoa_view;
    }

    bool attach(const format::NativeParent& parent) override {
        if (!supports_parent(parent.kind) || !parent.handle || view_ || !instrument_) return false;
        auto* container = (__bridge NSView*)parent.handle;
        NSString* resource = profile_resource(active_profile_);
        // A single-profile standalone can package its artwork as the base resource.
        if (![studio_bundle() pathForResource:resource ofType:@"js"]) {
            NSString* seed = [studio_bundle() pathForResource:@"physical-studio.snapshot" ofType:@"json"];
            NSDictionary* snapshot = dictionary(seed ? [NSData dataWithContentsOfFile:seed] : nil);
            NSString* artwork = [NSString stringWithUTF8String:bowed_string_voicing(artwork_profile(active_profile_)).id];
            if (![snapshot[@"state"][@"model"][@"instrument"] isEqual:artwork]) return false;
            resource = @"physical-studio";
        }
        auto* canvas = attach_canvas(container);
        canvas_ = canvas;
        if (!mount(canvas, resource, current_values(), std::nullopt)) {
            detach_canvas();
            return false;
        }
        if ([studio_bundle() pathForResource:@"physical-studio-violin" ofType:@"js"]) {
            picker_ = [[PhysicalStudioInstrumentPicker alloc] initWithFrame:picker_frame_];
            for (const auto profile : {BowedStringProfile::cello, BowedStringProfile::violin,
                                       BowedStringProfile::viola, BowedStringProfile::double_bass,
                                       BowedStringProfile::cello_section, BowedStringProfile::violin_section,
                                       BowedStringProfile::viola_section, BowedStringProfile::double_bass_section}) {
                [picker_ addItemWithTitle:[NSString stringWithUTF8String:bowed_string_voicing(profile).name]];
                [picker_ setLastItemTag:static_cast<NSInteger>(profile)];
            }
            [picker_ setAccessibilityLabel:@"Instrument"];
            [picker_ selectItemWithTag:static_cast<NSInteger>(active_profile_)];
            picker_.onSelection = ^(NSInteger selection) {
                const auto profile = static_cast<BowedStringProfile>(selection);
                if (!select_profile(profile)) [picker_ selectItemWithTag:static_cast<NSInteger>(active_profile_)];
            };
            [canvas addSubview:picker_];
        }
        return true;
    }

    bool select_profile(BowedStringProfile profile) {
        if (!picker_ || !canvas_ || !instrument_) return false;
        if (profile == active_profile_) return true;
        saved_values_[static_cast<std::size_t>(active_profile_)] = current_values();
        const auto& saved = saved_values_[static_cast<std::size_t>(profile)];
        Values values{};
        if (saved) {
            values = *saved;
        } else {
            state::StateStore defaults;
            BowedStringInstrument(profile).define_parameters(defaults);
            for (std::size_t i = 0; i < values.size(); ++i)
                values[i] = defaults.get_normalized(static_cast<state::ParamID>(i));
        }
        if (!mount(canvas_, profile_resource(profile), values, profile)) return false;
        active_profile_ = profile;
        [picker_ selectItemWithTag:static_cast<NSInteger>(profile)];
        return true;
    }

    bool has_instrument_picker() const { return picker_ != nil; }

    bool verify_picker_selection(BowedStringProfile profile) {
        if (!picker_) return false;
        const ProfileViewIdentity original(view_, picker_);
        NSMenu* menu = picker_.menu;
        NSMenuItem* item = [menu itemWithTag:static_cast<NSInteger>(profile)];
        if (!item) return false;
        auto* replay = [[PhysicalStudioPickerReplayMenu alloc] initWithTitle:menu.title];
        picker_.menu = replay;
        [picker_ performClick:nil];
        picker_.menu = menu;
        if (!replay.opened) return false;
        [NSApp sendAction:item.action to:item.target from:item];
        return active_profile_ == profile && item.state == NSControlStateValueOn &&
            picker_.selectedTag == static_cast<NSInteger>(profile) && original.preserved(view_, picker_);
    }

    ~StudioEditor() override { [midi_visual_timer_ invalidate]; }

    void detach() override {
        stop_midi_visual_timer();
        remove_picker();
        observer_lifetime_.reset();
        [view_ removeFromSuperview];
        view_ = nil;
        canvas_ = nil;
        detach_canvas();
        release_notes();
    }

    void invalidate() override {
        stop_midi_visual_timer();
        remove_picker();
        observer_lifetime_.reset();
        instrument_ = nullptr;
        notes_.fill(false);
        [view_ removeFromSuperview];
        view_ = nil;
        canvas_ = nil;
        detach_canvas();
    }

    format::EditorAutomation* automation() override { return this; }

    bool capture_png(std::vector<std::uint8_t>& png) override {
        std::string error;
        if (vellum::app_host::capture_application_view(view_, png, error)) return true;
        NSLog(@"Physical Studio capture: %s", error.c_str());
        return false;
    }

    bool note_held(int note) const { return notes_[static_cast<std::size_t>(note)]; }
    std::string_view mode() const { return mode_; }
    CALayer* editor_layer() const { return view_.layer; }

private:
    using Values = std::array<float, kBowWolf + 1>;

    static BowedStringProfile artwork_profile(BowedStringProfile profile) {
        if (!bowed_string_voicing(profile).section) return profile;
        return static_cast<BowedStringProfile>(static_cast<int>(profile) -
                                               static_cast<int>(BowedStringProfile::cello_section));
    }

    static NSString* profile_resource(BowedStringProfile profile) {
        const auto artwork = artwork_profile(profile);
        return artwork == BowedStringProfile::cello ? @"physical-studio"
            : [NSString stringWithFormat:@"physical-studio-%s", bowed_string_voicing(artwork).id];
    }

    Values current_values() const {
        Values values{};
        for (std::size_t i = 0; i < values.size(); ++i)
            values[i] = params_.get_normalized(static_cast<state::ParamID>(i));
        return values;
    }

    void stop_midi_visual_timer() {
        [midi_visual_timer_ invalidate];
        midi_visual_timer_ = nil;
        rendered_notes_ = {};
    }

    void publish_midi_visuals() {
        const auto masks = instrument_->editor_sounding_notes();
        if (masks == rendered_notes_) return;
        auto* notes = [NSMutableArray<NSNumber*> array];
        for (std::size_t i = 0; i < masks.size(); ++i) {
            for (auto remaining = masks[i]; remaining; remaining &= remaining - 1)
                [notes addObject:@(64 * i + std::countr_zero(remaining))];
        }
        NSData* payload = [NSJSONSerialization dataWithJSONObject:notes options:0 error:nullptr];
        if (!payload) return;
        std::string error;
        if (vellum::app_host::dispatch_application_action(view_, "named:soundingNotes",
                {static_cast<const char*>(payload.bytes), payload.length}, error)) {
            rendered_notes_ = masks;
        } else {
            stop_midi_visual_timer();
            NSLog(@"Physical Studio MIDI feedback: %s", error.c_str());
        }
    }

    void remove_picker() {
        picker_.onSelection = nil;
        [picker_ removeFromSuperview];
        picker_ = nil;
    }

    static NSArray<NSString*>* playing_styles() {
        return @[@"Arco", @"Pizzicato", @"Tremolo", @"Harmonics"];
    }

    bool mount(NSView* container, NSString* resource, const Values& values,
               std::optional<BowedStringProfile> profile) {
        NSString* bundle = [studio_bundle() pathForResource:resource ofType:@"js"];
        NSString* seed = [studio_bundle() pathForResource:[resource stringByAppendingString:@".snapshot"] ofType:@"json"];
        if (!bundle || !seed) return false;
        auto* snapshot = dictionary([NSData dataWithContentsOfFile:seed], NSJSONReadingMutableContainers);
        auto* model = static_cast<NSMutableDictionary*>(snapshot[@"state"][@"model"]);
        if (![model isKindOfClass:NSMutableDictionary.class]) return false;
        if (profile) {
            const auto index = static_cast<std::size_t>(*profile);
            NSDictionary* preset = saved_presets_[index];
            if (preset) [model addEntriesFromDictionary:preset];
            if (saved_pins_[index]) model[@"pins"] = saved_pins_[index];
        }
        const bool switchable = [studio_bundle() pathForResource:@"physical-studio-violin" ofType:@"js"] != nil;
        NSRect frame = picker_frame_;
        if (switchable) {
            NSDictionary* header = model[@"instrumentHeader"];
            if (![header isKindOfClass:NSDictionary.class] ||
                [header[@"width"] doubleValue] <= 0 || [header[@"height"] doubleValue] <= 0) {
                NSLog(@"Physical Studio: missing captured instrument title geometry");
                return false;
            }
            const auto selected = profile.value_or(active_profile_);
            NSString* title = [NSString stringWithUTF8String:bowed_string_voicing(selected).name];
            const auto captureWidth = [header[@"width"] doubleValue];
            const auto width = bowed_string_voicing(selected).section
                ? std::ceil([title sizeWithAttributes:@{NSFontAttributeName:
                    [NSFont systemFontOfSize:16 weight:NSFontWeightSemibold]}].width) + 3
                : captureWidth;
            model[@"profileTitle"] = title;
            model[@"profileTitleWidth"] = @(width);
            frame = NSMakeRect([header[@"x"] doubleValue] - 3,
                studio_height - [header[@"y"] doubleValue] - [header[@"height"] doubleValue] - 3,
                width + 15, [header[@"height"] doubleValue] + 6);
        }
        model[@"outputLevel"] = @(values[kBowLevel]);
        model[@"tuning"] = @(values[kBowTune]);
        model[@"tone"] = @(values[kBowTone]);
        model[@"bowSpeed"] = @(values[kBowSpeed]);
        model[@"rosinGrip"] = @(values[kBowGrip]);
        model[@"bowAttack"] = @(values[kBowAttack]);
        const auto style = static_cast<NSUInteger>(std::clamp(
            std::lround(values[kBowPlayingStyle] * 3.0f), 0L, 3L));
        model[@"playingStyle"] = playing_styles()[style];
        model[@"bowWidth"] = @(values[kBowWidth]);
        model[@"bowChangeNoise"] = @(values[kBowChangeNoise]);
        model[@"pickupDistance"] = @(values[kBowDistance]);
        model[@"stereoWidth"] = @(values[kBowStereoWidth]);
        model[@"roomMix"] = @(values[kBowRoom]);
        model[@"roomEarly"] = @(values[kBowEarly]);
        model[@"roomTail"] = @(values[kBowTail]);
        model[@"sympatheticRing"] = @(values[kBowSympathetic]);
        model[@"stiffness"] = @(values[kBowStiffness]);
        model[@"fingerNoise"] = @(values[kBowFingerNoise]);
        model[@"bodySize"] = @(values[kBowBodySize]);
        model[@"wood"] = @(values[kBowWood]);
        model[@"resonance"] = @(values[kBowResonance]);
        model[@"wolfTone"] = @(values[kBowWolf]);
        model[@"pressure"] = @(values[kBowForce]);
        model[@"position"] = @(values[kBowPosition]);
        model[@"damping"] = @(1.0f - values[kBowDecay]);
        model[@"vibrato"] = @(values[kBowVibrato]);
        model[@"vibratoRate"] = @(values[kBowVibratoRate]);
        model[@"portamento"] = @(values[kBowPortamento]);
        model[@"expression"] = @(values[kBowExpression]);
        model[@"bend"] = @0.5;
        model[@"notes"] = @[];
        NSData* state = [NSJSONSerialization dataWithJSONObject:snapshot options:0 error:nullptr];
        if (!state) return false;

        auto enabled = std::make_shared<bool>(false);
        const std::weak_ptr<bool> lifetime = enabled;
        std::string error;
        auto* next = load_profile_view(view_, bundle,
            {static_cast<const char*>(state.bytes), state.length},
            [this, lifetime](std::string_view next_model) {
                if (const auto active = lifetime.lock())
                    apply_model(next_model, *active ? ProfileUpdate::apply : ProfileUpdate::validate);
            }, error);
        if (!next) {
            NSLog(@"Physical Studio: %s", error.c_str());
            return false;
        }
        finish_control_drag();
        observer_lifetime_ = std::move(enabled);
        picker_frame_ = frame;
        if (profile) {
            release_notes();
            for (std::size_t i = 0; i < values.size(); ++i)
                params_.set_normalized(static_cast<state::ParamID>(i), values[i]);
            instrument_->set_editor_profile(*profile);
        }
        output_level_ = values[kBowLevel];
        tuning_ = values[kBowTune];
        tone_ = values[kBowTone];
        speed_ = values[kBowSpeed];
        grip_ = values[kBowGrip];
        attack_ = values[kBowAttack];
        playing_style_ = style;
        width_ = values[kBowWidth];
        change_ = values[kBowChangeNoise];
        distance_ = values[kBowDistance];
        width_mix_ = values[kBowStereoWidth];
        room_ = values[kBowRoom];
        room_early_ = values[kBowEarly];
        room_tail_ = values[kBowTail];
        sympathetic_ = values[kBowSympathetic];
        stiffness_ = values[kBowStiffness];
        finger_noise_ = values[kBowFingerNoise];
        body_size_ = values[kBowBodySize];
        wood_ = values[kBowWood];
        resonance_ = values[kBowResonance];
        wolf_tone_ = values[kBowWolf];
        pressure_ = values[kBowForce];
        position_ = values[kBowPosition];
        damping_ = 1.0f - values[kBowDecay];
        vibrato_ = values[kBowVibrato];
        vibrato_rate_ = values[kBowVibratoRate];
        portamento_ = values[kBowPortamento];
        expression_ = values[kBowExpression];
        bend_ = 0.5f;
        mode_ = "easy";
        pluck_id_ = 0;
        *observer_lifetime_ = true;
        view_ = next;
        attach_profile_view(container, view_, picker_);
        if (picker_) picker_.frame = picker_frame_;
        set_profile_window_title(bowed_string_voicing(profile.value_or(active_profile_)).name);
        stop_midi_visual_timer();
        midi_visual_timer_ = [NSTimer timerWithTimeInterval:1.0 / 60.0 repeats:YES block:^(NSTimer*) {
            publish_midi_visuals();
        }];
        [NSRunLoop.mainRunLoop addTimer:midi_visual_timer_ forMode:NSRunLoopCommonModes];
        return true;
    }

    void release_notes() {
        if (instrument_) for (std::size_t note = 0; note < notes_.size(); ++note) {
            if (notes_[note]) instrument_->release_editor_note(static_cast<int>(note));
        }
        notes_.fill(false);
    }

    void apply_model(std::string_view json, ProfileUpdate update) {
        if (!instrument_) return;
        auto* bytes = [NSData dataWithBytes:json.data() length:json.size()];
        NSDictionary* model = dictionary(bytes)[@"state"][@"model"];
        const auto normalized = [&](NSString* name) {
            id value = model[name];
            if (![value isKindOfClass:NSNumber.class] ||
                !std::isfinite([value floatValue]) || [value floatValue] < 0 || [value floatValue] > 1) {
                throw std::runtime_error("invalid Physical Studio parameter value");
            }
            return [value floatValue];
        };
        const float output_level = normalized(@"outputLevel");
        const float tuning = normalized(@"tuning");
        const float tone = normalized(@"tone");
        const float speed = normalized(@"bowSpeed");
        const float grip = normalized(@"rosinGrip");
        const float attack = normalized(@"bowAttack");
        const float width = normalized(@"bowWidth");
        const float change = normalized(@"bowChangeNoise");
        const float distance = normalized(@"pickupDistance");
        const float width_mix = normalized(@"stereoWidth");
        const float room = normalized(@"roomMix");
        const float room_early = normalized(@"roomEarly");
        const float room_tail = normalized(@"roomTail");
        const float sympathetic = normalized(@"sympatheticRing");
        const float stiffness = normalized(@"stiffness");
        const float finger_noise = normalized(@"fingerNoise");
        const float body_size = normalized(@"bodySize");
        const float wood = normalized(@"wood");
        const float resonance = normalized(@"resonance");
        const float wolf_tone = normalized(@"wolfTone");
        const float pressure = normalized(@"pressure");
        const float position = normalized(@"position");
        const float damping = normalized(@"damping");
        const float vibrato = normalized(@"vibrato");
        const float vibrato_rate = normalized(@"vibratoRate");
        const float portamento = normalized(@"portamento");
        const float expression = normalized(@"expression");
        const float bend = normalized(@"bend");
        id notes = model[@"notes"];
        std::array<bool, 128> next_notes{};
        if (![notes isKindOfClass:NSArray.class] || [notes count] > next_notes.size()) {
            throw std::runtime_error("invalid Physical Studio note list");
        }
        for (id note in notes) {
            if (![note isKindOfClass:NSNumber.class] || [note intValue] < 0 ||
                [note intValue] >= static_cast<int>(next_notes.size()) ||
                [note doubleValue] != [note intValue]) {
                throw std::runtime_error("invalid Physical Studio MIDI note");
            }
            next_notes[static_cast<std::size_t>([note intValue])] = true;
        }
        const auto style = [playing_styles() indexOfObject:model[@"playingStyle"] ?: NSNull.null];
        if (style == NSNotFound) throw std::runtime_error("Invalid Physical Studio playing style");
        id pins = model[@"pins"] ?: @[];
        if (![pins isKindOfClass:NSArray.class] || [pins count] > 3)
            throw std::runtime_error("Invalid Physical Studio pins");
        for (id pin in pins)
            if (![pin isKindOfClass:NSString.class])
                throw std::runtime_error("Invalid Physical Studio pin");
        if (update == ProfileUpdate::validate) return;
        observe_control_drag(model);
        const auto profile = static_cast<std::size_t>(active_profile_);
        if (![saved_pins_[profile] isEqual:pins]) saved_pins_[profile] = [pins copy];
        auto& preset = saved_presets_[profile];
        if ([model[@"sound"] integerValue] != [preset[@"sound"] integerValue])
            preset = [model[@"sound"] integerValue] ? @{@"sound": model[@"sound"],
                                                        @"originalSound": model[@"originalSound"]} : nil;
        if (style != playing_style_) {
            playing_style_ = style;
            set_control(params_, kBowPlayingStyle, static_cast<float>(style) / 3.0f);
        }
        if (output_level != output_level_) {
            output_level_ = output_level;
            set_control(params_, kBowLevel, output_level_);
        }
        if (tuning != tuning_) {
            tuning_ = tuning;
            set_control(params_, kBowTune, tuning_);
        }
        if (tone != tone_) {
            tone_ = tone;
            set_control(params_, kBowTone, tone_);
        }
        if (speed != speed_) {
            speed_ = speed;
            set_control(params_, kBowSpeed, speed_);
        }
        if (grip != grip_) {
            grip_ = grip;
            set_control(params_, kBowGrip, grip_);
        }
        if (attack != attack_) {
            attack_ = attack;
            set_control(params_, kBowAttack, attack_);
        }
        if (width != width_) {
            width_ = width;
            set_control(params_, kBowWidth, width_);
        }
        if (change != change_) {
            change_ = change;
            set_control(params_, kBowChangeNoise, change_);
        }
        if (distance != distance_) {
            distance_ = distance;
            set_control(params_, kBowDistance, distance_);
        }
        if (width_mix != width_mix_) {
            width_mix_ = width_mix;
            set_control(params_, kBowStereoWidth, width_mix_);
        }
        if (room != room_) {
            room_ = room;
            set_control(params_, kBowRoom, room_);
        }
        if (room_early != room_early_) {
            room_early_ = room_early;
            set_control(params_, kBowEarly, room_early_);
        }
        if (room_tail != room_tail_) {
            room_tail_ = room_tail;
            set_control(params_, kBowTail, room_tail_);
        }
        if (sympathetic != sympathetic_) {
            sympathetic_ = sympathetic;
            set_control(params_, kBowSympathetic, sympathetic_);
        }
        if (stiffness != stiffness_) {
            stiffness_ = stiffness;
            set_control(params_, kBowStiffness, stiffness_);
        }
        if (finger_noise != finger_noise_) {
            finger_noise_ = finger_noise;
            set_control(params_, kBowFingerNoise, finger_noise_);
        }
        if (body_size != body_size_) {
            body_size_ = body_size;
            set_control(params_, kBowBodySize, body_size_);
        }
        if (wood != wood_) {
            wood_ = wood;
            set_control(params_, kBowWood, wood_);
        }
        if (resonance != resonance_) {
            resonance_ = resonance;
            set_control(params_, kBowResonance, resonance_);
        }
        if (wolf_tone != wolf_tone_) {
            wolf_tone_ = wolf_tone;
            set_control(params_, kBowWolf, wolf_tone_);
        }
        if (pressure != pressure_) {
            pressure_ = pressure;
            set_control(params_, kBowForce, pressure_);
        }
        if (position != position_) {
            position_ = position;
            set_control(params_, kBowPosition, position_);
        }
        if (damping != damping_) {
            damping_ = damping;
            set_control(params_, kBowDecay, 1.0f - damping_);
        }
        if (vibrato != vibrato_) {
            vibrato_ = vibrato;
            set_control(params_, kBowVibrato, vibrato_);
        }
        if (vibrato_rate != vibrato_rate_) {
            vibrato_rate_ = vibrato_rate;
            set_control(params_, kBowVibratoRate, vibrato_rate_);
        }
        if (portamento != portamento_) {
            portamento_ = portamento;
            set_control(params_, kBowPortamento, portamento_);
        }
        if (expression != expression_) {
            expression_ = expression;
            set_control(params_, kBowExpression, expression_);
        }
        if (bend != bend_) {
            bend_ = bend;
            instrument_->bend_editor_notes(bend_);
        }
        for (std::size_t note = 0; note < notes_.size(); ++note) {
            if (notes_[note] && !next_notes[note])
                instrument_->release_editor_note(static_cast<int>(note));
            else if (!notes_[note] && next_notes[note])
                instrument_->play_editor_note(static_cast<int>(note), 0.8f);
        }
        const auto pluck_id = [model[@"pluckId"] unsignedLongLongValue];
        if (pluck_id != pluck_id_) {
            NSDictionary* pluck = model[@"pluck"];
            const int note = [pluck[@"note"] intValue];
            const float position = [pluck[@"position"] floatValue];
            if (note >= 0 && note < 128 && std::isfinite(position) &&
                position >= 0.02f && position <= 0.5f &&
                instrument_->pluck_editor_note(note, position)) {
                pluck_id_ = pluck_id;
            }
        }
        notes_ = next_notes;
        mode_ = [model[@"mode"] isEqual:@"pro"] ? "pro" : "easy";
    }

    BowedStringInstrument* instrument_;
    format::ParamPort& params_;
    NSView* view_ = nil;
    std::array<bool, 128> notes_{};
    NSTimer* midi_visual_timer_ = nil;
    std::array<std::uint64_t, 2> rendered_notes_{};
    unsigned long long pluck_id_ = 0;
    NSUInteger playing_style_ = 0;
    float output_level_ = 0;
    float tuning_ = 0;
    float tone_ = 0;
    float speed_ = 0;
    float grip_ = 0;
    float attack_ = 0;
    float width_ = 0;
    float change_ = 0;
    float distance_ = 0;
    float width_mix_ = 0;
    float room_ = 0;
    float room_early_ = 0;
    float room_tail_ = 0;
    float sympathetic_ = 0;
    float stiffness_ = 0;
    float finger_noise_ = 0;
    float body_size_ = 0;
    float wood_ = 0;
    float resonance_ = 0;
    float wolf_tone_ = 0;
    float pressure_ = 0;
    float position_ = 0;
    float damping_ = 0;
    float vibrato_ = 0;
    float vibrato_rate_ = 0;
    float portamento_ = 0;
    float expression_ = 0.6f;
    float bend_ = 0.5f;
    std::string_view mode_ = "easy";
    std::shared_ptr<bool> observer_lifetime_;
    PhysicalStudioInstrumentPicker* picker_ = nil;
    NSRect picker_frame_ = NSZeroRect;
    __unsafe_unretained NSView* canvas_ = nil;
    BowedStringProfile active_profile_ = BowedStringProfile::cello;
    std::array<std::optional<Values>, 8> saved_values_{};
    NSDictionary* __strong saved_presets_[8]{};
    NSArray<NSString*>* __strong saved_pins_[8]{};
};

class StudioEditorFactory final : public format::EditorFactory {
public:
    bool supports(format::EditorRole role) const override {
        return role == format::EditorRole::editor;
    }

    std::unique_ptr<format::Editor> create(format::Processor& processor,
        format::EditorContext& context, format::EditorRole role) override {
        if (!supports(role)) return nullptr;
        return std::make_unique<StudioEditor>(
            static_cast<BowedStringInstrument&>(processor), context.params());
    }
};

}  // namespace

format::EditorFactory* bowed_string_editor_factory() {
    static StudioEditorFactory factory;
    return &factory;
}

class KeyboardCaptureInstrument final : public BowedStringInstrument {
public:
    KeyboardCaptureInstrument(BowedStringProfile profile, audio::RollingAudioCaptureBuffer& capture)
        : BowedStringInstrument(profile), capture_(capture) {}

    void process(audio::BufferView<float>& output, const audio::BufferView<const float>& input,
                 midi::MidiBuffer& midi_in, midi::MidiBuffer& midi_out,
                 const format::ProcessContext& context) override {
        BowedStringInstrument::process(output, input, midi_in, midi_out, context);
        capture_.append(output, output.num_samples());
    }

private:
    audio::RollingAudioCaptureBuffer& capture_;
};

std::unique_ptr<format::Processor> create_vellum_bowed_string(
    audio::RollingAudioCaptureBuffer* capture) {
    NSString* seed = [studio_bundle() pathForResource:@"physical-studio.snapshot" ofType:@"json"];
    auto* snapshot = dictionary(seed ? [NSData dataWithContentsOfFile:seed] : nil);
    NSString* instrument = snapshot[@"state"][@"model"][@"instrument"];
    auto profile = BowedStringProfile::cello;
    if ([instrument isEqual:@"violin"]) profile = BowedStringProfile::violin;
    else if ([instrument isEqual:@"viola"]) profile = BowedStringProfile::viola;
    else if ([instrument isEqual:@"double-bass"]) profile = BowedStringProfile::double_bass;
    if (capture) return std::make_unique<KeyboardCaptureInstrument>(profile, *capture);
    return std::make_unique<BowedStringInstrument>(profile);
}

static int render_section_ab(StudioEditor& editor, format::Processor& processor,
                             const std::filesystem::path& output,
                             std::span<const uint8_t> notes, bool dynamics, state::StateStore* sweep) {
    constexpr int sample_rate = 48000;
    constexpr int block_size = 512;
    const int frames = (dynamics ? 3 : 10) * sample_rate;
    const int hold = frames / 2;
    format::PrepareContext prepare;
    prepare.sample_rate = sample_rate;
    prepare.max_buffer_size = block_size;
    format::ProcessContext context;
    context.sample_rate = sample_rate;
    NSString* build_info_path = [studio_bundle() pathForResource:@"pulp-build-info" ofType:@"json"];
    NSDictionary* build_info = dictionary(build_info_path ? [NSData dataWithContentsOfFile:build_info_path] : nil);
    NSString* source_sha = build_info[@"product"][@"source_git_sha"];
    if (![source_sha isKindOfClass:NSString.class] || !source_sha.length)
        throw std::runtime_error("Offline render requires packaged source provenance");
    for (const auto profile : {BowedStringProfile::cello_section, BowedStringProfile::violin_section,
                               BowedStringProfile::viola_section, BowedStringProfile::double_bass_section}) {
        if (sweep && profile != BowedStringProfile::cello_section) continue;
        const auto voicing = bowed_string_voicing(profile);
        if (!editor.has_instrument_picker() || !editor.verify_picker_selection(profile))
            throw std::runtime_error("Could not select " + std::string(voicing.name));
        constexpr std::array<int, 5> levels{19, 38, 64, 89, 114};
        constexpr std::array<int, 5> settings{15, 30, 50, 70, 85};
        for (const uint8_t note : notes) for (int step = 0; step < (sweep ? 10 : 5); ++step) {
            const int cc = sweep ? 89 : levels[step];
            const int setting = settings[step % 5];
            if (sweep) {
                sweep->set_normalized(kBowExpression, 0.60f);
                sweep->set_normalized(kBowPosition, step < 5 ? setting / 100.f : voicing.position / 100.f);
                sweep->set_normalized(kBowForce, step >= 5 ? setting / 100.f : voicing.force / 100.f);
            }
            if (!dynamics && cc != levels.front()) continue;
            processor.prepare(prepare);
            // Match the host's initial parameter write at the start of the sweep.
            if (sweep) sweep->set_normalized(kBowExpression, cc / 127.0f);
            audio::AudioFileData samples;
            samples.sample_rate = sample_rate;
            samples.channels.assign(2, std::vector<float>(frames));
            float peak = 0.0f;
            for (int pos = sweep ? 0 : -block_size; pos < frames; pos += block_size) {
                const int count = std::min(block_size, frames - pos);
                std::array<float, block_size> left{}, right{};
                float* channels[] = {left.data(), right.data()};
                midi::MidiBuffer midi_in, midi_out;
                if (pos < 0) {
                    if (dynamics) {
                        midi_in.add(midi::MidiEvent::cc(0, 1, 0));
                        midi_in.add(midi::MidiEvent::cc(0, 7, 100));
                        midi_in.add(midi::MidiEvent::cc(0, 11, cc));
                    } else for (const uint8_t controller : {7, 11, 2})
                        midi_in.add(midi::MidiEvent::cc(0, controller, 100));
                } else if (pos == 0) {
                    midi_in.add(midi::MidiEvent::note_on(0, note, 100));
                } else if (pos <= hold && hold < pos + count) {
                    auto release = midi::MidiEvent::note_off(0, note, 0);
                    release.sample_offset = hold - pos;
                    midi_in.add(release);
                }
                context.num_samples = count;
                audio::BufferView<float> buffer(channels, 2, count);
                processor.process(buffer, {}, midi_in, midi_out, context);
                for (int channel = 0; channel < 2; ++channel) {
                    for (int frame = 0; frame < count; ++frame) {
                        const float value = channels[channel][frame];
                        if (!std::isfinite(value) || std::abs(value) >= 1.0f)
                            throw std::runtime_error("Invalid section audio");
                        if (pos >= 0) samples.channels[channel][pos + frame] = value;
                        if (pos >= 0 && pos < hold) peak = std::max(peak, std::abs(value));
                    }
                }
            }
            const auto path = sweep ? output / (std::string(step < 5 ? "position-" : "pressure-") +
                std::to_string(setting) + ".wav") : output / (std::string(voicing.id) + "-" + std::to_string(note) + (dynamics ? "-cc11-" + std::to_string(cc) : "") + ".wav");
            if (peak <= 0.001f || samples.channels[0] == samples.channels[1])
                throw std::runtime_error("Expected a sounding stereo section");
            if (!audio::write_wav_file(path.string(), samples, audio::WavBitDepth::Float32))
                throw std::runtime_error("Could not write section WAV");
            const auto configuration = std::string(voicing.id) + ":" + std::to_string(note) +
                ":" + path.stem().string();
            const audio::PerformanceRenderProvenance provenance{
                source_sha.UTF8String, configuration, kBowedFingerVariationSeed, true};
            if (!provenance.valid())
                throw std::runtime_error("Missing section render provenance");
            auto receipt_path = path;
            receipt_path.replace_extension(".json");
            const auto file = receipt_path.string();
            NSDictionary* receipt = @{
                @"source": source_sha, @"configuration": @(configuration.c_str()),
                @"seed": @(provenance.seed), @"offline": @(provenance.offline),
                @"build": build_info, @"midi_note": @(note), @"velocity": @100,
                @"sample_rate": @(sample_rate), @"block_size": @(block_size),
                @"note_off_sample": @(hold), @"frames": @(frames),
                @"expression_cc": @(dynamics ? cc : 100), @"peak": @(peak),
            };
            NSData* encoded = [NSJSONSerialization dataWithJSONObject:receipt
                options:NSJSONWritingPrettyPrinted | NSJSONWritingSortedKeys error:nullptr];
            if (![encoded writeToFile:@(file.c_str()) atomically:YES])
                throw std::runtime_error("Could not write section render provenance");
            std::cout << voicing.name << " MIDI " << int(note) << " peak " << peak << '\n';
        }
    }
    return 0;
}

int verify_vellum_editor(const char* output_directory, std::span<const uint8_t> section_notes, bool dynamics, bool presentation, bool burst, bool controls, bool cello_sweep, bool sustained) {
    const bool render_sections = !section_notes.empty();
    @autoreleasepool {
        auto* application = [NSApplication sharedApplication];
        if (!presentation || burst)
            [application setActivationPolicy:NSApplicationActivationPolicyProhibited];
        const std::filesystem::path output(output_directory);
        std::filesystem::create_directories(output);
        float cello_bow_x = 800, cello_bow_y = 267;
        float cello_pluck_x = 537, cello_pluck_y = 267;
        NSString* seed = [studio_bundle() pathForResource:@"physical-studio.snapshot" ofType:@"json"];
        if (seed) {
            NSDictionary* snapshot = dictionary([NSData dataWithContentsOfFile:seed]);
            NSDictionary* contacts = snapshot[@"state"][@"model"][@"stageContacts"];
            if (contacts) {
                const auto point = [&](NSString* key, float& x, float& y) {
                    NSArray* values = contacts[key];
                    if (![values isKindOfClass:NSArray.class] || values.count != 2 ||
                        ![values[0] isKindOfClass:NSNumber.class] ||
                        ![values[1] isKindOfClass:NSNumber.class])
                        throw std::runtime_error("Invalid imported cello contact point");
                    x = [values[0] floatValue];
                    y = [values[1] floatValue];
                    if (!std::isfinite(x) || !std::isfinite(y) || x < 0 || x > 1280 || y < 0 || y > 800)
                        throw std::runtime_error("Imported cello contact point is outside the editor");
                };
                point(@"bow", cello_bow_x, cello_bow_y);
                point(@"pluck", cello_pluck_x, cello_pluck_y);
            }
        }
        auto processor = create_vellum_bowed_string();
        state::StateStore store;
        processor->set_state_store(&store);
        processor->define_parameters(store);
        store.set_normalized(kBowForce, 0.55f);
        store.set_normalized(kBowPosition, 0.4f);
        store.set_normalized(kBowVibrato, 0.35f);
        store.set_normalized(kBowVibratoRate, 0.5f);
        store.set_normalized(kBowPortamento, 0.2f);
        format::PrepareContext prepare;
        prepare.sample_rate = 48000;
        prepare.max_buffer_size = render_sections ? 512 : 128;
        processor->prepare(prepare);
        auto session = format::ContractEditorSession::create(
            *processor, store, *processor->editor_factory(), {.offscreen = !presentation || burst},
            format::ContractEditorSession::IdleSource::host_driven);
        const auto frame = NSMakeRect(0, 0, 1280, 800);
        auto* window = [[NSWindow alloc] initWithContentRect:frame
            styleMask:NSWindowStyleMaskTitled backing:NSBackingStoreBuffered defer:NO];
        window.releasedWhenClosed = NO;
        auto* parent = [[NSView alloc] initWithFrame:frame];
        window.contentView = parent;
        if (!session || !session->attach({format::NativeParentKind::cocoa_view, (__bridge void*)parent}))
            return 1;
        auto& editor = static_cast<StudioEditor&>(*session->editor());
        if (render_sections) {
            try {
                return render_section_ab(editor, *processor, output, section_notes, dynamics, cello_sweep ? &store : nullptr);
            } catch (const std::exception& error) {
                std::cerr << error.what() << '\n';
                return 1;
            }
        }
        using vellum::app_host::PointerPhase;
        using Clock = std::chrono::steady_clock;
        const auto trace_epoch = Clock::now();
        enum class TraceTrack { input = 1, audio_completion = 4, frame_capture = 5 };
        struct TraceSlice {
            const char* name;
            long long start_us;
            long long duration_us;
            TraceTrack track;
        };
        std::vector<TraceSlice> slices;
        const auto trace_between = [&](const char* name, Clock::time_point start, Clock::time_point end,
                                       TraceTrack track = TraceTrack::input) {
            const auto micros = [](auto duration) {
                return std::chrono::duration_cast<std::chrono::microseconds>(duration).count();
            };
            slices.push_back({name, micros(start - trace_epoch), micros(end - start), track});
        };
        const auto trace = [&](const char* name, Clock::time_point start) {
            trace_between(name, start, Clock::now());
        };
        const auto write_interaction_trace = [&] {
            std::ofstream timing(output / "perfetto-interaction.json");
            timing << "{\"traceEvents\":[";
            const char* separator = "";
            for (const auto& slice : slices) {
                timing << separator << "{\"name\":\"" << slice.name
                       << "\",\"cat\":\"BowedString verifier\",\"ph\":\"X\",\"pid\":1,\"tid\":"
                       << static_cast<int>(slice.track) << ",\"ts\":"
                       << slice.start_us << ",\"dur\":" << slice.duration_us << '}';
                separator = ",";
            }
            timing << "]}\n";
            return timing ? 0 : 1;
        };
        NSView* mouse_target = nil;
        const auto pointer = [&](PointerPhase phase, float x, float y, const char* name = nullptr) {
            const auto started = Clock::now();
            const auto size = editor.size();
            const auto scale = static_cast<double>(size.width) / studio_width;
            const NSPoint location = [parent convertPoint:NSMakePoint(x * scale, size.height - y * scale)
                                                  toView:nil];
            const auto send_mouse = [&](NSEventType type, NSInteger clicks) {
                return [NSEvent mouseEventWithType:type location:location modifierFlags:0
                    timestamp:0 windowNumber:window.windowNumber context:nil
                    eventNumber:0 clickCount:clicks pressure:type == NSEventTypeLeftMouseUp ? 0 : 1];
            };
            if (phase == PointerPhase::down) {
                mouse_target = [parent hitTest:location];
                if (!mouse_target || mouse_target == parent)
                    throw std::runtime_error("Cocoa hit testing missed the imported editor");
                [mouse_target mouseDown:send_mouse(NSEventTypeLeftMouseDown, 1)];
            } else if (phase == PointerPhase::move) {
                [mouse_target mouseDragged:send_mouse(NSEventTypeLeftMouseDragged, 1)];
            } else if (phase == PointerPhase::up) {
                [mouse_target mouseUp:send_mouse(NSEventTypeLeftMouseUp, 1)];
                mouse_target = nil;
            } else {
                throw std::runtime_error("Unsupported Cocoa test gesture");
            }
            if (name == nullptr) {
                name = phase == PointerPhase::down ? "mouseDown"
                    : phase == PointerPhase::move ? "mouseDragged" : "mouseUp";
            }
            trace(name, started);
        };
        if (presentation) {
            // Diagnostic process only. Observe actual Metal presentation, independently
            // of display-link ticks and synchronous event-handler timings.
            struct Frame {
                double acquired;
                double presented;
                double callback;
            };
            struct Frames {
                std::mutex mutex;
                std::vector<Frame> samples;
                int requested = 0;
                int acquired = 0;
            };
            auto frames = std::make_shared<Frames>();
            CALayer* editor_layer = editor.editor_layer();
            if (!burst && ![editor_layer isKindOfClass:CAMetalLayer.class]) return 1;
            auto method = class_getInstanceMethod(CAMetalLayer.class, @selector(nextDrawable));
            if (!method) return 1;
            auto original = method_getImplementation(method);
            auto hook = imp_implementationWithBlock(^id<CAMetalDrawable>(CAMetalLayer* layer) {
                auto drawable = reinterpret_cast<id<CAMetalDrawable>(*)(id, SEL)>(original)(
                    layer, @selector(nextDrawable));
                if (layer != editor_layer) return drawable;
                const double acquired = CACurrentMediaTime();
                {
                    std::lock_guard guard(frames->mutex);
                    ++frames->requested;
                    if (drawable) ++frames->acquired;
                }
                [drawable addPresentedHandler:^(id<MTLDrawable> item) {
                    const double callback = CACurrentMediaTime();
                    std::lock_guard guard(frames->mutex);
                    frames->samples.push_back({acquired, item.presentedTime, callback});
                }];
                return drawable;
            });
            if (!burst) method_setImplementation(method, hook);
            [window center];
            if (!burst) [window orderFrontRegardless];
            const auto pump = [](double until) {
                do {
                    @autoreleasepool {
                        NSEvent* event = [NSApp nextEventMatchingMask:NSEventMaskAny
                            untilDate:[NSDate dateWithTimeIntervalSinceNow:0.001]
                            inMode:NSDefaultRunLoopMode dequeue:YES];
                        if (event) [NSApp sendEvent:event];
                        [NSApp updateWindows];
                    }
                } while (CACurrentMediaTime() < until);
            };
            pump(CACurrentMediaTime() + 0.5);
            // A drawable callback can arrive even when no pixels reached the desktop.
            // Latch visibility loss so uncovering the window cannot rescue a partial trace.
            const auto visible_on_desktop = ^BOOL {
                return window.isVisible && (window.occlusionState & NSWindowOcclusionStateVisible);
            };
            __block BOOL uninterrupted = !burst && visible_on_desktop();
            id observer = nil;
            if (!burst) {
                observer = [NSNotificationCenter.defaultCenter
                    addObserverForName:NSWindowDidChangeOcclusionStateNotification object:window
                    queue:nil usingBlock:^(NSNotification*) {
                        if (!visible_on_desktop()) uninterrupted = NO;
                    }];
            }
            const double epoch = CACurrentMediaTime();
            const auto offset = std::chrono::duration_cast<std::chrono::microseconds>(
                Clock::now() - trace_epoch).count();
            std::ofstream values(output / "pressure.csv");
            values << "step,expected,actual\n";
            int changes = 0;
            bool bow_verified = false;
            try {
                if (sustained) {
                    // Run the instrument at audio cadence concurrently with UI
                    // presentation. This diagnostic does not open an audio device.
                    Clock::time_point capture_complete{};
                    const auto frame_bytes = [&](const std::string& name) {
                        const auto start = Clock::now();
                        std::vector<std::uint8_t> bytes;
                        if (!editor.capture_png(bytes))
                            throw std::runtime_error("Failed to capture sustained bow frame");
                        // Stop the render measurement before disk I/O. This measures
                        // Skia capture and PNG encoding, not monitor presentation.
                        capture_complete = Clock::now();
                        trace_between("sustainedBowCapture", start, capture_complete);
                        std::ofstream file(output / name, std::ios::binary);
                        file.write(reinterpret_cast<const char*>(bytes.data()), bytes.size());
                        if (!file) throw std::runtime_error("Could not write sustained bow frame");
                        return bytes;
                    };
                    const auto idle_frame = burst ? frame_bytes("before-bow.png") : std::vector<std::uint8_t>{};
                    float peak = 0.0f;
                    Clock::time_point first_audible_block{};
                    Clock::time_point first_changed_frame{};
                    std::jthread audio([&](std::stop_token stop) {
                        constexpr int block = 128;
                        std::array<float, block> left{}, right{};
                        float* channels[] = {left.data(), right.data()};
                        audio::BufferView<float> out(channels, 2, block);
                        format::ProcessContext context;
                        context.sample_rate = 48000;
                        context.num_samples = block;
                        const auto interval = std::chrono::duration_cast<Clock::duration>(
                            std::chrono::duration<double>(block / 48000.0));
                        auto deadline = Clock::now();
                        while (!stop.stop_requested()) {
                            midi::MidiBuffer events, replies;
                            processor->process(out, {}, events, replies, context);
                            for (float sample : left) peak = std::max(std::abs(sample), peak);
                            if (peak >= 0.001f && first_audible_block == Clock::time_point{})
                                first_audible_block = Clock::now();
                            deadline += interval;
                            std::this_thread::sleep_until(deadline);
                        }
                    });
                    const auto bow_input = Clock::now();
                    pointer(PointerPhase::down, cello_bow_x, cello_bow_y);
                    pointer(PointerPhase::move, cello_bow_x + 36, cello_bow_y + 38);
                    if (!editor.note_held(57)) throw std::runtime_error("Bow did not engage A3");
                    if (burst) {
                        std::vector<std::vector<std::uint8_t>> frames_seen;
                        for (int i = 0; i < 12; ++i) {
                            // The initial sample has no artificial 100 ms wait. Later
                            // samples remain spaced to test continued animation.
                            if (i != 0) pump(CACurrentMediaTime() + 0.075);
                            auto image = frame_bytes("hold-" + std::to_string(i) + ".png");
                            if (first_changed_frame == Clock::time_point{} && image != idle_frame)
                                first_changed_frame = capture_complete;
                            if (std::find(frames_seen.begin(), frames_seen.end(), image) == frames_seen.end())
                                frames_seen.push_back(std::move(image));
                        }
                        if (frames_seen.size() < 6)
                            throw std::runtime_error("Held string animation did not keep moving");
                        std::cout << frames_seen.size() << " distinct held frames\n";
                    } else {
                        pump(epoch + 3.0);
                    }
                    pointer(PointerPhase::up, cello_bow_x + 36, cello_bow_y + 38);
                    if (burst) {
                        pump(CACurrentMediaTime() + 0.1);
                        const auto released = frame_bytes("released.png");
                        pump(CACurrentMediaTime() + 0.1);
                        if (released != frame_bytes("settled.png"))
                            throw std::runtime_error("String motion persisted after release");
                    }
                    audio.request_stop();
                    audio.join();
                    if (first_audible_block <= bow_input)
                        throw std::runtime_error("No post-input audible audio block in bow trace");
                    trace_between("bowInputToAudibleBlock", bow_input, first_audible_block,
                                  TraceTrack::audio_completion);
                    if (burst) {
                        if (first_changed_frame <= bow_input)
                            throw std::runtime_error("No post-input changed frame in bow trace");
                        trace_between("bowInputToChangedPng", bow_input, first_changed_frame,
                                      TraceTrack::frame_capture);
                    }
                    if (editor.note_held(57) || peak < 0.001f)
                        throw std::runtime_error("Bow trace did not sound and release A3");
                    std::cout << "Sustained A3 peak " << peak << '\n';
                    bow_verified = true;
                } else {
                    pointer(PointerPhase::down, 89, 567);
                    for (int i = 1; i <= 96; ++i) {
                        auto before = store.get_normalized(kBowForce);
                        // Interleave unrelated hover motion with captured drags.
                        if (i % 6 == 0) {
                            [mouse_target mouseMoved:[NSEvent mouseEventWithType:NSEventTypeMouseMoved
                                location:[parent convertPoint:NSMakePoint(300, 400) toView:nil]
                                modifierFlags:0 timestamp:0 windowNumber:window.windowNumber
                                context:nil eventNumber:0 clickCount:0 pressure:0]];
                            if (store.get_normalized(kBowForce) != before)
                                throw std::runtime_error("Hover modified captured bow pressure");
                        }
                        const int step = 24 - std::abs(i % 48 - 24);
                        pointer(PointerPhase::move, 89, 567 - step * 3);
                        const float actual = store.get_normalized(kBowForce);
                        const float expected = 0.55f + step * 0.015f;
                        values << i << ',' << expected << ',' << actual << '\n';
                        changes += before != actual && std::abs(expected - actual) < 1e-4;
                        if (!burst) pump(epoch + i / 60.0);
                    }
                    pointer(PointerPhase::up, 89, 567);
                }
            } catch (const std::exception& e) {
                std::cerr << e.what() << '\n';
                changes = 0;
            }
            const double end = CACurrentMediaTime();
            pump(end + 0.4);
            if (!burst) method_setImplementation(method, original);
            imp_removeBlock(hook);
            const bool visible = window.isVisible;
            const bool unoccluded = (window.occlusionState & NSWindowOcclusionStateVisible) != 0;
            if (observer) [NSNotificationCenter.defaultCenter removeObserver:observer];
            const bool complete_view = uninterrupted && visible && unoccluded;
            [window orderOut:nil];
            std::lock_guard guard(frames->mutex);
            std::vector<double> presentation_times;
            if (!burst) {
                // Some virtual GPUs invoke the handler with no presentation
                // timestamp. Preserve both clocks and never substitute one for the other.
                std::ofstream timing(output / "drawables.csv");
                timing << "acquired_us,presented_us,callback_us,has_presented_time\n";
                const auto relative = [&](double t) { return std::llround((t - epoch) * 1e6); };
                for (const auto& sample : frames->samples) {
                    const bool timed = std::isfinite(sample.presented) && sample.presented > 0;
                    timing << relative(sample.acquired) << ','
                           << (timed ? relative(sample.presented) : 0) << ','
                           << relative(sample.callback) << ',' << timed << '\n';
                    if (timed && sample.acquired >= epoch && sample.presented >= sample.acquired &&
                        sample.presented <= sample.callback && sample.presented <= end)
                        presentation_times.push_back(sample.presented);
                }
                timing.close();
                if (!timing) return 1;
                std::sort(presentation_times.begin(), presentation_times.end());
            }
            std::ofstream log(output / "drag.json");
            log << "[";
            for (const auto& slice : slices)
                log << R"({"ph":"X","pid":1,"tid":)" << static_cast<int>(slice.track)
                    << R"(,"name":")" << slice.name
                    << R"(","ts":)" << slice.start_us - offset << R"(,"dur":)" << slice.duration_us << "},";
            double last = 0;
            int presented = 0;
            for (double t : presentation_times) {
                if (last) log << R"({"ph":"X","pid":1,"tid":2,"name":"presentationInterval","ts":)"
                    << std::llround((last-epoch)*1e6) << R"(,"dur":)" << (std::llround((t-epoch)*1e6) - std::llround((last-epoch)*1e6)) << "},";
                last = t;
                ++presented;
            }
            log << R"({"ph":"X","pid":1,"tid":3,"name":")" << (sustained ? "sustainedBow" : "drag")
                << R"(","ts":0,"dur":)"
                << std::llround((end-epoch)*1e6)
                << R"(,"args":{"live":)" << (burst ? "false" : "true")
                << R"(,"continuouslyVisible":)" << (complete_view ? "true" : "false")
                << R"(,"presentations":)" << presented << "}}]";
            log.close();
            if (!sustained) std::cerr << changes << " changes, ";
            if (!burst) std::cerr << presented << " presentations in " << end-epoch << " s\n";
            if (!burst) {
                if (!complete_view) std::cerr << "Invalid live trace: window hidden or occluded during measurement\n";
                std::cerr << "Window visible=" << visible << " unoccluded=" << unoccluded
                          << " | drawable requests=" << frames->requested
                          << " acquired=" << frames->acquired
                          << " callbacks=" << frames->samples.size() << '\n';
            }
            return log && values && (burst || (complete_view && presented >= 2)) && (sustained ? bow_verified : changes == 96) ? 0 : 1;
        }
        const auto click = [&](float x, float y) {
            pointer(PointerPhase::down, x, y);
            pointer(PointerPhase::up, x, y);
        };
        const auto capture = [&](const char* name) {
            const auto started = Clock::now();
            std::vector<std::uint8_t> png;
            if (!editor.capture_png(png)) throw std::runtime_error("frame capture failed");
            std::ofstream stream(output / name, std::ios::binary);
            stream.write(reinterpret_cast<const char*>(png.data()), png.size());
            if (!stream) throw std::runtime_error("frame write failed");
            trace("Skia capture and PNG write", started);
            return png;
        };
        // Sample the shared span of all string plates before the bow and
        // bridge, whose positions intentionally change during a gesture.
        const auto string_span = [](const std::vector<std::uint8_t>& png) {
            NSBitmapImageRep* image = [NSBitmapImageRep imageRepWithData:
                [NSData dataWithBytes:png.data() length:png.size()]];
            constexpr NSInteger x = 365, y = 245, width = 430, height = 80;
            if (!image || image.isPlanar || image.bitsPerSample != 8 ||
                (image.bitsPerPixel != 24 && image.bitsPerPixel != 32) ||
                image.pixelsWide < x + width || image.pixelsHigh < y + height ||
                !image.bitmapData)
                throw std::runtime_error("Cannot read the rendered string span");
            const auto bytes_per_pixel = image.bitsPerPixel / 8;
            const auto row_bytes = width * bytes_per_pixel;
            std::vector<std::uint8_t> pixels;
            pixels.reserve(row_bytes * height);
            for (NSInteger row = y; row < y + height; ++row) {
                const auto* start = image.bitmapData + row * image.bytesPerRow + x * bytes_per_pixel;
                pixels.insert(pixels.end(), start, start + row_bytes);
            }
            return pixels;
        };
        std::array<float, 128> left{}, right{};
        float* buffers[] = {left.data(), right.data()};
        pulp::audio::BufferView<float> out(buffers, 2, left.size());
        const pulp::audio::BufferView<const float> in(nullptr, 0, left.size());
        format::ProcessContext context;
        context.sample_rate = 48000;
        context.num_samples = left.size();
        const auto render = [&](int blocks) {
            float peak = 0;
            for (int block = 0; block < blocks; ++block) {
                midi::MidiBuffer midi_in, midi_out;
                processor->process(out, in, midi_in, midi_out, context);
                for (float sample : left) {
                    if (!std::isfinite(sample)) throw std::runtime_error("non-finite audio");
                    peak = std::max(peak, std::abs(sample));
                }
            }
            return peak;
        };
        try {
            const auto idle = capture("easy.png");
            NSBitmapImageRep* idle_image = [NSBitmapImageRep imageRepWithData:
                [NSData dataWithBytes:idle.data() length:idle.size()]];
            if (!idle_image || idle_image.pixelsWide != 1280 || idle_image.pixelsHigh != 800)
                throw std::runtime_error("Cannot read the packaged editor orientation frame");
            // The authored header is dark and the white keys occupy the bottom
            // of the frame. Sample mirrored rows to catch a vertical inversion
            // at the same capture boundary the packaged verifier exercises.
            const auto row_brightness = [&](NSInteger y) {
                double brightness = 0;
                for (NSInteger x = 450; x < 780; x += 5) {
                    NSColor* color = [[idle_image colorAtX:x y:y]
                        colorUsingColorSpace:NSColorSpace.sRGBColorSpace];
                    brightness += color.redComponent;
                }
                return brightness / 66.0;
            };
            if (row_brightness(763) - row_brightness(36) < 0.30)
                throw std::runtime_error("Packaged editor orientation mismatch: expected piano keys below the header");
            NSString* image_manifest = [studio_bundle()
                pathForResource:@"physical-studio.js.images" ofType:@"json"];
            NSDictionary* assets = dictionary(image_manifest ? [NSData dataWithContentsOfFile:image_manifest] : nil);
            bool cello_plate_verified = false;
            for (id encoded in assets.allValues) {
                if (![encoded isKindOfClass:NSString.class]) continue;
                NSData* bytes = [[NSData alloc] initWithBase64EncodedString:encoded options:0];
                if (!bytes) continue;
                NSBitmapImageRep* plate = [NSBitmapImageRep imageRepWithData:bytes];
                // The authored Cello plate is centered below the 52 px header.
                // This also catches a flipped image inside an upright frame.
                if (plate.pixelsWide != 926 || plate.pixelsHigh != 480) continue;
                const auto error = [&](bool flipped) {
                    double total = 0.0;
                    int count = 0;
                    for (NSInteger y = 0; y < 480; y += 4) {
                        if (y >= 148 && y <= 292) continue; // live string overlay
                        for (NSInteger x = 0; x < 926; x += 4) {
                            NSColor* source = [[plate colorAtX:x y:flipped ? 479 - y : y]
                                colorUsingColorSpace:NSColorSpace.sRGBColorSpace];
                            if (!source || source.alphaComponent < 0.98) continue;
                            NSColor* pixel = [[idle_image colorAtX:177 + x y:52 + y]
                                colorUsingColorSpace:NSColorSpace.sRGBColorSpace];
                            total += std::abs(source.redComponent - pixel.redComponent)
                                + std::abs(source.greenComponent - pixel.greenComponent)
                                + std::abs(source.blueComponent - pixel.blueComponent);
                            ++count;
                        }
                    }
                    return count > 0 ? total / (3 * count) : 1.0;
                };
                const auto upright_error = error(false);
                const auto flipped_error = error(true);
                if (upright_error > 0.08 || flipped_error - upright_error < 0.12)
                    throw std::runtime_error("Packaged Cello plate orientation or placement mismatch");
                std::cout << "Cello plate RGB error: upright " << upright_error
                          << ", flipped reference " << flipped_error << '\n';
                cello_plate_verified = true;
                break;
            }
            if (static_cast<BowedStringInstrument&>(*processor).editor_profile() == BowedStringProfile::cello &&
                !cello_plate_verified)
                throw std::runtime_error("Packaged Cello orientation reference is missing");
            const float initial_wood = store.get_normalized(kBowWood);
            const auto check_sound = [&](float x, float wood, const char* frame) {
                const auto before = store.get_normalized(kBowWood);
                click(x, 26);
                const auto actual = store.get_normalized(kBowWood);
                const bool repainted = capture(frame) != idle;
                if (!repainted || !(std::abs(actual - wood) < 1e-5f)) {
                    throw std::runtime_error(std::string("Preset verification failed for ") + frame +
                        ": repainted=" + (repainted ? "yes" : "no") +
                        ", wood before=" + std::to_string(before) +
                        ", actual=" + std::to_string(actual) +
                        ", expected=" + std::to_string(wood));
                }
            };
            check_sound(776, 0.72f, "preset-next.png");
            check_sound(640, 0.22f, "preset-label.png");
            check_sound(504, 0.72f, "preset-previous.png");
            click(504, 26);
            if (!(std::abs(store.get_normalized(kBowWood) - initial_wood) < 1e-5f))
                throw std::runtime_error("Preset did not restore original wood");
            if (controls) {
                click(1211, 26);
                struct Control { state::ParamID id; const char* name; float x, y; };
                for (const Control c : {Control{kBowSpeed, "speed", 207, 626},
                                        Control{kBowPosition, "position", 828, 626}, Control{kBowGrip, "grip", 828, 672},
                                        Control{kBowAttack, "attack", 828, 718},
                                        Control{kBowWidth, "width", 207, 672},
                                        Control{kBowChangeNoise, "change", 207, 718},
                                        Control{kBowDistance, "distance", 828, 626},
                                        Control{kBowStereoWidth, "stereo-width", 207, 672},
                                        Control{kBowRoom, "room", 207, 626},
                                        Control{kBowEarly, "early", 828, 672},
                                        Control{kBowTail, "tail", 207, 718},
                                        Control{kBowSympathetic, "sympathetic", 207, 672},
                                        Control{kBowStiffness, "stiffness", 207, 626},
                                        Control{kBowDecay, "string-damping", 828, 626},
                                        Control{kBowFingerNoise, "finger", 828, 672},
                                        Control{kBowBodySize, "body-size", 207, 626},
                                        Control{kBowWood, "wood", 828, 626},
                                        Control{kBowResonance, "resonance", 207, 672},
                                        Control{kBowWolf, "wolf-tone", 828, 672},
                                        Control{kBowLevel, "output-level", 828, 718},
                                        Control{kBowTune, "tuning", 207, 718},
                                        Control{kBowTone, "tone", 207, 718}}) {
                    const bool body = c.id >= kBowBodySize || c.id == kBowTone;
                    const bool inverted = c.id == kBowDecay;
                    const bool strings = (c.id >= kBowSympathetic && !body) || c.id == kBowTune || inverted;
                    const bool space = (c.id >= kBowDistance && !strings && !body) || c.id == kBowLevel;
                    const bool needs_room = c.id == kBowEarly || c.id == kBowTail;
                    if (space) click(260, 578);
                    if (strings) click(134, 578);
                    if (body) click(194, 578);
                    if (needs_room) click(430, 626);
                    const auto slider_value = [&] {
                        const float normalized = store.get_normalized(c.id);
                        return inverted ? 1.0f - normalized : normalized;
                    };
                    const auto set = [&](float value) {
                        click(c.x + 279 * value, c.y);
                        if (std::abs(slider_value() - value) > 0.005f)
                            throw std::runtime_error(std::string("Unbound bow control: ") + c.name);
                    };
                    const float original = slider_value();
                    std::vector<float> baseline;
                    double low_damping_release_ratio = 0;
                    for (int take = 0; take < 3; ++take) {
                        if (take == 1) {
                            pointer(PointerPhase::down, c.x + 279 * 0.15f, c.y);
                            pointer(PointerPhase::move, c.x + 279 * 0.85f, c.y, "Pro Studio thumb drag");
                            const float dragged = slider_value();
                            pointer(PointerPhase::up, c.x + 279 * 0.85f, c.y);
                            if (std::abs(dragged - 0.85f) > 0.005f)
                                throw std::runtime_error(std::string("Pro Studio thumb did not drag: ") + c.name);
                        } else {
                            set(0.15f);
                        }
                        processor->prepare(prepare);
                        audio::AudioFileData samples;
                        samples.sample_rate = 48000;
                        const bool measure_stereo = c.id == kBowStereoWidth;
                        samples.channels.resize(measure_stereo ? 2 : 1);
                        double side_energy = 0;
                        auto& data = samples.channels.front();
                        for (int block = 0; block < 750; ++block) {
                            midi::MidiBuffer events, replies;
                            if (block == 0) events.add(midi::MidiEvent::note_on(0, 57, 100));
                            if (block == 375) events.add(midi::MidiEvent::note_off(0, 57, 0));
                            processor->process(out, in, events, replies, context);
                            data.insert(data.end(), left.begin(), left.end());
                            if (measure_stereo) {
                                samples.channels[1].insert(samples.channels[1].end(), right.begin(), right.end());
                                for (size_t i = 0; i < left.size(); ++i)
                                    side_energy += std::pow(left[i] - right[i], 2);
                            }
                        }
                        if (measure_stereo && (take == 1 ? side_energy < 0.001 : side_energy != 0))
                            throw std::runtime_error("Stereo width did not change side energy");
                        double energy = 0, difference = 0;
                        if (!take) baseline = data;
                        for (size_t n = 0; n < data.size(); ++n) {
                            if (!std::isfinite(data[n]) || std::abs(data[n]) > 1)
                                throw std::runtime_error("Invalid bow sweep audio");
                            energy += data[n] * data[n];
                            difference += std::pow(data[n] - baseline[n], 2);
                        }
                        if (inverted) {
                            const auto note_off = data.size() / 2;
                            const auto window = static_cast<std::size_t>(samples.sample_rate / 10);
                            double held = 0;
                            double release = 0;
                            for (std::size_t n = 0; n < window; ++n) {
                                const float sustain = data[note_off - window + n];
                                const float tail = data[note_off + window / 2 + n];
                                held += sustain * sustain;
                                release += tail * tail;
                            }
                            if (!(held > 0))
                                throw std::runtime_error("String damping produced no sustained note");
                            const double ratio = release / held;
                            if (!take) low_damping_release_ratio = ratio;
                            if (take == 1 && !(ratio < 0.5 * low_damping_release_ratio))
                                throw std::runtime_error("Increased String damping did not shorten the note release");
                            std::cout << "String damping release-to-sustain energy " << ratio << '\n';
                        }
                        std::cout << c.name << " take " << take << " delta RMS "
                                  << std::sqrt(difference / data.size()) << std::endl;
                        if (energy < 0.01 || (take == 1 ? difference < 0.001 : difference != 0))
                            throw std::runtime_error("Silent, inert or non-repeatable bow control");
                        const auto stem = std::string(c.name) + "-" + std::to_string(take);
                        if (!audio::write_wav_file((output / (stem + ".wav")).string(), samples,
                                                   audio::WavBitDepth::Float32))
                            throw std::runtime_error("Could not save bow control audio");
                        capture((stem + ".png").c_str());
                    }
                    set(original);
                    click(c.x + 397, c.y);
                    click(1141, 26);
                    pointer(PointerPhase::down, 589, 567);
                    const int end_y = original < 0.2f ? 527 : 607;
                    pointer(PointerPhase::move, 589, end_y, "Easy pinned dial drag");
                    pointer(PointerPhase::up, 589, end_y);
                    const float expected = original + (end_y == 527 ? 0.2f : -0.2f);
                    if (std::abs(slider_value() - expected) > 0.006f)
                        throw std::runtime_error(std::string("Unbound pinned dial: ") + c.name);
                    click(1211, 26);
                    if (space) click(260, 578);
                    if (strings) click(134, 578);
                    if (body) click(194, 578);
                    click(c.x + 397, c.y);
                    set(original);
                    if (needs_room) click(207, 626);
                }
                return write_interaction_trace();
            }
            const auto instrument_name = processor->descriptor().name;
            if (instrument_name == "Cello") {
                constexpr std::array<float, 4> style_x{731, 878, 1022, 1166};
                auto before = idle;
                for (const auto style : {1, 2, 3, 0}) {
                    click(style_x[style], 595);
                    const auto frame = capture(("playing-style-" + std::to_string(style) + ".png").c_str());
                    const float actual = store.get_normalized(kBowPlayingStyle);
                    if (std::abs(actual - style / 3.0f) > 1e-5)
                        throw std::runtime_error("Playing style " + std::to_string(style) +
                            " did not reach the native parameter (normalized value " +
                            std::to_string(actual) + ")");
                    if (frame == before)
                        throw std::runtime_error("Playing style " + std::to_string(style) +
                            " reached the parameter but did not change the rendered frame");
                    before = frame;
                }
            }
            if (instrument_name != "Cello") {
                const bool bass = instrument_name == "Double Bass";
                const int keyboard_note = bass ? 36 : 60;
                const int bow_note = bass ? 43 : instrument_name == "Viola" ? 69 : 76;
                const float bow_x = bass ? 736 : 790;
                click(1211, 26);
                if (editor.mode() != "pro" || capture("profile-pro.png") == idle)
                    throw std::runtime_error("String profile Pro Studio did not open");
                click(1141, 26);
                pointer(PointerPhase::down, 89, 567);
                pointer(PointerPhase::move, 89, 527);
                pointer(PointerPhase::up, 89, 527);
                if (std::abs(store.get_normalized(kBowForce) - 0.75f) > 1e-5 ||
                    capture("profile-pressure.png") == idle)
                    throw std::runtime_error("String profile Bow Pressure did not update the processor and frame");
                pointer(PointerPhase::down, 437, 766);
                if (!editor.note_held(keyboard_note) || render(192) <= 0.001f)
                    throw std::runtime_error("String profile mouse key did not sound its note");
                capture("profile-key-held.png");
                pointer(PointerPhase::up, 437, 766);
                if (editor.note_held(keyboard_note)) throw std::runtime_error("String profile mouse key stuck");
                render(750);
                capture("profile-bow-rest.png");
                pointer(PointerPhase::down, bow_x, 273);
                pointer(PointerPhase::move, bow_x + 30, 306);
                if (!editor.note_held(bow_note))
                    throw std::runtime_error("String profile bow did not capture its highest open string");
                capture("profile-bow-held.png");
                [NSRunLoop.currentRunLoop runUntilDate:[NSDate dateWithTimeIntervalSinceNow:0.08]];
                capture("profile-bow-vibrating.png");
                const auto sounding = render(192);
                pointer(PointerPhase::up, bow_x + 30, 306);
                if (editor.note_held(bow_note)) throw std::runtime_error("String profile bow left its note held");
                render(750);
                if (sounding <= 0.001f || render(16) >= 0.001f)
                    throw std::runtime_error("String profile bow did not sound and release");
                capture("profile-bow-released.png");
                std::cout << instrument_name << ": Pro Studio, pressure, mouse note " << keyboard_note
                          << ", bowed note " << bow_note << " peak "
                          << sounding << "; released to silence\n";
                return 0;
            }
            click(1211, 26);
            const auto pro = capture("pro.png");
            if (editor.mode() != "pro" || pro == idle)
                throw std::runtime_error("Pro Studio did not change the rendered editor");
            auto previous_group = pro;
            for (const auto& [x, frame_name] : std::array{
                    std::pair{134, "pro-strings.png"},
                    std::pair{201, "pro-body.png"},
                    std::pair{260, "pro-space.png"}}) {
                click(x, 578);
                const auto current_group = capture(frame_name);
                if (current_group == previous_group)
                    throw std::runtime_error("Pro Studio tab did not change its rendered panel");
                if (x == 134) {
                    const float before = store.get_normalized(kBowDecay);
                    const float thumb_x = 828 + (1.0f - before) * 278;
                    pointer(PointerPhase::down, thumb_x, 626);
                    pointer(PointerPhase::move, 1000, 626);
                    pointer(PointerPhase::up, 1000, 626);
                    const float decay = store.get_normalized(kBowDecay);
                    if (decay < 0.37f || decay > 0.40f ||
                        capture("pro-string-damping-after.png") == current_group)
                        throw std::runtime_error("Dragging String damping did not change decay and the rendered slider");
                }
                previous_group = current_group;
            }
            click(72, 578);
            if (capture("pro-bow-return.png") != pro)
                throw std::runtime_error("Bow tab did not restore the original Pro Studio panel");
            click(1141, 26);
            if (editor.mode() != "easy" || capture("easy-return.png") != idle)
                throw std::runtime_error("Easy did not restore the rendered editor");
            std::vector<std::uint8_t> selected_style;
            for (const auto& [x, frame_name] : std::array{
                    std::pair{876, "style-pizzicato.png"},
                    std::pair{1020, "style-tremolo.png"},
                    std::pair{1165, "style-harmonics.png"}}) {
                click(x, 596);
                const auto current = capture(frame_name);
                if (current == idle || current == selected_style)
                    throw std::runtime_error("Playing-style button did not change its rendered selection");
                selected_style = current;
            }
            click(731, 596);
            if (capture("style-arco.png") != idle)
                throw std::runtime_error("Arco did not restore the original selection");
            click(580, 588);
            if (editor.mode() != "pro" || capture("add-control-pro.png") != pro)
                throw std::runtime_error("Add control did not open Pro Studio in the same editor");
            click(640, 545);
            if (capture("add-control-return.png") != idle)
                throw std::runtime_error("Returning from Add control did not restore Easy");
            if (!window.firstResponder || window.firstResponder == parent ||
                window.firstResponder == window)
                throw std::runtime_error("Physical Studio did not take keyboard focus");
            const auto send_key = [&](NSEventType type, BOOL repeat, NSString* key = @"a",
                                      unsigned short key_code = 0) {
                auto* event = [NSEvent keyEventWithType:type location:NSZeroPoint
                    modifierFlags:0 timestamp:0 windowNumber:window.windowNumber context:nil
                    characters:key charactersIgnoringModifiers:key isARepeat:repeat keyCode:key_code];
                [window sendEvent:event];
            };
            send_key(NSEventTypeKeyDown, NO);
            if (!editor.note_held(48) || capture("key-held.png") == idle || render(192) <= 0.001f)
                throw std::runtime_error("QWERTY A did not light the keyboard and play C3");
            send_key(NSEventTypeKeyDown, YES);
            send_key(NSEventTypeKeyUp, NO);
            if (editor.note_held(48))
                throw std::runtime_error("QWERTY release left C3 held");
            if (capture("key-released.png") != idle)
                throw std::runtime_error("QWERTY release did not restore the frame");
            render(750);
            if (render(16) >= 0.001f)
                throw std::runtime_error("QWERTY audio did not release");
            send_key(NSEventTypeKeyDown, NO);
            NSResponder* keyboard_target = window.firstResponder;
            if (!editor.note_held(48) || ![window makeFirstResponder:nil] || editor.note_held(48))
                throw std::runtime_error("Focus loss did not release QWERTY C3");
            if (![window makeFirstResponder:keyboard_target])
                throw std::runtime_error("Physical Studio did not regain keyboard focus");
            click(981, 658);
            if (capture("octave-up.png") == idle)
                throw std::runtime_error("Octave up did not update the imported keyboard");
            send_key(NSEventTypeKeyDown, NO);
            if (!editor.note_held(60) || editor.note_held(48))
                throw std::runtime_error("Shifted QWERTY A did not play C4");
            send_key(NSEventTypeKeyDown, NO, @"z", 6);
            send_key(NSEventTypeKeyUp, NO, @"z", 6);
            if (!editor.note_held(60))
                throw std::runtime_error("Octave shift changed a held note");
            send_key(NSEventTypeKeyUp, NO);
            if (editor.note_held(60) || capture("octave-return.png") != idle)
                throw std::runtime_error("Octave return did not release C4 and restore the frame");
            click(880, 658);
            if (capture("range-map-high.png") == idle)
                throw std::runtime_error("Keyboard range map did not change the keyboard");
            send_key(NSEventTypeKeyDown, NO);
            if (!editor.note_held(72))
                throw std::runtime_error("High end of range map did not move QWERTY A to C5");
            send_key(NSEventTypeKeyUp, NO);
            click(515, 658);
            if (capture("range-map-return.png") != idle)
                throw std::runtime_error("Keyboard range map did not restore the original octave");
            pointer(PointerPhase::down, 437, 766);
            if (!editor.note_held(48) || capture("mouse-key-held.png") == idle ||
                render(192) <= 0.001f)
                throw std::runtime_error("Clicking the visible C3 key did not light it and sound");
            pointer(PointerPhase::up, 437, 766);
            if (editor.note_held(48) || capture("mouse-key-released.png") != idle)
                throw std::runtime_error("Mouse release did not clear the visible C3 key");
            pointer(PointerPhase::down, 1183, 697);
            if (!editor.note_held(82) || render(192) <= 0.001f)
                throw std::runtime_error("Mouse did not play the upper black key");
            pointer(PointerPhase::up, 1183, 697);
            if (editor.note_held(82))
                throw std::runtime_error("Mouse release left the upper black key held");
            render(750);
            if (render(16) >= 0.001f)
                throw std::runtime_error("Mouse key audio did not release");
            pointer(PointerPhase::down, 89, 567);
            pointer(PointerPhase::move, 89, 527);
            if (!store.gesture_open(kBowForce) || store.open_gesture_count() != 1)
                throw std::runtime_error("Expected one open host gesture for kBowForce");
            pointer(PointerPhase::up, 89, 527);
            if (store.open_gesture_count() != 0)
                throw std::runtime_error("Unclosed kBowForce gesture after release");
            if (std::abs(store.get_normalized(kBowForce) - 0.75f) > 1e-5 ||
                capture("pressure.png") == idle)
                throw std::runtime_error("Bow Pressure drag did not change both processor and frame");
            pointer(PointerPhase::down, 189, 567);
            pointer(PointerPhase::move, 189, 527);
            pointer(PointerPhase::up, 189, 527);
            if (std::abs(store.get_normalized(kBowPosition) - 0.6f) > 1e-5)
                throw std::runtime_error("Bow Position drag did not reach the processor");
            const auto positioned = capture("position.png");
            pointer(PointerPhase::down, 289, 567);
            pointer(PointerPhase::move, 289, 527);
            pointer(PointerPhase::up, 289, 527);
            if (std::abs(store.get_normalized(kBowVibrato) - 0.55f) > 1e-5 ||
                capture("vibrato.png") == positioned)
                throw std::runtime_error("Vibrato drag did not change both processor and frame");
            pointer(PointerPhase::down, 389, 567);
            pointer(PointerPhase::move, 389, 527);
            pointer(PointerPhase::up, 389, 527);
            if (std::abs(store.get_normalized(kBowVibratoRate) - 0.7f) > 1e-5)
                throw std::runtime_error("Vibrato Speed drag did not reach the processor");
            const auto vibrato = capture("vibrato-speed.png");
            pointer(PointerPhase::down, 489, 567);
            pointer(PointerPhase::move, 489, 527);
            pointer(PointerPhase::up, 489, 527);
            if (std::abs(store.get_normalized(kBowPortamento) - 0.4f) > 1e-5 ||
                capture("portamento.png") == vibrato)
                throw std::runtime_error("Portamento drag did not change both processor and frame");
            if (render(4) != 0) throw std::runtime_error("processor sounded before contact");
            capture("bow-rest.png");
            pointer(PointerPhase::down, cello_bow_x, cello_bow_y);
            pointer(PointerPhase::move, cello_bow_x + 36, cello_bow_y + 38);
            if (!editor.note_held(57)) throw std::runtime_error("bow did not engage A3");
            capture("bow-held.png");
            // Let the embedded application's animation timer run before
            // capturing the vibrating string, while the bow is still held.
            [NSRunLoop.currentRunLoop runUntilDate:[NSDate dateWithTimeIntervalSinceNow:0.08]];
            capture("bow-vibrating.png");
            const auto held_peak = render(192);
            pointer(PointerPhase::up, cello_bow_x + 36, cello_bow_y + 38);
            if (editor.note_held(57)) throw std::runtime_error("bow release left A3 held");
            capture("bow-released.png");
            render(750);
            const auto released_peak = render(16);
            if (held_peak <= 0.001f || released_peak >= 0.001f)
                throw std::runtime_error("bow audio did not start and release");
            const auto pluck_idle = capture("pizzicato-idle.png");
            click(cello_pluck_x, cello_pluck_y);
            if (editor.note_held(57))
                throw std::runtime_error("Fingerboard tap started a sustained bow note");
            if (capture("pizzicato.png") == pluck_idle)
                throw std::runtime_error("Fingerboard tap did not change the rendered string");
            const auto pluck_peak = render(100);
            render(750);
            if (pluck_peak <= 0.001f || render(16) >= 0.001f)
                throw std::runtime_error("Fingerboard pizzicato did not sound and decay");
            // The pluck animation has its own clock, independent of the offline
            // audio blocks. Check that it settles before testing other views.
            [NSRunLoop.currentRunLoop runUntilDate:[NSDate dateWithTimeIntervalSinceNow:0.55]];
            if (capture("pizzicato-settled.png") != pluck_idle)
                throw std::runtime_error("Fingerboard pizzicato did not restore the resting strings");
            // The captured Cello viewBox spaces its strings 14 units apart,
            // scaled by the 480-point stage height over the 400-unit viewBox.
            constexpr float cello_string_spacing = 14.0f * 480.0f / 400.0f;
            constexpr std::array cello_string_notes{57, 50, 43, 36};
            for (std::size_t string = 0; string < cello_string_notes.size(); ++string) {
                const float y = cello_pluck_y + cello_string_spacing * static_cast<float>(string);
                for (int tap = 1; tap <= 2; ++tap) {
                    click(cello_pluck_x, y);
                    const int note = cello_string_notes[string];
                    const auto context = " for Cello string MIDI " + std::to_string(note) +
                        ", tap " + std::to_string(tap);
                    if (std::any_of(cello_string_notes.begin(), cello_string_notes.end(),
                                    [&](int string_note) { return editor.note_held(string_note); }))
                        throw std::runtime_error("Fingerboard tap held a bow note" + context);
                    const float peak = render(100);
                    if (peak <= 0.001f)
                        throw std::runtime_error("Fingerboard tap did not sound" + context);
                    render(750);
                    if (render(16) >= 0.001f)
                        throw std::runtime_error("Fingerboard tap did not decay" + context);
                    std::cout << "Fingerboard MIDI target " << note << " tap " << tap << " peak " << peak << '\n';
                }
            }
            [NSRunLoop.currentRunLoop runUntilDate:[NSDate dateWithTimeIntervalSinceNow:0.55]];
            click(cello_pluck_x, cello_pluck_y - 60);
            if (render(100) >= 0.001f || capture("pizzicato-miss.png") != pluck_idle)
                throw std::runtime_error("A click above the strings triggered pizzicato");

            click(1211, 26);
            const auto initial_slider = capture("pro-position-before.png");
            // Start inside the painted thumb so decorative descendants cannot
            // hide an input-routing regression behind a passing track click.
            pointer(PointerPhase::down, 867, 626);
            pointer(PointerPhase::move, 1000, 626);
            if (!store.gesture_open(kBowPosition) || store.open_gesture_count() != 1)
                throw std::runtime_error("Expected one open host gesture for kBowPosition");
            pointer(PointerPhase::up, 1000, 626);
            if (store.open_gesture_count() != 0)
                throw std::runtime_error("Unclosed kBowPosition gesture after release");
            const auto slider_position = store.get_normalized(kBowPosition);
            if (slider_position < 0.60f || slider_position > 0.63f ||
                capture("pro-position-after.png") == initial_slider)
                throw std::runtime_error("Dragging the Pro Bow Position thumb did not update the processor and panel");
            click(1141, 26);
            pointer(PointerPhase::down, 189, 567);
            pointer(PointerPhase::move, 189, 527);
            pointer(PointerPhase::up, 189, 527);
            if (std::abs(store.get_normalized(kBowPosition) - slider_position - 0.2f) > 1e-5)
                throw std::runtime_error("Easy Bow Position did not continue from the Pro slider value");
            const auto unpinned = capture("easy-position-after-pro.png");
            click(1211, 26);
            click(1225, 626);
            click(1141, 26);
            if (capture("pinned-position.png") == unpinned)
                throw std::runtime_error("Pin did not expose the captured Easy layout");
            pointer(PointerPhase::down, 589, 567);
            pointer(PointerPhase::move, 589, 607);
            pointer(PointerPhase::up, 589, 607);
            if (std::abs(store.get_normalized(kBowPosition) - slider_position) > 1e-5)
                throw std::runtime_error("Pinned Bow Position dial did not update the processor");
            capture("pinned-position-drag.png");
            click(1211, 26);
            click(1225, 626);
            click(1141, 26);
            pointer(PointerPhase::down, 189, 567);
            pointer(PointerPhase::move, 189, 527);
            pointer(PointerPhase::up, 189, 527);
            if (capture("position-unpinned.png") != unpinned)
                throw std::runtime_error("Unpin did not restore the unpinned Easy layout");
            click(1211, 26);
            click(1225, 626); // Bow position
            click(134, 578);
            click(1225, 626); // String damping
            click(72, 578);
            click(604, 626); // Bow speed
            const auto three_pins = capture("pro-three-pins.png");
            click(604, 672); // Fourth pin must be refused.
            if (capture("pro-pin-limit.png") != three_pins)
                throw std::runtime_error("Pro Studio did not enforce the three-pin limit");
            click(1141, 26);
            const auto pinned_dials = capture("easy-three-pins.png");
            const float decay_before_pin = store.get_normalized(kBowDecay);
            pointer(PointerPhase::down, 689, 567);
            pointer(PointerPhase::move, 689, 527);
            pointer(PointerPhase::up, 689, 527);
            if (std::abs(store.get_normalized(kBowDecay) - decay_before_pin + 0.2f) > 1e-5 ||
                capture("easy-three-pins-dragged.png") == pinned_dials)
                throw std::runtime_error("Pinned String damping did not update decay and its dial");
            if (editor.has_instrument_picker()) {
                pointer(PointerPhase::down, 437, 766);
                if (!editor.note_held(48) || render(192) <= 0.001f)
                    throw std::runtime_error("Expected a sounding Cello note before switching");
                std::array<float, kBowWolf + 1> cello_values{};
                for (state::ParamID id = 0; id <= kBowWolf; ++id)
                    cello_values[id] = store.get_normalized(id);
                auto previous = capture("switch-initial.png");
                constexpr std::array profiles{BowedStringProfile::violin, BowedStringProfile::viola,
                    BowedStringProfile::double_bass, BowedStringProfile::cello_section,
                    BowedStringProfile::violin_section, BowedStringProfile::viola_section,
                    BowedStringProfile::double_bass_section, BowedStringProfile::cello};
                std::array<float, profiles.size()> saved_speeds{};
                for (const auto profile : profiles) {
                    const auto voicing = bowed_string_voicing(profile);
                    if (!editor.verify_picker_selection(profile))
                        throw std::runtime_error(std::string("Instrument picker could not mount ") + voicing.id);
                    if (![window.title isEqual:[NSString stringWithFormat:@"%s — Standalone", voicing.name]])
                        throw std::runtime_error("Standalone title did not follow the bowed string profile");
                    state::StateStore defaults;
                    BowedStringInstrument(profile).define_parameters(defaults);
                    for (state::ParamID id = 0; id <= kBowWolf; ++id) {
                        const float expected = profile == BowedStringProfile::cello
                            ? cello_values[id] : defaults.get_normalized(id);
                        if (!(std::abs(store.get_normalized(id) - expected) <= 1e-5f))
                            throw std::runtime_error("Picker changed parameter " + std::to_string(id));
                    }
                    if (editor.note_held(48) || render(16) >= 0.001f)
                        throw std::runtime_error("Instrument switch retained a voice or missed the new voicing");
                    const auto frame = capture((std::string("switch-") + voicing.id + ".png").c_str());
                    if (frame == previous)
                        throw std::runtime_error("Instrument switch did not repaint the imported stage");
                    previous = frame;
                    const float saved_wood = store.get_normalized(kBowWood);
                    click(776, 26);
                    if (!(std::abs(store.get_normalized(kBowWood) - 0.72f) < 1e-5f))
                        throw std::runtime_error("Switched profile did not load preset");
                    click(504, 26);
                    if (!(std::abs(store.get_normalized(kBowWood) - saved_wood) < 1e-5f))
                        throw std::runtime_error("Switched profile did not restore preset");
                    const int note = profile == BowedStringProfile::double_bass ||
                                     profile == BowedStringProfile::double_bass_section ? 36
                        : profile == BowedStringProfile::cello || profile == BowedStringProfile::cello_section ? 48 : 60;
                    send_key(NSEventTypeKeyDown, NO);
                    if (!editor.note_held(note) || render(192) <= 0.001f)
                        throw std::runtime_error("The switched instrument did not play its QWERTY note");
                    if ((left != right) != voicing.section)
                        throw std::runtime_error("The switched instrument did not match its solo or section stereo behavior");
                    send_key(NSEventTypeKeyUp, NO);
                    if (editor.note_held(note))
                        throw std::runtime_error("The switched instrument did not release its QWERTY note");
                    render(750);
                    const bool cello = note == 48;
                    const bool bass = note == 36;
                    const float bow_x = cello ? cello_bow_x : bass ? 736 : 790;
                    const float bow_y = cello ? cello_bow_y : 273;
                    const int open_string = cello ? 57 : bass ? 43
                        : profile == BowedStringProfile::viola ||
                          profile == BowedStringProfile::viola_section ? 69 : 76;
                    const auto bow_frame = [&](const char* state) {
                        return capture((std::string("switch-") + voicing.id + "-bow-" + state + ".png").c_str());
                    };
                    const auto resting_span = string_span(bow_frame("rest"));
                    pointer(PointerPhase::down, bow_x, bow_y);
                    pointer(PointerPhase::move, bow_x + 30, bow_y + 33);
                    if (!editor.note_held(open_string) || render(192) <= 0.001f)
                        throw std::runtime_error("Bowing the switched profile missed its top string");
                    [NSRunLoop.currentRunLoop runUntilDate:[NSDate dateWithTimeIntervalSinceNow:0.08]];
                    if (string_span(bow_frame("vibrating")) == resting_span)
                        throw std::runtime_error("The switched profile's string span did not move");
                    pointer(PointerPhase::up, bow_x + 30, bow_y + 33);
                    if (editor.note_held(open_string))
                        throw std::runtime_error("The switched profile left its bowed string held");
                    if (string_span(bow_frame("released")) != resting_span)
                        throw std::runtime_error("The switched profile left pixels in the resting string span");
                    render(750);
                    if (profile != BowedStringProfile::cello) {
                        click(1211, 26);
                        click(604, 626); // Pin Bow speed.
                        click(1141, 26);
                    }
                    saved_speeds[static_cast<std::size_t>(profile)] = store.get_normalized(kBowSpeed);
                }
                for (const auto profile : profiles) {
                    pointer(PointerPhase::down, 89, 567);
                    pointer(PointerPhase::move, 89, store.get_normalized(kBowForce) < 0.5f ? 547 : 587);
                    if (!store.gesture_open(kBowForce) || store.open_gesture_count() != 1)
                        throw std::runtime_error("String switch needs a live pressure gesture");
                    if (!editor.verify_picker_selection(profile))
                        throw std::runtime_error("Instrument picker could not restore the pinned profile");
                    if (store.open_gesture_count())
                        throw std::runtime_error("String switch left a pressure gesture open");
                    const float loaded_force = store.get_normalized(kBowForce);
                    pointer(PointerPhase::move, 89, 517);
                    pointer(PointerPhase::up, 89, 517);
                    if (store.open_gesture_count() || store.get_normalized(kBowForce) != loaded_force)
                        throw std::runtime_error("A stale drag changed the new string profile");
                    const float before = store.get_normalized(kBowSpeed);
                    if (std::abs(before - saved_speeds[static_cast<std::size_t>(profile)]) > 1e-5f)
                        throw std::runtime_error("Instrument picker did not preserve Bow speed");
                    // Cello already has two other pins ahead of Bow speed.
                    const float x = profile == BowedStringProfile::cello ? 789 : 589;
                    const float end_y = before < 0.5f ? 527 : 607;
                    pointer(PointerPhase::down, x, 567);
                    pointer(PointerPhase::move, x, end_y);
                    const float after = store.get_normalized(kBowSpeed);
                    pointer(PointerPhase::up, x, end_y);
                    if (std::abs(after - before - (end_y == 527 ? 0.2f : -0.2f)) > 0.006f)
                        throw std::runtime_error(std::string("Restored Bow speed pin did not drag for ") +
                                                 bowed_string_voicing(profile).name);
                }
                std::cout << "Restored and dragged Bow speed pins on all eight string profiles\n";
            }
            const auto wheel_idle = capture("performance-wheels-idle.png");
            pointer(PointerPhase::down, 32, 723);
            pointer(PointerPhase::move, 32, 683);
            if (capture("pitch-bend-held.png") == wheel_idle)
                throw std::runtime_error("Pitch bend wheel did not move");
            pointer(PointerPhase::up, 32, 683);
            if (capture("pitch-bend-centered.png") != wheel_idle)
                throw std::runtime_error("Pitch bend wheel did not spring back");
            pointer(PointerPhase::down, 67, 732);
            pointer(PointerPhase::move, 67, 696);
            pointer(PointerPhase::up, 67, 696);
            if (store.get_normalized(kBowVibrato) < 0.73f ||
                capture("modulation-wheel.png") == wheel_idle)
                throw std::runtime_error("Modulation wheel did not update vibrato and its indicator");
            send_key(NSEventTypeKeyDown, NO);
            const auto loud = render(192);
            pointer(PointerPhase::down, 110, 710);
            pointer(PointerPhase::move, 110, 770);
            pointer(PointerPhase::up, 110, 770);
            const auto expression_frame = capture("expression-pedal-low.png");
            render(100);
            if (store.get_normalized(kBowExpression) > 0.06f || loud <= 0.001f ||
                render(50) >= loud * 0.5f || expression_frame == wheel_idle)
                throw std::runtime_error("Expression pedal did not move and attenuate the held note");
            send_key(NSEventTypeKeyUp, NO);
            if (!session->set_size(960, 600))
                throw std::runtime_error("Physical Studio rejected the fitted viewport");
            [window setContentSize:NSMakeSize(960, 600)];
            const auto pressure = store.get_normalized(kBowForce);
            const auto end_y = pressure < 0.5f ? 527 : 607;
            pointer(PointerPhase::down, 89, 567);
            pointer(PointerPhase::move, 89, end_y);
            pointer(PointerPhase::up, 89, end_y);
            if (std::abs(store.get_normalized(kBowForce) - pressure - (end_y == 527 ? 0.2f : -0.2f)) > 0.006f)
                throw std::runtime_error("Bow Pressure did not follow the drag in the fitted viewport");
            std::cout << "Fitted 960x600 viewport mapped the Bow Pressure drag\n";
            std::cout << "Fingerboard pizzicato peak " << pluck_peak << '\n';
            std::cout << "Easy -> Pro Studio -> Easy; QWERTY C3 press/release/focus loss; pressure 0.75; position 0.6 before bow; A3 peak "
                      << held_peak << "; released peak " << released_peak << '\n';
        } catch (const std::exception& exception) {
            std::cerr << exception.what() << '\n';
            return 1;
        }
        return write_interaction_trace();
    }
}

}  // namespace pulp::examples
