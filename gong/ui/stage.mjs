// The split, plate and shell hit regions follow Instrument.dc.html.
export function strikePercussion(model, pad, radius, note = null) {
    return { ...model, strike: { serial: (model.strike?.serial ?? 0) + 1,
        pad, radius, note, zone: radius > 0.6 ? 'edge' : 'centre' } };
}

export function bindPercussionStage({ stage, viewBox, bind, action, drumOnly = false }) {
    const [left, top, width, height] = viewBox;
    const scale = Math.min(stage.width / width, stage.height / height);
    const ox = stage.x + (stage.width - width * scale) / 2;
    const oy = stage.y + (stage.height - height * scale) / 2;
    const target = 'main/browser-svg-anchor-percussion-stage:hit-region';
    bind(target, 'press', action, (model, event) => {
        const x = left + (event.x - ox) / scale;
        const y = top + (event.y - oy) / scale;
        const contact = { x: event.x, y: event.y };
        if (drumOnly) {
            if (Math.hypot((x - 386) / 114, (y - 188) / 36) >= 1) return model;
            return strikePercussion({ ...model, contact }, 'drum',
                Math.min(1, Math.hypot((x - 386) / 112, (y - 188) / 34)), 36);
        }
        const radius = Math.hypot(x - 300, y - 215) / 150;
        if (radius < 1) return strikePercussion({ ...model, contact }, 'gong', radius);
        if (Math.hypot((x - 640) / 114, (y - 244) / 36) < 1 ||
                (x > 528 && x < 752 && y > 244 && y < 350)) {
            return strikePercussion({ ...model, contact }, 'drum',
                Math.min(1, Math.hypot((x - 640) / 112, (y - 244) / 34)));
        }
        return model;
    });
    bind(target, 'drag', action + ':move', (model, event) => model.contact
        ? { ...model, contact: { x: event.x, y: event.y } } : model);
    for (const event of ['release', 'cancel'])
        bind(target, event, action + ':' + event, model => ({ ...model, contact: null }));
}
