#include "../bowed_string_instrument.hpp"
#include <pulp/format/au_v2_instrument_entry.hpp>

namespace {
std::unique_ptr<pulp::format::Processor> create_cello_section() {
    using namespace pulp::examples;
    return std::make_unique<BowedStringInstrument>(BowedStringProfile::cello_section);
}
}

PULP_AU_INSTRUMENT(CelloSectionPreviewAU, create_cello_section)
