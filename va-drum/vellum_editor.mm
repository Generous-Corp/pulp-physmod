#import <Cocoa/Cocoa.h>

#include "va_drum.hpp"
#include "../ui/fixed_design_editor.hpp"
#include <pulp/format/contract_editor_session.hpp>
#include <vellum/app_host/application_host.hpp>

#include <array>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <stdexcept>

@interface VaDrumStudioResourceAnchor : NSObject
@end
@implementation VaDrumStudioResourceAnchor
@end

namespace {
using namespace pulp;
using namespace pulp::examples;

struct Control {
    state::ParamID id;
    NSString* __unsafe_unretained field;
    bool circuit;
};

const std::array controls{
    Control{kVaDrumTune, @"tune", false},
    Control{kVaDrumDecay, @"decay", false},
    Control{kVaDrumTone, @"tone", false},
    Control{kVaDrumLevel, @"level", false},
    Control{kVaDrumPulseWidth, @"Pulse Width", true},
    Control{kVaDrumAttackGate, @"Attack Gate", true},
    Control{kVaDrumSigh, @"Pitch Sigh", true},
};

class VaDrumEditor final : public FixedDesignEditor {
public:
    VaDrumEditor(VaDrum& processor, format::ParamPort& params) : processor_(processor), params_(params) {}
    ~VaDrumEditor() override { detach(); }

    bool supports_parent(format::NativeParentKind kind) const override {
        return kind == format::NativeParentKind::cocoa_view;
    }

