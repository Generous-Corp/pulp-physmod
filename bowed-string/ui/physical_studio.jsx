import { presetStrip } from '../../ui/preset_strip.mjs';
import { createApp, Design, mount, useEffect, useMemo, useState } from '@vellum/ui';
import { importedDesign, importedBindings } from '@vellum/imported';
import { freezeCapture } from '../../ui/freeze_capture.mjs';

freezeCapture(importedDesign);

const controls = {
    c0: { field: 'pressure', authoredValue: 0.55, authoredText: '0.62 N' },
    c1: { field: 'position', authoredValue: 0.4, authoredText: 'Normal' },
    c2: { field: 'vibrato', authoredValue: 0.35, authoredText: '35%' },
    c3: { field: 'vibratoRate', authoredValue: 0.5, authoredText: '5.4 Hz',
        format: value => (1.8 + value * 7.2).toFixed(1) + ' Hz' },
    c4: { field: 'portamento', authoredValue: 0.2, authoredText: '80 ms',
        format: value => Math.round(value * 400) + ' ms' },
};

function svgPath(svg, id) {
    return `main/browser-svg-anchor-${svg}:${id.length}_${id}`;
}

const typingKeys = 'awsedftgyhujkolp;';
const geometry = importedDesign.stringGeometry ?? {
    instrument: 'cello', keyboardBase: 36, range: [36, 76],
    nut: 150, bridge: 588, bowMin: 480, bowMax: 584, bowHome: 548,
    strings: [
        { nutY: 179, bridgeY: 179, note: 57 }, { nutY: 193, bridgeY: 193, note: 50 },
        { nutY: 207, bridgeY: 207, note: 43 }, { nutY: 221, bridgeY: 221, note: 36 },
    ],
};
const capturedBase = geometry.keyboardBase;
const span = geometry.bridge - geometry.nut;
const stageMinimumY = geometry.strings[0].bridgeY - 19;
const stageMaximumY = geometry.strings.at(-1).bridgeY + 19;
const styles = ['Arco', 'Pizzicato', 'Tremolo', 'Harmonics'];
const styleButtons = new Map();
const pinnedStyleButtons = new Map();
const easyWheelParts = new Map();
const pinnedWheelParts = new Map();
const pinnedEasy = importedDesign.studioPinnedEasy;
const proSliderParts = new Map();
const proControls = new Map();
const pinnedDialId = 'main/parameter-Bow-Bow-position';
const octaveActions = { 'Octave down': 'octaveDown', 'Octave up': 'octaveUp' };
const stageId = 'main/cello-stage';
const rangeMapLabel = 'Keyboard range map: click to move the keyboard';
const isRangeMap = node => node.properties?.attributes?.['aria-label'] === rangeMapLabel;
const bowId = svgPath('cello-stage', 'cello-bow');
const strings = geometry.strings;


const clamp = (value, low, high) => Math.max(low, Math.min(high, value));

function findBounds(node, matches, x = 0, y = 0) {
    const layout = node.properties?.layout ?? {};
    x += layout.x ?? 0;
    y += layout.y ?? 0;
    if (matches(node)) return { id: node.id, x, y, width: layout.width, height: layout.height };
    for (const child of node.children) {
        const found = findBounds(child, matches, x, y);
        if (found) return found;
    }
}
const isStage = node => node.id === stageId;
const stage = findBounds(importedDesign.root, isStage);
const rangeMap = findBounds(importedDesign.root, isRangeMap);
const pinnedRangeMap = pinnedEasy && findBounds(pinnedEasy.root, isRangeMap);

function stagePoint(event) {
    if (!stage || !Number.isFinite(event.x) || !Number.isFinite(event.y)) return null;
    return { x: (event.x - stage.x) * 772 / stage.width, y: (event.y - stage.y) * 400 / stage.height };
}

function stringY(string, x) {
    const { nutX = geometry.nut, bridgeX = geometry.bridge, nutY, bridgeY } = string;
    const u = clamp((x - nutX) / (bridgeX - nutX), 0, 1);
    return nutY + (bridgeY - nutY) * u;
}

function stageContacts() {
    const top = strings.reduce((highest, string) => string.note > highest.note ? string : highest);
    const bow = geometry.bowMin + (geometry.bowMax - geometry.bowMin) * 0.25;
    const pluck = geometry.nut + (geometry.bowMin - geometry.nut) * 0.55;
    const contact = x => [stage.x + x * stage.width / 772,
        stage.y + stringY(top, x) * stage.height / 400];
    return { bow: contact(bow), pluck: contact(pluck) };
}

// The string endpoints and harmonic shapes only change with the imported plate.
const stringSamples = strings.map(string => {
    const { nutX = geometry.nut, bridgeX = geometry.bridge } = string;
    return Array.from({ length: 37 }, (_, sample) => {
        const u = sample / 36;
        const x = nutX + (bridgeX - nutX) * u;
        return {
            prefix: `${sample ? 'L' : 'M'}${x.toFixed(2)} `,
            restY: stringY(string, x),
            fundamental: Math.sin(Math.PI * u),
            overtone: 0.35 * Math.sin(2 * Math.PI * u),
        };
    });
});

