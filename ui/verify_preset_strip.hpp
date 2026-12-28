#pragma once

#include <cmath>
#include <stdexcept>

namespace physmod::qa {

// The imported header has the same coordinates in every 1280 x 800 editor.
// Exercise both arrows and the label through the host's pointer dispatcher.
template <typename Pointer, typename Read>
void verify_preset_strip(Pointer pointer, Read read, float first, float second) {
    using Phase = vellum::app_host::PointerPhase;
    const float initial = read();
    const auto check = [&](float x, float expected) {
        pointer(Phase::down, x, 26);
        pointer(Phase::up, x, 26);
        if (!(std::abs(read() - expected) < 0.001f))
            throw std::runtime_error("Preset strip failed to update the processor");
    };
    check(776, first);
    check(640, second);
    check(504, first);
    check(504, initial);
}

}  // namespace physmod::qa
