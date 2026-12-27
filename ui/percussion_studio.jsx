import { presetStrip } from './preset_strip.mjs';
import { buildProStudio } from './pro_studio.mjs';
import { createApp, Design, mount } from '@vellum/ui';
import { importedDesign, importedBindings } from '@vellum/imported';
import { bindKitStage, strikePad } from '../pulp-kit/ui/stage.mjs';
import { bindPercussionStage, strikePercussion } from '../gong/ui/stage.mjs';

const actions = {};
const groups = importedDesign.studioProGroups;
const drumOnly = Object.hasOwn(groups, 'Circuit');
const percussion = drumOnly || Object.hasOwn(groups, 'Gong');
const gongOnly = Object.hasOwn(groups, 'Gong') && !Object.hasOwn(groups, 'Drum');
const presets = presetStrip(actions, drumOnly ? [
    { name: 'Short Kick', values: { tune: 0.56, decay: 0.26, tone: 0.62 } },
    { name: 'Deep Kick', values: { tune: 0.38, decay: 0.76, tone: 0.35 } },
] : percussion ? [
    { name: 'Deep · Bloom', values: { beater: 0.25, bloom: 0.82, size: 0.78 } },
    { name: 'Bright · Tight', values: { beater: 0.82, bloom: 0.22, size: 0.32 } },
] : [
    { name: 'Open Kit · Live Room', values: { room: 0.68, kick: 0.75, cymbals: 0.82 } },
    { name: 'Dry Kit · Close Studio', values: { room: 0.08, kick: 0.38, cymbals: 0.48 } },
], 'parameters');
const pinned = importedDesign.studioPinnedEasy;
const documents = { Easy: importedDesign, Pinned: pinned, ...groups };

const names = { hihat: 'Hi-hat', snare: 'Snare', tom1: 'High tom', tom2: 'Mid tom',
    floortom: 'Floor tom', crash: 'Crash', ride: 'Ride', kick: 'Kick', gong: 'Gong' };

const bindingsByDocument = new Map();
const wheelFields = { 'Pitch bend wheel': 'bend', 'Modulation wheel': 'modulation', 'Hi-hat pedal': 'pedal', 'Damping pedal': 'pedal' };
const wheelsByDocument = new Map();
const keys = 'awsedftgyhujkolp;';
const keyboardBase = drumOnly ? 36 : percussion ? 48 : 24;
const keyboardNote = node => {
    const match = /^main\/browser-svg-anchor-performance-keyboard:\d+_note-(\d+)(?::shape)?$/.exec(node.id);
    return match ? Number(match[1]) : null;
};

