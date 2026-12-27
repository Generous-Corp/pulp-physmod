import { presetStrip } from '../../ui/preset_strip.mjs';
import { createApp, Design, mount } from '@vellum/ui';
import { importedDesign, importedBindings } from '@vellum/imported';
import { buildProStudio } from '../../ui/pro_studio.mjs';
import { bindModalStage } from './stage.mjs';

const groups = importedDesign.studioProGroups;
const pinned = importedDesign.studioPinnedEasy;
const { bars } = importedDesign.modalGeometry;
const actions = {};
const presets = presetStrip(actions, [
    { name: 'Heavy · Hall', values: { malletMass: 0.76, room: 0.55, contactTime: 0.62 } },
    { name: 'Light · Near', values: { malletMass: 0.24, room: 0.08, contactTime: 0.14 } },
], 'parameters');
const bindingsByDocument = new Map();
const wheelFields = { 'Pitch bend wheel': 'bend', 'Modulation wheel': 'modulation', 'Let ring pedal': 'letRing' };
const wheelsByDocument = new Map();
const keys = 'awsedftgyhujkolp;';
const keyboardBase = 36;
const keyboardNote = node => {
    const match = /^main\/browser-svg-anchor-performance-keyboard:\d+_note-(\d+)(?::shape)?$/.exec(node.id);
    return match ? Number(match[1]) : null;
};

const dials = [{ field: 'hardness', initial: 0.68, authored: 0.55, sourceText: 'Medium', label: 'Mallet' },
    { field: 'strikePoint', initial: 0.5, sourceText: 'Centre', label: 'Strike Point' },
    { field: 'decay', initial: 0.52, sourceText: '2.6 s', label: 'Decay' },
    { field: 'material', initial: 0.3, sourceText: 'Rosewood', label: 'Material' },
    { field: 'tubeLevel', initial: 0, authored: 0.65, sourceText: '65%', label: 'Resonators' }];
const mallets = { Yarn: 0.2, Rubber: 0.68, Wood: 0.85, Brass: 1.0 };
function malletName(hardness) {
    return Object.keys(mallets).reduce((best, name) =>
        Math.abs(mallets[name] - hardness) < Math.abs(mallets[best] - hardness) ? name : best);
}
function buttonMallet(node) {
    if (node.properties?.tagName !== 'button') return undefined;
    return [...walk(node)].find(child => Object.hasOwn(mallets, child.text))?.text;
}
const dialPoint = (angle, radius) => {
    const radians = (angle - 90) * Math.PI / 180;
    return `${28 + radius * Math.cos(radians)} ${28 + radius * Math.sin(radians)}`;
};
const rangeLabel = 'Keyboard range map: click to move the keyboard';
const lowestBar = bars[0].note;
const highestBar = bars.at(-1).note;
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
const ivory = [...walk(importedDesign.root)].find(node => keyboardNote(node) === 60).properties.path.fill;

function playKey(model, source, note) {
    if (model.held[source] !== undefined) return model;
    const closest = bars.reduce((best, bar) =>
        Math.abs(bar.note - note) < Math.abs(best.note - note) ? bar : best);
    return { ...model, held: { ...model.held, [source]: note }, strike: {
        serial: (model.strike?.serial ?? 0) + 1, note: closest.note, position: model.parameters.strikePoint,
    } };
}

function releaseKey(model, source) {
    if (model.held[source] === undefined) return model;
    const { [source]: released, ...held } = model.held;
    return { ...model, held };
}

