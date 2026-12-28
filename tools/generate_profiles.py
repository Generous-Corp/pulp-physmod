import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "profiles"

BASE = {
    "schema": "pulp.physical.profile/1",
    "meta": {"author": "Pulp", "license": "MIT", "ui": "physical-studio"},
    "performance": {"pedal": {"status": "unavailable", "reason": "No pedal mapping is exposed by this processor."}},
    "qualification": ["finite", "non-silent", "bounded", "host-matrix", "plugin-load"],
}

def parameter(id, host_id, name, group, unit, minimum, maximum, default, binding, kind="continuous"):
    return {"id": id, "hostId": host_id, "name": name, "group": group, "kind": kind,
            "range": {"min": minimum, "max": maximum, "default": default, "unit": unit},
            "binding": binding, "status": "implemented"}

def write(filename, ident, name, family, engine, stage_kind, params, controls, gestures, key_range, style=None, pedal=None):
    data = dict(BASE)
    data["meta"] = dict(BASE["meta"], id=ident, name=name, family=family, engine=engine)
    data["params"] = params
    if pedal is not None:
        data["performance"] = {"pedal": {"status": "implemented", "parameter": pedal}}
    data["layout"] = {"controls": controls}
    if style is not None:
        data["layout"]["style"] = style
    data["stage"] = {
        "kind": stage_kind,
        "gestures": gestures,
        "telemetry": {"status": "unavailable", "reason": "The processor exposes no telemetry stream yet."},
        "bind": {"status": "unavailable", "reason": "The processor exposes no native stage binding yet."},
    }
    data["keymap"] = {"range": key_range}
    (OUT / filename).write_text(json.dumps(data, indent=2) + "\n")

write("va_drum.json", "pulp.va_drum", "VaDrum", "percussion", "va-drum", "membrane", [
    parameter("tune", 0, "Tune", "Pitch", "%", 0, 100, 50, "kVaDrumTune"),
    parameter("decay", 1, "Decay", "Resonator", "%", 0, 100, 50, "kVaDrumDecay"),
    parameter("tone", 2, "Tone", "Timbre", "%", 0, 100, 50, "kVaDrumTone"),
    parameter("level", 3, "Level", "Space", "%", 0, 100, 80, "kVaDrumLevel"),
    parameter("pulse_width", 4, "Pulse Width", "Excitation", "ms", 0.1, 10, 1, "kVaDrumPulseWidth"),
    parameter("attack_gate", 5, "Attack Gate", "Excitation", "ms", 0, 20, 5.4, "kVaDrumAttackGate"),
    parameter("pitch_sigh", 6, "Pitch Sigh", "Timbre", "", 0, 1, 1, "kVaDrumSigh"),
], ["tune", "decay", "tone", "level", "pulse_width"], [{"type": "strike", "region": "membrane", "velocity": "note.velocity", "shape": "pulse_width"}], ["C1", "C6"])

write("pulp_kit.json", "pulp.pulp_kit", "PulpKit", "percussion", "pulp-kit", "membrane", [
    parameter("kick.level", 0, "Kick Level", "Space", "%", 0, 200, 100, "kPulpKitKickLevel"),
    parameter("kick.tune", 1, "Kick Tune", "Pitch", "x", 0.5, 2, 1, "kPulpKitKickTune"),
    parameter("kick.decay", 2, "Kick Decay", "Resonator", "%", 0, 100, 50, "kPulpKitKickDecay"),
    parameter("kick.tone", 3, "Kick Tone", "Timbre", "%", 0, 100, 50, "kPulpKitKickTone"),
    parameter("snare.balance", 52, "Snare Balance", "Timbre", "%", 0, 100, 50, "kPulpKitSnareBalance"),
    parameter("snare.snappy", 53, "Snare Snappy", "Excitation", "%", 0, 100, 100, "kPulpKitSnareSnappy"),
], ["kick.level", "kick.tune", "kick.decay", "kick.tone", "snare.balance"], [{"type": "strike", "region": "kit-pads", "velocity": "note.velocity"}], ["C1", "C6"])