const dials = drumOnly ? [
    { field: 'tune', initial: 0.5, sourceText: '50%', label: 'Tune' },
    { field: 'decay', initial: 0.5, sourceText: '50%', label: 'Decay' },
    { field: 'tone', initial: 0.5, sourceText: '50%', label: 'Tone' },
    { field: 'level', initial: 0.8, sourceText: '80%', label: 'Level' },
] : percussion ? (gongOnly ? [
    { field: 'beater', initial: 0.5, sourceText: 'Medium', label: 'Beater' },
    { field: 'strikePoint', initial: 0.5, sourceText: 'Middle', label: 'Strike Point' },
    { field: 'bloom', initial: 0.58, sourceText: '58%', label: 'Bloom' },
    { field: 'size', initial: 0.55, sourceText: '80 cm', label: 'Size' },
] : [
    { field: 'beater', initial: 0.5, sourceText: 'Medium', label: 'Beater' },
    { field: 'strikePoint', initial: 0.5, sourceText: 'Middle', label: 'Strike Point' },
    { field: 'bloom', initial: 0.58, sourceText: '58%', label: 'Bloom' },
    { field: 'tension', initial: 0.45, sourceText: '45%', label: 'Head Tension' },
    { field: 'size', initial: 0.55, sourceText: '80 cm', label: 'Size' },
]) : [
    { field: 'kick', initial: 0.6, sourceText: 'Deep', label: 'Kick' },
    { field: 'snare', initial: 0.55, sourceText: 'Crisp', label: 'Snare' },
    { field: 'toms', initial: 0.5, sourceText: 'Tuned', label: 'Toms' },
    { field: 'cymbals', initial: 0.7, sourceText: '70%', label: 'Cymbals' },
    { field: 'room', initial: 0.45, sourceText: 'Live Room', label: 'Room' },
];
const initialStick = percussion ? 'Medium' : 'Sticks';
const sticks = drumOnly ? ['Soft', 'Medium', 'Hard'] : percussion ? ['Soft', 'Medium', 'Hard', 'Choke'] : ['Sticks', 'Brushes', 'Rods', 'Mallets'];
function stickButton(node) {
    if (node.properties.attributes?.class !== 'seg') return;
    return [...walk(node)].find(child => sticks.includes(child.text))?.text;
}
const dialPoint = (angle, radius) => {
    const radians = (angle - 90) * Math.PI / 180;
    return `${28 + radius * Math.cos(radians)} ${28 + radius * Math.sin(radians)}`;
};
const rangeLabel = 'Keyboard range map: click to move the keyboard';
const lowestNote = drumOnly ? 24 : percussion ? 36 : 35, highestNote = drumOnly ? 84 : percussion ? 96 : 59;
const clamp = (value, low, high) => Math.max(low, Math.min(high, value));
const goTo = (model, base) => {
    base = clamp(base, 24, 60);
    return base === model.base ? model : { ...model, base };
};
const shift = (model, delta) => goTo(model, model.base + delta);
function* walk(node) {
    yield node;
    for (const child of node.children) yield* walk(child);
}
const ivory = [...walk(importedDesign.root)].find(node => keyboardNote(node) === keyboardBase + 12).properties.path.fill;

const gm = { 35:'kick', 36:'kick', 37:'snare', 38:'snare', 40:'snare', 41:'floortom',
    43:'floortom', 42:'hihat', 44:'hihat', 46:'hihat', 45:'tom2', 47:'tom2',
    48:'tom1', 50:'tom1', 49:'crash', 52:'crash', 55:'crash', 57:'crash',
    51:'ride', 53:'ride', 59:'ride' };
function playKey(model, source, note) {
    if (model.held[source] !== undefined) return model;
    if (percussion) return strikePercussion({ ...model, held: { ...model.held, [source]: note } },
        drumOnly || (!gongOnly && note < 50) ? 'drum' : 'gong', drumOnly || (!gongOnly && note < 50) ? 0 : 0.4, note);
    const pads = importedDesign.kitGeometry.pads;
    const pad = gm[note] ?? pads[note % pads.length].id;
    const radius = note === 53 ? 0.1 : note === 46 ? 0.9 : 0.3;
    return strikePad({ ...model, held: { ...model.held, [source]: note } }, pad, radius);
}

function releaseKey(model, source) {
    if (model.held[source] === undefined) return model;
    const { [source]: released, ...held } = model.held;
    return { ...model, held };
}

