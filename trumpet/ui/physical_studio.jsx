import { presetStrip } from '../../ui/preset_strip.mjs';
import { createApp, Design, mount } from '@vellum/ui';
import { importedDesign, importedBindings } from '@vellum/imported';
import { buildProStudio, trumpetMuteName } from './pro_studio.js';
import { freezeCapture } from '../../ui/freeze_capture.mjs';

freezeCapture(importedDesign);

const root = importedDesign.root;
const stageId = 'main/trumpet-stage';
const stageTarget = 'main/browser-svg-anchor-trumpet-stage:hit-region';
const keys = 'awsedftgyhujkolp;';
const geometry = importedDesign.trumpetGeometry ?? {
    instrument: 'bb-trumpet', keyboardBase: 48, openNote: 46,
    valves: [329, 363, 397].map(x => ({ x, y: 110, radius: 20, travel: 14, stemHeight: 32 })),
    bell: { x: 742, y: 190, radius: 95, hitLeft: 690 },
};
const [lowNote, highNote] = geometry.range ?? [52, 82];
const valveIntervals = geometry.valveIntervals ?? [2, 1, 3, 5];
const woodwind = geometry.woodwind;
const bounds = new Map();
const actions = {};
const sharedBindings = [];
const controls = woodwind ? geometry.controls.map(control => ({
    cc: control.cc, value: control.v, text: control.t,
    format: control.cc === 76 ? value => (3 + 5 * value).toFixed(1) + ' Hz'
        : control.cc === 5 ? value => Math.round(woodwind === 'flute' ? 1 + 149 * value : 2 + 300 * value ** 2) + ' ms'
        : undefined,
})) : [
    {cc: 1, value: 0.22, text: '22%'},
    {cc: 76, value: 0.5, text: '5 Hz', format: value => trumpetVibratoHz(value).toFixed(1) + ' Hz'},
    {cc: 22, value: 0.12, text: '12%'},
    {cc: 20, value: 0, text: 'Off'},
    {cc: 5, value: 0.2, text: '60 ms', format: value => Math.round(300 * value) + ' ms'},
];
const clamp = (value, min, max) => Math.max(min, Math.min(value, max));
const trumpetVibratoHz = value => value <= 0.5 ? 3 + 4 * value : 1 + 8 * value;
const valueLabel = (value, control) => control.format?.(value) ?? Math.round(value * 100) + '%';
const keyNote = node => {
    const match = /^main\/browser-svg-anchor-performance-keyboard:\d+_note-(\d+)(?::shape)?$/.exec(node.id) ??
        /^note-(\d+)$/.exec(node.properties?.attributes?.id ?? '');
    return match ? Number(match[1]) : null;
};

const isBlackKey = note => [1, 3, 6, 8, 10].includes(note % 12);
let ivoryFill;
function collectBounds(node, x = 0, y = 0) {
    const note = keyNote(node);
    const fill = node.properties?.path?.fill;
    if (ivoryFill === undefined && note !== null && !isBlackKey(note) && fill?.kind === 'linear')
        ivoryFill = fill;
    const layout = node.properties?.layout ?? {};
    const position = { ...layout, x: x + (layout.x ?? 0), y: y + (layout.y ?? 0) };
    bounds.set(node.id, position);
    for (const child of node.children) collectBounds(child, position.x, position.y);
}
collectBounds(root);
const stage = bounds.get(stageId);
const tongueShapes = { Soft: 0.15, Natural: 0.5, Firm: 0.75, Hard: 1 };
const defaultArticulation = woodwind ? 'Natural' : 'Tongued';
const articulations = new Set(woodwind ? Object.keys(tongueShapes) : ['Legato', 'Tongued', 'Fall', 'Doit']);
const textOf = node => node.text ?? node.children.map(textOf).join('');
const stagePoint = event => ({
    x: (event.x - stage.x) * 772 / stage.width,
    y: (event.y - stage.y) * 400 / stage.height,
});

function bind(id, event, action, reduce) {
    actions[action] = reduce;
    sharedBindings.push({ resolvedNodeId: id, event, action });
}

function withNote(model, source, note) {
    const held = model.held.filter(input => input.source !== source);
    if (note !== null) held.push({ source, note });
    return { ...model, held, note: held.at(-1)?.note ?? null };
}

