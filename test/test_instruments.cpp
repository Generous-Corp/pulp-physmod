// A smoke test per instrument: each one loads, renders real audio through its
// Processor, and is measured -- non-silent, finite, bounded, and (where the
// instrument is pitched) at the note's pitch. The deep physics tests for each
// voice live with the DSP primitives in the Pulp core; these prove the shipped
// plugins actually make sound and behave.
#include "support/instrument_probe.hpp"

#include <catch2/catch_test_macros.hpp>
#include <catch2/catch_approx.hpp>

#include <pulp/view/ui_components.hpp>
#include <pulp/view/frame_clock.hpp>
#include <pulp/view/screenshot.hpp>
#include <pulp/view/widgets.hpp>

#include <array>
#include <fstream>

#include "va-drum/va_drum.hpp"
#include "pulp-kit/pulp_kit.hpp"
#include "modal-instrument/modal_instrument.hpp"
#include "prepared-piano/prepared_piano.hpp"
#include "bowed-string/bowed_string_instrument.hpp"
#include "gong/gong_instrument.hpp"

using namespace physmod::test;
using pulp::examples::create_va_drum;
using pulp::examples::create_pulp_kit;
using pulp::examples::create_modal_instrument;
using pulp::examples::create_prepared_piano;
using pulp::examples::create_bowed_string;
using pulp::examples::create_gong;

namespace {
double cents(double f, double ref) { return 1200.0 * std::log2(f / ref); }

pulp::view::View* find_view(pulp::view::View& root, const std::string& id) {
    if (root.id() == id) return &root;
    for (std::size_t i = 0; i < root.child_count(); ++i) {
        if (auto* found = find_view(*root.child_at(i), id)) return found;
    }
    return nullptr;
}

std::size_t count_knobs(pulp::view::View& root) {
    std::size_t count = dynamic_cast<pulp::view::Knob*>(&root) ? 1u : 0u;
    for (std::size_t i = 0; i < root.child_count(); ++i)
        count += count_knobs(*root.child_at(i));
    return count;
}

template <std::size_t N>
bool strictly_increasing(const std::array<double, N>& values) {
    for (std::size_t i = 1; i < N; ++i)
        if (!(values[i] > values[i - 1])) return false;
    return true;
}

float classic_position_value(pulp::state::ParamID id, int position) {
    using namespace pulp::examples;
    if (id == kPulpKitKickTune)
        return 0.5f + 1.5f * static_cast<float>(position) / 100.0f;
    return static_cast<float>(position);
}

std::vector<float> render_pulpkit_position(pulp::state::ParamID id, int position) {
    auto kit = create_pulp_kit();
    return render(*kit, {{0, 36, 100}}, 2.5,
                  {{id, classic_position_value(id, position)}});
}
}  // namespace

TEST_CASE("VaDrum renders a bounded, non-silent bass drum", "[instrument][va-drum]") {
    auto p = create_va_drum();
    const auto y = render(*p, {{int(0.01 * kFs), 36, 110}}, 1.5);
    REQUIRE(all_finite(y));
    REQUIRE(peak(y) > 0.01);       // it speaks
    REQUIRE(peak(y) <= 1.5);       // and is not blowing up
    // MIDI 36 is one octave above VaDrum's reference root after chromatic
    // playback landed, so the stock ~48 Hz circuit pitch appears near 96 Hz.
    REQUIRE(estimate_f0(y, 0.1, 0.4, 30.0, 120.0) ==
            Catch::Approx(96.39).margin(2.0));
}

TEST_CASE("all processor descriptors carry the release version", "[release][version]") {
    const std::array processors{
        create_va_drum(), create_pulp_kit(), create_modal_instrument(),
        create_prepared_piano(), create_bowed_string(), create_gong()};
    for (const auto& processor : processors)
        CHECK(processor->descriptor().version == PULP_PHYSMOD_VERSION);
}