function repaint(node, model, notes, wheelParts, keyboard = false, range = false, dial = null) {
    node = presets.paint(node, model);
    keyboard ||= node.id === 'main/performance-keyboard';
    range ||= node.properties?.attributes?.['aria-label'] === rangeLabel;
    const offset = model.base - keyboardBase;
    const eventNote = keyboardNote(node);
    const active = eventNote !== null && notes.has(eventNote + offset);
    const inRange = eventNote !== null && eventNote + offset >= lowestBar && eventNote + offset <= highestBar;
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
    const mallet = buttonMallet(node);
    if (mallet && malletName(model.parameters.hardness) !== 'Rubber') {
        const backgroundColor = malletName(model.parameters.hardness) === mallet ? '#7fb2f066' : '#00000000';
        next = { ...next, properties: { ...next.properties, paint: { ...next.properties.paint, backgroundColor } } };
    }
    if (dial) {
        const value = model.parameters[dial.field];
        const angle = -135 + 270 * value;
        const end = Math.max(-134.5, angle);
        if (node.text === dial.sourceText) {
            const material = model.parameters.material;
            const decay = 1.6 * Math.pow(2, 3 * (value - 0.52)) * Math.pow(5 / 1.6, (material - 0.3) / 0.7);
            const materials = ['Damped wood', 'Rosewood', 'Wood–metal', 'Metal'];
            const materialLabel = materials[Math.min(materials.length - 1, Math.floor(value * materials.length))];
            const text = dial.field === 'decay' ? decay.toFixed(1) + ' s'
                : dial.field === 'material' ? materialLabel
                    : dial.field === 'hardness' ? malletName(value)
                        : dial.field === 'strikePoint' && Math.abs(value - 0.5) < 0.005 ? 'Centre'
                            : Math.round(value * 100) + '%';
            next = { ...next, text };
        }
        let d;
        if (/_indicator-arc-c[0-4]$/.test(node.id))
            d = `M${dialPoint(-135, 25)}A25 25 0 ${end > 45 ? 1 : 0} 1 ${dialPoint(end, 25)}`;
        if (/_indicator-needle-c[0-4]$/.test(node.id))
            d = `M${dialPoint(angle, 4)}L${dialPoint(angle, 11)}`;
        if (d && path && value !== (dial.authored ?? dial.initial))
            next = { ...next, properties: { ...next.properties, path: { ...path, d } } };
    }
    if (node.id.endsWith('_bar-' + model.pressedBar))
        next = { ...next, compositing: { ...next.compositing, opacity: 1 } };
    if (eventNote !== null) {
        const black = [1, 3, 6, 8, 10].includes(eventNote % 12);
        if (path && active)
            next = { ...next, properties: { ...next.properties, path: { ...path, fill: '#7FB2F0' } } };
        else if (path && offset && !black && !node.id.endsWith(':shape'))
            next = { ...next, properties: { ...next.properties, path: { ...path, fill: inRange ? ivory : '#74747a' } } };
        if (black && !node.id.endsWith(':shape') && (active || offset))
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
        const description = model.base > lowestBar ? 'more notes below' :
            model.base + 48 < highestBar ? 'more notes above' : 'whole range in view';
        next = { ...next, text: `C${first}–C${first + 4} · ${description} · Z X octave · A–K play` };
    }
    return { ...next, children: next.children.map(child => repaint(child, model, notes, wheelParts, keyboard, range, dial)) };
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
        const mallet = buttonMallet(node);
        if (mallet) bind(node.id, 'press', 'chooseMallet:' + mallet, model => ({
            ...model, parameters: { ...model.parameters, hardness: mallets[mallet] },
        }));
        const field = wheelFields[label];
        if (field && height > 0) {
            const children = node.children.filter(child => child.kind === 'view');
            const [first, second] = children;
            if (field === 'letRing' && first)
                wheelParts.set(first.id, { field, height, part: 'fill' });
            const thumb = field === 'letRing' ? second : first;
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
        if (node.id === 'main/modal-stage') {
            // Captured stages can sit at different positions in Easy and Pro.
            const viewBox = props.attributes.viewBox.split(/\s+/).map(Number);
            const stage = { x: parentX + x, y: parentY + y, width, height };
            bindModalStage({ stage, viewBox, bars, bind, action: 'strikeBar:' + state });
        }
        for (const child of node.children) visit(child, parentX + x, parentY + y);
    }

    visit(document.root, 0, 0);
    bindingsByDocument.set(document, [...bindings, ...presets.bindings(document)]);
}