function blow(model, y) {
    const breath = clamp(1 - (y - 40) / 320, 0, 1);
    if (woodwind) {
        const note = model.held.findLast(input => input.source !== 'stage')?.note ??
            clamp(model.base + 12, geometry.range[0], geometry.range[1]);
        return withNote({ ...model, blowing: true, stagePressure: breath }, 'stage', note);
    }
    const partial = breath < 0.3 ? 2 : breath < 0.52 ? 3 : breath < 0.74 ? 4 : 5;
    const semitones = model.valves.reduce((sum, down, index) => sum + (down ? valveIntervals[index] : 0), 0);
    const note = geometry.openNote + Math.round(12 * Math.log2(partial)) - semitones - Math.round(model.slide * 6);
    return withNote({ ...model, blowing: true, stagePressure: breath }, 'stage', note);
}

bind(stageTarget, 'press', 'stagePress', (model, event) => {
    const { x, y } = stagePoint(event);
    if (woodwind) return blow(model, y);
    const valve = geometry.valves.findIndex(cap => Math.abs(x - cap.x) < cap.radius && Math.abs(y - cap.y) < 18);
    if (valve >= 0) return { ...model, valves: model.valves.map((down, index) => valve === index ? !down : down) };
    const bell = geometry.bell;
    const hitsBell = bell.facingUp
        ? y < bell.y + 24 && Math.abs(x - bell.x) < bell.radius
        : x > (bell.hitLeft ?? bell.x - 24) && Math.abs(y - bell.y) < bell.radius;
    if (hitsBell) {
        const mute = trumpetMuteName(model.proValues['Mute type']) === 'Open' ? 0.125 : 0;
        return { ...model, proValues: { ...model.proValues, 'Mute type': mute } };
    }
    const grip = geometry.slide;
    if (grip && y >= grip.y0 && y <= grip.y1 &&
        x >= grip.x0 + model.slide * grip.travel && x <= grip.x1 + model.slide * grip.travel)
        return blow({ ...model, slideDrag: { x, initial: model.slide } }, y);
    return blow(model, y);
});
bind(stageTarget, 'drag', 'stageDrag', (model, event) => {
    if (!model.blowing) return model;
    const { x, y } = stagePoint(event);
    const move = model.slideDrag;
    if (!move) return blow(model, y);
    const slide = clamp(move.initial + (x - move.x) / geometry.slide.travel, 0, 1);
    return blow({ ...model, slide }, y);
});
const stopBlow = model => model.blowing
    ? withNote({ ...model, blowing: false, slideDrag: null }, 'stage', null) : model;
bind(stageTarget, 'release', 'stageRelease', stopBlow);
bind(stageTarget, 'cancel', 'stageCancel', stopBlow);
const shift = (model, step) => ({ ...model, base: clamp(model.base + step, 24, 60) });

bind(root.id, 'keyDown', 'keyDown', (model, event) => {
    if (typeof event.key !== 'string' || event.key.length !== 1) return model;
    const key = event.key.toLowerCase();
    if (key === 'z') return shift(model, -12);
    if (key === 'x') return shift(model, 12);
    const index = keys.indexOf(key);
    const base = woodwind ? Math.max(model.base + 12, geometry.range[0]) : model.base + 12;
    return index < 0 ? model : withNote(model, 'key:' + key, base + index);
});
bind(root.id, 'keyUp', 'keyUp', (model, event) => typeof event.key === 'string'
    ? withNote(model, 'key:' + event.key.toLowerCase(), null) : model);

