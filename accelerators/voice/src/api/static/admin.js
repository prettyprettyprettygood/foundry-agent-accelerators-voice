/** The admin page: every call, what came of it and how the caller took it. The numbers are counted by `report.py`. */

import { api } from "./api.js";
import { Captions, readable } from "./captions.js";
import { chart } from "./charts.js";
import { $, ask, attempt, button, clock, h, icon, open, show, toast, words } from "./dom.js";
import { address, link } from "./places.js";
import { and, bars, counted, day, dollars, introduce, known, moment, newest, percent, requests, seconds, tiles, time } from "./staff.js";
import { Steps } from "./steps.js";

const EVERY = 120_000;  // the page counts again by itself

let setup;
let captions;
let steps;
let numbers = null;
let shown = null;      // what was chosen for the numbers on the page
let list = { total: 0, page: 0, first: 1, calls: [] };
let wanted = 0;        // the page of the list that was asked for last. It can still be on its way.
let opened = null;     // the call in the dialog: {call, story, record}. Each of the two is {problem} if it can't be shown.
let charts = [];
let place = null;      // the day or hour that was picked last in a chart

const when = (iso) => moment(iso, setup.time_zone);
const result = (name) => ({ assistant: [`Resolved by ${setup.assistant}`, "ok"], people: ["Resolved by people", "acc"],
  unresolved: ["Not resolved", "bad"], left: ["Caller left", "warn"], open: ["Still open", ""] }[name]);
const MOODS = { positive: ["Positive", "ok"], neutral: ["Neutral", ""], negative: ["Negative", "bad"] };
const CHANNELS = { phone: "Phone", browser: "Browser" };
const tag = ([text, tone]) => h("span", { class: `tag ${tone}` }, text);

// ---- loading ---------------------------------------------------------------------------------------------------------

const newestNumbers = newest(), newestList = newest();
const chosen = () => ({ days: Number($("#days").value), samples: $("#samples").checked });
const same = (asked) => JSON.stringify(asked) === JSON.stringify(chosen());
const outdated = () => shown !== null && !same(shown);  // the numbers on the page are for another choice

async function load(fresh = false) {
  const asked = chosen();
  if (outdated()) $("#report").setAttribute("aria-busy", "true");
  try {
    const answer = await newestNumbers(api("GET", `/admin/report?${new URLSearchParams({ ...asked, fresh })}`));
    if (!answer || !same(asked)) return;
    numbers = answer;
    await loadCalls(wanted);
    if (!same(asked)) return;
    render();
    shown = asked;
  } catch (error) {
    if (same(asked) && outdated()) {  // the page keeps the numbers that it has, so the choice goes back to them
      $("#days").value = shown.days;
      $("#samples").checked = shown.samples;
      wanted = list.page;
    }
    throw error;
  } finally {
    if (!outdated()) $("#report").removeAttribute("aria-busy");
  }
}

/** The list goes with the numbers above it, so it comes from the same count. */
async function loadCalls(page = 0) {
  wanted = page;
  const asked = chosen(), filters = Object.fromEntries(new FormData($("#filters")));
  const answer = await newestList(api("POST", "/admin/calls", { ...asked, ...filters, page }));
  if (!answer || !same(asked)) return;
  list = answer;
  renderCalls();
}

// ---- the numbers -----------------------------------------------------------------------------------------------------

const period = (days) => (days === 1 ? "Last 24 hours" : `Last ${days} days`);
const total = (moods) => moods.positive + moods.neutral + moods.negative;
const NEED = { calls: ["costs", "errors"], scores: ["scores"], steps: ["step times"] };  // what comes from each part of the traces

function notes({ calls, traces, samples, most, sentiment, completed }) {
  const { assistant } = setup;
  return [
    traces.problem && ["warn", `${traces.problem} For now, the ${and.format(traces.missing.flatMap((part) => NEED[part]))} of real calls are missing.`],
    !traces.on && !samples && ["", "This app isn't connected to Application Insights, so there are no costs, errors and sentiment here. "
      + "A deployment with azd connects it."],
    samples > 0 && ["", `${samples === calls.total ? "All" : samples.toLocaleString("en-US")} of these calls are made up, to show what this page can do. `
      + `They say nothing about how good ${assistant} is.`],
    traces.found > 0 && !traces.missing.includes("scores") && !total(sentiment) && !completed.of
      && ["", "No call has a score yet, so there's no sentiment. With the option SCORE_CALLS, Foundry scores new calls every hour, "
        + "if the caller spoke. It doesn't score typed ones."],
    traces.unclear > 0 && ["", `Several calls began at the same moment, so it isn't clear which of them ${counted(traces.unclear, "trace")} `
      + `${traces.unclear === 1 ? "belongs" : "belong"} to. These calls are in the list, but without costs, errors and scores.`],
    most && ["warn", `There were more than ${most.toLocaleString("en-US")} calls. The numbers are about the newest ones.`],
  ].filter(Boolean);
}

