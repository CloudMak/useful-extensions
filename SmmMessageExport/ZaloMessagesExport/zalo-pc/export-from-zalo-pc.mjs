#!/usr/bin/env node
/*
 * Export chats from the Zalo PC desktop app (which has much older history than Zalo Web).
 *
 * Zalo PC is an Electron app running the same web UI as chat.zalo.me, so this script
 * runs the same exporter (src/zaloExporter.js) inside it over the Chrome DevTools
 * protocol and writes the XML to disk.
 *
 * Usage (macOS):
 *   node zalo-pc/export-from-zalo-pc.mjs --restart          # relaunch Zalo PC with debugging, then export
 *   node zalo-pc/export-from-zalo-pc.mjs [options]          # Zalo PC already started with --remote-debugging-port
 *
 * Options:
 *   --restart          Quit Zalo PC and reopen it with --remote-debugging-port (macOS)
 *   --port <n>         DevTools port (default 9229)
 *   --groups           Include group chats (default: friend chats only)
 *   --no-other         Skip the "Other" (Khác) tab
 *   --skip-unread      Skip chats with unread messages (opening a chat marks it as read)
 *   --name <text>      Only chats whose name contains <text>
 *   --max <n>          At most <n> chats
 *   --out <file>       Output file (default: ./zalo-chats-YYYYMMDD-HHMM.xml)
 *   --owner-id <id>    Your Zalo user id (default: read from ZaloData folder)
 *   --owner-name <s>   Your display name in the XML (default: "me")
 *
 * Ctrl+C stops the export and still saves what was collected.
 */