function bindKeys(node, bind, inside = false) {
    inside ||= node.id === 'main/performance-keyboard';
    if (inside) {
        const path = node.children.find(child => keyNote(child) !== null);
        const note = path ? keyNote(path) : null;
        if (note !== null) {
            const source = 'pointer:' + note;
            bind(node.id, 'press', source + ':press', model => withNote(model, source, note + model.base - geometry.keyboardBase));
            bind(node.id, 'release', source + ':release', model => withNote(model, source, null));
            bind(node.id, 'cancel', source + ':cancel', model => withNote(model, source, null));
        }
    }
    for (const child of node.children) bindKeys(child, bind, inside);
}
function configurePerformance(document, suffix) {
    const localNodes = new Map();
    const localBounds = new Map();
    function index(node, x = 0, y = 0) {
        const layout = node.properties?.layout ?? {};
        x += layout.x ?? 0;
        y += layout.y ?? 0;
        localNodes.set(node.id, node);
        localBounds.set(node.id, { ...layout, x, y });
        for (const child of node.children) index(child, x, y);
    }
    index(document.root);
    const byLabel = label => [...localNodes.values()].find(node => node.properties?.attributes?.['aria-label'] === label);
    const pedal = byLabel('Breath pedal');
    const pedalBounds = localBounds.get(pedal.id);
    const [pedalFill, pedalThumb] = pedal.children.filter(node => node.kind === 'view');
    const wheelParts = new Map();
    const articulationNodes = new Map();
    const rangeMap = byLabel('Keyboard range map: click to move the keyboard');
    const rangeBounds = localBounds.get(rangeMap.id);
    const bindings = [];
    function register(id, event, name, reducer) {
        const action = name + suffix;
        actions[action] = reducer;
        bindings.push({ resolvedNodeId: id, event, action });
    }
    const pedalValue = (model, event) => ({
        ...model, pressure: clamp(1 - (event.y - pedalBounds.y) / pedalBounds.height, 0, 1),
    });
    register(pedal.id, 'press', 'breathDown', (model, event) => pedalValue({ ...model, dragging: 'breath' }, event));
    register(pedal.id, 'drag', 'breathDrag', (model, event) =>
        model.dragging === 'breath' ? pedalValue(model, event) : model);
    register(pedal.id, 'release', 'breathUp', model => ({ ...model, dragging: null }));
    register(pedal.id, 'cancel', 'breathCancel', model => ({ ...model, dragging: null }));

    for (const [label, field] of [['Pitch bend wheel', 'bend'], ['Modulation wheel', 'mod']]) {
        const wheel = byLabel(label);
        const wheelBounds = localBounds.get(wheel.id);
        const thumb = wheel.children.find(child => child.kind === 'view');
        wheelParts.set(thumb.id, { field, height: wheelBounds.height });
        const move = (model, event) => {
            const value = clamp(1 - (event.y - wheelBounds.y) / wheelBounds.height, 0, 1);
            return field === 'bend' ? { ...model, bend: value }
                : { ...model, parameters: { ...model.parameters, 1: value } };
        };
        register(wheel.id, 'press', field + 'Down', (model, event) => move({ ...model, dragging: field }, event));
        register(wheel.id, 'drag', field + 'Drag', (model, event) =>
            model.dragging === field ? move(model, event) : model);
        for (const event of ['release', 'cancel'])
            register(wheel.id, event, field + event, model => ({
                ...model, bend: field === 'bend' ? 0.5 : model.bend, dragging: null,
            }));
    }

    for (const [label, step] of [['Octave down', -12], ['Octave up', 12]])
        register(byLabel(label).id, 'press', label, model => shift(model, step));
    register(rangeMap.id, 'press', 'moveKeyboardRange', (model, event) => {
        const note = 21 + 87 * clamp((event.x - rangeBounds.x) / rangeBounds.width, 0, 1);
        return { ...model, base: clamp(12 * Math.round((note - 24) / 12), 24, 60) };
    });
    for (const node of localNodes.values()) {
        if (node.name !== 'button') continue;
        const label = textOf(node).trim();
        if (!articulations.has(label)) continue;
        articulationNodes.set(node.id, label);
        register(node.id, 'press', 'articulation:' + label, model => woodwind
            ? { ...model, proValues: { ...model.proValues, 'Tongue hardness': tongueShapes[label] } }
            : { ...model, articulation: label });
    }

    bindKeys(document.root, register);
    for (const [index, control] of controls.entries()) {
        const id = 'main/parameter-c' + index;
        register(id, 'press', 'knobDown:' + index, model => ({ ...model, dragging: index }));
        register(id, 'drag', 'knobDrag:' + index, (model, event) => model.dragging === index
            ? { ...model, parameters: { ...model.parameters,
                [control.cc]: clamp(model.parameters[control.cc] - event.deltaY / 200, 0, 1) } }
            : model);
        for (const phase of ['release', 'cancel'])
            register(id, phase, phase + 'Knob:' + index, model => ({ ...model, dragging: null }));
    }
    const articulationStyles = {};
    const inactiveArticulation = woodwind ? 'Soft' : 'Legato';
    for (const [id, label] of articulationNodes) {
        if (label !== defaultArticulation && label !== inactiveArticulation) continue;
        const button = localNodes.get(id);
        const text = button.children.flatMap(child => child.children).find(child => child.kind === 'text');
        articulationStyles[label === defaultArticulation ? 'active' : 'inactive'] = {
            paint: button.properties.paint,
            color: text.properties.text.color,
        };
    }
    return { bindings, pedalBounds, pedalFill, pedalThumb, wheelParts, articulationNodes, articulationStyles, rangeMap };
}
const easy = configurePerformance(importedDesign, '');
const pinnedDocument = importedDesign.studioPinnedEasy;
const pinned = pinnedDocument && configurePerformance(pinnedDocument, ':pinned');
const pro = buildProStudio(importedDesign.studioProGroups, importedDesign, pinnedDocument, actions, geometry);

