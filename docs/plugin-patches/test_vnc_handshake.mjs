// Fixture test: vnc_client.mjs real-handshake behavior (2026-12-06).
// Runs IN-CONTAINER (the client imports sharp from /runtime/node_modules).
// Fake WebSocket feeds the REAL server byte sequence observed live on
// a25 4288097 ch2: version 'RFB 003.008', security list [19, 2],
// 16-byte challenge, SecurityResult 0, ServerInit 1024x768.
// No network, no credentials, no real password (fixture 'testpw123').
//
// Usage (stdin must be redirected explicitly):
//   node test_vnc_handshake.mjs < /dev/null
//     -> tests 1-3 (config password, version parse, fail-fast)
//   printf 'testpw123' | node test_vnc_handshake.mjs --stdin-password
//     -> test 4 (stdin password path)
// Client path: $VNC_CLIENT_PATH or the live tools copy.
import assert from 'node:assert';
import { pathToFileURL } from 'node:url';

const CLIENT = process.env.VNC_CLIENT_PATH
  || '/srv/educoder-live/workspace/EduCoder/tools/vnc_client.mjs';
const PASSWORD = 'testpw123';
const CHALLENGE = Buffer.from('0123456789abcdef', 'ascii'); // 16 bytes

// --- fake WebSocket: scripted server, records client bytes -----------
let sent = [];
let fakeServer;

class FakeWebSocket {
  constructor(url, protocols) {
    this.url = url;
    this.protocols = protocols;
    this.binaryType = '';
    this.listeners = {};
    this.closed = false;
    fakeServer = this;
    setTimeout(() => this.emit('open'), 0);
  }
  addEventListener(type, fn) {
    (this.listeners[type] ||= []).push(fn);
  }
  emit(type, ev) {
    for (const fn of this.listeners[type] || []) fn(ev);
  }
  send(buf) {
    sent.push(Buffer.from(buf));
    fakeServer.onClientData(Buffer.from(buf));
  }
  onClientData() {} // test drives the server explicitly via deliver()
  close() { this.closed = true; this.emit('close'); }
  // server -> client
  deliver(buf) {
    this.emit('message', { data: buf.buffer.slice(buf.byteOffset, buf.byteOffset + buf.byteLength) });
  }
}

globalThis.WebSocket = FakeWebSocket;

const clientMod = await import(pathToFileURL(CLIENT).href);
const { Vnc, open } = clientMod;
const desMod = await import(new URL('./core_des.mjs', pathToFileURL(CLIENT).href).href);
const NoVncDES = desMod.default;

function vncEncrypt(challenge, password) {
  const pw = [...password].slice(0, 8).map((c) => c.charCodeAt(0));
  while (pw.length < 8) pw.push(0);
  const des = new NoVncDES(pw);
  return Buffer.from(des.encrypt([...challenge]));
}

function serverInit(width, height) {
  const b = Buffer.alloc(24);
  b.writeUInt16BE(width, 0);
  b.writeUInt16BE(height, 2);
  b.writeUInt32BE(0, 20); // name length 0
  return b;
}

let passed = 0;
function ok(name, fn) {
  fn();
  passed += 1;
  console.log('ok', name);
}

// --- test 1: full handshake with the real byte sequence --------------
async function testHandshake() {
  sent = [];
  const v = new Vnc('wss://x.vnc.educoder.net/websockify', PASSWORD);
  const p = v.connect();
  await new Promise((r) => setTimeout(r, 20));
  // server: version
  fakeServer.deliver(Buffer.from('RFB 003.008\n', 'ascii'));
  await new Promise((r) => setTimeout(r, 20));
  // client must have replied with its version
  assert.strictEqual(sent.length, 1);
  assert.strictEqual(sent[0].toString('ascii'), 'RFB 003.008\n');
  // server: security list [19, 2]
  fakeServer.deliver(Buffer.from([2, 19, 2]));
  await new Promise((r) => setTimeout(r, 20));
  // client must have chosen VNC-Auth (2)
  assert.strictEqual(sent.length, 2);
  assert.strictEqual(sent[1][0], 2);
  // server: 16-byte challenge
  fakeServer.deliver(CHALLENGE);
  await new Promise((r) => setTimeout(r, 20));
  // client must have answered with DES(password, challenge)
  assert.strictEqual(sent.length, 3);
  assert.deepStrictEqual(sent[2], vncEncrypt(CHALLENGE, PASSWORD));
  // server: SecurityResult 0, then ServerInit 1024x768
  fakeServer.deliver(Buffer.concat([Buffer.from([0, 0, 0, 0]), serverInit(1024, 768)]));
  await p;
  // version parsed as 3.8, not 3.008
  assert.strictEqual(v.versionMajor, 3);
  assert.strictEqual(v.versionMinor, 8);
  // SecurityResult was consumed: width/height are real, not shifted
  assert.strictEqual(v.width, 1024);
  assert.strictEqual(v.height, 768);
  // client sent the shared flag after auth
  assert.strictEqual(sent[3][0], 1);
  v.close();
  ok('handshake: real sequence, VNC-Auth, SecurityResult consumed, 1024x768', () => {});
}

