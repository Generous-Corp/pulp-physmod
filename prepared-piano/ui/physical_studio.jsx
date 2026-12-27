import { segmentPainter, selectedPin } from '../../ui/imported_control_paint.mjs';
import { presetStrip } from '../../ui/preset_strip.mjs';
import { createApp, Design, mount, useEffect, useState } from '@vellum/ui';
import { importedDesign } from '@vellum/imported';

const courses = [36, 38, 41, 43, 45, 48, 50, 53, 55, 57, 60, 62];
const materials = { Bolt: 0, Rubber: 1, Screw: 2, Felt: 1, None: 3 };
const paintMaterial = segmentPainter(importedDesign.root, Object.keys(materials));
const preparations = [
    { course: 1, position: 0.30, material: 'Bolt' }, { course: 3, position: 0.45, material: 'Rubber' },
    { course: 5, position: 0.28, material: 'Screw' }, { course: 6, position: 0.40, material: 'Bolt' },
    { course: 8, position: 0.55, material: 'Rubber' }, { course: 10, position: 0.50, material: 'Felt' },
].map(prep => ({ ...prep, note: courses[prep.course], type: materials[prep.material] }));
const base = 36;
const dials = {
    c0: { field: 'hammer', initial: 0.7, label: 'Firm' },
    c1: { field: 'strength', initial: 0.64, label: '64%' },
    c2: { field: 'sympathetic', initial: 0.45, label: '45%' },
    c3: { field: 'softPedal', initial: 0, label: 'Up' },
    c4: { field: 'lid', initial: 0.8, label: 'Open' },
};
const start = 120;
const end = course => 690 - 32 * course;
const height = course => 70 + 22 * course;
const positionX = prep => start + prep.position * (end(prep.course) - start);
const clamp = (value, low, high) => Math.max(low, Math.min(high, value));
const stageId = 'main/piano-stage';
const proGroups = importedDesign.studioProGroups;
const pinnedEasy = importedDesign.studioPinnedEasy;
const rangeLabel = 'Keyboard range map: click to move the keyboard';
const octaveButtons = { 'Octave down': 'octaveDown', 'Octave up': 'octaveUp' };
const walk = node => [node, ...node.children.flatMap(walk)];
function boundsFor(node, id, x = 0, y = 0) {
    const layout = node.properties?.layout ?? {};
    x += layout.x ?? 0;
    y += layout.y ?? 0;
    if (node.id === id) return { ...layout, x, y };
    for (const child of node.children) {
        const found = boundsFor(child, id, x, y);
        if (found) return found;
    }
}
const stage = boundsFor(importedDesign.root, stageId);
if (!stage?.width || !stage?.height) throw new Error('Imported piano has no playable stage');
const point = event => ({
    x: (event.x - stage.x) * 772 / stage.width,
    y: (event.y - stage.y) * 400 / stage.height,
});
const setBase = (model, next) => ({ ...model, base: clamp(next, 24, 60) });
const rangeBounds = new Map();
const pedalBounds = new Map();
const pedalPaint = new Map();
const wheelPaint = new Map();
const play = (model, note) => ({ ...model, note, strike: model.strike + 1 });
const actions = {
    showEasy: model => ({ ...model, inPro: false, dial: null }),
    showPro: model => ({ ...model, inPro: true, dial: null }),
    releaseDial: model => ({ ...model, dial: null }),
    centerBend: model => ({ ...model, dial: null, bend: 0.5 }),
    stageDown(model, event) {
        const { x, y } = point(event);
        const course = Math.round((y - 70) / 22);
        if (course < 0 || course >= courses.length || x <= 110 || x >= end(course)) return model;
        if (model.armed) {
            const material = model.material;
            const next = model.preparations.filter(prep => prep.course !== course);
            if (material !== 'None')
                next.push({ course, note: courses[course], material, type: materials[material],
                    position: clamp((x - start) / (end(course) - start), 0.08, 0.92) });
            return play({ ...model, armed: false, preparations: next }, courses[course]);
        }
        const index = model.preparations.findIndex(prep =>
            Math.abs(x - positionX(prep)) < 14 && Math.abs(y - height(prep.course)) < 12);
        if (index >= 0) return { ...model, dragging: index };
        return play(model, courses[course]);
    },
    stageMove(model, event) {
        if (model.dragging === null) return model;
        const { x } = point(event);
        if (!Number.isFinite(x)) return model;
        return { ...model, preparations: model.preparations.map((prep, index) => index === model.dragging
            ? { ...prep, position: clamp((x - start) / (end(prep.course) - start), 0.08, 0.92) }
            : prep) };
    },
    stageUp(model) {
        if (model.dragging === null) return model;
        return play({ ...model, dragging: null }, courses[model.preparations[model.dragging].course]);
    },
    stageCancel: model => ({ ...model, dragging: null }),
    octaveDown: model => setBase(model, model.base - 12),
    octaveUp: model => setBase(model, model.base + 12),
    moveRange(model, { x }) {
        const bounds = rangeBounds.get(model.pins.length ? pinnedEasy : importedDesign);
        if (!bounds || !Number.isFinite(x)) return model;
        const note = 21 + 87 * clamp((x - bounds.x) / bounds.width, 0, 1);
        return setBase(model, 12 * Math.round((note - 24) / 12));
    },
    releaseKey: model => ({ ...model, pointerNote: null }),
    beginPedal: (model, event) => movePedal({ ...model, dial: 'pedal' }, event),
    movePedal,
    keyDown(model, { key }) {
        if (typeof key !== 'string' || key.length !== 1) return model;
        key = key.toLowerCase();
        if (key === 'z' || key === 'x') {
            if (model.keys.includes(key)) return model;
            return setBase({ ...model, keys: [...model.keys, key] }, model.base + (key === 'x' ? 12 : -12));
        }
        const index = 'awsedftgyhujkolp;'.indexOf(key);
        if (index < 0 || model.keys.includes(key)) return model;
        const note = model.base + 12 + index;
        return play({ ...model, keys: [...model.keys, key], keyNotes: { ...model.keyNotes, [key]: note } }, note);
    },
    keyUp(model, { key }) {
        if (typeof key !== 'string') return model;
        key = key.toLowerCase();
        const keyNotes = { ...model.keyNotes };
        delete keyNotes[key];
        return { ...model, keys: model.keys.filter(item => item !== key), keyNotes };
    },
};
function movePedal(model, { y }) {
    const bounds = pedalBounds.get(model.pins.length ? pinnedEasy : importedDesign);
    if (model.dial !== 'pedal' || !bounds || !Number.isFinite(y)) return model;
    return { ...model, sustain: clamp(1 - (y - bounds.y) / bounds.height, 0, 1) };
}