function repaint(node, model, notes, wheelParts, keyboard = false, range = false, dial = null, insideStick = false) {
    node = presets.paint(node, model);
    keyboard ||= node.id === 'main/performance-keyboard';
    range ||= node.properties?.attributes?.['aria-label'] === rangeLabel;
    const offset = model.base - keyboardBase;
    const eventNote = keyboardNote(node);
    const active = eventNote !== null && notes.has(eventNote + offset);
    const inRange = eventNote !== null && eventNote + offset >= lowestNote && eventNote + offset <= highestNote;
    const path = node.properties?.path;
    let next = node;
    const wheel = wheelParts.get(node.id);
    if (wheel) {
        const value = model.parameters[wheel.field];
        const box = node.properties.layout;
        let delta;
        if (wheel.part === 'fill') {
            const height = (wheel.height - 2) * value;
            delta = { y: wheel.height - 1 - height, height };
        } else {
            const position = wheel.field === 'bend' ? 0.9 - 0.8 * value
                : wheel.field === 'modulation' ? 0.88 - 0.76 * value : 1 - value;
            delta = { y: 1 + (wheel.height - 2) * position - box.height / 2 };
        }
        next = { ...next, properties: { ...next.properties, layout: { ...box, ...delta } } };
    }
    const dialMatch = /^main\/parameter-c([0-4])$/.exec(node.id);
    if (dialMatch) dial = dials[Number(dialMatch[1])];

    const stick = stickButton(node);
    if (stick) {
        const backgroundColor = stick === model.stick ? '#f08a6e66' : '#00000000';
        next = { ...next, properties: { ...next.properties, paint: { ...next.properties.paint, backgroundColor } } };
    }
    if (!dial && !insideStick && node.text === initialStick) next = { ...next, text: model.stick };
    if (dial) {
        const value = model.parameters[dial.field];
        const angle = -135 + 270 * value;
        const end = Math.max(-134.5, angle);
        if (node.text === dial.sourceText && Math.abs(value - dial.initial) > 0.002)
            next = { ...next, text: Math.round(100 * value) + '%' };
        let d;
        if (/_indicator-arc-c[0-4]$/.test(node.id))
            d = `M${dialPoint(-135, 25)}A25 25 0 ${end > 45 ? 1 : 0} 1 ${dialPoint(end, 25)}`;
        if (/_indicator-needle-c[0-4]$/.test(node.id))
            d = `M${dialPoint(angle, 4)}L${dialPoint(angle, 11)}`;
        if (d && path && value !== (dial.authored ?? dial.initial))
            next = { ...next, properties: { ...next.properties, path: { ...path, d } } };
    }
    const pad = percussion ? node.id.match(/_(gong|drum)-glow$/) : node.id.match(/_kit-pad-([a-z0-9]+)$/);
    if (pad) {
        const active = (model.contact || notes.size) && model.strike?.pad === pad[1];
        return { ...node, compositing: { ...node.compositing, opacity: active ? 0.28 : 0 } };
    }
    if ((node.text?.startsWith('Low keys play') || ((drumOnly || gongOnly) && node.text?.startsWith('Play the keyboard'))) && model.strike) {
        const { pad, zone, radius } = model.strike;
        const text = pad === 'drum' ? 'Analog drum · ' + zone + ' hit' :
            'Gong · struck at r ' + radius.toFixed(2) + (zone === 'edge' ? ' (bright, shimmering)' : ' (deep)');
        return { ...node, text };
    }
    if (node.text?.startsWith('Instrument art:') && model.strike)
        return { ...node, text: names[model.strike.pad] + ' · ' + model.strike.zone };
    if (eventNote !== null) {
        const black = [1, 3, 6, 8, 10].includes(eventNote % 12);
        if (path && active)
            next = { ...next, properties: { ...next.properties, path: { ...path, fill: '#F08A6E' } } };
        else if (path && offset && !black && !node.id.endsWith(':shape'))
            next = { ...next, properties: { ...next.properties, path: { ...path, fill: inRange ? ivory : '#74747a' } } };
        if (node.kind === 'view' && (active || offset))
            next = { ...next, compositing: { ...next.compositing, opacity: active || inRange ? 1 : 0.55 } };
    }
    if (offset && range && path?.stroke === '#f5f5f7')
        next = { ...next, properties: { ...next.properties, paint: {
            ...next.properties.paint, transform: `matrix(1, 0, 0, 1, ${offset * 840 / 87}, 0)`,
        } } };
    if (offset && keyboard && /^C[1-8]$/.test(node.text ?? ''))
        next = { ...next, text: 'C' + (Number(node.text[1]) + offset / 12) };
    if (offset && /^C[1-8]–C[1-8] · /.test(node.text ?? '')) {
        const first = model.base / 12 - 1;
        const description = model.base > lowestNote ? 'more notes below' :
            model.base + 48 < highestNote ? 'more notes above' : 'whole range in view';
        next = { ...next, text: `C${first}–C${first + 4} · ${description} · Z X octave · A–K play` };
    }
    return { ...next, children: next.children.map(child => repaint(child, model, notes, wheelParts, keyboard, range, dial, insideStick || Boolean(stick))) };
}

