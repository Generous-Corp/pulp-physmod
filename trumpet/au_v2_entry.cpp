#include "trumpet_instrument.hpp"
#include <pulp/format/au_v2_instrument_entry.hpp>

PULP_AU_INSTRUMENT(TrumpetAU, []() -> std::unique_ptr<pulp::format::Processor> {
    return std::make_unique<pulp::examples::TrumpetWithEditor>(
        pulp::examples::TrumpetProfile::bb, true);
})
