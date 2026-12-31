/** Small helpers for building pages. Text always goes in as text, so nothing said on a call can turn into markup. */

export const $ = (selector) => document.querySelector(selector);

export function h(tag, props, ...children) {
  const element = document.createElement(tag);
  for (const [name, value] of Object.entries(props ?? {})) {
    if (value === null || value === undefined || value === false) continue;
    if (name.startsWith("on")) element.addEventListener(name.slice(2), value);
    else if (name === "class") element.className = value;
    else if (name === "data") Object.assign(element.dataset, value);
    else if (name in element && !name.startsWith("aria")) element[name] = value;
    else element.setAttribute(name, value === true ? "" : value);
  }
  element.append(...children.flat(2).filter((child) => child !== null && child !== undefined && child !== false));
  return element;
}

const SHAPES = {
  phone: "M5 4h3l2 5-2.5 1.5a11 11 0 0 0 6 6L15 14l5 2v3a2 2 0 0 1-2 2A15 15 0 0 1 3 6a2 2 0 0 1 2-2z",
  hangUp: "M3.5 14.2v-1.4c0-1 .7-1.9 1.7-2.2 4.4-1.4 9.2-1.4 13.6 0 1 .3 1.7 1.2 1.7 2.2v1.4c0 .8-.7 1.4-1.5 1.2l-2.7-.6a1.2 "
    + "1.2 0 0 1-1-1.2V12a13 13 0 0 0-6.6 0v1.6c0 .6-.4 1.1-1 1.2l-2.7.6c-.8.2-1.5-.4-1.5-1.2z",
  mic: "M12 3a3 3 0 0 1 3 3v5a3 3 0 0 1-6 0V6a3 3 0 0 1 3-3zM6 11a6 6 0 0 0 12 0M12 17v4",
  micOff: "M12 3a3 3 0 0 1 3 3v5a3 3 0 0 1-6 0V6a3 3 0 0 1 3-3zM6 11a6 6 0 0 0 12 0M12 17v4M4 3l16 18",
  person: "M12 12a4 4 0 1 0 0-8 4 4 0 0 0 0 8zM4 21c0-4 3.6-6 8-6s8 2 8 6",
  keyboard: "M3 7h18v10H3zM7 10.5h.01M11 10.5h.01M15 10.5h.01M8 14h8",
  send: "M5 12h14M13 6l6 6-6 6",
  check: "M5 12.5l4.5 4.5L19 7.5",
  bell: "M6 16V11a6 6 0 0 1 12 0v5l1.5 2h-15zM10 21h4",
  eye: "M2.5 12S6 5.5 12 5.5 21.5 12 21.5 12 18 18.5 12 18.5 2.5 12 2.5 12zM12 15a3 3 0 1 0 0-6 3 3 0 0 0 0 6z",
  close: "M6 6l12 12M18 6L6 18",
  home: "M3.5 11.5L12 4l8.5 7.5M6 9.5V20h12V9.5M10 20v-5.5h4V20",
  lock: "M8 11V8a4 4 0 0 1 8 0v3M6 11h12v9H6z",
  next: "M9 5l7 7-7 7",
  copy: "M9 9h11v11H9zM5.5 15H4V4h11v1.5",
};

/** Like `h`, for pictures. Drawings are only for the eyes, so whoever draws one says the same thing in text. */
export function svg(tag, attributes, ...children) {
  const element = document.createElementNS("http://www.w3.org/2000/svg", tag);
  for (const [name, value] of Object.entries(attributes)) element.setAttribute(name, value);
  if (tag === "svg") element.setAttribute("aria-hidden", "true");
  element.append(...children.flat(2));
  return element;
}

export const icon = (name) => svg("svg", { viewBox: "0 0 24 24", class: "icon" }, svg("path", { d: SHAPES[name] }));

export function button(label, onclick, { look = "", shape, ...props } = {}) {
  return h("button", { type: "button", class: `btn ${look}`, onclick, ...props }, shape && icon(shape), label);
}

/** Replaces what an element shows, but only if the data changed. Whoever uses the keyboard keeps their place. */
export function show(element, data, build) {
  const now = JSON.stringify(data) ?? "";
  if (element.shown === now) return;
  const focused = element.contains(document.activeElement) && document.activeElement;
  element.shown = now;
  element.replaceChildren(...[build(data)].flat(2).filter(Boolean));
  if (focused && !focused.isConnected) (successor(focused, element) ?? area(element))?.focus({ preventScroll: true });
}

/** Where people who use the keyboard go on when the button they pressed is gone, instead of at the top of the page: at the one that took its
 * place, or in its part of the page. */
function successor({ dataset: { key }, tagName, textContent }, within) {
  const same = (other) => (key ? other.dataset.key === key : other.textContent === textContent);
  const [match, another] = [...within.querySelectorAll(tagName)].filter(same);
  return another ? undefined : match;
}
const area = (element) => element?.closest("[tabindex]");

/** A key that's held down counts once. Otherwise it would also press whatever takes the place of the first button. */
document.addEventListener("keydown", (event) => {
  if (event.repeat && event.key === "Enter" && !event.target.matches("textarea")) event.preventDefault();
}, true);

