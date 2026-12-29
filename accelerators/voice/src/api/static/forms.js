/** Forms for what a customer and their records consist of. The fields come from the scenario's models.py, so a new one shows up here by
 * itself. */

import { button, h, words } from "./dom.js";
import { date, dateAndTime, dollars, MONEY } from "./staff.js";

// ---- reading ---------------------------------------------------------------------------------------------------------

const SHOWN = {
  day: date,
  moment: dateAndTime,
  money: dollars,
  choice: words,
  check: (on) => (on ? "Yes" : "No"),
  choices: (all) => all.map(words).join(", ") || "None",
  list: (all) => all.join(", ") || "None",
  pairs: (all) => (Object.keys(all).length ? Object.entries(all).map(([name, text]) => h("div", {}, `${words(name)}: ${text}`)) : "None"),
  rows: (all, { fields }) => (all.length ? all.map((row) => h("div", {}, inOneLine(fields, row))) : "None"),
};
const shown = (field, value) => SHOWN[field.input]?.(value, field) ?? String(value);

/** A checkbox only shows up if it's on, by its name. */
const inOneLine = (fields, row) => fields.filter(({ name }) => row[name] !== undefined && row[name] !== false)
  .map((field) => (field.input === "check" ? field.label.toLowerCase() : shown(field, row[field.name]))).join(", ");

export function written(fields, values) {
  const known = fields.filter(({ name }) => values[name] !== undefined);
  return known.length > 0 && h("dl", { class: "facts" }, known.map((field) => [
    h("dt", {}, field.label.replace(MONEY, "")), h("dd", {}, shown(field, values[field.name]))]));
}

// ---- filling in ------------------------------------------------------------------------------------------------------

/** The elements to fill in, and `read` for what's in them. What was left empty isn't part of that. */
export function fill(fields, values = {}) {
  const parts = fields.map((field) => [field.name, ...part(field, values[field.name] ?? field.start)]);
  return {
    elements: parts.map(([, element]) => element),
    read: () => Object.fromEntries(parts.map(([name, , read]) => [name, read()]).filter(([, value]) => value !== undefined)),
  };
}

const TYPES = { day: "date", moment: "datetime-local", money: "number", whole: "number", number: "number" };
const STEPS = { money: 0.01, whole: 1, number: "any" };
const MANY = { choices: checkboxes, list: lines, pairs, rows };

function part(field, value) {
  if (field.input in MANY) {
    const [element, read] = MANY[field.input](field, value);
    return [element, () => {
      const all = read();
      return Object.keys(all).length || field.needed ? all : undefined;
    }];
  }
  if (field.input === "check") {
    const box = h("input", { type: "checkbox", checked: value });
    return [choice(box, field.label), () => box.checked];
  }
  const control = field.input === "choice" ? select(field, value) : input(field, value);
  return [labelled(field, control), () => (control.value === "" ? undefined : field.input in STEPS ? Number(control.value) : control.value)];
}

function title({ label, needed, input: kind }) {
  const unit = kind === "money" && !label.endsWith(MONEY) ? MONEY : "";
  return `${label}${unit}${needed ? "" : " (optional)"}`;
}
const labelled = (field, control) => h("label", { class: "field" }, h("span", {}, title(field)), control, field.hint && h("small", {}, field.hint));
const together = (field, ...children) => h("fieldset", { class: "field" }, h("legend", {}, title(field)), field.hint && h("small", {}, field.hint), children);
const choice = (box, label) => h("label", { class: "choice" }, box, h("span", {}, label));

function select({ needed, choices }, value) {
  const control = h("select", { required: needed }, h("option", { value: "" }, needed ? "Choose" : "None"),
    choices.map((each) => h("option", { value: each }, words(each))));
  control.value = value ?? "";
  return control;
}

function input({ input: kind, needed, minimum, maximum, maxLength }, value) {
  const props = { required: needed, maxLength, autocomplete: "off" };
  if (kind === "long") return h("textarea", { ...props, value });
  return h("input", { type: TYPES[kind] ?? "text", ...props, min: minimum?.toString(), max: maximum?.toString(), step: STEPS[kind]?.toString(), value: value?.toString() });
}

function checkboxes(field, chosen = []) {
  const boxes = field.choices.map((value) => h("input", { type: "checkbox", value, checked: chosen.includes(value) }));
  return [together(field, h("div", { class: "choices" }, boxes.map((box) => choice(box, words(box.value))))),
    () => boxes.filter(({ checked }) => checked).map(({ value }) => value)];
}

function lines(field, all = []) {
  const control = h("textarea", { required: field.needed, value: all.join("\n") });
  return [labelled({ hint: "One per line.", ...field }, control), () => control.value.split("\n").map((line) => line.trim()).filter(Boolean)];
}

const PAIR = [{ name: "name", label: "Name", needed: true, input: "text", maxLength: 200 }, { name: "text", label: "Details", needed: true, input: "text" }];

function pairs(field, all = {}) {
  const [element, read] = several(field, Object.entries(all).map(([name, text]) => ({ name, text })), PAIR);
  return [element, () => {
    const every = read(), byName = Object.fromEntries(every.map(({ name, text }) => [name.trim(), text]));
    if (Object.keys(byName).length < every.length) throw new Error(`${field.label}: two of them have the same name.`);
    return byName;
  }];
}

function rows(field, all) {
  return several(field, all, field.fields);
}

/** As many as there are, each with its own fields. */
function several(field, all = [], fields) {
  const made = [], list = h("div", { class: "several" });
  const number = () => made.forEach(({ element }, index) => element.setAttribute("aria-label", `${field.label}, no. ${index + 1}`));
  const add = (values) => {
    const { elements, read } = fill(fields, values);
    const entry = { read, element: h("div", { class: "one", role: "group" }, elements, button("Remove", () => {
      made.splice(made.indexOf(entry), 1);
      entry.element.remove();
      number();
      more.focus();
    }, { look: "small" })) };
    made.push(entry);
    list.append(entry.element);
    number();
    return entry.element;
  };
  const more = button("Add", () => add().querySelector("input, select, textarea").focus(), { look: "small", "aria-label": `Add to ${field.label.toLowerCase()}` });
  (all.length || !field.needed ? all : [{}]).forEach(add);
  return [together(field, list, more), () => made.map(({ read }) => read())];
}
