#pragma once

#include <pulp/state/store.hpp>
#include <pulp/view/parameter_binding.hpp>
#include <pulp/view/widgets.hpp>
#include <pulp/view/buttons.hpp>
#include <pulp/view/midi_keyboard.hpp>
#include <pulp/view/musical_typing.hpp>
#include <cmath>
#include <cstdio>
#include <initializer_list>
#include <iterator>
#include <memory>
#include <string>
#include <string_view>
#include <utility>
#include <vector>
#include <functional>
#include <algorithm>
#include <optional>

namespace pulp::examples::physical_studio_ui {

using Control = std::pair<state::ParamID, std::string_view>;

/// UI-only state that is stable across editor instances and independent from
/// the audio parameter store. Hosts can persist this blob alongside the
/// processor state so each instrument remembers its own presentation choices.
/// The representation is deliberately tiny and deterministic for automation
/// and preset round-trips.
struct InstrumentUiState {
    std::string instrument_id;
    std::string mode = "easy";
    std::string selected_page = "performance";
    std::vector<std::pair<std::string, bool>> visible_controls;

    bool is_visible(std::string_view id) const {
        const auto it = std::find_if(visible_controls.begin(), visible_controls.end(),
            [id](const auto& entry) { return entry.first == id; });
        return it == visible_controls.end() || it->second;
    }

    void set_visible(std::string_view id, bool visible) {
        const auto it = std::find_if(visible_controls.begin(), visible_controls.end(),
            [id](const auto& entry) { return entry.first == id; });
        if (it != visible_controls.end()) {
            it->second = visible;
            return;
        }
        visible_controls.emplace_back(std::string(id), visible);
    }

    std::string serialize() const {
        std::string out = "pulp-ui-v1|" + instrument_id + "|" + mode + "|" + selected_page + "|";
        for (std::size_t i = 0; i < visible_controls.size(); ++i) {
            if (i) out.push_back(',');
            out += visible_controls[i].first;
            out.push_back('=');
            out.push_back(visible_controls[i].second ? '1' : '0');
        }
        return out;
    }

    static std::optional<InstrumentUiState> deserialize(std::string_view blob) {
        constexpr std::string_view prefix = "pulp-ui-v1|";
        if (!blob.starts_with(prefix)) return std::nullopt;
        std::vector<std::string_view> fields;
        std::size_t begin = prefix.size();
        while (fields.size() < 4) {
            const auto end = blob.find('|', begin);
            if (end == std::string_view::npos) {
                fields.emplace_back(blob.substr(begin));
                break;
            }
            fields.emplace_back(blob.substr(begin, end - begin));
            begin = end + 1;
        }
        if (fields.size() != 4) return std::nullopt;
        InstrumentUiState state;
        state.instrument_id = std::string(fields[0]);
        state.mode = std::string(fields[1]);
        state.selected_page = std::string(fields[2]);
        auto controls = fields[3];
        while (!controls.empty()) {
            const auto comma = controls.find(',');
            const auto token = controls.substr(0, comma);
            const auto equals = token.find('=');
            if (equals == std::string_view::npos || equals == 0 || equals + 2 != token.size())
                return std::nullopt;
            state.set_visible(token.substr(0, equals), token[equals + 1] == '1');
            if (token[equals + 1] != '0' && token[equals + 1] != '1') return std::nullopt;
            if (comma == std::string_view::npos) break;
            controls.remove_prefix(comma + 1);
        }
        return state;
    }
};

class StageGestureView final : public view::View {
public:
    StageGestureView(state::StateStore& store, state::ParamID position,
                     state::ParamID force, std::function<void(int, float)> note_on,
                     std::function<void(int)> note_off)
        : store_(store), position_(position), force_(force),
          note_on_(std::move(note_on)), note_off_(std::move(note_off)) {
        // Automation and MIDI can change the gesture parameters without a
        // pointer event.  Keep this small native overlay on the frame pump so
        // the authored bow/vibration indicator remains in sync with DSP state.
        set_continuous_repaint(true);
    }

