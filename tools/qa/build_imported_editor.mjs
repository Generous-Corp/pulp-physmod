// Build the native editor bundle from two Vellum-materialized browser imports.
import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { existsSync } from 'node:fs';
import { cp, mkdir, mkdtemp, readFile, rm, writeFile } from 'node:fs/promises';
import { basename, dirname, join, resolve } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { runInNewContext } from 'node:vm';

const strictInteractions = process.argv.at(-1) === '--strict-interactions';
const arguments_ = process.argv.slice(2, strictInteractions ? -1 : undefined);
const trumpet = arguments_.at(0) === '--trumpet';
const piano = arguments_.at(0) === '--prepared-piano';
const modal = arguments_.at(0) === '--modal';
const kit = arguments_.at(0) === '--kit';
const percussion = arguments_.at(0) === '--percussion';
const gong = arguments_.at(0) === '--gong';
const vaDrum = arguments_.at(0) === '--va-drum';
if (trumpet || piano || modal || kit || percussion || gong || vaDrum) arguments_.shift();
const [vellum, easyProject, proProject, outputPath, ...extraProProjects] = arguments_;
const validCounts = vaDrum ? [5] : gong ? [7] : percussion || kit ? [8] : trumpet ? [8] : modal ? [8] : [4, 7, 8];
if (!validCounts.includes(arguments_.length)) {
    console.error('Usage: node build_imported_editor.mjs [--trumpet|--prepared-piano|--modal|--kit|--percussion|--gong|--va-drum] VELLUM_CHECKOUT_OR_INSTALLED_SDK_ROOT EASY_PROJECT FIRST_PRO_PROJECT OUTPUT.js [SECOND_PRO_PROJECT THIRD_PRO_PROJECT PRO_SPACE_PROJECT [PINNED_EASY_PROJECT]] [--strict-interactions]');
    process.exit(2);
}

const output = resolve(outputPath);
const entry = fileURLToPath(new URL(percussion || gong || vaDrum ? '../../gong/ui/physical_studio.jsx' : kit ? '../../pulp-kit/ui/physical_studio.jsx' : trumpet ? '../../trumpet/ui/physical_studio.jsx'
    : piano ? '../../prepared-piano/ui/physical_studio.jsx'
        : modal ? '../../modal-instrument/ui/physical_studio.jsx'
            : '../../bowed-string/ui/physical_studio.jsx', import.meta.url));
const generated = join('ui', 'generated');
const assetFiles = join('assets', 'generated', 'main', 'files');
const materialized = 'main.materialized.json';
const installed = existsSync(resolve(vellum, 'design-ir/src/index.js')) &&
    existsSync(resolve(vellum, 'ui/src/index.js'));
const designPackage = resolve(vellum, installed ? 'design-ir' : 'packages/vellum-design-ir');
const uiPackage = resolve(vellum, installed ? 'ui' : 'packages/vellum-ui');
const { collectBrowserInteractionCoverage, emptyAuthoredOverlay } = await import(pathToFileURL(
    resolve(designPackage, 'src/index.js')));

async function document(project) {
    return JSON.parse(await readFile(join(project, generated, materialized), 'utf8'));
}

function bowedHeader(design) {
    function descend(node, x = 0, y = 0) {
        const layout = node.properties?.layout;
        const left = x + (layout?.x ?? 0);
        const top = y + (layout?.y ?? 0);
        if (node.text === 'Bowed strings') return [{ node, x: left, y: top }];
        return node.children.flatMap(child => descend(child, left, top));
    }

    const family = descend(design.root);
    assert.equal(family.length, 1, 'Expected one imported Bowed strings family heading');
    // The visual header begins with the indicator and instrument title, then
    // the family heading. Recover the title by its shared row and its text.
    function titleNodes(node, x = 0, y = 0) {
        const layout = node.properties?.layout;
        const left = x + (layout?.x ?? 0);
        const top = y + (layout?.y ?? 0);
        if (/^(Cello|Violin|Viola|Double Bass)$/.test(node.text ?? '') &&
            left < family[0].x && Math.abs(top - family[0].y) < 4) {
            return [{ id: node.id, x: left, y: top, width: layout.width, height: layout.height }];
        }
        return node.children.flatMap(child => titleNodes(child, left, top));
    }

    const title = titleNodes(design.root);
    assert.equal(title.length, 1, 'Expected one imported bowed-string title beside the family heading');
    assert.ok(title[0].width > 0 && title[0].height > 0, 'Imported title needs a positive hit box');
    return { ...title[0], familyId: family[0].node.id };
}

const easy = await document(easyProject);
try {
    const geometry = kit ? 'kitGeometry' : trumpet ? 'trumpetGeometry' : modal ? 'modalGeometry' : 'stringGeometry';
    const file = kit ? 'kit-geometry.json' : trumpet ? 'trumpet-geometry.json' : modal ? 'modal-geometry.json' : 'string-geometry.json';
    easy[geometry] = JSON.parse(await readFile(resolve(easyProject, '..', '..', file), 'utf8'));
} catch (error) {
    if (kit || modal || error.code !== 'ENOENT') throw error;
}
const woodwind = easy.trumpetGeometry?.woodwind;
if (trumpet && !woodwind && easy.trumpetGeometry) {
    const { instrument, valves } = easy.trumpetGeometry;
    const expected = {
        'french-horn-bb': 4, 'piccolo-trumpet': 4, euphonium: 4, 'eb-tuba': 4, 'bass-tuba': 4,
        'alto-trombone': 0, 'tenor-trombone': 0, 'tenor-bass-trombone': 1,
        'bass-trombone': 2, 'double-bass-trombone': 2,
    }[instrument] ?? 3;
    assert.equal(valves.length, expected, `${instrument} needs ${expected} valve or rotor targets`);
}
const groups = vaDrum ? ['Circuit'] : gong ? ['Gong', 'Beater', 'Space'] : percussion ? ['Gong', 'Drum', 'Beater', 'Space'] : kit ? ['Kick', 'Snare', 'Toms', 'Cymbals'] : trumpet
    ? woodwind ? ['Breath', 'Resonance', 'Performance', 'Space'] : ['Breath', 'Tube', 'Mute', 'Space']
    : piano ? ['Hammer', 'Preparations', 'Strings', 'Space']
        : modal ? ['Mallet', 'Bars', 'Resonators', 'Space'] : ['Bow', 'Strings', 'Body', 'Space'];
const proDocs = Object.fromEntries(await Promise.all(
    [proProject, ...extraProProjects.slice(0, groups.length - 1)].map(async (project, index) =>
        [groups[index], await document(project)]),
));
const pinnedProject = extraProProjects[groups.length - 1];
const pinned = pinnedProject ? await document(pinnedProject) : null;
const bowed = !trumpet && !piano && !modal && !kit && !percussion && !gong && !vaDrum;
if (bowed) {
    easy.instrumentHeader = bowedHeader(easy);
    for (const design of [...Object.values(proDocs), ...(pinned ? [pinned] : [])]) {
        design.instrumentHeader = bowedHeader(design);
    }
}
if (woodwind) {
    // The keyboard and knobs reference paint servers owned by the stage SVG.
    // Gesture coverage by itself also passes when those fills disappear.
    function* nodes(node) {
        yield node;
        for (const child of node.children) yield* nodes(child);
    }
    for (const [state, design] of [['Easy', easy], ['Pinned', pinned]]) {
        const gradients = [...nodes(design.root)].filter(node =>
            typeof node.properties?.path?.fill?.kind === 'string');
        for (let i = 0; i < 5; ++i)
            assert.ok(gradients.some(node => node.id.startsWith('main/browser-svg-anchor-dial-c' + i)),
                `${state} woodwind knob ${i} lost its gradient fill`);
        assert.ok(gradients.some(node => /^main\/browser-svg-anchor-performance-keyboard:.*_note-/.test(node.id)),
            `${state} woodwind keyboard lost its gradient fills`);
    }
}
for (const pro of [...Object.values(proDocs), ...(pinned ? [pinned] : [])]) {
    for (const asset of pro.assets) {
        if (!easy.assets.some(candidate => candidate.contentHash === asset.contentHash &&
                candidate.mimeType === asset.mimeType && candidate.uri === asset.uri)) {
            throw new Error(`The Pro capture references an asset outside the Easy bundle: ${asset.uri}`);
        }
    }
}
// A resting path captured at a different origin will jump on the first
// vibration frame, even when pointer and gesture verification passes.
if (easy.stringGeometry) {
    const paths = function* (node) {
        if (node.kind === 'path') yield node;
        for (const child of node.children) yield* paths(child);
    };
    for (const [state, design] of Object.entries({ Easy: easy, ...proDocs, ...(pinned && { Pinned: pinned }) })) {
        const stagePaths = [...paths(design.root)].filter(node =>
            node.id.startsWith('main/browser-svg-anchor-cello-stage:'));
        for (const [index, string] of easy.stringGeometry.strings.entries()) {
            const core = stagePaths.filter(node => node.id.endsWith(`_string-${index}`));
            const shine = stagePaths.filter(node => node.id.endsWith(`_string-${index}-shine:shape`));
            const label = `${state}, string ${index + 1}`;
            assert.equal(core.length, 1, `${label} requires one live string path`);
            assert.equal(shine.length, 1, `${label} requires one live highlight path`);
            if (easy.stringGeometry.separateStringShadow) {
                const shadow = stagePaths.filter(node => node.id.endsWith(`_string-${index}-shadow:shape`));
                assert.equal(shadow.length, 1, `${label} requires one live shadow path`);
                assert.equal(shadow[0].properties.path.d, core[0].properties.path.d, `${label} shadow separated`);
            } else {
                assert.ok(core[0].properties.dropShadow, `${label} lost its moving shadow`);
            }
            const d = core[0].properties.path.d;
            assert.equal(shine[0].properties.path.d, d, `${label} highlight has different geometry`);
            const points = d.match(/[ML]-?[\d.]+ -?[\d.]+/g);
            for (const [point, x, y] of [[points?.[0], string.nutX, string.nutY],
                [points?.at(-1), string.bridgeX, string.bridgeY]]) {
                const [actualX, actualY] = point?.slice(1).split(' ').map(Number) ?? [];
                assert.ok(Math.abs(actualX - x) <= 0.051 && Math.abs(actualY - y) <= 0.051,
                    `${label} imported endpoint ${point} missed ${x}, ${y}`);
            }
        }
    }
}
easy.studioProGroups = proDocs;
if (pinned) easy.studioPinnedEasy = pinned;

