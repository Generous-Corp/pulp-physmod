import assert from 'node:assert/strict';
import {waitForPage} from './browser_ready.mjs';
// Replay the original Cello design with local-only assets and muted audio.
import {createHash} from 'node:crypto';
import {spawn} from 'node:child_process';
import {createServer} from 'node:http';
import {mkdir, readFile, realpath, writeFile} from 'node:fs/promises';
import path from 'node:path';
import {setTimeout as delay} from 'node:timers/promises';

const [sourceArgument, outputArgument, chromePath, entry='Instrument.dc.html'] = process.argv.slice(2);
assert(['Instrument.dc.html', 'CelloPMS.dc.html'].includes(entry), 'Unknown Cello design entry');
const digest = bytes => createHash('sha256').update(bytes).digest('hex');
const served = new Map();
const exceptions = [];
if (!sourceArgument || !outputArgument || !chromePath) {
  throw new Error('Usage: node verify_cello_browser.mjs DESIGN_DIRECTORY NEW_OUTPUT_DIRECTORY CHROME_EXECUTABLE');
}
const source = await realpath(sourceArgument);
const out = path.resolve(outputArgument);
await mkdir(out);
const watchdog = setTimeout(() => {
  console.error('Timed out in the Cello browser replay');
  ws?.close();
  chrome.kill();
  server.close();
  process.exitCode = 1;
}, 30_000);
watchdog.unref();
const server = createServer(async (req, res) => {
  try {
    const relativePath = decodeURIComponent(new URL(req.url, 'http://local').pathname);
    const file = await realpath(path.resolve(source, '.' + relativePath));
    if (!file.startsWith(source + path.sep)) throw Error('outside fixture');
    res.setHeader('Content-Type', file.endsWith('.js') ? 'text/javascript' : 'text/html');
    const bytes = await readFile(file);
    const name = path.relative(source, file);
    const hash = digest(bytes);
    if (served.has(name) && served.get(name) !== hash)
      exceptions.push('Served bytes changed for ' + name);
    served.set(name, hash);
    res.end(bytes);
  } catch { res.writeHead(404).end(); }
});
await new Promise(resolve=>server.listen(0,'127.0.0.1',resolve));
const chrome = spawn(chromePath, [
  '--headless','--use-mock-keychain','--mute-audio','--no-first-run','--no-default-browser-check',
  '--disable-background-networking','--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1',
  '--autoplay-policy=no-user-gesture-required','--remote-debugging-port=0',
  '--user-data-dir='+path.join(out,'chrome'),'about:blank',
], {stdio: 'ignore'});
let launchError;
chrome.once('error', error => { launchError = error; });
let ws;
try {
  const {port, url} = await waitForPage(path.join(out, 'chrome/DevToolsActivePort'), () => {
    if (launchError) throw launchError;
    if (chrome.exitCode !== null || chrome.signalCode)
      throw Error('Chrome exited during startup: ' + (chrome.signalCode ?? chrome.exitCode));
  });
  ws=new WebSocket(url);
  await new Promise((resolve,reject)=>{ws.addEventListener('open',resolve,{once:true});ws.addEventListener('error',reject,{once:true});});
  let id=0;
  const pending=new Map();
  ws.addEventListener('close', () => {
    for (const request of pending.values()) request.reject(new Error('Chrome debugging connection closed'));
    pending.clear();
  });
  ws.addEventListener('message', ({data}) => {
    const json=JSON.parse(data);
    if (json.method==='Runtime.exceptionThrown') exceptions.push(json.params.exceptionDetails);
    const p=pending.get(json.id);
    if (!p) return;
    pending.delete(json.id);
    if (json.error) p.reject(Error(JSON.stringify(json.error))); else p.resolve(json.result);
  });
  const call=(method,params={})=> new Promise((resolve,reject)=>{
    pending.set(++id, {resolve, reject});
    ws.send(JSON.stringify({id, method, params}));
  });
  const evaluate=async expression=>{
    const response=await call('Runtime.evaluate',{expression,returnByValue:true,awaitPromise:true});
    assert(!response.exceptionDetails, JSON.stringify(response.exceptionDetails));
    return response.result.value;
  };
  const wait=async expression=>{
    for (let i=0;i<100;i++) {
      const result=await evaluate(expression);
      if (result) return result;
      await delay(35);
    }
    console.error(await evaluate('({url:location.href, body:document.body.innerText.slice(0,2000), scripts:[...document.scripts].map(s=>s.src)})'));
    throw Error('missing browser state: '+expression);
  };
  await call('Emulation.setDeviceMetricsOverride',{width:1280,height:800,deviceScaleFactor:1,mobile:false});
  await call('Page.enable');

  await call('Page.addScriptToEvaluateOnNewDocument',{source:
    `const port = {name:'QA virtual MIDI'};
     window.qaMidi = (...data) => port.onmidimessage?.({data:Uint8Array.from(data)});
     navigator.requestMIDIAccess = async () => ({inputs:new Map([[1,port]])});`});
  await call('Runtime.enable');
  await call('Page.navigate',{url:`http://127.0.0.1:${server.address().port}/${entry}`});
  const keyboard='document.querySelector(\'svg[aria-label="Keyboard, click to play"]\')';
  await wait(keyboard+'?.querySelectorAll("g").length');
  const readKeyboard=()=>evaluate(`Array.from(${keyboard}.querySelectorAll('g > rect:first-child'),e=>e.getAttribute('fill'))`);
  const idle=await readKeyboard();
  assert(idle.length > 0, 'No keyboard keys');
  const frames = {};
  const capture = async name => {
    await evaluate('document.fonts.ready.then(()=>new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(()=>r(true)))))');
    const png = Buffer.from((await call('Page.captureScreenshot',{format:'png'})).data,'base64');
    await writeFile(path.join(out,name+'.png'),png);
    frames[name] = digest(png);
  };
  await capture('easy');
  // As in Vellum's drag_target, button must stay left on a held move.
  // With button=none Chromium drops capture even when buttons=1.
  const mouse=(type,x,y,buttons)=>call('Input.dispatchMouseEvent',{
    type,x,y,button:type==='mouseMoved' && buttons===0?'none':'left',buttons,clickCount:1,
  });
  const coord=(expression,fx=.5,fy=.5)=>evaluate(`(() => {
    const r=(${expression}).getBoundingClientRect();
    return [r.left+r.width*${fx},r.top+r.height*${fy}];
  })()`);
  const drag=async([x,y],[tx,ty])=>{
    await mouse('mousePressed',x,y,1);
    // Let React commit the press and establish pointer capture. Check the
    // actual value after the move so a track click cannot pass as a drag.
    await evaluate('new Promise(r=>requestAnimationFrame(()=>r(true)))');
    await mouse('mouseMoved',tx,ty,1);
    await evaluate('new Promise(r=>requestAnimationFrame(()=>r(true)))');
    await mouse('mouseReleased',tx,ty,0);
  };
  const keyboardTest=async (label, down,up)=>{
    await down();
    await delay(60);
    assert.notDeepEqual(await readKeyboard(),idle,label+' did not light a key');
    await capture(label.split(' ')[0].toLowerCase()+'-down');
    await up();
    await delay(500);
    assert.deepEqual(await readKeyboard(),idle,label+' did not release');
    console.log(label + ' press and release passed');
  };
  const qwerty=(type)=>call('Input.dispatchKeyEvent',{type,key:'a',code:'KeyA',windowsVirtualKeyCode:65});
  await keyboardTest('QWERTY',()=>qwerty('keyDown'),()=>qwerty('keyUp'));
  const white=await coord(`${keyboard}.querySelector('g > rect:first-child')`,.5,.78);
  await keyboardTest('Pointer keyboard',()=>mouse('mousePressed',...white,1),()=>mouse('mouseReleased',...white,0));
  await keyboardTest('MIDI note-on/off',()=>evaluate('qaMidi(0x90,57,110)'),()=>evaluate('qaMidi(0x80,57,0)'));
  const knob=`Array.from(document.querySelectorAll('div')).find(e=>e.style.width==='96px'&&e.style.touchAction==='none'&&e.querySelector('svg line'))`;
  const knobValue=()=>evaluate(`${knob}.innerText`);
  const initialKnob=await knobValue();
  const start=await coord(knob);
  // Run the native two-cycle gesture through the original handlers. Observe
  // the rendered needle as well as the label. A changing string on its own
  // cannot demonstrate that a dial turned, or retained capture off its face.
  const [x,y]=start.map(Math.round);
  const settle=()=>evaluate('new Promise(r=>requestAnimationFrame(()=>r(true)))');
  const readDial=()=>evaluate(`(() => {
    const dial=${knob};
    const needle=dial.querySelector('svg line');
    return {label: dial.innerText.split('\\n').at(-1),
      x: needle.x2.baseVal.value, y: needle.y2.baseVal.value,
      captured: dial.hasPointerCapture(window.qaDialPointer)};
  })()`);
  await evaluate(`${knob}.addEventListener('pointerdown', event => {
    window.qaDialPointer=event.pointerId;
  }, {once:true})`);
  const pressureSweep=[];
  await mouse('mousePressed',x,y,1);
  try {
    await settle();
    for (let step=1; step<=96; ++step) {
      const up=3*(24-Math.abs(step%48-24));
      await mouse('mouseMoved',x,y-up,1);
      await settle();
      const sample=await readDial();
      assert(sample.captured, 'Pressure dial lost pointer capture on step '+step);
      assert.match(sample.label,/^\d+%$/);
      assert(Number.isFinite(sample.x) && Number.isFinite(sample.y));
      pressureSweep.push({up,...sample});
    }
  } finally {
    await mouse('mouseReleased',x,y,0);
  }
  await mouse('mouseMoved',x,y-27,0);
  await settle();
  const pressureReleased=await readDial();
  assert.deepEqual({up:0,...pressureReleased},{...pressureSweep.at(-1),captured:false},
                   'Hover after release must not edit pressure');
  assert.equal(pressureReleased.label,'55%');
  assert.equal(pressureSweep[23].label,'91%');
  assert.deepEqual(pressureSweep.slice(0,48),pressureSweep.slice(48));
  await drag(start,[start[0],start[1]-35]);
  await wait(knob+".innerText.endsWith('73%')");
  const changedKnob=await knobValue();
  assert.notEqual(initialKnob,changedKnob);
  await capture('knob');
  const mode=await coord(`[...document.querySelectorAll('button')].find(e=>e.textContent.trim()==='Pro Studio')`);
  await drag(mode,mode);
  const pin=`document.querySelector('button[aria-label="Pin to Easy"]')`;
  await wait(pin+'!==null');
  const row=`${pin}.parentElement`;
  const slider=`${row}.children[1]`;
  const before=await evaluate(`${row}.children[2].textContent`);
  await drag(await coord(slider,.35),await coord(slider,.75));
  await wait(row+".children[2].textContent==='75%'");
  const after=await evaluate(`${row}.children[2].textContent`);
  assert.notEqual(before,after);
  const pinBefore=await evaluate(`${pin}.getAttribute('style')`);
  const pinCount=async expected=>{
    await wait(`document.body.innerText.includes('${expected} of 3 pinned')`);
    return evaluate("Number(document.body.innerText.match(/([0-3]) of 3 pinned/)[1])");
  };
  const pins = [await pinCount(0)];
  const pinPoint=await coord(pin);
  await drag(pinPoint,pinPoint);
  pins.push(await pinCount(1));
  assert.notEqual(await evaluate(`${pin}.getAttribute('style')`),pinBefore);
  await capture('pro-pinned');
  await drag(pinPoint,pinPoint);
  pins.push(await pinCount(0));
  assert.deepEqual(pins,[0,1,0], 'Pin must add and remove exactly one Easy control');
  assert.deepEqual(exceptions, [], 'Browser script failed or a source changed');
  for (const name of new Set([entry, 'Instrument.dc.html', '_runtime/support.js', '_runtime/react.js', '_runtime/react-dom.js'])) {
    assert(served.has(name), 'Expected browser request for ' + name);
  }
  for (const [name, hash] of served)
    assert.equal(hash, digest(await readFile(path.join(source, name))), 'Served bytes differ for ' + name);
  const version=await (await fetch(`http://127.0.0.1:${port}/json/version`)).json();
  await writeFile(path.join(out,'browser-scenarios.json'),JSON.stringify({
    entry,servedSha256:Object.fromEntries(served),frames,
    chrome:version.Browser,viewport:[1280,800],knob:[initialKnob,changedKnob],
    pressureSweep,pressureReleased,
    slider:[before,after],button:'Easy to Pro Studio',pin:'changed',pins,
    notes:['QWERTY','pointer','injected MIDI'], muted:true
  },null,2)+'\n');
} finally {
  clearTimeout(watchdog);
  ws?.close();
  chrome.kill();
  server.close();
}