function configure(document, state) {
    const bindings = [];
    const wheelParts = new Map();
    wheelsByDocument.set(document, wheelParts);
    const bind = (id, event, action, reducer) => {
        actions[action] = reducer;
        bindings.push({ resolvedNodeId: id, event, action });
    };
    bind(document.root.id, 'keyDown', 'playKey', (model, event) => {
        const key = event.key?.toLowerCase();
        if (key === 'z') return shift(model, -12);
        if (key === 'x') return shift(model, 12);
        const index = key?.length === 1 ? keys.indexOf(key) : -1;
        return index < 0 ? model : playKey(model, 'key:' + key, model.base + 12 + index);
    });
    bind(document.root.id, 'keyUp', 'releaseKey', (model, event) =>
        releaseKey(model, 'key:' + event.key?.toLowerCase()));
    if (state === 'Easy' || state === 'Pinned') {
        const captured = [...walk(document.root)];
        for (const [index, dial] of dials.entries()) {
            const target = captured.find(node => node.id === 'main/parameter-c' + index);
            if (!target || ![...walk(target)].some(node => node.text === dial.label))
                throw new Error(`Missing imported ${dial.label} dial in ${state}`);
        }
    }
    if (state === 'Easy' || state === 'Pinned') for (const [index, { field }] of dials.entries()) {
        const id = 'main/parameter-c' + index;
        bind(id, 'press', 'dialPress:' + field, model => ({ ...model, dial: field }));
        bind(id, 'drag', 'dialDrag:' + field, (model, event) =>
            model.dial === field && Number.isFinite(event.deltaY)
                ? { ...model, parameters: { ...model.parameters,
                    [field]: clamp(model.parameters[field] - event.deltaY / 200, 0, 1) } }
                : model);
        for (const event of ['release', 'cancel'])
            bind(id, event, 'dialRelease', model => ({ ...model, dial: null }));
    }
    function visit(node, parentX, parentY) {
        const props = node.properties ?? {};
        const { x = 0, y = 0, width, height } = props.layout ?? {};
        const label = props.attributes?.['aria-label'];
        const stick = stickButton(node);
        if (stick) bind(node.id, 'press', 'stick:' + stick, model => ({ ...model, stick }));
        const field = wheelFields[label];
        if (field && height > 0) {
            const children = node.children.filter(child => child.kind === 'view');
            const [first, second] = children;
            if (field === 'pedal' && first)
                wheelParts.set(first.id, { field, height, part: 'fill' });
            const thumb = field === 'pedal' ? second : first;
            if (thumb) wheelParts.set(thumb.id, { field, height, part: 'thumb' });
            const start = parentY + y;
            const move = (model, event) => Number.isFinite(event.y)
                ? { ...model, parameters: { ...model.parameters, [field]: clamp(1 - (event.y - start) / height, 0, 1) } }
                : model;
            bind(node.id, 'press', `begin:${field}:${state}`, (model, event) =>
                move({ ...model, performanceDrag: field }, event));
            bind(node.id, 'drag', `move:${field}:${state}`, (model, event) =>
                model.performanceDrag === field ? move(model, event) : model);
            for (const event of ['release', 'cancel']) {
                bind(node.id, event, 'end:' + field, model => ({
                    ...model, performanceDrag: null,
                    parameters: field === 'bend' ? { ...model.parameters, bend: 0.5 } : model.parameters,
                }));
            }
        }
        if (label === 'Octave down' || label === 'Octave up') {
            const step = label === 'Octave down' ? -12 : 12;
            bind(node.id, 'press', step < 0 ? 'octaveDown' : 'octaveUp', model => shift(model, step));
        }
        if (label === rangeLabel && width > 0) {
            const start = parentX + x;
            const move = (model, event) => {
                const fraction = clamp((event.x - start) / width, 0, 1);
                return Number.isFinite(fraction) ? goTo(model, 12 * Math.round((21 + 87 * fraction - 24) / 12)) : model;
            };
            bind(node.id, 'press', 'rangePress:' + state,
                (model, event) => move({ ...model, draggingRange: true }, event));
            bind(node.id, 'drag', 'rangeDrag:' + state,
                (model, event) => model.draggingRange ? move(model, event) : model);
            for (const event of ['release', 'cancel'])
                bind(node.id, event, 'rangeRelease', model => ({ ...model, draggingRange: false }));
        }
        const note = node.children.map(keyboardNote).find(value => value !== null);
        if (note !== undefined) {
            const source = 'pointer:' + note;
            bind(node.id, 'press', 'play:' + source, model => playKey(model, source, note + model.base - keyboardBase));
            for (const event of ['release', 'cancel'])
                bind(node.id, event, 'release:' + source, model => releaseKey(model, source));
        }
        if (node.id === (percussion ? 'main/percussion-stage' : 'main/kit-stage')) {
            const viewBox = props.attributes.viewBox.split(/\s+/).map(Number);
            const stage = { x: parentX + x, y: parentY + y, width, height };
            if (percussion) bindPercussionStage({ stage, viewBox, bind, drumOnly, action: 'strikePercussion:' + state });
            else bindKitStage({ stage, viewBox, geometry: importedDesign.kitGeometry, bind, action: 'strikeKit:' + state });
        }
        for (const child of node.children) visit(child, parentX + x, parentY + y);
    }

    visit(document.root, 0, 0);
    bindingsByDocument.set(document, [...bindings, ...presets.bindings(document)]);
}

