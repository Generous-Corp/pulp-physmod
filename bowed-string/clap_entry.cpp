// BowedString CLAP entry point
#include "bowed_string_instrument.hpp"
#include <pulp/format/clap_entry.hpp>

namespace {
using pulp::examples::BowedStringInstrument;
using pulp::examples::BowedStringProfile;

template <BowedStringProfile Profile>
std::unique_ptr<pulp::format::Processor> create_profile() {
    return std::make_unique<BowedStringInstrument>(Profile);
}
}

PULP_CLAP_BUNDLE_PLUGIN(Cello, pulp::examples::create_bowed_string)
PULP_CLAP_BUNDLE_PLUGIN(Violin, create_profile<BowedStringProfile::violin>)
PULP_CLAP_BUNDLE_PLUGIN(Viola, create_profile<BowedStringProfile::viola>)
PULP_CLAP_BUNDLE_PLUGIN(DoubleBass, create_profile<BowedStringProfile::double_bass>)
PULP_CLAP_BUNDLE_PLUGIN(CelloSection, create_profile<BowedStringProfile::cello_section>)
PULP_CLAP_BUNDLE_PLUGIN(ViolinSection, create_profile<BowedStringProfile::violin_section>)
PULP_CLAP_BUNDLE_PLUGIN(ViolaSection, create_profile<BowedStringProfile::viola_section>)
PULP_CLAP_BUNDLE_PLUGIN(DoubleBassSection, create_profile<BowedStringProfile::double_bass_section>)
PULP_CLAP_BUNDLE_ENTRY()