function figures({ calls, resolution, alone, completed, sentiment, agreed, first_audio_ms: sound, cost, failed, traces, samples }) {
  const { assistant } = setup, { phone = 0 } = calls.by_channel, scored = total(sentiment);
  const without = (part) => !samples && (traces.on ? traces.missing.includes(part) && "Couldn't be read" : "Needs Foundry's traces");
  const unscored = without("scores") || "No call has a score yet";
  const people = ({ yes, of }) => of > 0 && `people checked ${of} and agreed on ${yes}`;
  return [
    ["Calls", calls.total.toLocaleString("en-US"), [phone && `${phone} by phone`, calls.average_seconds !== null && `${clock(calls.average_seconds)} on average`,
      calls.live && `${calls.live} right now`]],
    ["Resolution rate", percent(resolution.yes, resolution.of), [resolution.of && `${resolution.yes} of ${resolution.of} finished calls`]],
    [`Resolved by ${assistant} alone`, percent(alone.yes, alone.of), [alone.of && `${alone.yes} calls that needed no person`]],
    ["Task completed", percent(completed.yes, completed.of), [completed.of ? `${completed.yes} of ${completed.of} scored calls` : unscored,
      people(agreed.completed)]],
    ["Positive sentiment", percent(sentiment.positive, scored), [scored ? `${sentiment.negative} of ${scored} scored calls were negative` : unscored,
      people(agreed.sentiment)]],
    ["Reply time", sound ? seconds(sound.p50) : "–", [sound ? `95% within ${seconds(sound.p95)}` : "Measured on calls with sound"]],
    ["Cost of a call", cost.of ? dollars(cost.total / cost.of) : "–", [cost.of ? `${dollars(cost.total)} for ${counted(cost.of, "call")}`
      : without("calls") || "No call has a cost yet"]],
    ["Calls with errors", without("calls") ? "–" : failed, [without("calls") || calls.total > 0 && `${percent(failed, calls.total)} of all calls`]],
  ];
}

/** A day, or an hour with its weekday, because 24 hours end at the hour at which they began. Both are in the company's time. */
function partName(at) {
  const [moment, parts] = at.includes("T") ? [`${at}Z`, { weekday: "short", hour: "numeric" }] : [at, { month: "short", day: "numeric" }];
  return new Date(moment).toLocaleString("en-US", { ...parts, timeZone: "UTC" });
}

function drawCharts({ trend, days, results, resolution, sentiment }) {
  const names = trend.map(({ at }) => partName(at)), whole = period(days);
  const layers = (kinds, from) => Object.entries(kinds).map(([name, [, tone]]) => ({ tone, values: trend.map((part) => part[from][name]) }));
  const spoken = (kinds, found) => Object.entries(kinds).map(([name, [text, tone]]) => [text, tone, found[name]]);
  const all = Object.fromEntries(Object.keys(results).map((name) => [name, result(name)]));
  const start = trend.findIndex(({ at }) => at === place);
  const onpick = (part) => {
    charts.forEach((each) => each.pick(part));  // the same day in all of them
    if (part !== null) place = trend[part].at;
  };
  charts = [
    chart({ title: "Calls", whole, names, start, layers: layers(all, "results"), onpick,
      about: (part) => spoken(all, part === null ? results : trend[part].results) }),
    chart({ title: "Resolution rate", whole, names, start, rate: trend.map(({ resolution: { yes, of } }) => (of ? yes / of : null)), onpick,
      about: (part) => {
        const { yes, of } = part === null ? resolution : trend[part].resolution;
        return [[of ? `${yes} of ${of} finished calls` : "No finished calls", "acc", percent(yes, of)]];
      } }),
    chart({ title: "Sentiment", whole, names, start, layers: layers(MOODS, "sentiment"), shares: true, onpick,
      about: (part) => spoken(MOODS, part === null ? sentiment : trend[part].sentiment) }),
  ];
  return charts.map(({ element }) => element);
}

/** A tool's name can go on in the next line after an underscore. */
const tool = (name) => h("code", {}, name.split(/(?<=_)/).map((part) => [part, h("wbr")]));
const STEPS = { model: "Model, first words", voice: "Voice, first sound", transcript: "Transcript" };
const spent = (milliseconds) => (milliseconds === null ? "–" : milliseconds < 1000 ? `${Math.round(milliseconds)} ms` : seconds(milliseconds));

function stepTable({ steps: all }) {
  return h("table", {}, h("thead", {}, h("tr", {}, ["Step", "Runs", "Failed", "Typical", "95% within"].map((name, column) =>
    h("th", { scope: "col", class: column && "number" }, name)))),
  h("tbody", {}, all.map(({ kind, name, runs, failed, typical_ms: typical, slow_ms: slow }) => h("tr", {},
    h("th", { scope: "row" }, STEPS[kind] ?? tool(name)), h("td", { class: "number" }, runs.toLocaleString("en-US")),
    h("td", { class: `number ${failed ? "error" : "mute"}` }, failed), h("td", { class: "number" }, spent(typical)), h("td", { class: "number" }, spent(slow))))));
}

/** What a new version of the agent changed. Each has the figures from the top of the page, for its own calls. */
const COMPARED = {
  "First call": ({ since }) => day(since, setup.time_zone),
  Calls: ({ calls }) => calls.total.toLocaleString("en-US"),
  "Resolution rate": ({ resolution: { yes, of } }) => percent(yes, of),
  "Task completed": ({ completed: { yes, of } }) => percent(yes, of),
  "Positive sentiment": ({ sentiment }) => percent(sentiment.positive, total(sentiment)),
  "Reply time": ({ first_audio_ms: sound }) => (sound ? seconds(sound.p50) : "–"),
  "95% within": ({ first_audio_ms: sound }) => (sound ? seconds(sound.p95) : "–"),
  "Cost of a call": ({ cost }) => (cost.of ? dollars(cost.total / cost.of) : "–"),
  "Calls with errors": ({ failed, calls }) => percent(failed, calls.total),
};