const bindings = [];
const bind = (resolvedNodeId, event, action) => bindings.push({ resolvedNodeId, event, action });
const hitRegion = 'main/browser-svg-anchor-piano-stage:hit-region';
for (const [event, action] of [['press', 'stageDown'], ['drag', 'stageMove'], ['release', 'stageUp'], ['cancel', 'stageCancel']])
    bind(hitRegion, event, action);
bind(importedDesign.root.id, 'keyDown', 'keyDown');
bind(importedDesign.root.id, 'keyUp', 'keyUp');
function noteIdentity(node) {
    const match = /^main\/browser-svg-anchor-performance-keyboard:\d+_note-(\d+)(?::shape)?$/.exec(node.id);
    return match ? Number(match[1]) : null;
}
function bindKeys(nodes, bindKey) {
    for (const node of nodes) {
        const path = node.children.find(child => child.kind === 'path' && noteIdentity(child) !== null);
        if (!path) continue;
        const note = noteIdentity(path);
        const action = 'playKey:' + note;
        actions[action] = model => {
            const pointerNote = note + model.base - base;
            return play({ ...model, pointerNote }, pointerNote);
        };
        bindKey(node.id, 'press', action);
        bindKey(node.id, 'release', 'releaseKey');
        bindKey(node.id, 'cancel', 'releaseKey');
    }
}