TEST_CASE("BowedString imported surface has native parameter hit targets",
          "[instrument][bowed-string][editor]") {
    using namespace pulp::examples;
    BowedStringInstrument instrument;
    pulp::state::StateStore store;
    instrument.set_state_store(&store);
    instrument.define_parameters(store);

    auto editor = instrument.create_view();
    REQUIRE(editor != nullptr);
    const auto authored_surface = find_view(*editor, "imported-surface");
    REQUIRE(authored_surface != nullptr);
    CHECK(authored_surface->bounds().width == Catch::Approx(1280.0f));
    CHECK(authored_surface->bounds().height == Catch::Approx(800.0f));
    CHECK(find_view(*editor, "imported-preset-prev") != nullptr);
    CHECK(find_view(*editor, "imported-preset-next") != nullptr);
    CHECK(find_view(*editor, "imported-easy") != nullptr);
    CHECK(find_view(*editor, "imported-pro") != nullptr);
    auto* typed_editor = dynamic_cast<pulp::examples::physical_studio_ui::InstrumentEditor*>(editor.get());
    REQUIRE(typed_editor != nullptr);
    auto* pro = dynamic_cast<pulp::view::TextButton*>(find_view(*editor, "imported-pro"));
    REQUIRE(pro != nullptr);
    REQUIRE(pro->on_click);
    pro->on_click();
    CHECK(typed_editor->ui_state().mode == "pro");
    editor->set_bounds({0, 0, 1280, 800});
    editor->layout_children();

    // The browser-faithful surface supplies the artwork. Five transparent
    // native knobs own the authored control positions and the DSP bindings.
    for (int id = 0; id < 5; ++id)
        REQUIRE(find_view(*editor, "imported-control:" + std::to_string(id)) != nullptr);
    REQUIRE(count_knobs(*editor) == 6);
    auto* level_knob = dynamic_cast<pulp::view::Knob*>(
        find_view(*editor, "imported-control:0"));
    REQUIRE(level_knob != nullptr);
    const float level_before = store.get_normalized(kBowLevel);
    level_knob->on_mouse_down({level_knob->bounds().width * 0.5f,
                               level_knob->bounds().height * 0.5f});
    level_knob->on_mouse_drag({level_knob->bounds().width * 0.5f,
                               level_knob->bounds().height * 0.1f});
    level_knob->on_mouse_up({level_knob->bounds().width * 0.5f,
                             level_knob->bounds().height * 0.1f});
    CHECK(store.get_normalized(kBowLevel) > level_before);
    auto* keyboard = dynamic_cast<pulp::view::MidiKeyboard*>(
        find_view(*editor, "performance-keyboard"));
    REQUIRE(keyboard != nullptr);
    keyboard->note_on(60, 0.8f);
    REQUIRE(keyboard->is_note_on(60));
    keyboard->note_off(60);
    REQUIRE_FALSE(keyboard->is_note_on(60));

    auto* stage = find_view(*editor, "stage-gesture");
    REQUIRE(stage != nullptr);
    stage->set_bounds({0, 0, 900, 460});
    pulp::view::MouseEvent press;
    press.phase = pulp::view::MousePhase::press;
    press.is_down = true;
    press.position = {720, 80};
    stage->on_mouse_event(press);
    REQUIRE(store.get_normalized(pulp::examples::kBowPosition) > 0.7f);
    REQUIRE(store.get_normalized(pulp::examples::kBowForce) > 0.7f);
}

