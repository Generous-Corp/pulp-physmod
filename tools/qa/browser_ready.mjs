import {readFile} from 'node:fs/promises';
import {setTimeout as delay} from 'node:timers/promises';

// Chrome can publish its port before it creates the first page. Keep the
// startup budget shared by the port file, HTTP request and target list.
export async function waitForPage(portFile, checkProcess, timeoutMs = 12_000) {
  const deadline = performance.now() + timeoutMs;
  let port;
  while (performance.now() < deadline) {
    checkProcess();
    if (!port) {
      try {
        const value = (await readFile(portFile, 'utf8')).split('\n')[0].trim();
        if (/^\d+$/.test(value) && Number(value) > 0 && Number(value) <= 65535) port = value;
      } catch (error) {
        if (error.code !== 'ENOENT') throw error;
      }
    }
    if (port) {
      const response = await fetch(`http://127.0.0.1:${port}/json/list`, {
        signal: AbortSignal.timeout(Math.max(1, Math.ceil(deadline - performance.now()))),
        redirect: 'error',
      });
      if (!response.ok) throw Error('Chrome target list returned HTTP ' + response.status);
      const targets = await response.json();
      const page = targets.find(t => t.type === 'page' && t.webSocketDebuggerUrl);
      if (page) return {port, url: page.webSocketDebuggerUrl};
    }
    await delay(Math.min(50, Math.max(1, deadline - performance.now())));
  }
  throw Error(port ? 'Chrome started without a debuggable page' : 'Chrome debugging port unavailable');
}
