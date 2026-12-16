#include "woodwind_instrument.hpp"
#include <pulp/format/clap_entry.hpp>

using pulp::examples::create_woodwind;
using pulp::examples::WoodwindProfile;

PULP_CLAP_BUNDLE_PLUGIN(Flute, create_woodwind<WoodwindProfile::flute>)
PULP_CLAP_BUNDLE_PLUGIN(Piccolo, create_woodwind<WoodwindProfile::piccolo>)
PULP_CLAP_BUNDLE_PLUGIN(AltoFlute, create_woodwind<WoodwindProfile::alto_flute>)
PULP_CLAP_BUNDLE_PLUGIN(BassFlute, create_woodwind<WoodwindProfile::bass_flute>)
PULP_CLAP_BUNDLE_PLUGIN(Clarinet, create_woodwind<WoodwindProfile::clarinet>)
PULP_CLAP_BUNDLE_PLUGIN(BassClarinet, create_woodwind<WoodwindProfile::bass_clarinet>)
PULP_CLAP_BUNDLE_PLUGIN(SopranoSax, create_woodwind<WoodwindProfile::soprano_sax>)
PULP_CLAP_BUNDLE_PLUGIN(AltoSax, create_woodwind<WoodwindProfile::alto_sax>)
PULP_CLAP_BUNDLE_PLUGIN(TenorSax, create_woodwind<WoodwindProfile::tenor_sax>)
PULP_CLAP_BUNDLE_PLUGIN(BaritoneSax, create_woodwind<WoodwindProfile::baritone_sax>)
PULP_CLAP_BUNDLE_PLUGIN(Oboe, create_woodwind<WoodwindProfile::oboe>)
PULP_CLAP_BUNDLE_PLUGIN(EnglishHorn, create_woodwind<WoodwindProfile::english_horn>)
PULP_CLAP_BUNDLE_PLUGIN(Bassoon, create_woodwind<WoodwindProfile::bassoon>)
PULP_CLAP_BUNDLE_PLUGIN(Contrabassoon, create_woodwind<WoodwindProfile::contrabassoon>)
PULP_CLAP_BUNDLE_ENTRY()