TEST_CASE("BowedString imported surface keeps authored geometry under resize",
          "[instrument][bowed-string][editor][resize]") {
    using namespace pulp::examples;
    BowedStringInstrument instrument;
    pulp::state::StateStore store;
    instrument.set_state_store(&store);
    instrument.define_parameters(store);
    auto editor = instrument.create_view();
    REQUIRE(editor != nullptr);

    // The imported canvas is authored at 1280x800. Native interaction must
    // use the same transform as the artwork, so shrinking the editor scales
    // both paint and hit regions together rather than leaving fixed overlays.
    editor->set_bounds({0, 0, 1280, 800});
    editor->layout_children();
    const auto source_keyboard = find_view(*editor, "performance-keyboard")->bounds();
    const auto source_stage = find_view(*editor, "stage-gesture")->bounds();
    const auto source_knob = find_view(*editor, "imported-control:0")->bounds();

    editor->set_bounds({0, 0, 640, 400});
    editor->layout_children();
    const auto resized_keyboard = find_view(*editor, "performance-keyboard")->bounds();
    const auto resized_stage = find_view(*editor, "stage-gesture")->bounds();
    const auto resized_knob = find_view(*editor, "imported-control:0")->bounds();

    constexpr float scale = 0.5f;
    CHECK(resized_keyboard.x == Catch::Approx(source_keyboard.x * scale));
    CHECK(resized_keyboard.y == Catch::Approx(source_keyboard.y * scale));
    CHECK(resized_keyboard.width == Catch::Approx(source_keyboard.width * scale));
    CHECK(resized_keyboard.height == Catch::Approx(source_keyboard.height * scale));
    CHECK(resized_stage.x == Catch::Approx(source_stage.x * scale));
    CHECK(resized_stage.y == Catch::Approx(source_stage.y * scale));
    CHECK(resized_stage.width == Catch::Approx(source_stage.width * scale));
    CHECK(resized_stage.height == Catch::Approx(source_stage.height * scale));
    CHECK(resized_knob.x == Catch::Approx(source_knob.x * scale));
    CHECK(resized_knob.y == Catch::Approx(source_knob.y * scale));
    CHECK(resized_knob.width == Catch::Approx(source_knob.width * scale));
    CHECK(resized_knob.height == Catch::Approx(source_knob.height * scale));
}

TEST_CASE("Physical Studio desktop typing keyboard maps QWERTY to notes",
          "[instrument][editor][musical-typing]") {
    pulp::view::MusicalTypingController typing;
    std::vector<int> pressed;
    std::vector<int> released;
    typing.on_note_on = [&](int note, float) { pressed.push_back(note); };
    typing.on_note_off = [&](int note) { released.push_back(note); };

    pulp::view::KeyEvent down;
    down.key = pulp::view::KeyCode::a;
    down.is_down = true;
    REQUIRE(typing.handle_key(down));
    CHECK(pressed == std::vector<int>{60});

    down.is_repeat = true;
    CHECK(typing.handle_key(down));
    CHECK(pressed == std::vector<int>{60});

    pulp::view::KeyEvent up = down;
    up.is_down = false;
    up.is_repeat = false;
    REQUIRE(typing.handle_key(up));
    CHECK(released == std::vector<int>{60});

    pulp::view::KeyEvent octave = down;
    octave.key = pulp::view::KeyCode::x;
    octave.is_repeat = false;
    REQUIRE(typing.handle_key(octave));
    octave.key = pulp::view::KeyCode::s;
    octave.is_repeat = false;
    REQUIRE(typing.handle_key(octave));
    CHECK(pressed.back() == 74);
    typing.all_notes_off();
    CHECK(released.back() == 74);
}

TEST_CASE("Physical Studio UI state round-trips per instrument", "[instrument][editor][state]") {
    using pulp::examples::physical_studio_ui::InstrumentUiState;
    InstrumentUiState original;
    original.instrument_id = "cello";
    original.mode = "pro";
    original.selected_page = "performance";
    original.set_visible("bow-force", false);
    original.set_visible("vibrato", true);

    const auto encoded = original.serialize();
    const auto decoded = InstrumentUiState::deserialize(encoded);
    REQUIRE(decoded.has_value());
    CHECK(decoded->instrument_id == "cello");
    CHECK(decoded->mode == "pro");
    CHECK_FALSE(decoded->is_visible("bow-force"));
    CHECK(decoded->is_visible("vibrato"));
    CHECK_FALSE(InstrumentUiState::deserialize("invalid").has_value());
}

TEST_CASE("Cello UI state travels through plugin state hooks",
          "[instrument][editor][state]") {
    auto source = create_bowed_string();
    pulp::state::StateStore source_store;
    source->set_state_store(&source_store);
    source->define_parameters(source_store);
    const auto initial = source->serialize_plugin_state();
    auto editor = source->create_view();
    auto* typed = dynamic_cast<pulp::examples::physical_studio_ui::InstrumentEditor*>(editor.get());
    REQUIRE(typed != nullptr);
    typed->set_mode("pro");
    typed->set_selected_page("motion");
    typed->set_control_visible("vibrato", false);
    typed->set_selected_page("motion");
    CHECK(typed->is_control_visible("stage"));
    CHECK_FALSE(typed->is_control_visible("keyboard"));
    typed->set_selected_page("performance");
    CHECK(typed->is_control_visible("keyboard"));
    CHECK_FALSE(typed->ui_state().is_visible("vibrato"));
    CHECK_FALSE(typed->is_control_visible("vibrato"));
    const auto saved = source->serialize_plugin_state();
    REQUIRE(saved != initial);

    auto restored = create_bowed_string();
    REQUIRE(restored->deserialize_plugin_state(saved));
    const auto round_trip = restored->serialize_plugin_state();
    CHECK(round_trip == saved);
    std::vector<uint8_t> malformed{'p', 'u', 'l', 'p'};
    CHECK_FALSE(restored->deserialize_plugin_state(malformed));
}

