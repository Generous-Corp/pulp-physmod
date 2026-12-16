// The original plate is nested in a second, independently fitted SVG.
function fit(rect, box) {
    const [left, top, width, height] = box;
    const scale = Math.min(rect.width / width, rect.height / height);
    return {
        x: rect.x + (rect.width - width * scale) / 2 - left * scale,
        y: rect.y + (rect.height - height * scale) / 2 - top * scale,
        scale,
    };
}

const notes = { snare: 38, tom1: 48, tom2: 45, floortom: 41, crash: 49, kick: 36 };
export function bindKitStage({ stage, viewBox, geometry, bind, action = 'strikeKit' }) {
    const outer = fit(stage, viewBox);
    const plate = fit({ x: outer.x, y: outer.y, width: 772 * outer.scale,
        height: 400 * outer.scale }, geometry.viewBox);
    const target = 'main/browser-svg-anchor-kit-stage:hit-region';
    bind(target, 'press', action, (model, event) => {
        const x = (event.x - plate.x) / plate.scale;
        const y = (event.y - plate.y) / plate.scale;
        for (const pad of geometry.pads) {
            const radius = Math.hypot((x - pad.cx) / pad.rx, (y - pad.cy) / pad.ry);
            if (!(radius < 1)) continue;
            return strikePad({ ...model, contact: { x: event.x, y: event.y } }, pad.id, radius);
        }
        return model;
    });
    // Moving a held stick never retriggers a hit in the source design.
    bind(target, 'drag', action + ':move', (model, event) => model.contact
        ? { ...model, contact: { x: event.x, y: event.y } } : model);
    for (const event of ['release', 'cancel'])
        bind(target, event, action + ':' + event, model => ({ ...model, contact: null }));
}

export function strikePad(model, id, radius) {
    const bell = id === 'ride' && radius < 0.35;
    const note = id === 'ride' ? (bell ? 53 : 59)
        : id === 'hihat' ? (model.parameters.pedal >= 0.5 ? 42 : 46) : notes[id];
    if (!Number.isInteger(note)) throw new Error('Unmapped kit pad ' + id);
    return { ...model, strike: { serial: (model.strike?.serial ?? 0) + 1,
        note, pad: id, radius, zone: bell ? 'bell' : radius > 0.65 ? 'edge' : 'centre' } };
}
