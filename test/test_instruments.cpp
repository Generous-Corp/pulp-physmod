// A smoke test per instrument: each one loads, renders real audio through its
// Processor, and is measured -- non-silent, finite, bounded, and (where the
// instrument is pitched) at the note's pitch. The deep physics tests for each
// voice live with the DSP primitives in the Pulp core; these prove the shipped
// plugins actually make sound and behave.
#include "support/instrument_probe.hpp"

#include <catch2/catch_test_macros.hpp>
#include <pulp/audio/performance_gesture_adapter.hpp>
#include <catch2/catch_approx.hpp>

#ifndef PHYSMOD_VELLUM_SDK
#include <pulp/view/ui_components.hpp>
#include <pulp/view/frame_clock.hpp>
#include <pulp/view/screenshot.hpp>
#include <pulp/view/widgets.hpp>
#endif

#include <array>
#include <fstream>
#include <limits>
#include <numbers>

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

#ifndef PHYSMOD_VELLUM_SDK
TEST_CASE("Imported Physical Studio artwork keeps DesignIR top-left orientation",
          "[ui][import][orientation]") {
    REQUIRE(pulp::examples::physical_studio_ui::EmbeddedImageView::
                uses_top_left_design_coordinates());
}
#endif

TEST_CASE("Physical Studio consumes the shared Pulp gesture adapter") {
    const pulp::audio::PerformanceGestureAdapter adapter;
    auto gesture = adapter.apply("bow-pressure", 0.7f);
    gesture = adapter.apply("bow-position", 0.35f, gesture);
    REQUIRE(gesture.pressure == 0.7f);
    REQUIRE(gesture.position == 0.35f);
}

namespace {
double cents(double f, double ref) { return 1200.0 * std::log2(f / ref); }

#ifndef PHYSMOD_VELLUM_SDK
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
#endif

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

TEST_CASE("VaDrum editor strike uses the same engine as a MIDI note", "[instrument][va-drum]") {
    pulp::examples::VaDrum editor;
    REQUIRE_FALSE(editor.strike_editor_drum(128, 100));
    REQUIRE_FALSE(editor.strike_editor_drum(36, 0));
    REQUIRE(editor.strike_editor_drum(36, 100));
    const auto from_editor = render(editor, {}, 0.5);
    pulp::examples::VaDrum midi;
    const auto from_midi = render(midi, {{0, 36, 100}}, 0.5);
    REQUIRE(peak(from_editor) > 0.01);
    REQUIRE(from_editor == from_midi);
}

TEST_CASE("all processor descriptors carry the release version", "[release][version]") {
    const std::array processors{
        create_va_drum(), create_pulp_kit(), create_modal_instrument(),
        create_prepared_piano(), create_bowed_string(), create_gong()};
    for (const auto& processor : processors)
        CHECK(processor->descriptor().version == PULP_PHYSMOD_VERSION);
}

TEST_CASE("BowedString editor note and release render identically to hosted MIDI",
          "[instrument][bowed-string][midi]") {
    constexpr int note = 57;
    const auto render_note = [=](bool editor_events, float finger_noise) {
        pulp::examples::BowedStringInstrument instrument;
        pulp::state::StateStore store;
        instrument.set_state_store(&store);
        instrument.define_parameters(store);
        store.set_value(pulp::examples::kBowFingerNoise, finger_noise);
        pulp::format::PrepareContext prepare;
        prepare.sample_rate = kFs;
        prepare.max_buffer_size = kBlock;
        instrument.prepare(prepare);
        pulp::format::ProcessContext context;
        context.sample_rate = kFs;
        context.num_samples = kBlock;
        std::array<float, kBlock> left{}, right{};
        float* channels[]{left.data(), right.data()};
        pulp::audio::BufferView<float> output(channels, 2, kBlock);
        std::vector<float> samples;
        for (int block = 0; block < 128; ++block) {
            pulp::midi::MidiBuffer events, replies;
            if (block == 0) {
                if (editor_events) instrument.play_editor_note(note, 1.0f);
                else events.add(pulp::midi::MidiEvent::note_on(0, note, 127));
            }
            if (block == 64) {
                if (editor_events) instrument.release_editor_note(note);
                else events.add(pulp::midi::MidiEvent::note_off(0, note, 0));
            }
            instrument.process(output, {}, events, replies, context);
            if (block == 0 || block == 63 || block == 64) {
                const std::array<std::uint64_t, 2> expected{
                    !editor_events && block < 64 ? std::uint64_t{1} << note : 0, 0};
                CHECK(instrument.editor_sounding_notes() == expected);
            }
            samples.insert(samples.end(), left.begin(), left.end());
        }
        return samples;
    };
    const auto editor = render_note(true, 80.0f);
    REQUIRE(peak(editor) > 0.01);
    REQUIRE(editor == render_note(false, 80.0f));
    CHECK(editor != render_note(false, 0.0f));
}

#ifndef PHYSMOD_VELLUM_SDK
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
    CHECK(pro->opacity() > 0.0f);
    pro->on_click();
    CHECK(typed_editor->ui_state().mode == "pro");
    editor->set_bounds({0, 0, 1280, 800});
    editor->layout_children();

