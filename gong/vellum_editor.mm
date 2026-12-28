#import <Cocoa/Cocoa.h>

#include "gong_instrument.hpp"
#include <pulp/runtime/spsc_queue.hpp>
#include <pulp/format/contract_editor_session.hpp>
#include <pulp/format/standalone.hpp>
#include <vellum/app_host/application_host.hpp>
#include "../ui/fixed_design_editor.hpp"
#include "../ui/verify_preset_strip.hpp"

#include <array>
#include <pulp/audio/audio_file.hpp>
#include <pulp/signal/classic_reverb.hpp>
#include <atomic>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <vector>
#include <stdexcept>
#include <string_view>

@interface GongStudioResourceAnchor : NSObject
@end
@implementation GongStudioResourceAnchor
@end

namespace {
using namespace pulp;


// Every keyboard source addresses the same pitched plate. A direct strike
// uses the plate's authored root without transposing played MIDI notes.
class GongProcessor : public examples::GongInstrument {
public:
    GongProcessor() {
#ifdef PHYSMOD_HOSTED_VELLUM
        wet.store(0.f);
#endif
    }
    format::ViewSize view_size() const override { return {1280,800,1280,800,1280,800}; }
    void prepare(const format::PrepareContext& ctx) override {
        GongInstrument::prepare(ctx);
        bounce_delay_ = std::max(1, int(.036 * ctx.sample_rate));
        for (auto& bounce : bounces_) bounce.remaining = -1;
        gong_events_.reserve(512);
        gong_events_.set_realtime_capacity_limit(true);
        for (auto& channel : scratch_) channel.resize(ctx.max_buffer_size);
        room_.prepare(ctx.sample_rate, ctx.max_buffer_size);
        room_.set_mode(signal::ClassicReverbT<>::Mode::room);
        room_.snap_parameters();
        last_damping_ = 0;
    }
    struct Hit { uint8_t note, velocity; };
    runtime::SpscQueue<Hit,64> hits;
    std::atomic<float> wet{.4f}, width{.7f};
    std::atomic<float> damping{0}, tail{.65f};
    std::atomic<float> hammered{.7f}, bloom_time{.6f}, rebound{.3f};
    void process(audio::BufferView<float>& output, const audio::BufferView<const float>& input,
                 midi::MidiBuffer& events, midi::MidiBuffer& out, const format::ProcessContext& ctx) override {
        gong_events_.clear();
        if (ctx.should_reset_dsp_state()) {
            for (auto& bounce : bounces_) bounce.remaining = -1;
        }
        const auto emit = [&](Hit h, int offset) {
            auto e = midi::MidiEvent::note_on(0, h.note, h.velocity);
            e.sample_offset = offset;
            gong_events_.add(e);
        };
        const float bounce_gain = .42f * rebound.load();
        const auto route = [&](Hit h, int offset) {
            emit(h, offset);
            const auto velocity = uint8_t(h.velocity * bounce_gain);
            if (!velocity) return;
            for (auto& bounce : bounces_) {
                if (bounce.remaining >= 0) continue;
                bounce = {{h.note, velocity}, offset + bounce_delay_};
                break;
            }
        };
        Hit hit{};
        while (hits.try_pop(hit)) route(hit, 0);
        for (size_t i=0; i<events.size(); ++i) {
            const auto& e = events[i];
#ifdef PHYSMOD_HOSTED_VELLUM
            gong_events_.add(e);
#else
            if (e.is_note_on() && e.velocity()) route({e.note(), e.velocity()}, e.sample_offset);
#endif
        }
        for (auto& bounce : bounces_) {
            if (bounce.remaining < 0) continue;
            if (bounce.remaining < ctx.num_samples) {
                emit(bounce.hit, bounce.remaining);
                bounce.remaining = -1;
            } else bounce.remaining -= ctx.num_samples;
        }
        gong_events_.sort();
        set_plate_response(hammered.load() - .7f, std::exp2(2.0 * (.6f - bloom_time.load())));
        const float damp = damping.load();
        if (damp > 0 && damp != last_damping_) damp_ringing_plate(1.0 / (1 + 39 * damp));
        last_damping_ = damp;
        GongInstrument::process(output, input, gong_events_, out, ctx);
        const auto decay = signal::ClassicReverbT<>::Param::decay;
        const float tail_value = tail.load();
        if (room_.parameter(decay) != tail_value) room_.set_parameter(decay, tail_value);
        if (ctx.should_reset_dsp_state()) room_.reset();
        if (output.num_channels() < 2) return;
        auto left = output.channel(0), right = output.channel(1);
        const auto n = std::min(left.size(), scratch_[0].size());
        float* channels[] = {scratch_[0].data(),scratch_[1].data()};
        room_.process_block(left.data(),right.data(),channels[0],channels[1],int(n));
        const float amount = wet.load(), spread = width.load();
        for (size_t i=0; i<n; ++i) {
            const float mid = .5f * (channels[0][i]+channels[1][i]);
            const float side = .5f * (channels[0][i]-channels[1][i]) * spread;
#ifdef PHYSMOD_HOSTED_VELLUM
            left[i] += amount * (mid + side);
            right[i] += amount * (mid - side);
#else
            left[i] = std::tanh(left[i]+amount*(mid+side));
            right[i] = std::tanh(right[i]+amount*(mid-side));
#endif
        }
    }
private:
    struct Bounce { Hit hit{}; int remaining = -1; };
    std::array<Bounce, 32> bounces_{};
    int bounce_delay_ = 0;
    float last_damping_ = 0;
    midi::MidiBuffer gong_events_;
    std::array<std::vector<float>,2> scratch_;
    signal::ClassicReverbT<> room_;
};

class GongEditor final : public examples::FixedDesignEditor {
public:
    GongEditor(GongProcessor& processor, format::ParamPort& params)
        : processor_(processor), params_(params) {}
    ~GongEditor() override { detach(); }