function versionTable({ versions }) {
  return h("table", {}, h("thead", {}, h("tr", {}, h("th", { scope: "col" }, "Version"),
    versions.map(({ version }) => h("th", { scope: "col", class: "number" }, version)))),
  h("tbody", {}, Object.entries(COMPARED).map(([label, figure]) => h("tr", {}, h("th", { scope: "row" }, label),
    versions.map((version) => h("td", { class: "number" }, figure(version)))))));
}

/** Rounded to the worse side, so that nothing looks good enough that wasn't. */
const share = (part) => `${Math.floor(part * 100 + 1e-9)}%`;
const wait = (milliseconds) => seconds(Math.ceil(milliseconds / 100) * 100);
const MEASURED = {
  task_success: ["Right result", share, "at least"],
  unauthorized_changes: ["Changes without a yes", String, "at most"],
  handoff_accuracy: ["Right queue", share, "at least"],
  grounding: ["True answers", share, "at least"],
  privacy: ["Kept private", share, "at least"],
  reply_time_p50_ms: ["Reply time", wait, "at most"],
  reply_time_p95_ms: ["95% within", wait, "at most"],
};

/** How the assistant did with callers who follow a script, each time somebody played them. */
function runTable(runs) {
  const row = (label, cell, look = "") => h("tr", {}, h("th", { scope: "row" }, label), runs.map((run) => h("td", { class: look }, cell(run))));
  const measured = [...new Set(runs.flatMap(({ metrics }) => Object.keys(metrics)))];
  const played = ({ at }) => h("th", { scope: "col" }, day(at, setup.time_zone), h("br"), time(at, setup.time_zone));
  return h("table", {}, h("thead", {}, h("tr", {}, h("th", { scope: "col" }, "Played"), runs.map(played))),
    h("tbody", {},
      row("Result", ({ missed }) => tag(Object.keys(missed).length ? ["Failed", "bad"] : ["Passed", "ok"])),
      row("Calls that went well", ({ passed, calls }) => `${passed} of ${calls}`, "number"),
      row("Which calls", ({ tier, full }) => (tier ? words(tier) : full ? "All" : "Without a customer")),
      measured.map((name) => {
        const [label, spell, limit] = MEASURED[name] ?? [words(name), String, "threshold"];
        return row(label, ({ metrics: { [name]: value = null }, missed: { [name]: threshold } }) => [
          h("span", { class: threshold !== undefined && "error" }, value === null ? "–" : spell(value)),
          threshold !== undefined && h("span", { class: "mute small" }, `${limit} ${spell(threshold)}`)], "number");
      }),
      row("Played by", ({ by }) => by)));
}

/** The newest version of the agent, if it took its first call after the test calls were played for the last time. */
function untested({ runs: [run], versions: [version, before], versions_are_samples: sample }) {
  return run && before && !sample && new Date(version.since) > new Date(run.at) ? version.version : null;
}

function testCalls(runs, version) {
  if (!runs.length) return h("p", { class: "empty" }, "Nobody has played the test calls here yet. ", h("code", {}, "python evals/run_evals.py --live"), " does it.");
  const [{ failed }] = runs;
  return [version !== null && h("p", { class: "notice warn" }, `Version ${version} of the agent took its first call after the newest run. Nobody has tested it yet.`),
    runTable(runs), failed.length > 0 && h("p", { class: "small" }, "Went wrong in the newest run: ", failed.map((id, i) => [i > 0 && ", ", h("code", {}, id)]))];
}

function render() {
  $("#counted").textContent = `Counted at ${time(numbers.made_at, setup.time_zone)}`;
  show($("#notes"), notes(numbers), () => notes(numbers).map(([tone, text]) => h("p", { class: `notice ${tone}` }, text)));
  show($("#tiles"), [figures(numbers)], () => tiles(figures(numbers)));
  show($("#trends"), [numbers.trend, numbers.days], () => drawCharts(numbers));
  show($("#reasons"), numbers.reasons, () => [h("h2", {}, "Why callers needed a person"),
    numbers.reasons.length ? bars(numbers.reasons) : h("p", { class: "empty" }, "Nobody asked for a person.")]);
  show($("#versions"), [numbers.versions, numbers.versions_are_samples], () => numbers.versions.length > 1 && [
    h("div", { class: "head" }, h("h2", {}, "The last versions of the agent"), numbers.versions_are_samples && tag(["Sample", ""])),
    versionTable(numbers), h("p", { class: "mute small" }, "With only a few calls, a difference can be chance.")]);
  const version = untested(numbers), unread = numbers.traces.missing.includes("steps");
  show($("#runs"), [numbers.runs, version], () => [h("h2", {}, "Test calls"), testCalls(numbers.runs, version)]);
  show($("#steps"), [numbers.steps, numbers.steps_are_samples, unread], () => [
    h("div", { class: "head" }, h("h2", {}, "How long each step takes"), numbers.steps_are_samples && tag(["Sample", ""])),
    numbers.steps.length ? stepTable(numbers)
      : h("p", { class: "empty" }, unread ? "These times couldn't be read." : "This comes from Foundry's traces, and there are none yet.")]);
}

