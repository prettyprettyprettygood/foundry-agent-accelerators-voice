/** The desk: who is waiting, what's known about each caller, and the associate's side of a call. */

import { api, whenSignedOut } from "./api.js";
import { microphoneButton, Sound } from "./audio.js";
import { Captions, readable } from "./captions.js";
import { $, ask, attempt, button, h, icon, pageLinks, show, toast, words } from "./dom.js";
import { ago, date, facts, requests, soon, stayConnected } from "./staff.js";
import { Steps } from "./steps.js";

let setup;
let desk;            // the connection to the call center
let captions;
let steps;
let queue = [];
let selected = null; // the ticket on the screen
let brief = null;    // everything we know about it
let talk = null;     // the call this page is on: {ticket, sound, asked, joined, over}
let bell = null;     // set while new calls should ring
const unfolded = new Map();  // records the associate opened or closed

const mine = (ticket) => ticket.claimed_by?.id === setup.user.id;
const inBrowser = (call) => call.status === "active" && call.channel === "browser";

// ---- loading ---------------------------------------------------------------------------------------------------------

async function loadQueue() {
  const waiting = (tickets) => tickets.filter((ticket) => ticket.status === "waiting").map((ticket) => ticket.id);
  const before = waiting(queue);
  queue = await api("GET", "/desk/queue");
  $("#expired").hidden = true;
  if (waiting(queue).some((id) => !before.includes(id)) && !talk) ring();
  render();
}

async function loadBrief() {
  const id = selected;
  if (!id) return;
  try {
    update(await api("GET", `/desk/tickets/${id}`));
  } catch (error) {
    const finished = error.status === 404;  // by a colleague, for example
    if (selected !== id) return;
    if (brief && !finished) throw error;  // what we have stays on the screen, and `soon` tries again
    toast(error.message, finished ? "" : "bad");
    choose(null);
  }
}

const queueSoon = soon(loadQueue), briefSoon = soon(loadBrief);

/** Shows fresh details, unless another ticket was chosen while they were on their way. */
function update(fresh) {
  if (fresh.ticket.id !== selected) return;
  brief = fresh;
  render();
}

function choose(id) {
  selected = id;
  brief = null;
  unfolded.clear();
  history.replaceState(null, "", id ? `?ticket=${id}` : location.pathname);
  render();
  if (id) $("#work").scrollIntoView();  // on a small screen it's below the queue
  return loadBrief();
}

// ---- being on a call -------------------------------------------------------------------------------------------------

/** Must run straight from a click, or the browser won't allow any sound. */
function openSound() {
  const sound = new Sound((pcm) => desk.audio(pcm), render);
  return [sound, sound.open({ microphone: true })];
}

async function take({ id, status, channel }) {
  if (status === "waiting" && talk && !talk.over) throw new Error("You're on a call. Finish it or put it back first.");
  const [sound] = status === "waiting" && channel === "browser" ? openSound() : [null];
  try {
    await api("POST", `/desk/tickets/${id}/claim`);
  } catch (error) {
    sound?.close();
    throw error;
  }
  if (sound) join(id, sound);
  await choose(id);
}

function join(ticket, sound) {
  talk?.sound?.close();
  talk = { ticket, sound, joined: false, over: false };
  askToJoin();
}

/** The answer is `joined`, `caller_left`, or a `notice` that says why not. */
function askToJoin() {
  talk.asked = true;
  desk.send("join", { ticket: talk.ticket });
}

function leave() {
  talk?.sound?.close();
  talk = null;
  render();
}

async function toggleMicrophone() {
  if (talk.sound?.microphone) talk.sound.toggleMute();
  else if (talk.sound) await talk.sound.open({ microphone: true });
  else {
    const [sound, opened] = openSound();
    talk.sound = sound;
    await opened;
  }
  render();
}

/** After loading the page or losing the connection: go on where we were, above all on the call we're on. If another window of ours has
 * that call, it stays there until somebody presses "Join the call" in this one. */
async function resume() {
  await loadQueue();
  const call = queue.find((ticket) => mine(ticket) && ticket.on_the_line && !ticket.joined);
  if (talk && !talk.over) askToJoin();
  else if (call && !talk) join(call.id, null);
  const next = selected ?? new URLSearchParams(location.search).get("ticket") ?? call?.id ?? queue.find(mine)?.id ?? null;
  if (next === selected) briefSoon();
  else await choose(next);
}

/** Signing in again means leaving this page, and with it the caller. So during a call, that happens in another tab. */
whenSignedOut((signIn) => {
  const talking = talk?.joined && !talk.over && desk.ready();
  $("#expired").hidden = !talking;
  if (!talking) signIn();
});