function stringPath(index, amplitude, time) {
    const phase = Math.sin(time * 0.09 + index);
    const overtonePhase = Math.sin(time * 0.143 + index);
    let path = '';
    for (const sample of stringSamples[index]) {
        const deflection = amplitude * (sample.fundamental * phase + sample.overtone * overtonePhase);
        path += sample.prefix + (sample.restY + deflection).toFixed(2);
    }
    return path;
}

function point(angle, radius) {
    const rotation = (angle - 90) * Math.PI / 180;
    return [28 + radius * Math.cos(rotation), 28 + radius * Math.sin(rotation)]
        .map(value => value.toFixed(1)).join(' ');
}

function keyIdentity(node) {
    const match = /^main\/browser-svg-anchor-performance-keyboard:\d+_note-(\d+)(?::shape)?$/.exec(node.id);
    return match ? Number(match[1]) : null;
}

const inInstrumentRange = note => note >= geometry.range[0] && note <= geometry.range[1];
const isWhiteKey = note => [0, 2, 4, 5, 7, 9, 11].includes(note % 12);

function findIvoryFill(node) {
    const note = keyIdentity(node);
    const fill = node.properties?.path?.fill;
    if (note !== null && isWhiteKey(note) && fill?.kind === 'linear') return fill;
    for (const child of node.children) {
        const ivory = findIvoryFill(child);
        if (ivory) return ivory;
    }
}
const ivoryFill = findIvoryFill(importedDesign.root);

function proLabel(field, value) {
    if (field === 'bowSpeed') return (0.07 + 0.5 * value).toFixed(2) + ' m/s';
    if (field === 'rosinGrip') return value.toFixed(2);
    if (field === 'roomMix' && value === 0) return 'Dry';
    if (field === 'roomTail') return (0.3 + 3.6 * value).toFixed(1) + ' s';
    if (field === 'pickupDistance') return (0.3 + 6 * value).toFixed(1) + ' m';
    if (field === 'tuning') return (24 * value - 12).toFixed(1) + ' st';
    if (field === 'bowWidth') return Math.round(6 + 24 * value) + ' mm';
    if (field === 'bowAttack') return Math.round(3 + 30 * value) + ' ms';
    return Math.round(value * 100) + '%';
}

const controlByNode = new Map(Object.entries(controls).map(([slot, definition]) => [
    `main/parameter-${slot}`, {
        ...definition,
        arcId: svgPath(`dial-${slot}`, `indicator-arc-${slot}`),
        needleId: svgPath(`dial-${slot}`, `indicator-needle-${slot}`),
    },
]));