    REQUIRE(count_knobs(*editor) == 2);
    auto* pressure = dynamic_cast<pulp::view::Knob*>(
        find_view(*editor, "imported-control:4"));
    REQUIRE(pressure != nullptr);
    REQUIRE(editor->hit_test({89.0f, 569.0f}) == pressure);
    const float pressure_before = store.get_normalized(kBowForce);
    const float level_before = store.get_normalized(kBowLevel);
    pressure->on_mouse_down({30.0f, 30.0f});
    pressure->on_mouse_drag({30.0f, 5.0f});
    pressure->on_mouse_up({30.0f, 5.0f});
    CHECK(store.get_normalized(kBowForce) > pressure_before);
    CHECK(store.get_normalized(kBowLevel) == level_before);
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
    press.position = {675, 180};
    stage->on_mouse_event(press);
    REQUIRE(store.get_normalized(pulp::examples::kBowPosition) > 0.7f);
    REQUIRE(store.get_normalized(pulp::examples::kBowForce) > 0.6f);
}

TEST_CASE("Cello stage releases the same string after a bow drag",
          "[instrument][bowed-string][editor]") {
    pulp::state::StateStore store;
    pulp::examples::BowedStringInstrument instrument;
    instrument.define_parameters(store);
    std::vector<int> events;
    pulp::examples::physical_studio_ui::StageGestureView stage(
        store, pulp::examples::kBowPosition, pulp::examples::kBowForce,
        [&](int note, float) { events.push_back(note); },
        [&](int note) { events.push_back(-note); });
    stage.set_bounds({0, 0, 900, 460});
    pulp::view::MouseEvent event;
    event.phase = pulp::view::MousePhase::press;
    event.is_down = true;
    event.position = {675, 180};
    stage.on_mouse_event(event);
    REQUIRE(events == std::vector<int>{57});
    event.position = {675, 260};
    stage.on_mouse_event(event);
    event.phase = pulp::view::MousePhase::release;
    event.is_down = false;
    stage.on_mouse_event(event);
    CHECK((events == std::vector<int>{57, -57}));
}

TEST_CASE("BowedString stage bow reaches the processor without external MIDI",
          "[instrument][bowed-string][editor]") {
    pulp::state::StateStore store;
    pulp::examples::BowedStringInstrument instrument;
    instrument.set_state_store(&store);
    instrument.define_parameters(store);
    pulp::format::PrepareContext prepare;
    prepare.sample_rate = kFs;
    prepare.max_buffer_size = kBlock;
    instrument.prepare(prepare);
    auto editor = instrument.create_view();
    REQUIRE(editor != nullptr);
    editor->layout_children();

    std::array<float, kBlock> left{}, right{}, zero{};
    float* channels[] = {left.data(), right.data()};
    const float* inputs[] = {zero.data(), zero.data()};
    pulp::audio::BufferView<float> output(channels, 2, kBlock);
    pulp::audio::BufferView<const float> input(inputs, 2, kBlock);
    pulp::format::ProcessContext context;
    context.sample_rate = kFs;
    context.num_samples = kBlock;
    auto sample_peak = [&](int blocks) {
        float maximum = 0.0f;
        for (int i = 0; i < blocks; ++i) {
            pulp::midi::MidiBuffer midi_in, midi_out;
            instrument.process(output, input, midi_in, midi_out, context);
            for (float sample : left) {
                REQUIRE(std::isfinite(sample));
                maximum = std::max(maximum, std::abs(sample));
            }
        }
        return maximum;
    };
    CHECK(sample_peak(1) == 0.0f);

    const pulp::view::Point contact{855.0f, 300.0f};
    auto* stage = editor->hit_test(contact);
    REQUIRE(stage != nullptr);
    REQUIRE(stage->id() == "stage-gesture");
    pulp::view::MouseEvent event;
    event.position = {contact.x - stage->bounds().x, contact.y - stage->bounds().y};
    event.phase = pulp::view::MousePhase::press;
    event.is_down = true;
    stage->on_mouse_event(event);
    CHECK(sample_peak(100) > 0.001f);
    event.phase = pulp::view::MousePhase::release;
    event.is_down = false;
    stage->on_mouse_event(event);
    sample_peak(750);
    CHECK(sample_peak(16) < 0.001f);
}