/** What works on the caller's side. Without this, an associate would talk to somebody who can't hear them, or wait for an answer. */
function aboutCaller({ hears, talks }) {
  captions.note(hears && talks ? "The caller's sound and microphone are on now, so you can talk."
    : hears ? "The caller's microphone is off. They can hear you, but they'll write."
      : talks ? "The caller can't play sound, so write to them. You can hear them talk."
        : "The caller has no sound and no microphone, so write to each other.");
}

const FROM_DESK = {
  opened: soon(resume, 0),
  audio: (pcm) => talk?.sound?.play(pcm, true),
  caption: (line) => captions.show(line),
  joined: ({ captions: lines, caller }) => {
    Object.assign(talk, { asked: false, joined: true });
    captions.replace(lines);
    render();
    if (!talk.sound) captions.note("Turn on the sound first. Until then, you and the caller can't hear each other.");
    if (!caller.hears || !caller.talks) aboutCaller(caller);
  },
  caller_sound: aboutCaller,
  released: leave,
  caller_left: ({ reason }) => {
    if (!talk) return;
    if (talk.joined) {
      Object.assign(talk, { asked: false, over: true });
      talk.sound?.close();
      captions.note(`${words(reason)}. Finish this ticket when you're done.`);
      render();
    } else {
      toast("The caller isn't on the line any more.", "bad");
      leave();
    }
    briefSoon();
  },
  notice: ({ text }) => {
    toast(text, "bad");
    if (talk?.asked) leave();  // after a long break, the call is back in the queue or with somebody else
    briefSoon();
  },
  event: ({ event }) => {
    if (event.type === "handoff" || event.type === "refresh") queueSoon();
    if (event.type === "refresh" || event.call_id === brief?.call.id) briefSoon();
  },
};

// ---- things to do ----------------------------------------------------------------------------------------------------

const NOTE = { name: "desk-note", label: "Note", type: "textarea", maxLength: 1000 };

function finish({ id }) {
  ask({
    title: "Finish",
    text: talk?.ticket === id && !talk.over ? "This also ends the call, so say goodbye first." : "",
    fields: [{ name: "resolution", label: "How did it end?", options: setup.resolutions },
      { ...NOTE, hint: "Needed if you decline what the caller asked for." }],
    submit: "Finish",
    run: async ({ resolution, "desk-note": note }) => {
      await api("POST", `/desk/tickets/${id}/resolve`, { resolution, note });
      if (talk?.ticket === id) leave();
      choose(null);
    },
  });
}

function verify({ id }) {
  const { label, example } = setup.account;
  ask({
    title: "Verify the caller",
    text: "Your name goes in the log with how you did it.",
    fields: [{ name: "account_number", label, placeholder: example, required: true, maxLength: 60, autocomplete: "off" },
      { name: "how", label: "How did you confirm who they are?", placeholder: "Answered two security questions", required: true,
        minLength: 5, maxLength: 200, autocomplete: "off" }],
    submit: "Mark as verified",
    run: async (values) => update(await api("POST", `/desk/tickets/${id}/verify`, values)),
  });
}

const mayApprove = ({ outcome }) => outcome !== "refuse" || setup.user.supervisor;
const ASK_A_SUPERVISOR = "Only a supervisor can make an exception.";

function approve({ id }, proposal, note = "") {
  const against = proposal.outcome === "refuse";
  ask({
    title: against ? `Make an exception: ${proposal.label}` : proposal.label,
    text: [proposal.reason, `Read this to the caller first: “${readable(proposal.read_back)}”`],
    fields: [{ ...NOTE, value: note, ...(against && { label: "Why is this an exception?", required: true, minLength: 10 }) }],
    submit: against ? "Make an exception" : "Approve",
    run: async ({ "desk-note": note }) => {
      update(await api("POST", `/desk/tickets/${id}/approve`, { proposal_id: proposal.id, note }));
      toast(`${proposal.label}: done.`, "ok");
    },
  });
}

/** The caller changed their mind, or it was started by mistake. */
async function discard({ id }, proposal) {
  update(await api("POST", `/desk/tickets/${id}/discard`, { proposal_id: proposal.id }));
}

function field([name, { type, enum: choices, format, earliest, latest, minimum, maximum, maxLength, description, required = true }]) {
  const today = new Date().toLocaleDateString("sv", { timeZone: setup.time_zone });  // Swedish dates look like 2026-01-31
  const limits = format === "date" ? { type: "date", min: earliest && today, max: latest && today }
    : type === "integer" ? { type: "number", min: minimum, max: maximum } : { maxLength, autocomplete: "off" };
  return { name, label: words(name), hint: description, required, ...(choices
    ? { options: Object.fromEntries([["", "Choose"], ...choices.map((choice) => [choice, words(choice)])]) } : limits) };
}