    bool wants_mouse_input() const override { return true; }

    void set_note_active(bool active) {
        note_active_ = active;
        request_repaint();
    }

    void advance_animations(float dt) override {
        phase_ += std::max(0.0f, dt) * 18.0f;
        if (phase_ > 6.2831853f) phase_ -= 6.2831853f;
        if (note_active_) request_repaint();
    }

    void paint(canvas::Canvas& canvas) override {
        const auto bounds = local_bounds();
        const float force = store_.get_normalized(force_);
        // The imported board already paints the authored bow. The native
        // stage owns the gesture and only adds motion feedback while a note
        // is active, avoiding a second cursor over the captured design.
        if (note_active_) {
            const float amplitude = 1.5f + 4.0f * force;
            canvas.set_line_width(1.5f);
            canvas.set_stroke_color(canvas::Color::rgba8(0xF0, 0xB4, 0x7A));
            for (int string_index = 0; string_index < 4; ++string_index) {
                const float y = bounds.height * (0.40f + string_index * 0.055f);
                std::vector<canvas::Canvas::Point2D> points;
                points.reserve(25);
                canvas.begin_path();
                for (int sample = 0; sample <= 24; ++sample) {
                    const float t = static_cast<float>(sample) / 24.0f;
                    const float xx = bounds.width * (0.12f + 0.72f * t);
                    const float yy = y + std::sin(phase_ + t * 12.0f + string_index) * amplitude;
                    points.push_back({xx, yy});
                }
                canvas.stroke_path(points.data(), points.size());
            }
        }
    }

    void on_mouse_event(const view::MouseEvent& event) override {
        if (event.phase == view::MousePhase::release ||
            (event.phase == view::MousePhase::automatic && !event.is_down)) {
            const auto note = std::exchange(gesture_note_, std::nullopt);
            if (note && note_off_) note_off_(*note);
            return;
        }
        const auto bounds = local_bounds();
        const float x = event.position.x / std::max(bounds.width, 1.0f);
        const float y = event.position.y / std::max(bounds.height, 1.0f);
        const bool press = event.phase == view::MousePhase::press ||
                           (event.phase == view::MousePhase::automatic && event.is_down &&
                            !gesture_note_);
        if (press && !gesture_note_) {
            // Coordinates are relative to the imported cello stage bounds.
            // The bow region covers the string ends immediately before the bridge.
            if (x < 0.65f || x > 0.80f || y < 0.36f || y > 0.53f) return;
            constexpr int strings[] = {57, 50, 43, 36};
            const int string_index = std::clamp(
                static_cast<int>(std::lround((y - 0.39f) / 0.036f)), 0, 3);
            gesture_note_ = strings[string_index];
            if (note_on_) note_on_(*gesture_note_, 0.8f);
        }
        if (!gesture_note_) return;
        store_.set_normalized(position_, std::clamp(x, 0.0f, 1.0f));
        store_.set_normalized(force_, std::clamp(1.0f - y, 0.0f, 1.0f));
        // The stage is a native view layered over the imported capture.  A
        // parameter write alone does not guarantee that a host schedules a
        // repaint, especially while the editor is driven by automation.  Ask
        // the attached host for a bounded redraw so the bow indicator follows
        // both pointer gestures and parameter changes immediately.
        request_repaint();
    }

private:
    state::StateStore& store_;
    state::ParamID position_;
    state::ParamID force_;
    std::function<void(int, float)> note_on_;
    std::function<void(int)> note_off_;
    std::optional<int> gesture_note_;
    bool note_active_ = false;
    float phase_ = 0.0f;
};

// The authored capture supplies the key art until the imported keyboard
// has a native paint binding. Suppress drawing at the widget, so pointer
// routing doesn't depend on whole-view opacity.
class ImportedKeyboard final : public view::MidiKeyboard {
public:
    void paint(canvas::Canvas&) override {}
};

class ImportedKnob final : public view::Knob {
public:
    ImportedKnob() {
        set_overflow(view::View::Overflow::visible);
        // The Claude control uses 200 logical pixels for the full value range.
        slider().set_drag_sensitivity(200);
    }

