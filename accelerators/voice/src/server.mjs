import { createServer } from 'node:http';
import { readFileSync } from 'node:fs';
import { pathToFileURL } from 'node:url';
import { WebSocket, WebSocketServer } from 'ws';
import { createCall, disclosure, openDesk, pack, simulate } from './policy.mjs';
import { connectLive, settings } from './live.mjs';

const assets = new Map([
  ['/', ['index.html', 'text/html']],
  ['/app.js', ['app.js', 'text/javascript']],
  ['/style.css', ['style.css', 'text/css']],
  ['/capture.js', ['capture.js', 'text/javascript']]
].map(([path, [file, type]]) => [path, [readFileSync(new URL(`../public/${file}`, import.meta.url)), type]]));
const MAX_CALL_MS = 15 * 60_000;
const uuid = /^[a-f0-9-]{36}$/;

export function buildServer({ dbPath = ':memory:', liveUrl = null, dial = connectLive } = {}) {
  const desk = openDesk(dbPath);
  const calls = new Map(), operators = new Map();
  const sockets = new WebSocketServer({ noServer: true, maxPayload: 16_384, clientTracking: true });
  const send = (ws, message) => {
    if (ws?.readyState !== WebSocket.OPEN) return;
    if (ws.bufferedAmount > 1_048_576) return ws.close(1013, 'Slow connection');
    ws.send(JSON.stringify(message));
  };
  const publishQueue = () => {
    const tickets = desk.list().map(ticket => ({ ...ticket, connected: calls.has(ticket.id) }));
    for (const ws of operators.keys()) send(ws, { type: 'queue', tickets });
  };
  const server = createServer((req, res) => {
    res.setHeader('Cache-Control', 'no-store');
    res.setHeader('X-Content-Type-Options', 'nosniff');
    res.setHeader('Content-Security-Policy', "default-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'");
    if (!/^127\.0\.0\.1(?::\d+)?$/.test(req.headers.host ?? '')) return res.writeHead(403).end();
    const asset = req.method === 'GET' && assets.get(req.url?.split('?', 1)[0]);
    if (asset) return res.writeHead(200, { 'Content-Type': `${asset[1]}; charset=utf-8` }).end(asset[0]);
    res.writeHead(404).end();
  });
  server.on('upgrade', (req, socket, head) => {
    if (!/^127\.0\.0\.1(?::\d+)?$/.test(req.headers.host ?? '')
      || req.headers.origin !== `http://${req.headers.host}`
      || !['/call', '/desk'].includes(req.url) || sockets.clients.size >= 32) {
      socket.end('HTTP/1.1 403 Forbidden\r\nConnection: close\r\n\r\n');
      return;
    }
    sockets.handleUpgrade(req, socket, head, ws => sockets.emit('connection', ws, req));
  });
  sockets.on('connection', (ws, req) => {
    ws.on('error', () => {});
    const operator = req.url === '/desk';
    const call = operator ? null : createCall(desk);
    const azure = new AbortController();
    let mode, link, liveReady = false, selected, startup;
    const failLive = () => {
      clearTimeout(startup);
      if (azure.signal.aborted) return;
      azure.abort();
      send(ws, { type: 'interrupt' });
      send(ws, { type: 'unavailable' });
    };
    const expire = setTimeout(() => ws.close(1000, 'Demo time limit'), MAX_CALL_MS);
    if (operator) {
      operators.set(ws, null);
      publishQueue();
    } else send(ws, { type: 'hello', live: Boolean(liveUrl), disclosure });

    ws.on('message', (raw, binary) => {
      if (binary) return ws.close(1003);
      let data;
      try { data = JSON.parse(raw); } catch { return ws.close(1007); }
      if (!data || typeof data !== 'object') return;
      if (operator && ['claim', 'resolve'].includes(data.type)) {
        if (typeof data.id !== 'string' || !uuid.test(data.id)) return;
        if (data.type === 'claim' && !operators.get(ws) && desk.claim(data.id)) {
          selected = data.id;
          operators.set(ws, selected);
          send(ws, { type: 'joined', id: selected, mode: calls.get(selected)?.mode });
          send(calls.get(selected)?.socket, { type: 'joined', id: selected });
        } else if (data.type === 'resolve' && data.id === selected && desk.resolve(selected)) {
          send(calls.get(selected)?.socket, { type: 'resolved', id: selected });
          send(ws, { type: 'resolved', id: selected });
          selected = undefined;
          operators.set(ws, null);
        } else send(ws, { type: 'notice', text: 'This ticket is no longer available for that action.' });
        publishQueue();
        return;
      }
      if (!operator && data.type === 'start' && !mode) {
        if (data.mode === 'simulate') {
          mode = data.mode;
          send(ws, { type: 'ready' });
        } else if (data.mode === 'live' && liveUrl) {
          mode = data.mode;
          startup = setTimeout(failLive, 25_000);
          dial(liveUrl, call, event => {
            if (azure.signal.aborted || call.ticket) return;
            if (event.type === 'unavailable') return failLive();
            if (event.type === 'ready') {
              liveReady = true;
              clearTimeout(startup);
            }
            send(ws, event);
          }, azure.signal).then(value => { link = value; }).catch(failLive);
        }
        return;
      }
      if (!operator && mode && data.type === 'handoff') {
        const ticket = call.handoff();
        clearTimeout(startup);
        azure.abort();
        if (ticket.status !== 'resolved') calls.set(ticket.id, { socket: ws, mode });
        send(ws, { type: 'handoff', id: ticket.id, status: ticket.status });
        publishQueue();
        return;
      }
      if (!operator && data.type === 'text' && typeof data.text === 'string'
        && data.text.trim() && data.text.length <= 300 && mode === 'simulate' && !call.ticket) {
        const { text, result } = simulate(call, data.text);
        send(ws, { type: 'assistant', text });
        if (result?.policy) send(ws, { type: 'policy', ...result });
        return;
      }
      const audio = data.type === 'audio' && typeof data.audio === 'string' && data.audio.length <= 8192
        && data.audio.length > 0 && data.audio.length % 4 === 0 && /^[A-Za-z0-9+/]+={0,2}$/.test(data.audio)
        && Buffer.from(data.audio, 'base64').length % 2 === 0;
      if (!operator && liveReady && audio && !call.ticket && !azure.signal.aborted) return link?.audio(data.audio);
      const id = operator ? selected : call.ticket?.id;
      if (!id || desk.get(id)?.status !== 'active') return;
      const active = calls.get(id);
      if (audio && active?.mode !== 'live') return;
      const peer = operator ? active?.socket : [...operators].find(([, ticket]) => ticket === id)?.[0];
      if (audio) send(peer, { type: 'audio', audio: data.audio });
      else if (data.type === 'text' && typeof data.text === 'string' && data.text.trim() && data.text.length <= 300) {
        send(peer, { type: 'human', text: data.text });
      }
    });
    ws.on('close', () => {
      clearTimeout(expire);
      clearTimeout(startup);
      azure.abort();
      if (operator) {
        operators.delete(ws);
        if (selected) {
          desk.release(selected);
          send(calls.get(selected)?.socket, { type: 'waiting' });
        }
      } else if (call.ticket) {
        calls.delete(call.ticket.id);
        const owner = [...operators].find(([, id]) => id === call.ticket.id)?.[0];
        send(owner, { type: 'notice', text: 'The caller disconnected.' });
      }
      publishQueue();
    });
  });
  return {
    server,
    close: async () => {
      for (const ws of sockets.clients) ws.terminate();
      await new Promise(resolve => sockets.close(resolve));
      await new Promise((resolve, reject) => server.close(error => error ? reject(error) : resolve()));
      desk.close();
    }
  };
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  const app = buildServer({ dbPath: process.env.VOICE_DB ?? 'voice-demo.sqlite', liveUrl: settings() });
  app.server.listen(Number(process.env.PORT ?? 8780), '127.0.0.1', () => {
    console.log(`${pack.name} voice demo: http://127.0.0.1:${app.server.address().port}`);
  });
  for (const signal of ['SIGINT', 'SIGTERM']) process.once(signal, () => void app.close());
}
