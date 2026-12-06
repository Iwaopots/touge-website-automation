#!/usr/bin/env node
// Fixture tests for the plugin probe-harvest + VNC-info patch.
// Run: node test_plugin_probe_vnc.mjs   (host node 22+ or in-container node 24)
// No network, no credentials, no platform access: every platform call is
// answered by the stub fetch below. Exit non-zero on any failure.
import assert from 'node:assert/strict';
import { createTransport, TransportError } from '/srv/educoder-live/plugin-patched/cli/lib/transport.mjs';

const PLUGIN = '/srv/educoder-live/plugin-patched/cli/lib/transport.mjs';

const session = { remoteUserId: 9000001, session: 'sess-test', autologin: 'auto-test', zzud: 'zzud-test' };
const target = {
  binding: {
    courseId: '46CXUWNA', homeworkId: '4280851', taskId: 'taskaaa',
    practiceId: 'practice1', remoteUserId: 9000001, gameId: 111, challengeId: 222,
  },
};

function choiceRaw({ published = false, submitLimitNum = undefined, gui = false } = {}) {
  const sets = published
    ? [{ position: 1, result: false, standard_answer: 'B' }, { position: 2, result: false, standard_answer: 'A' }]
    : [{ position: 1, result: false }, { position: 2, result: false }];
  const raw = {
    game: { id: 111, identifier: 'taskaaa', status: 0, user_id: 9000001, challenge_id: 222, evaluate_count: 0 },
    challenge: { id: 222, subject: '选择题', description: 'desc', path: '' },
    user: { user_id: 9000001 },
    homework_common_id: 4280851,
    course_identifier: '46CXUWNA',
    myshixun: { identifier: 'practice1' },
    chooses: [
      { subject: 'Q1', question_name: '单选题', challenge_question: [{ option_name: 'a' }, { option_name: 'b' }, { option_name: 'c' }] },
      { subject: 'Q2', question_name: '单选题', challenge_question: [{ option_name: 'x' }, { option_name: 'y' }] },
    ],
    choose_test_cases: { challenge_chooses_count: 2, choose_correct_num: 0, test_sets: sets },
    shixun_choice_public_result: true,
    shixun_environments: gui ? [{ tab_type: 3, shixun_environment_id: 99 }] : [],
  };
  if (submitLimitNum !== undefined) raw.submit_limit_num = submitLimitNum;
  return raw;
}

function jsonResponse(data) {
  const buf = Buffer.from(JSON.stringify(data), 'utf8');
  async function* gen() { yield buf; }
  const body = gen();
  body.cancel = async () => {};
  return { status: 200, ok: true, body };
}

// Stub fetch: routes on method + pathname; choose_build answers come from a
// per-test script (array of responses consumed in order). Every POST body is recorded.
function makeStub({ taskRaw, chooseScript = [], startData = null }) {
  const posts = [];
  const calls = [];
  const request = async (url, options = {}) => {
    const u = new URL(url);
    const method = options.method || 'GET';
    calls.push(`${method} ${u.pathname}`);
    if (method === 'GET' && u.pathname === '/api/tasks/taskaaa.json') return jsonResponse(taskRaw);
    if (method === 'POST' && u.pathname === '/api/tasks/taskaaa/choose_build.json') {
      const body = JSON.parse(options.body);
      posts.push(body.answer);
      const next = chooseScript.shift();
      if (next === undefined) throw new Error('stub: no more choose_build responses scripted');
      return jsonResponse(next);
    }
    if (method === 'GET' && u.pathname === '/api/myshixuns/practice1/start.json') {
      return jsonResponse(startData);
    }
    throw new Error(`stub: unexpected ${method} ${u.pathname}`);
  };
  const transport = createTransport({
    baseUrl: 'http://127.0.0.1:9/api',
    fetch: request,
    signingAccessKey: 'test-ak',
    signingSecretKey: 'test-sk',
  });
  return { transport, posts, calls };
}

const fullKey = {
  challenge_chooses_count: 2, choose_correct_num: 2,
  test_sets: [
    { position: 1, result: true, standard_answer: 'B' },
    { position: 2, result: true, standard_answer: 'A' },
  ],
};
const probeKey = {
  challenge_chooses_count: 2, choose_correct_num: 1,
  test_sets: [
    { position: 1, result: false, standard_answer: 'B' },
    { position: 2, result: true, standard_answer: 'A' },
  ],
};

