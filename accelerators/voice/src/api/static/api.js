/** Requests to our own API, and the two WebSockets. */

import { address, signInPage } from "./places.js";

const signIn = () => location.assign(signInPage());
/** An open dialog keeps what was typed into it, and says how to sign in without losing that. */
let signedOut = () => document.querySelector("dialog[open]") || signIn();

/** The sign-in page takes the place of this one. Where that would do more harm, `decide` gets `signIn` and chooses when to call it. */
export function whenSignedOut(decide) {
  signedOut = () => decide(signIn);
}

export async function api(method, path, body) {
  const headers = { "x-voice-page": "1", ...(body && { "content-type": "application/json" }) };
  const response = await fetch(address(`/api${path}`), { method, headers, body: body && JSON.stringify(body) }).catch(() => {
    throw new Error("The call center can't be reached. Check your connection.");
  });
  if (response.status === 401) {
    signedOut();
    throw Object.assign(new Error("You need to sign in again."), { status: 401, signInPage: signInPage() });
  }
  const data = response.status === 204 ? null : await response.json().catch(() => undefined);
  if (!response.ok) {
    const message = data?.detail ?? `The call center answered with error ${response.status}.`;
    throw Object.assign(new Error(message), { status: response.status });
  }
  if (data === undefined) throw new Error("The call center's answer was cut off. Please try again.");
  return data;
}

const LATE = 96 * 1024;  // two seconds of audio still waiting to be sent: after that, new audio is dropped
const SILENT = 8000;     // ms without a message. The call center sends one every three seconds, so the connection is dead
const HUNG_UP = 1000, DEAD = 4001, BROKEN = 1006;

/** Opens a socket. JSON messages go to `on[type]`, audio to `on.audio`, and `on.closed(code)` is called once at the end.
 * Before each of them, `on.any(type)` is told what came. */
export function connect(path, on) {
  const url = address(`/ws${path}`);
  url.protocol = url.protocol.replace("http", "ws");
  const socket = new WebSocket(url);
  let heard = Date.now();
  const closed = (code) => {
    clearInterval(watch);
    socket.onopen = socket.onclose = socket.onmessage = null;
    on.closed?.(code);
  };
  const watch = setInterval(() => {  // a browser can take minutes to notice that a connection is dead
    if (Date.now() - heard < SILENT) return;
    socket.close(DEAD);
    closed(BROKEN);
  }, 1000);
  socket.binaryType = "arraybuffer";
  socket.onopen = () => on.opened?.();
  socket.onclose = ({ code }) => closed(code);
  socket.onmessage = ({ data }) => {
    heard = Date.now();
    const { type, ...message } = typeof data === "string" ? JSON.parse(data) : { type: "audio" };
    on.any?.(type);
    on[type]?.(type === "audio" ? data : message);
  };
  const ready = () => socket.readyState === WebSocket.OPEN;
  return {
    /** Returns false when it couldn't be sent, because the socket isn't open yet or not anymore. */
    send: (type, fields) => {
      if (ready()) socket.send(JSON.stringify({ type, ...fields }));
      return ready();
    },
    audio: (pcm) => ready() && socket.bufferedAmount < LATE && socket.send(pcm),
    ready,
    close: () => socket.close(HUNG_UP),
  };
}
