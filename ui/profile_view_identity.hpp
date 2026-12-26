#pragma once

#import <Cocoa/Cocoa.h>
#import <QuartzCore/CALayer.h>

namespace pulp::examples {

// Shared by the standalone and independent AU probes. Hold strong references
// so address reuse cannot make a newly attached view look like the original.
struct ProfileViewIdentity {
    ProfileViewIdentity(NSView* view, NSControl* picker)
        : view(view), picker(picker), canvas(view.superview), window(view.window),
          layer(view.layer), had_focus(window.firstResponder == view) {}

    bool preserved(NSView* current, NSControl* selector) const {
        return view && picker && canvas && window && [layer isKindOfClass:NSClassFromString(@"CAMetalLayer")] &&
            current == view && selector == picker && current.layer == layer &&
            current.superview == canvas && selector.superview == canvas && current.window == window &&
            ![current isHiddenOrHasHiddenAncestor] && ![selector isHiddenOrHasHiddenAncestor] &&
            (!had_focus || window.firstResponder == view);
    }

    NSView* view;
    NSControl* picker;
    NSView* canvas;
    NSWindow* window;
    CALayer* layer;
    bool had_focus;
};

}  // namespace pulp::examples