let passed = 0;
async function check(name, fn) {
  await fn();
  passed += 1;
  console.log(`PASS ${name}`);
}

const t1 = makeStub({ taskRaw: choiceRaw({ published: true }), chooseScript: [fullKey] });
await check('probe: published key submits directly (1 POST)', async () => {
  const r = await t1.transport.submitProbeChoices(session, target);
  assert.equal(r.state, 'passed');
  assert.equal(r.route, 'published');
  assert.equal(r.attempts, 1);
  assert.deepEqual(t1.posts, [['B', 'A']]);
});

const t2 = makeStub({ taskRaw: choiceRaw(), chooseScript: [probeKey, fullKey] });
await check('probe: harvest then final (2 POSTs, probe A then key)', async () => {
  const r = await t2.transport.submitProbeChoices(session, target);
  assert.equal(r.state, 'passed');
  assert.equal(r.route, 'probe');
  assert.equal(r.attempts, 2);
  assert.deepEqual(t2.posts, [['A', 'A'], ['B', 'A']]);
  assert.deepEqual(r.key, ['B', 'A']);
});

const t3 = makeStub({ taskRaw: choiceRaw(), chooseScript: [fullKey] });
await check('probe: probe itself all-correct stops after 1 POST', async () => {
  const r = await t3.transport.submitProbeChoices(session, target);
  assert.equal(r.state, 'passed');
  assert.equal(r.attempts, 1);
  assert.deepEqual(t3.posts, [['A', 'A']]);
});

const incomplete = {
  challenge_chooses_count: 2, choose_correct_num: 0,
  test_sets: [
    { position: 1, result: false, standard_answer: 'B' },
    { position: 2, result: false },
  ],
};
const t4 = makeStub({ taskRaw: choiceRaw(), chooseScript: [incomplete] });
await check('probe: incomplete key returns incomplete-key, no final POST', async () => {
  const r = await t4.transport.submitProbeChoices(session, target);
  assert.equal(r.state, 'incomplete-key');
  assert.equal(r.attempts, 1);
  assert.equal(t4.posts.length, 1);
});

const t5 = makeStub({ taskRaw: choiceRaw({ submitLimitNum: 1 }), chooseScript: [fullKey] });
await check('probe: budget refusal makes 0 POSTs', async () => {
  await assert.rejects(
    () => t5.transport.submitProbeChoices(session, target),
    error => error instanceof TransportError && error.code === 'probe_budget',
  );
  assert.equal(t5.posts.length, 0);
});

const t6 = makeStub({
  taskRaw: choiceRaw({ gui: true }),
  startData: { status: 0, data: { link_url: 'https://abc123.vnc.educoder.net/vnc_lite.html?path=websockify' } },
});
await check('vnc-info: ready with noVNC link', async () => {
  const r = await t6.transport.getVncInfo(session, target);
  assert.equal(r.ready, true);
  assert.equal(r.linkUrl, 'https://abc123.vnc.educoder.net/vnc_lite.html?path=websockify');
});

const t7 = makeStub({
  taskRaw: choiceRaw({ gui: true }),
  startData: { status: 0, data: { link_url: 'https://evil.example.com/x' } },
});
await check('vnc-info: non-VNC host is rejected', async () => {
  await assert.rejects(
    () => t7.transport.getVncInfo(session, target),
    error => error instanceof TransportError && error.code === 'manual_required',
  );
});

const t8 = makeStub({
  taskRaw: choiceRaw({ gui: true }),
  startData: { status: 5, data: null },
});
await check('vnc-info: not-ready start returns ready:false', async () => {
  const r = await t8.transport.getVncInfo(session, target);
  assert.equal(r.ready, false);
});

const t9 = makeStub({ taskRaw: choiceRaw({ published: true }) });
await check('inspect: surfaces choicePublishedKey when published', async () => {
  const task = await t9.transport.inspect(session, target);
  assert.equal(task.kind, 'choice');
  assert.deepEqual(task.choicePublishedKey, ['B', 'A']);
});

const t10 = makeStub({ taskRaw: choiceRaw() });
await check('inspect: no choicePublishedKey when not published', async () => {
  const task = await t10.transport.inspect(session, target);
  assert.equal(task.kind, 'choice');
  assert.equal(task.choicePublishedKey, undefined);
});

console.log(`\n${passed}/10 fixture tests passed (${PLUGIN})`);