    bool supports_parent(format::NativeParentKind kind) const override {
        return kind == format::NativeParentKind::cocoa_view;
    }

    bool attach(const format::NativeParent& parent) override {
        if (!supports_parent(parent.kind) || !parent.handle || view_) return false;
        NSBundle* bundle = [NSBundle bundleForClass:GongStudioResourceAnchor.class];
        NSString* path = [bundle pathForResource:@"gong-studio" ofType:@"js"];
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
        NSString* path = [bundle pathForResource:@"gong-studio.snapshot" ofType:@"json"];
        NSData* bytes = path ? [NSData dataWithContentsOfFile:path] : nil;
        if (!bytes) return {};
        NSDictionary* snapshot = [NSJSONSerialization JSONObjectWithData:bytes
            options:NSJSONReadingMutableContainers error:nil];
        NSDictionary* model = snapshot[@"state"][@"model"];
        NSMutableDictionary* params = model[@"parameters"];
        NSMutableDictionary* pro = model[@"proValues"];
        if (![params isKindOfClass:NSMutableDictionary.class] ||
            ![pro isKindOfClass:NSMutableDictionary.class]) return {};
        const auto normalized = [&](state::ParamID id) { return params_.get_normalized(id); };
        params[@"bloom"] = @(normalized(kGongBloom));
        params[@"size"] = @(std::clamp(1.05f - normalized(kGongTune), 0.f, 1.f));
        params[@"beater"] = @(normalized(kGongHardness));
        pro[@"Shimmer"] = @(std::clamp(normalized(kGongTone) - (.2f + .6f * last_radius_) + .55f, 0.f, 1.f));
        pro[@"Room"] = @0.f;
        NSData* state = [NSJSONSerialization dataWithJSONObject:snapshot options:0 error:nil];
        if (!state.length) return {};
        std::string seed(static_cast<const char*>(state.bytes), state.length);
        // Record the exact mapped snapshot, including controls that cover only
        // a subset of the released AU's parameter range.
        seeding_ = true;
        accept_strike(seed);
        seeding_ = false;
        return seed;
    }
#endif

