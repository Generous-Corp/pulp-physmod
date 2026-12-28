// Stage coordinates come from the imported SVG, including its letterboxing.
export function bindModalStage({ stage, viewBox, bars, bind, action = "strikeBar" }) {
    const [left, top, width, height] = viewBox;
    const scale = Math.min(stage.width / width, stage.height / height);
    const xOrigin = stage.x + (stage.width - width * scale) / 2;
    const yOrigin = stage.y + (stage.height - height * scale) / 2;
    const target = 'main/browser-svg-anchor-modal-stage:hit-region';

    bind(target, 'press', action, (model, event) => {
        const x = left + (event.x - xOrigin) / scale;
        const y = top + (event.y - yOrigin) / scale;
        const bar = bars.find(bar => x >= bar.x && x < bar.x + bar.width &&
            y >= bar.y && y < bar.y + bar.height);
        if (!bar) return model;
        return { ...model, pressedBar: bar.note, rollContact: (y - bar.y) / bar.height, strike: {
            serial: (model.strike?.serial ?? 0) + 1,
            note: bar.note,
            fromStage: true,
            position: (y - bar.y) / bar.height,
        } };
    });
    bind(target, 'drag', action + ':drag', (model, event) => {
        const bar = bars.find(candidate => candidate.note === model.pressedBar);
        if (!bar || !Number.isFinite(event.y)) return model;
        const y = top + (event.y - yOrigin) / scale;
        return { ...model, rollContact: Math.max(0, Math.min(1, (y - bar.y) / bar.height)) };
    });
    const release = model => model.pressedBar === null ? model : { ...model, pressedBar: null };
    for (const event of ['release', 'cancel'])
        bind(target, event, 'releaseBar', release);
}