const shown = node => node.children.filter(child => child.properties?.layout?.display !== 'none');
const sliderParts = new Map();
const sliderBindings = new Map();
const pinLabels = new Map();
const pinnedDialId = 'main/parameter-Hammer-Hammer-hardness';
const addControlTitle = 'Add a control from Pro Studio';
const pinnedAddControl = walk(pinnedEasy.root).find(node => node.properties?.attributes?.title === addControlTitle).id;
const pinnedId = (field, id) => field === 'hammer' ? id : `pin/${field}/${id}`;
const sliderRows = {
    Hammer: { 'Hammer hardness': 'hammer', 'Strike point': 'strikePoint', 'Key noise': 'keyNoise', 'Velocity curve': 'velocityCurve' },
    Preparations: { 'Bolt mass': 'boltMass', Rattle: 'rattle', 'Rubber damping': 'rubberDamping', 'Mix with open': 'openMix' },
    Strings: { Inharmonicity: 'inharmonicity', 'Sustain pedal': 'sustain', 'Unison detune': 'unisonDetune', Duplex: 'duplex' },
    Space: { 'Mic distance': 'micDistance', 'Stereo width': 'stereoWidth', Room: 'room', Tail: 'tail', Lid: 'lid' },
};
for (const [group, rows] of Object.entries(sliderRows)) {
    const document = proGroups[group];
    const parts = new Map();
    const bindings = [];
    sliderParts.set(group, parts);
    sliderBindings.set(document, bindings);
    for (const [label, field] of Object.entries(rows)) {
        const row = walk(document.root).find(node =>
            node.children.some(child => child.properties?.attributes?.['data-studio-pin'] === label));
        const [, track, valueColumn, pin] = shown(row);
        const [fill, thumb] = shown(shown(track)[0]);
        const value = shown(shown(valueColumn)[0])[0];
        const bounds = boundsFor(document.root, track.id);
        if (!(bounds?.width > 0)) throw new Error('Imported slider has no width: ' + label);
        for (const [node, part] of [[fill, 'fill'], [thumb, 'thumb'], [value, 'value']])
            parts.set(node.id, { part, field, width: bounds.width });
        const down = 'beginHammerSlider:' + field;
        const move = 'moveHammerSlider:' + field;
        const dial = 'slider:' + field;
        actions[move] = (model, { x }) => model.dial === dial && Number.isFinite(x)
            ? { ...model, [field]: clamp((x - bounds.x) / bounds.width, 0, 1) }
            : model;
        actions[down] = (model, event) => actions[move]({ ...model, dial }, event);
        for (const [event, action] of [['press', down], ['drag', move], ['release', 'releaseDial'], ['cancel', 'releaseDial']])
            bindings.push({ resolvedNodeId: track.id, event, action });
        pinLabels.set(field, label);
        parts.set(pin.id, { part: 'pin', field, selected: selectedPin(pin, fill) });
        const toggle = 'togglePin:' + field;
        actions[toggle] = model => ({ ...model, dial: null, pins: model.pins.includes(field)
            ? model.pins.filter(pin => pin !== field)
            : model.pins.length < 3 ? [...model.pins, field] : model.pins });
        bindings.push({ resolvedNodeId: pin.id, event: 'press', action: toggle });
    }
}

