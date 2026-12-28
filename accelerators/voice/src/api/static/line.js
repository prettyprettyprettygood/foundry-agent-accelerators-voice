/** The caller's line, which outlives a broken connection. The other end is `CallersLine` in `core/line.py`. */

import { connect } from "./api.js";

const SOON = 200, LATER = 1000;         // ms before the first try to come back, and before each of the others
const PATIENCE = 30_000;                // about as long as the call center waits
const OVER = [1000, 1003, 1008, 1012];  // the call center closed it on purpose

/** A WebSocket delivers everything in order. So when the page connects again, it's enough that each side says how many
 * messages it has got, and the other one sends the rest. Nothing gets lost, and nothing arrives twice. Only what the
 * microphone picked up isn't sent again. */
export class CallersLine {
  began = false;
  ready = false;  // whether the call center gets what we send now
  away = false;
  over = false;
  call = null;    // its ID, and the key that brings us back to it
  got = 0;        // messages from the call center, audio included
  sent = [];      // messages to it, without audio. Some wait here for the line to open
  played = null;  // the last report of this, which it needs again

  /** `on` is what `connect` takes, plus `on.away(away)` for when the connection breaks and when it's back. */
  constructor(on) {
    this.on = on;
  }

  open() {
    this.began = true;
    this.connect("/call", () => this.catchUp(0));
  }

  connect(path, opened) {
    this.socket = connect(path, {
      ...this.on,
      opened,
      closed: (code) => this.lost(code),
      any: (type) => { if (type !== "alive" && type !== "back") this.got += 1; },
      call: ({ id, key, ...rest }) => {
        this.call = { id, key };
        this.on.call(rest);
      },
      back: ({ got, count }) => {
        this.got = count;
        this.away = false;
        this.catchUp(got);
        this.on.away(false);
      },
    });
  }

  catchUp(from) {
    this.ready = true;
    this.sent.slice(from).forEach((message) => this.socket.send(...message));
    if (this.played) this.socket.send("played", this.played);
  }

  lost(code) {
    this.ready = false;
    if (this.over) return;
    if (!this.call || OVER.includes(code) || (this.away && Date.now() - this.since > PATIENCE)) {
      this.on.closed(code);
      return;
    }
    const first = !this.away;
    this.timer = setTimeout(() => this.connect("/call/again", () => this.socket.send("again", { ...this.call, got: this.got })),
      first ? SOON : LATER);
    if (!first) return;
    this.away = true;
    this.since = Date.now();
    this.on.away(true);
  }

  send(type, fields) {
    if (type === "played") this.played = fields;
    else this.sent.push([type, fields]);
    if (this.ready) this.socket.send(type, fields);
  }

  audio(pcm) {
    if (this.ready) this.socket.audio(pcm);
  }

  close() {
    this.over = true;
    this.sent = [];  // the caller's code can be among it
    clearTimeout(this.timer);
    this.socket?.close();
  }
}