TEST_CASE("BowedString responds to MIDI pitch bend without instability",
          "[instrument][bowed-string][midi]") {
    auto p = create_bowed_string();
    const auto centered = render(*p, {{0, 60, 110}, {int(0.3 * kFs), 60, 0}}, 0.6);
    auto bent = create_bowed_string();
    auto bend = pulp::midi::MidiEvent::pitch_bend(0, 12288);
    bend.sample_offset = int(0.15 * kFs);
    const auto shifted = render(*bent, {{0, 60, 110}}, 0.6, {}, kFs, kBlock, {bend});
    REQUIRE(all_finite(centered));
    REQUIRE(all_finite(shifted));
    REQUIRE(peak(shifted) > 1.0e-5);
    REQUIRE(peak(shifted) <= 1.0);
}

TEST_CASE("BowedString extreme bow force stays host-safe",
          "[instrument][bowed-string][audio]") {
    auto instrument = create_bowed_string();
    pulp::state::StateStore store;
    instrument->set_state_store(&store);
    instrument->define_parameters(store);
    store.set_value(pulp::examples::kBowLevel, 100.0f);
    store.set_value(pulp::examples::kBowForce, 100.0f);
    const auto rendered = render(*instrument, {{0, 60, 127}}, 5.0);
    REQUIRE(all_finite(rendered));
    REQUIRE(peak(rendered) > 0.1);
    REQUIRE(peak(rendered) <= 1.0);
}

TEST_CASE("all instruments stay finite across host sample-rate and block-size contracts",
          "[instrument][host-matrix]") {
    using Factory = std::unique_ptr<pulp::format::Processor> (*)();
    constexpr std::array factories{
        static_cast<Factory>(create_va_drum),
        static_cast<Factory>(create_pulp_kit),
        static_cast<Factory>(create_modal_instrument),
        static_cast<Factory>(create_prepared_piano),
        static_cast<Factory>(create_bowed_string),
        static_cast<Factory>(create_gong)};
    constexpr std::array configs{
        std::pair{44100.0, 32},
        std::pair{44100.0, 64},
        std::pair{44100.0, 512},
        std::pair{44100.0, 1024},
        std::pair{48000.0, 128},
        std::pair{48000.0, 512},
        std::pair{48000.0, 1024},
        std::pair{96000.0, 32},
        std::pair{96000.0, 512},
        std::pair{96000.0, 256},
        std::pair{96000.0, 1024},
        std::pair{176400.0, 32},
        std::pair{176400.0, 1024},
        std::pair{176400.0, 512},
        std::pair{192000.0, 32},
        std::pair{192000.0, 512},
        std::pair{192000.0, 1024}};

    for (const auto& config : configs) {
        for (std::size_t i = 0; i < factories.size(); ++i) {
            auto processor = factories[i]();
            const auto y = render(*processor, {{0, 36, 110}}, 0.4, {},
                                  config.first, config.second);
            INFO("factory index " << i << ", sample rate " << config.first
                                   << ", block size " << config.second);
            REQUIRE(all_finite(y));
            REQUIRE(peak(y) > 1.0e-5);
            REQUIRE(peak(y) <= 2.0);
        }
    }
}

TEST_CASE("PulpKit routes notes to voices and stays bounded", "[instrument][pulp-kit]") {
    auto p = create_pulp_kit();
    // kick, snare, closed hat at different times
    const auto y = render(*p, {{int(0.01 * kFs), 36, 120},
                               {int(0.3 * kFs), 38, 120},
                               {int(0.6 * kFs), 42, 120}}, 1.2);
    REQUIRE(all_finite(y));
    REQUIRE(peak(y) > 0.01);
    REQUIRE(peak(y) <= 1.5);
}