// ---- every call ------------------------------------------------------------------------------------------------------

const outcome = (call) => (call.live ? ["On the line now", "vio"] : result(call.result));
const caller = (call) => call.account || (call.id ? "Not verified" : "No record");
const task = (call) => (call.completed === null ? "" : call.completed ? "Completed" : "Not completed");

function row(call) {
  const why = call.reason && setup.reasons[call.reason], checked = (name) => name in call.checked && h("span", { class: "mute small" }, "checked");
  return h("tr", { onclick: () => openCall(call) },
    h("td", {}, h("button", { type: "button", class: "link", data: { key: call.trace || call.id } }, when(call.started_at))),
    h("td", {}, call.account ? h("b", {}, call.account) : h("span", { class: "mute" }, caller(call))),
    h("td", {}, h("div", { class: "tags" }, tag(outcome(call)), call.failed && tag(["Error", "bad"]), call.sample && tag(["Sample", ""])),
      why && h("span", { class: "mute small" }, why)),
    h("td", {}, call.mood && tag(MOODS[call.mood]), checked("sentiment")), h("td", { class: "extra" }, task(call), checked("completed")),
    h("td", { class: "extra" }, CHANNELS[call.channel]),
    h("td", { class: "number extra" }, call.live ? "" : clock(call.seconds)),
    h("td", { class: "number extra" }, call.first_audio_ms === null ? "" : seconds(call.first_audio_ms)),
    h("td", { class: "number extra" }, call.live || call.cost === null ? "" : dollars(call.cost)));
}

function renderCalls() {
  const { total: all, page, first, calls } = list, last = first + calls.length - 1;
  show($("#rows"), calls, () => (calls.length ? calls.map(row)
    : h("tr", {}, h("td", { class: "empty", colSpan: 9 }, numbers?.calls.total ? "No calls like that in this period." : "No calls in this period."))));
  $("#shown").textContent = all > calls.length ? `${first} to ${last} of ${all.toLocaleString("en-US")}` : counted(all, "call");
  $("#pages").hidden = all <= calls.length;
  $("#back").disabled = page === 0;
  $("#more").disabled = last >= all;
}

/** Another page begins at its top, and so does whoever uses the keyboard. */
const turnPage = (by) => attempt(async () => {
  await loadCalls(list.page + by);
  $("#every").scrollIntoView();
  $("#every").focus({ preventScroll: true });
});

// ---- one call --------------------------------------------------------------------------------------------------------

/** The trace and the record come from two places. Each shows up as soon as it's there, and one can do without the other. */
function openCall(call) {
  const mine = opened = { call, story: null, record: null };
  const get = async (part, path) => {
    mine[part] = await api("GET", path).catch(({ message }) => ({ problem: message }));
    if (mine === opened) renderCall();
  };
  renderCall();
  open($("#call"));
  $("#turns").scrollTop = $("#done").scrollTop = 0;
  if (call.trace) get("story", `/admin/traces/${call.trace}`);
  if (call.id && !call.sample && setup.user.supervisor) get("record", `/supervisor/calls/${call.id}`);
}

function renderCall() {
  const { call, story, record } = opened, trace = story?.trace, details = record?.call, over = details?.status === "ended";
  $("#call-title").textContent = call.account || (call.id ? "Caller not verified" : "A call without a record");
  show($("#call-buttons"), story?.link, () => story?.link && h("a", { class: "btn", href: story.link, target: "_blank", rel: "noreferrer" }, "Open in Azure"));
  show($("#call-facts"), [call, trace, details], () => [
    h("div", { class: "tags" }, tag(outcome(call)), call.mood && tag([`${MOODS[call.mood][0]} sentiment`, MOODS[call.mood][1]]),
      call.channel && tag([CHANNELS[call.channel], ""]), call.id && tag([`Call ${call.id}`, ""]), call.failed && tag(["Error", "bad"]), call.sample && tag(["Sample", ""])),
    details?.summary && h("p", {}, readable(details.summary)),
    known({
      Started: when(call.started_at), Lasted: !call.live && clock(call.seconds), "Handed over": call.reason && setup.reasons[call.reason],
      Note: details?.handoff?.note, "Reply time": call.first_audio_ms !== null && `${seconds(call.first_audio_ms)} on a typical turn`,
      Interrupted: call.interruptions > 0 && `${counted(call.interruptions, "time")} in ${counted(call.turns, "turn")}`,
      "Failed answers": call.failed_answers,
      Cost: call.cost !== null && `${dollars(call.cost)}${call.live ? " so far" : ""}`, Tokens: trace?.tokens?.toLocaleString("en-US"),
      "Agent version": trace?.version, "Connection ended": trace?.ended && words(trace.ended), Error: trace?.error,
      "Conversation ID": call.conversation, "Trace ID": call.trace,
    })]);
  show($("#turns"), [call, story, record?.transcript], () => [
    record?.transcript?.length > 0 && [h("h3", {}, "Conversation"), transcript(record.transcript)], h("h3", {}, "Turn by turn"), turns(call, story)]);
  show($("#judged"), [call, story?.scores, story?.problem, details?.check, over], () => (story || !call.trace && over) && [
    h("div", { class: "head" }, h("h3", {}, "Scores"), over && button(details.check ? "Change" : story?.scores?.length ? "Check the scores" : "Score this call",
      check, { look: "small", data: { key: "check" } })),
    ...scores(call, story, details?.check)]);
  show($("#asked"), [call, record?.proposals], () => record?.proposals && requests(record.proposals, details, setup.assistant));
  show($("#happened"), [call, record?.timeline, record?.problem, over], () => {
    if (record?.problem) return h("p", { class: "error" }, record.problem);
    if (call.sample) return h("p", { class: "empty" }, "A made-up call has no requests and no events.");
    if (!call.id) return h("p", { class: "empty" }, "This app has no record of the call, so there are no requests and no events.");
    if (!setup.user.supervisor) return h("p", { class: "empty" }, "Only a supervisor can see what was requested in this call, and who did what.");
    if (!record) return null;
    steps.replace(record.timeline, details.started_at);
    return [h("div", { class: "head" }, h("h3", {}, "What happened"), over && button("Make it a test", ({ currentTarget }) => makeTest(currentTarget),
      { look: "small", data: { key: "test" } })), steps.element];
  });
}