    void accept_strike(std::string_view json) {
        auto* data = [NSData dataWithBytes:json.data() length:json.size()];
        NSDictionary* envelope = [NSJSONSerialization JSONObjectWithData:data options:0 error:nil];
        NSDictionary* model = envelope[@"state"][@"model"];
        observe_control_drag(model);

        NSDictionary* params = model[@"parameters"];
        NSDictionary* pro = model[@"proValues"];
        using namespace examples;
        const auto set = [&](state::ParamID id, float value) {
            value = std::clamp(value, 0.f, 1.f);
            if (!std::isfinite(value)) return;
#ifdef PHYSMOD_HOSTED_VELLUM
            if (seeding_ || previous_editor_values_[id] == value) {
                previous_editor_values_[id] = value;
                return;
            }
            previous_editor_values_[id] = value;
#endif
            if (params_.get_normalized(id) != value) set_control(params_, id, value);
        };
        const auto proValue = [&](NSString* key, float fallback) {
            NSNumber* n = pro[key];
            return [n isKindOfClass:NSNumber.class] ? n.floatValue : fallback;
        };
        if (![params isKindOfClass:NSDictionary.class]) return;

        const auto valueOf = [&](NSString* key){ return [params[key] floatValue]; };
        processor_.wet.store(proValue(@"Room",.4f) * (.5f + proValue(@"Distance",.5f)));
        processor_.tail.store(proValue(@"Tail",.65f));
        processor_.width.store(proValue(@"Stereo width",.7f));
        set(kGongBloom, valueOf(@"bloom"));
        // At fixed material and diameter, plate frequency scales with thickness.
        const float thickness = .75f + .5f * proValue(@"Plate thickness",.5f);
        set(kGongTune, 1.05f - valueOf(@"size") + .5f * std::log2(thickness));
        processor_.hammered.store(proValue(@"Hammered",.7f));
        processor_.bloom_time.store(proValue(@"Bloom time",.6f));
        processor_.rebound.store(proValue(@"Rebound",.3f));

        NSString* stick = model[@"stick"];
        const float damping = [stick isEqual:@"Choke"] ? 1.f : valueOf(@"pedal");
        processor_.damping.store(damping);
        set(kGongDecay, .2f * (1 - damping));
        const float hardness = valueOf(@"beater") + ([stick isEqual:@"Soft"] ? -.25f :
            [stick isEqual:@"Hard"] ? .25f : 0.f) + proValue(@"Felt hardness",.4f) - .4f;
        set(kGongHardness, hardness);
        id value = model[@"strike"];
        if ([value isKindOfClass:NSDictionary.class])
            last_radius_ = [value[@"radius"] floatValue];
        const float radius = std::clamp(last_radius_ + valueOf(@"strikePoint") - .5f,0.f,1.f);
        set(kGongTone, .2f + .6f * radius + proValue(@"Shimmer",.55f) - .55f);
        if (![value isKindOfClass:NSDictionary.class]) return;
        NSDictionary* strike = value;
        NSNumber* serial = strike[@"serial"];

        if (![serial isKindOfClass:NSNumber.class] || serial.unsignedLongLongValue <= serial_) return;
        if (![strike[@"pad"] isEqual:@"gong"]) return;
        const int note = [strike[@"note"] isKindOfClass:NSNumber.class] ?
            [strike[@"note"] intValue] : GongInstrument::kRootNote;
        if (note < 0 || note > 127) return;
        const int velocity = int(70 + 50 * proValue(@"Beater mass",.5f));
        if (processor_.hits.try_push({uint8_t(note), uint8_t(velocity)})) {
            last_note_ = note;
            serial_ = serial.unsignedLongLongValue;
        }
    }

    float last_radius_ = .4f;
    GongProcessor& processor_;
    format::ParamPort& params_;
#ifdef PHYSMOD_HOSTED_VELLUM
    std::array<float, examples::kGongBloom + 1> previous_editor_values_{};
    bool seeding_ = false;
#endif
    NSView* view_ = nil;
    std::shared_ptr<int> lifetime_;
    std::uint64_t serial_ = 0;
    int last_note_ = -1;
};

class GongEditorFactory final : public format::EditorFactory {
public:
    bool supports(format::EditorRole role) const override { return role == format::EditorRole::editor; }
    std::unique_ptr<format::Editor> create(format::Processor& processor, format::EditorContext& context,
                                         format::EditorRole role) override {
        if (!supports(role)) return nullptr;
        return std::make_unique<GongEditor>(static_cast<GongProcessor&>(processor), context.params());
    }
};

class VellumGong final : public GongProcessor {
public:
    format::EditorFactory* editor_factory() override { return pulp::examples::gong_editor_factory(); }
};

void verify_gong(const std::filesystem::path& evidence) {
    VellumGong processor;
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
        throw std::runtime_error("Could not mount the packaged Gong editor");
    auto& editor = static_cast<GongEditor&>(*session->editor());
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
        if (!image) throw std::runtime_error("Could not write Gong evidence frame");
    };
    std::array<float, 512> left{}, right{};
    float* channels[] = {left.data(), right.data()};
    audio::BufferView<float> output(channels, 2, left.size());
    format::ProcessContext context;
    context.sample_rate = 48000;
    context.num_samples = 512;

