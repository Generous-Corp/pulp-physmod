#include "woodwind_instrument.hpp"
#include <pulp/format/au_v2_instrument_entry.hpp>

PULP_AU_INSTRUMENT(WoodwindAU, []() -> std::unique_ptr<pulp::format::Processor> {
    return std::make_unique<pulp::examples::WoodwindWithEditor>(
        pulp::examples::WoodwindProfile::flute, true);
})
