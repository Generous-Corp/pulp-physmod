use pms_education::{trumpet::CONTROLS, BrassKind, PmsInstrument, TrumpetSynth};

// Each Pulp processor owns one handle. Calls are serialized by the processor,
// and the buffers passed to render are disjoint and valid for the call.
#[no_mangle]
pub extern "C" fn physmod_trumpet_create(profile: u8, sample_rate: f64) -> *mut TrumpetSynth {
    if !(8000.0..=384000.0).contains(&sample_rate) {
        return std::ptr::null_mut();
    }
    let kind = match profile {
        0 => BrassKind::BbTrumpet,
        1 => BrassKind::CTrumpet,
        2 => BrassKind::PiccoloTrumpet,
        3 => BrassKind::BbFlugelhorn,
        4 => BrassKind::EbFlugelhorn,
        5 => BrassKind::FrenchHornF,
        6 => BrassKind::FrenchHornBb,
        7 => BrassKind::Euphonium,
        8 => BrassKind::BassTuba,
        9 => BrassKind::ContrabassTuba,
        10 => BrassKind::AltoTrombone,
        11 => BrassKind::TenorTrombone,
        12 => BrassKind::TenorBassTrombone,
        13 => BrassKind::BassTrombone,
        14 => BrassKind::DoubleBassTrombone,
        _ => return std::ptr::null_mut(),
    };
    let mut engine = TrumpetSynth::new(kind, sample_rate, 2026);
    // Keep the waveguide intact while calibrating pressure release and the
    // bell radiation shelf measured at the default Bell Direction setting.
    const RELEASE_MS: &str = "x.25";
    const BELL_SHELF_DB: &str = "x.18";
    const OUTPUT_GAIN: &str = "x.19";
    let calibration = match kind {
        BrassKind::CTrumpet => Some((56.0, 12.8, 0.32)),
        BrassKind::PiccoloTrumpet => Some((48.0, 11.5, 0.32)),
        _ => None,
    };
    if let Some((release_ms, bell_shelf_db, output_gain)) = calibration {
        engine.set_control(RELEASE_MS, release_ms);
        engine.set_control(BELL_SHELF_DB, bell_shelf_db);
        engine.set_control(OUTPUT_GAIN, output_gain);
    }
    if matches!(kind, BrassKind::FrenchHornF | BrassKind::FrenchHornBb) {
        // Tongue opening and bell radiation shape the horn's attack and body.
        const TONGUE_RELEASE_MS: &str = "x.23";
        const BODY_CORNER_HZ: &str = "x.33";
        let tongue_ms = if kind == BrassKind::FrenchHornF { 6.0 } else { 10.0 };
        engine.set_control(TONGUE_RELEASE_MS, tongue_ms);
        engine.set_control(RELEASE_MS, 28.0);
        engine.set_control(BELL_SHELF_DB, -2.0);
        engine.set_control(BODY_CORNER_HZ, 180.0);
    }
    Box::into_raw(Box::new(engine))
}

#[no_mangle]
pub unsafe extern "C" fn physmod_trumpet_destroy(engine: *mut TrumpetSynth) {
    if !engine.is_null() {
        drop(Box::from_raw(engine));
    }
}

#[no_mangle]
pub unsafe extern "C" fn physmod_trumpet_note(
    engine: *mut TrumpetSynth,
    note: u8,
    velocity: u8,
) {
    (*engine).note_on(note.min(127), velocity.min(127));
}

#[no_mangle]
pub unsafe extern "C" fn physmod_trumpet_cc(engine: *mut TrumpetSynth, cc: u8, value: u8) {
    let value = value.min(127);
    (*engine).control_change(cc, if cc == 13 { 127 - value } else { value });
}

#[no_mangle]
pub unsafe extern "C" fn physmod_trumpet_set_control(
    engine: *mut TrumpetSynth,
    cc: u8,
    value: f32,
) {
    if !value.is_finite() {
        return;
    }
    let value = f64::from(value.clamp(0.0, 1.0));
    if cc == 13 {
        // The panel increases toward the mic. PMS measures off-axis angle.
        (*engine).set_control("angle", 1.0 - value);
    } else if cc == 100 {
        // Smaller bores lose more high-frequency energy along the tube.
        let viscothermal_corner = (*engine).kind().spec().x[2];
        (*engine).set_control("x.2", viscothermal_corner * (0.62 + 0.76 * value));
    } else if let Some(control) = CONTROLS.iter().find(|control| control.cc == Some(cc)) {
        (*engine).set_control(control.id, value);
    }
}

#[no_mangle]
pub unsafe extern "C" fn physmod_trumpet_bend(engine: *mut TrumpetSynth, value: u16) {
    (*engine).pitch_bend(value);
}

#[no_mangle]
pub unsafe extern "C" fn physmod_trumpet_render(
    engine: *mut TrumpetSynth,
    left: *mut f32,
    right: *mut f32,
    frames: usize,
) {
    let left = std::slice::from_raw_parts_mut(left, frames);
    let right = std::slice::from_raw_parts_mut(right, frames);
    (*engine).render_stereo(left, right);
}
