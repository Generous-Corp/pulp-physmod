// Offline test oracle only. The plug-in owns no browser session or JS tracker.
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import { pathToFileURL } from 'node:url';

const [trackerFile, pressureCsv, browserReceipt] = process.argv.slice(2);
const { GestureTracker, trackValue, toggleFlipped } = await import(pathToFileURL(trackerFile));
const changes = [];
const tracker = new GestureTracker(event => changes.push(event));
const dial = {id: 4, minValue: 0, maxValue: 1};
const trajectory = [];
const lines = (await readFile(pressureCsv, 'utf8')).trim().split(/\r?\n/);
assert.equal(lines.shift(), 'step,expected,actual');
assert.equal(lines.length, 96);
assert(tracker.begin(11, 'pressure', dial, .55, 567));
assert(!tracker.begin(12, 'pressure', dial, .55, 567));
for (const [index, line] of lines.entries()) {
    const [step, expected, actual] = line.split(',').map(Number);
    assert.equal(step, index + 1);
    const y = 567 - 3 * (24 - Math.abs(step % 48 - 24));
    const value = tracker.move(11, y);
    assert(Number.isFinite(value));
    assert(Math.abs(value - actual) < 1e-4 && Math.abs(value - expected) < 1e-4);
    trajectory.push({up: 567 - y, value});
    assert.equal(tracker.move(12, y - 10), null);
}
assert(tracker.end(11));
assert(!tracker.cancel(11));
assert.deepEqual(changes.map(({type}) => type), ['begin', ...Array(96).fill('set'), 'end']);

const report = JSON.parse(await readFile(browserReceipt, 'utf8'));
const browser = [];
for (const label of ['Cello', 'CelloPMS']) {
    const matches = report.gates.filter(g => g.name === 'browser-imported-editor-' + label);
    assert.equal(matches.length, 1);
    assert.equal(matches[0].status, 'pass');
    const {knob, slider, pins, notes, muted, pressureSweep, pressureReleased} = matches[0].scenarios;
    assert.equal(muted, true);
    const percent = v => Math.round(v * 100) + '%';
    assert.equal(pressureSweep?.length, trajectory.length, label + ' missing browser samples');
    for (const [index, {up, value}] of trajectory.entries()) {
        const sample = pressureSweep[index];
        const where = label + ' pressure step ' + (index + 1);
        assert.equal(sample.up, up, where);
        assert.equal(sample.captured, true, where);
        assert.equal(sample.label, percent(value), where);
        // The original 56-unit dial rounds its 11-unit pointer to tenths.
        const radians = (value - .5) * 270 * Math.PI / 180;
        assert(Number.isFinite(sample.x) && Math.abs(sample.x - (28 + 11 * Math.sin(radians))) <= .05001, where);
        assert(Number.isFinite(sample.y) && Math.abs(sample.y - (28 - 11 * Math.cos(radians))) <= .05001, where);
    }
    assert.deepEqual({up: 0, ...pressureReleased}, {...pressureSweep.at(-1), captured: false});
    assert(tracker.begin(1, 'pressure', dial, .55, 0));
    assert.equal(knob[1].split('\n').at(-1), percent(tracker.move(1, -35)));
    assert(tracker.end(1));
    const track = {x: 0, width: 100};
    assert(tracker.begin(2, 'speed', {...dial, id: 5}, .48, 35, x => trackValue(dial, track, x)));
    assert.equal(slider[1], percent(tracker.move(2, 75)));
    assert(tracker.end(2));
    const toggle = {type: 'boolean'};
    const on = toggleFlipped(toggle, 0);
    assert.deepEqual(pins, [0, on, toggleFlipped(toggle, on)]);
    assert.deepEqual(notes, ['QWERTY', 'pointer', 'injected MIDI']);
    browser.push(label);
}
console.log(JSON.stringify({nativeSteps: lines.length, browser, browserStepsPerDesign: trajectory.length}));
