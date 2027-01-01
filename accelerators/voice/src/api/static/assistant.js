/** What the assistant can do, from the first ring to the person who takes over. It shows how the call center is set up right now, and changes
 * nothing. */

import { api } from "./api.js";
import { $, attempt, button, h, language, show, words } from "./dom.js";
import { staffPages } from "./pages.js";
import { address, link } from "./places.js";
import { amount, and, counted, date, introduce, known, MODES } from "./staff.js";

let setup;

const MAY_CALL = { authenticated: "Everyone who can sign in.", public: "Everyone who has the address.", off: "Nobody can call from the web page." };

/** A box says what there is and how it stands: `["On", "ok"]`. */
const box = (title, state, ...children) => h("li", { class: "item" },
  h("div", { class: "top" }, h("b", {}, title), state && h("span", { class: `tag ${state[1]}` }, state[0])), ...children);
const says = (text, look) => h("p", { class: look }, text);
const recently = () => `Last ${setup.days} days`;

function intro({ assistant, days, traffic }) {
  return `This is everything ${assistant} can do, the way it's set up right now. ${traffic.calls
    ? `The numbers are from the last ${days} days, with ${counted(traffic.calls, "call")}.` : `Nobody has called in the last ${days} days.`}`;
}

/** Foundry can answer one number by itself, while Twilio sends us the calls of another one. */
function byPhone({ phone, phone_number: number, phone_line: line }) {
  const answered = phone || line?.last_call;
  const numbers = [...new Set([answered && number, line?.last_call?.number].filter(Boolean))];
  const [state, text] = numbers.length ? ["On", `The ${numbers.length > 1 ? "numbers are" : "number is"} ${and.format(numbers)}.`]
    : phone ? ["On", "The number is in Teams Phone."]
      : line?.last_call ? ["On", "Twilio sends the calls here."]
        : line ? ["No call yet", "The address for Twilio is ready."] : ["Not connected", "Once there's a number, people can call it as well."];
  return box("By phone", [state, state === "On" ? "ok" : ""], says(text));
}

function arriving({ assistant, greeting, languages, settings, web_calls: web, ...lines }) {
  const speaks = says(`Speaks ${and.format(languages.map(language))}.`, "mute");
  return [
    settings.ai_calls ? box(`${assistant} answers`, ["On", "ok"], says(`“${greeting}”`), speaks)
      : box(`${assistant} answers`, ["Off", "bad"], says("New calls go straight to people.")),
    box("In the browser", web === "off" ? ["Off", ""] : ["On", "ok"], says(MAY_CALL[web])),
    byPhone(lines),
  ];
}

function verifying({ account, code, traffic: { asked, verified } }) {
  return [
    box(account.label, null, says(`The caller says it or types it, such as ${account.example}.`)),
    box(`${code.digits}-digit code`, null, says("Entered on the keypad. The AI model never gets to see it."),
      says(`After ${code.tries_in_a_call} wrong ones, a person takes over. After ${code.tries_for_an_account} for the same account, it's locked for `
        + `${code.locked_minutes} minutes.`),
      asked > 0 && known({ [recently()]: `${verified} of ${asked} verified` })),
    box("Without a code", null, says("Answers from your policy, and a person. Nothing that's about an account.")),
  ];
}

const answers = ({ policy }) => policy.map(({ title, version, effective, owner, sections }) => h("li", {}, h("details", { class: "item" },
  h("summary", {}, h("b", {}, title), h("span", { class: "tag" }, counted(sections.length, "section"))),
  says(`Version ${version}, in force since ${date(effective)}. ${owner} looks after it.`, "mute small"),
  sections.map(({ section, title: about, text }) => h("div", { class: "passage" },
    h("div", { class: "tags" }, h("span", { class: "tag vio" }, section), h("b", {}, about)), says(text))))));

const lookups = ({ records }) => Object.entries(records).map(([kind, fields]) => box(words(kind), null, says(fields.join(", "))));