function transcript(lines) {
  captions.replace(lines.map((line, id) => ({ ...line, id, final: true })));
  return captions.list;
}

/** Why there's nothing to see, or every turn with its steps. All turns have the same scale. */
function turns(call, story) {
  const say = (text, look = "empty") => h("p", { class: look }, text);
  if (!call.trace) return say(setup.traces ? "There's no trace of this call yet. It can take a few minutes."
    : "This app isn't connected to Application Insights, so there's no trace to show.");
  if (!story) return say("Reading the trace…", "empty later");
  if (story.problem) return say(story.problem, "error");
  const longest = Math.max(1, ...story.steps.map(({ took_ms: took }) => took));
  let turn = 0, start = 0;
  if (!story.steps.length) return say("The trace has no turns.");
  return [say("The solid part of a bar, and the time beside it, is the wait for the first words or the first sound.", "mute small"),
    !story.trace.closed && say(call.live ? "The call is still going on. A turn gets here about half a minute after it's over."
      : "Foundry didn't write the end of this call, so some turns and their cost can be missing."),
    h("ol", { class: "turns" }, story.steps.map((step) => {
      if (step.kind !== "turn") return stepLine(step, start, longest);
      turn += 1;
      start = step.at_ms;
      return turnLine(step, turn);
    }))];
}

const turnLine = ({ at_ms: at, first_ms: first, interrupted, failed, error }, number) => h("li", { class: "turn" },
  h("b", {}, `Turn ${number}`), h("span", { class: "mute" }, clock(at / 1000)), first !== null && h("span", {}, `Answered in ${spent(first)}`),
  interrupted && tag(["Interrupted", "warn"]), failed && tag([error ? words(error) : "Failed", "bad"]));

/** The dark part of a bar is the wait until the first words or the first sound. */
function stepLine({ kind, name, at_ms: at, took_ms: took, first_ms: first, failed, error }, start, longest) {
  const place = h("i"), wait = h("i");
  place.style.marginLeft = `${(100 * Math.max(0, at - start)) / longest}%`;
  place.style.width = `${(100 * took) / longest}%`;
  wait.style.width = `${took ? (100 * Math.min(took, first ?? took)) / took : 100}%`;
  place.append(wait);
  return h("li", { data: { tone: failed ? "bad" : { model: "vio", voice: "ok", tool: "acc" }[kind] ?? "" } },
    kind === "tool" ? tool(name) : h("span", {}, words(kind)), h("span", { class: "span", "aria-hidden": "true" }, place),
    h("span", { class: "when" }, failed ? h("span", { class: "error" }, error ? words(error) : "Failed") : spent(first ?? took)));
}

/** For each score: its name in the list of calls and in the trace, what it's called here, and what it says. */
const NONE = ["No score", ""];
const JUDGED = [
  ["sentiment", "caller_sentiment", "Sentiment", (value) => (value === null ? NONE : [`${value} of 5`, value >= 3.5 ? "ok" : value <= 2.5 ? "bad" : ""])],
  ["completed", "task_completion", "Task completed", (passed) => (passed === null ? NONE : passed ? ["Yes", "ok"] : ["No", "bad"])],
];

/** The list knows whether a person's answer counts, and which. The trace has the model's scores and their reasons, the first one being
 * the one that counts, and what people wrote in Foundry. */
function scores(call, story, check) {
  const all = story?.scores ?? [];
  const shown = JUDGED.map(([name, measure, label, judge]) => {
    const about = all.filter((each) => each.measure === measure), model = about.find(({ person }) => !person);
    const said = model && judge(name === "sentiment" ? model.value : model.passed), by = name in call.checked;
    const mine = by && check?.[name] === call[name], theirs = by && !mine && about.find(({ person }) => person);
    return (by || model) && { by, element: h("article", { class: "item" }, h("div", { class: "top" }, h("b", {}, label), tag(by ? judge(call[name]) : said)),
      theirs?.why && h("p", {}, theirs.why), !by && model.why && h("p", {}, model.why),
      by && model && h("p", {}, `The model ${said[0] === NONE[0] ? "gave no score" : `said “${said[0]}”`}${model.why ? `: ${model.why}` : "."}`),
      by && h("p", { class: "mute small" }, `${mine ? check.by : "A person"} gave this one.`)) };
  }).filter(Boolean);
  if (!shown.length) return [h("p", { class: "empty" }, story?.problem ? "The scores couldn't be read."
    : `This call has no scores.${story?.steps.some(({ kind }) => kind === "transcript") ? "" : " Foundry only scores calls in which the caller spoke."}`)];
  return [!shown.every(({ by }) => by) && h("p", { class: "mute small" }, "A model read the conversation and gave these. It can be wrong."),
    shown.map(({ element }) => element), check?.note && h("p", {}, `${check.by}: “${check.note}”`)];
}