    // The captured knob already carries its pointer and arc.
    void paint(canvas::Canvas&) override {}
};

class EmbeddedImageView final : public view::View {
public:
    EmbeddedImageView(const unsigned char* data, std::size_t size)
        : data_(data), size_(size) {}

    void paint(canvas::Canvas& canvas) override {
        const auto bounds = local_bounds();
        if (data_) {
            // Captured design images use a top-left origin. The native macOS
            // canvas uses a bottom-left image origin, so keep this transform
            // local to the imported surface.
            canvas.save();
            canvas.translate(0.0f, bounds.height);
            canvas.scale(1.0f, -1.0f);
            const bool drawn = canvas.draw_image_from_data(
                data_, size_, 0.0f, 0.0f,
                bounds.width, bounds.height);
            canvas.restore();
            if (drawn) return;
        }
        canvas.set_fill_color(canvas::Color::rgba8(40, 40, 50));
        canvas.fill_rect(0.0f, 0.0f, bounds.width, bounds.height);
    }

private:
    const unsigned char* data_ = nullptr;
    std::size_t size_ = 0;
};

class InstrumentEditor final : public view::View {
public:
    InstrumentEditor(state::StateStore& store, std::string title,
                     std::initializer_list<Control> controls,
                     const unsigned char* imported_asset_data = nullptr,
                     std::size_t imported_asset_size = 0,
                     std::function<void(int, float)> on_note_on = {},
                     std::function<void(int)> on_note_off = {},
                     std::string instrument_id = {},
                     InstrumentUiState initial_ui_state = {},
                     std::function<void(const InstrumentUiState&)> on_ui_state_changed = {})
        : store_(store) {
        set_focusable(true);
        typing_.on_note_on = [this](int note, float velocity) {
            if (on_note_on_) on_note_on_(note, velocity);
        };
        typing_.on_note_off = [this](int note) {
            if (on_note_off_) on_note_off_(note);
        };
        on_note_on_ = [this, callback = std::move(on_note_on)](int note, float velocity) {
            if (imported_stage_) imported_stage_->set_note_active(true);
            if (callback) callback(note, velocity);
        };
        on_note_off_ = [this, callback = std::move(on_note_off)](int note) {
            if (imported_stage_) imported_stage_->set_note_active(false);
            if (callback) callback(note);
        };
        ui_state_.instrument_id = instrument_id.empty() ? title : std::move(instrument_id);
        if (!initial_ui_state.instrument_id.empty() &&
            initial_ui_state.instrument_id == ui_state_.instrument_id)
            ui_state_ = std::move(initial_ui_state);
        on_ui_state_changed_ = std::move(on_ui_state_changed);
        const bool has_imported_surface = imported_asset_data != nullptr &&
                                           imported_asset_size != 0;
        set_bounds(has_imported_surface ? view::Rect{0, 0, 1280, 800}
                                       : view::Rect{0, 0, 960, 420});
        set_theme(view::Theme::dark());
        set_background_color(canvas::Color::rgba8(0x13, 0x17, 0x22));
        flex().direction = view::FlexDirection::column;
        flex().padding = has_imported_surface ? 0.0f : 28.0f;
        flex().gap = has_imported_surface ? 0.0f : 18.0f;

        if (has_imported_surface) {
            // The authored cello keyboard starts at C2, with A playing C3.
            typing_.set_base_note(48);
            auto surface = std::make_unique<EmbeddedImageView>(
                imported_asset_data, imported_asset_size);
            surface->set_id("imported-surface");
            // The bitmap is a visual layer only. Native controls below it own
            // pointer, keyboard, and automation interaction.
            surface->set_hit_testable(false);
            surface->set_pointer_events(view::View::PointerEvents::none);
            // The imported frame is a positioned canvas. Giving it an authored
            // size up front prevents the standalone host's first Yoga pass
            // from collapsing a flex-only child before the native viewport is
            // published.
            surface->set_position(view::View::Position::absolute);
            surface->set_left(0.0f);
            surface->set_top(0.0f);
            surface->flex().preferred_width = 1280.0f;
            surface->flex().preferred_height = 800.0f;
            surface->set_bounds({0.0f, 0.0f, 1280.0f, 800.0f});
            imported_surface_ = surface.get();
            add_child(std::move(surface));
            // These hit targets keep the authored header controls interactive
            // while the captured artwork remains the visual source of truth.
            add_imported_hit_target("imported-preset-prev", 485.0f, 42.0f,
                                    [this] { notify_ui_state_changed(); });
            add_imported_hit_target("imported-preset-next", 753.0f, 42.0f,
                                    [this] { notify_ui_state_changed(); });
            add_imported_hit_target("imported-easy", 1102.0f, 78.0f,
                                    [this] { set_mode("easy"); });
            add_imported_hit_target("imported-pro", 1181.0f, 79.0f,
                                    [this] { set_mode("pro"); });
            // The faithful capture supplies the complete visual composition,
            // while these transparent native knobs provide the real parameter
            // interaction at the coordinates authored by the design. Keeping
            // the hit targets separate lets the renderer replace the capture
            // with vector layers later without changing DSP bindings.
            // This legacy cello surface has two authored Easy controls
            // backed by the current processor. Keep the remaining positions
            // unbound until their corresponding engine parameters exist.
            if (controls.size() > 5) {
                for (const auto index : {4, 5}) {
                    const auto& [id, label] = controls.begin()[index];
                    auto knob = std::make_unique<ImportedKnob>();
                    knob->set_id("imported-control:" + std::to_string(id));
                    knob->set_label(std::string(label));
                    knob->set_position(view::View::Position::absolute);
                    bindings_.push_back(view::bind_parameter(*knob, store_, id));
                    auto* control_view = knob.get();
                    imported_knobs_.push_back(control_view);
                    add_child(std::move(knob));
                    control_views_.emplace_back(std::string(label), control_view);
                }
            }
            auto keyboard = std::make_unique<ImportedKeyboard>();
            keyboard->set_id("performance-keyboard");
            keyboard->set_range(36, 84);
            keyboard->set_position(view::View::Position::absolute);

            keyboard->on_note_on = on_note_on_;
            keyboard->on_note_off = on_note_off_;
            auto* keyboard_view = keyboard.get();
            imported_keyboard_ = keyboard_view;
            add_child(std::move(keyboard));
            control_views_.emplace_back("keyboard", keyboard_view);
            auto stage = std::make_unique<StageGestureView>(
                store_, controls.size() > 5 ? controls.begin()[5].first : 0,
                controls.size() > 4 ? controls.begin()[4].first : 0,
                on_note_on_, on_note_off_);
            stage->set_id("stage-gesture");
            stage->set_position(view::View::Position::absolute);
            stage->set_left(180.0f);
            stage->set_top(120.0f);
            stage->set_bounds({0, 0, 900.0f, 460.0f});
            stage->set_opacity(0.9f);
            auto* stage_view = stage.get();
            imported_stage_ = stage_view;
            add_child(std::move(stage));
            control_views_.emplace_back("stage", stage_view);
            apply_visibility_state();
            layout_imported_surface();
            return;
        }

        add_imported_tab("Easy", 28.0f, [this] { set_mode("easy"); });
        add_imported_tab("Pro Studio", 116.0f, [this] { set_mode("pro"); });
        add_imported_tab("Performance", 248.0f,
                         [this] { set_selected_page("performance"); });
        add_imported_tab("Motion", 376.0f,
                         [this] { set_selected_page("motion"); });

        auto heading = std::make_unique<view::Label>(std::move(title));
        heading->set_font_size(26.0f);
        heading->set_font_weight(700);
        heading->flex().preferred_height = 34.0f;
        add_child(std::move(heading));

        auto subtitle = std::make_unique<view::Label>(
            "Physical Studio  •  MIDI instrument  •  native Skia editor");
        subtitle->set_font_size(13.0f);
        subtitle->flex().preferred_height = 22.0f;
        add_child(std::move(subtitle));

        auto surface = std::make_unique<view::View>();
        surface->set_id("physical-studio-controls");
        surface->flex().direction = view::FlexDirection::row;
        surface->flex().align_items = view::FlexAlign::center;
        surface->flex().justify_content = view::FlexJustify::space_between;
        surface->flex().gap = 18.0f;
        surface->flex().flex_grow = 1.0f;

        for (const auto& [id, label] : controls) add_knob(*surface, id, label);
        add_child(std::move(surface));
    }