/** Who decides about a change, in the order in which the API checks it. */
function decider(name, { always_assist: always }, { ai_actions: acts, modes }) {
  if (!acts) return ["Paused", "bad"];
  if (always) return ["Always with approval", "warn"];
  return modes[name] === "assist" ? [MODES.assist, "warn"] : [MODES.autonomous, "ok"];
}

const asked = ([name, options]) => words(name).toLowerCase() + (options ? ` (${options.map((option) => words(option).toLowerCase()).join(", ")})` : "");

function changes({ assistant, actions, settings, traffic }) {
  return Object.entries(actions).map(([name, action]) => {
    const { assistant: own = 0, people = 0 } = traffic.done[name] ?? {}, state = decider(name, action, settings);
    return box(action.label, state, says(action.description), known({
      "Asks for": Object.entries(action.asks).map(asked).join(", "),
      "On the phone": action.phone_assist && state[1] === "ok" && MODES.assist,
      [recently()]: traffic.calls > 0 && (own + people ? `${own} by ${assistant}, ${people} by people` : "None"),
    }));
  });
}

const ceilings = ({ limits, settings }) => h("li", { class: "item pairs" }, Object.entries(limits).map(([name, { label, unit }]) =>
  h("div", {}, h("span", {}, label), h("b", {}, amount(settings.limits[name], unit)))));

function takingOver({ queues, default_queue: usual, reasons, traffic, rings }) {
  const why = (queue) => Object.entries(reasons).filter(([, reason]) => reason.queue === queue);
  const list = (all) => all.length > 0 && h("ul", { class: "pairs" }, all.map(([name, { label }]) =>
    h("li", {}, h("span", {}, label), traffic.calls > 0 && h("b", {}, traffic.reasons[name] ?? 0))));
  return [
    ...Object.entries(queues).map(([name, { label, minutes }]) => box(label, [`Within ${minutes} min`, ""],
      name === usual && says("Also gets what fits nowhere else.", "mute"), rings[name]?.length > 0 && says(`Phones that ring: ${and.format(rings[name])}.`),
      list(why(name)))),
    box("Other reasons", null, says(`They go where the caller's request belongs, or else to ${queues[usual].label}.`, "mute"), list(why(null))),
  ];
}

function render() {
  const part = (id, build, ...keys) => show($(id), keys.map((key) => setup[key]), () => build(setup));  // what's open stays open
  part("#intro", intro, "traffic");
  part("#arriving", arriving, "settings", "phone_line");
  part("#verifying", verifying, "traffic");
  part("#answers", answers, "policy");
  part("#lookups", lookups, "records");
  part("#changes", changes, "settings", "traffic");
  part("#ceilings", ceilings, "settings");
  part("#taking-over", takingOver, "traffic", "rings");
}

async function load() {
  setup = await api("GET", "/assistant");
  render();
}

async function start() {
  try {
    await load();
  } catch (error) {
    $("#map").replaceChildren(h("div", { class: "empty" }, h("p", {}, error.message),
      button("Try again", () => location.reload(), { look: "primary" })));
    return;
  }
  const { user, company, assistant, limits } = setup, title = `What ${assistant} can do`;
  introduce(setup);
  $("h1").textContent = title;
  document.title = `${title}, ${company}`;
  $("#doing").textContent = `What ${assistant} does`;
  if (!Object.keys(limits).length) for (const part of ["h3:has(+ #above)", "#above", "#ceilings"]) $(part).hidden = true;
  const { allowed } = staffPages(user.roles).find(({ path }) => path === "/supervisor");
  $("#by-supervisors").append(`Supervisors turn ${assistant} off, say which changes need approval, and set the limits. `,
    allowed ? link(address("/supervisor"), {}, "Open the supervisor page") : "");
  $("#stages").hidden = $("#changing").hidden = false;
  document.addEventListener("visibilitychange", () => document.hidden || attempt(load));  // a supervisor may have changed something meanwhile
}

start();