function updatePaint(node, model, vibration, control = null, keyboard = false, inRangeMap = false, playingStyle = null) {
    node = presets.paint(node, model);
    const wheel = model.mode === 'easy' &&
        (model.pins.length ? pinnedWheelParts : easyWheelParts).get(node.id);
    if (wheel) {
        const value = model[wheel.field];
        const marker = node.properties.layout;
        if (wheel.field === 'expression') {
            const height = (wheel.height - 2) * value;
            return wheel.fill
                ? withLayout(node, { y: wheel.height - 1 - height, height })
                : withLayout(node, { y: wheel.height - 1 - height - marker.height / 2 });
        }
        const fraction = wheel.field === 'bend' ? 0.9 - 0.8 * value : 0.88 - 0.76 * value;
        return withLayout(node, { y: 1 + (wheel.height - 2) * fraction - marker.height / 2 });
    }
    keyboard ||= node.id === 'main/performance-keyboard';
    inRangeMap ||= isRangeMap(node);
    const proPart = model.mode === 'pro'
        ? proSliderParts.get(model.proGroup)?.get(node.id) : undefined;
    if (proPart) {
        const value = model[proPart.field];
        const position = value * proPart.trackWidth;
        if (proPart.part === 'pin' && model.pins.includes(proPart.key)) {
            return { ...node, properties: { ...node.properties,
                paint: { ...node.properties.paint, backgroundColor: '#e0915a77' } } };
        }
        if (proPart.part === 'label') {
            return { ...node, text: proLabel(proPart.field, value) };
        }
        if (proPart.part === 'fill' || proPart.part === 'thumb') {
            const layout = { ...node.properties.layout };
            if (proPart.part === 'fill') layout.width = position;
            else layout.x = position - layout.width / 2;
            node = { ...node, properties: { ...node.properties, layout } };
        }
    }
    if (model.mode === 'pro' && model.pins.length && node.text === '0 of 3 pinned') {
        return { ...node, text: model.pins.length + ' of 3 pinned' };
    }
    const buttonStyle = (model.pins.length ? pinnedStyleButtons : styleButtons).get(node.id);
    if (buttonStyle) {
        playingStyle = buttonStyle;
        if (model.playingStyle !== 'Arco') {
            const backgroundColor = buttonStyle === model.playingStyle ? '#e0915a66' : '#00000000';
            node = { ...node, properties: { ...node.properties,
                paint: { ...node.properties.paint, backgroundColor } } };
        }
    }
    if (playingStyle && model.playingStyle !== 'Arco' && node.kind === 'text') {
        const color = playingStyle === model.playingStyle ? '#ffffff' : '#a1a1a6';
        node = { ...node, properties: { ...node.properties,
            text: { ...node.properties.text, color } } };
    }
    const octaveOffset = model.keyboardBase - capturedBase;
    if (octaveOffset && inRangeMap && node.properties?.path?.stroke?.toLowerCase() === '#f5f5f7') {
        const x = octaveOffset * 840 / 87;
        return { ...node, properties: { ...node.properties,
            paint: { ...node.properties.paint, transform: `matrix(1, 0, 0, 1, ${x}, 0)` } } };
    }
    if (octaveOffset && typeof node.text === 'string') {
        if (keyboard && /^C[1-8]$/.test(node.text)) {
            const note = 12 * (Number(node.text[1]) + 1) + octaveOffset;
            const text = { ...node.properties.text, color: inInstrumentRange(note) ? '#8e8e93' : '#3a3a40' };
            return { ...node, text: 'C' + (note / 12 - 1), properties: { ...node.properties, text } };
        }
        if (/^C[1-8]–C[1-8] · /.test(node.text)) {
            const first = model.keyboardBase / 12 - 1;
            const below = geometry.range[0] < model.keyboardBase;
            const above = geometry.range[1] > model.keyboardBase + 48;
            const range = below || above
                ? 'more notes ' + (below && above ? 'both ways' : below ? 'below' : 'above')
                : 'whole range in view';
            return { ...node, text: `C${first}–C${first + 4} · ${range} · Z X octave · A–K play` };
        }
    }
    if (node.id === bowId && model.bow) {
        return {
            ...node,
            properties: {
                ...node.properties,
                paint: { ...node.properties.paint,
                    transform: `matrix(1, 0, 0, 1, ${model.bow.x - geometry.bowHome}, ${model.bow.offset})` },
            },
            compositing: { ...node.compositing, opacity: 1 },
        };
    }
    if (vibration.length && node.kind === 'path') {
        const match = /^main\/browser-svg-anchor-cello-stage:\d+_string-(\d+)(-shine|-shadow)?(?::shape)?$/.exec(node.id);
        const sample = match && vibration[Number(match[1])];
        if (sample) {
            const path = { ...node.properties.path, d: sample.d };
            if (!match[2] && sample.amplitude > 0.4) path.stroke = '#FFFFFF';
            return { ...node, properties: { ...node.properties, path } };
        }
    }
    control = controlByNode.get(node.id) ?? control;
    // The host round-trips normalized parameters through a 32-bit float.
    if (control && Math.fround(model[control.field]) !== Math.fround(control.authoredValue)) {
        if (node.text === control.authoredText) {
            return { ...node, text: control.format?.(model[control.field]) ?? Math.round(model[control.field] * 100) + '%' };
        }
        const angle = -135 + 270 * model[control.field];
        let d;
        if (node.id === control.arcId) {
            const end = Math.max(-134.5, angle);
            d = `M${point(-135, 25)}A25 25 0 ${end + 135 > 180 ? 1 : 0} 1 ${point(end, 25)}`;
        } else if (node.id === control.needleId) {
            d = `M${point(angle, 4)}L${point(angle, 11)}`;
        }
        if (d) return { ...node, properties: { ...node.properties, path: { ...node.properties.path, d } } };
    }
    const capturedNote = keyboard && (octaveOffset || model.notes.length) ? keyIdentity(node) : null;
    if (capturedNote !== null) {
        const note = capturedNote + octaveOffset;
        const active = model.notes.includes(note);
        const inRange = inInstrumentRange(note);
        const rangeChanged = inRange !== inInstrumentRange(capturedNote);
        const path = node.properties?.path;
        if (path && (active || (rangeChanged && isWhiteKey(note) && ivoryFill))) {
            const fill = active ? '#e0915a' : inRange ? ivoryFill : '#74747a';
            return { ...node, properties: { ...node.properties, path: { ...path, fill } } };
        }
        if (rangeChanged && !isWhiteKey(note) && !node.id.endsWith(':shape')) {
            node = { ...node, compositing: { ...node.compositing, opacity: inRange ? 1 : 0.55 } };
        }
    }
    if (!node.children.length) return node;
    const pinned = model.pins.length && model.mode === 'easy';
    let children;
    for (let i = 0; i < node.children.length; ++i) {
        const child = node.children[i];
        const omit = pinned && buttonText(child).trim() === 'Pinned Bow position to Easy';
        const next = omit ? null :
            updatePaint(child, model, vibration, control, keyboard, inRangeMap, playingStyle);
        if (!children && next !== child) children = node.children.slice(0, i);
        if (children && !omit) children.push(next);
    }
    return children ? { ...node, children } : node;
}