    bool on_key_event(const view::KeyEvent& event) override {
        return typing_.handle_key(event);
    }

    void on_focus_changed(bool gained) override {
        view::View::on_focus_changed(gained);
        if (!gained) typing_.all_notes_off();
    }

    const InstrumentUiState& ui_state() const { return ui_state_; }
    bool is_control_visible(std::string_view id) const {
        for (const auto& [name, control] : control_views_)
            if (name == id) return control->visible();
        return false;
    }
    void set_mode(std::string mode) {
        ui_state_.mode = std::move(mode);
        notify_ui_state_changed();
    }
    void set_selected_page(std::string page) {
        ui_state_.selected_page = std::move(page);
        apply_page_state();
        notify_ui_state_changed();
    }
    void set_control_visible(std::string_view id, bool visible) {
        ui_state_.set_visible(id, visible);
        for (const auto& [name, control] : control_views_)
            if (name == id) control->set_visible(visible);
        notify_ui_state_changed();
    }
    void restore_ui_state(const InstrumentUiState& state) {
        if (state.instrument_id != ui_state_.instrument_id) return;
        ui_state_ = state;
        apply_visibility_state();
        notify_ui_state_changed();
    }

private:
    void on_resized() override {
        if (imported_surface_) {
            // Yoga may temporarily restore the authored preferred size while
            // laying out an absolute captured surface. Keep the host viewport
            // from the resize callback so overlays use the actual window size.
            imported_viewport_width_ = local_bounds().width;
            imported_viewport_height_ = local_bounds().height;
            layout_imported_surface();
        }
    }