TEST_CASE("BowedString pressure drag changes audio from the editor keyboard",
          "[instrument][bowed-string][editor]") {
    using namespace pulp::examples;
    auto record = [](bool drag, std::optional<float> reference_pressure = std::nullopt) {
        pulp::state::StateStore store;
        BowedStringInstrument instrument;
        instrument.set_state_store(&store);
        instrument.define_parameters(store);
        store.set_normalized(kBowForce, reference_pressure.value_or(0.55f));
        pulp::format::PrepareContext prepare;
        prepare.sample_rate = kFs;
        prepare.max_buffer_size = kBlock;
        instrument.prepare(prepare);

        auto editor = instrument.create_view();
        REQUIRE(editor != nullptr);
        editor->layout_children();
        if (drag) {
            const pulp::view::Point start{89.0f, 569.0f};
            auto* knob = editor->hit_test(start);
            REQUIRE(knob != nullptr);
            REQUIRE(knob->id() == "imported-control:4");
            const auto bounds = knob->bounds();
            const pulp::view::Point local{start.x - bounds.x, start.y - bounds.y};
            const pulp::view::Point end{local.x, local.y - 40.0f};
            knob->on_mouse_down(local);
            knob->on_mouse_drag(end);
            knob->on_mouse_up(end);
        }
        const auto pressure = store.get_normalized(kBowForce);

        std::array<float, kBlock> left{}, right{};
        float* channels[] = {left.data(), right.data()};
        pulp::audio::BufferView<float> output(channels, 2, kBlock);
        const pulp::audio::BufferView<const float> input(nullptr, 0, kBlock);
        pulp::format::ProcessContext context;
        context.sample_rate = kFs;
        context.num_samples = kBlock;
        auto process = [&] {
            pulp::midi::MidiBuffer midi_in, midi_out;
            instrument.process(output, input, midi_in, midi_out, context);
        };

        pulp::view::KeyEvent key;
        key.key = pulp::view::KeyCode::a;
        key.is_down = true;
        REQUIRE(editor->on_key_event(key));
        std::vector<float> sustained;
        sustained.reserve(192 * kBlock);
        for (int block = 0; block < 192; ++block) {
            process();
            sustained.insert(sustained.end(), left.begin(), left.end());
        }
        key.is_down = false;
        REQUIRE(editor->on_key_event(key));
        for (int block = 0; block < 766; ++block) process();
        REQUIRE(std::all_of(left.begin(), left.end(),
                           [](float sample) { return std::abs(sample) < 0.001f; }));
        return std::pair{pressure, std::move(sustained)};
    };

    const auto [idle_pressure, idle_audio] = record(false);
    const auto [dragged_pressure, dragged_audio] = record(true);
    CHECK(idle_pressure == Catch::Approx(0.55f));
    REQUIRE(dragged_pressure == Catch::Approx(0.75f));
    REQUIRE(all_finite(dragged_audio));
    REQUIRE(peak(dragged_audio) > 0.001);
    CHECK(estimate_f0(dragged_audio, 0.16, 0.45, 100.0, 160.0) ==
          Catch::Approx(130.8128).margin(3.0));
    CHECK(dragged_audio != idle_audio);
    const auto [reference_pressure, reference_audio] = record(false, dragged_pressure);
    CHECK(reference_pressure == dragged_pressure);
    CHECK(dragged_audio == reference_audio);
}

TEST_CASE("BowedString routes the visible Pro Studio button through hit testing",
          "[instrument][bowed-string][editor]") {
    pulp::examples::BowedStringInstrument instrument;
    pulp::state::StateStore store;
    instrument.set_state_store(&store);
    instrument.define_parameters(store);
    auto editor = instrument.create_view();
    REQUIRE(editor != nullptr);
    editor->set_bounds({0, 0, 1280, 800});
    editor->layout_children();

    auto* button = find_view(*editor, "imported-pro");
    REQUIRE(button != nullptr);
    // Center of the button in the imported 1280 x 800 frame.
    REQUIRE(editor->hit_test({1210.0f, 26.0f}) == button);
    const pulp::view::Point local{1210.0f - button->bounds().x, 26.0f - button->bounds().y};
    button->on_mouse_down(local);
    button->on_mouse_up(local);
    const auto& studio =
        dynamic_cast<const pulp::examples::physical_studio_ui::InstrumentEditor&>(*editor);
    CHECK(studio.ui_state().mode == "pro");
    CHECK(editor->hit_test({1210.0f, 26.0f}) == button);
}