    bool attach(const format::NativeParent& parent) override {
        if (!supports_parent(parent.kind) || !parent.handle || view_) return false;
        NSBundle* bundle = [NSBundle bundleForClass:VaDrumStudioResourceAnchor.class];
        NSString* script = [bundle pathForResource:@"va-drum-studio" ofType:@"js"];
        NSString* snapshot = [bundle pathForResource:@"va-drum-studio.snapshot" ofType:@"json"];
        if (!script || !snapshot) return false;
        const auto seed = initial_state(snapshot);
        if (seed.empty()) return false;

        auto token = std::make_shared<int>(0);
        std::string error;
        view_ = vellum::app_host::create_application_view(NSMakeRect(0, 0, 1280, 800),
            script.fileSystemRepresentation, seed, [this, weak = std::weak_ptr(token)](std::string_view json) {
                if (!weak.expired()) apply(json);
            }, error);
        if (!view_) {
            std::cerr << error << '\n';
            return false;
        }
        lifetime_ = std::move(token);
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

private:
    std::string initial_state(NSString* path) {
        NSData* input = [NSData dataWithContentsOfFile:path];
        if (!input) return {};
        NSDictionary* snapshot = [NSJSONSerialization JSONObjectWithData:input
            options:NSJSONReadingMutableContainers error:nil];
        NSDictionary* model = snapshot[@"state"][@"model"];
        NSMutableDictionary* easy = model[@"parameters"];
        NSMutableDictionary* pro = model[@"proValues"];
        if (![easy isKindOfClass:NSMutableDictionary.class] ||
            ![pro isKindOfClass:NSMutableDictionary.class]) return {};
        for (const auto& control : controls) {
            const float value = params_.get_normalized(control.id);
            previous_[control.id] = value;
            (control.circuit ? pro : easy)[control.field] = @(value);
        }
        NSData* output = [NSJSONSerialization dataWithJSONObject:snapshot options:0 error:nil];
        return output.length ? std::string(static_cast<const char*>(output.bytes), output.length) : std::string{};
    }

    void apply(std::string_view json) {
        NSData* bytes = [NSData dataWithBytes:json.data() length:json.size()];
        NSDictionary* snapshot = [NSJSONSerialization JSONObjectWithData:bytes options:0 error:nil];
        NSDictionary* model = snapshot[@"state"][@"model"];
        observe_control_drag(model);
        for (const auto& control : controls) {
            NSNumber* position = model[control.circuit ? @"proValues" : @"parameters"][control.field];
            if (![position isKindOfClass:NSNumber.class]) continue;
            const float value = position.floatValue;
            if (!std::isfinite(value) || value < 0 || value > 1 || previous_[control.id] == value) continue;
            previous_[control.id] = value;
            set_control(params_, control.id, value);
        }

        id value = model[@"strike"];
        if (![value isKindOfClass:NSDictionary.class]) return;
        NSDictionary* strike = value;
        NSNumber* serial = strike[@"serial"];
        NSNumber* note = strike[@"note"];
        if (![serial isKindOfClass:NSNumber.class] || ![note isKindOfClass:NSNumber.class] ||
            serial.unsignedLongLongValue <= serial_ || note.intValue < 0 || note.intValue > 127)
            return;
        serial_ = serial.unsignedLongLongValue;
        NSString* accent = model[@"stick"];
        const int force = [accent isEqual:@"Soft"] ? 62 : [accent isEqual:@"Hard"] ? 127 : 100;
        const float edge = std::clamp([strike[@"radius"] floatValue], 0.f, 1.f);
        processor_.strike_editor_drum(note.unsignedCharValue, static_cast<uint8_t>(force * (1.f - .25f * edge)));
    }

    VaDrum& processor_;
    format::ParamPort& params_;
    std::array<float, kVaDrumSigh + 1> previous_{};
    NSView* view_ = nil;
    std::shared_ptr<int> lifetime_;
    std::uint64_t serial_ = 0;
};

class VaDrumEditorFactory final : public format::EditorFactory {
public:
    bool supports(format::EditorRole role) const override { return role == format::EditorRole::editor; }
    std::unique_ptr<format::Editor> create(format::Processor& processor, format::EditorContext& context,
                                          format::EditorRole role) override {
        if (!supports(role)) return nullptr;
        return std::make_unique<VaDrumEditor>(static_cast<VaDrum&>(processor), context.params());
    }
};

class VellumVaDrum final : public VaDrum {
public:
    format::EditorFactory* editor_factory() override { return pulp::examples::va_drum_editor_factory(); }
};
} // namespace

std::unique_ptr<pulp::format::Processor> pulp::examples::create_va_drum() {
    return std::make_unique<VellumVaDrum>();
}

int verify_vellum_va_drum(const char* destination) {
    @autoreleasepool {
        try {
            [[NSApplication sharedApplication] setActivationPolicy:NSApplicationActivationPolicyProhibited];
            VellumVaDrum processor;
            pulp::state::StateStore state;
            processor.set_state_store(&state);
            processor.define_parameters(state);
            pulp::format::PrepareContext prepare;
            prepare.sample_rate = 48000;
            prepare.max_buffer_size = 512;
            processor.prepare(prepare);

            auto editor = pulp::format::ContractEditorSession::create(processor, state, *processor.editor_factory(),
                {.offscreen = true}, pulp::format::ContractEditorSession::IdleSource::host_driven);
            const NSRect frame = NSMakeRect(0, 0, 1280, 800);
            NSWindow* window = [[NSWindow alloc] initWithContentRect:frame styleMask:NSWindowStyleMaskTitled
                backing:NSBackingStoreBuffered defer:NO];
            window.contentView = [[NSView alloc] initWithFrame:frame];
            if (!editor || !editor->attach({pulp::format::NativeParentKind::cocoa_view, (__bridge void*)window.contentView}))
                throw std::runtime_error("Could not mount the native VaDrum editor");
            NSView* view = static_cast<VaDrumEditor&>(*editor->editor()).view();
            std::string error;
            const auto capture = [&] {
                std::vector<std::uint8_t> png;
                if (!vellum::app_host::capture_application_view(view, png, error))
                    throw std::runtime_error(error);
                return png;
            };
            const auto pixels = [](const auto& png, NSRect region) {
                NSBitmapImageRep* image = [NSBitmapImageRep imageRepWithData:
                    [NSData dataWithBytes:png.data() length:png.size()]];
                const auto stride = image.bitsPerPixel / 8;
                if (!image || image.isPlanar || image.bitsPerSample != 8 || (stride != 3 && stride != 4) ||
                    !image.bitmapData || image.pixelsWide < NSMaxX(region) || image.pixelsHigh < NSMaxY(region))
                    throw std::runtime_error("Could not read VaDrum verification pixels");
                std::vector<std::uint8_t> cropped;
                for (NSInteger row = NSMinY(region); row < NSMaxY(region); ++row) {
                    const auto* first = image.bitmapData + row * image.bytesPerRow
                        + static_cast<NSInteger>(NSMinX(region)) * stride;
                    cropped.insert(cropped.end(), first, first + static_cast<NSInteger>(NSWidth(region)) * stride);
                }
                return cropped;
            };
            using Phase = vellum::app_host::PointerPhase;
            const auto pointer = [&](Phase phase, float x, float y) {
                if (!vellum::app_host::dispatch_application_pointer(view, phase, x, y, error))
                    throw std::runtime_error(error);
            };
            const auto idle = capture();
            const std::array ids{pulp::examples::kVaDrumTune, pulp::examples::kVaDrumDecay,
                                 pulp::examples::kVaDrumTone, pulp::examples::kVaDrumLevel};
            for (std::size_t i = 0; i < ids.size(); ++i) {
                const auto before_dial = capture();
                const auto value = state.get_normalized(ids[i]);
                const float x = 89 + 100 * i;
                pointer(Phase::down, x, 577);
                pointer(Phase::move, x, 557);
                pointer(Phase::up, x, 557);
                if (std::abs(state.get_normalized(ids[i]) - value - 0.1f) > 0.001f ||
                    capture() == before_dial)
                    throw std::runtime_error("VaDrum drag did not update the dial and processor");
            }

            const auto before = capture();
            pointer(Phase::down, 640, 278);
            const auto held = capture();
            pointer(Phase::up, 640, 278);
            const NSRect drum_head = NSMakeRect(516, 250, 248, 52);
            if (pixels(held, drum_head) == pixels(before, drum_head) ||
                pixels(capture(), drum_head) != pixels(before, drum_head))
                throw std::runtime_error("VaDrum strike did not light and release the drum head");
            std::array<float, 512> left{}, right{};
            float* channels[] = {left.data(), right.data()};
            pulp::audio::BufferView<float> audio(channels, 2, left.size());
            pulp::format::ProcessContext context;
            context.sample_rate = 48000;
            context.num_samples = 512;
            const auto render_peak = [&] {
                float peak = 0;
                for (int block = 0; block < 8; ++block) {
                    pulp::midi::MidiBuffer in, out;
                    processor.process(audio, {}, in, out, context);
                    for (float sample : left) {
                        if (!std::isfinite(sample)) throw std::runtime_error("Non-finite VaDrum audio");
                        peak = std::max(peak, std::abs(sample));
                    }
                }
                return peak;
            };
            const float peak = render_peak();
            if (peak < 0.01f || peak >= 1.f)
                throw std::runtime_error("Silent or clipped VaDrum stage strike");

            processor.prepare(prepare);
            const auto key = [&](NSEventType type) {
                return [NSEvent keyEventWithType:type location:NSZeroPoint modifierFlags:0 timestamp:0
                    windowNumber:window.windowNumber context:nil characters:@"a"
                    charactersIgnoringModifiers:@"a" isARepeat:NO keyCode:0];
            };
            const NSRect keyboard = NSMakeRect(20, 672, 1240, 104);
            const auto resting_keys = pixels(capture(), keyboard);
            [view keyDown:key(NSEventTypeKeyDown)];
            if (pixels(capture(), keyboard) == resting_keys || render_peak() < 0.01f)
                throw std::runtime_error("VaDrum QWERTY key did not highlight and sound");
            [view keyUp:key(NSEventTypeKeyUp)];
            if (pixels(capture(), keyboard) != resting_keys)
                throw std::runtime_error("VaDrum QWERTY key stayed highlighted");

            if (destination) {
                const std::filesystem::path directory(destination);
                std::filesystem::create_directories(directory);
                const auto save = [&](const char* name, const auto& bytes) {
                    std::ofstream file(directory / name, std::ios::binary);
                    file.write(reinterpret_cast<const char*>(bytes.data()), static_cast<std::streamsize>(bytes.size()));
                    if (!file) throw std::runtime_error("Could not write VaDrum screenshot");
                };
                save("easy.png", idle);
                save("strike.png", held);
            }
            std::cout << "VaDrum native Easy dials, stage strike, and QWERTY passed; stage peak " << peak << '\n';
            return 0;
        } catch (const std::exception& error) {
            std::cerr << error.what() << '\n';
            return 1;
        }
    }
}

pulp::format::EditorFactory* pulp::examples::va_drum_editor_factory() {
    static VaDrumEditorFactory factory;
    return &factory;
}