/** Safari gives the focus to what's around a button that's clicked, and not to the button. Then the keyboard would lose its place. */
document.addEventListener("click", ({ target }) => {
  const clicked = target.closest("button");
  if (document.activeElement?.contains(clicked)) clicked.focus({ preventScroll: true });
}, true);

export function toast(text, tone = "") {
  const note = h("div", { class: `toast ${tone}` }, text), toasts = $("#toasts");
  [...toasts.children].find((other) => other.textContent === text)?.remove();
  toasts.append(note);
  setTimeout(() => note.remove(), tone === "bad" ? 7000 : 4000);
}

/** Runs work started by a click, with the button switched off meanwhile. Shows the server's sentence if it fails. */
export async function attempt(work, trigger) {
  const focused = trigger && document.activeElement === trigger, around = area(trigger);
  if (trigger) trigger.disabled = true;
  try {
    return await work();
  } catch (error) {
    toast(error.message, "bad");
  } finally {
    if (trigger) trigger.disabled = false;
    if (focused && document.activeElement === document.body) (trigger.isConnected ? trigger : around)?.focus({ preventScroll: true });
  }
}

/** "Spanish" for a code such as `es` or `es-US`. */
export const language = (code) => new Intl.DisplayNames(["en"], { type: "language" }).of(code.split("-")[0]);

let place = null;  // where the keyboard goes back to after the next dialog, if that isn't where it is now

/** Opens a dialog. Toasts move into it meanwhile: the browser hides everything outside from screen readers. */
export function open(dialog) {
  const toasts = $("#toasts"), focused = document.activeElement;
  dialog.place = place ?? { trigger: focused, around: area(focused) };
  dialog.addEventListener("close", () => {
    if (dialog.contains(toasts)) ($("dialog[open]") ?? document.body).append(toasts);  // otherwise the next dialog already has them
    const { trigger, around } = dialog.place, now = document.activeElement;
    if (now !== document.body && !dialog.contains(now)) return;  // the browser went back, or the next dialog is open
    (trigger.isConnected ? trigger : around && (successor(trigger, around) ?? around))?.focus({ preventScroll: true });
  }, { once: true });
  dialog.append(toasts);
  dialog.showModal();
}

function control({ name, label, type = "text", options, value, hint, ...props }) {
  const input = options
    ? h("select", { name, ...props }, Object.entries(options).map(([each, text]) => h("option", { value: each, selected: each === String(value) }, text)))
    : h(type === "textarea" ? "textarea" : "input", { name, ...(type !== "textarea" && { type }), value, ...props });
  return h("label", { class: "field" }, h("span", {}, label), input, hint && h("small", {}, hint));
}

/** Asks for a few values in a dialog. It stays open, with what was typed, until `run` succeeds. Closing it earlier
 * doesn't stop what is already on its way, so its button says "Close" then, and an error still shows up. If `run` returns
 * a function, that comes next, even then: it may show what nobody can look up later. If that could wait, `run` can ask
 * its second argument whether the dialog is still open. `fields` can be elements too. With `only`, there's nothing to
 * cancel. */
export function ask({ title, text, fields = [], submit, run = () => {}, only = false }) {
  const problem = h("p", { class: "error", role: "alert", hidden: true });
  const go = h("button", { class: "btn primary" }, submit), back = button("Cancel", () => dialog.close());
  const busy = (on) => {
    go.disabled = on;
    back.textContent = on ? "Close" : "Cancel";
  };
  const form = h("form", {},
    h("h2", { id: "ask-title" }, title), [text].flat().filter(Boolean).map((line) => h("p", { class: "mute" }, line)),
    fields.map((field) => (field instanceof Node ? field : control(field))), problem,
    h("div", { class: "row" }, !only && back, go));
  const dialog = h("dialog", { "aria-labelledby": "ask-title" }, form);
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    busy(true);
    try {
      const next = await run(Object.fromEntries(new FormData(form)), () => dialog.open);
      if (dialog.open) {
        dialog.close();
        place = dialog.place;
      }
      next?.();
      place = null;
    } catch ({ message, signInPage }) {
      if (!dialog.open) return toast(message, "bad");
      const link = signInPage && h("a", { href: signInPage, target: "_blank" }, "Open the sign-in page in a new tab");
      problem.replaceChildren(message, ...(link ? [" ", link, ", then try again here."] : []));
      problem.hidden = false;
      busy(false);
    }
  });
  $("main").append(dialog);
  open(dialog);
  dialog.addEventListener("close", () => dialog.remove());
}

/** `cannot_work` becomes "Cannot work". */
export const words = (name) => {
  const text = String(name).replaceAll("_", " ");
  return text.charAt(0).toUpperCase() + text.slice(1);
};

/** Eight digits are easier to read, and to read out, in two groups. */
export const grouped = (reference) => reference.replace(/^(\d{4})(\d{4})$/, "$1 $2");

/** 75 seconds becomes "1:15". */
export function clock(seconds) {
  const whole = Math.max(0, Math.floor(seconds)), hours = Math.floor(whole / 3600);
  const parts = [Math.floor(whole / 60) % 60, whole % 60].map((part) => String(part).padStart(2, "0"));
  return hours ? `${hours}:${parts.join(":")}` : `${Number(parts[0])}:${parts[1]}`;
}
