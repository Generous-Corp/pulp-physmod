#pragma once

#import <Cocoa/Cocoa.h>

#include <algorithm>
#include <cstdint>
#include <vector>

#include <pulp/format/editor_host.hpp>
#include "instrument_editor_factories.hpp"

namespace pulp::examples {

inline constexpr std::uint32_t studio_width = 1280;
inline constexpr std::uint32_t studio_height = 800;

class FixedDesignEditor : public format::Editor {
public:
    format::EditorSize size() const final { return size_; }

    format::ViewSize size_hints() const final {
        return {.preferred_width = studio_width, .preferred_height = studio_height,
                .min_width = studio_width / 2, .min_height = studio_height / 2,
                .max_width = studio_width, .max_height = studio_height,
                .aspect_ratio = static_cast<double>(studio_width) / studio_height,
                .design_width = studio_width, .design_height = studio_height,
                .viewport_policy = format::ViewportPolicy::FixedDesign};
    }

    bool set_size(const format::EditorSize& size) final {
        const auto hints = size_hints();
        if (size.width < hints.min_width || size.width > hints.max_width ||
            size.height < hints.min_height || size.height > hints.max_height) return false;
        const bool changed = size.width != size_.width || size.height != size_.height;
        size_ = size;
        if (changed) layout_canvas();
        return true;
    }

protected:
    // Keep the descriptor and the saved-state key stable when a family
    // changes profile. A plug-in must never retitle its DAW's window.
    void set_profile_window_title(const char* profile) {
#if defined(PHYSMOD_BOWED_STRING_STANDALONE) || defined(PHYSMOD_TRUMPET_STANDALONE) || defined(PHYSMOD_WOODWIND_STANDALONE)
        canvas_.window.title = [NSString stringWithFormat:@"%s — Standalone", profile];
#else
        (void)profile;
#endif
    }

    // The imported studio models identify a captured dial or slider with a
    // string or a numeric index (including zero). Vellum owns capture, value
    // mapping and cancellation. Translate its model edges to Pulp ParamPort
    // leases. Begin lazily so clicking without editing produces no automation.
    void observe_control_drag(NSDictionary* model) {
        id key = model[@"dial"];
        if (!key || key == NSNull.null) key = model[@"dragging"];
        if (![key isKindOfClass:NSString.class] && ![key isKindOfClass:NSNumber.class]) key = nil;
        if (drag_ == key || [drag_ isEqual:key]) return;
        finish_control_drag();
        drag_ = [key copy];
    }

    void set_control(format::ParamPort& params, state::ParamID param, float normalized) {
        if (drag_ && std::find(editing_.begin(), editing_.end(), param) == editing_.end()) {
            editing_.push_back(param);
            port_ = &params;
            params.begin(param);
        }
        params.set_normalized(param, normalized);
    }

    void finish_control_drag() {
        drag_ = nil;
        for (const auto param : editing_) port_->end(param);
        editing_.clear();
        port_ = nullptr;
    }

    NSView* attach_canvas(NSView* parent) {
        canvas_ = [[NSView alloc] initWithFrame:NSZeroRect];
        layout_canvas();
        [parent addSubview:canvas_];
        return canvas_;
    }

    void detach_canvas() {
        finish_control_drag();
        [canvas_ removeFromSuperview];
        canvas_ = nil;
    }

private:
    // The scene and any native controls share authored coordinates. AppKit
    // maps rendering and pointer input together as the host window shrinks.
    void layout_canvas() {
        const auto scale = std::min(static_cast<double>(size_.width) / studio_width,
                                    static_cast<double>(size_.height) / studio_height);
        const auto width = studio_width * scale;
        const auto height = studio_height * scale;
        canvas_.frame = NSMakeRect((size_.width - width) / 2, (size_.height - height) / 2, width, height);
        canvas_.bounds = NSMakeRect(0, 0, studio_width, studio_height);
    }

    id drag_ = nil;
    format::ParamPort* port_ = nullptr;
    std::vector<state::ParamID> editing_;
    NSView* canvas_ = nil;
    format::EditorSize size_{studio_width, studio_height, 1.0};
};

}  // namespace pulp::examples