for (const [state, document] of Object.entries(documents)) configure(document, state);

const pro = buildProStudio(groups, importedDesign, pinned, actions, drumOnly ? {
    pinTemplateName: 'Pulse Width',
    pinTemplateId: 'main/parameter-Circuit-Pulse-Width',
    pinTemplateValue: '1.00 ms',
    displayValue: (name, value) => {
        if (name === 'Pulse Width') return (0.1 + 9.9 * value).toFixed(2) + ' ms';
        if (name === 'Attack Gate') return (20 * value).toFixed(1) + ' ms';
        return value >= 0.5 ? 'On' : 'Off';
    },
    updateValue: (model, name, value) => ({ ...model, proValues: {
        ...model.proValues, [name]: name === 'Pitch Sigh' ? Number(value >= 0.5) : value,
    } }),
} : percussion ? {
    pinTemplateName: 'Shimmer',
    pinTemplateId: 'main/parameter-Gong-Shimmer',
    pinTemplateValue: '55%',
} : {
    pinTemplateName: 'Beater',
    pinTemplateId: 'main/parameter-Kick-Beater',
    pinTemplateValue: 'Felt',
    parameterName: (group, label) => label === 'Head tension' ? group + ' tension' : label,
});

mount(createApp({
    initialState: { mode: 'easy', proGroup: drumOnly ? 'Circuit' : percussion ? 'Gong' : 'Kick', pins: [], proValues: {}, dragging: null, base: keyboardBase, held: {}, stick: initialStick, dial: null,
        parameters: { ...Object.fromEntries(dials.map(d => [d.field, d.initial])), pedal: percussion ? 0 : 0.9, bend: 0.5, modulation: 0 },
        strike: null, contact: null },
    actions,
    render: model => {
        const inPro = model.mode === 'pro';
        const inPinned = !inPro && model.pins.length > 0;
        const document = inPro ? groups[model.proGroup] : inPinned ? pinned : importedDesign;
        const studio = pro.materialize(document, model, inPro, inPinned);
        return Design({
            document: { ...document, root: repaint(studio.root, model, new Set(Object.values(model.held)), wheelsByDocument.get(document)) },
            actions: Object.fromEntries(Object.keys(actions).map(name => [name, name])),
            bindings: { ...importedBindings, revision: document.source.revision, bindings: [...bindingsByDocument.get(document), ...studio.bindings] },
            viewport: { width: 1280, height: 800 },
        });
    },
}));