function hold(model, input, note) {
    if (model.held[input] === note || (note === null && !Object.hasOwn(model.held, input)))
        return model;
    const held = { ...model.held };
    if (note === null) delete held[input];
    else held[input] = note;
    return { ...model, held, notes: [...new Set(Object.values(held))] };
}

function nearestString(value, field) {
    return strings.reduce((best, string, index) =>
        Math.abs(string[field] - value) < Math.abs(strings[best][field] - value) ? index : best, 0);
}

function bowDown(model, event) {
    const point = stagePoint(event);
    if (!point || point.x < geometry.nut || point.x > geometry.bridge + 12 ||
        point.y < stageMinimumY || point.y > stageMaximumY) return model;
    const index = strings.reduce((best, string, index) =>
        Math.abs(stringY(string, point.x) - point.y) <
        Math.abs(stringY(strings[best], point.x) - point.y) ? index : best, 0);
    if (point.x < geometry.bowMin - 10) {
        const pluckId = model.pluckId + 1;
        return { ...model, pluckId, pluck: { index, note: strings[index].note,
            position: clamp((geometry.bridge - point.x) / span, 0.02, 0.5) } };
    }
    return {
        ...hold(model, 'bow', strings[index].note),
        bow: { index, x: clamp(point.x, geometry.bowMin, geometry.bowMax), y: point.y, offset: 0, amplitude: 1.65 },
    };
}

function bowMove(model, event) {
    if (!model.bow) return model;
    const point = stagePoint(event);
    if (!point) return model;
    const dy = point.y - model.bow.y;
    const x = clamp(point.x, geometry.bowMin, geometry.bowMax);
    const travel = model.bow.offset + dy;
    return {
        ...model,
        position: clamp(((geometry.bridge - x) / span - 0.02) / 0.48, 0, 1),
        bow: {
            ...model.bow, x, y: point.y,
            offset: ((travel + 130) % 260 + 260) % 260 - 130,
            amplitude: clamp(model.bow.amplitude * 0.55 + Math.abs(dy) * 0.3, 1.65, 11),
        },
    };
}

function bowUp(model) {
    return model.bow ? { ...hold(model, 'bow', null), bow: null } : model;
}

const moveDial = field => (model, event) => {
    if (model.dragging !== field) return model;
    const next = clamp(model[field] - event.deltaY / 200, 0, 1);
    return next === model[field] ? model : { ...model, [field]: next };
};

const shiftOctave = (model, direction) => ({
    ...model, keyboardBase: clamp(model.keyboardBase + 12 * direction, 24, 60),
});

const actions = {
    soundingNotes: (model, notes) => ({ ...model, soundingNotes: notes }),
    octaveDown: model => shiftOctave(model, -1),
    octaveUp: model => shiftOctave(model, 1),
    endControlDrag: model => model.dragging ? { ...model, dragging: null } : model,
    centerBend: model => ({ ...model, bend: 0.5, dragging: null }),
    moveKeyboardRange: (model, event) => {
        const map = model.pins.length ? pinnedRangeMap : rangeMap;
        if (!map?.width || !Number.isFinite(event.x)) return model;
        const note = 21 + 87 * clamp((event.x - map.x) / map.width, 0, 1);
        return { ...model, keyboardBase: clamp(12 * Math.round((note - 24) / 12), 24, 60) };
    },
    bowPressure: moveDial('pressure'),
    bowPosition: moveDial('position'),
    vibratoDepth: moveDial('vibrato'),
    vibratoSpeed: moveDial('vibratoRate'),
    portamento: moveDial('portamento'),
    bowDown, bowMove, bowUp,
    showEasy: model => ({ ...model, mode: 'easy' }),
    showPro: model => ({ ...model, mode: 'pro' }),
    addControl: model => ({ ...model, mode: 'pro' }),
    keyDown: (model, event) => {
        if (typeof event.key !== 'string' || event.key.length !== 1) return model;
        const key = event.key.toLowerCase();
        if (key === 'z') return shiftOctave(model, -1);
        if (key === 'x') return shiftOctave(model, 1);
        const semitone = typingKeys.indexOf(key);
        return semitone < 0 ? model : hold(model, `key:${key}`, model.keyboardBase + 12 + semitone);
    },
    keyUp: (model, event) => typeof event.key === 'string'
        ? hold(model, `key:${event.key.toLowerCase()}`, null)
        : model,
};
const proDocuments = importedDesign.studioProGroups ?? { Bow: importedDesign.studioPro };
for (const group of Object.keys(proDocuments)) {
    actions[`showProGroup:${group}`] = model => ({ ...model, proGroup: group });
}
function buttonText(node) {
    return node.text ?? (node.children ?? []).map(buttonText).join('');
}
function bindPlayingStyles(node, buttons, bindings) {
    if (node.name === 'button') {
        const label = buttonText(node).trim();
        if (styles.includes(label)) {
            buttons.set(node.id, label);
            const action = `playingStyle:${label}`;
            actions[action] = model => ({ ...model, playingStyle: label });
            bindings.push({ resolvedNodeId: node.id, event: 'press', action });
        }
    }
    for (const child of node.children) bindPlayingStyles(child, buttons, bindings);
}
function bindKeyboard(node, bindings, inKeyboard = false) {
    inKeyboard ||= node.id === 'main/performance-keyboard';
    const octaveAction = octaveActions[node.properties?.attributes?.['aria-label']];
    if (node.name === 'button' && octaveAction) {
        bindings.push({ resolvedNodeId: node.id, event: 'press', action: octaveAction });
    }
    // Bind the imported key group so the bevel and highlight route to the
    // same note as the main path. Browser handlers live on that group too.
    const keyPath = inKeyboard && node.children.find(child => keyIdentity(child) !== null);
    const label = inKeyboard && typeof node.text === 'string' && /^C[2-6]$/.test(node.text);
    const note = keyPath ? keyIdentity(keyPath) : label ? 12 * (Number(node.text[1]) + 1) : null;
    if (note !== null) {
        const input = `pointer:${note}`;
        const press = `noteOn:${note}`;
        const release = `noteOff:${note}`;
        actions[press] = model => hold(model, input, note + model.keyboardBase - capturedBase);
        actions[release] = model => hold(model, input, null);
        bindings.push(
            { resolvedNodeId: node.id, event: 'press', action: press },
            { resolvedNodeId: node.id, event: 'release', action: release },
            { resolvedNodeId: node.id, event: 'cancel', action: release },
        );
        return;
    }
    for (const child of node.children) bindKeyboard(child, bindings, inKeyboard);
}

