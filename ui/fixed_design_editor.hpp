#pragma once

#import <Cocoa/Cocoa.h>

#include <algorithm>
#include <cstdint>

#include <pulp/format/editor_host.hpp>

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
    NSView* attach_canvas(NSView* parent) {
        canvas_ = [[NSView alloc] initWithFrame:NSZeroRect];
        layout_canvas();
        [parent addSubview:canvas_];
        return canvas_;
    }

    void detach_canvas() {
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

    NSView* canvas_ = nil;
    format::EditorSize size_{studio_width, studio_height, 1.0};
};

}  // namespace pulp::examples
