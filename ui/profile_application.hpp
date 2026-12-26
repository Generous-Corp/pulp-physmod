#pragma once

#include "fixed_design_editor.hpp"
#include <vellum/app_host/application_host.hpp>

#include <cmath>
#include <stdexcept>
#include <utility>

namespace pulp::examples {

// A profile changes the model and its artwork. Keep the attached surface
// presenting the previous frame until Vellum draws the replacement.
inline NSView* load_profile_view(NSView* current, NSString* path, std::string_view seed,
                                 vellum::app_host::StateObserver observer, std::string& error) {
    if (current) {
        return vellum::app_host::reload_application_view(current, path.fileSystemRepresentation,
            seed, std::move(observer), error) ? current : nil;
    }
    return vellum::app_host::create_application_view(NSMakeRect(0, 0, studio_width, studio_height),
        path.fileSystemRepresentation, seed, std::move(observer), error);
}

inline void attach_profile_view(NSView* container, NSView* view, NSControl* picker) {
    if (!view.superview) {
        [container addSubview:view positioned:NSWindowBelow relativeTo:picker];
        [container.window makeFirstResponder:view];
    } else if (picker && container.window.firstResponder == picker) {
        // Hand the keyboard back after a keyboard-driven menu selection.
        [container.window makeFirstResponder:view];
    }
}

// The incoming observer validates the seed before Vellum commits a reload.
// Only apply the model after releasing the old profile's notes and edits.
enum class ProfileUpdate { validate, preserve_host, apply };

inline int wind_note(id value) {
    if (!value || value == NSNull.null) return -1;
    if (![value isKindOfClass:NSNumber.class] ||
        CFGetTypeID((__bridge CFTypeRef)value) == CFBooleanGetTypeID())
        throw std::runtime_error("Invalid wind note type");
    const double note = [value doubleValue];
    if (!std::isfinite(note) || note < -1 || note > 127 || note != std::floor(note))
        throw std::runtime_error("Invalid wind note number");
    return static_cast<int>(note);
}

}  // namespace pulp::examples
