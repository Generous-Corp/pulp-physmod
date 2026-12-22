// ModalInstrument AU v2 instrument entry point.
// Instruments have no audio input, so this routes through MusicDeviceBase
// rather than AUEffectBase. The generated class name must match the CMake
// target name exactly, or the component factory symbol will not resolve.
#include "modal_instrument.hpp"
#include <pulp/format/au_v2_instrument_entry.hpp>

#ifdef PHYSMOD_MODAL_AU
std::unique_ptr<pulp::format::Processor> create_vellum_modal_au();
PULP_AU_INSTRUMENT(ModalInstrumentAU, create_vellum_modal_au)
#else
PULP_AU_INSTRUMENT(ModalInstrumentAU, pulp::examples::create_modal_instrument)
#endif