for (const field of new Set([...Object.values(dials).map(dial => dial.field), ...pinLabels.keys()])) {
    const down = 'beginDial:' + field;
    const move = 'moveDial:' + field;
    actions[down] = model => ({ ...model, dial: field });
    actions[move] = (model, { deltaY }) => model.dial === field && Number.isFinite(deltaY)
        ? { ...model, [field]: clamp(model[field] - deltaY / 200, 0, 1) }
        : model;
}
for (const [slot, { field }] of Object.entries(dials)) {
    const id = 'main/parameter-' + slot;
    bind(id, 'press', 'beginDial:' + field);
    bind(id, 'drag', 'moveDial:' + field);
    bind(id, 'release', 'releaseDial');
    bind(id, 'cancel', 'releaseDial');
}
bind('main/studio-easy', 'press', 'showEasy');
bind('main/studio-pro', 'press', 'showPro');
const generated = new Map();
const presets = presetStrip(actions, [
    { name: 'Glass · Bright Chamber', values: { hammer: 0.82, room: 0.55, sympathetic: 0.62 } },
    { name: 'Felt · Close Studio', values: { hammer: 0.21, room: 0.08, sympathetic: 0.18 } },
]);
const preparationArtwork = new Map();
const prepId = /^main\/browser-svg-anchor-piano-stage:\d+_preparation-(\d+)$/;
for (const document of [importedDesign, pinnedEasy, ...Object.values(proGroups)]) {
    const nodes = walk(document.root);
    const ids = new Set(nodes.map(node => node.id));
    const scoped = bindings.filter(binding => ids.has(binding.resolvedNodeId));
    scoped.push(...(sliderBindings.get(document) ?? []));
    bindKeys(nodes, (resolvedNodeId, event, action) => scoped.push({ resolvedNodeId, event, action }));
    const templates = new Map();
    for (const node of nodes) {
        const match = prepId.exec(node.id);
        if (match) {
            const original = preparations[Number(match[1])];
            templates.set(original.material, { node, original });
        }
        if (node.properties?.tagName === 'button') {
            const text = walk(node).find(child => Object.hasOwn(materials, child.text))?.text;
            if (text) {
                const action = 'prepare:' + text;
                actions[action] = model => ({ ...model, material: text, armed: true });
                scoped.push({ resolvedNodeId: node.id, event: 'press', action });
            }
        }
        const attributes = node.properties?.attributes;
        const group = attributes?.['data-studio-group'];
        const label = attributes?.['aria-label'];
        if (label === rangeLabel) {
            const bounds = boundsFor(document.root, node.id);
            if (bounds?.width > 0) {
                rangeBounds.set(document, bounds);
                scoped.push({ resolvedNodeId: node.id, event: 'press', action: 'moveRange' });
            }
        } else if (Object.hasOwn(octaveButtons, label)) {
            scoped.push({ resolvedNodeId: node.id, event: 'press', action: octaveButtons[label] });
        } else if (group && Object.hasOwn(proGroups, group)) {
            const action = 'showProGroup:' + group;
            actions[action] = model => ({ ...model, group, dial: null });
            scoped.push({ resolvedNodeId: node.id, event: 'press', action });
        } else if (attributes?.title === 'Back to Easy' || attributes?.title === 'Add a control from Pro Studio') {
            const action = attributes.title === 'Back to Easy' ? 'showEasy' : 'showPro';
            scoped.push({ resolvedNodeId: node.id, event: 'press', action });
        }
    }
    const pedal = nodes.find(node => node.properties?.attributes?.['aria-label'] === 'Sustain pedal');
    if (pedal) {
        const bounds = boundsFor(document.root, pedal.id);
        const [fill, marker] = shown(pedal);
        if (bounds?.height > 0 && fill && marker) {
            pedalBounds.set(document, bounds);
            pedalPaint.set(document, { fill: fill.id, marker: marker.id, height: bounds.height });
            for (const [event, action] of [['press', 'beginPedal'], ['drag', 'movePedal'], ['release', 'releaseDial'], ['cancel', 'releaseDial']])
                scoped.push({ resolvedNodeId: pedal.id, event, action });
        }
    }
    const wheels = new Map();
    for (const [label, field] of [['Pitch bend wheel', 'bend'], ['Modulation wheel', 'modulation']]) {
        const node = nodes.find(node => node.properties?.attributes?.['aria-label'] === label);
        if (!node) continue;
        const bounds = boundsFor(document.root, node.id);
        const marker = shown(node).find(child => child.kind === 'view');
        if (!(bounds?.height > 0) || !marker) throw new Error('Missing wheel geometry: ' + label);
        wheels.set(marker.id, { field, height: bounds.height });
        const move = document.source.key + ':wheel:' + field + (document === pinnedEasy ? ':pinned' : '');
        const begin = move + ':begin';
        actions[move] = (model, { y }) => model.dial === move && Number.isFinite(y)
            ? { ...model, [field]: clamp(1 - (y - bounds.y) / bounds.height, 0, 1) } : model;
        actions[begin] = (model, event) => actions[move]({ ...model, dial: move }, event);
        for (const [event, action] of [['press', begin], ['drag', move],
            ['release', field === 'bend' ? 'centerBend' : 'releaseDial'],
            ['cancel', field === 'bend' ? 'centerBend' : 'releaseDial']])
            scoped.push({ resolvedNodeId: node.id, event, action });
    }
    wheelPaint.set(document, wheels);
    preparationArtwork.set(document, templates);
    generated.set(document, { schema: 'vellum.generated-bindings.v1', sourceKey: document.source.key,
        revision: document.source.revision, bindings: [...scoped, ...presets.bindings(document)] });
}
const named = Object.fromEntries(Object.keys(actions).map(name => [name, name]));

