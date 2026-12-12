#pragma once

#include <pulp/state/store.hpp>
#include <pulp/view/parameter_binding.hpp>
#include <pulp/view/widgets.hpp>

#include <cmath>
#include <cstdio>
#include <initializer_list>
#include <memory>
#include <string>
#include <string_view>
#include <utility>
#include <vector>

namespace pulp::examples::physical_studio_ui {

using Control = std::pair<state::ParamID, std::string_view>;

class InstrumentEditor final : public view::View {
public:
    InstrumentEditor(state::StateStore& store, std::string title,
                     std::initializer_list<Control> controls)
        : store_(store) {
        set_bounds({0, 0, 960, 420});
        set_theme(view::Theme::dark());
        set_background_color(canvas::Color::rgba8(0x13, 0x17, 0x22));
        flex().direction = view::FlexDirection::column;
        flex().padding = 28.0f;
        flex().gap = 18.0f;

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

private:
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
        parent.add_child(std::move(knob));
    }

    state::StateStore& store_;
    std::vector<view::ParameterBinding> bindings_;
};

}  // namespace pulp::examples::physical_studio_ui