const presets = presetStrip(actions, [
    { name: 'Amber · Concert Hall', values: { bodySize: 0.8, wood: 0.72, resonance: 0.67, roomMix: 0.26 } },
    { name: 'Clear · Close Studio', values: { bodySize: 0.42, wood: 0.22, resonance: 0.38, roomMix: 0.04 } },
]);

function modeBindings(document, controls, isPro = false) {
    const generated = [...controls];
    const bind = (resolvedNodeId, event, action) =>
        generated.push({ resolvedNodeId, event, action });
    generated.push(...presets.bindings(document));
    for (const event of ['keyDown', 'keyUp']) bind(document.root.id, event, event);
    if (findBounds(document.root, isStage)) {
        const hit = findBounds(document.root, node => node.properties?.browserHitRegion &&
            node.id.startsWith('main/browser-svg-anchor-cello-stage:'));
        const target = hit?.id ?? stageId;
        bind(target, 'press', 'bowDown');
        bind(target, 'drag', 'bowMove');
        bind(target, 'release', 'bowUp');
        bind(target, 'cancel', 'bowUp');
    }
    if (proDocuments.Bow) {
        bind('main/studio-easy', 'press', 'showEasy');
        bind('main/studio-pro', 'press', 'showPro');
        const add = findBounds(document.root, node =>
            node.properties?.attributes?.title === 'Add a control from Pro Studio');
        if (add) bind(add.id, 'press', 'addControl');
    }
    if (isPro) {
        const back = findBounds(document.root, node => node.properties?.attributes?.title === 'Back to Easy');
        if (back) bind(back.id, 'press', 'showEasy');
        const pending = [document.root];
        while (pending.length) {
            const node = pending.pop();
            if (node.name === 'button') {
                const group = buttonText(node).trim();
                if (Object.hasOwn(proDocuments, group))
                    bind(node.id, 'press', `showProGroup:${group}`);
            }
            pending.push(...node.children);
        }
    }
    return { schema: importedBindings.schema, sourceKey: document.source.key,
        revision: document.source.revision, bindings: generated };
}