const proValue = key => state => key === 'Bow|Bow position' ? state.position
    : key === 'Bow|Bow speed' ? state.bowSpeed
    : key === 'Bow|Rosin grip' ? state.rosinGrip
    : key === 'Bow|Bow width' ? state.bowWidth
    : key === 'Bow|Bow change noise' ? state.bowChangeNoise
    : key === 'Bow|Attack' ? state.bowAttack
    : key === 'Space|Room' ? state.roomMix
    : key === 'Space|Early reflections' ? state.roomEarly
    : key === 'Space|Tail' ? state.roomTail
    : key === 'Space|Distance' ? state.pickupDistance
    : key === 'Space|Stereo width' ? state.stereoWidth
    : key === 'Strings|Finger noise' ? state.fingerNoise
    : key === 'Body|Body size' ? state.bodySize
    : key === 'Body|Wood' ? state.wood
    : key === 'Body|Resonance' ? state.resonance
    : key === 'Body|Wolf tone' ? state.wolfTone
    : key === 'Strings|Stiffness' ? state.stiffness
    : key === 'Strings|Sympathetic ring' ? state.sympatheticRing
    : key === 'Strings|Tuning' ? state.tuning
    : key === 'Body|Tone' ? state.tone
    : key === 'Space|Output level' ? state.outputLevel
    : key === 'Strings|String damping' ? state.damping : state.proValues[key];