import { readFileSync, writeFileSync, readdirSync, existsSync } from 'node:fs';
import { execFileSync, spawnSync } from 'node:child_process';
import { homedir, platform } from 'node:os';
import { join, dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

// ---------- args ----------
function parseArgs(argv) {
  const o = { port: 9229, groups: false, other: true, skipUnread: false, name: '', max: 0, out: '', ownerId: '', ownerName: '', restart: false };
  for (let i = 0; i < argv.length; i++) {
    const a = argv[i];
    const next = () => {
      if (i + 1 >= argv.length) throw new Error(`${a} needs a value`);
      return argv[++i];
    };
    switch (a) {
      case '--restart': o.restart = true; break;
      case '--port': o.port = Number(next()); break;
      case '--groups': o.groups = true; break;
      case '--no-other': o.other = false; break;
      case '--skip-unread': o.skipUnread = true; break;
      case '--name': o.name = next(); break;
      case '--max': o.max = Number(next()) || 0; break;
      case '--out': o.out = next(); break;
      case '--owner-id': o.ownerId = next(); break;
      case '--owner-name': o.ownerName = next(); break;
      case '-h': case '--help':
        console.log(readFileSync(fileURLToPath(import.meta.url), 'utf8').split('*/')[0]);
        process.exit(0);
      default: throw new Error(`Unknown option ${a}`);
    }
  }
  return o;
}

// ---------- Zalo PC process ----------
async function devtoolsUp(port) {
  try {
    const r = await fetch(`http://127.0.0.1:${port}/json/version`, { signal: AbortSignal.timeout(1000) });
    return r.ok;
  } catch {
    return false;
  }
}

async function restartZalo(port) {
  if (platform() !== 'darwin') throw new Error('--restart is macOS-only; start Zalo PC with --remote-debugging-port yourself (see README).');
  console.log('Quitting Zalo PC…');
  spawnSync('osascript', ['-e', 'quit app "Zalo"']);
  for (let i = 0; i < 40; i++) {
    if (spawnSync('pgrep', ['-f', 'Zalo.app/Contents/MacOS/Zalo']).status !== 0) break;
    await sleep(500);
  }
  console.log('Starting Zalo PC with debugging on 127.0.0.1:' + port + '…');
  execFileSync('open', ['-a', 'Zalo', '--args', `--remote-debugging-port=${port}`, '--remote-debugging-address=127.0.0.1']);
  for (let i = 0; i < 60 && !(await devtoolsUp(port)); i++) await sleep(500);
}

function guessOwnerId() {
  const base = join(homedir(), 'Library/Application Support/ZaloData/Database/_production');
  if (!existsSync(base)) return '';
  const ids = readdirSync(base).filter((d) => /^\d{6,}$/.test(d));
  return ids.length === 1 ? ids[0] : '';
}

// ---------- CDP ----------
async function connect(port) {
  const targets = await (await fetch(`http://127.0.0.1:${port}/json/list`)).json();
  const main = targets.find((t) => t.type === 'page' && /pc-dist\/index\.html/.test(t.url));
  if (!main) throw new Error('Zalo PC main window not found. Is Zalo PC open and signed in?');
  const ws = new WebSocket(main.webSocketDebuggerUrl);
  await new Promise((res, rej) => { ws.onopen = res; ws.onerror = () => rej(new Error('DevTools connection failed')); });
  let seq = 0;
  const pending = new Map();
  ws.onmessage = (ev) => {
    const msg = JSON.parse(ev.data);
    const p = pending.get(msg.id);
    if (!p) return;
    pending.delete(msg.id);
    if (msg.error) p.reject(new Error(msg.error.message));
    else if (msg.result.exceptionDetails) p.reject(new Error(msg.result.exceptionDetails.exception?.description || 'Script error'));
    else p.resolve(msg.result.result?.value);
  };
  const evaluate = (expression, awaitPromise = true) =>
    new Promise((resolve, reject) => {
      const id = ++seq;
      pending.set(id, { resolve, reject });
      ws.send(JSON.stringify({ id, method: 'Runtime.evaluate', params: { expression, awaitPromise, returnByValue: true } }));
    });
  return { evaluate, close: () => ws.close() };
}

function stamp(d = new Date()) {
  const p = (n) => String(n).padStart(2, '0');
  return `${d.getFullYear()}${p(d.getMonth() + 1)}${p(d.getDate())}-${p(d.getHours())}${p(d.getMinutes())}`;
}

// ---------- main ----------
async function main() {
  const o = parseArgs(process.argv.slice(2));
  if (o.restart) await restartZalo(o.port);
  if (!(await devtoolsUp(o.port))) {
    throw new Error(`Zalo PC is not reachable on port ${o.port}. Run with --restart, or start Zalo PC with --remote-debugging-port=${o.port}.`);
  }

  const cdp = await connect(o.port);
  // Wait for the chat list (Zalo may still be loading after a restart).
  for (let i = 0; i < 60; i++) {
    if (await cdp.evaluate('!!document.querySelector("#conversationList .msg-item")')) break;
    await sleep(1000);
  }

  await cdp.evaluate(readFileSync(join(ROOT, 'src/chatExportXml.js'), 'utf8'), false);
  await cdp.evaluate(readFileSync(join(ROOT, 'src/zaloExporter.js'), 'utf8'), false);

  const opts = {
    includeGroups: o.groups,
    includeOther: o.other,
    skipUnread: o.skipUnread,
    nameFilter: o.name,
    maxChats: o.max,
    ownerId: o.ownerId || guessOwnerId(),
    ownerName: o.ownerName,
    noDownload: true,
  };
  if (await cdp.evaluate('window.__smmZaloExporter.running')) throw new Error('An export is already running in Zalo PC.');
  await cdp.evaluate(`window.__smmZaloExporter.start(${JSON.stringify(opts)}); true`, false);

  let stopping = false;
  process.on('SIGINT', () => {
    if (stopping) process.exit(130);
    stopping = true;
    console.log('\nStopping… (press Ctrl+C again to quit without saving)');
    cdp.evaluate('window.__smmZaloExporter.stop()', false).catch(() => {});
  });

  let last = '';
  for (;;) {
    await sleep(2000);
    const s = await cdp.evaluate('({ running: window.__smmZaloExporter.running, status: window.__smmZaloExporter.status, result: window.__smmZaloExporter.result })');
    const line = (s.status || '').replace(/\n/g, ' | ');
    if (line && line !== last) {
      console.log(line);
      last = line;
    }
    if (!s.running && s.result) {
      const xml = await cdp.evaluate('window.__smmZaloLastXml');
      const out = resolve(o.out || `zalo-chats-${stamp()}.xml`);
      writeFileSync(out, xml, 'utf8');
      console.log(`\nSaved ${out}\n${s.result.chats} chats, ${s.result.messages} messages.`);
      if (s.result.skipped.length) console.log('Skipped: ' + s.result.skipped.join(', '));
      break;
    }
  }
  cdp.close();
}

main().catch((e) => {
  console.error('Error: ' + e.message);
  process.exit(1);
});