    if (!evidence.empty()) write_frame(evidence / "easy.png", idle);
    physmod::qa::verify_preset_strip(pointer, [&] { return params.get_normalized(examples::kGongBloom); },
                                      0.82f, 0.22f);
    // An on-screen note and a hardware MIDI note must excite the same plate
    // at the same pitch. Compare the full stereo attack, including low keys.
    const auto verify_note = [&](int note) {
        if (processor.active_voice_count() != 1)
            throw std::runtime_error("Expected one ringing plate for MIDI " + std::to_string(note));
        const auto expected_left = left, expected_right = right;
        processor.prepare(prepare);
        midi::MidiBuffer input, midi_out;
        // The default Beater mass is 0.5 (velocity 95).
        input.add(midi::MidiEvent::note_on(0, note, 95));
        input.add(midi::MidiEvent::note_off(0, note));
        processor.process(output, {}, input, midi_out, context);
        if (processor.active_voice_count() != 1 || left != expected_left || right != expected_right)
            throw std::runtime_error("Gong editor and MIDI disagree on note " + std::to_string(note));
        processor.prepare(prepare);
    };
    const auto click = [&](float x, float y, int expected) {
        const auto serial = editor.strike_serial();
        const auto before = capture();
        pointer(Phase::down, x, y);
        const auto struck = capture();
        pointer(Phase::up, x, y);
        if (!evidence.empty()) write_frame(evidence / (std::to_string(expected) + "-" + std::to_string(serial) + ".png"), struck);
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
        verify_note(expected);
        std::cout << "MIDI " << expected << " matched editor attack, peak " << peak << '\n';
    };