async function verifyEditor(runtime, overlays, timers) {
    let rendered = JSON.parse(runtime.renderJSON());
    const nodes = node => [node, ...node.children.flatMap(nodes)];
    const coverage = {};
    // Compare full selected and resting appearances with the imported controls.
    // A model-only test misses a stale shadow or label left on the initial option.
    const selectedSegment = button =>
        button.properties?.attributes?.class === 'seg' && button.properties.paint?.boxShadow;
    const accent = nodes(easy.root).find(selectedSegment)?.properties.paint.backgroundColor?.slice(0, 7);
    assert.match(accent, /^#[0-9a-f]{6}$/i, 'Missing captured segment accent');
    const verifySegments = design => {
        const buttons = nodes(design.root).find(row => row.children.some(selectedSegment))?.children
            .filter(child => child.name === 'button');
        assert.ok(buttons?.length >= 2, 'Missing captured segmented control');
        assert.equal(buttons.filter(selectedSegment).length, 1, 'Expected one captured selection');
        const appearance = ({ backgroundColor, borderRadius, boxShadow }, color) =>
            ({ backgroundColor, borderRadius, boxShadow, color });
        const label = button => nodes(button).find(child => child.text?.trim());
        const captured = button => appearance(button.properties.paint, label(button).properties.text.color);
        const active = captured(buttons.find(selectedSegment));
        const inactive = captured(buttons.find(button => !selectedSegment(button)));
        const snapshot = runtime.snapshotStateJSON();
        for (const target of buttons) {
            act(target.id, 'press', null);
            const tree = new Map(nodes(rendered.tree).map(node => [node.id, node]));
            for (const button of buttons) {
                const current = tree.get(button.id);
                const actual = appearance(current.style, label(current).style.color);
                assert.deepEqual(actual, button === target ? active : inactive,
                    'Wrong segment appearance for ' + current.events.press + ' after pressing ' + target.id);
            }
        }
        rendered = JSON.parse(runtime.restoreStateJSON(snapshot));
    };
    // A bound key can still have a dead spot if its printed octave intercepts
    // the pointer. Check both the imported and rendered text in every family.
    const verifyKeyboardLabels = (name, design) => {
        const keyboard = nodes(design.root).find(node => node.id === 'main/performance-keyboard');
        assert.ok(keyboard, `${name} is missing its imported keyboard`);
        const labels = nodes(keyboard).filter(node => node.kind === 'text' && /^C\d$/.test(node.text));
        assert.ok(labels.length, `${name} is missing its printed octave labels`);
        const tree = new Map(nodes(rendered.tree).map(node => [node.id, node]));
        for (const label of labels) {
            const id = `${name} ${label.text} (${label.id})`;
            assert.equal(label.properties.computedStyles?.['pointer-events'], 'none',
                `${id} needs a click-through SVG import. Reimport with an updated Vellum SDK.`);
            const current = tree.get(label.id);
            assert.equal(current?.style?.pointerEvents, 'none', `${id} blocks its key in the native tree`);
            for (const event of ['press', 'release', 'cancel']) {
                assert.ok(!current.events?.[event], `${id} must let its key handle the ${event}`);
            }
        }
    };
    const audit = (name, design) => {
        if (design === easy || design === pinned) {
            if (strictInteractions) verifyKeyboardLabels(name, design);
            verifySegments(design);
        }
        const bindings = nodes(rendered.tree).flatMap(node => Object.entries(node.events ?? {})
            .map(([event, action]) => ({ resolvedNodeId: node.id, event, action })));
        coverage[name] = collectBrowserInteractionCoverage(design, bindings);
        if (strictInteractions && coverage[name].status === 'bound') {
            const requirements = collectBrowserInteractionCoverage(design, []).missing;
            const buttons = nodes(design.root).filter(node => {
                const { tagName, attributes, computedStyles, layout } = node.properties ?? {};
                const role = attributes?.role?.trim().split(/\s+/)[0];
                return (tagName === 'button' || role === 'button' || node.name === 'button') &&
                    layout?.display !== 'none' && computedStyles?.display !== 'none' &&
                    !['hidden', 'collapse'].includes(computedStyles?.visibility);
            });
            for (const { id } of buttons) {
                if (!requirements.some(req => req.type === 'press' && req.owners[0] === id))
                    requirements.push({ owners: [id], type: 'press' });
            }
            coverage[name].buttonCount = buttons.length;
            const overlay = emptyAuthoredOverlay(design.source.key);
            overlay.bindings = requirements.map(({ owners: [nodeId], type: event }) => {
                const binding = bindings.find(candidate =>
                    candidate.resolvedNodeId === nodeId && candidate.event === event);
                assert.ok(binding?.action.startsWith('named:'), `Missing native action for ${nodeId} ${event}`);
                return { nodeId, event, action: binding.action.slice('named:'.length) };
            });
            overlays[name] = overlay;
        }
    };
    const model = () => JSON.parse(runtime.snapshotStateJSON()).state.model;
    const act = (nodeId, event, payload) => {
        const pending = [rendered.tree];
        while (pending.length) {
            const node = pending.pop();
            if (node.id === nodeId) {
                const action = node.events?.[event];
                assert.ok(action, `Missing ${event} binding on ${nodeId}`);
                rendered = JSON.parse(runtime.dispatchJSON(JSON.stringify({
                    protocol: runtime.protocol, action, payload,
                })));
                if (action.startsWith('named:togglePin:')) {
                    const current = nodes(rendered.tree).find(child => child.id === nodeId);
                    const selected = model().pins.includes(action.slice('named:togglePin:'.length));
                    const glyph = nodes(current).find(child => child.type === 'path');
                    assert.equal(current.style.backgroundColor, selected ? accent + '77' : '#ffffff14', action);
                    assert.equal(glyph.fill, selected ? '#ffffff' : '#a1a1a6', action);
                }
                return;
            }
            pending.push(...(node.children ?? []));
        }
        assert.fail(`Missing imported control ${nodeId}`);
    };

    audit('Easy', easy);
    const preset = action => nodes(rendered.tree).filter(node =>
        node.events?.press === 'named:' + action);
    const targets = preset('nextSound');
    assert.equal(targets.length, 2, 'Expected both a preset label and a forward button');
    const back = preset('previousSound');
    assert.equal(back.length, 1);
    const [field, first, second] = trumpet ? ['Room', 0.65, 0.08]
        : piano ? ['hammer', 0.82, 0.21] : modal ? ['malletMass', 0.76, 0.24]
        : vaDrum ? ['decay', 0.26, 0.76] : kit ? ['kick', 0.75, 0.38] : (percussion || gong) ? ['bloom', 0.82, 0.22] : ['wood', 0.72, 0.22];
    const readPreset = () => (trumpet ? model().proValues
        : modal || kit || percussion || gong || vaDrum ? model().parameters : model())[field];
    const original = model();
    const originalLabel = JSON.stringify(targets[0]);
    act(targets[1].id, 'press', null);
    assert.equal(readPreset(), first);
    assert.notEqual(JSON.stringify(preset('nextSound')[0]), originalLabel);
    act(targets[0].id, 'press', null);
    assert.equal(readPreset(), second);
    for (let i = 0; i < 2; i++) act(back[0].id, 'press', null);
    assert.deepEqual(model(), { ...original, sound: 0, originalSound: null });
    assert.equal(JSON.stringify(preset('nextSound')[0]), originalLabel);
    if (vaDrum) {
        const target = 'main/browser-svg-anchor-percussion-stage:hit-region';
        const findStage = (node, x = 0, y = 0) => {
            const { x: localX = 0, y: localY = 0, width, height } = node.properties.layout ?? {};
            x += localX;
            y += localY;
            if (node.id === 'main/percussion-stage') return { x, y, width, height };
            for (const child of node.children) {
                const stage = findStage(child, x, y);
                if (stage) return stage;
            }
        };
        const stage = findStage(easy.root);
        assert.ok(stage, 'Missing VaDrum stage');
        const scale = Math.min(stage.width / 772, stage.height / 400);
        const x = stage.x + stage.width / 2;
        const y = stage.y + stage.height / 2 - 12 * scale;
        const initial = model().strike;
        act(target, 'press', { x: x - 250 * scale, y });
        assert.deepEqual(model().strike, initial);
        act(target, 'press', { x, y });
        assert.equal(model().strike.pad, 'drum');
        assert.equal(model().strike.zone, 'centre');
        act(target, 'release', {});
        act(target, 'press', { x: x + 96 * scale, y });
        assert.equal(model().strike.zone, 'edge');
        act(target, 'release', {});
        const root = rendered.tree.id;
        act(root, 'keyDown', { key: 'a' });
        assert.equal(model().strike.note, 48);
        act(root, 'keyUp', { key: 'a' });
        assert.deepEqual(model().held, {});
        for (const field of ['tune', 'decay', 'tone', 'level']) {
            const dial = nodes(rendered.tree).find(node => node.events?.press === 'named:dialPress:' + field);
            assert.ok(dial, 'Missing VaDrum dial for ' + field);
            const before = model().parameters[field];
            act(dial.id, 'press', {});
            act(dial.id, 'drag', { deltaY: -20 });
            act(dial.id, 'release', {});
            assert.equal(model().parameters[field], before + 0.1);
        }
        act('main/studio-pro', 'press', {});
        audit('Pro Circuit', proDocs.Circuit);
        const pin = nodes(rendered.tree).find(node => node.events?.press === 'named:togglePin:Pulse Width');
        assert.ok(pin, 'Missing Pulse Width pin');
        act(pin.id, 'press', {});
        act('main/studio-easy', 'press', {});
        audit('Easy with pinned Pulse Width', pinned);
        const pinnedDial = 'main/parameter-Circuit-Pulse-Width';
        act(pinnedDial, 'press', {});
        act(pinnedDial, 'drag', { deltaY: -60 });
        act(pinnedDial, 'release', {});
        assert.ok(model().proValues['Pulse Width'] > 0.3);
        return coverage;
    }
    if (percussion) {
        const target = 'main/browser-svg-anchor-percussion-stage:hit-region';
        const control = action => {
            const node = nodes(rendered.tree).find(node => node.events?.press === 'named:' + action);
            assert.ok(node, 'Missing ' + action);
            return node.id;
        };
        const hit = (x, y, pad, zone) => {
            const serial = model().strike?.serial ?? 0;
            act(target, 'press', { x, y });
            assert.equal(model().strike.serial, serial + 1);
            assert.equal(model().strike.pad, pad);
            assert.equal(model().strike.zone, zone);
            act(target, 'drag', { x: x + 5, y });
            act(target, 'release', {});
            assert.equal(model().contact, null);
            assert.equal(model().strike.serial, serial + 1);
        };
        hit(537, 310, 'gong', 'centre');
        hit(687, 310, 'gong', 'edge');
        const serial = model().strike.serial;
        for (const [x, y] of [[945, 345], [1060, 345], [770, 160]]) {
            act(target, 'press', { x, y });
            act(target, 'release', {});
            assert.equal(model().strike.serial, serial);
        }
        for (const note of [49, 50]) {
            const id = control('play:pointer:' + note);
            act(id, 'press', {});
            assert.equal(model().strike.pad, note === 49 ? 'drum' : 'gong');
            act(id, 'release', {});
        }
        act(rendered.tree.id, 'keyDown', { key: 'a' });
        assert.equal(model().strike.note, 60);
        act(rendered.tree.id, 'keyUp', { key: 'a' });
        for (const field of ['beater','strikePoint','bloom','tension','size']) {
            const id = control('dialPress:' + field);
            const before = model().parameters[field];
            act(id, 'press', {});
            act(id, 'drag', { deltaY: -20 });
            act(id, 'release', {});
            assert.equal(model().parameters[field], before + 0.1);
        }
        for (const stick of ['Soft','Medium','Hard','Choke']) {
            act(control('stick:' + stick), 'press', {});
            assert.equal(model().stick, stick);
        }
        act('main/studio-pro', 'press', {});
        for (const [group, design] of Object.entries(proDocs)) {
            act(control('showProGroup:' + group), 'press', {});
            audit('Pro ' + group, design);
            const sliders = nodes(rendered.tree).filter(n => n.events?.press?.startsWith('named:sliderBegin:'));
            assert.equal(sliders.length, group === 'Beater' ? 3 : 4);
            for (const slider of sliders) {
                const name = slider.events.press.split('|').at(-1);
                act(slider.id, 'press', { x: 0 });
                assert.equal(model().proValues[name], 0);
                act(slider.id, 'drag', { x: 1280 });
                act(slider.id, 'release', {});
                assert.equal(model().proValues[name], 1);
            }
        }
        act(control('showProGroup:Gong'), 'press', {});
        act(control('togglePin:Shimmer'), 'press', {});
        act('main/studio-easy', 'press', {});
        audit('Easy with pinned Shimmer', pinned);
        const id = control('pinBegin:Shimmer');
        act(id, 'press', {});
        act(id, 'drag', { deltaY: 50 });
        act(id, 'release', {});
        assert.equal(model().proValues.Shimmer, 0.75);
        return coverage;
    }
    if (gong) {
        const target = 'main/browser-svg-anchor-percussion-stage:hit-region';
        const control = action => {
            const node = nodes(rendered.tree).find(node => node.events?.press === 'named:' + action);
            assert.ok(node, 'Missing ' + action);
            return node.id;
        };
        const glow = () => nodes(rendered.tree).find(node => node.id.endsWith('_gong-glow'))?.style.opacity;
        const pressActions = prefix => nodes(rendered.tree).map(node => node.events?.press)
            .filter(action => action?.startsWith('named:' + prefix))
            .map(action => action.slice('named:'.length + prefix.length));
        const dials = ['beater', 'strikePoint', 'bloom', 'size'];
        assert.deepEqual(pressActions('dialPress:'), dials);
        const hit = (x, y, zone) => {
            assert.equal(glow(), 0, 'Missing or stuck Gong highlight');
            const serial = model().strike?.serial ?? 0;
            act(target, 'press', { x, y });
            assert.equal(model().strike.serial, serial + 1);
            assert.equal(model().strike.pad, 'gong');
            assert.equal(model().strike.zone, zone);
            assert.ok(glow() > 0, 'A Gong strike must light the plate');
            act(target, 'drag', { x: x + 5, y });
            act(target, 'release', {});
            assert.equal(model().contact, null);
            assert.equal(glow(), 0, 'Gong highlight must clear on release');
            assert.equal(model().strike.serial, serial + 1);
        };
        hit(537, 310, 'centre');
        hit(687, 310, 'edge');
        const serial = model().strike.serial;
        for (const [x, y] of [[945, 345], [1060, 345], [770, 160]]) {
            act(target, 'press', { x, y });
            act(target, 'release', {});
            assert.equal(model().strike.serial, serial);
        }
        for (const note of [49, 50, 60]) {
            const id = control('play:pointer:' + note);
            act(id, 'press', {});
            assert.equal(model().strike.pad, 'gong');
            assert.equal(model().strike.note, note);
            act(id, 'release', {});
        }
        act(rendered.tree.id, 'keyDown', { key: 'a' });
        assert.equal(model().strike.pad, 'gong');
        assert.equal(model().strike.note, 60);
        act(rendered.tree.id, 'keyUp', { key: 'a' });
        for (const field of dials) {
            const id = control('dialPress:' + field);
            const before = model().parameters[field];
            act(id, 'press', {});
            act(id, 'drag', { deltaY: -20 });
            act(id, 'release', {});
            assert.equal(model().parameters[field], before + 0.1);
        }
        for (const stick of ['Soft', 'Medium', 'Hard', 'Choke']) {
            act(control('stick:' + stick), 'press', {});
            assert.equal(model().stick, stick);
        }
        act('main/studio-pro', 'press', {});
        for (const [group, design] of Object.entries(proDocs)) {
            act(control('showProGroup:' + group), 'press', {});
            audit('Pro ' + group, design);
            assert.deepEqual(pressActions('showProGroup:'), groups);
            assert.equal(glow(), 0, 'Missing Gong highlight in Pro ' + group);
            const sliders = nodes(rendered.tree).filter(n => n.events?.press?.startsWith('named:sliderBegin:'));
            assert.equal(sliders.length, group === 'Beater' ? 3 : 4);
            for (const slider of sliders) {
                const name = slider.events.press.split('|').at(-1);
                act(slider.id, 'press', { x: 0 });
                assert.equal(model().proValues[name], 0);
                act(slider.id, 'drag', { x: 1280 });
                act(slider.id, 'release', {});
                assert.equal(model().proValues[name], 1);
            }
        }
        act(control('showProGroup:Gong'), 'press', {});
        act(control('togglePin:Shimmer'), 'press', {});
        act('main/studio-easy', 'press', {});
        audit('Easy with pinned Shimmer', pinned);
        assert.deepEqual(pressActions('dialPress:'), dials);
        assert.equal(glow(), 0, 'Missing Gong highlight in pinned view');
        const id = control('pinBegin:Shimmer');
        act(id, 'press', {});
        act(id, 'drag', { deltaY: 50 });
        act(id, 'release', {});
        assert.equal(model().proValues.Shimmer, 0.75);
        return coverage;
    }
    if (kit) {
        const target = 'main/browser-svg-anchor-kit-stage:hit-region';
        const verifyHits = design => {
            function locate(node, x, y) {
                const box = node.properties.layout ?? {};
                x += box.x ?? 0;
                y += box.y ?? 0;
                if (node.id === 'main/kit-stage') return { ...box, x, y };
                for (const child of node.children) {
                    const found = locate(child, x, y);
                    if (found) return found;
                }
            }
            const stage = locate(design.root, 0, 0);
            const [left, top, width, height] = easy.kitGeometry.viewBox;
            const scale = Math.min(stage.width / width, stage.height / height);
            for (const [pad, radius, note] of [['ride', 0, 53], ['ride', 0.82, 59], ['kick', 0, 36]]) {
                const {cx, cy, rx} = easy.kitGeometry.pads.find(item => item.id === pad);
                const x = stage.x + stage.width / 2 + (cx + radius * rx - left - width / 2) * scale;
                const y = stage.y + stage.height / 2 + (cy - top - height / 2) * scale;
                const serial = model().strike?.serial ?? 0;
                act(target, 'press', { x, y });
                assert.equal(model().strike.note, note);
                assert.equal(model().strike.serial, serial + 1);
                act(target, 'drag', { x: x + 2, y });
                assert.equal(model().contact.x, x + 2);
                act(target, radius ? 'cancel' : 'release', { x, y });
                assert.equal(model().contact, null);
                assert.equal(model().strike.serial, serial + 1);
            }
        };
        verifyHits(easy);
        const control = action => {
            const node = nodes(rendered.tree).find(node => node.events?.press === 'named:' + action);
            assert.ok(node, 'Missing ' + action);
            return node.id;
        };
        const pointer = note => control('play:pointer:' + note);
        const key = (event, key) => act(rendered.tree.id, event, { key });
        for (const [note, expected] of [[36,36],[38,38],[41,41],[42,42],[45,45],[48,48],[49,49],[53,53]]) {
            const id = pointer(note);
            act(id, 'press', {});
            assert.equal(model().strike.note, expected);
            assert.equal(model().held['pointer:' + note], note);
            act(id, 'cancel', {});
            assert.deepEqual(model().held, {});
        }
        key('keyDown', 'a');
        assert.equal(model().strike.note, 36);
        const serial = model().strike.serial;
        key('keyDown', 'a');
        assert.equal(model().strike.serial, serial);
        key('keyUp', 'a');
        assert.deepEqual(model().held, {});
        key('keyDown', 'x');
        act(pointer(36), 'press', {});
        assert.equal(model().strike.note, 48);
        act(pointer(36), 'release', {});
        key('keyDown', 'z');
        assert.equal(model().base, 24);
        const pedal = control('begin:pedal:Easy');
        act(pedal, 'press', { y: 0 });
        act(pedal, 'drag', { y: 800 });
        act(pedal, 'release', {});
        act(pointer(42), 'press', {});
        assert.equal(model().strike.note, 46);
        act(pointer(42), 'release', {});
        for (const field of ['kick', 'snare', 'toms', 'cymbals', 'room']) {
            const dial = control('dialPress:' + field);
            const before = model().parameters[field];
            act(dial, 'press', {});
            act(dial, 'drag', { deltaY: -20 });
            assert.equal(model().parameters[field], before + 0.1);
            act(dial, 'release', {});
            assert.equal(model().dial, null);
        }
        for (const stick of ['Brushes','Rods','Mallets','Sticks']) {
            act(control('stick:' + stick), 'press', {});
            assert.equal(model().stick, stick);
            assert.equal(nodes(rendered.tree).filter(node => node.text === stick).length, 2);
        }
        act('main/studio-pro', 'press', {});
        assert.equal(model().mode, 'pro');
        const rows = {
            Kick: ['Beater', 'Kick tension', 'Port'],
            Snare: ['Wires', 'Snare tension', 'Rim tone'],
            Toms: ['Tuning', 'Sustain', 'Resonant head'],
            Cymbals: ['Wash', 'Bell level', 'Hi-hat openness'],
        };
        for (const [group, names] of Object.entries(rows)) {
            act(control('showProGroup:' + group), 'press', {});
            assert.equal(model().proGroup, group);
            audit('Pro ' + group, proDocs[group]);
            verifyHits(proDocs[group]);
            for (const name of names) {
                const id = control('sliderBegin:' + group + '|' + name);
                act(id, 'press', { x: 0 });
                assert.equal(model().proValues[name], 0);
                act(id, 'drag', { x: group === 'Kick' ? 0 : 1280 });
                act(id, 'release', {});
                assert.equal(model().proValues[name], group === 'Kick' ? 0 : 1);
                assert.equal(model().dragging, null);
            }
        }
        assert.equal(model().proValues['Kick tension'], 0);
        assert.equal(model().proValues['Snare tension'], 1);
        act(control('showProGroup:Kick'), 'press', {});
        act(control('togglePin:Beater'), 'press', {});
        act('main/studio-easy', 'press', {});
        assert.equal(model().mode, 'easy');
        audit('Easy with pinned Beater', pinned);
        const pin = control('pinBegin:Beater');
        act(pin, 'press', {});
        act(pin, 'drag', { deltaY: -50 });
        act(pin, 'release', {});
        assert.equal(model().proValues.Beater, 0.25);
        act('main/studio-pro', 'press', {});
        act(control('togglePin:Kick tension'), 'press', {});
        act(control('showProGroup:Snare'), 'press', {});
        act(control('togglePin:Snare tension'), 'press', {});
        act(control('togglePin:Wires'), 'press', {});
        assert.deepEqual(model().pins, ['Beater', 'Kick tension', 'Snare tension']);
        act('main/studio-easy', 'press', {});
        for (const name of model().pins) control('pinBegin:' + name);
        return coverage;
    }
    if (modal) {
        function verifyStage(design) {
            const stageId = 'main/modal-stage';
            const find = (node, x = 0, y = 0) => {
                const box = node.properties?.layout ?? {};
                x += box.x ?? 0;
                y += box.y ?? 0;
                if (node.id === stageId) return { x, y, width: box.width, height: box.height };
                for (const child of node.children) {
                    const stage = find(child, x, y);
                    if (stage) return stage;
                }
            };
            const stage = find(design.root);
            const scale = Math.min(stage.width / 772, stage.height / 400);
            const target = 'main/browser-svg-anchor-modal-stage:hit-region';
            for (const bar of easy.modalGeometry.bars) {
                for (const position of [0.1, 0.5, 0.5]) {
                    const serial = model().strike?.serial ?? 0;
                    act(target, 'press', {
                        x: stage.x + (stage.width - 772 * scale) / 2 + (bar.x + bar.width / 2) * scale,
                        y: stage.y + (stage.height - 400 * scale) / 2 + (bar.y + position * bar.height) * scale,
                    });
                    assert.equal(model().strike.note, bar.note);
                    assert.equal(model().strike.serial, serial + 1);
                    assert.ok(Math.abs(model().strike.position - position) < 1e-8);
                }
            }
        }

        const key60 = nodes(rendered.tree).find(node => node.events?.press === 'named:play:pointer:60');
        assert.ok(key60, 'No mouse binding on the imported C4 key');
        act(key60.id, 'press', null);
        assert.equal(model().strike.note, 60);
        assert.equal(model().strike.position, 0.5);
        act(key60.id, 'cancel', null);
        assert.deepEqual(model().held, {});
        act(rendered.tree.id, 'keyDown', { key: 'a' });
        assert.equal(model().strike.note, 57, 'A should strike the nearest authored bar');
        const serial = model().strike.serial;
        act(rendered.tree.id, 'keyDown', { key: 'a' });
        assert.equal(model().strike.serial, serial);
        act(rendered.tree.id, 'keyUp', { key: 'a' });
        assert.deepEqual(model().held, {});
        const rangeNode = action => nodes(rendered.tree).find(node => node.events?.press === 'named:' + action);
        act(rangeNode('octaveUp').id, 'press', null);
        assert.equal(model().base, 48);
        assert.ok(nodes(rendered.tree).some(node => node.text?.startsWith('C3–C7')));
        act(key60.id, 'press', null);
        assert.equal(model().strike.note, 72);
        act(rendered.tree.id, 'keyDown', { key: 'z' });
        assert.equal(model().base, 36);
        act(key60.id, 'release', null);
        assert.deepEqual(model().held, {});
        const range = rangeNode('rangePress:Easy');
        act(range.id, 'press', { x: 2000 });
        assert.equal(model().base, 60);
        act(range.id, 'drag', { x: 0 });
        assert.equal(model().base, 24);
        act(range.id, 'release', null);
        act(range.id, 'drag', { x: 2000 });
        assert.equal(model().base, 24);
        act(rendered.tree.id, 'keyDown', { key: 'x' });
        assert.equal(model().base, 36);
        verifyStage(easy);
        act('main/studio-pro', 'press', null);
        for (const group of groups) {
            const tab = nodes(rendered.tree).find(node => node.events?.press === 'named:showProGroup:' + group);
            act(tab.id, 'press', null);
            audit('Pro ' + group, proDocs[group]);
            verifyStage(proDocs[group]);
        }
        const control = action => nodes(rendered.tree).find(node => node.events?.press === 'named:' + action);
        for (const [label, field] of [['Room', 'room'], ['Distance', 'distance'], ['Stereo spread', 'width'], ['Tail', 'tail']]) {
            const slider = control('sliderBegin:Space|' + label);
            act(slider.id, 'press', { x: 2000 });
            assert.equal(model().parameters[field], 1);
            act(slider.id, 'drag', { x: 0 });
            assert.equal(model().parameters[field], 0);
            act(slider.id, 'release', null);
        }
        act(control('togglePin:Distance').id, 'press', null);
        act('main/studio-easy', 'press', null);
        audit('Easy with pinned Distance', pinned);
        const dial = control('pinBegin:Distance');
        act(dial.id, 'press', null);
        act(dial.id, 'drag', { deltaY: -40 });
        assert.equal(model().parameters.distance, 0.2);
        act(dial.id, 'release', null);
        act('main/studio-pro', 'press', null);
        act(control('togglePin:Distance').id, 'press', null);
        assert.deepEqual(model().pins, []);
        act('main/studio-easy', 'press', null);
        assert.equal(model().mode, 'easy');
        console.log('Modal stage passed 120 presses across Easy and four Pro tabs');
        return coverage;
    }
    if (piano) {
        const control = action => nodes(rendered.tree).find(node => node.events?.press === 'named:' + action)?.id;
        const verifyChord = async () => {
            const snapshot = runtime.snapshotStateJSON();
            const settle = async () => {
                // Vellum queues committed effects on the next microtask.
                // Expire the strike flash without a wall-clock wait.
                await Promise.resolve();
                assert.ok(timers.size, 'Missing piano strike timer');
                for (const [id, fire] of [...timers]) if (timers.delete(id)) fire();
                rendered = JSON.parse(runtime.pumpJSON());
            };
            const lit = () => nodes(rendered.tree).flatMap(node => {
                const match = /performance-keyboard:\d+_note-(\d+)(?::shape)?$/.exec(node.id);
                return match && node.fill === accent.toUpperCase() ? [Number(match[1])] : [];
            });
            act(rendered.tree.id, 'keyDown', { key: 'a' });
            act(rendered.tree.id, 'keyDown', { key: 's' });
            assert.deepEqual(lit(), [48, 50], 'Both held QWERTY notes must stay lit');
            await settle();
            assert.deepEqual(lit(), [48, 50], 'A short flash cannot replace a held note');
            const c4 = control('playKey:60');
            act(c4, 'press', null);
            await settle();
            assert.deepEqual(lit(), [48, 50, 60], 'Pointer press hid a held QWERTY key');
            act(rendered.tree.id, 'keyUp', { key: 'a' });
            assert.deepEqual(lit(), [50, 60], 'Releasing one source cleared another');
            act(c4, 'cancel', null);
            act(rendered.tree.id, 'keyUp', { key: 's' });
            assert.deepEqual(model().keyNotes, {});
            assert.equal(model().pointerNote, null);
            assert.deepEqual(lit(), [], 'Cancelled and released keys must return to idle');
            rendered = JSON.parse(runtime.restoreStateJSON(snapshot));
        };
        await verifyChord();
        const verifyWheels = () => {
            const wheel = field => nodes(rendered.tree).find(node =>
                node.events?.press?.includes(':wheel:' + field + ':begin') ||
                node.events?.press?.includes(':wheel:' + field + ':pinned:begin'))?.id;
            const bend = wheel('bend');
            const mod = wheel('modulation');
            assert.ok(bend && mod, 'Imported Easy wheels are missing');
            act(bend, 'press', { y: 700 });
            act(bend, 'drag', { y: 650 });
            assert.equal(model().bend, 1);
            act(bend, 'cancel', null);
            assert.equal(model().bend, 0.5);
            act(mod, 'press', { y: 700 });
            act(mod, 'drag', { y: 650 });
            act(mod, 'release', null);
            assert.equal(model().modulation, 1);
            act(mod, 'press', { y: 800 });
            act(mod, 'release', null);
            assert.equal(model().modulation, 0);
        };
        verifyWheels();
        const hit = 'main/browser-svg-anchor-piano-stage:hit-region';
        act(hit, 'press', { x: 514.5, y: 162.4 });
        assert.equal(model().dragging, 0);
        assert.equal(model().strike, 0);
        act(hit, 'drag', { x: 606.5, y: 162.4 });
        assert.ok(Math.abs(model().preparations[0].position - 0.4426) < 0.002);
        const bolt = nodes(rendered.tree).find(node => node.id.endsWith('_preparation-0'));
        assert.match(bolt.style.transform, /^matrix\(1, 0, 0, 1, 76\./);
        act(hit, 'release', { x: 606.5, y: 162.4 });
        assert.equal(model().note, 38);
        assert.equal(model().strike, 1);
        act(rendered.tree.id, 'keyDown', { key: 'a' });
        assert.equal(model().note, 48);
        assert.equal(model().strike, 2);
        act(rendered.tree.id, 'keyUp', { key: 'a' });
        const pedal = control('beginPedal');
        act(pedal, 'press', { y: 680 });
        assert.ok(model().sustain > 0.9);
        act(pedal, 'drag', { y: 771 });
        act(pedal, 'release', null);
        assert.ok(model().sustain < 0.1);
        act(control('octaveUp'), 'press', null);
        assert.equal(model().base, 48);
        assert.ok(nodes(rendered.tree).some(node => node.text?.startsWith('C3–C7')));
        act(control('moveRange'), 'press', { x: 925 });
        assert.equal(model().base, 60);
        assert.ok(nodes(rendered.tree).some(node => node.text?.startsWith('C4–C8')));
        const key = control('playKey:48');
        act(key, 'press', null);
        assert.equal(model().note, 72);
        act(key, 'release', null);
        act(control('octaveDown'), 'press', null);
        act(rendered.tree.id, 'keyDown', { key: 'z' });
        act(rendered.tree.id, 'keyDown', { key: 'z' });
        assert.equal(model().base, 36);
        act(rendered.tree.id, 'keyUp', { key: 'z' });
        for (const [index, field, initial] of [[0, 'hammer', 0.7], [1, 'strength', 0.64], [2, 'sympathetic', 0.45], [3, 'softPedal', 0]]) {
            const dial = 'main/parameter-c' + index;
            const arc = () => nodes(rendered.tree).find(node => node.id.endsWith('_indicator-arc-c' + index)).d;
            const before = arc();
            act(dial, 'press', null);
            act(dial, 'drag', { deltaY: -20 });
            act(dial, 'release', null);
            assert.ok(Math.abs(model()[field] - initial - 0.1) < 1e-6);
            assert.notEqual(arc(), before);
        }
        act('main/studio-pro', 'press', null);
        for (const [group, design] of Object.entries(proDocs)) {
            const tab = nodes(rendered.tree).find(node => node.events?.press === 'named:showProGroup:' + group);
            assert.ok(tab, 'Missing Pro Studio tab ' + group);
            act(tab.id, 'press', null);
            assert.equal(model().group, group);
            if (group === 'Preparations') {
                for (const [field, left] of [['boltMass', 207], ['rattle', 828], ['rubberDamping', 207], ['openMix', 828]]) {
                    const track = nodes(rendered.tree).find(node =>
                        node.events?.press === 'named:beginHammerSlider:' + field);
                    assert.ok(track, 'Missing preparation slider ' + field);
                    act(track.id, 'press', { x: left + 112 });
                    act(track.id, 'drag', { x: left + 224 });
                    act(track.id, 'release', null);
                    assert.ok(Math.abs(model()[field] - 224 / 279) < 0.001);
                }
            }
            if (group === 'Strings') {
                const control = nodes(rendered.tree).find(node =>
                    node.events?.press === 'named:beginHammerSlider:inharmonicity');
                assert.ok(control, 'Missing Inharmonicity slider');
                act(control.id, 'press', { x: 305 });
                act(control.id, 'drag', { x: 458 });
                act(control.id, 'release', null);
                assert.ok(Math.abs(model().inharmonicity - 251 / 279) < 0.001);
                const detune = nodes(rendered.tree).find(node =>
                    node.events?.press === 'named:beginHammerSlider:unisonDetune');
                assert.ok(detune, 'Missing Unison detune slider');
                act(detune.id, 'press', { x: 883 });
                act(detune.id, 'drag', { x: 1095 });
                act(detune.id, 'release', null);
                assert.ok(Math.abs(model().unisonDetune - 267 / 279) < 0.001);
                const duplex = nodes(rendered.tree).find(node =>
                    node.events?.press === 'named:beginHammerSlider:duplex');
                assert.ok(duplex, 'Missing Duplex slider');
                act(duplex.id, 'press', { x: 911 });
                act(duplex.id, 'drag', { x: 1060 });
                act(duplex.id, 'release', null);
                assert.ok(Math.abs(model().duplex - 232 / 279) < 0.001);
                const sustain = nodes(rendered.tree).find(node =>
                    node.events?.press === 'named:beginHammerSlider:sustain');
                assert.ok(sustain, 'Missing Pro sustain pedal slider');
                act(sustain.id, 'press', { x: 460 });
                assert.ok(model().sustain > 0.9);
                act(sustain.id, 'drag', { x: 207 });
                act(sustain.id, 'release', null);
                assert.equal(model().sustain, 0);
            }
            if (group === 'Space') {
                for (const [field, x] of [['micDistance', 465], ['stereoWidth', 1060], ['room', 465], ['tail', 465], ['lid', 1060]]) {
                    const track = nodes(rendered.tree).find(node =>
                        node.events?.press === 'named:beginHammerSlider:' + field);
                    assert.ok(track, 'Missing Space slider ' + field);
                    act(track.id, 'press', { x });
                    act(track.id, 'release', null);
                    assert.ok(model()[field] > 0.8);
                }
            }
            audit('Pro ' + group, design);
        }
        const byAction = (event, action) => nodes(rendered.tree)
            .find(node => node.events?.[event] === 'named:' + action)?.id;
        act(byAction('press', 'showProGroup:Hammer'), 'press', null);
        const slider = byAction('press', 'beginHammerSlider:hammer');
        act(slider, 'press', { x: 430 });
        act(slider, 'drag', { x: 350 });
        act(slider, 'release', null);
        const hardness = model().hammer;
        assert.ok(hardness > 0.5 && hardness < 0.53);
        for (const field of ['strikePoint', 'velocityCurve']) {
            const control = byAction('press', 'beginHammerSlider:' + field);
            act(control, 'press', { x: 912 });
            act(control, 'drag', { x: 1034 });
            act(control, 'release', null);
            assert.ok(model()[field] > 0.73 && model()[field] < 0.75);
        }
        act(byAction('press', 'togglePin:hammer'), 'press', null);
        assert.deepEqual(model().pins, ['hammer']);
        act('main/studio-easy', 'press', null);
        assert.equal(model().inPro, false);
        audit('Easy with pinned Hammer hardness', pinned);
        await verifyChord();
        verifyWheels();
        const pinnedDial = 'main/parameter-Hammer-Hammer-hardness';
        act(pinnedDial, 'press', null);
        act(pinnedDial, 'drag', { deltaY: -20 });
        act(pinnedDial, 'release', null);
        assert.ok(Math.abs(model().hammer - hardness - 0.1) < 1e-6);
        act('main/studio-pro', 'press', null);
        act(byAction('press', 'togglePin:hammer'), 'press', null);
        assert.deepEqual(model().pins, []);
        act('main/studio-easy', 'press', null);
        assert.ok(Math.abs(model().hammer - hardness - 0.1) < 1e-6);
        assert.ok(!nodes(rendered.tree).some(node => node.id === pinnedDial));
        act('main/studio-pro', 'press', null);
        for (const field of ['hammer', 'strikePoint', 'keyNoise', 'velocityCurve'])
            act(byAction('press', 'togglePin:' + field), 'press', null);
        assert.deepEqual(model().pins, ['hammer', 'strikePoint', 'keyNoise']);
        act('main/studio-easy', 'press', null);
        for (const field of ['strikePoint', 'keyNoise']) {
            const pinned = byAction('press', 'beginDial:' + field);
            const before = model()[field];
            act(pinned, 'press', null);
            act(pinned, 'drag', { deltaY: -20 });
            act(pinned, 'release', null);
            assert.ok(Math.abs(model()[field] - before - 0.1) < 1e-6);
        }
        assert.ok(byAction('press', 'prepare:Screw'), 'Preparation selector is missing with three pins');
        act('main/studio-pro', 'press', null);
        for (const field of ['hammer', 'strikePoint', 'keyNoise'])
            act(byAction('press', 'togglePin:' + field), 'press', null);
        assert.deepEqual(model().pins, []);
        act('main/studio-easy', 'press', null);
        for (const [material, type] of [['Screw', 2], ['Rubber', 1], ['Felt', 1], ['Bolt', 0], ['None', null]]) {
            act(byAction('press', 'prepare:' + material), 'press', null);
            assert.equal(model().armed, true);
            act(hit, 'press', { x: 430, y: 136 });
            act(hit, 'release', { x: 430, y: 136 });
            assert.equal(model().armed, false);
            assert.equal(model().note, 36);
            const preparation = model().preparations.find(prep => prep.note === 36);
            if (type === null) {
                assert.equal(preparation, undefined);
                assert.ok(!nodes(rendered.tree).some(node => node.id.startsWith('piano-prep-0/')));
            } else {
                assert.equal(preparation.material, material);
                assert.equal(preparation.type, type);
                assert.ok(nodes(rendered.tree).some(node => node.id.startsWith('piano-prep-0/')));
            }
        }
        return coverage;
    }
    if (trumpet) {
        const base = model().base;
        const [low, high] = easy.trumpetGeometry?.range ?? [52, 82];
        const shift = base < 60 ? 12 : -12;
        const shiftedWhiteKeys = nodes(rendered.tree).map(node => {
            const match = /performance-keyboard:\d+_note-(\d+)$/.exec(node.id);
            if (!match || ![0, 2, 4, 5, 7, 9, 11].includes(Number(match[1]) % 12)) return null;
            return { id: node.id, note: Number(match[1]) };
        }).filter(Boolean);
        assert.ok(shiftedWhiteKeys.some(({ note }) =>
            (note >= low && note <= high) !== (note + shift >= low && note + shift <= high)));
        act(easy.root.id, 'keyDown', { key: shift > 0 ? 'x' : 'z' });
        const shiftedNodes = new Map(nodes(rendered.tree).map(node => [node.id, node]));
        for (const { id, note } of shiftedWhiteKeys) {
            const dimmed = /#74747a/i.test(JSON.stringify(shiftedNodes.get(id)));
            assert.equal(dimmed, note + shift < low || note + shift > high,
                'White-key shading after octave change for MIDI ' + (note + shift));
        }
        act(easy.root.id, 'keyDown', { key: shift > 0 ? 'z' : 'x' });
        assert.equal(model().base, base);
        if (woodwind) {
            const stage = 'main/browser-svg-anchor-trumpet-stage:hit-region';
            act(stage, 'press', { x: 640, y: 320 });
            const { note, stagePressure, pressure } = model();
            assert.equal(note, easy.trumpetGeometry.openNote);
            act(stage, 'drag', { x: 640, y: 225 });
            assert.equal(model().note, note);
            assert.ok(model().stagePressure > stagePressure);
            act(stage, 'cancel', null);
            assert.equal(model().note, null);
            assert.equal(model().pressure, pressure);
            act(easy.root.id, 'keyDown', { key: 'a' });
            assert.equal(model().note, note);
            act(easy.root.id, 'keyUp', { key: 'a' });
            assert.equal(model().note, null);
        }
        const button = action => nodes(rendered.tree).find(node => node.events?.press === 'named:' + action);
        if (!woodwind) {
            act(button('articulation:Legato').id, 'press', null);
            assert.equal(model().articulation, 'Legato');
            const legatoStyle = JSON.stringify(button('articulation:Legato'));
            assert.match(legatoStyle, /#f2b54466/i);
            assert.match(legatoStyle, /"#ffffff"/i);
            assert.doesNotMatch(JSON.stringify(button('articulation:Tongued')), /#f2b54466|"#ffffff"/i);
            act(button('articulation:Tongued').id, 'press', null);
        }
        act('main/studio-pro', 'press', null);
        assert.equal(model().mode, 'pro');
        const pinCount = count => assert.ok(nodes(rendered.tree).some(node =>
            node.text === 'Pin a control to keep it on the Easy screen · ' + count + ' of 3 pinned'));
        if (woodwind) pinCount(0);
        const knownControls = woodwind ? ['Tongue hardness', 'Half hole', 'Compression', 'Distance']
            : ['Breath noise', 'Bore', 'Mute type', 'Distance'];
        for (const [index, group] of groups.entries()) {
            act(button('showProGroup:' + group).id, 'press', null);
            audit('Pro ' + group, proDocs[group]);
            const controls = [knownControls[index]];
            if (!woodwind && group === 'Space') controls.push('Output level');
            for (const name of controls) {
                const slider = button('sliderBegin:' + group + '|' + name);
                assert.ok(slider, `Missing ${group} slider: ${name}`);
                act(slider.id, 'press', { x: 2000 });
                assert.equal(model().proValues[name], 1);
                act(slider.id, 'drag', { x: 0 });
                act(slider.id, 'release', null);
                assert.equal(model().proValues[name], 0);
            }
        }
        act(button('showProGroup:Breath').id, 'press', null);
        act(button('togglePin:Breath noise').id, 'press', null);
        if (woodwind) pinCount(1);
        act('main/studio-easy', 'press', null);
        audit('Easy with pinned Breath Noise', pinned);
        if (woodwind) {
            const soft = button('articulation:Soft:pinned');
            act(soft.id, 'press', null);
            assert.equal(model().proValues['Tongue hardness'], 0.15);
            const softStyle = JSON.stringify(button('articulation:Soft:pinned'));
            assert.match(softStyle, /#f2b54466/i);
            assert.match(softStyle, /"#ffffff"/i);
            assert.doesNotMatch(JSON.stringify(button('articulation:Natural:pinned')), /#f2b54466|"#ffffff"/i);
            act('main/studio-pro', 'press', null);
            const slider = button('sliderBegin:Breath|Tongue hardness');
            act(slider.id, 'press', { x: 0 });
            act(slider.id, 'release', null);
            assert.equal(model().proValues['Tongue hardness'], 0);
            act('main/studio-easy', 'press', null);
            assert.doesNotMatch(JSON.stringify(button('articulation:Soft:pinned')), /#f2b54466/i);
        }
        const pinId = 'main/parameter-Breath-Breath-noise';
        act(pinId, 'press', null);
        act(pinId, 'drag', { deltaY: -40 });
        act(pinId, 'release', null);
        const pinInitial = easy.trumpetGeometry?.proDefaults?.['Breath noise'] ?? 0;
        assert.ok(Math.abs(model().proValues['Breath noise'] - (pinInitial + 0.2)) < 1e-6);
        const additionalPins = woodwind ? ['Tongue hardness', 'Flutter rate', 'Overblow']
            : ['Attack', 'Lip tension', 'Overblow'];
        act('main/studio-pro', 'press', null);
        for (const name of additionalPins)
            act(button('togglePin:' + name).id, 'press', null);
        assert.deepEqual(model().pins, ['Breath noise', ...additionalPins.slice(0, 2)]);
        act('main/studio-easy', 'press', null);
        assert.equal(button('addControl'), undefined);
        for (const name of additionalPins.slice(0, 2))
            assert.ok(button('pinBegin:' + name));
        act('main/studio-pro', 'press', null);
        for (const name of ['Breath noise', ...additionalPins.slice(0, 2)])
            act(button('togglePin:' + name).id, 'press', null);
        act('main/studio-easy', 'press', null);
        assert.deepEqual(model().pins, []);
        return coverage;
    }
    act('main/studio-pro', 'press', null);
    assert.equal(model().mode, 'pro');
    const coordinates = (node, parentX = 0) => {
        const layout = node.properties?.layout;
        const x = parentX + (layout?.x ?? 0);
        return [[node.id, { x, width: layout?.width }],
            ...node.children.flatMap(child => coordinates(child, x))];
    };
    for (const [group, design] of Object.entries(proDocs)) {
        const tab = nodes(rendered.tree).find(node => node.events?.press === `named:showProGroup:${group}`);
        assert.ok(tab, `Missing Pro Studio tab: ${group}`);
        act(tab.id, 'press', null);
        audit(`Pro ${group}`, design);
        const sliders = nodes(rendered.tree).filter(node => node.events?.drag?.startsWith('named:proSlider:'));
        const authoredRows = nodes(design.root).filter(node =>
            node.properties?.attributes?.['aria-label'] === 'Pin to Easy');
        assert.equal(sliders.length, authoredRows.length, `Missing slider bindings in ${group}`);
        const bounds = new Map(coordinates(design.root));
        for (const slider of sliders) {
            const key = slider.events.drag.slice('named:proSlider:'.length);
            const value = proValue(key);
            const { x, width } = bounds.get(slider.id);
            act(slider.id, 'press', { x: x + width * 0.2 });
            const before = value(model());
            act(slider.id, 'drag', { x: x + width * 0.6 });
            assert.ok(Math.abs(before - 0.2) < 1e-6 && Math.abs(value(model()) - 0.6) < 1e-6,
                `Dragging ${key} did not move its value`);
            act(slider.id, 'release', null);
            act(slider.id, 'drag', { x: x + width * 0.9 });
            assert.ok(Math.abs(value(model()) - 0.6) < 1e-6, `${key} moved after release`);
        }
    }
    if (pinned) {
        const tab = nodes(rendered.tree).find(node => node.events?.press === 'named:showProGroup:Bow');
        act(tab.id, 'press', null);
        const pins = nodes(rendered.tree).filter(node => node.events?.press?.startsWith('named:togglePin:'));
        assert.ok(pins.length >= 4, 'Expected enough pins to exercise the Easy limit');
        const position = pins.find(node => node.events.press === 'named:togglePin:Bow|Bow position');
        assert.ok(position, 'Missing Bow Position pin');
        act(position.id, 'press', null);
        act('main/studio-easy', 'press', null);
        audit('Easy with pinned Bow Position', pinned);
        act('main/studio-pro', 'press', null);
        act(position.id, 'press', null);
        for (const pin of pins.slice(0, 4)) act(pin.id, 'press', null);
        assert.equal(model().pins.length, 3);
        act('main/studio-easy', 'press', null);
        const easyNodes = nodes(rendered.tree);
        assert.ok(!easyNodes.some(node => node.events?.press === 'named:addControl'));
        const dials = easyNodes.filter(node => node.events?.drag?.startsWith('named:pinnedDial:'));
        assert.equal(dials.length, 3);
        for (const dial of dials) {
            const key = dial.events.drag.slice('named:pinnedDial:'.length);
            const value = proValue(key);
            const before = value(model());
            act(dial.id, 'press', null);
            act(dial.id, 'drag', { deltaY: -20 });
            assert.ok(Math.abs(value(model()) - before - 0.1) < 1e-6, `Pinned dial for ${key} did not update`);
            act(dial.id, 'cancel', null);
        }
        act('main/studio-pro', 'press', null);
        for (const pin of pins.slice(0, 3)) act(pin.id, 'press', null);
        assert.deepEqual(model().pins, []);
    }
    act('main/studio-easy', 'press', null);
    assert.equal(model().mode, 'easy');

    for (const [nodeId, field] of [
        ['main/parameter-c0', 'pressure'], ['main/parameter-c1', 'position'],
        ['main/parameter-c2', 'vibrato'], ['main/parameter-c3', 'vibratoRate'],
        ['main/parameter-c4', 'portamento'],
    ]) {
        const initial = model()[field];
        act(nodeId, 'press', null);
        act(nodeId, 'drag', { deltaY: -40 });
        assert.ok(Math.abs(model()[field] - initial - 0.2) < 1e-6,
            `Dragging ${nodeId} did not update ${field}`);
        act(nodeId, 'release', null);
    }

    const root = rendered.tree.id;
    const nextOctave = Math.min(60, model().keyboardBase + 12);
    const stagePaths = () => new Map(nodes(rendered.tree)
        .filter(node => /^main\/browser-svg-anchor-cello-stage:\d+_string-\d+(?:-(?:shine|shadow):shape)?$/.test(node.id))
        .map(node => [node.id, node.d]));
    const restingPaths = stagePaths();
    act(root, 'keyDown', { key: 'a' });
    assert.deepEqual(model().notes, [model().keyboardBase + 12]);
    assert.doesNotMatch(JSON.stringify(rendered.tree), /(?:[ML]| )NaN(?=[ ,ML]|")/,
        'Playing a note generated invalid string geometry');
    if (easy.stringGeometry) {
        const animatedPaths = stagePaths();
        const changed = [...animatedPaths].filter(([id, d]) => d !== restingPaths.get(id));
        assert.equal(changed.length, easy.stringGeometry.separateStringShadow ? 3 : 2,
            'All layers of one string must move together');
        const core = changed.find(([id]) => !id.endsWith(':shape'));
        assert.ok(core, 'The string highlight moved without the string');
        const [id, d] = core;
        const layers = easy.stringGeometry.separateStringShadow ? ['shine', 'shadow'] : ['shine'];
        for (const layer of layers) {
            const suffix = id.slice(id.lastIndexOf('_')) + `-${layer}:shape`;
            assert.ok(changed.some(([key, path]) => key.endsWith(suffix) && path === d),
                `String and ${layer} separated`);
        }
        const points = path => path.match(/[ML]-?[\d.]+ -?[\d.]+/g)
            .map(point => point.slice(1).split(' ').map(Number));
        const rest = points(restingPaths.get(id));
        const animated = points(d);
        const endpoints = samples => [samples[0], samples.at(-1)].flat();
        const anchors = endpoints(rest);
        assert.ok(endpoints(animated).every((v, index) => Math.abs(v - anchors[index]) <= 0.051),
            'String moved at the nut or bridge');
        const [nutX, nutY, bridgeX, bridgeY] = anchors;
        assert.ok(animated.some(([x, y]) =>
            Math.abs(y - (nutY + (bridgeY - nutY) * (x - nutX) / (bridgeX - nutX))) > 0.1),
            'Playing a note did not deflect the string');
    }
    act(root, 'keyUp', { key: 'a' });
    assert.deepEqual(model().notes, []);
    assert.deepEqual(stagePaths(), restingPaths, 'Strings failed to return to their resting paths');
    const feedbackNote = model().keyboardBase + 12;
    const dispatchFeedback = notes => {
        rendered = JSON.parse(runtime.dispatchJSON(JSON.stringify({
            protocol: runtime.protocol, action: 'named:soundingNotes', payload: notes,
        })));
    };
    const keyPaint = () => JSON.stringify(nodes(rendered.tree).filter(node =>
        node.id.endsWith(`_note-${feedbackNote}`) || node.id.endsWith(`_note-${feedbackNote}:shape`)));
    const idlePaint = keyPaint();
    dispatchFeedback([feedbackNote]);
    assert.deepEqual(model().notes, [], 'Host feedback must not enqueue an editor note');
    assert.match(keyPaint(), /#e0915a/i, 'Host MIDI note did not highlight the key');
    dispatchFeedback([]);
    assert.deepEqual(model().notes, [], 'Host note-off must not enqueue an editor note-off');
    assert.equal(keyPaint(), idlePaint, 'Host MIDI release did not restore the key');
    const base = model().keyboardBase;
    const shift = nextOctave === base ? -12 : 12;
    const [low, high] = easy.stringGeometry?.range ?? [36, 76];
    const wasInRange = note => note >= low && note <= high;
    const whiteKeys = nodes(rendered.tree).flatMap(node => {
        const match = /performance-keyboard:\d+_note-(\d+)$/.exec(node.id);
        const note = match ? Number(match[1]) : -1;
        return [0, 2, 4, 5, 7, 9, 11].includes(note % 12) ? [{ id: node.id, note }] : [];
    });
    assert.ok(whiteKeys.some(({ note }) => wasInRange(note) !== wasInRange(note + shift)));
    act(root, 'keyDown', { key: shift > 0 ? 'x' : 'z' });
    assert.equal(model().keyboardBase, base + shift);
    const shiftedKeys = new Map(nodes(rendered.tree).map(node => [node.id, node]));
    for (const { id, note } of whiteKeys) {
        assert.equal(/#74747a/i.test(JSON.stringify(shiftedKeys.get(id))), !wasInRange(note + shift),
            'White-key shading after octave change for MIDI ' + (note + shift));
    }
    act(root, 'keyDown', { key: 'a' });
    assert.deepEqual(model().notes, [base + shift + 12]);
    act(root, 'keyUp', { key: 'a' });
    assert.deepEqual(model().notes, []);
    return coverage;
}

await mkdir(dirname(output), { recursive: true });
const stage = await mkdtemp(join(dirname(output), '.editor-import-'));
try {
    await mkdir(join(stage, generated), { recursive: true });
    await cp(join(easyProject, generated, 'main.bindings.json'),
        join(stage, generated, 'main.bindings.json'));
    if (easy.assets.length) {
        await mkdir(dirname(join(stage, assetFiles)), { recursive: true });
        await cp(join(easyProject, assetFiles), join(stage, assetFiles), { recursive: true });
    }
    const stagedDesign = join(stage, generated, materialized);
    // Keep the raw browser capture for the interaction audit. The runtime
    // reads the lowered tree and does not need the embedded DOM snapshots.
    const nativeDocument = document => {
        const { captureEvidence: _captureEvidence, ...properties } = document.root.properties;
        return { ...document, root: { ...document.root, properties } };
    };
    const nativeDesign = {
        ...nativeDocument(easy),
        studioProGroups: Object.fromEntries(Object.entries(proDocs)
            .map(([group, design]) => [group, nativeDocument(design)])),
        ...(pinned && { studioPinnedEasy: nativeDocument(pinned) }),
    };
    await writeFile(stagedDesign, JSON.stringify(nativeDesign));

    const bundle = join(stage, basename(output));
    const build = resolve(uiPackage, 'scripts/build-project.mjs');
    execFileSync(process.execPath, [build, entry, bundle, stagedDesign], { stdio: 'inherit' });
    const timers = new Map();
    let nextTimer = 0;
    const context = {
        setTimeout(callback) { timers.set(++nextTimer, callback); return nextTimer; },
        clearTimeout(id) { timers.delete(id); },
    };
    const script = await readFile(bundle, 'utf8');
    assert.ok(Buffer.byteLength(script) <= 16 * 1024 * 1024,
        'The editor bundle exceeds the Vellum native host limit of 16 MiB');
    runInNewContext(script, context, { timeout: 5000 });
    const runtime = context.__vellum;
    runtime.renderJSON();
    const snapshot = runtime.snapshotStateJSON();
    const overlays = {};
    const coverage = await verifyEditor(runtime, overlays, timers);
    await writeFile(output + '.interaction-audit.json', JSON.stringify(coverage, null, 2) + '\n');
    if (strictInteractions) {
        const incomplete = Object.entries(coverage)
            .filter(([, receipt]) => receipt.status !== 'bound')
            .map(([name]) => name);
        assert.equal(incomplete.length, 0, `Incomplete browser gesture coverage: ${incomplete.join(', ')}`);
        await writeFile(output + '.binding-overlays.json', JSON.stringify(overlays, null, 2) + '\n');
    }
    let seed = snapshot;
    if (piano || (!percussion && !gong && !kit && !trumpet && !modal && !vaDrum)) {
        const { protocol, state } = JSON.parse(snapshot);
        seed = JSON.stringify({
            protocol,
            kind: 'model-seed',
            state: {
                application_id: state.application_id,
                application_state_version: state.application_state_version,
                model: bowed ? { ...state.model, instrumentHeader: easy.instrumentHeader } : state.model,
            },
        });
        runtime.restoreStateJSON(seed);
    }
    await writeFile(bundle + '.snapshot.json', seed);
    for (const suffix of ['', '.map', '.snapshot.json', '.images.json']) {
        try {
            await cp(bundle + suffix, output + suffix);
        } catch (error) {
            if (suffix !== '.images.json' || error.code !== 'ENOENT') throw error;
            await rm(output + suffix, { force: true });
        }
    }
} finally {
    await rm(stage, { recursive: true, force: true });
}
