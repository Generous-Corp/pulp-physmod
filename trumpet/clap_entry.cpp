#include "trumpet_instrument.hpp"
#include <pulp/format/clap_entry.hpp>

using pulp::examples::create_brass;
using pulp::examples::TrumpetProfile;

PULP_CLAP_BUNDLE_PLUGIN(BbTrumpet, create_brass<TrumpetProfile::bb>)
PULP_CLAP_BUNDLE_PLUGIN(CTrumpet, create_brass<TrumpetProfile::c>)
PULP_CLAP_BUNDLE_PLUGIN(PiccoloTrumpet, create_brass<TrumpetProfile::piccolo>)
PULP_CLAP_BUNDLE_PLUGIN(BbFlugelhorn, create_brass<TrumpetProfile::flugelhorn_bb>)
PULP_CLAP_BUNDLE_PLUGIN(EbFlugelhorn, create_brass<TrumpetProfile::flugelhorn_eb>)
PULP_CLAP_BUNDLE_PLUGIN(FrenchHornF, create_brass<TrumpetProfile::horn_f>)
PULP_CLAP_BUNDLE_PLUGIN(FrenchHornBb, create_brass<TrumpetProfile::horn_bb>)
PULP_CLAP_BUNDLE_PLUGIN(Euphonium, create_brass<TrumpetProfile::euphonium>)
PULP_CLAP_BUNDLE_PLUGIN(EbTuba, create_brass<TrumpetProfile::tuba_eb>)
PULP_CLAP_BUNDLE_PLUGIN(BassTuba, create_brass<TrumpetProfile::tuba_bass>)
PULP_CLAP_BUNDLE_PLUGIN(AltoTrombone, create_brass<TrumpetProfile::trombone_alto>)
PULP_CLAP_BUNDLE_PLUGIN(TenorTrombone, create_brass<TrumpetProfile::trombone_tenor>)
PULP_CLAP_BUNDLE_PLUGIN(TenorBassTrombone, create_brass<TrumpetProfile::trombone_tenor_bass>)
PULP_CLAP_BUNDLE_PLUGIN(BassTrombone, create_brass<TrumpetProfile::trombone_bass>)
PULP_CLAP_BUNDLE_PLUGIN(DoubleBassTrombone, create_brass<TrumpetProfile::trombone_double_bass>)
PULP_CLAP_BUNDLE_ENTRY()