configure(importedDesign, 'Easy');
if (pinned) configure(pinned, 'Pinned');
for (const [group, document] of Object.entries(groups)) configure(document, group);

const proFields = { Room: 'room', Distance: 'distance', 'Stereo spread': 'width', Tail: 'tail',
    'Tuning ratio': 'tuningRatio', 'Bar damping': 'barDamping', 'Overtone tilt': 'overtoneTilt', Detune: 'detune',
    'Tube level': 'tubeLevel', 'Tube tuning': 'tubeTuning', 'Tube damping': 'tubeDamping',
    'Mallet mass': 'malletMass', 'Contact time': 'contactTime', 'Dead stroke': 'deadStroke', 'Roll speed': 'rollSpeed' };
function proLabel(name, value) {
    switch (name) {
        case 'Distance': return (0.5 + 2.5 * value).toFixed(1) + ' m';
        case 'Tail': return (0.3 + 3 * value).toFixed(1) + ' s';
        case 'Tuning ratio': {
            const stretch = Math.pow(2, 0.5 * (value - 0.5));
            return `1 : ${(3.9 * stretch).toFixed(2)} : ${(9.2 * stretch).toFixed(2)}`;
        }
        case 'Mallet mass': return Math.round(45 * (1 + 0.6 * (value - 0.45))) + ' g';
        case 'Contact time': return (0.9 * (1 + 2.5 * (value - 0.3))).toFixed(2) + ' ms';
        case 'Roll speed': return value * 24 < 1 ? 'Off' : (value * 24).toFixed(1) + ' Hz';
        case 'Dead stroke': return value === 0 ? 'Off' : Math.round(value * 100) + '%';
        case 'Tube tuning': return Math.round(200 * (value - 0.5)) + ' ct';
        case 'Detune': return Math.round(60 * (value - 0.5)) + ' ct';
        default: return Math.round(value * 100) + '%';
    }
}
const pro = buildProStudio(groups, importedDesign, pinned, actions, {
    pinTemplateName: 'Distance',
    pinTemplateId: 'main/parameter-Space-Distance',
    pinTemplateValue: '1.5 m',
    enabled: name => Object.hasOwn(proFields, name),
    readValue: (model, name) => model.parameters[proFields[name]],
    updateValue: (model, name, value) => ({ ...model,
        parameters: { ...model.parameters, [proFields[name]]: value } }),
    displayValue: proLabel,
});

mount(createApp({
    initialState: { mode: 'easy', proGroup: 'Mallet', pins: [], dragging: null, strike: null, pressedBar: null, held: {}, base: keyboardBase, draggingRange: false, dial: null,
        parameters: { ...Object.fromEntries(dials.map(({field, initial}) => [field, initial])), distance: 0.4, tail: 0.5, width: 0, room: 0,
            tuningRatio: 0.5, barDamping: 0.3, overtoneTilt: 0.55, detune: 0.5,
            tubeTuning: 0.5, tubeDamping: 0.3,
            malletMass: 0.45, contactTime: 0.3, deadStroke: 0, rollSpeed: 0, bend: 0.5, modulation: 0, letRing: 0 } },
    actions,
    render: model => {
        const inPro = model.mode === 'pro';
        const inPinned = !inPro && pinned && model.pins.length > 0;
        const document = inPro ? groups[model.proGroup] : inPinned ? pinned : importedDesign;
        const studio = pro.materialize(document, model, inPro, Boolean(inPinned));
        const notes = new Set(Object.values(model.held));
        return Design({
            document: { ...document, root: repaint(studio.root, model, notes, wheelsByDocument.get(document)) },
            actions: Object.fromEntries(Object.keys(actions).map(name => [name, name])),
            bindings: { ...importedBindings, revision: document.source.revision,
                bindings: [...bindingsByDocument.get(document), ...studio.bindings] },
            viewport: { width: 1280, height: 800 },
        });
    },
}));