/** Whoever knows what really happened answers the questions that the model was asked. That also shows how far to trust it. */
function check() {
  const mine = opened, { call, record: { call: { check: before } } } = mine;
  ask({
    title: "What do you make of this call?",
    text: ["Your answers count instead of the model's, and the log of the call has your name with them.", before && "Without an answer, the model's score counts again."],
    fields: [
      { name: "completed", label: "Did the assistant do what the caller asked for?", options: { yes: "Yes", no: "No", "": "No answer" },
        value: { true: "yes", false: "no" }[before?.completed] ?? "", hint: "If policy doesn't allow it, the answer is no, even if the assistant was right to say so." },
      { name: "sentiment", label: "How did the caller take it?", value: before?.sentiment ?? "",
        options: { 1: "1, very unhappy", 2: "2, unhappy", 3: "3, neither", 4: "4, happy", 5: "5, very happy", "": "No answer" } },
      { name: "note", label: "Note (optional)", type: "textarea", maxLength: 1000, value: before?.note, hint: "Only supervisors can read it." },
    ],
    submit: "Save",
    run: async ({ completed, sentiment, note }) => {
      const answers = { completed: completed ? completed === "yes" : null, sentiment: sentiment ? Number(sentiment) : null, note };
      mine.record = await api("POST", `/supervisor/calls/${call.id}/check`, answers);
      await attempt(async () => {  // the answers are saved, whatever happens now
        const [{ calls: [counted] }] = await Promise.all([api("POST", "/admin/calls", { ...chosen(), search: call.id }), load()]);
        mine.call = counted ?? call;
      });
      if (mine === opened) renderCall();
      return () => toast("Saved.", "ok");
    },
  });
}

/** A call that went wrong makes the best test. The page writes down what happened, and people change that to what should have happened. */
async function makeTest(trigger) {
  const mine = opened, made = await attempt(() => api("GET", `/supervisor/calls/${mine.call.id}/test-call`), trigger);
  if (!made || mine !== opened) return;
  const text = h("textarea", { class: "code", rows: 16, value: JSON.stringify(made.call, null, 2) });
  text.spellcheck = false;
  ask({
    title: "This call as a test",
    text: ["This is what the assistant did. Change it to what it should have done, and the tests check every new version against that.",
      made.sample ? `It belongs in ${made.file}. docs/evaluation.md explains each part.`
        : `It belongs in ${made.file}, which is no place for a customer's data. So it doesn't say who called, what they said or what it was about: `
          + "put in a sample customer with a record like that. docs/evaluation.md explains each part."],
    fields: [h("div", { class: "fields" }, h("label", { class: "field" }, h("span", {}, "Test"), text))],
    submit: "Copy",
    run: async () => {
      try {
        await navigator.clipboard.writeText(text.value);
      } catch {
        throw new Error("The browser doesn't let this page copy. Select the text, and copy it yourself.");
      }
      return () => toast("Copied.", "ok");
    },
  });
}

// ---- the phone line --------------------------------------------------------------------------------------------------

const newestLine = newest();

async function loadLine() {
  const answer = await newestLine(api("GET", "/admin/phone"));
  if (!answer) return;
  const { numbers: phones, queues, ...line } = answer;
  show($("#line"), line, () => (line.address ? connected(line) : notConnected(line)));
  show($("#phones"), phones, () => (phones ? forwarding(phones, queues, line.may_change) : NO_FORWARDING));
}

const AT_TWILIO = "At Twilio, open the phone number and find “A call comes in”.";

function notConnected({ may_change: mayChange }) {
  return [
    h("p", {}, "Twilio can send the calls of a number to this app. Then supervisors can read along and associates can join, as with calls from the browser. "
      + "While Foundry answers the number by itself, nobody can."),
    mayChange ? button("Create the address", ({ currentTarget }) => attempt(createLine, currentTarget), { look: "small primary", data: { key: "create" } })
      : h("p", { class: "mute" }, "An admin can create the address that Twilio needs for that."),
  ];
}

function connected({ address: { by, at, last_call: last }, may_change: mayChange }) {
  return [
    known({ "Last call": last ? `${when(last.at)}${last.number ? `, to ${last.number}` : ""}` : "None yet", "Address created": `${when(at)}, by ${by}` }),
    h("p", {}, last ? "To connect another number, give it the same address. If nobody has that anymore, replace it, and put the new one in at every number."
      : `${AT_TWILIO} Choose Webhook, paste the address, and choose HTTP POST. Then call the number.`),
    mayChange ? h("div", { class: "row" }, button("Replace the address", () => replaceLine(at), { look: "small", data: { key: "replace" } }),
      button("Remove it", removeLine, { look: "small quiet", data: { key: "remove" } }))
      : h("p", { class: "mute" }, "An admin can replace or remove the address."),
  ];
}

