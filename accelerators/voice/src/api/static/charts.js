/** Charts over time. The drawings have no text in them, so they can stretch to any width. The numbers are above each one. */

import { h, svg } from "./dom.js";

/** The next number that's easy to read, for the top of a chart. */
function round(most) {
  const ten = 10 ** Math.floor(Math.log10(Math.max(1, most)));
  return [1, 2, 3, 4, 5, 6, 8, 10].map((times) => times * ten).find((number) => number >= most);
}

/** Layers on top of each other, `{tone, values}`. As shares, every column with something in it is full. */
function columns(layers, sums, top) {
  return sums.map((sum, part) => {
    let y = 100;
    return layers.map(({ tone, values }) => {
      const height = (100 * values[part]) / (top ?? (sum || 1));
      y -= height;
      return svg("rect", { x: part + 0.12, width: 0.76, y, height, "data-tone": tone });
    });
  });
}

/** A line through all parts that have a value from 0 to 1. The others are left out, because nothing isn't the same as 0. */
function line(values) {
  const points = values.flatMap((value, part) => (value === null ? [] : `${part + 0.5} ${100 - 100 * value}`));
  if (!points.length) return [];
  return [svg("path", { class: "line", d: `M${points.join("L")}` }),
    svg("path", { class: "dots", d: points.map((point) => `M${point}h0`).join("") })];
}

/**
 * One chart. `names` says what each part of the period is called, and `rate` or `layers` what to draw. `about(part)` has the
 * numbers in words for a part, or for the whole period without one: `[text, tone, number]` each. `onpick` gets the part that
 * somebody points at or goes to with the arrow keys, and null afterwards. The keys begin at `start`, or at the end if it's -1.
 */
export function chart({ title, whole, names, start, layers, rate, shares, about, onpick }) {
  const sums = names.map((_, part) => (layers ?? []).reduce((sum, { values }) => sum + values[part], 0));
  const top = layers && !shares ? round(Math.max(...sums)) : null;
  const when = h("span", { class: "mute small" }), numbers = h("ul", { class: "legend" });
  const mark = svg("rect", { class: "mark", y: 0, width: 1, height: 100 });
  const at = (event) => Math.min(names.length - 1, Math.max(0, Math.floor((event.offsetX / slider.clientWidth) * names.length)));
  const slider = h("input", { type: "range", min: 0, max: names.length - 1, value: start < 0 ? names.length - 1 : start, "aria-label": title, data: { key: title },
    onpointermove: (event) => onpick(at(event)), onpointerleave: () => onpick(null),
    oninput: () => onpick(Number(slider.value)), onfocus: () => onpick(Number(slider.value)), onblur: () => onpick(null) });
  slider.style.setProperty("--parts", names.length);

  const pick = (part) => {
    const all = about(part);
    when.textContent = part === null ? whole : names[part];
    numbers.replaceChildren(...all.map(([text, tone, number]) => h("li", { data: { tone } }, text, " ", h("b", {}, number))));
    mark.setAttribute("x", part ?? 0);
    mark.setAttribute("visibility", part === null ? "hidden" : "visible");
    if (part !== null) slider.value = part;
    slider.setAttribute("aria-valuetext", `${names[slider.value]}: ${about(Number(slider.value)).map(([text, , number]) => `${text} ${number}`).join(", ")}`);
  };
  pick(null);
  const element = h("section", { class: "panel chart", "aria-label": title },
    h("div", { class: "head" }, h("h2", {}, title), when), numbers,
    h("div", { class: "plot" },
      h("div", { class: "scale", "aria-hidden": "true" }, h("span", {}, top ?? "100%"), h("span", {}, top ? "0" : "0%")),
      h("div", { class: "drawing" }, svg("svg", { viewBox: `0 0 ${names.length} 100`, preserveAspectRatio: "none" }, mark,
        [0, 50, 100].map((y) => svg("path", { class: "rule", d: `M0 ${y}H${names.length}` })),
        layers ? columns(layers, sums, top) : line(rate)), slider),
      h("div", { class: "axis", "aria-hidden": "true" }, [0, names.length >> 1, names.length - 1].map((part) => h("span", {}, names[part])))));
  return { element, pick };
}