function act({ id }, action, record) {
  const { label, params } = setup.actions[action];
  ask({
    title: `${label}: ${record.id}`,
    text: "What policy allows is done right away. For anything else, you'll see the reason first.",
    fields: [...Object.entries(params).map(field), NOTE],
    submit: label,
    run: async ({ "desk-note": note, ...values }) => {
      const details = Object.fromEntries(Object.entries(values).filter(([, value]) => value !== "")
        .map(([name, value]) => [name, params[name].type === "integer" ? Number(value) : value]));
      const fresh = await api("POST", `/desk/tickets/${id}/act`, { action, record_id: record.id, details, note });
      update(fresh);
      const request = fresh.proposals.at(-1);
      if (request.status === "executed") toast(`${label}: done.`, "ok");
      else if (mayApprove(request)) return () => approve({ id }, request, note);
      else toast(`${request.reason} ${ASK_A_SUPERVISOR}`, "bad");
    },
  });
}

// ---- the queue -------------------------------------------------------------------------------------------------------

const GROUPS = [
  ["Yours", (ticket) => mine(ticket)],
  ["Waiting now", (ticket) => ticket.status === "waiting"],
  ["To call back", (ticket) => ticket.status === "callback"],
  ["With others", (ticket) => ticket.status === "active" && !mine(ticket)],
];

function ticketButton(ticket) {
  return h("button", { type: "button", class: "ticket", data: { key: ticket.id }, "aria-current": ticket.id === selected && "true", onclick: () => choose(ticket.id) },
    h("span", { class: "top" }, h("b", {}, ticket.reason_label), ago(ticket.created_at, ticket.claimed_by ? null : ticket.due_at)),
    h("span", { class: "tags" }, ticket.priority === 1 && h("span", { class: "tag bad" }, "Urgent"),
      talk?.ticket === ticket.id && !talk.over && h("span", { class: "tag ok" }, "On the line"),
      h("span", { class: "tag" }, ticket.queue_label), ticket.channel === "phone" && h("span", { class: "tag" }, "Phone"),
      ticket.claimed_by && !mine(ticket) && h("span", { class: "tag" }, ticket.claimed_by.name)),
    h("span", { class: "summary" }, readable(ticket.summary)));
}

/** What the chosen filter leaves. Your own tickets always stay in sight. */
function visible() {
  const only = $("#filter").value;
  return queue.filter((ticket) => !only || ticket.queue === only || mine(ticket));
}

function renderQueue() {
  const shown = visible();
  show($("#tickets"), [shown, selected, talk?.ticket, talk?.over], () => (shown.length
    ? GROUPS.map(([title, belongs]) => {
      const tickets = shown.filter(belongs);
      return tickets.length ? h("section", {}, h("h3", {}, title), tickets.map(ticketButton)) : null;
    })
    : h("p", { class: "empty" }, "Nobody is waiting. New requests show up here by themselves.")));
  const waiting = queue.filter((ticket) => ticket.status === "waiting").length;
  const later = queue.filter((ticket) => ticket.status === "callback").length;
  const text = [waiting && `${waiting} waiting`, later && `${later} to call back`].filter(Boolean).join(", ");
  if ($("#count").textContent !== text) $("#count").textContent = text;
  document.title = `${waiting ? `(${waiting}) ` : ""}Associate desk, ${setup.company}`;
}

// ---- the selected ticket ---------------------------------------------------------------------------------------------

function writtenBy(author) {
  return author === "ai" ? `Summary by ${setup.assistant}, an AI model. The details on the right come from our system.` : "";
}