function bindEasy(document, map, buttons, wheelParts) {
    const bindings = [
        ...importedBindings.bindings.filter(binding => ['bowPressure', 'bowPosition'].includes(binding.action)),
        { resolvedNodeId: 'main/parameter-c2', event: 'drag', action: 'vibratoDepth' },
        { resolvedNodeId: 'main/parameter-c3', event: 'drag', action: 'vibratoSpeed' },
        { resolvedNodeId: 'main/parameter-c4', event: 'drag', action: 'portamento' },
    ];
    for (const [slot, field] of [
        ['c0', 'pressure'], ['c1', 'position'], ['c2', 'vibrato'], ['c3', 'vibratoRate'], ['c4', 'portamento'],
    ]) {
        const node = `main/parameter-${slot}`;
        const action = `beginDial:${field}`;
        actions[action] = model => ({ ...model, dragging: field });
        bindings.push({ resolvedNodeId: node, event: 'press', action });
        for (const event of ['release', 'cancel'])
            bindings.push({ resolvedNodeId: node, event, action: 'endControlDrag' });
    }
    bindPlayingStyles(document.root, buttons, bindings);
    bindKeyboard(document.root, bindings);
    for (const [label, field] of [
        ['Pitch bend wheel', 'bend'], ['Modulation wheel', 'vibrato'], ['Expression pedal', 'expression'],
    ]) {
        const pending = [document.root];
        while (pending.length) {
            const node = pending.pop();
            if (node.properties?.attributes?.['aria-label'] !== label) {
                pending.push(...node.children);
                continue;
            }
            const bounds = findBounds(document.root, candidate => candidate.id === node.id);
            const parts = node.children.filter(child => child.kind === 'view');
            const [fill, thumb] = field === 'expression' ? parts : [null, parts[0]];
            if (fill) wheelParts.set(fill.id, { field, height: bounds.height, fill: true });
            wheelParts.set(thumb.id, { field, height: bounds.height });
            const action = `${wheelParts === pinnedWheelParts ? 'pinned' : 'easy'}Wheel:${field}`;
            actions[action] = (model, event) => model.dragging === action && Number.isFinite(event.y)
                ? { ...model, [field]: clamp(1 - (event.y - bounds.y) / bounds.height, 0, 1) } : model;
            const begin = `${action}:begin`;
            actions[begin] = (model, event) => actions[action]({ ...model, dragging: action }, event);
            bindings.push({ resolvedNodeId: node.id, event: 'press', action: begin });
            bindings.push({ resolvedNodeId: node.id, event: 'drag', action });
            for (const event of ['release', 'cancel']) bindings.push({
                resolvedNodeId: node.id, event, action: field === 'bend' ? 'centerBend' : 'endControlDrag',
            });
            break;
        }
    }
    if (map) bindings.push({ resolvedNodeId: map.id, event: 'press', action: 'moveKeyboardRange' });
    return modeBindings(document, bindings);
}
const easyBindings = bindEasy(importedDesign, rangeMap, styleButtons, easyWheelParts);
const pinnedBindings = pinnedEasy && bindEasy(pinnedEasy, pinnedRangeMap, pinnedStyleButtons, pinnedWheelParts);
const proBindings = Object.fromEntries(Object.entries(proDocuments)
    .filter(([, document]) => document)
    .map(([group, document]) => [group, modeBindings(document, [], true)]));
const visible = node => node.children.filter(child =>
    child.properties?.layout?.display !== 'none');
const engineProFields = {
    'Bow|Bow position': 'position',
    'Bow|Bow speed': 'bowSpeed',
    'Bow|Rosin grip': 'rosinGrip',
    'Bow|Bow width': 'bowWidth',
    'Bow|Bow change noise': 'bowChangeNoise',
    'Bow|Attack': 'bowAttack',
    'Strings|Finger noise': 'fingerNoise',
    'Strings|Stiffness': 'stiffness',
    'Strings|Sympathetic ring': 'sympatheticRing',
    'Strings|String damping': 'damping',
    'Strings|Tuning': 'tuning',
    'Body|Body size': 'bodySize',
    'Body|Wood': 'wood',
    'Body|Tone': 'tone',
    'Body|Resonance': 'resonance',
    'Body|Wolf tone': 'wolfTone',
    'Space|Room': 'roomMix',
    'Space|Early reflections': 'roomEarly',
    'Space|Tail': 'roomTail',
    'Space|Distance': 'pickupDistance',
    'Space|Stereo width': 'stereoWidth',
    'Space|Output level': 'outputLevel',
};
for (const [group, document] of Object.entries(proDocuments)) {
    if (!document) continue;
    const parts = new Map();
    proSliderParts.set(group, parts);
    const pending = [{ node: document.root, x: 0 }];
    let rows = 0;
    while (pending.length) {
        const { node, x: parentX } = pending.pop();
        const x = parentX + (node.properties?.layout?.x ?? 0);
        const children = visible(node);
        if (children.length !== 4 || children[3].properties?.attributes?.['aria-label'] !== 'Pin to Easy') {
            for (const child of children) pending.push({ node: child, x });
            continue;
        }
        rows++;
        const [name, slider, value, pin] = children;
        const key = group + '|' + buttonText(name).trim();
        const field = engineProFields[key];
        if (!field) throw new Error(`No processor parameter for Pro Studio slider: ${key}`);
        const [track] = visible(slider);
        const [fill, thumb] = visible(track);
        const [label] = visible(visible(value)[0]);
        const layout = slider.properties.layout;
        for (const [part, target] of [['fill', fill], ['thumb', thumb], ['label', label]]) {
            parts.set(target.id, { field, key, part, trackWidth: layout.width });
        }
        const title = buttonText(name).trim();
        proControls.set(key, { field, title });
        if (pinnedEasy) {
            const pinAction = `togglePin:${key}`;
            actions[pinAction] = model => {
                if (model.pins.includes(key)) return { ...model, pins: model.pins.filter(pin => pin !== key) };
                return model.pins.length < 3 ? { ...model, pins: [...model.pins, key] } : model;
            };
            actions[`pinnedDial:${key}`] = (model, event) => {
                if (model.dragging !== key) return model;
                const current = model[field];
                const next = clamp(current - event.deltaY / 200, 0, 1);
                return { ...model, [field]: next };
            };
            actions[`beginPinnedDial:${key}`] = model => ({ ...model, dragging: key });
            parts.set(pin.id, { field, key, part: 'pin', trackWidth: 0 });
            proBindings[group].bindings.push({
                resolvedNodeId: pin.id, event: 'press', action: pinAction,
            });
        }
        const action = `proSlider:${key}`;
        actions[action] = (model, event) => {
            if (model.dragging !== key || !Number.isFinite(event.x)) return model;
            const position = clamp((event.x - x - (layout.x ?? 0)) / layout.width, 0, 1);
            return { ...model, [field]: position };
        };
        const begin = `${action}:begin`;
        actions[begin] = (model, event) => actions[action]({ ...model, dragging: key }, event);
        proBindings[group].bindings.push(
            { resolvedNodeId: slider.id, event: 'press', action: begin },
            { resolvedNodeId: slider.id, event: 'drag', action },
            { resolvedNodeId: slider.id, event: 'release', action: 'endControlDrag' },
            { resolvedNodeId: slider.id, event: 'cancel', action: 'endControlDrag' },
        );
    }
    if (!rows) throw new Error(`Missing Pro Studio slider rows: ${group}`);
}
const actionNames = Object.fromEntries(Object.keys(actions).map(name => [name, name]));