TEST_CASE("PulpKit appends authentic Snappy without moving released ids",
          "[instrument][pulp-kit][parameters]") {
    using namespace pulp::examples;
    STATIC_REQUIRE(kPulpKitKickLevel == 0);
    STATIC_REQUIRE(kPulpKitMaracasTone == 52);
    STATIC_REQUIRE(kPulpKitSnareSnappy == 53);
    STATIC_REQUIRE(kPulpKitParamCount == 13 * 4 + 2);

    PulpKit kit;
    pulp::state::StateStore store;
    kit.set_state_store(&store);
    kit.define_parameters(store);

    REQUIRE(store.param_count() == kPulpKitParamCount);
    REQUIRE(store.all_groups().size() == 13);
    REQUIRE(store.info(kPulpKitSnareSnappy) != nullptr);
    REQUIRE(store.info(kPulpKitSnareSnappy)->name == "Snare Snappy");
    REQUIRE(store.get_value(kPulpKitSnareSnappy) == Catch::Approx(100.0f));

    // Exercise the exact host-state contract across all released ids plus the
    // appended Snappy id. A position-dependent pattern catches omissions and
    // accidental id aliases without depending on any one parameter's range.
    for (int id = 0; id < kPulpKitParamCount; ++id)
        store.set_normalized(id, static_cast<float>(id + 1) /
                                  static_cast<float>(kPulpKitParamCount + 1));
    const auto blob = store.serialize();

    PulpKit restored_kit;
    pulp::state::StateStore restored;
    restored_kit.set_state_store(&restored);
    restored_kit.define_parameters(restored);
    REQUIRE(restored.deserialize(blob));
    REQUIRE(restored.param_count() == kPulpKitParamCount);
    for (int id = 0; id < kPulpKitParamCount; ++id)
        CHECK(restored.get_normalized(id) == Catch::Approx(store.get_normalized(id)));
}

TEST_CASE("PulpKit Snappy is neutral at default and scales only the noise path",
          "[instrument][pulp-kit][snappy]") {
    using pulp::examples::SnareVoice;
    SnareVoice released_default;
    SnareVoice explicit_neutral;
    released_default.prepare(kFs);
    explicit_neutral.prepare(kFs);
    explicit_neutral.set_snappy_level(1.0f);
    released_default.trigger(0.8);
    explicit_neutral.trigger(0.8);

    for (int i = 0; i < 4096; ++i)
        REQUIRE(released_default.process() == explicit_neutral.process());

    SnareVoice shell_snappy_off;
    SnareVoice shell_snappy_on;
    shell_snappy_off.prepare(kFs);
    shell_snappy_on.prepare(kFs);
    shell_snappy_off.set_balance(0.0f);
    shell_snappy_on.set_balance(0.0f);
    shell_snappy_off.set_snappy_level(0.0f);
    shell_snappy_on.set_snappy_level(1.0f);
    shell_snappy_off.trigger(0.8);
    shell_snappy_on.trigger(0.8);
    for (int i = 0; i < 4096; ++i)
        REQUIRE(shell_snappy_off.process() == shell_snappy_on.process());

    SnareVoice noise_off;
    SnareVoice noise_on;
    noise_off.prepare(kFs);
    noise_on.prepare(kFs);
    noise_off.set_balance(1.0f);
    noise_on.set_balance(1.0f);
    noise_off.set_snappy_level(0.0f);
    noise_on.set_snappy_level(1.0f);
    noise_off.trigger(0.8);
    noise_on.trigger(0.8);
    double off_energy = 0.0;
    double on_energy = 0.0;
    for (int i = 0; i < 4096; ++i) {
        const double off = noise_off.process();
        const double on = noise_on.process();
        off_energy += off * off;
        on_energy += on * on;
    }
    REQUIRE(off_energy == 0.0);
    REQUIRE(on_energy > 0.0);
}

