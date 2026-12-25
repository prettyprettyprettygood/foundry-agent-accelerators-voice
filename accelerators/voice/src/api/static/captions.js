/** What everyone says on a call, as it's being said. Shared by the caller's page, the desk and the supervisor's page. */

import { h } from "./dom.js";

const packed = (text) => text.replaceAll(" ", "");

/** Identifiers are spelled out for the voice. On screen, "S O, 4 8 2 1 5" is easier to read as "SO-48215". */
export const readable = (text) => text
  .replace(/\b([A-Z](?: [A-Z])*), (\d(?: \d){2,})\b/g, (_, letters, digits) => `${packed(letters)}-${packed(digits)}`)
  .replace(/\b(\d(?: \d){3}), (\d(?: \d){3})\b/g, (_, first, second) => `${packed(first)} ${packed(second)}`);

const NEAR = 80;  // pixels from the bottom: closer than this, the reader is following along

export class Captions {
  /** `names` says who is who. `mine` is the speaker shown on the right. */
  constructor(names, mine) {
    this.names = names;
    this.mine = mine;
    this.lines = new Map();
    this.spoken = h("div", { class: "unseen", "aria-live": "polite" });
    this.list = h("div", { class: "captions", tabindex: 0, role: "region", "aria-label": "Transcript",
      onscroll: () => { this.following = this.list.scrollHeight - this.list.scrollTop - this.list.clientHeight < NEAR; } });
    this.following = true;  // until the reader scrolls up to look at something
    new ResizeObserver(() => this.keepUp()).observe(this.list);
    this.announce = false;  // reads every finished line to screen readers, for calls without sound. What people type is always read.
  }

  show(line) {
    const { id, speaker, text, final } = line, typed = String(id).startsWith("typed_");
    this.put(line);
    if (final && text && speaker !== this.mine && (typed || this.announce)) this.say(`${this.names[speaker]}: ${readable(text)}`);
  }

  /** A line can grow until it's final. One that turns out to be empty was only noise, so it disappears. */
  put({ id, speaker, text, final, cut }) {
    const line = this.lines.get(id) ?? this.add(id, speaker);
    if (final && !text) {
      line.remove();
      this.lines.delete(id);
      return;
    }
    line.lastChild.replaceChildren(
      text ? readable(text) : h("span", { class: "dots", role: "img", "aria-label": "Speaking" }, h("i"), h("i"), h("i")),
      cut ? h("span", { class: "cut" }, " (interrupted)") : "");
    this.keepUp();
  }

  add(id, speaker) {
    const line = h("div", { class: "line", data: { speaker, ...(speaker === this.mine && { mine: "" }) } },
      h("span", { class: "who" }, this.names[speaker]), h("p"));
    this.lines.set(id, line);
    this.insert(line);
    return line;
  }

  /** Something that happened rather than something said, such as an associate joining. */
  note(...content) {
    const note = h("p", { class: "event" }, ...content);
    this.insert(note);
    this.say(note.textContent);
  }

  insert(element) {
    this.list.append(element);
    this.keepUp();
  }

  keepUp() {
    if (this.following) this.list.scrollTop = this.list.scrollHeight;
  }

  say(text) {
    this.spoken.append(h("p", {}, text));
    if (this.spoken.childElementCount > 5) this.spoken.firstChild.remove();
  }

  replace(lines) {
    this.lines.clear();
    this.list.replaceChildren();
    this.following = true;
    lines.forEach((line) => this.put(line));
  }
}
