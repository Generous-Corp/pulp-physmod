// PulpKit AU v2 instrument entry point.
// Instruments have no audio input, so this routes through MusicDeviceBase
// rather than AUEffectBase. The generated class name must match the CMake
// target name exactly, or the component factory symbol will not resolve.
#include "pulp_kit.hpp"
#include <pulp/format/au_v2_instrument_entry.hpp>

#ifdef PHYSMOD_KIT_AU
std::unique_ptr<pulp::format::Processor> create_vellum_kit_au();
PULP_AU_INSTRUMENT(PulpKitAU, create_vellum_kit_au)
#else
PULP_AU_INSTRUMENT(PulpKitAU, pulp::examples::create_pulp_kit)
#endif