TEST_CASE("PulpKit editor exposes every control in one MIDI-ordered surface",
          "[instrument][pulp-kit][editor]") {
    using namespace pulp::examples;
    PulpKit kit;
    pulp::state::StateStore store;
    kit.set_state_store(&store);
    kit.define_parameters(store);

    auto editor = kit.create_view();
    REQUIRE(editor != nullptr);
    editor->set_bounds({0, 0, 1200, 480});
    editor->layout_children();
    REQUIRE(find_view(*editor, "surface-tabs") == nullptr);
    auto* surface = find_view(*editor, "kit-surface");
    REQUIRE(surface != nullptr);
    REQUIRE(surface->child_count() == kPulpKitVoiceCount);

    constexpr std::array<const char*, kPulpKitVoiceCount> midi_order{
        "voice:36", "voice:37", "voice:38", "voice:39", "voice:41",
        "voice:42", "voice:45", "voice:46", "voice:48", "voice:49",
        "voice:51", "voice:70", "voice:75"};
    for (std::size_t i = 0; i < midi_order.size(); ++i) {
        INFO("voice column " << midi_order[i]);
        CHECK(surface->child_at(i)->id() == midi_order[i]);
        const auto b = surface->child_at(i)->bounds();
        CHECK(b.x >= 0.0f);
        CHECK(b.right() <= surface->local_bounds().right() + 0.01f);
        CHECK(b.bottom() <= surface->local_bounds().bottom() + 0.01f);
    }

    for (int id = 0; id < kPulpKitParamCount; ++id)
        REQUIRE(find_view(*editor, "control:" + std::to_string(id)) != nullptr);
    REQUIRE(count_knobs(*editor) == kPulpKitParamCount);

    // The advertised minimum editor size is still a one-screen surface: every
    // column and every knob stays inside its immediate viewport.
    editor->set_bounds({0, 0, 780, 420});
    editor->layout_children();
    for (std::size_t i = 0; i < surface->child_count(); ++i) {
        const auto* column = surface->child_at(i);
        const auto column_bounds = column->bounds();
        CHECK(column_bounds.right() <= surface->local_bounds().right() + 0.01f);
        CHECK(column_bounds.bottom() <= surface->local_bounds().bottom() + 0.01f);
        for (std::size_t control = 0; control < column->child_count(); ++control) {
            const auto knob_bounds = column->child_at(control)->bounds();
            CHECK(knob_bounds.right() <= column->local_bounds().right() + 0.01f);
            CHECK(knob_bounds.bottom() <= column->local_bounds().bottom() + 0.01f);
        }
    }

    editor->set_bounds({0, 0, 1200, 480});
    editor->layout_children();
    const auto png = pulp::view::render_to_png(
        *editor, 1200, 480, 1.0f, pulp::view::ScreenshotBackend::skia);
    REQUIRE(png.size() > 1000);
    std::ofstream("/tmp/pulpkit-single-surface.png", std::ios::binary)
        .write(reinterpret_cast<const char*>(png.data()),
               static_cast<std::streamsize>(png.size()));

    pulp::view::FrameClock clock;
    editor->set_frame_clock(&clock);
    auto* snare_column = dynamic_cast<pulp_kit_ui::VoiceColumn*>(
        find_view(*editor, "voice:38"));
    REQUIRE(snare_column != nullptr);
    CHECK(snare_column->flash_intensity() == 0.0f);

    pulp::format::PrepareContext prepare_context;
    prepare_context.sample_rate = kFs;
    prepare_context.max_buffer_size = kBlock;
    kit.prepare(prepare_context);
    std::array<float, kBlock> left{}, right{}, input{};
    float* output_channels[] = {left.data(), right.data()};
    const float* input_channels[] = {input.data(), input.data()};
    pulp::audio::BufferView<float> output(output_channels, 2, kBlock);
    pulp::audio::BufferView<const float> audio_input(input_channels, 2, kBlock);
    pulp::format::ProcessContext process_context;
    process_context.sample_rate = kFs;
    process_context.num_samples = kBlock;
    auto trigger_note = [&](std::uint8_t note) {
        pulp::midi::MidiBuffer midi_in, midi_out;
        midi_in.add(pulp::midi::MidiEvent::note_on(0, note, 100));
        kit.process(output, audio_input, midi_in, midi_out, process_context);
    };

    trigger_note(38);
    clock.pump_activity(1.0f / 60.0f);
    CHECK(snare_column->flash_intensity() == 1.0f);
    const auto hit_png = pulp::view::render_to_png(
        *editor, 1200, 480, 1.0f, pulp::view::ScreenshotBackend::skia);
    REQUIRE(hit_png.size() > 1000);
    std::ofstream("/tmp/pulpkit-midi-hit.png", std::ios::binary)
        .write(reinterpret_cast<const char*>(hit_png.data()),
               static_cast<std::streamsize>(hit_png.size()));
    clock.tick(0.21f);
    CHECK(snare_column->flash_intensity() > 0.0f);
    CHECK(snare_column->flash_intensity() < 1.0f);
    clock.tick(0.22f);
    CHECK(snare_column->flash_intensity() == Catch::Approx(0.0f));

    // A repeated hit restarts the pulse at full intensity.
    trigger_note(38);
    clock.pump_activity(1.0f / 60.0f);
    CHECK(snare_column->flash_intensity() == 1.0f);

    constexpr std::array<std::uint8_t, kPulpKitVoiceCount - 1> other_notes{
        36, 37, 39, 41, 42, 45, 46, 48, 49, 51, 70, 75};
    for (const auto note : other_notes) {
        auto* column = dynamic_cast<pulp_kit_ui::VoiceColumn*>(
            find_view(*editor, "voice:" + std::to_string(note)));
        REQUIRE(column != nullptr);
        CHECK(column->flash_intensity() == 0.0f);
        trigger_note(note);
        clock.pump_activity(1.0f / 60.0f);
        CHECK(column->flash_intensity() == 1.0f);
    }
}