const lidLabel = value => value < 0.05 ? 'Closed' : value >= 0.8 ? 'Open' : Math.round(value * 100) + '%';

function dialPoint(angle, radius) {
    const radians = (angle - 90) * Math.PI / 180;
    return [28 + radius * Math.cos(radians), 28 + radius * Math.sin(radians)]
        .map(value => value.toFixed(1)).join(' ');
}

function repaint(node, model, playing, artwork, dial = null, keyboard = false, range = false) {
    node = presets.paint(node, model);
    keyboard ||= node.id === 'main/performance-keyboard';
    range ||= node.properties?.attributes?.['aria-label'] === rangeLabel;
    const pedal = pedalPaint.get(model.pins.length ? pinnedEasy : importedDesign);
    if (!model.inPro && pedal && (node.id === pedal.fill || node.id === pedal.marker)) {
        const layout = { ...node.properties.layout };
        const height = (pedal.height - 2) * model.sustain;
        layout.y = pedal.height - 1 - height - (node.id === pedal.marker ? layout.height / 2 : 0);
        if (node.id === pedal.fill) layout.height = height;
        return { ...node, properties: { ...node.properties, layout } };
    }
    const wheel = !model.inPro && wheelPaint.get(model.pins.length ? pinnedEasy : importedDesign)?.get(node.id);
    if (wheel) {
        const value = model[wheel.field];
        const initial = wheel.field === 'bend' ? 0.5 : 0;
        if (value !== initial) {
            const fraction = wheel.field === 'bend' ? 0.9 - 0.8 * value : 0.88 - 0.76 * value;
            return withLayout(node, { y: 1 + (wheel.height - 2) * fraction - node.properties.layout.height / 2 });
        }
    }
    const offset = model.base - base;
    if (offset && range && node.properties?.path?.stroke?.toLowerCase() === '#f5f5f7') {
        const x = offset * 840 / 87;
        return { ...node, properties: { ...node.properties,
            paint: { ...node.properties.paint, transform: `matrix(1, 0, 0, 1, ${x}, 0)` } } };
    }
    if (offset && typeof node.text === 'string') {
        if (keyboard && /^C[1-8]$/.test(node.text))
            return { ...node, text: 'C' + (Number(node.text[1]) + offset / 12) };
        if (/^C[1-8]–C[1-8] · /.test(node.text)) {
            const first = model.base / 12 - 1;
            const region = model.base === 60 ? 'below' : 'both ways';
            return { ...node, text: `C${first}–C${first + 4} · more notes ${region} · Z X octave · A–K play` };
        }
    }
    if (model.inPro && node.children[0]?.text?.startsWith('Pin a control to keep it on the Easy screen')) {
        const layout = node.properties.layout;
        const width = Math.max(layout.width, 328);
        const label = withLayout({ ...node.children[0],
            text: `Pin a control to keep it on the Easy screen · ${model.pins.length} of 3 pinned` }, { width });
        label.properties.text = { ...label.properties.text, textAlign: 'right' };
        return withLayout({ ...node, children: [label] }, { width, x: layout.x + layout.width - width });
    }
    const slot = /^main\/parameter-(c[0-4])$/.exec(node.id);
    if (!model.inPro && slot) dial = dials[slot[1]];
    if (dial && model[dial.field] !== dial.initial) {
        const value = model[dial.field];
        if (node.text === dial.label) {
            const text = dial.field === 'lid' ? lidLabel(value)
                : dial.field === 'softPedal' && value === 1 ? 'Down' : Math.round(value * 100) + '%';
            return { ...node, text };
        }
        const angle = -135 + 270 * value;
        const arcEnd = Math.max(-134.5, angle);
        let d;
        if (/_indicator-arc-(c[0-4]|Hammer-Hammer-hardness)$/.test(node.id))
            d = `M${dialPoint(-135, 25)}A25 25 0 ${arcEnd > 45 ? 1 : 0} 1 ${dialPoint(arcEnd, 25)}`;
        if (/_indicator-needle-(c[0-4]|Hammer-Hammer-hardness)$/.test(node.id))
            d = `M${dialPoint(angle, 4)}L${dialPoint(angle, 11)}`;
        if (d) return { ...node, properties: { ...node.properties, path: { ...node.properties.path, d } } };
    }
    const slider = model.inPro ? sliderParts.get(model.group)?.get(node.id) : null;
    if (slider) {
        const { part, field, width } = slider;
        const value = model[field];
        if (part === 'value') {
            const label = field === 'strikePoint' ? Math.round((0.03 + value * 0.3) * 100) + '%'
                : field === 'micDistance' ? (0.3 + 2.25 * value).toFixed(1) + ' m'
                    : field === 'tail' ? (0.25 + 3 * value).toFixed(1) + ' s'
                    : field === 'lid' ? lidLabel(value)
                    : field === 'unisonDetune' ? Math.round(10 * value) + ' ct'
                    : field === 'sustain' ? (value >= 0.5 ? 'Down' : 'Up')
                    : field === 'boltMass' ? Math.round(value * 18 / 0.55) + ' g'
                    : field === 'velocityCurve' && value === 0.5 ? 'Even' : Math.round(value * 100) + '%';
            return { ...node, text: label };
        }
        if (part === 'pin') return model.pins.includes(field) ? slider.selected : node;
        if (part === 'fill' || part === 'thumb') {
            const layout = { ...node.properties.layout };
            if (part === 'fill') layout.width = value * width;
            else layout.x = value * width - layout.width / 2;
            return { ...node, properties: { ...node.properties, layout } };
        }
    }
    if (node.properties?.tagName === 'button') {
        const material = walk(node).find(child => Object.hasOwn(materials, child.text))?.text;
        if (material) return paintMaterial(node, material === model.material);
    }
    const firstPrep = node.children.findIndex(child => prepId.test(child.id));
    if (firstPrep >= 0) {
        const next = node.children.filter(child => !prepId.test(child.id));
        next.splice(firstPrep, 0, ...model.preparations.map(prep => {
            const existingIndex = preparations.findIndex(item => item.course === prep.course && item.material === prep.material);
            const existing = node.children.find(child => prepId.exec(child.id)?.[1] === String(existingIndex));
            const source = existing ? { node: existing, original: preparations[existingIndex] } : artwork.get(prep.material);
            if (!source) throw new Error('Missing imported material artwork: ' + prep.material);
            const x = positionX(prep) - positionX(source.original);
            const y = height(prep.course) - height(source.original.course);
            const clone = child => {
                const { identity, ...visual } = child;
                return { ...visual, id: `piano-prep-${prep.course}/${child.id}`, children: child.children.map(clone) };
            };
            const result = existing ?? clone(source.node);
            if (x === 0 && y === 0) return result;
            return { ...result, properties: { ...result.properties, paint: {
                ...result.properties.paint, transform: `matrix(1, 0, 0, 1, ${x}, ${y})`,
            } } };
        }));
        return { ...node, children: next.map(child => repaint(child, model, playing, artwork, dial, keyboard, range)) };
    }
    const course = /^main\/browser-svg-anchor-piano-stage:\d+_course-(\d+)$/.exec(node.id);
    const key = noteIdentity(node);
    if (node.kind === 'path') {
        const paint = course && courses[Number(course[1])] === playing.flash ? { stroke: '#FFFFFF' }
            : key !== null && playing.keys.has(key + model.base - base) ? { fill: '#E07ABF' } : null;
        if (paint) return { ...node, properties: { ...node.properties, path: { ...node.properties.path, ...paint } } };
    }
    if (!node.children.length) return node;
    return { ...node, children: node.children.map(child => repaint(child, model, playing, artwork, dial, keyboard, range)) };
}