    void layout_children() override {
        view::View::layout_children();
        if (imported_surface_) layout_imported_surface();
    }

    // All interactive bounds use the same authored 1280x800 coordinate system
    // as the imported design. Paint, hit testing, automation and resize now
    // share this mapping, so the keyboard, stage and knobs cannot drift apart.
    void layout_imported_surface() {
        if (!imported_surface_) return;
        auto area = local_bounds();
        if (imported_viewport_width_ > 0.0f && imported_viewport_height_ > 0.0f) {
            area.width = imported_viewport_width_;
            area.height = imported_viewport_height_;
        }
        // Some standalone hosts attach the editor before publishing the first
        // viewport size. Keep the authored frame visible for that first paint,
        // then replace it with the host's dimensions on the next layout pass.
        if (area.width <= 0.0f || area.height <= 0.0f)
            area = {0.0f, 0.0f, 1280.0f, 800.0f};
        constexpr float design_w = 1280.0f;
        constexpr float design_h = 800.0f;
        const float scale = std::max(0.01f, std::min(area.width / design_w, area.height / design_h));
        const float ox = (area.width - design_w * scale) * 0.5f;
        const float oy = (area.height - design_h * scale) * 0.5f;
        imported_surface_->set_left(ox);
        imported_surface_->set_top(oy);
        imported_surface_->flex().preferred_width = design_w * scale;
        imported_surface_->flex().preferred_height = design_h * scale;
        imported_surface_->set_position(view::View::Position::absolute);
        imported_surface_->set_bounds({ox, oy, design_w * scale, design_h * scale});
        const float knob_left[] = {59.0f, 159.0f};
        const float knob_size = 60.0f * scale;
        for (std::size_t i = 0; i < imported_knobs_.size() && i < std::size(knob_left); ++i)
            imported_knobs_[i]->set_bounds({ox + knob_left[i] * scale, oy + 539.0f * scale,
                                            knob_size, knob_size});
        if (imported_keyboard_)
            imported_keyboard_->set_bounds({ox + 149.0f * scale, oy + 674.0f * scale, 1110.0f * scale, 99.0f * scale});
        if (imported_stage_)
            imported_stage_->set_bounds({ox + 180.0f * scale, oy + 120.0f * scale, 900.0f * scale, 460.0f * scale});
    }