TEST_CASE("PulpKit bass-drum sweeps pin numeric reference-facing behavior",
          "[instrument][pulp-kit][parity]") {
    using namespace pulp::examples;
    constexpr std::array<int, 5> positions{0, 25, 50, 75, 100};

    std::array<double, 5> tone{};
    std::array<double, 5> decay{};
    std::array<double, 5> tune{};
    std::array<double, 5> level{};
    for (std::size_t i = 0; i < positions.size(); ++i) {
        tone[i] = difference_brightness(
            render_pulpkit_position(kPulpKitKickTone, positions[i]));
        decay[i] = estimate_t60(render_pulpkit_position(kPulpKitKickDecay, positions[i]));
        tune[i] = estimate_f0(render_pulpkit_position(kPulpKitKickTune, positions[i]),
                              0.08, 0.35, 15.0, 120.0);
        level[i] = rms(render_pulpkit_position(kPulpKitKickLevel, positions[i]), 0.0, 2.5);
    }

    // All four shipped controls must remain audibly effective across the
    // surface; these numeric anchors turn a disconnected/no-op knob into a CI
    // failure rather than relying on listening or committed reference audio.
    REQUIRE(strictly_increasing(tone));
    REQUIRE(strictly_increasing(decay));
    REQUIRE(strictly_increasing(tune));
    REQUIRE(level[0] == 0.0);
    REQUIRE(strictly_increasing(level));
    constexpr std::array<double, 5> expected_tone{
        0.009728, 0.009994, 0.010438, 0.011427, 0.020552};
    constexpr std::array<double, 5> expected_decay{
        0.3261, 0.5137, 1.0350, 1.7642, 2.6578};
    constexpr std::array<double, 5> expected_tune{
        23.976, 42.819, 60.683, 80.0, 96.579};
    constexpr std::array<double, 5> expected_level{
        0.0, 0.007482, 0.014964, 0.022445, 0.029927};
    constexpr std::array<double, 5> tone_margin{
        0.0002, 0.0002, 0.0002, 0.0002, 0.0004};
    constexpr std::array<double, 5> decay_margin{0.02, 0.03, 0.05, 0.08, 0.12};
    constexpr std::array<double, 5> tune_margin{0.5, 0.5, 0.7, 0.8, 1.0};
    constexpr std::array<double, 5> level_margin{1e-8, 0.0002, 0.0003, 0.0004, 0.0005};
    for (std::size_t i = 0; i < positions.size(); ++i) {
        CHECK(tone[i] == Catch::Approx(expected_tone[i]).margin(tone_margin[i]));
        CHECK(decay[i] == Catch::Approx(expected_decay[i]).margin(decay_margin[i]));
        CHECK(tune[i] == Catch::Approx(expected_tune[i]).margin(tune_margin[i]));
        CHECK(level[i] == Catch::Approx(expected_level[i]).margin(level_margin[i]));
    }

    // Trusted black-box Roland AU 1.1.4 sweep, kept sample-free: from 25%
    // upward PulpKit's T60 follows the measured Decay curve within 10%. The
    // minimum remains an explicitly measured gap (ours 0.326 s vs 0.128 s),
    // so it is pinned above but not mislabeled as matching.
    constexpr std::array<double, 5> reference_t60{
        0.12772, 0.47612, 1.01911, 1.77928, 2.57992};
    for (std::size_t i = 1; i < decay.size(); ++i)
        CHECK(decay[i] == Catch::Approx(reference_t60[i]).epsilon(0.10));

    // PulpKit's released Tune span is wider than the Roland software sweep,
    // but its shipped default (plain 1.0) is calibrated to the measured centre.
    auto default_tune = create_pulp_kit();
    const auto default_y = render(*default_tune, {{0, 36, 100}}, 2.5,
                                  {{kPulpKitKickTune, 1.0f}});
    CHECK(estimate_f0(default_y, 0.08, 0.35, 15.0, 120.0) ==
          Catch::Approx(48.1928).margin(0.5));
}

