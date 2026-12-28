// Compare the imported hit transform with independent Chromium ellipse bounds.
import assert from 'node:assert/strict';
import { readFileSync, readdirSync, existsSync } from 'node:fs';
import { join } from 'node:path';
import { bindKitStage } from '../../pulp-kit/ui/stage.mjs';

const root = process.argv[2];
const read = path => JSON.parse(readFileSync(join(root, path), 'utf8'));
const geometry = read('kit-geometry.json');
const expected = { hihat: 46, snare: 38, tom1: 48, tom2: 45, floortom: 41, crash: 49, ride: 53, kick: 36 };
function* walk(node, x = 0, y = 0) {
    const box = node.properties.layout ?? {};
    x += box.x ?? 0;
    y += box.y ?? 0;
    yield { node, rect: { ...box, x, y } };
    for (const child of node.children) yield* walk(child, x, y);
}
let count = 0;
const states = readdirSync(root).filter(s => existsSync(join(root,s,'capture.json')));
for (const state of ['easy','pro','ride-edge', ...Object.keys(expected)]) assert(states.includes(state), state);
for (const state of states) {
    const doc = [...walk(read(state + '/project/ui/generated/main.materialized.json').root)];
    const stage = doc.find(item => item.node.id === 'main/kit-stage');
    let press;
    bindKitStage({ stage: stage.rect, geometry,
        viewBox: stage.node.properties.attributes.viewBox.split(/\s+/).map(Number),
        bind(id, event, action, fn) {
            assert(doc.some(item => item.node.id === id), id);
            if (event === 'press') press = fn;
        } });
    const browser = [...walk(read(state + '/capture.json').root)];
    for (const [id, note] of Object.entries(expected)) {
        const {rect} = browser.find(({node}) => node.properties.attributes?.id === 'kit-pad-' + id);
        const hit = (r, model = {parameters: {pedal: 0}}) => press(model, {
            x: rect.x + rect.width * (1+r)/2, y: rect.y + rect.height/2 });
        const first = hit(0);
        assert.equal(first.strike.note, note, state + '/' + id);
        assert.equal(hit(0, first).strike.serial, 2);
        assert.equal(hit(0.82).strike.zone, 'edge');
        assert(Math.abs(hit(0.82).strike.radius - 0.82) < 0.002);
        if (id === 'ride') {
            assert.equal(hit(0.34).strike.note, 53);
            assert.equal(hit(0.36).strike.note, 59);
            assert.equal(hit(0.82).strike.note, 59);
        }
        if (id === 'hihat') assert.equal(hit(0, {parameters: {pedal: 1}}).strike.note, 42);
        count++;
    }
    const idle = {};
    assert.equal(press(idle, stage.rect), idle);
}
console.log(count, 'pad comparisons passed in', states.length, 'captured states');