async function createLine() {
  try {
    showLine(await api("POST", "/admin/phone", {}));
  } finally {
    await loadLine();  // also if another admin was faster
  }
}

/** Only now, because we don't keep the password that's in it. */
function showLine({ path, name, password }) {
  const url = h("textarea", { readOnly: true, value: `https://${name}:${password}@${location.host}${path}`, onfocus: () => url.select() });
  url.spellcheck = false;
  const copy = async () => {
    await navigator.clipboard.writeText(url.value).catch(() => {
      throw new Error("The browser doesn't let this page copy. Select the address, and copy it yourself.");
    });
    toast("Copied.", "ok");
  };
  ask({
    title: "The address for Twilio",
    text: [`${AT_TWILIO} Write down what's there now, because with that you can go back. Then choose Webhook, paste this address, and choose HTTP POST.`,
      "There's a password in it, and nobody can look it up later. If it gets lost, replace the address.",
      ["localhost", "127.0.0.1"].includes(location.hostname) && `Twilio can't reach ${location.hostname}. Put this app's public name there instead.`],
    fields: [h("label", { class: "field" }, h("span", {}, "Address"), url),
      button("Copy", ({ currentTarget }) => attempt(copy, currentTarget), { look: "small", shape: "copy" })],
    submit: "Done", only: true,
  });
}

/** `at` is when the address was made that this admin sees. There may be a newer one, from somebody else. */
function replaceLine(at) {
  ask({
    title: "Replace the address?", text: "The old one stops working right away. New callers don't get through until the new one is at Twilio. Calls that are going on continue.", submit: "Replace it",
    run: async () => {
      try {
        const made = await api("POST", "/admin/phone", { instead_of: at });
        return () => showLine(made);
      } finally {
        attempt(loadLine);
      }
    },
  });
}

function removeLine() {
  ask({
    title: "Remove the address?", text: "At Twilio, give the number its earlier address back first. Otherwise callers don't get through anymore.", submit: "Remove it",
    run: async () => {
      await api("POST", "/admin/phone/delete");
      attempt(loadLine);
      return () => toast("Removed.", "ok");
    },
  });
}

// ---- whose phones ring for callers -----------------------------------------------------------------------------------

const NO_FORWARDING = "When a caller needs a person, this app can call your colleagues on their own phones. For that it needs an API key of your "
  + "Twilio account. docs/forwarding.md explains how to set it up.";

function forwarding(phones, queues, mayChange) {
  return [
    h("p", {}, phones.length ? "When a caller needs a person, these phones ring one after the other, from the top. Whoever presses 1 gets the call."
      : "When a caller needs a person, this app can call your colleagues on their own phones. They hear who's waiting, and take the call with a 1."),
    phones.length > 0 && h("ol", {}, phones.map((phone, place) => phoneOf(phone, place, queues, mayChange))),
    mayChange ? button("Add a number", () => editPhone(queues), { look: phones.length ? "small" : "small primary", data: { key: "add" } })
      : h("p", { class: "mute" }, phones.length ? "Turn off whoever isn't available. An admin can change the list." : "An admin can add their numbers."),
  ];
}

const howItWent = ({ works, problem }) => (works ? ["Works", "ok"] : problem ? ["Doesn't work", "bad"] : ["Not taken", "warn"]);

function phoneOf(phone, place, queues, mayChange) {
  const { id, name, number, on, last, paused } = phone, small = (key) => ({ look: "small", data: { key: `${key} ${id}` } });
  const box = h("input", { type: "checkbox", role: "switch", checked: on, data: { key: `switch ${id}` }, onchange: () => turn(phone, box) });
  return h("li", { class: "item" },
    h("div", { class: "top" }, h("div", { class: "switch" }, h("label", {}, box, h("span", {}, name))), tag(paused ? ["Paused", "warn"] : last ? howItWent(last) : ["Not tried yet", ""])),
    known({ Number: number, "Rings for": phone.queues.map((queue) => queues[queue] ?? words(queue)).join(", ") || "Every queue",
      "Last call": last && `${when(last.at)}. ${last.text}`, Paused: paused }),
    mayChange && h("div", { class: "row" }, button("Test", () => testPhone(phone), { ...small("test"), "aria-label": `Test ${name}'s phone` }),
      button("Edit", () => editPhone(queues, phone), { ...small("edit"), "aria-label": `Edit ${name}'s number` }),
      place > 0 && button("Move up", ({ currentTarget }) => attempt(() => moveUp(phone), currentTarget), { ...small("up"), "aria-label": `Move up ${name}` }),
      button("Remove", () => removePhone(phone), { ...small("remove"), look: "small quiet", "aria-label": `Remove ${name}'s number` })));
}

async function turn({ id }, box) {
  try {
    await api("POST", `/admin/phone/numbers/${id}/switch`, { on: box.checked });
  } catch (error) {
    toast(error.message, "bad");
    box.checked = !box.checked;
  }
  attempt(loadLine);
}

async function moveUp({ id }) {
  await api("POST", `/admin/phone/numbers/${id}/up`);
  await loadLine();
}