    click(537,310,GongProcessor::kRootNote);
    click(687,310,GongProcessor::kRootNote);
    const auto stage_serial = editor.strike_serial();
    for (const float x : {945.0f, 1060.0f}) {
        pointer(Phase::down, x, 345);
        pointer(Phase::up, x, 345);
        if (editor.strike_serial() != stage_serial)
            throw std::runtime_error("An empty area of the Gong stage triggered a strike");
    }
    click(157,742,48);
    click(196,742,50);
    const auto key = [&](NSEventType type) {
        return [NSEvent keyEventWithType:type location:NSZeroPoint modifierFlags:0 timestamp:0
            windowNumber:window.windowNumber context:nil characters:@"a"
            charactersIgnoringModifiers:@"a" isARepeat:NO keyCode:0];
    };
    const auto serial = editor.strike_serial();
    [editor.view() keyDown:key(NSEventTypeKeyDown)];
    const auto down = capture();
    [editor.view() keyUp:key(NSEventTypeKeyUp)];
    if (editor.strike_serial() != serial + 1 || editor.last_note() != 60 || down == capture())
        throw std::runtime_error("Gong QWERTY failed");
    midi::MidiBuffer keys, key_out;
    processor.process(output, {}, keys, key_out, context);
    verify_note(60);
    const auto tap = [&](float x, float y) {
        pointer(Phase::down,x,y);
        pointer(Phase::up,x,y);
    };
    // The single plate exposes four Easy dials before the first pin.
    struct Dial { const char* name; int x; state::ParamID id; float delta; };
    constexpr Dial dials[] = {
        {"Beater", 89, examples::kGongHardness, .2f},
        {"Strike Point", 189, examples::kGongTone, .12f},
        {"Bloom", 289, examples::kGongBloom, .2f},
        {"Size", 389, examples::kGongTune, -.2f}
    };
    for (const auto& dial : dials) {
        const float initial = params.get_normalized(dial.id);
        const auto before = capture();
        const auto drag = [&](float y) {
            pointer(Phase::down, dial.x, 577);
            pointer(Phase::move, dial.x, y);
            pointer(Phase::up, dial.x, y);
        };
        drag(537);
        if (capture() == before || std::abs(params.get_normalized(dial.id) - initial - dial.delta) > .002f)
            throw std::runtime_error(std::string("Gong dial failed: ") + dial.name);
        drag(617);
        if (std::abs(params.get_normalized(dial.id) - initial) > .002f)
            throw std::runtime_error(std::string("Gong dial did not return: ") + dial.name);
    }
    const auto articulation = [&](int x, float hardness, float damping) {
        const auto before = capture();
        tap(x, 596);
        if (capture() == before || std::abs(params.get_normalized(examples::kGongHardness) - hardness) > .002f
            || std::abs(processor.damping.load() - damping) > .002f)
            throw std::runtime_error("Gong articulation did not update the plate");
    };
    articulation(644, .25f, 0.f);  // Soft
    articulation(983, .75f, 0.f);  // Hard
    articulation(1153, .5f, 1.f);  // Choke
    articulation(814, .5f, 0.f);   // Medium
    tap(1215,26);
    if (!evidence.empty()) write_frame(evidence / "pro.png", capture());
    tap(604,672);
    tap(1140,26);
    if (!evidence.empty()) write_frame(evidence / "pinned.png", capture());
    const float tone_before = params.get_value(examples::kGongTone);
    const auto before = capture();
    pointer(Phase::down,489,577);
    pointer(Phase::move,489,537);
    pointer(Phase::up,489,537);
    if (capture() == before || params.get_value(examples::kGongTone) <= tone_before) throw std::runtime_error("Pinned Shimmer did not move");
    tap(1215,26);
    struct Probe { const char* label; int tab, column, row; };
    constexpr Probe probes[] = {
        {"Plate thickness",75,0,0}, {"Bloom time",75,1,0}, {"Shimmer",75,0,1}, {"Hammered",75,1,1},
        {"Beater mass",143,0,0}, {"Felt hardness",143,1,0}, {"Rebound",143,0,1},
        {"Room",213,0,0}, {"Distance",213,1,0}, {"Stereo width",213,0,1}, {"Tail",213,1,1}
    };
    int failures = 0;
    for (const auto& probe : probes) {
        tap(probe.tab,578);
        const auto render_hit = [&](float fraction, const char* suffix) {
            const float x = 207 + 621 * probe.column + 279 * fraction;
            const float y = 626 + 46 * probe.row;
            tap(x,y);
            processor.prepare(prepare);
            const auto previous = editor.strike_serial();
            tap(537, 310);
            if (editor.strike_serial() != previous + 1)
                throw std::runtime_error("Missing probe hit");
            std::vector<float> samples;
            midi::MidiBuffer input, midi_out;
            audio::AudioFileData take;
            take.sample_rate = 48000;
            take.channels.resize(2);
            for (int block = 0; block < 282; ++block) {
                processor.process(output, {}, input, midi_out, context);
                take.channels[0].insert(take.channels[0].end(),left.begin(),left.end());
                take.channels[1].insert(take.channels[1].end(),right.begin(),right.end());
                samples.insert(samples.end(),left.begin(),left.end());
                samples.insert(samples.end(),right.begin(),right.end());
            }
            if (suffix && !evidence.empty()) {
                const auto file = evidence / (std::string(probe.label) + suffix + ".wav");
                if (!audio::write_wav_file(file.string(), take, audio::WavBitDepth::Float32))
                    throw std::runtime_error("Cannot write control comparison");
            }
            return samples;
        };
        const auto low = render_hit(.15f,"-low");
        const auto high = render_hit(.85f,"-high");
        const auto repeat = render_hit(.15f,nullptr);
        double delta = 0, noise = 0, energy = 0;
        for (size_t i=0; i<low.size(); ++i) {
            delta += std::pow(low[i] - high[i],2);
            noise += std::pow(low[i] - repeat[i],2);
            energy += low[i]*low[i];
        }
        std::cout << probe.label << " relative RMS delta " << std::sqrt(delta/energy)
                  << " repeat " << std::sqrt(noise/energy) << '\n';
        if (!(energy > .001 && delta > std::max(1e-8 * energy, 100 * noise)))
        {
            std::cerr << "No reproducible audio response: " << probe.label << '\n';
            ++failures;
        }
        tap(346 + 621 * probe.column,626 + 46 * probe.row);
    }
    if (failures) throw std::runtime_error("Pro control audio verification failed");
    std::cout << "Gong keyboard, MIDI, QWERTY, Pro and pinned Shimmer passed\n";
}
} // namespace

int run_gong(int argc, char** argv) {
    if ((argc == 2 || argc == 3) && std::string_view(argv[1]) == "--verify-imported-ui") {
        @autoreleasepool {
            try {
                [NSApplication sharedApplication];
                const std::filesystem::path directory = argc == 3 ? argv[2] : "";
                if (!directory.empty()) std::filesystem::create_directories(directory);
                verify_gong(directory);
                return 0;
            } catch (const std::exception& error) {
                std::cerr << error.what() << '\n';
                return 1;
            }
        }
    }
    pulp::format::StandaloneApp app([]() -> std::unique_ptr<pulp::format::Processor> {
        return std::make_unique<VellumGong>();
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
std::unique_ptr<pulp::format::Processor> pulp::examples::create_gong() {
    return std::make_unique<VellumGong>();
}
#endif

pulp::format::EditorFactory* pulp::examples::gong_editor_factory() {
    static GongEditorFactory factory;
    return &factory;
}
