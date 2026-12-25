/** The supervisor's page: calls as they happen, how the operation is doing, and what the assistant may do. */

import { api } from "./api.js";
import { Captions, readable } from "./captions.js";
import { $, ask, attempt, button, clock, h, icon, open, pageLinks, show, toast, words } from "./dom.js";
import { ago, dollars, newest, requests, soon, stayConnected } from "./staff.js";
import { Steps } from "./steps.js";

let setup;
let page;              // the connection to the call center
let captions;
let steps;
let live = { calls: [], associates: 0 };
let numbers = null;    // for one period
let calls = [];        // the newest calls in that period
let period = null;     // which one that is. It's the chosen one, unless that's still on its way.
let settings = null;
let stale = false;     // something happened since the numbers were loaded
let opened = null;     // the call in the dialog: {id, reading, over, detail}
const settingShown = [];  // functions that put the current settings on the screen. With `true`, also over what somebody is typing.

const average = (part, whole) => (whole ? `${Math.round((100 * part) / whole)}%` : "–");
const counted = (number, thing) => `${number} ${thing}${number === 1 ? "" : "s"}`;
const seconds = (milliseconds) => `${(milliseconds / 1000).toFixed(1)} s`;
const moment = (iso) => new Date(iso).toLocaleString("en-US", { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" });
const lasted = (call) => (new Date(call.ended_at ?? Date.now()) - new Date(call.started_at)) / 1000;
const actionLabel = (id) => setup.actions[id]?.label ?? words(id);

// ---- loading ---------------------------------------------------------------------------------------------------------

const newestLive = newest(), newestNumbers = newest(), newestCall = newest();

async function loadLive() {
  const fresh = await newestLive(api("GET", "/supervisor/live"));
  if (!fresh) return;
  live = fresh;
  renderLive();
}

async function loadNumbers() {
  const hours = $("#hours").value;
  stale = false;
  markOld();
  const both = Promise.all([api("GET", `/supervisor/overview?hours=${hours}`), api("GET", `/supervisor/calls?hours=${hours}`)]);
  const fresh = await newestNumbers(both).catch((error) => {
    stale = true;  // the next poll tries again
    throw error;
  });
  if (!fresh || hours !== $("#hours").value) return;  // another period was chosen meanwhile
  [[numbers, calls], period] = [fresh, hours];
  markOld();
  accept(numbers.settings);
  renderNumbers();
  renderLog();
  renderCalls();
  renderLive();
}

/** Numbers of another period must not look like the answer. */
function markOld() {
  ["#tiles", "#reasons", "#calls", "#older"].forEach((part) => $(part).setAttribute("aria-busy", period !== $("#hours").value));
}

async function loadCall() {
  const { id } = opened;
  const detail = await newestCall(api("GET", `/supervisor/calls/${id}`));
  if (!detail || opened?.id !== id) return;
  opened.detail = detail;
  renderCall();
  if (detail.call.status === "ended") noteEnd();
}

const numbersSoon = soon(loadNumbers), callSoon = soon(() => opened && loadCall());

/** Polls while someone is looking. The socket already says when the call center can't be reached. */
const every = (milliseconds, work) => setInterval(() => document.hidden || work()?.catch(() => {}), milliseconds);

// ---- on the line now -------------------------------------------------------------------------------------------------

const onThePhone = () => calls.filter((call) => call.status === "active" && call.channel === "phone");

function stage({ stage: where, associate }) {
  return { connecting: ["Connecting", ""], assistant: [`With ${setup.assistant}`, "vio"], waiting: ["Waiting for an associate", "warn"],
    associate: [`With ${associate ?? "an associate"}`, "ok"] }[where] ?? [words(where), ""];
}

function renderLive() {
  const phone = onThePhone(), account = (id) => calls.find((call) => call.id === id)?.account ?? "Not verified yet";
  const started = (call) => new Date(Date.now() - call.seconds * 1000).toISOString();
  const shown = live.calls.map(({ id, stage: where, associate }) => [id, where, associate, account(id)]);
  show($("#live"), [shown, phone.map((call) => call.id)], () => {
    if (!shown.length && !phone.length) {
      return h("li", { class: "empty" }, "Nobody is on the line. ", setup.demo && h("a", { href: "/", target: "voice/" }, "Call the assistant"));
    }
    return [...live.calls.map((call) => {
      const [where, tone] = stage(call);
      return h("li", { class: "item" }, h("div", { class: "top" }, h("b", {}, account(call.id)), h("span", { class: `tag ${tone}` }, where), ago(started(call))),
        h("div", { class: "row" }, h("span", { class: "mute grow", data: { turns: call.id } }),
          button("Read along", () => openCall(call.id, true), { look: "small", shape: "eye", data: { key: `read ${call.id}` } }),
          call.stage !== "associate" && button("Take over", (event) => takeOver(call.id, event.currentTarget),
            { look: "small", shape: "phone", data: { key: `take ${call.id}` } })));
    }), ...phone.map((call) => h("li", { class: "item" },
      h("div", { class: "top" }, h("b", {}, call.account ?? "Not verified yet"), h("span", { class: "tag" }, "By phone"), ago(call.started_at)),
      h("div", { class: "row" }, h("span", { class: "mute grow" }, "Phone calls connect straight to Foundry."),
        button("Details", () => openCall(call.id), { look: "small", data: { key: call.id } }))))];
  });
  live.calls.forEach(({ id, turns }) => { $(`[data-turns="${id}"]`).textContent = counted(turns, "turn"); });
  const text = `${live.calls.length} of ${setup.max_live_calls} browser lines in use, `
    + `${live.associates || "no"} ${live.associates === 1 ? "associate" : "associates"} at the desk`;
  if ($("#lines").textContent !== text) $("#lines").textContent = text;
}

/** The associate desk is where people talk to callers, so that's where the call goes. */
function takeOver(id, trigger) {
  return attempt(async () => {
    const ticket = await api("POST", `/supervisor/calls/${id}/take-over`);
    location.assign(`/desk?ticket=${ticket.id}`);
  }, trigger);
}

// ---- how it's going --------------------------------------------------------------------------------------------------

function tiles({ calls: all, verification, actions, handoffs, voice }) {
  const { assistant } = setup, { phone = 0 } = all.by_channel, sound = voice.first_audio_ms;
  const changes = actions.by_assistant + actions.by_people;
  return [
    ["Calls", all.total, [phone && `${phone} by phone`, all.average_seconds !== null && `${clock(all.average_seconds)} on average`]],
    [`Resolved by ${assistant} alone`, average(all.resolved_alone, all.ended),
      [all.ended && `${all.resolved_alone} of ${all.ended} finished calls, as ${assistant} sees it`]],
    ["Handed to people", average(all.handed_off, all.ended),
      [all.ended && `${all.handed_off} of ${all.ended} finished calls`, handoffs.open && `${handoffs.open} still open`]],
    ["Wait for an associate", handoffs.typical_wait_seconds === null ? "–" : clock(handoffs.typical_wait_seconds),
      [handoffs.typical_wait_seconds !== null && "Median, until someone took the call"]],
    ["Verified", average(verification.verified, verification.asked),
      [verification.asked && `${verification.verified} of ${verification.asked} callers who were asked`]],
    ["Changes made", changes, [changes && `${actions.by_assistant} by ${assistant}, ${actions.by_people} by people`]],
    ["Time to answer", sound ? seconds(sound.p50) : "–", [sound ? `95% within ${seconds(sound.p95)}` : "Measured on calls with sound"]],
    ["Interrupted", average(voice.interruptions, voice.turns), [voice.turns && `${counted(voice.interruptions, "time")} in ${counted(voice.turns, "turn")}`]],
  ];
}

function bar([label, count], most) {
  const fill = h("i");
  fill.style.width = `${(100 * count) / most}%`;
  return h("li", {}, h("span", {}, label), h("b", {}, count), h("span", { class: "bar", "aria-hidden": "true" }, fill));
}

function renderNumbers() {
  show($("#tiles"), [numbers.calls, numbers.verification, numbers.actions, numbers.handoffs, numbers.voice], () => tiles(numbers).map(([label, value, notes]) =>
    h("div", {}, h("dt", {}, label), h("dd", {}, value), h("dd", { class: "mute small" }, notes.filter(Boolean).join(", ")))));
  const reasons = Object.entries(numbers.handoffs.by_reason).sort(([, a], [, b]) => b - a);
  show($("#reasons"), reasons, () => reasons.length > 0 && [h("h3", {}, "Why callers needed a person"),
    h("ul", { class: "bars" }, reasons.map((reason) => bar(reason, reasons[0][1])))]);
}

// ---- calls -----------------------------------------------------------------------------------------------------------

/** How a call went, in a few words, with a tone. */
function result({ status, handoff, outcome }) {
  if (handoff && handoff.status !== "resolved") return [{ waiting: "Waiting for an associate", active: `With ${handoff.claimed_by?.name}`,
    callback: "To be called back" }[handoff.status], "warn"];
  if (handoff) return [`${setup.resolutions[handoff.resolution]}${handoff.claimed_by ? `, ${handoff.claimed_by.name}` : ""}`,
    ["completed", "called_back"].includes(handoff.resolution) ? "ok" : ""];
  if (status === "active") return [`With ${setup.assistant}`, "vio"];
  return { resolved: [`Resolved by ${setup.assistant}`, "ok"], partly_resolved: ["Partly resolved", "warn"], not_resolved: ["Not resolved", "bad"] }[outcome]
    ?? ["Not wrapped up", ""];
}

const changed = ({ proposals }) => Object.values(proposals).filter((proposal) => proposal.status === "executed").map((proposal) => actionLabel(proposal.action));
const settled = ({ status, handoff, outcome }) => status === "active" || (handoff ? ["completed", "called_back", "not_needed"].includes(handoff.resolution)
  : outcome === "resolved");
const ONLY = { all: () => true, people: (call) => call.handoff, open: (call) => !settled(call), changes: (call) => changed(call).length };

function renderCalls() {
  const shown = calls.filter(ONLY[$("#only").value]);
  show($("#calls"), shown, () => (shown.length ? shown.map((call) => {
    const [text, tone] = result(call);
    return h("li", {}, h("button", { type: "button", class: "call", data: { key: call.id }, onclick: () => openCall(call.id) },
      h("span", { class: "mute" }, moment(call.started_at)), h("b", {}, call.account ?? "Not verified"),
      h("span", { class: `tag ${tone}` }, text),
      h("span", { class: "why" }, [call.handoff && setup.reasons[call.handoff.reason], ...changed(call)].filter(Boolean).join(", ")),
      h("span", { class: "mute" }, call.ended_at && clock(lasted(call)))));
  }) : h("li", { class: "empty" }, calls.length ? "No calls like that in this period." : "No calls in this period.")));
  $("#older").hidden = numbers.calls.total <= calls.length;
  $("#older").textContent = `These are the newest ${calls.length} calls. The numbers above cover all ${numbers.calls.total}.`;
}

// ---- one call --------------------------------------------------------------------------------------------------------

function openCall(id, reading = false) {
  opened = { id, reading: false, over: false, detail: null };
  captions.replace([]);
  $("#call-title").textContent = calls.find((call) => call.id === id)?.account ?? "Call";
  $("#said").hidden = true;
  ["#call-buttons", "#call-facts", "#said", "#asked", "#happened"].forEach((part) => show($(part), id, () => []));
  open($("#call"));
  if (reading) readAlong();
  attempt(async () => {
    await loadCall().catch((error) => {
      $("#call").close();
      throw error;
    });
  });
}

/** The caller was told that this can happen. It goes in the log under the supervisor's name. */
function readAlong() {
  opened.reading = true;
  page.send("watch", { call_id: opened.id });
}

/** We hear it from the call, from its details, or because we can't read along any more. Whichever is first says it. */
function noteEnd(text = "The call has ended.") {
  if (!opened?.reading || opened.over) return;
  opened.over = true;
  captions.note(text);
}

function closeCall() {
  if (opened?.reading) page.send("leave");
  opened = null;
}

function renderCall() {
  const { id, reading, detail: { call, proposals, timeline, transcript } } = opened;
  const watchable = call.status === "active" && call.channel === "browser", { handoff, metrics } = call;
  const [text, tone] = result(call), sound = [...metrics.first_audio_ms ?? []].sort((a, b) => a - b);
  $("#call-title").textContent = call.account ?? "Caller not verified";
  show($("#call-buttons"), [watchable, reading, handoff?.status], () => watchable && [
    !reading && button("Read along", () => { readAlong(); renderCall(); captions.list.focus(); }, { shape: "eye" }),
    handoff?.status !== "active" && button("Take over", (event) => takeOver(id, event.currentTarget), { look: "primary", shape: "phone" })]);
  show($("#call-facts"), [call, transcript.length], () => {
    const facts = {
      Started: moment(call.started_at), "Ended because": call.ended_because && words(call.ended_because),
      Lasted: call.ended_at && clock(lasted(call)), Verified: call.verification.method && words(call.verification.method),
      "Handed over": handoff && setup.reasons[handoff.reason], Note: handoff?.note,
      "Time to answer": sound.length > 0 && `${seconds(sound[Math.ceil(sound.length / 2) - 1])}, typically`,
      Transcript: !watchable && !transcript.length && "Not kept",
      "Conversation ID": call.backend === "foundry" && call.conversation_id,
    };
    return [h("div", { class: "tags" }, h("span", { class: `tag ${tone}` }, text), h("span", { class: "tag" }, call.channel === "phone" ? "Phone" : "Browser"),
      h("span", { class: "tag" }, `Call ${call.id}`)),
      call.summary && h("p", {}, readable(call.summary)),
      call.summary && call.backend === "foundry" && h("p", { class: "mute small" }, `Written by ${setup.assistant}, an AI model.`),
      h("dl", { class: "facts" }, Object.entries(facts).filter(([, value]) => value).map(([label, value]) => [h("dt", {}, label), h("dd", {}, value)]))];
  });
  renderSaid(reading, watchable, transcript);
  show($("#asked"), [proposals, call.status], () => requests(proposals, call, setup.assistant));
  show($("#happened"), timeline, () => {
    steps.replace(timeline, call.started_at);
    return [h("h3", {}, "What happened"), steps.element];
  });
}

function renderSaid(reading, watchable, transcript) {
  $("#said").hidden = !reading && !transcript.length;
  if (reading) {
    show($("#said"), "live", () => [h("h3", {}, "Conversation"), captions.list, captions.spoken]);
    return;
  }
  show($("#said"), transcript, () => {
    captions.replace(transcript.map((line, id) => ({ ...line, id, final: true })));
    return [h("h3", {}, "Conversation"), captions.list];
  });
}

// ---- controls --------------------------------------------------------------------------------------------------------

const MODES = { autonomous: "On its own", assist: "With approval" };
const amount = (value, unit) => (unit === "USD" ? dollars(value) : `${value} ${unit ?? ""}`.trim());

/** Refreshes and changes can cross on the way. The newest settings win. */
function accept(fresh) {
  if ((fresh.updated_at ?? "") < (settings?.updated_at ?? "")) return;
  settings = fresh;
  settingShown.forEach((put) => put());
}

async function change(body) {
  try {
    accept(await api("PATCH", "/supervisor/settings", body));
    toast("Saved. It applies from now on.", "ok");
  } catch (error) {
    toast(error.message, "bad");
    settingShown.forEach((put) => put(true));  // back to what it was
  }
}

function toggle(name, label, hint) {
  const input = h("input", { type: "checkbox", role: "switch", "aria-describedby": `${name}-hint`, onchange: () => change({ [name]: input.checked }) });
  settingShown.push(() => { input.checked = settings[name]; });
  return h("div", { class: "switch" }, h("label", {}, input, h("span", {}, label)), h("p", { class: "mute small", id: `${name}-hint` }, hint));
}

function mode([name, { label, always_assist }]) {
  if (always_assist) return h("p", { class: "setting" }, h("span", {}, label), h("span", { class: "mute" }, "Always with approval"));
  const select = h("select", { onchange: () => change({ modes: { [name]: select.value } }) },
    Object.entries(MODES).map(([value, text]) => h("option", { value }, text)));
  settingShown.push(() => { select.value = settings.modes[name]; });
  return h("label", { class: "setting" }, h("span", {}, label), select);
}

function limit([name, { label, max, unit }]) {
  const save = () => input.value !== "" && change({ limits: { [name]: Number(input.value) } });
  const putBack = () => { if (input.value === "") input.value = settings?.limits[name] ?? ""; };
  const input = h("input", { type: "number", min: 0, max, step: "any", inputMode: "decimal", onchange: save, onblur: putBack });
  settingShown.push((force) => { if (force || input !== document.activeElement) input.value = settings.limits[name]; });
  return h("label", { class: "setting" }, h("span", {}, label, h("small", { class: "mute" }, `Up to ${amount(max, unit)}`)), input);
}

function changesIn({ ai_calls: answers, ai_actions: acts, modes = {}, limits = {} }) {
  const { assistant } = setup, onOff = (on) => (on ? "on" : "off");
  return [
    answers !== undefined && `${assistant} answers calls: ${onOff(answers)}`,
    acts !== undefined && `${assistant} makes changes: ${onOff(acts)}`,
    ...Object.entries(modes).map(([name, value]) => `${actionLabel(name)}: ${MODES[value].toLowerCase()}`),
    ...Object.entries(limits).map(([name, value]) => `${setup.limits[name]?.label ?? words(name)}: ${amount(value, setup.limits[name]?.unit)}`),
  ].filter(Boolean).join(". ");
}

function renderLog() {
  const log = [...numbers.setting_changes].reverse();
  $("#log").hidden = !log.length;
  if (!log.length) return;
  $("#log summary").textContent = `Last changed by ${log[0].actor.split(":")[1]}, ${moment(log[0].at)}`;
  show($("#log ul"), log, () => log.map(({ at, actor, detail }) => h("li", {}, h("span", { class: "mute" }, `${moment(at)}, ${actor.split(":")[1]}`), h("span", {}, changesIn(detail)))));
}

function buildControls() {
  const { assistant, actions, limits } = setup;
  $("#switches").append(
    toggle("ai_calls", `${assistant} answers calls`, "Turned off, new calls go straight to people. Calls that are already going carry on."),
    toggle("ai_actions", `${assistant} makes changes`, "Turned off, people get every request, also on calls that are already going."));
  $("#modes-title").textContent = `How ${assistant} makes them`;
  $("#modes").append(...Object.entries(actions).map(mode));
  $("#limits").append(...Object.entries(limits).map(limit));
  $("#limits").hidden = !Object.keys(limits).length;
  $("#reset").hidden = !setup.demo;
}

function resetSamples() {
  ask({
    title: "Put the sample data back?",
    text: "Records go back to how they were, callbacks are closed and locked accounts are open again. Calls, their logs and the settings stay.",
    submit: "Put it back",
    run: async () => {
      await api("POST", "/supervisor/reset", {});
      toast("The sample data is back.", "ok");
    },
  });
}

// ---- starting --------------------------------------------------------------------------------------------------------

const FROM_CALLS = {
  opened: () => {
    attempt(() => Promise.all([loadNumbers(), loadLive()]));
    if (opened) callSoon();
    if (opened?.reading && !opened.over) readAlong();
  },
  watching: ({ captions: lines }) => captions.replace(lines),
  caption: (line) => opened?.reading && captions.show(line),
  notice: ({ text }) => {
    if (!opened?.reading) return toast(text, "bad");
    noteEnd(text);  // the call ended before we could read along, or while we weren't connected
    callSoon();
  },
  event: ({ event }) => {
    stale = true;
    if (["settings", "refresh", "handoff", "ended"].includes(event.type) || event.event === "verified") numbersSoon();
    if (event.type === "handoff" || event.type === "ended") loadLive().catch(() => {});
    if (opened && (event.type === "refresh" || event.call_id === opened.id)) callSoon();
    if (event.type === "ended" && event.call_id === opened?.id) noteEnd();
  },
};

async function start() {
  try {
    setup = await api("GET", "/supervisor");
  } catch (error) {
    $("#floor").replaceChildren(h("div", { class: "empty" }, h("p", {}, error.message), button("Try again", () => location.reload(), { look: "primary" })));
    return;
  }
  const { user, company, assistant } = setup;
  $("#who").textContent = `${user.name}, ${company}`;
  document.title = `Supervisor, ${company}`;
  $("#close").append(icon("close"));
  captions = new Captions({ assistant, caller: "Caller" });
  captions.announce = true;  // nothing on this page makes a sound
  steps = new Steps(setup);
  pageLinks(["/", "/desk", "/supervisor"]);
  buildControls();
  page = stayConnected("/desk?at_desk=false", FROM_CALLS);
  every(2000, loadLive);
  every(5000, () => (stale ? loadNumbers() : null));
}

$("#hours").onchange = () => attempt(loadNumbers);
$("#only").onchange = renderCalls;
$("#reset").onclick = resetSamples;
$("#close").onclick = () => $("#call").close();
$("#call").onclose = closeCall;
$("#call").onclick = (event) => { if (event.target === $("#call")) $("#call").close(); };  // a click beside it
start();