function point(angle, radius) {
    const radians = (angle - 90) * Math.PI / 180;
    return [28 + radius * Math.cos(radians), 28 + radius * Math.sin(radians)].join(' ');
}
function colorArticulationText(node, color) {
    if (node.kind === 'text')
        return { ...node, properties: { ...node.properties, text: { ...node.properties.text, color } } };
    return { ...node, children: node.children.map(child => colorArticulationText(child, color)) };
}

function repaint(node, model, performance, selectedArticulation, knob, inRange = false, inKeyboard = false) {
    node = presets.paint(node, model);
    const knobMatch = /^main\/parameter-c([0-4])$/.exec(node.id);
    if (knobMatch) knob = Number(knobMatch[1]);
    const nodePath = node.properties?.path;
    let next = node;
    inRange ||= node.id === performance?.rangeMap.id;
    inKeyboard ||= node.id === 'main/performance-keyboard';
    const offset = model.base - geometry.keyboardBase;
    const wheel = performance?.wheelParts.get(node.id);
    if (wheel) {
        const position = wheel.field === 'bend' ? 0.9 - 0.8 * model.bend : 0.88 - 0.76 * model.parameters[1];
        const layout = { ...node.properties.layout };
        layout.y = 1 + (wheel.height - 2) * position - layout.height / 2;
        next = { ...node, properties: { ...node.properties, layout } };
    }
    const articulation = performance?.articulationNodes.get(node.id);
    if (articulation && selectedArticulation !== defaultArticulation) {
        const { paint, color } = performance.articulationStyles[
            articulation === selectedArticulation ? 'active' : 'inactive'];
        next = colorArticulationText({ ...node, properties: { ...node.properties, paint } }, color);
    }
    if (offset && inRange && nodePath?.stroke?.toLowerCase() === '#f5f5f7')
        next = { ...node, properties: { ...node.properties, paint: { ...node.properties.paint,
            transform: `matrix(1, 0, 0, 1, ${offset * 840 / 87}, 0)` } } };
    if (offset && inKeyboard && /^C[1-8]$/.test(node.text ?? ''))
        next = { ...node, text: 'C' + (Number(node.text[1]) + offset / 12) };
    if (performance && (node.id === performance.pedalFill.id || node.id === performance.pedalThumb.id)) {
        const { pedalBounds, pedalFill } = performance;
        const fillHeight = (pedalBounds.height - 2) * model.pressure;
        const top = pedalBounds.height - 1 - fillHeight;
        const layout = { ...node.properties.layout };
        if (node.id === pedalFill.id) Object.assign(layout, { y: top, height: fillHeight });
        else layout.y = top - layout.height / 2;
        next = { ...node, properties: { ...node.properties, layout } };
    }
    if (knob !== undefined) {
        const control = controls[knob];
        const value = model.parameters[control.cc];
        if (value !== control.value) {
            if (node.text === control.text) next = { ...node, text: valueLabel(value, control) };
            const angle = -135 + 270 * value;
            const arc = Math.max(angle, -134.5);
            let d;
            if (node.id.endsWith('_indicator-arc-c' + knob))
                d = `M${point(-135,25)}A25 25 0 ${arc > 45 ? 1 : 0} 1 ${point(arc,25)}`;
            if (node.id.endsWith('_indicator-needle-c' + knob))
                d = `M${point(angle,4)}L${point(angle,11)}`;
            if (d && nodePath) next = { ...node, properties: { ...node.properties, path: { ...nodePath, d } } };
        }
    }
    const keyboardNote = inKeyboard ? keyNote(node) : null;
    if (keyboardNote !== null) {
        const note = keyboardNote + offset;
        const active = note === model.note;
        const inInstrumentRange = note >= lowNote && note <= highNote;
        const black = isBlackKey(note);
        if (offset && black && !node.id.endsWith(':shape'))
            next = { ...next, compositing: { ...next.compositing, opacity: inInstrumentRange ? 1 : 0.55 } };
        if (nodePath && (active || (offset && !black && ivoryFill))) {
            const fill = active ? '#f2b544' : inInstrumentRange ? ivoryFill : '#74747a';
            next = { ...next, properties: { ...next.properties, path: { ...nodePath, fill } } };
        } else if (!nodePath && active) {
            const paint = { ...next.properties.paint, backgroundColor: '#f2b544' };
            next = { ...next, properties: { ...next.properties, paint } };
        }
    }
    if (node.id === 'main/trumpet-slide-image' && geometry.slide) {
        const layout = node.properties.layout;
        next = { ...node, properties: { ...node.properties, layout: {
            ...layout, x: layout.x + model.slide * geometry.slide.travel * stage.width / 772,
        } } };
    }
    if (node.kind === 'view' && node.id.endsWith('_trumpet-air') && model.note !== null)
        next = { ...node, compositing: { ...node.compositing, opacity: 0.5 + (model.blowing ? model.stagePressure : model.pressure) * 0.5 } };
    if (node.text === 'Breath picks the partial, valves lengthen the tube' ||
        node.text === 'Breath picks the partial, the slide sets the position') {
        const mute = trumpetMuteName(model.proValues['Mute type']);
        if (mute !== 'Open') next = { ...node, text: mute + ' mute in' };
    }
    const rotor = /_valve-rotor-(\d)(?::shape)?$/.exec(node.id);
    if (rotor && nodePath && model.valves[Number(rotor[1])])
        next = { ...node, properties: { ...node.properties, path: { ...nodePath, stroke: '#f2b544' } } };
    const valve = /_valve-(cap|stem)-(\d)(?::shape)?$/.exec(node.id);
    if (valve && model.valves[Number(valve[2])]) {
        const { travel, stemHeight } = geometry.valves[Number(valve[2])];
        const properties = { ...node.properties, paint: { ...node.properties.paint,
            transform: `matrix(1, 0, 0, 1, 0, ${travel})` } };
        if (valve[1] === 'stem' && nodePath)
            properties.path = { ...nodePath, d: `M0 0L6 0L6 ${stemHeight - travel}L0 ${stemHeight - travel}Z` };
        next = { ...node, properties };
    }
    // Keep unchanged captured nodes eligible for Vellum's immutable leaf cache.
    const children = next.children.map(child =>
        repaint(child, model, performance, selectedArticulation, knob, inRange, inKeyboard));
    return children.every((child, index) => child === next.children[index])
        ? next : { ...next, children };
}