TEST_CASE("BowedString input keyboard does not repaint the imported keys",
          "[instrument][bowed-string][editor]") {
    pulp::state::StateStore store;
    pulp::examples::BowedStringInstrument instrument;
    instrument.set_state_store(&store);
    instrument.define_parameters(store);
    auto editor = instrument.create_view();
    REQUIRE(editor != nullptr);
    editor->layout_children();
    auto* keyboard = find_view(*editor, "performance-keyboard");
    REQUIRE(keyboard != nullptr);
    REQUIRE(keyboard->visible());
    REQUIRE(editor->hit_test({170.0f, 690.0f}) == keyboard);
    REQUIRE(editor->hit_test({1240.0f, 760.0f}) == keyboard);
    CHECK(editor->hit_test({170.0f, 790.0f}) != keyboard);
    auto* midi_keyboard = dynamic_cast<pulp::view::MidiKeyboard*>(keyboard);
    REQUIRE(midi_keyboard != nullptr);
    CHECK(midi_keyboard->first_note() == 36);
    CHECK(midi_keyboard->last_note() == 84);

    auto render = [&] {
        return pulp::view::render_to_png(
            *editor, 1280, 800, 1.0f, pulp::view::ScreenshotBackend::skia);
    };
    const auto with_input = render();
    REQUIRE(with_input.size() > 1000);
    keyboard->set_visible(false);
    const auto without_input = render();
    CHECK(with_input == without_input);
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
    const auto source_knob = find_view(*editor, "imported-control:4")->bounds();

    editor->set_bounds({0, 0, 640, 400});
    editor->layout_children();
    const auto resized_keyboard = find_view(*editor, "performance-keyboard")->bounds();
    const auto resized_stage = find_view(*editor, "stage-gesture")->bounds();
    const auto resized_knob = find_view(*editor, "imported-control:4")->bounds();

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

TEST_CASE("Imported cello musical typing starts at the authored C3",
          "[instrument][bowed-string][editor][musical-typing]") {
    pulp::state::StateStore store;
    pulp::examples::BowedStringInstrument instrument;
    instrument.define_parameters(store);
    constexpr unsigned char imported_asset[] = {1};
    std::vector<int> notes;
    pulp::examples::physical_studio_ui::InstrumentEditor editor(
        store, "Cello", {}, imported_asset, sizeof(imported_asset),
        [&](int note, float) { notes.push_back(note); },
        [&](int note) { notes.push_back(-note); });
    pulp::view::View& root = editor;
    pulp::view::KeyEvent event;
    event.key = pulp::view::KeyCode::a;
    event.is_down = true;
    REQUIRE(root.on_key_event(event));
    event.is_down = false;
    REQUIRE(root.on_key_event(event));
    CHECK((notes == std::vector<int>{48, -48}));
    root.on_focus_changed(true);
    REQUIRE(root.has_focus());
    event.is_down = true;
    REQUIRE(root.on_key_event(event));
    root.on_focus_changed(false);
    CHECK_FALSE(root.has_focus());
    event.is_down = false;
    REQUIRE(root.on_key_event(event));
    CHECK((notes == std::vector<int>{48, -48, 48, -48}));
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
#endif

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
#ifndef PHYSMOD_VELLUM_SDK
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
#else
    const std::string encoded_initial(initial.begin(), initial.end());
    auto state = pulp::examples::physical_studio_ui::InstrumentUiState::deserialize(encoded_initial);
    REQUIRE(state.has_value());
    state->mode = "pro";
    state->selected_page = "motion";
    state->set_visible("vibrato", false);
    const auto encoded = state->serialize();
    REQUIRE(source->deserialize_plugin_state(std::vector<uint8_t>(encoded.begin(), encoded.end())));
#endif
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

TEST_CASE("Initial bow projection leaves string sustain and release intact",
          "[instrument][bowed-string][audio]") {
    for (const int rate : {48000, 96000}) {
        pulp::signal::physical::BowedString reference;
        pulp::signal::physical::BowedString projected;
        for (auto* voice : {&reference, &projected}) {
            voice->prepare(rate);
            voice->set_frequency(110.0);
        }
        reference.bow_on();
        projected.bow_on(0.050);
        double reference_energy = 0.0;
        double projected_energy = 0.0;
        double sustain_energy = 0.0;
        bool same_after_rise = true;
        for (int sample = 0; sample < rate / 4; ++sample) {
            if (sample == rate / 8) {
                reference.bow_off();
                projected.bow_off();
            }
            const double dry = reference.process();
            const double wet = projected.process();
            if (sample < rate / 40) {
                reference_energy += dry * dry;
                projected_energy += wet * wet;
            }
            if (sample > rate / 20 + 1) {
                same_after_rise &= dry == wet;
                if (sample < rate / 8) sustain_energy += dry * dry;
            }
        }
        REQUIRE(reference_energy > 0.0);
        REQUIRE(projected_energy < reference_energy * 0.25);
        REQUIRE(sustain_energy > 0.0);
        REQUIRE(same_after_rise);
    }
}

TEST_CASE("Low section cello retains body harmonics across bow contact changes",
          "[instrument][bowed-string][audio]") {
    using namespace pulp::examples;
    constexpr int rate = 48000;
    for (const int note : {36, 43}) {
        const float position = note == 36 ? 50.f : 40.f;
        const auto take = [&](int block) {
            BowedStringInstrument instrument(BowedStringProfile::cello_section);
            return render(instrument, {{0, note, 100}}, 1.5,
                          {{kBowPosition, position}, {kBowExpression, 70.07874f}}, rate, block);
        };
        const auto audio = take(512);
        REQUIRE(audio == take(128));
        // Integrate energy over several bins to include the section players'
        // pitch offsets and avoid testing a single phase-dependent FFT bin.
        const auto energy = [&](int harmonic) {
            const double f0 = 440.0 * std::exp2((note - 69.0) / 12.0);
            double power = 0;
            for (int offset = -6; offset <= 6; offset += 2) {
                const double step = 2 * std::numbers::pi * (harmonic * f0 + offset) / rate;
                double real = 0, imag = 0;
                for (int i = rate / 2; i < rate; ++i) {
                    real += audio[i] * std::cos(i * step);
                    imag += audio[i] * std::sin(i * step);
                }
                power += real * real + imag * imag;
            }
            return power;
        };
        const double body = energy(2) + energy(3);
        REQUIRE(body > 0);
        if (note == 36) CHECK(energy(4) > 0.03 * body);
        else CHECK(energy(8) < 0.10 * body);
    }
}

TEST_CASE("Cello Section uses its measured body defaults",
          "[instrument][bowed-string][parameters]") {
    using namespace pulp::examples;
    pulp::state::StateStore cello_store;
    BowedStringInstrument cello(BowedStringProfile::cello_section);
    cello.define_parameters(cello_store);
    CHECK(cello_store.get_value(kBowBodySize) == Catch::Approx(70.0f));
    CHECK(cello_store.get_value(kBowWood) == Catch::Approx(25.0f));
    CHECK(cello_store.get_value(kBowResonance) == Catch::Approx(75.0f));

    pulp::state::StateStore violin_store;
    BowedStringInstrument violin(BowedStringProfile::violin_section);
    violin.define_parameters(violin_store);
    CHECK(violin_store.get_value(kBowBodySize) == Catch::Approx(60.0f));
    CHECK(violin_store.get_value(kBowWood) == Catch::Approx(45.0f));
    CHECK(violin_store.get_value(kBowResonance) == Catch::Approx(55.0f));
}

TEST_CASE("Cello strokes vary within a phrase and repeat on a fresh render", "[instrument][bowed-string][audio]") {
    using namespace pulp::examples;
    BowedStringInstrument instrument(BowedStringProfile::cello_section);
    constexpr int rate = 48000;
    constexpr int spacing = rate * 3;
    auto release = pulp::midi::MidiEvent::note_off(0, 45, 0);
    release.sample_offset = rate;
    const auto phrase = [&](int block) {
        return render(instrument, {{0, 45, 100}, {spacing, 45, 100}}, 4.0,
                      {}, rate, block, {release});
    };
    const auto audio = phrase(128);
    REQUIRE(all_finite(audio));
    REQUIRE(audio == phrase(128));
    const auto larger = phrase(512);
    const auto mismatch = std::mismatch(audio.begin(), audio.end(), larger.begin(), larger.end());
    INFO("First block-size mismatch at " << std::distance(audio.begin(), mismatch.first));
    REQUIRE(mismatch.first == audio.end());
    double difference = 0;
    for (int i = rate / 4; i < rate; ++i)
        difference += std::pow(audio[i] - audio[spacing + i], 2);
    REQUIRE(std::sqrt(difference / (rate * 0.75)) > 0.0001);
}

TEST_CASE("Bowed playing styles change articulation", "[instrument][bowed-string][audio]") {
    using namespace pulp::examples;
    const auto take = [](BowPlayingStyle style) {
        BowedStringInstrument instrument;
        return render(instrument, {{0, 57, 100}}, 1.2,
                      {{kBowPlayingStyle, static_cast<float>(style)}});
    };
    const auto arco = take(BowPlayingStyle::arco);
    const auto pluck = take(BowPlayingStyle::pizzicato);
    const auto tremolo = take(BowPlayingStyle::tremolo);
    const auto harmonic = take(BowPlayingStyle::harmonics);
    for (const auto* sound : {&arco, &pluck, &tremolo, &harmonic}) {
        REQUIRE(all_finite(*sound));
        REQUIRE(peak(*sound) > 0.01);
    }
    CHECK(estimate_f0(arco, 0.2, 0.6, 180., 260.) == Catch::Approx(220.).margin(2.));
    CHECK(estimate_f0(harmonic, 0.2, 0.6, 380., 500.) == Catch::Approx(440.).margin(4.));
    REQUIRE(tremolo != arco);
    double pluck_tail = 0, arco_tail = 0, tremolo_delta = 0;
    for (size_t i = arco.size() / 2; i < arco.size(); ++i) {
        pluck_tail += pluck[i] * pluck[i];
        arco_tail += arco[i] * arco[i];
        tremolo_delta += std::pow(tremolo[i] - arco[i], 2);
    }
    CHECK(pluck_tail < arco_tail * 0.05);
    CHECK(tremolo_delta > arco_tail * 0.1);
}

TEST_CASE("Pro bow controls change solo and section excitation", "[instrument][bowed-string][audio]") {
    using namespace pulp::examples;
    struct Sweep { decltype(kBowSpeed) id; float low, high; };
    for (const auto profile : {BowedStringProfile::cello, BowedStringProfile::violin_section}) {
        for (const Sweep axis : {Sweep{kBowSpeed, 0.145f, 0.495f},
                                 Sweep{kBowGrip, 0.15f, 0.85f},
                                 Sweep{kBowAttack, 7.5f, 28.5f},
                                 Sweep{kBowWidth, 9.6f, 26.4f},
                                 Sweep{kBowChangeNoise, 15.0f, 85.0f}}) {
            const auto take = [&](float value) {
                BowedStringInstrument instrument(profile);
                return render(instrument, {{0, 64, 100}}, 0.5, {{axis.id, value}});
            };
            const auto low = take(axis.low);
            const auto high = take(axis.high);
            REQUIRE(all_finite(low));
            REQUIRE(all_finite(high));
            REQUIRE(peak(low) > 0.001);
            REQUIRE(peak(high) > 0.001);
            REQUIRE(low == take(axis.low));
            const auto difference = [&](size_t start, size_t end) {
                double delta = 0;
                for (size_t i = start; i < end; ++i) delta += std::pow(low[i] - high[i], 2);
                return std::sqrt(delta / (end - start));
            };
            if (axis.id == kBowChangeNoise) {
                // A contact transient should disappear once the bow settles.
                REQUIRE(difference(0, low.size() / 5) > 0.001);
                REQUIRE(difference(low.size() / 2, low.size()) < 0.00001);
            } else {
                REQUIRE(difference(0, low.size()) > 0.001);
            }
        }
    }
}

TEST_CASE("Body controls shape every bowed string profile", "[instrument][bowed-string][audio]") {
    using namespace pulp::examples;
    struct Register { BowedStringProfile profile; int note; };
    constexpr Register registers[] = {
        {BowedStringProfile::cello, 45}, {BowedStringProfile::cello_section, 45},
        {BowedStringProfile::violin, 69}, {BowedStringProfile::violin_section, 69},
        {BowedStringProfile::viola, 57}, {BowedStringProfile::viola_section, 57},
        {BowedStringProfile::double_bass, 38}, {BowedStringProfile::double_bass_section, 38},
    };
    for (const auto [profile, note] : registers) {
        INFO(bowed_string_voicing(profile).name);
        BowedStringInstrument baseline_instrument(profile);
        const auto baseline = render(baseline_instrument, {{0, note, 100}}, 0.65);
        for (const auto id : {kBowBodySize, kBowWood, kBowResonance, kBowWolf}) {
            CAPTURE(static_cast<int>(id));
            BowedStringInstrument changed_instrument(profile);
            const auto changed = render(changed_instrument, {{0, note, 100}}, 0.65, {{id, 85}});
            REQUIRE(all_finite(changed));
            REQUIRE(peak(changed) > 0.001);
            REQUIRE(peak(changed) <= 1.0);
            double energy = 0;
            double delta = 0;
            for (std::size_t i = baseline.size() / 3; i < baseline.size(); ++i) {
                energy += std::pow(baseline[i], 2);
                delta += std::pow(changed[i] - baseline[i], 2);
            }
            REQUIRE(energy > 0.001);
            CHECK(std::sqrt(delta / energy) > 0.001);
        }
    }
}

TEST_CASE("Bowed string voicings render distinct finite signals", "[instrument][bowed-string][audio]") {
    using pulp::examples::BowedStringInstrument;
    using pulp::examples::BowedStringProfile;
    BowedStringInstrument cello;
    const auto baseline = render(cello, {{0, 57, 100}}, 0.65);
    for (const auto profile : {BowedStringProfile::violin, BowedStringProfile::viola,
                               BowedStringProfile::double_bass, BowedStringProfile::cello_section,
                               BowedStringProfile::violin_section, BowedStringProfile::viola_section,
                               BowedStringProfile::double_bass_section}) {
        BowedStringInstrument instrument(profile);
        INFO(instrument.descriptor().name);
        REQUIRE(instrument.descriptor().bundle_id != cello.descriptor().bundle_id);
        const auto signal = render(instrument, {{0, 57, 100}}, 0.65);
        REQUIRE(all_finite(signal));
        REQUIRE(peak(signal) > 0.001);
        CHECK(peak(signal) <= 1.0);
        CHECK(signal != baseline);
        const double f0 = estimate_f0(signal, 0.2, 0.5, 185.0, 255.0);
        CHECK(std::abs(cents(f0, 220.0)) < 60.0);
    }
}

TEST_CASE("BowedString portamento changes overlapping notes only",
          "[instrument][bowed-string][audio]") {
    const int onset = static_cast<int>(0.15 * kFs);
    const auto phrase = [&](float milliseconds) {
        auto instrument = create_bowed_string();
        return render(*instrument, {{0, 48, 110}, {onset, 60, 110}}, 0.6,
                      {{pulp::examples::kBowPortamento, milliseconds}});
    };
    const auto direct = phrase(0.0f);
    const auto glide = phrase(160.0f);
    REQUIRE(direct.size() == glide.size());
    REQUIRE(direct.size() > static_cast<std::size_t>(onset));
    REQUIRE(all_finite(glide));
    REQUIRE(peak(glide) > 0.001);
    CHECK(std::equal(direct.begin(), direct.begin() + onset, glide.begin()));
    CHECK_FALSE(std::equal(direct.begin() + onset, direct.end(), glide.begin() + onset));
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

#ifndef PHYSMOD_VELLUM_SDK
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
#endif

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

TEST_CASE("ModalInstrument couples bar modes to the strike and pickup", "[instrument][modal]") {
    using namespace pulp::examples;
    const auto spec = default_marimba_spec();
    const auto center = pulp::signal::resolve_modes(spec, 0.5f, 0.05f);
    const auto end = pulp::signal::resolve_modes(spec, 0.05f, 0.05f);
    CHECK(std::fabs(center[1].gain) < 1e-6f);
    CHECK(end[1].gain > 0.02f);

    const auto render_strike = [](float strike, float pickup) {
        auto instrument = create_modal_instrument();
        return render(*instrument, {{0, 57, 110}}, 0.5,
                      {{kModalStrikePosition, strike}, {kModalPickupPosition, pickup}});
    };
    const auto centered = render_strike(0.5f, 0.05f);
    const auto off_center = render_strike(0.05f, 0.05f);
    const auto centered_pickup = render_strike(0.05f, 0.5f);
    REQUIRE(all_finite(centered));
    REQUIRE(all_finite(off_center));
    REQUIRE(all_finite(centered_pickup));
    CHECK(peak(centered) > 0.001);
    CHECK(peak(off_center) > 0.001);
    CHECK(peak(centered_pickup) > 0.001);
    CHECK_FALSE(bool(centered == off_center));
    CHECK_FALSE(bool(centered_pickup == off_center));
}

TEST_CASE("Modal stage strikes carry position without changing MIDI automation",
          "[instrument][modal]") {
    using namespace pulp::examples;
    ModalInstrument stage;
    REQUIRE(stage.strike_editor_bar(57, 0.05f));
    REQUIRE(stage.strike_editor_bar(62, 0.5f));
    const auto mix = render(stage, {{0, 67, 90}}, 0.3,
                            {{kModalStrikePosition, 0.8f}, {kModalPickupPosition, 0.05f}});
    const auto midi_strike = [](int note, int velocity, float position) {
        ModalInstrument midi;
        return render(midi, {{0, note, velocity}}, 0.3,
                      {{kModalStrikePosition, position}, {kModalPickupPosition, 0.05f}});
    };
    const auto bar_end = midi_strike(57, 100, 0.05f);
    const auto bar_center = midi_strike(62, 100, 0.5f);
    const auto host_note = midi_strike(67, 90, 0.8f);
    REQUIRE(peak(mix) > 0.01f);
    float max_error = 0.0f;
    for (std::size_t i = 0; i < mix.size(); ++i)
        max_error = std::max(max_error, std::fabs(mix[i] - bar_end[i] - bar_center[i] - host_note[i]));
    CHECK(max_error < 1e-6f);
}

TEST_CASE("Modal stage roll timing is sample accurate across audio blocks", "[instrument][modal]") {
    using namespace pulp::examples;
    ModalInstrument held;
    REQUIRE(held.strike_editor_bar(57, 0.05f, true));
    const auto rolled = render(held, {}, 0.21,
        {{kModalRollSpeed, 0.5f}, {kModalPickupPosition, 0.05f}});

    ModalInstrument midi;
    const auto reference = render(midi, {{0, 57, 100}, {4000, 57, 28}, {8000, 57, 28}}, 0.21,
        {{kModalStrikePosition, 0.05f}, {kModalPickupPosition, 0.05f}});
    REQUIRE(peak(rolled) > 0.01f);
    REQUIRE(rolled.size() == reference.size());
    float error = 0;
    for (std::size_t i = 0; i < rolled.size(); ++i)
        error = std::max(error, std::fabs(rolled[i] - reference[i]));
    CHECK(error < 1e-6f);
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

TEST_CASE("PreparedPiano preparation edits apply only to the selected note",
          "[instrument][prepared-piano]") {
    using namespace pulp::examples;
    constexpr float start = 0.30f;
    constexpr float moved = 0.443f;
    const auto strike = [](PreparedPiano& piano, int note, PrepType type, float position) {
        return render(piano, {{0, note, 100}}, 0.4,
                      {{kPrepType, static_cast<float>(type)}, {kPrepPosition, position},
                       {kPrepStrength, 64.0f}});
    };
    const auto reference = [&](int note, PrepType type, float position) {
        PreparedPiano piano;
        return strike(piano, note, type, position);
    };
    PreparedPiano piano;
    REQUIRE(piano.set_note_preparation(38, PrepType::Mass, start));
    const auto before = strike(piano, 38, PrepType::Mute, 0.7f);
    REQUIRE(bool(before == reference(38, PrepType::Mass, start)));
    REQUIRE(piano.set_note_preparation(38, PrepType::Mass, moved));
    const auto after = strike(piano, 38, PrepType::Mute, 0.7f);
    REQUIRE(bool(after == reference(38, PrepType::Mass, moved)));
    REQUIRE(all_finite(before));
    REQUIRE(all_finite(after));
    REQUIRE(peak(before) > 0.01);
    REQUIRE(peak(after) > 0.01);
    REQUIRE_FALSE(bool(after == before));

    const auto adjacent = strike(piano, 39, PrepType::Mute, 0.7f);
    REQUIRE(peak(adjacent) > 0.01);
    REQUIRE(bool(adjacent == reference(39, PrepType::Mute, 0.7f)));

    REQUIRE_FALSE(piano.set_note_preparation(128, PrepType::Buzz, start));
    REQUIRE_FALSE(piano.set_note_preparation(38, PrepType::Buzz,
                                             std::numeric_limits<float>::quiet_NaN()));
    REQUIRE(bool(after == strike(piano, 38, PrepType::Mute, 0.7f)));
    piano.clear_note_preparation(38);
    REQUIRE(bool(strike(piano, 38, PrepType::Mute, 0.7f) ==
                 reference(38, PrepType::Mute, 0.7f)));
}

TEST_CASE("PreparedPiano CC64 damps a released key only after pedal lift",
          "[instrument][prepared-piano]") {
    using pulp::examples::PreparedPiano;
    using pulp::midi::MidiEvent;
    const auto strike = [](bool pedal) {
        PreparedPiano piano;
        auto start = MidiEvent::cc(0, 64, pedal ? 127 : 0);
        auto release = MidiEvent::note_off(0, 48);
        release.sample_offset = static_cast<int>(0.06 * kFs);
        auto lift = MidiEvent::cc(0, 64, 0);
        lift.sample_offset = static_cast<int>(0.45 * kFs);
        return render(piano, {{0, 48, 100}}, 0.85, {}, kFs, kBlock, {start, release, lift});
    };
    const auto held = strike(true);
    const auto released = strike(false);
    REQUIRE(all_finite(held));
    REQUIRE(all_finite(released));
    REQUIRE(rms(held, 0.27, 0.41) > 0.001);
    REQUIRE(rms(released, 0.27, 0.41) < 1e-6);
    REQUIRE(rms(held, 0.68, 0.82) < 1e-6);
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

TEST_CASE("Gong preparation clears a ringing plate even at unchanged capacity", "[instrument][gong]") {
    pulp::examples::GongPlate plate;
    const std::array<pulp::signal::ModalMode, 1> modes{{{440.f, 2.f, 1.f}}};
    const auto prepare = [&] {
        plate.prepare(48000, 1, 1, 16);
        plate.set_modes(modes);
    };
    prepare();
    std::array<float, 16> input{}, output{};
    input[0] = 1.f;
    plate.render(input.data(), output.data(), 16);
    REQUIRE(plate.total_energy() > 0);
    prepare();
    REQUIRE(plate.total_energy() == 0);
}