function withLayout(node, delta) {
    return { ...node, properties: { ...node.properties, layout: { ...node.properties.layout, ...delta } } };
}

function pinnedDial(template, field, x, value) {
    const angle = -135 + 270 * value;
    const arcEnd = Math.max(-134.5, angle);
    function clone(node) {
        const { identity, ...visual } = node;
        const next = { ...visual, id: pinnedId(field, node.id), children: node.children.map(clone) };
        let d;
        if (node.id.endsWith('_indicator-arc-Hammer-Hammer-hardness'))
            d = `M${dialPoint(-135, 25)}A25 25 0 ${arcEnd > 45 ? 1 : 0} 1 ${dialPoint(arcEnd, 25)}`;
        if (node.id.endsWith('_indicator-needle-Hammer-Hammer-hardness'))
            d = `M${dialPoint(angle, 4)}L${dialPoint(angle, 11)}`;
        if (d) return { ...next, properties: { ...next.properties, path: { ...next.properties.path, d } } };
        if (node.text === 'Hammer hardness' || node.text === '60%') {
            const title = node.text === 'Hammer hardness';
            const label = title ? pinLabels.get(field)
                : field === 'micDistance' ? (0.3 + 2.25 * value).toFixed(1) + ' m'
                    : field === 'tail' ? (0.25 + 3 * value).toFixed(1) + ' s'
                    : field === 'lid' ? lidLabel(value)
                    : field === 'unisonDetune' ? Math.round(10 * value) + ' ct'
                    : field === 'sustain' ? (value >= 0.5 ? 'Down' : 'Up') : Math.round(value * 100) + '%';
            const centered = withLayout({ ...next, text: label }, { x: 0, width: 96 });
            centered.properties.text = { ...centered.properties.text, textAlign: 'center',
                fontSize: title ? 10.5 : node.properties.text.fontSize };
            return centered;
        }
        if (node !== template && walk(node).some(child => child.text === 'Hammer hardness' || child.text === '60%'))
            return withLayout(next, { x: 0, width: 96 });
        return next;
    }
    return withLayout(clone(template), { x });
}

