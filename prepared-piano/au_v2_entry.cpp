// PreparedPiano AU v2 instrument entry point.
// Instruments have no audio input, so this routes through MusicDeviceBase
// rather than AUEffectBase. The generated class name must match the CMake
// target name exactly, or the component factory symbol will not resolve.
#include "prepared_piano.hpp"
#include <pulp/format/au_v2_instrument_entry.hpp>

#ifdef PHYSMOD_PREPARED_PIANO_AU
std::unique_ptr<pulp::format::Processor> create_vellum_prepared_piano_au();
PULP_AU_INSTRUMENT(PreparedPianoAU, create_vellum_prepared_piano_au)
#else
PULP_AU_INSTRUMENT(PreparedPianoAU, pulp::examples::create_prepared_piano)
#endif