function renderCaller({ ticket, caller, call }) {
  const phone = ticket.callback_number ?? caller.phone;
  const live = inBrowser(call), onIt = talk?.ticket === ticket.id, how = `Verified: ${caller.method}`;
  const putBack = () => button("Put back", (event) => attempt(() => api("POST", `/desk/tickets/${ticket.id}/release`), event.currentTarget));
  show($("#caller"), [ticket, caller, call, onIt], () => [
    h("div", { class: "top" },
      h("div", { class: "grow" },
        h("h2", {}, caller.name ?? "Unknown caller", caller.verified ? h("span", { class: "tag ok", title: how }, how)
          : h("span", { class: "tag warn" }, "Not verified")),
        h("p", { class: "row mute" }, caller.account, phoneLink(phone))),
      mine(ticket) ? [!caller.verified && button("Verify", () => verify(ticket)), putBack(),
        button("Finish", () => finish(ticket), { look: onIt && live ? "danger" : "primary", shape: onIt && live ? "hangUp" : "check" })]
        : ticket.claimed_by ? [h("span", { class: "tag" }, `${ticket.claimed_by.name} has this one`), setup.user.supervisor && !live && putBack()]
          : button(live ? "Take this call" : "Take this one", (event) => attempt(() => take(ticket), event.currentTarget),
            { look: "primary", shape: live ? "phone" : "check" })),
    h("div", { class: "tags" }, ticket.priority === 1 && h("span", { class: "tag bad" }, "Urgent"), h("span", { class: "tag" }, ticket.reason_label),
      h("span", { class: "tag" }, ticket.queue_label), call.channel === "phone" && h("span", { class: "tag" }, "Phone call")),
    h("p", { class: "summary" }, readable(ticket.summary)),
    writtenBy(ticket.summary_by) && h("p", { class: "mute small" }, writtenBy(ticket.summary_by)),
    caller.note && h("p", { class: "remark" }, caller.note)]);
}

const phoneLink = (number) => number && h("a", { href: `tel:${number.replaceAll(" ", "")}` }, number);

/** What takes the place of the conversation while this page isn't on the call. */
function aside({ ticket, caller, call }) {
  const phone = ticket.callback_number ?? caller.phone;
  if (!mine(ticket)) {
    if (ticket.claimed_by) return h("p", { class: "empty" }, "You can look around, but only one person can work on a ticket.");
    if (inBrowser(call)) return h("p", { class: "empty" }, "The caller is on the line. Take the call to read the conversation and join it.");
    return h("p", { class: "empty" }, ticket.status === "waiting"
      ? `${setup.assistant} is transferring this caller. If you're the one who picks up, take this one too.`
      : ticket.transfer ? `${setup.assistant} transferred this caller, and can't tell if anyone picked up. Ask your colleagues before you call.`
      : call.status === "active" ? `The caller is still on the phone with ${setup.assistant}, and expects a call back.`
        : "The call has ended. Take this one to call them back.");
  }
  if (inBrowser(call)) {
    return h("div", { class: "empty" }, h("p", {}, "The caller is on the line, but this page isn't."),
      button("Join the call", () => {
        const [sound] = openSound();
        join(ticket.id, sound);
        render();
      }, { look: "primary", shape: "phone" }));
  }
  const calling = call.channel === "phone" && call.status === "active";
  return h("div", { class: "empty" },
    h("p", {}, calling ? "This caller may still be on the phone. If they don't reach you, call them back." : "The caller isn't on the line."),
    phone && h("p", { class: "phone" }, phoneLink(phone)));
}

/** Nobody is selected. The queue is sorted by urgency, then by age, so the first one waiting is next. */
function idle(next) {
  if (next) {
    return h("div", { class: "empty" }, h("p", {}, "Choose someone from the queue, or"),
      button("Take the next call", (event) => attempt(() => take(next), event.currentTarget), { look: "primary", shape: "phone" }));
  }
  return h("div", { class: "empty" }, h("p", {}, "Nobody needs you right now."),
    setup.demo && h("p", {}, "To see how this works, ", h("a", { href: "/", target: "voice/" }, "call the assistant"), " and ask for a person."));
}

function renderConversation(data) {
  const onIt = talk?.ticket === data.ticket.id && talk.joined;
  if (onIt && captions.list.parentElement !== $("#conversation")) {
    $("#conversation").shown = null;
    $("#conversation").replaceChildren(captions.list, captions.spoken);
    captions.keepUp();
  }
  if (!onIt) show($("#conversation"), [data.ticket, data.call, data.caller.phone], () => aside(data));
  const joining = onIt && $("#say").hidden;
  $("#say").hidden = !onIt || talk.over;
  if (joining && !document.activeElement.matches("input, textarea, select")) $("#message").focus();
  if (onIt) {
    const { shape, label } = microphoneButton(talk.sound);
    show($("#microphone"), label, () => [icon(shape), h("span", {}, label)]);
    $("#microphone").classList.toggle("primary", !talk.sound?.microphone);
  }
}

function renderPrepared({ ticket, proposals, call }) {
  show($("#prepared"), [proposals, mine(ticket), call.status], () => {
    const cards = requests(proposals, call, (proposal) => {
      if (!mine(ticket)) return null;
      const against = proposal.outcome === "refuse";
      return h("div", { class: "row" },
        mayApprove(proposal) ? button(against ? "Make an exception" : "Approve", () => approve(ticket, proposal), { look: against ? "small" : "small primary" })
          : h("p", { class: "mute small grow" }, ASK_A_SUPERVISOR),
        button("Discard", (event) => attempt(() => discard(ticket, proposal), event.currentTarget), { look: "small quiet" }));
    });
    return cards.length > 0 && [h("h3", {}, "Requests"), cards];
  });
}