function fitMaterialSelector(panel, delta) {
    const row = panel.children.find(child =>
        child.children.some(button => button.properties?.tagName === 'button'));
    if (!row) return panel;
    const buttons = row.children.filter(child => child.properties?.tagName === 'button');
    const share = delta / buttons.length;
    const nextRow = withLayout({ ...row, children: row.children.map(child => {
        const index = buttons.indexOf(child);
        if (index < 0) return child;
        const children = child.children.map(label => Number.isFinite(label.properties?.layout?.x)
            ? withLayout(label, { x: label.properties.layout.x - share / 2 }) : label);
        return withLayout({ ...child, children }, {
            x: child.properties.layout.x - index * share, width: child.properties.layout.width - share,
        });
    }) }, { width: row.properties.layout.width - delta });
    return { ...panel, children: panel.children.map(child => child === row ? nextRow
        : Number.isFinite(child.properties?.layout?.width)
            ? withLayout(child, { width: child.properties.layout.width - delta }) : child) };
}

function arrangePins(node, model) {
    const template = node.children.find(child => child.id === pinnedDialId);
    if (!template) return node.children.length
        ? { ...node, children: node.children.map(child => arrangePins(child, model)) } : node;
    const add = node.children.find(child => child.properties?.attributes?.title === addControlTitle);
    const full = model.pins.length === 3;
    const step = add.properties.layout.x - template.properties.layout.x;
    const delta = (model.pins.length - 1) * step - (full ? add.properties.layout.width + 4 : 0);
    return { ...node, children: node.children.flatMap(child => {
        if (child === template) return model.pins.map((field, index) =>
            pinnedDial(template, field, template.properties.layout.x + index * step, model[field]));
        if (child === add && full) return [];
        const box = child.properties?.layout;
        if (!Number.isFinite(box?.x) || box.x < add.properties.layout.x) return [child];
        const panel = fitMaterialSelector(child, delta);
        return [withLayout(panel, { x: box.x + delta, width: box.width - (panel === child ? 0 : delta) })];
    }) };
}

