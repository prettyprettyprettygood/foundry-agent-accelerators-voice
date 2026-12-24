import { once } from 'node:events';
import { mkdtempSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import assert from 'node:assert/strict';
import { test } from 'node:test';
import WebSocket from 'ws';
import { buildServer } from '../src/server.mjs';
import { createCall, openDesk } from '../src/policy.mjs';
import { createLiveProtocol, settings } from '../src/live.mjs';

test('policy only accepts synthetic order IDs and never writes on model proposals', () => {
  const desk = openDesk(':memory:');
  try {
    const call = createCall(desk);
    assert.ok(call.tool('issue_refund', { order: 'NS-1042' }).error);
    assert.ok(call.tool('order_status', { order: 'constructor' }).error);
    assert.ok(call.tool('propose_handoff', { reason: 'other', transcript: 'data' }).error);
    assert.equal(call.tool('order_status', { order: 'NS-1042' }).status, 'shipped');
    assert.ok(call.tool('propose_handoff', { reason: 'delivery_issue' }).proposed);
    assert.deepEqual(desk.list(), []);
    const ticket = call.handoff();
    assert.equal(ticket.order_id, 'NS-1042');
    assert.equal(call.handoff().id, ticket.id);
    assert.ok(call.tool('return_eligibility', { order: 'NS-1806' }).error);
    assert.equal(desk.resolve(ticket.id), false);
    assert.equal(desk.claim(ticket.id), true);
    assert.equal(desk.claim(ticket.id), false);
    assert.equal(desk.resolve(ticket.id), true);
    assert.equal(call.handoff().status, 'resolved');
  } finally { desk.close(); }
});

test('restart makes unowned active work claimable and preserves idempotency', () => {
  const dir = mkdtempSync(join(tmpdir(), 'voice-test-'));
  let desk;
  try {
    const path = join(dir, 'queue.sqlite');
    desk = openDesk(path);
    const ticket = createCall(desk, 'persistent-call').handoff();
    assert.equal(desk.claim(ticket.id), true);
    desk.close();
    desk = openDesk(path);
    assert.equal(desk.get(ticket.id).status, 'waiting');
    assert.equal(createCall(desk, 'persistent-call').handoff().id, ticket.id);
  } finally {
    desk?.close();
    rmSync(join(dir, 'queue.sqlite'), { force: true });
    rmSync(dir, { recursive: true });
  }
});

test('live protocol ignores interrupted or redundant tool calls and emits grounded results', () => {
  const desk = openDesk(':memory:');
  try {
    const upstream = [], browser = [];
    const handle = createLiveProtocol(createCall(desk), event => upstream.push(event), event => browser.push(event));
    const done = (id, status = 'completed') => ({ type: 'response.done', response: { id, status, output: [
      { type: 'function_call', status: 'completed', name: 'order_status', call_id: 'x',
        arguments: '{"order":"NS-1042"}' }
    ] } });
    handle({ type: 'session.updated' });
    handle({ type: 'response.created', response: { id: 'interrupted' } });
    handle({ type: 'input_audio_buffer.speech_started' });
    handle({ type: 'response.audio.delta', response_id: 'interrupted', delta: 'AAAA' });
    handle(done('interrupted'));
    handle(done('incomplete', 'incomplete'));
    assert.deepEqual(browser.map(x => x.type), ['ready', 'interrupt']);
    assert.deepEqual(upstream, []);
    handle(done('allowed'));
    handle(done('allowed'));
    assert.deepEqual(upstream.map(x => x.type), ['conversation.item.create', 'response.create']);
    assert.equal(JSON.parse(upstream[0].item.output).policy, 'SHIP-01');
    assert.equal(browser.at(-1).policy, 'SHIP-01');
    assert.deepEqual(desk.list(), []);
  } finally { desk.close(); }
});

test('Voice Live settings decline untrusted URLs before an Entra token can be sent', () => {
  assert.equal(settings({}), null);
  const env = { VOICE_LIVE_MODEL: 'gpt-realtime', VOICE_LIVE_ENDPOINT: 'https://demo.services.ai.azure.com/' };
  assert.equal(settings(env).href, 'wss://demo.services.ai.azure.com/voice-live/realtime?api-version=2025-10-01&model=gpt-realtime');
  assert.throws(() => settings({ ...env, VOICE_LIVE_ENDPOINT: 'https://demo.services.ai.azure.com.example.org/' }));
});

let app, base;
async function start(t, opts) {
  app = buildServer(opts);
  app.server.listen(0, '127.0.0.1');
  await once(app.server, 'listening');
  base = `http://127.0.0.1:${app.server.address().port}`;
  t.after(() => app.close());
}
function peer(path, origin = base) {
  const ws = new WebSocket(base.replace('http', 'ws') + path, { origin });
  const inbox = [];
  let wake;
  ws.on('message', data => { inbox.push(JSON.parse(data)); wake?.(); });
  return {
    ws,
    send: (type, data) => ws.send(JSON.stringify({ type, ...data })),
    async take(type, match = () => true) {
      for (;;) {
        const index = inbox.findIndex(event => event.type === type && match(event));
        if (index >= 0) return inbox.splice(index, 1)[0];
        await new Promise((resolve, reject) => {
          const timer = setTimeout(() => reject(new Error(`Missing ${type}: ${JSON.stringify(inbox)}`)), 2500);
          wake = () => { clearTimeout(timer); resolve(); };
        });
      }
    }
  };
}

test('browser transport rejects a foreign origin and completes a simulated call and reassigned handoff', async t => {
  await start(t);
  const page = await fetch(base);
  assert.equal(page.status, 200);
  assert.match(await page.text(), /Northstar Outfitters/);
  const deskPage = await fetch(`${base}/?desk=1`);
  assert.equal(deskPage.status, 200);
  await deskPage.text();
  const external = peer('/desk', 'https://example.org');
  assert.match(String((await once(external.ws, 'error'))[0]), /403/);
  const caller = peer('/call'), desk = peer('/desk'), second = peer('/desk');
  assert.match((await caller.take('hello')).disclosure, /AI assistant/);
  caller.send('start', { mode: 'simulate' });
  await caller.take('ready');
  caller.send('text', { text: 'Where is NS-1042?' });
  assert.match((await caller.take('assistant')).text, /two business days/);
  assert.equal((await caller.take('policy')).policy, 'SHIP-01');
  caller.send('text', { text: 'My package is missing' });
  await caller.take('policy', event => event.policy === 'HUM-01');
  assert.equal((await desk.take('queue')).tickets.length, 0);
  caller.send('handoff');
  const { id } = await caller.take('handoff');
  caller.send('handoff');
  assert.equal((await caller.take('handoff')).id, id);
  const queue = await desk.take('queue', event => event.tickets.length > 0);
  assert.equal(queue.tickets[0].order_id, 'NS-1042');
  desk.send('claim', { id });
  await caller.take('joined');
  await second.take('queue', event => event.tickets[0]?.status === 'active');
  second.send('claim', { id });
  await second.take('notice');
  caller.send('text', { text: 'I still need help' });
  assert.equal((await desk.take('human')).text, 'I still need help');
  desk.ws.close();
  await caller.take('waiting');
  second.send('claim', { id });
  await second.take('joined');
  second.send('text', { text: 'I can look into this' });
  assert.equal((await caller.take('human')).text, 'I can look into this');
  second.send('resolve', { id });
  assert.equal((await caller.take('resolved')).id, id);
});

test('live handoff stops the assistant and routes PCM only to the claimed associate', async t => {
  const frames = [];
  let stopped;
  await start(t, { liveUrl: new URL('wss://demo.services.ai.azure.com'), dial: async (_url, _call, send, signal) => {
    stopped = signal;
    setImmediate(() => send({ type: 'ready' }));
    return { audio: frame => frames.push(frame) };
  } });
  const caller = peer('/call'), desk = peer('/desk');
  await caller.take('hello');
  caller.send('start', { mode: 'live' });
  await caller.take('ready');
  caller.send('audio', { audio: 'AAA=' });
  caller.send('handoff');
  const { id } = await caller.take('handoff');
  caller.send('audio', { audio: 'AQA=' });
  assert.deepEqual(frames, ['AAA=']);
  assert.equal(stopped.aborted, true);
  desk.send('claim', { id });
  assert.equal((await desk.take('joined')).mode, 'live');
  caller.send('audio', { audio: 'AgA=' });
  assert.equal((await desk.take('audio')).audio, 'AgA=');
  desk.send('audio', { audio: 'AwA=' });
  assert.equal((await caller.take('audio')).audio, 'AwA=');
});

test('Azure failure still lets the caller request human help', async t => {
  await start(t, { liveUrl: new URL('wss://demo.services.ai.azure.com'), dial: async () => {
    throw new Error('Azure unavailable');
  } });
  const caller = peer('/call'), desk = peer('/desk');
  await caller.take('hello');
  caller.send('start', { mode: 'live' });
  await caller.take('unavailable');
  caller.send('handoff');
  const { id } = await caller.take('handoff');
  await desk.take('queue', event => event.tickets[0]?.id === id);
  desk.send('claim', { id });
  await caller.take('joined');
  caller.send('text', { text: 'Can you help me with my order?' });
  assert.equal((await desk.take('human')).text, 'Can you help me with my order?');
});