function renderRecords({ ticket, caller, records }) {
  const can = mine(ticket) && caller.verified;
  const sorted = [...records].sort((a, b) => b.discussed - a.discussed);
  show($("#records"), [sorted, can], () => records.length > 0 && [h("h3", {}, "Records"), sorted.map((record) => h("details", { class: "item",
    open: unfolded.get(record.id) ?? record.discussed, ontoggle: (event) => unfolded.set(record.id, event.target.open) },
    h("summary", {}, h("b", {}, record.id), h("span", {}, readable(record.summary).replace(`${record.label} ${record.id}, `, ""))),
    record.note && h("p", { class: "remark" }, record.note), facts(record.facts),
    can && h("div", { class: "row" }, record.actions.map((action) => button(setup.actions[action].label, () => act(ticket, action, record), { look: "small" })))))]);
}

function renderPolicy({ policy }) {
  show($("#policy"), policy, () => policy.length > 0 && [h("h3", {}, "Policy"), policy.map((passage) => {
    const edition = [passage.version && `Version ${passage.version}`, passage.effective && `In effect since ${date(passage.effective)}`];
    return h("article", { class: "item" },
      h("div", { class: "top" }, h("b", {}, passage.title), h("span", { class: "tag vio" }, passage.section)),
      h("p", {}, passage.text), h("p", { class: "mute small" }, edition.filter(Boolean).join(". ")));
  })]);
}

function renderTimeline({ timeline, call }) {
  show($("#timeline"), timeline, () => {
    steps.replace(timeline, call.started_at);
    return [h("h3", {}, "What happened"), steps.element];
  });
}

function render() {
  renderQueue();
  $("#details").hidden = brief === null;
  if (brief) [renderCaller, renderConversation, renderPrepared, renderRecords, renderPolicy, renderTimeline].forEach((part) => part(brief));
  else {
    show($("#caller"), null, () => []);
    const next = visible().find((ticket) => ticket.status === "waiting");
    show($("#conversation"), [selected, next?.id], () => !selected && idle(next));
    $("#say").hidden = true;
  }
}

// ---- ringing ---------------------------------------------------------------------------------------------------------

function ring() {
  if (!bell) return;
  [660, 880].forEach((frequency, index) => {
    const at = bell.currentTime + index * 0.2, tone = new OscillatorNode(bell, { frequency }), level = new GainNode(bell, { gain: 0 });
    level.gain.setTargetAtTime(0.15, at, 0.01);
    level.gain.setTargetAtTime(0, at + 0.15, 0.08);
    tone.connect(level).connect(bell.destination);
    tone.start(at);
    tone.stop(at + 1);
  });
}

function toggleBell() {
  bell?.close();
  bell = bell ? null : new AudioContext();
  $("#ring").setAttribute("aria-pressed", String(bell !== null));
  ring();
}

async function start() {
  try {
    setup = await api("GET", "/desk");
  } catch (error) {
    show($("#conversation"), error.message, () => h("div", { class: "empty" }, h("p", {}, error.message),
      button("Try again", () => location.reload(), { look: "primary" })));
    return;
  }
  const { user, company, assistant, queues } = setup;
  $("#who").textContent = `${user.name}, ${company}`;
  $("#ring").append(icon("bell"), "Ring for new calls");
  $("#send").append(icon("send"));
  $("#filter").append(...Object.entries({ "": "All queues", ...queues }).map(([value, label]) => h("option", { value }, label)));
  $("#filter").value = localStorage.getItem("desk-queue") in queues ? localStorage.getItem("desk-queue") : "";
  captions = new Captions({ assistant, caller: "Caller", associate: "You" }, "associate");
  steps = new Steps(setup);
  pageLinks(["/", "/desk", ...(user.supervisor ? ["/supervisor"] : [])]);
  desk = stayConnected("/desk", FROM_DESK);
}

$("#ring").onclick = toggleBell;
$("#filter").onchange = () => {
  localStorage.setItem("desk-queue", $("#filter").value);
  renderQueue();
};
$("#microphone").onclick = () => attempt(toggleMicrophone, $("#microphone"));
$("#say").onsubmit = (event) => {
  event.preventDefault();
  const text = $("#message").value.trim();
  if (!text || desk.send("text", { text })) $("#message").value = "";
  else toast("That wasn't sent, because the connection was lost. Try again in a moment.", "bad");
};
start();