function PreparedPiano({ model }) {
    const [ended, setEnded] = useState(0);
    useEffect(() => {
        if (!model.strike) return;
        const timer = setTimeout(() => setEnded(model.strike), 350);
        return () => clearTimeout(timer);
    }, [model.strike]);
    const pinned = !model.inPro && model.pins.length > 0;
    const document = model.inPro ? proGroups[model.group] : pinned ? pinnedEasy : importedDesign;
    // A brief strike can light a key after release. Held keys stay lit
    // independently of that flash and of other input sources.
    const flash = ended === model.strike ? null : model.note;
    const keys = new Set(Object.values(model.keyNotes));
    if (model.pointerNote !== null) keys.add(model.pointerNote);
    if (flash !== null) keys.add(flash);
    const root = repaint(document.root, model, { keys, flash }, preparationArtwork.get(document));
    const original = generated.get(document);
    const bindings = pinned ? {
        ...original,
        bindings: [
            ...original.bindings.filter(binding =>
                model.pins.length < 3 || binding.resolvedNodeId !== pinnedAddControl),
            ...model.pins.flatMap(field => [
                { resolvedNodeId: pinnedId(field, pinnedDialId), event: 'press', action: 'beginDial:' + field },
                { resolvedNodeId: pinnedId(field, pinnedDialId), event: 'drag', action: 'moveDial:' + field },
                ...['release', 'cancel'].map(event => ({
                    resolvedNodeId: pinnedId(field, pinnedDialId), event, action: 'releaseDial',
                })),
            ]),
        ],
    } : original;
    return <Design document={{ ...document, root: pinned ? arrangePins(root, model) : root }}
        bindings={bindings} actions={named} viewport={{ width: 1280, height: 800 }} />;
}

mount(createApp({
    id: 'physical-studio-prepared-piano',
    initialState: { preparations, courses, material: 'Bolt', armed: false, dragging: null, keys: [], keyNotes: {}, sustain: 0, bend: 0.5, modulation: 0, base, note: null, pointerNote: null, strike: 0,
        inPro: false, group: 'Hammer', pins: [], pinFields: [...pinLabels.keys()], dial: null, hammer: dials.c0.initial, strength: dials.c1.initial, strikePoint: 0.3, velocityCurve: 0.5, boltMass: 0.55, rattle: 0.4, rubberDamping: 0.7, openMix: 0.25, inharmonicity: 0.35, keyNoise: 0.2, micDistance: 0.4, stereoWidth: 0.7, room: 0.4, tail: 0.45, lid: dials.c4.initial, softPedal: dials.c3.initial, unisonDetune: 0.2, duplex: 0.3, sympathetic: dials.c2.initial },
    actions,
    render: model => <PreparedPiano model={model} />,
}));
