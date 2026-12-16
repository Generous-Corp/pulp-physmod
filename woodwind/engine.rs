use pms_education::{FluteKind, FluteSynth, PmsInstrument, ReedKind, ReedSynth};

pub struct WoodwindEngine(Box<dyn PmsInstrument>);

const CONTROLS: [&str; 19] = [
    "expression",
    "tongue",
    "room",
    "distance",
    "vibrato_depth",
    "vibrato_rate",
    "growl",
    "flutter",
    "portamento",
    "breath_noise",
    "overblow",
    "flutter_rate",
    "half_hole",
    "key_noise",
    "growl_rate",
    "compression",
    "volume",
    "mic_spread",
    "room_size",
];

// The processor owns the engine and serializes calls to its handle.
#[no_mangle]
pub extern "C" fn physmod_woodwind_create(profile: u8, rate: f64) -> *mut WoodwindEngine {
    if !(8000.0..=384000.0).contains(&rate) {
        return std::ptr::null_mut();
    }
    let engine: Box<dyn PmsInstrument> = match profile {
        0..=3 => {
            let kinds = [
                FluteKind::Concert,
                FluteKind::Piccolo,
                FluteKind::Alto,
                FluteKind::Bass,
            ];
            Box::new(FluteSynth::with_kind(
                kinds[usize::from(profile)],
                rate,
                2026,
            ))
        }
        4..=13 => {
            let kinds = [
                ReedKind::BbClarinet,
                ReedKind::BassClarinet,
                ReedKind::SopranoSax,
                ReedKind::AltoSax,
                ReedKind::TenorSax,
                ReedKind::BaritoneSax,
                ReedKind::Oboe,
                ReedKind::EnglishHorn,
                ReedKind::Bassoon,
                ReedKind::Contrabassoon,
            ];
            Box::new(ReedSynth::new(kinds[usize::from(profile - 4)], rate, 2026))
        }
        _ => return std::ptr::null_mut(),
    };
    Box::into_raw(Box::new(WoodwindEngine(engine)))
}

#[no_mangle]
pub unsafe extern "C" fn physmod_woodwind_destroy(engine: *mut WoodwindEngine) {
    if !engine.is_null() {
        drop(Box::from_raw(engine));
    }
}

#[no_mangle]
pub unsafe extern "C" fn physmod_woodwind_get(
    engine: *const WoodwindEngine,
    control: usize,
) -> f32 {
    CONTROLS
        .get(control)
        .and_then(|name| (*engine).0.get_control(name))
        .unwrap_or(0.0) as f32
}

#[no_mangle]
pub unsafe extern "C" fn physmod_woodwind_set(
    engine: *mut WoodwindEngine,
    control: usize,
    value: f32,
) {
    if let Some(name) = CONTROLS.get(control).filter(|_| value.is_finite()) {
        (*engine)
            .0
            .set_control(name, f64::from(value.clamp(0.0, 1.0)));
    }
}

#[no_mangle]
pub unsafe extern "C" fn physmod_woodwind_note(
    engine: *mut WoodwindEngine,
    note: u8,
    velocity: u8,
) {
    if velocity == 0 {
        (*engine).0.note_off(note);
    } else {
        (*engine).0.note_on(note, velocity);
    }
}

#[no_mangle]
pub unsafe extern "C" fn physmod_woodwind_cc(engine: *mut WoodwindEngine, cc: u8, value: u8) {
    (*engine).0.control_change(cc, value);
}

#[no_mangle]
pub unsafe extern "C" fn physmod_woodwind_bend(engine: *mut WoodwindEngine, value: u16) {
    (*engine).0.pitch_bend(value);
}

#[no_mangle]
pub unsafe extern "C" fn physmod_woodwind_reset(engine: *mut WoodwindEngine) {
    (*engine).0.panic();
    (*engine).0.pitch_bend(8192);
}

#[no_mangle]
pub unsafe extern "C" fn physmod_woodwind_render(
    engine: *mut WoodwindEngine,
    left: *mut f32,
    right: *mut f32,
    frames: usize,
) {
    let left = std::slice::from_raw_parts_mut(left, frames);
    let right = std::slice::from_raw_parts_mut(right, frames);
    (*engine).0.render(left, right);
}