const pinnedId = (key, templateId) => key === 'Bow|Bow position'
    ? templateId : `pin/${encodeURIComponent(key)}/${templateId}`;
const withLayout = (node, fields) => ({
    ...node, properties: { ...node.properties, layout: { ...node.properties.layout, ...fields } },
});

function pinnedDial(template, key, offset, model) {
    const { field, title } = proControls.get(key);
    const value = model[field];
    const angle = Math.max(-134.5, -135 + 270 * value);
    function clone(node) {
        const { identity, ...visual } = node;
        let result = { ...visual, id: pinnedId(key, node.id), children: node.children.map(clone) };
        const original = 'Bow-Bow-position';
        const dial = `dial-${original}`;
        let d;
        if (node.id === svgPath(dial, `indicator-arc-${original}`)) {
            d = `M${point(-135, 25)}A25 25 0 ${angle + 135 > 180 ? 1 : 0} 1 ${point(angle, 25)}`;
        } else if (node.id === svgPath(dial, `indicator-needle-${original}`)) {
            d = `M${point(angle, 4)}L${point(angle, 11)}`;
        }
        if (d) result.properties = { ...node.properties, path: { ...node.properties.path, d } };
        if (node.text === 'Bow position' || node.text === 'near bridge') {
            const text = node.text === 'Bow position' ? title : proLabel(field, value);
            const width = node.properties.layout.width;
            result = withLayout({ ...result, text }, { x: (width - 96) / 2, width: 96 });
            result.properties.text = { ...result.properties.text, textAlign: 'center' };
        }
        return result;
    }
    return withLayout(clone(template), { x: template.properties.layout.x + offset });
}

function resizePlayingStyle(node, delta) {
    const strip = node.children.find(child => child.children.some(button => pinnedStyleButtons.has(button.id)));
    if (!strip) return node;
    const buttons = strip.children.filter(button => pinnedStyleButtons.has(button.id));
    const share = delta / buttons.length;
    const next = { ...strip, children: strip.children.map(button => {
        const index = buttons.indexOf(button);
        if (index < 0) return button;
        const layout = button.properties.layout;
        return withLayout({ ...button, children: button.children.map(child => {
            const box = child.properties?.layout;
            return Number.isFinite(box?.x) ? withLayout(child, { x: box.x - share / 2 }) : child;
        }) }, { x: layout.x - index * share, width: layout.width - share });
    }) };
    return { ...node, children: node.children.map(child => child === strip
        ? withLayout(next, { width: strip.properties.layout.width - delta })
        : Number.isFinite(child.properties?.layout?.width)
            ? withLayout(child, { width: child.properties.layout.width - delta }) : child) };
}

function layoutPinnedDials(node, model) {
    const template = node.children.find(child => child.id === pinnedDialId);
    if (!template) {
        if (node.children.length === 0) return node;
        const children = node.children.map(child => layoutPinnedDials(child, model));
        // Keep unmodified DesignIR nodes eligible for Vellum's retained caches.
        return children.some((child, index) => child !== node.children[index])
            ? { ...node, children } : node;
    }
    const add = node.children.find(child => child.properties?.attributes?.title === 'Add a control from Pro Studio');
    const exhausted = model.pins.length === 3;
    const step = add.properties.layout.x - template.properties.layout.x;
    const delta = (model.pins.length - 1) * step - (exhausted ? add.properties.layout.width + 4 : 0);
    return { ...node, children: node.children.flatMap(child => {
        if (child === template) return model.pins.map((key, index) => pinnedDial(template, key, index * step, model));
        if (child === add && exhausted) return [];
        const layout = child.properties?.layout;
        if (!Number.isFinite(layout?.x) || layout.x < add.properties.layout.x) return [child];
        const style = resizePlayingStyle(child, delta);
        return [withLayout(style, {
            x: layout.x + delta,
            width: style === child ? layout.width : layout.width - delta,
        })];
    }) };
}

