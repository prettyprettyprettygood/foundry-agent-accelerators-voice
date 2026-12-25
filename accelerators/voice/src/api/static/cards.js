/** What the caller can act on during a call: the keypad for their code, and the card that asks for their yes. */

import { readable } from "./captions.js";
import { button, grouped, h, icon } from "./dom.js";

const DIGITS = ["1", "2", "3", "4", "5", "6", "7", "8", "9"];

/** The code goes straight to our own system. The assistant is only told if it was right. */
export class Keypad {
  constructor({ onCode, onCancel }) {
    this.input = h("input", { class: "code", id: "code", inputMode: "numeric", autocomplete: "off",
      "aria-describedby": "keypad-problem", oninput: () => this.type(this.input.value) });
    this.title = h("h3", { id: "keypad-title", tabindex: -1 }, "Enter your six-digit code");
    this.about = h("p", { class: "mute" });
    this.problem = h("p", { class: "error", id: "keypad-problem", role: "alert" });
    this.hint = h("div");
    this.submit = h("button", { class: "btn primary" }, "Submit");
    this.element = h("form", { class: "card", "aria-labelledby": "keypad-title", hidden: true, onsubmit: (event) => {
      event.preventDefault();
      onCode(this.input.value);
    } },
    h("div", { class: "grow" }, this.title, this.about, h("label", { class: "unseen", htmlFor: "code" }, "Six-digit code"),
      this.input, this.problem, this.hint, h("div", { class: "row" }, this.submit, button("I don't have it", onCancel, { look: "quiet" }))),
    // A click leaves the cursor in the box, so typing can go on. Safari would otherwise drop it.
    h("div", { class: "digits", onmousedown: (event) => event.preventDefault() }, DIGITS.map((digit) => this.key(digit)),
      button("Clear", () => this.type(""), { look: "small" }), this.key("0"),
      button("⌫", () => this.type(this.input.value.slice(0, -1)), { "aria-label": "Delete the last digit" })));
  }

  key(digit) {
    return button(digit, () => this.type(this.input.value + digit));
  }

  /** Takes "482-915" as well, because that's how a code may look where it was copied from. */
  type(value) {
    this.input.value = value.replace(/\D/g, "").slice(0, 6);
    this.submit.disabled = this.input.value.length < 6;
  }

  get open() {
    return !this.element.hidden;
  }

  /** `example` is the sample caller's code, which only demos have. */
  show({ account, error, example }) {
    const opening = !this.open;
    if (!opening && !error && account === this.account) return;  // asked for again while they type it
    if (account) {
      this.account = account;
      this.about.textContent = `For account ${account}. The assistant doesn't hear or see it.`;
    }
    this.problem.textContent = error ?? "";
    this.hint.replaceChildren(example ? button(`Fill in the sample code ${example}`, () => this.type(example), { look: "small quiet" }) : "");
    this.type("");
    this.element.hidden = false;
    if (opening || this.element.contains(document.activeElement)) (matchMedia("(pointer: fine)").matches ? this.input : this.title).focus();
  }

  /** Returns true if the keypad had the focus, so the page can put it somewhere useful. */
  hide() {
    const focused = this.element.contains(document.activeElement);
    this.type("");
    this.element.hidden = true;
    return focused;
  }
}

/** Nothing changes until the caller agrees, out loud or with this button. It appears where they may be about to click on something else,
 * so it doesn't work right away. It can have the focus, though, which a button that's `disabled` can't. */
export function question(proposal, answer) {
  const yes = button("Yes, go ahead", () => { if (!yes.hasAttribute("aria-disabled")) answer("confirm"); },
    { look: "primary", shape: "check", "aria-disabled": "true" });
  setTimeout(() => yes.removeAttribute("aria-disabled"), 500);
  return h("section", { class: "card ask", "aria-labelledby": "question-title" },
    h("h3", { id: "question-title" }, proposal.label), h("p", {}, readable(proposal.read_back)),
    h("div", { class: "row" }, yes, button("No", () => answer("decline"))));
}

export function receipt({ label, record_id: record, reference }) {
  return h("div", { class: "receipt" }, icon("check"),
    h("div", {}, h("b", {}, label), h("span", {}, `${record}, reference ${grouped(reference)}`)));
}