    std::string format_value(state::ParamID id, float normalized) const {
        const auto* info = store_.info(id);
        if (!info) return {};
        const float value = info->range.denormalize(normalized);
        if (info->to_string) return info->to_string(value);
        char number[32];
        std::snprintf(number, sizeof(number), std::abs(value) >= 10.0f ? "%.1f" : "%.2f", value);
        return std::string(number) + (info->unit.empty() ? "" : " " + info->unit);
    }

    void add_knob(view::View& parent, state::ParamID id, std::string_view label) {
        auto knob = std::make_unique<view::Knob>();
        knob->set_id("control:" + std::to_string(id));
        knob->set_label(std::string(label));
        knob->set_format([this, id](float normalized) { return format_value(id, normalized); });
        knob->flex().preferred_width = 120.0f;
        knob->flex().preferred_height = 120.0f;
        knob->flex().flex_grow = 1.0f;
        bindings_.push_back(view::bind_parameter(*knob, store_, id));
        auto* control_view = knob.get();
        parent.add_child(std::move(knob));
        control_views_.emplace_back(std::string(label), control_view);
    }

    void apply_visibility_state() {
        for (const auto& [name, control] : control_views_)
            control->set_visible(ui_state_.is_visible(name));
        apply_page_state();
    }

    void apply_page_state() {
        for (const auto& [name, control] : control_views_) {
            if (name == "keyboard")
                control->set_visible(ui_state_.selected_page == "performance");
            if (name == "stage")
                control->set_visible(ui_state_.selected_page != "settings");
        }
    }

    void add_imported_tab(std::string label, float left, std::function<void()> action) {
        auto button = std::make_unique<view::TextButton>(std::move(label));
        button->set_style(view::TextButton::Style::ghost);
        button->set_position(view::View::Position::absolute);
        button->set_left(left);
        button->set_top(22.0f);
        button->set_bounds({0, 0, 116.0f, 34.0f});
        button->on_click = std::move(action);
        add_child(std::move(button));
    }

    void add_imported_hit_target(std::string id, float left, float width,
                                 std::function<void()> action) {
        auto button = std::make_unique<view::TextButton>("");
        button->set_id(std::move(id));
        button->set_style(view::TextButton::Style::ghost);
        button->set_opacity(0.0f);
        button->set_position(view::View::Position::absolute);
        button->set_left(left);
        button->set_top(20.0f);
        button->set_bounds({0, 0, width, 38.0f});
        button->on_click = std::move(action);
        add_child(std::move(button));
    }

    void notify_ui_state_changed() {
        if (on_ui_state_changed_) on_ui_state_changed_(ui_state_);
    }

    EmbeddedImageView* imported_surface_ = nullptr;
    std::vector<ImportedKnob*> imported_knobs_;
    view::MidiKeyboard* imported_keyboard_ = nullptr;
    StageGestureView* imported_stage_ = nullptr;
    view::MusicalTypingController typing_;
    std::function<void(int, float)> on_note_on_;
    std::function<void(int)> on_note_off_;

    state::StateStore& store_;
    std::vector<view::ParameterBinding> bindings_;
    InstrumentUiState ui_state_;
    std::function<void(const InstrumentUiState&)> on_ui_state_changed_;
    std::vector<std::pair<std::string, view::View*>> control_views_;
    float imported_viewport_width_ = 0.0f;
    float imported_viewport_height_ = 0.0f;
};

}  // namespace pulp::examples::physical_studio_ui
