#include "trumpet_instrument.hpp"
#include <pulp/format/clap_entry.hpp>

PULP_CLAP_BUNDLE_PLUGIN(BbTrumpet, pulp::examples::create_trumpet)
PULP_CLAP_BUNDLE_PLUGIN(CTrumpet, pulp::examples::create_c_trumpet)
PULP_CLAP_BUNDLE_PLUGIN(PiccoloTrumpet, pulp::examples::create_piccolo_trumpet)
PULP_CLAP_BUNDLE_PLUGIN(BbFlugelhorn, pulp::examples::create_bb_flugelhorn)
PULP_CLAP_BUNDLE_PLUGIN(EbFlugelhorn, pulp::examples::create_eb_flugelhorn)
PULP_CLAP_BUNDLE_PLUGIN(FrenchHornF, pulp::examples::create_horn_f)
PULP_CLAP_BUNDLE_PLUGIN(FrenchHornBb, pulp::examples::create_horn_bb)
PULP_CLAP_BUNDLE_PLUGIN(Euphonium, pulp::examples::create_euphonium)
PULP_CLAP_BUNDLE_PLUGIN(EbTuba, pulp::examples::create_tuba_eb)
PULP_CLAP_BUNDLE_PLUGIN(BassTuba, pulp::examples::create_tuba_bass)
PULP_CLAP_BUNDLE_PLUGIN(AltoTrombone, pulp::examples::create_trombone_alto)
PULP_CLAP_BUNDLE_PLUGIN(TenorTrombone, pulp::examples::create_trombone_tenor)
PULP_CLAP_BUNDLE_PLUGIN(TenorBassTrombone, pulp::examples::create_trombone_tenor_bass)
PULP_CLAP_BUNDLE_PLUGIN(BassTrombone, pulp::examples::create_trombone_bass)
PULP_CLAP_BUNDLE_PLUGIN(DoubleBassTrombone, pulp::examples::create_trombone_double_bass)
PULP_CLAP_BUNDLE_ENTRY()