const presets = presetStrip(actions, [
    { name: 'Airy · Concert Hall', values: { Room: 0.65, Distance: 0.72, 'Breath noise': 0.38 } },
    { name: 'Clear · Close Studio', values: { Room: 0.08, Distance: 0.16, 'Breath noise': 0.12 } },
], 'proValues');
const presetBindings = new Map([importedDesign, pinnedDocument, ...Object.values(pro.groups)]
    .filter(Boolean).map(document => [document, presets.bindings(document)]));

const initialState = {
    held: [], note: null, blowing: false, pressure: geometry.pressure ?? 0.65, stagePressure: 0, base: geometry.keyboardBase,
    mode: 'easy', proGroup: 'Breath', pins: [], proValues: geometry.proDefaults ?? {},
    bend: 0.5, articulation: defaultArticulation,
    valves: geometry.valves.map(() => false), slide: 0, slideDrag: null, dragging: null,
    parameters: Object.fromEntries(controls.map(({cc,value}) => [cc,value])),
};
mount(createApp({
    initialState,
    actions,
    render: model => {
        const inPro = model.mode === 'pro' && pro.groups[model.proGroup];
        const inPinned = !inPro && pinned && model.pins.length > 0;
        const document = inPro ? pro.groups[model.proGroup] : inPinned ? pinnedDocument : importedDesign;
        const performance = inPro ? null : inPinned ? pinned : easy;
        const studio = pro.materialize(document, model, Boolean(inPro), Boolean(inPinned));
        const selectedArticulation = woodwind
            ? Object.keys(tongueShapes).find(label =>
                Math.abs(tongueShapes[label] - (model.proValues['Tongue hardness'] ?? 0.5)) < 1e-6)
            : model.articulation;
        return Design({
            document: { ...document, root: repaint(studio.root, model, performance, selectedArticulation) },
            actions: Object.fromEntries(Object.keys(actions).map(name => [name,name])),
            bindings: { ...importedBindings, revision: document.source.revision, bindings: [
                ...sharedBindings, ...presetBindings.get(document), ...(performance?.bindings ?? []), ...studio.bindings,
            ] },
            viewport: { width: 1280, height: 800 },
        });
    },
}));
