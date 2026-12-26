import {test} from 'node:test';
import assert from 'node:assert/strict';
import {createServer} from 'node:http';
import {mkdtemp, rmdir, unlink, writeFile} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import {join} from 'node:path';
import {waitForPage} from './browser_ready.mjs';

async function fixture(t, targets) {
  const dir = await mkdtemp(join(tmpdir(), 'studio-browser-'));
  const file = join(dir, 'DevToolsActivePort');
  const server = createServer((req, res) => {
    assert.equal(req.url, '/json/list');
    res.end(JSON.stringify(targets()));
  });
  await new Promise(resolve => server.listen(0, '127.0.0.1', resolve));
  t.after(async () => {
    server.close();
    server.closeAllConnections();
    await unlink(file);
    await rmdir(dir);
  });
  const port = String(server.address().port);
  await writeFile(file, port + '\n/devtools/browser/test\n');
  return {file, port};
}

test('an exposed port can precede both the page and its debugger', async t => {
  const url = 'ws://127.0.0.1/devtools/page/test';
  const worker = {type: 'worker', webSocketDebuggerUrl: 'wrong'};
  const lists = [[], [worker], [{type: 'page'}], [worker, {type: 'page', webSocketDebuggerUrl: url}]];
  const {file, port} = await fixture(t, () => lists.shift());
  assert.deepEqual(await waitForPage(file, () => {}), {port, url});
  assert.equal(lists.length, 0);
});

test('a browser without a page fails within the shared startup deadline', async t => {
  const {file} = await fixture(t, () => []);
  await assert.rejects(waitForPage(file, () => {}, 240), /without a debuggable page|timeout/i);
});

test('a failed browser process ends the wait immediately', async () => {
  const error = Error('Chrome exited');
  await assert.rejects(waitForPage('missing', () => { throw error; }), error);
});
