// Gong AU v2 instrument entry point.
// Instruments have no audio input, so this routes through MusicDeviceBase
// rather than AUEffectBase. The generated class name must match the CMake
// target name exactly (<target>AU), or the component factory symbol will not
// resolve.
#include "gong_instrument.hpp"
#include <pulp/format/au_v2_instrument_entry.hpp>

#ifdef PHYSMOD_GONG_AU
std::unique_ptr<pulp::format::Processor> create_vellum_gong_au();
PULP_AU_INSTRUMENT(GongAU, create_vellum_gong_au)
#else
PULP_AU_INSTRUMENT(GongAU, pulp::examples::create_gong)
#endif
