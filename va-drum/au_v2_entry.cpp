// VaDrum AU v2 instrument entry point.
// Instruments have no audio input, so this routes through MusicDeviceBase
// rather than AUEffectBase. The generated class name must match the CMake
// target name exactly, or the component factory symbol will not resolve.
#include "va_drum.hpp"
#include <pulp/format/au_v2_instrument_entry.hpp>

#ifdef PHYSMOD_VA_DRUM_VELLUM
std::unique_ptr<pulp::format::Processor> create_vellum_va_drum();
PULP_AU_INSTRUMENT(VaDrumAU, create_vellum_va_drum)
#else
PULP_AU_INSTRUMENT(VaDrumAU, pulp::examples::create_va_drum)
#endif