// --- test 2: no password + server demands auth -> fail fast ---------
async function testNoPassword() {
  sent = [];
  const v = new Vnc('wss://x.vnc.educoder.net/websockify', '');
  const p = v.connect();
  await new Promise((r) => setTimeout(r, 20));
  fakeServer.deliver(Buffer.from('RFB 003.008\n', 'ascii'));
  await new Promise((r) => setTimeout(r, 20));
  fakeServer.deliver(Buffer.from([2, 19, 2]));
  let err = null;
  try { await p; } catch (e) { err = e; }
  assert.ok(err, 'connect must reject');
  assert.match(err.message, /no password supplied/);
  // no auth response was sent: only the version reply, no choice byte
  assert.strictEqual(sent.length, 1, 'must not send a choice byte or an empty-password auth response');
  ok('fail-fast: no password + [19,2] throws before auth', () => {});
}

// --- test 3: None-only server still works (defensive) ---------------
async function testNoneAuth() {
  sent = [];
  const v = new Vnc('wss://x.vnc.educoder.net/websockify', '');
  const p = v.connect();
  await new Promise((r) => setTimeout(r, 20));
  fakeServer.deliver(Buffer.from('RFB 003.008\n', 'ascii'));
  await new Promise((r) => setTimeout(r, 20));
  fakeServer.deliver(Buffer.from([1, 1])); // only None
  await new Promise((r) => setTimeout(r, 20));
  assert.strictEqual(sent[1][0], 1);
  // server: SecurityResult 0 (RFB 3.8) then ServerInit
  fakeServer.deliver(Buffer.concat([Buffer.from([0, 0, 0, 0]), serverInit(800, 600)]));
  await p;
  assert.strictEqual(v.width, 800);
  assert.strictEqual(v.height, 600);
  v.close();
  ok('None-auth path still reads SecurityResult on 3.8', () => {});
}

if (process.argv.includes('--stdin-password')) {
  // test 4: password via stdin (config has no password key).
  // stdin is piped by the runner: printf 'testpw123' | node ... --stdin-password
  const fs = await import('node:fs');
  const os = await import('node:os');
  const path = await import('node:path');
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'vnctest-'));
  const cfg = path.join(dir, 'vnc.json');
  fs.writeFileSync(cfg, JSON.stringify({ link_url: 'https://x.vnc.educoder.net/vnc_lite.html', ws: 'wss://x.vnc.educoder.net/websockify' }));
  sent = [];
  const p = open(cfg);
  await new Promise((r) => setTimeout(r, 30));
  fakeServer.deliver(Buffer.from('RFB 003.008\n', 'ascii'));
  await new Promise((r) => setTimeout(r, 20));
  fakeServer.deliver(Buffer.from([2, 19, 2]));
  await new Promise((r) => setTimeout(r, 20));
  assert.strictEqual(sent[1][0], 2, 'stdin password must select VNC-Auth');
  fakeServer.deliver(CHALLENGE);
  await new Promise((r) => setTimeout(r, 20));
  assert.deepStrictEqual(sent[2], vncEncrypt(CHALLENGE, PASSWORD));
  fakeServer.deliver(Buffer.concat([Buffer.from([0, 0, 0, 0]), serverInit(1024, 768)]));
  const v = await p;
  assert.strictEqual(v.width, 1024);
  v.close();
  fs.rmSync(dir, { recursive: true, force: true });
  ok('stdin password: open() reads piped password, VNC-Auth succeeds', () => {});
  console.log(`PASS ${passed}/1`);
} else {
  await testHandshake();
  await testNoPassword();
  await testNoneAuth();
  console.log(`PASS ${passed}/3`);
}