TEST_CASE("ModalInstrument renders at the note's pitch", "[instrument][modal]") {
    auto p = create_modal_instrument();
    const auto y = render(*p, {{int(0.01 * kFs), 60, 110}}, 1.0);
    REQUIRE(all_finite(y));
    REQUIRE(peak(y) > 0.005);
    const double f0 = estimate_f0(y, 0.05, 0.5, 200.0, 340.0);
    REQUIRE(std::fabs(cents(f0, 261.63)) < 50.0);  // within a semitone of middle C
}

TEST_CASE("PreparedPiano renders a pitched string", "[instrument][prepared-piano]") {
    auto p = create_prepared_piano();
    const auto y = render(*p, {{int(0.01 * kFs), 60, 110}}, 1.0);
    REQUIRE(all_finite(y));
    REQUIRE(peak(y) > 0.005);
    REQUIRE(peak(y) <= 2.0);
    const double f0 = estimate_f0(y, 0.05, 0.5, 200.0, 340.0);
    REQUIRE(std::fabs(cents(f0, 261.63)) < 60.0);
}

TEST_CASE("BowedString sustains rather than decaying", "[instrument][bowed-string]") {
    auto p = create_bowed_string();
    // Hold the note for the whole render.
    const auto y = render(*p, {{int(0.01 * kFs), 57, 100}}, 2.0);
    REQUIRE(all_finite(y));
    REQUIRE(peak(y) <= 2.0);
    // A bow holds energy in: late RMS is not a small fraction of mid RMS the way
    // a plucked/struck decay would be.
    const double mid = rms(y, 0.5, 0.8);
    const double late = rms(y, 1.5, 1.8);
    REQUIRE(mid > 0.005);
    REQUIRE(late > 0.5 * mid);
}

TEST_CASE("BowedString tone remains an effective brightness control",
          "[instrument][bowed-string][controls]") {
    using namespace pulp::examples;
    constexpr std::array<float, 5> tones{0.0f, 25.0f, 50.0f, 75.0f, 100.0f};
    std::array<double, tones.size()> brightness{};
    for (std::size_t i = 0; i < tones.size(); ++i) {
        brightness[i] = difference_brightness(
            render(*create_bowed_string(), {{int(0.01 * kFs), 60, 110}}, 1.2,
                   {{kBowTone, tones[i]}}));
    }
    REQUIRE(strictly_increasing(brightness));
    REQUIRE(brightness.back() > brightness.front() * 1.05);
}

TEST_CASE("Gong rings and stays bounded", "[instrument][gong]") {
    auto p = create_gong();
    const auto y = render(*p, {{int(0.01 * kFs), 48, 120}}, 2.0);
    REQUIRE(all_finite(y));
    REQUIRE(peak(y) > 0.005);
    REQUIRE(peak(y) <= 2.0);
    // Still ringing well after the strike.
    REQUIRE(rms(y, 1.0, 1.5) > 0.001);
}