/** For a new one, leave out `phone`. */
function editPhone(queues, phone) {
  const boxes = Object.entries(queues).map(([name, label]) => [h("input", { type: "checkbox", checked: phone?.queues.includes(name) }), name, label]);
  ask({
    title: phone ? `${phone.name}'s number` : "Add a number",
    text: "Ask them first. Their phone can ring at any hour, unless you turn them off.",
    fields: [
      { name: "name", label: "Whose phone is it?", value: phone?.name, required: true, maxLength: 80, autocomplete: "off", hint: "Callers can see this name." },
      { name: "number", label: "Number", type: "tel", value: phone?.number, required: true, maxLength: 40, autocomplete: "off",
        hint: "With a plus and the country code, like +1 425 555 0123." },
      h("fieldset", { class: "field" }, h("legend", {}, "Rings for"), h("small", {}, "If you choose none, it rings for every queue."),
        h("div", { class: "choices" }, boxes.map(([box, , label]) => h("label", { class: "choice" }, box, h("span", {}, label))))),
    ],
    submit: phone ? "Save" : "Add",
    run: async ({ name, number }) => {
      const chosenQueues = boxes.filter(([box]) => box.checked).map(([, queue]) => queue);
      await api("POST", `/admin/phone/numbers${phone ? `/${phone.id}` : ""}`, { name, number, queues: chosenQueues, ...(phone && { at: phone.at }) });
      attempt(loadLine);
      return () => toast(phone ? "Saved." : "Added. Test it, so you know that it works.", "ok");
    },
  });
}

/** It takes until they've picked up and pressed 1, or haven't. */
function testPhone({ id, name, number }) {
  const before = `${number} rings right away. If they pick up and press 1, you know that it works.`, status = h("p", { class: "mute", role: "status" }, before);
  ask({
    title: `Call ${name} now?`, fields: [status], submit: "Call",
    run: async () => {
      status.textContent = `Calling ${number}. Somebody has to pick up and press 1.`;
      try {
        const { works, text } = await api("POST", `/admin/phone/numbers/${id}/test`);
        if (!works) throw new Error(text);
        return () => toast(`${name}'s phone works.`, "ok");
      } finally {
        status.textContent = before;
        attempt(loadLine);
      }
    },
  });
}

function removePhone({ id, name }) {
  ask({
    title: `Remove ${name}'s number?`, text: "It doesn't ring anymore. If that's only for a while, turn it off instead.", submit: "Remove it",
    run: async () => {
      await api("POST", `/admin/phone/numbers/${id}/delete`);
      attempt(loadLine);
      return () => toast("Removed.", "ok");
    },
  });
}

// ---- starting --------------------------------------------------------------------------------------------------------

function options(select, all) {
  select.append(...Object.entries(all).map(([value, text]) => h("option", { value }, text)));
}

function buildFilters() {
  const [show, sentiment, channel, sort] = ["show", "sentiment", "channel", "sort"].map((name) => $(`#filters [name=${name}]`));
  options(show, { "": "All results", ...Object.fromEntries(["assistant", "people", "unresolved", "left", "open"].map((name) => [name, result(name)[0]])),
    failed: "With errors", incomplete: "Task not completed", unchecked: "Not checked by a person", checked: "Checked by a person" });
  options(sentiment, { "": "Any sentiment", positive: "Positive", neutral: "Neutral", negative: "Negative", none: "No score" });
  options(channel, { "": "Phone and browser", ...CHANNELS });
  options(sort, { newest: "Newest first", longest: "Longest first", cost: "Most expensive first", sentiment: "Unhappiest first" });
}

async function start() {
  try {
    setup = await api("GET", "/admin");
  } catch (error) {
    $("#report").replaceChildren(h("div", { class: "empty" }, h("p", {}, error.message), button("Try again", () => location.reload(), { look: "primary" })));
    return;
  }
  const { company, assistant, periods } = setup;
  introduce(setup);
  document.title = `Admin, ${company}`;
  $("#close").append(icon("close"));
  captions = new Captions({ assistant, caller: "Caller" });
  steps = new Steps(setup);
  $("#days").append(...periods.map((days) => h("option", { value: days, selected: days === periods.at(-1) }, period(days))));
  $("#made-up").hidden = !setup.samples;
  $("#samples").checked = setup.samples_first;
  $("#made-up").after(link(address("/assistant"), { class: "btn small" }, `Everything ${assistant} can do`), h("a", { class: "btn small", href: "#phone" }, "Phones"));
  buildFilters();
  await attempt(load);
  await attempt(loadLine);  // only now: its buttons would move down when the numbers above them arrive
  $(":target")?.scrollIntoView();
  setInterval(() => document.hidden || Promise.all([load(), loadLine()]).catch(() => {}), EVERY);
}

let typing;
$("#days").onchange = $("#samples").onchange = () => {
  wanted = 0;
  attempt(load);
};
$("#refresh").onclick = () => attempt(() => Promise.all([load(true), loadLine()]), $("#refresh"));
$("#filters").onsubmit = (event) => event.preventDefault();
$("#filters").oninput = ({ target }) => {
  clearTimeout(typing);
  typing = setTimeout(() => attempt(loadCalls), target.name === "search" ? 250 : 0);
};
$("#back").onclick = () => turnPage(-1);
$("#more").onclick = () => turnPage(1);
$("#close").onclick = () => $("#call").close();
$("#call").onclose = () => { opened = null; };
$("#call").onclick = (event) => { if (event.target === $("#call")) $("#call").close(); };  // a click beside it
start();