function Studio({ model }) {
    const [time, setTime] = useState(0);
    const [hiddenPluck, setHiddenPluck] = useState(0);
    const pluckVisible = model.pluck && model.pluckId !== hiddenPluck;
    const visualNotes = model.soundingNotes?.length
        ? [...new Set([...model.notes, ...model.soundingNotes])] : model.notes;
    const playing = visualNotes.length > 0 || Boolean(pluckVisible);
    useEffect(() => {
        if (!model.pluck) return undefined;
        const timer = setTimeout(() => setHiddenPluck(model.pluckId), 120);
        return () => clearTimeout(timer);
    }, [model.pluckId]);
    useEffect(() => {
        if (!playing) return undefined;
        let timer;
        const tick = () => {
            setTime(Date.now());
            timer = setTimeout(tick, 16);
        };
        timer = setTimeout(tick, 16);
        return () => clearTimeout(timer);
    }, [playing]);
    const pro = model.mode === 'pro' && proDocuments[model.proGroup];
    const pinned = !pro && model.pins.length > 0 && pinnedEasy;
    const document = pro || pinned || importedDesign;
    const pluck = pluckVisible ? model.pluck : null;
    const vibration = [];
    if (playing) {
        const active = model.bow
            ? [model.bow.index] : visualNotes.map(note => nearestString(note, 'note'));
        if (!model.bow && pluck) active.push(pluck.index);
        const amplitude = model.bow?.amplitude ?? 3;
        for (const index of new Set(active)) {
            vibration[index] = {
                amplitude,
                d: stringPath(index, amplitude, time + (pluck?.index === index ? 17 : 0)),
            };
        }
    }
    const scene = useMemo(() => {
        const header = document.instrumentHeader;
        if (!header || !model.profileTitle) return document.root;
        function updateHeader(node) {
            if (node.id === header.id)
                return withLayout({ ...node, text: model.profileTitle }, { width: model.profileTitleWidth });
            if (node.id === header.familyId)
                return withLayout(node, { x: model.profileTitleWidth - header.width });
            if (node.children.length === 0) return node;
            const children = node.children.map(updateHeader);
            return children.some((child, index) => child !== node.children[index])
                ? { ...node, children } : node;
        }
        return updateHeader(document.root);
    }, [document, model.profileTitle, model.profileTitleWidth]);
    const painted = updatePaint(scene, visualNotes === model.notes ? model : { ...model, notes: visualNotes }, vibration);
    const root = withLayout(pinned ? layoutPinnedDials(painted, model) : painted,
        { width: 1280, height: 800 });
    const bindings = pro ? proBindings[model.proGroup] : pinned ? {
        ...pinnedBindings,
        bindings: [
            ...pinnedBindings.bindings.filter(binding => model.pins.length < 3 || binding.action !== 'addControl'),
            ...model.pins.flatMap(key => [
                { resolvedNodeId: pinnedId(key, pinnedDialId), event: 'press', action: `beginPinnedDial:${key}` },
                { resolvedNodeId: pinnedId(key, pinnedDialId), event: 'drag', action: `pinnedDial:${key}` },
                ...['release', 'cancel'].map(event => ({
                    resolvedNodeId: pinnedId(key, pinnedDialId), event, action: 'endControlDrag',
                })),
            ]),
        ],
    } : easyBindings;
    return Design({
        document: { ...document, root },
        bindings,
        actions: actionNames,
    });
}

mount(createApp({
    id: 'physical-studio-cello',
    stateVersion: '1',
    initialState: { instrument: geometry.instrument,
        ...(geometry.separateStringShadow && { stageContacts: stageContacts() }), mode: 'easy', proGroup: 'Bow', pins: [], outputLevel: 0.8, tuning: 0.5, tone: 0.55, bowSpeed: 0.48, rosinGrip: 0.8, bowAttack: 0.3, bowWidth: 0.5, bowChangeNoise: 0.22, pickupDistance: 0.35, stereoWidth: 0.6, roomMix: 0, roomEarly: 0.4, roomTail: 0.5, sympatheticRing: 0, stiffness: 0, fingerNoise: 0, bodySize: 0.6, wood: 0.45, resonance: 0.55, wolfTone: 0.1, playingStyle: 'Arco', keyboardBase: capturedBase, pressure: 0.55, position: 0.4, damping: 0.25, vibrato: 0.35, vibratoRate: 0.5, portamento: 0.2, bend: 0.5, expression: 0.6, dragging: null, held: {}, notes: [], bow: null, pluck: null, pluckId: 0 },
    actions,
    render: model => <Studio model={model} />,
}));