write("modal_instrument.json", "pulp.modal_instrument", "ModalInstrument", "pitched-percussion", "modal-instrument", "modal.spectrum", [
    parameter("strike_position", 0, "Strike Position", "Excitation", "", 0, 1, 0.5, "kModalStrikePosition"),
    parameter("pickup_position", 1, "Pickup Position", "Resonator", "", 0, 1, 0.5, "kModalPickupPosition"),
    parameter("level", 2, "Level", "Space", "%", 0, 100, 80, "kModalLevel"),
], ["strike_position", "pickup_position", "level"], [{"type": "strike", "region": "modal-body", "velocity": "note.velocity", "position": "strike_position"}], ["A2", "C7"])

write("prepared_piano.json", "pulp.prepared_piano", "PreparedPiano", "pitched-strings", "prepared-piano", "strings.piano", [
    parameter("level", 0, "Level", "Space", "%", 0, 100, 80, "kPrepLevel"),
    parameter("tune", 1, "Tune", "Pitch", "x", 0.5, 2, 1, "kPrepTune"),
    parameter("decay", 2, "Decay", "Resonator", "%", 0, 100, 50, "kPrepDecay"),
    parameter("tone", 3, "Tone", "Timbre", "%", 0, 100, 60, "kPrepTone"),
    parameter("prep_type", 4, "Prep Type", "Mechanics", "", 0, 2, 0, "kPrepType", "enum"),
    parameter("prep_position", 5, "Prep Position", "Mechanics", "", 0, 1, 0.28, "kPrepPosition"),
    parameter("prep_strength", 6, "Prep Strength", "Mechanics", "%", 0, 100, 0, "kPrepStrength"),
], ["level", "tune", "decay", "tone", "prep_type"], [{"type": "strike", "region": "keyboard", "velocity": "note.velocity"}], ["E2", "C7"], style="prep_type")

write("bowed_string.json", "pulp.bowed_string", "BowedString", "bowed-strings", "bowed-string", "string.bowed", [
    parameter("level", 0, "Level", "Space", "%", 0, 100, 80, "kBowLevel"),
    parameter("tune", 1, "Tune", "Pitch", "st", -12, 12, 0, "kBowTune"),
    parameter("decay", 2, "Decay", "Resonator", "%", 0, 100, 55, "kBowDecay"),
    parameter("tone", 3, "Tone", "Timbre", "%", 0, 100, 55, "kBowTone"),
    parameter("bow_force", 4, "Bow Force", "Excitation", "%", 0, 100, 20, "kBowForce"),
    parameter("bow_position", 5, "Bow Position", "Excitation", "%", 0, 100, 22, "kBowPosition"),
    parameter("vibrato", 6, "Vibrato", "Expression", "%", 0, 100, 0, "kBowVibrato"),
    parameter("vibrato_speed", 7, "Vibrato Speed", "Expression", "Hz", 1.8, 9, 5.4, "kBowVibratoRate"),
    parameter("portamento", 8, "Portamento", "Pitch", "ms", 0, 400, 0, "kBowPortamento"),
    parameter("expression", 9, "Expression", "Expression", "%", 0, 100, 60, "kBowExpression"),
], ["bow_force", "bow_position", "vibrato", "vibrato_speed", "portamento"], [{"type": "bow", "region": "strings", "speed": "bow_force", "along": "bow_position"}], ["C2", "C6"], pedal="expression")

write("gong.json", "pulp.gong", "Gong", "percussion", "gong", "plate.circular", [
    parameter("level", 0, "Level", "Space", "%", 0, 100, 80, "kGongLevel"),
    parameter("tune", 1, "Tune", "Pitch", "st", -12, 12, 0, "kGongTune"),
    parameter("decay", 2, "Decay", "Resonator", "x", 0.25, 4, 1, "kGongDecay"),
    parameter("tone", 3, "Tone", "Timbre", "", 0, 1, 0.5, "kGongTone"),
    parameter("hardness", 4, "Strike Hardness", "Excitation", "", 0, 1, 0.6, "kGongHardness"),
    parameter("bloom", 5, "Bloom", "Resonator", "", 0, 1, 0.7, "kGongBloom"),
], ["level", "tune", "decay", "tone", "hardness"], [{"type": "strike", "region": "plate", "velocity": "note.velocity", "shape": "hardness"}], ["A1", "C6"])
