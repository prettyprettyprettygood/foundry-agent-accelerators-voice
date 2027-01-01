/** The desk: who is waiting, what's known about each caller, and the associate's side of a call. */

import { api, whenSignedOut } from "./api.js";
import { microphoneButton, Sound } from "./audio.js";
import { Captions, readable, YOU } from "./captions.js";
import { $, ask, attempt, button, h, icon, language, show, toast, words } from "./dom.js";
import { address, link, signInPage } from "./places.js";
import { ago, and, date, facts, introduce, known, moment, newest, requests, result, soon, standing, stayConnected } from "./staff.js";
import { Steps } from "./steps.js";

let setup;
let desk;            // the connection to the call center
let captions;
let steps;
let queue = [];
let selected = null; // the ticket on the screen
let brief = null;    // everything we know about it
let talk = null;     // the call this page is on: {ticket, call, reads, sound, asked, joined, over, phone}. With `phone`, they talk on that.
                     // Without `reads`, the caller can't read what they type
let phone = null;    // the address of the associate's phone, if that should ring when they take a call
let ringing = null;  // {ticket}, while it does
let bell = null;     // set while new calls should ring
const finishing = new Set();  // tickets that this page is closing. We hear about it before we have the answer
const unfolded = new Map();   // records and other calls that the associate opened or closed

const mine = (ticket) => ticket.claimed_by?.id === setup.user.id;
const talking = () => talk !== null && !talk.over;
const onOurLine = (call) => call.status === "active" && call.ours;  // so this page can join it
const numberOf = ({ ticket, caller, call }) => ticket.callback_number ?? call.number ?? caller.phone;
const PHONE_LINE = "phone";  // rings for everybody, so we don't know who answered
const onTheirPhone = (ticket) => ticket.claimed_by?.id.split(":")[0] === PHONE_LINE;  // without this page, so they may want to go on here

// ---- loading ---------------------------------------------------------------------------------------------------------

const newestQueue = newest(), newestBrief = newest();

async function loadQueue() {
  const fresh = await newestQueue(api("GET", "/desk/queue"));
  $("#expired").hidden = true;
  if (!fresh) return;
  const waiting = (tickets) => tickets.filter((ticket) => ticket.status === "waiting").map((ticket) => ticket.id);
  const before = waiting(queue);
  queue = fresh;
  if (waiting(queue).some((id) => !before.includes(id)) && !talking()) ring();
  render();
}

async function loadBrief() {
  const id = selected;
  if (!id || finishing.has(id)) return;
  try {
    const fresh = await newestBrief(api("GET", `/desk/tickets/${id}`));
    update(fresh);
    if (fresh && !(fresh.records && fresh.other_calls)) throw new Error("Something is missing.");
  } catch (error) {
    if (selected !== id || finishing.has(id)) return;
    if (error.status !== 404) throw error;  // `soon` tries again, and what we have stays on the screen
    toast(error.message);  // a colleague has finished it, for example
    choose(talking() && talk.ticket !== id ? talk.ticket : null);
  }
}

const queueSoon = soon(loadQueue), briefSoon = soon(loadBrief);

/** Shows fresh details, unless another ticket was chosen while they were on their way. */
function update(fresh) {
  if (fresh?.ticket.id !== selected) return;
  brief = fresh;
  render();
}

/** Runs what the associate decided. The answer replaces everything that is still on its way, because that may be older. In case it
 * was newer, we look again. */
async function decide(request) {
  const fresh = await request;
  update(await newestBrief(fresh));
  briefSoon();
  return fresh;
}

function choose(id) {
  selected = id;
  brief = null;
  unfolded.clear();
  history.replaceState(null, "", address(id ? `/desk?ticket=${id}` : "/desk"));
  render();
  if (id) $("#work").scrollIntoView();  // on a small screen it's below the queue
  briefSoon(0);
}

// ---- being on a call -------------------------------------------------------------------------------------------------

/** Must run straight from a click, or the browser won't allow any sound. */
function openSound() {
  const sound = new Sound((pcm) => desk.audio(pcm), render);
  return [sound, sound.open({ microphone: true })];
}

/** `live`: this page joins the call. That can be one whose caller is still with the assistant and will be called back. */
async function take(ticket, live = ticket.status === "waiting" && ticket.ours) {
  const { id, status } = ticket;
  if ((live || status === "waiting") && talking()) throw new Error("You're on a call. Finish it or put it back first.");
  const [sound] = live && !phone ? openSound() : [null];
  let claimed;
  try {
    claimed = await (live && phone ? ringPhone(ticket)
      : api("POST", `/desk/tickets/${id}/claim`, { picked_up: onTheirPhone(ticket) }));
  } catch (error) {
    sound?.close();
    throw error;
  }
  if (!claimed) return;
  if (live || onTheirPhone(ticket)) join(ticket, sound);
  if (selected !== id || !brief) return choose(id);
  update({ ...brief, ticket: await newestBrief(claimed) });  // so that they can read on until the rest is there
  briefSoon(0);
}

function join({ id, call_id: call, channel }, sound) {
  leave();
  talk = { ticket: id, call, reads: channel !== "phone", sound, joined: false, over: false };
  askToJoin();
}

/** Rings the associate's phone. Until they pick up, the ticket isn't theirs, and the assistant stays with the caller. There's no answer
 * if they stopped it, or if it rings for another caller by now. */
async function ringPhone({ id }) {
  const now = ringing = { ticket: id };
  if (selected === id) render();
  else choose(id);  // so that they can read who it is
  try {
    return await api("POST", `/desk/tickets/${id}/ring`, { phone });
  } finally {
    if (ringing === now) ringing = null;
    render();
  }
}

/** From the phone back to this page. If the microphone doesn't work here, they stay on the phone. */
async function talkHere() {
  const call = talk, [sound, opened] = openSound();
  call.sound = sound;  // so that it's closed if the call ends meanwhile
  await opened;
  if (sound.closed || !call.phone) return;
  if (sound.microphone) return desk.send("talk_here");
  sound.close();
  call.sound = null;
}

/** The answer is `joined`, `caller_left`, or a `notice` that says why not. */
function askToJoin() {
  talk.asked = true;
  desk.send("join", { ticket: talk.ticket });
}

function leave() {
  talk?.sound?.close();
  talk = null;
  $("#message").value = "";  // meant for this caller, not for the next one
  render();
}

async function toggleMicrophone() {
  if (talk.phone) await talkHere();
  else if (talk.sound?.microphone) talk.sound.toggleMute();
  else if (talk.sound) await talk.sound.open({ microphone: true });
  else {
    const [sound, opened] = openSound();
    talk.sound = sound;
    await opened;
  }
  render();
}

/** After loading the page or losing the connection: go on where we were. If another window of ours has the call we're on, it stays there
 * until somebody presses "Join the call" in this one. */
async function resume() {
  await loadQueue();
  const call = queue.find((ticket) => mine(ticket) && ticket.on_the_line && !ticket.joined);
  if (call && !talk) join(call, null);
  const next = selected ?? new URLSearchParams(location.search).get("ticket") ?? call?.id ?? queue.find(mine)?.id ?? null;
  if (next === selected) briefSoon();
  else choose(next);
}

const resumeSoon = soon(resume, 0);

/** Signing in again means leaving this page, and with it the caller, or the note in an open dialog. Then it happens in another tab. */
whenSignedOut((signIn) => {
  const busy = (talking() && talk.joined && desk.ready()) || document.querySelector("dialog[open]");
  $("#expired").hidden = !busy;
  if (!busy) signIn();
});

/** What works on the caller's side. Without this, an associate would talk to somebody who can't hear them, or wait for an answer. */
function aboutCaller({ hears, talks }) {
  captions.note(hears && talks ? "The caller's sound and microphone are on now, so you can talk."
    : hears ? "The caller's microphone is off. They can hear you, but they'll write."
      : talks ? "The caller can't play sound, so write to them. You can hear them talk."
        : "The caller has no sound and no microphone, so write to each other.");
}

function aboutLine(away) {
  captions.note(away ? "The caller's connection broke. If they don't come back soon, the call ends."
    : "The caller is connected again. They may have missed what you said in between.");
}

/** Where the associate talks: on their phone or on this page. */
function onPhone(on) {
  talk.phone = on;
  if (!on) return;
  talk.sound?.close();
  talk.sound = null;
  if (!talk.told) captions.note(`You're on your phone.${talk.reads ? " The caller can also read what you type here." : ""}`);
  talk.told = true;
}

const FROM_DESK = {
  opened: () => {
    if (talking()) askToJoin();  // first of all, so that nothing we write or say gets lost
    resumeSoon();
  },
  audio: (pcm) => talk?.sound?.play(pcm, true),
  caption: (line) => captions.show(line),
  joined: ({ call_id: call, captions: lines, caller, away, phone: on }) => {
    if (talk?.call !== call) return;  // put back meanwhile
    Object.assign(talk, { asked: false, joined: true });
    captions.replace(lines);
    onPhone(on);
    render();
    if (!on && !talk.sound) captions.note("Turn on the sound first. Until then, you and the caller can't hear each other.");
    if (!caller.hears || !caller.talks) aboutCaller(caller);
    if (away) aboutLine(away);
  },
  phone: ({ call_id: call, on, text }) => {
    if (talk?.call !== call) return;
    onPhone(on);
    if (text) captions.note(`${text} Turn on the sound here${phone ? ", or move to your phone again" : ""}.`);
    if (text && talk.ticket !== selected) toast(text, "bad");
    render();
  },
  caller_sound: aboutCaller,
  caller_away: ({ call_id: call, away }) => talk?.call === call && aboutLine(away),
  released: ({ call_id: call }) => talk?.call === call && leave(),
  caller_left: ({ call_id: call, reason }) => {
    if (talk?.call !== call) return;
    if (talk.joined) {
      Object.assign(talk, { asked: false, over: true });
      talk.sound?.close();
      captions.note(`${reason === "associate hung up" ? "You hung up" : words(reason)}. Finish this ticket when you're done.`);
      if (talk.ticket !== selected) toast("Your caller isn't on the line any more. Finish their ticket when you're done.", "bad");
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
    if (["handoff", "ringing", "refresh"].includes(event.type)) queueSoon();
    const shown = [brief?.call, ...brief?.other_calls ?? []];  // as long as we wait for them, any change can be theirs
    if (!brief || event.type === "refresh" || shown.some((call) => call?.id === event.call_id)) briefSoon();
  },
};

// ---- things to do ----------------------------------------------------------------------------------------------------

const NOTE = { name: "desk-note", label: "Note", type: "textarea", maxLength: 1000 };

function finish({ id }) {
  const choices = Object.entries(setup.resolutions).filter(([name]) => !setup.by_itself.includes(name));
  ask({
    title: "Finish",
    text: talk?.ticket === id && !talk.over ? "This also ends the call, so say goodbye first." : "",
    fields: [{ name: "resolution", label: "How did it end?", options: Object.fromEntries(choices) },
      { ...NOTE, hint: "Needed if you decline what the caller asked for." }],
    submit: "Finish",
    run: async ({ resolution, "desk-note": note }) => {
      finishing.add(id);
      try {
        await api("POST", `/desk/tickets/${id}/resolve`, { resolution, note });
      } finally {
        finishing.delete(id);
        briefSoon();
      }
      if (talk?.ticket === id) leave();
      if (selected === id) choose(null);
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
    run: async (values) => { await decide(api("POST", `/desk/tickets/${id}/verify`, values)); },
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
      await decide(api("POST", `/desk/tickets/${id}/approve`, { proposal_id: proposal.id, note }));
      toast(`${proposal.label}: done.`, "ok");
    },
  });
}

/** The caller changed their mind, or it was started by mistake. */
async function discard({ id }, proposal) {
  await decide(api("POST", `/desk/tickets/${id}/discard`, { proposal_id: proposal.id }));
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
    run: async ({ "desk-note": note, ...values }, stillOpen) => {
      const details = Object.fromEntries(Object.entries(values).filter(([, value]) => value !== "")
        .map(([name, value]) => [name, params[name].type === "integer" ? Number(value) : value]));
      const { proposals } = await decide(api("POST", `/desk/tickets/${id}/act`, { action, record_id: record.id, details, note }));
      const request = proposals.at(-1);
      if (request.status === "executed") toast(`${label}: done.`, "ok");
      else if (!mayApprove(request)) toast(`${request.reason} ${ASK_A_SUPERVISOR}`, "bad");
      else if (stillOpen()) return () => approve({ id }, request, note);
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
  const ringing = ticket.ringing.filter((name) => name !== setup.user.name);  // whoever has this page open knows about their own phone
  return h("button", { type: "button", class: "ticket", data: { key: ticket.id }, "aria-current": ticket.id === selected && "true", onclick: () => choose(ticket.id) },
    h("span", { class: "top" }, h("b", {}, ticket.reason_label), ago(ticket.created_at, ticket.claimed_by ? null : ticket.due_at)),
    h("span", { class: "tags" }, ticket.priority === 1 && h("span", { class: "tag bad" }, "Urgent"),
      talk?.ticket === ticket.id && !talk.over && h("span", { class: "tag ok" }, "On the line"),
      ringing.length > 0 && h("span", { class: "tag warn" }, `Ringing: ${and.format(ringing)}`),
      h("span", { class: "tag" }, ticket.queue_label), ticket.channel === "phone" && h("span", { class: "tag" }, "Phone"),
      ticket.language && h("span", { class: "tag" }, language(ticket.language)),
      ticket.claimed_by && !mine(ticket) && h("span", { class: "tag" }, ticket.claimed_by.name)),
    h("span", { class: "summary" }, readable(ticket.summary)));
}

/** What the chosen filter leaves. Your own tickets always stay in sight. */
function visible() {
  const only = $("#filter").value;
  return queue.filter((ticket) => !only || ticket.queue === only || mine(ticket));
}

/** Whoever has nothing to do should know that callers wait where the filter hides them. */
function elsewhere() {
  const shown = visible(), hidden = queue.filter((ticket) => ticket.status === "waiting" && !shown.includes(ticket)).length;
  if (!hidden) return "";
  return hidden === 1 ? "1 caller is waiting in another queue." : `${hidden} callers are waiting in other queues.`;
}

function filterBy(name) {
  $("#filter").value = name;
  localStorage.setItem("desk-queue", name);
  render();
}

function renderQueue() {
  const shown = visible();
  show($("#tickets"), [shown, selected, talk?.ticket, talk?.over, elsewhere()], () => [
    GROUPS.map(([title, belongs]) => {
      const tickets = shown.filter(belongs);
      return tickets.length ? h("section", {}, h("h3", {}, title), tickets.map(ticketButton)) : null;
    }),
    !shown.length && h("p", { class: "empty" }, "Nobody is waiting here. New requests show up by themselves."),
    elsewhere() && h("p", { class: "empty" }, elsewhere())]);
  const waiting = queue.filter((ticket) => ticket.status === "waiting").length;
  const later = queue.filter((ticket) => ticket.status === "callback").length;
  const text = [waiting && `${waiting} waiting`, later && `${later} to call back`].filter(Boolean).join(", ");
  if ($("#count").textContent !== text) $("#count").textContent = text;
  document.title = `${waiting ? `(${waiting}) ` : ""}Associate desk, ${setup.company}`;
}

// ---- the selected ticket ---------------------------------------------------------------------------------------------

const press = (work) => (event) => attempt(work, event.currentTarget);
const stopRinging = press(() => api("POST", "/desk/stop-ringing"));

/** What the associate can do next to the caller's name. */
function callerButtons({ ticket, caller }, { live, onIt, rings }) {
  const putBack = button("Put back", press(async () => {
    await api("POST", `/desk/tickets/${ticket.id}/release`);
    if (talk?.ticket === ticket.id) leave();
  }));
  if (mine(ticket)) {
    return [!caller.verified && button("Verify", () => verify(ticket)), putBack,
      button("Finish", () => finish(ticket), { look: onIt && live ? "danger" : "primary", shape: onIt && live ? "hangUp" : "check" })];
  }
  if (onTheirPhone(ticket)) return h("span", { class: "tag" }, "Answered on the phone");
  if (ticket.claimed_by) {
    return [h("span", { class: "tag" }, `${ticket.claimed_by.name} has this one`), setup.user.supervisor && !live && putBack];
  }
  const same = { data: { key: "take" } };
  if (rings) return button("Stop ringing", stopRinging, { shape: "hangUp", ...same });
  return button(live ? "Take this call" : "Take this one", press(() => take(ticket, live)), { look: "primary", shape: live ? "phone" : "check", ...same });
}

function renderCaller({ ticket, caller, call }) {
  const number = numberOf({ ticket, caller, call }), how = `Verified: ${caller.method}`, live = onOurLine(call);
  const onIt = talk?.ticket === ticket.id, onPhone = onIt && talk.joined && !talk.over && talk.phone;
  const now = { live, onIt, onPhone, rings: ringing?.ticket === ticket.id };
  show($("#caller"), [ticket, caller, call, now], () => [
    h("div", { class: "top" },
      h("div", { class: "grow" },
        h("h2", {}, caller.name ?? (caller.verified ? "Verified caller" : "Unknown caller"), caller.verified ? h("span", { class: "tag ok", title: how }, how)
          : h("span", { class: "tag warn" }, "Not verified")),
        h("p", { class: "row mute" }, caller.account, phoneLink(number))),
      callerButtons({ ticket, caller }, now)),
    h("div", { class: "tags" }, now.rings && h("span", { class: "tag warn" }, "Ringing your phone"),
      now.onPhone && h("span", { class: "tag ok" }, "On your phone"),
      ticket.priority === 1 && h("span", { class: "tag bad" }, "Urgent"), h("span", { class: "tag" }, ticket.reason_label),
      h("span", { class: "tag" }, ticket.queue_label), call.channel === "phone" && h("span", { class: "tag" }, "Phone call"),
      call.language && h("span", { class: "tag" }, language(call.language))),
    h("p", { class: "summary" }, readable(ticket.summary)),
    ticket.summary_by === "ai" && h("p", { class: "mute small" }, `Written by ${setup.assistant}, an AI model.`),
    caller.note && h("p", { class: "remark" }, caller.note)]);
}

const phoneLink = (number) => number && h("a", { href: `tel:${number.replaceAll(" ", "")}` }, number);

/** What takes the place of the conversation while this page isn't on the call. */
function aside({ ticket, caller, call }) {
  const number = numberOf({ ticket, caller, call });
  if (!mine(ticket)) {
    if (ringing?.ticket === ticket.id) return h("p", { class: "empty" }, `Your phone is ringing. ${setup.assistant} stays with the caller until you pick up.`);
    if (onTheirPhone(ticket)) {
      const { id, name } = ticket.claimed_by;
      return h("div", { class: "empty" }, h("p", {}, `${id === PHONE_LINE ? "Someone" : name} answered this call on the phone.`),
        h("p", {}, "If that was you, press “I picked up” to read the conversation and work on this ticket."),
        button("I picked up", press(() => take(ticket)), { look: "primary", shape: "phone" }));
    }
    if (ticket.claimed_by) return h("p", { class: "empty" }, "You can look around, but only one person can work on a ticket.");
    if (onOurLine(call)) return h("p", { class: "empty" }, "The caller is on the line. Take the call to read the conversation and join it.");
    if (ticket.transfer && call.ours) {
      const by = ticket.answered_by;
      return h("div", { class: "empty" },
        h("p", {}, by ? `${by} answered this call on the phone, and one of the requests is still open.`
          : "Someone answered this call on the phone, and we can't tell how it went."),
        h("p", {}, `If that was you, take this one and finish it. If not, ask ${by ? "them" : "your colleagues"} before you call.`));
    }
    return h("p", { class: "empty" }, ticket.status === "waiting"
      ? `${setup.assistant} is transferring this caller. If you're the one who picks up, take this one too.`
      : ticket.transfer ? `${setup.assistant} transferred this caller, and can't tell if anyone picked up. Ask your colleagues before you call.`
      : call.status === "active" ? `The caller is still on the phone with ${setup.assistant}, and expects a call back.`
        : "The call has ended. Take this one to call them back.");
  }
  if (onOurLine(call)) {
    return h("div", { class: "empty" }, h("p", {}, "The caller is on the line, but this page isn't."),
      button("Join the call", () => {
        const [sound] = openSound();
        join(ticket, sound);
        render();
      }, { look: "primary", shape: "phone" }));
  }
  return h("div", { class: "empty" },
    h("p", {}, call.status === "active" ? "This caller may still be on the phone. If they don't reach you, call them back." : "The caller isn't on the line."),
    number && h("p", { class: "phone" }, phoneLink(number)));
}

/** Nobody is selected. The queue is sorted by urgency, then by age, so the first one waiting is next. */
function idle(next) {
  if (next) {
    return h("div", { class: "empty" }, h("p", {}, "Choose someone from the queue, or"),
      button("Take the next call", (event) => attempt(() => take(next), event.currentTarget), { look: "primary", shape: "phone" }));
  }
  if (elsewhere()) return h("div", { class: "empty" }, h("p", {}, elsewhere()), button("Show all queues", () => filterBy("")));
  return h("div", { class: "empty" }, h("p", {}, "Nobody needs you right now."),
    setup.demo && h("p", {}, "To see how this works, ", link(address("/", ""), {}, "call as a customer"), " in another tab and ask for a person."));
}

/** Next to the microphone, for whoever would rather go on with their phone. */
function phoneButton(rings) {
  const [label, shape, onclick] = rings ? ["Stop ringing", "hangUp", stopRinging] : ["Move to my phone", "phone", press(() => ringPhone({ id: talk.ticket }))];
  return h("button", { type: "button", class: "btn", data: { key: "phone" }, onclick }, icon(shape), h("span", {}, label));
}

/** On a call, the conversation doesn't wait for the ticket's details: the caller is already on the line. */
function renderConversation() {
  const area = $("#conversation"), ours = talk?.ticket === selected, onIt = ours && talk.joined;
  if (onIt && captions.list.parentElement !== area) {
    area.shown = null;
    area.replaceChildren(captions.list, captions.spoken);
    captions.keepUp();
  }
  if (ours && !onIt) show(area, "joining", () => h("p", { class: "empty later" }, "Joining the call"));
  if (!ours && brief) show(area, [brief.ticket, brief.call, brief.caller.phone, ringing], () => aside(brief));
  if (!ours && !brief) {
    const next = visible().find((ticket) => ticket.status === "waiting");
    show(area, [selected, next?.id, elsewhere()], () => (selected ? h("p", { class: "empty later" }, "Loading") : idle(next)));
  }
  const say = $("#say"), writes = onIt && !talk.over, joining = writes && say.hidden;
  if (!writes && say.contains(document.activeElement)) $("#work").focus({ preventScroll: true });
  say.hidden = !writes;
  if (writes) {
    ["#message", "#send"].forEach((part) => { $(part).hidden = !talk.reads; });
    $("#only-talk").hidden = talk.reads;
    if (joining && talk.reads && !document.activeElement.matches("input, textarea, select")) $("#message").focus();
    const { shape, label } = talk.phone ? { shape: "mic", label: "Talk here instead" } : microphoneButton(talk.sound);
    show($("#microphone"), label, () => [icon(shape), h("span", {}, label)]);
    $("#microphone").classList.toggle("primary", !talk.phone && !talk.sound?.microphone);
    show($("#to-phone"), [!!phone && !talk.phone, ringing], ([here, rings]) => here && phoneButton(rings));
  }
}

function renderPrepared({ ticket, proposals, call }) {
  show($("#prepared"), [proposals, mine(ticket), call.status], () => requests(proposals, call, setup.assistant, (proposal) => {
    if (!mine(ticket)) return null;
    const against = proposal.outcome === "refuse", key = (what) => ({ data: { key: `${what} ${proposal.id}` } });
    return h("div", { class: "row" },
      mayApprove(proposal) ? button(against ? "Make an exception" : "Approve", () => approve(ticket, proposal),
        { look: against ? "small" : "small primary", ...key("approve") }) : h("p", { class: "mute small grow" }, ASK_A_SUPERVISOR),
      button("Discard", (event) => attempt(() => discard(ticket, proposal), event.currentTarget), { look: "small quiet", ...key("discard") }));
  }));
}

function renderRecords({ ticket, caller, records }) {
  if (!records) return show($("#records"), null, () => [h("h3", {}, "Records"), h("p", { class: "mute" }, "They can't be loaded right now.")]);
  const can = mine(ticket) && caller.verified;
  const sorted = [...records].sort((a, b) => b.discussed - a.discussed);
  show($("#records"), [sorted, can], () => records.length > 0 && [h("h3", {}, "Records"), sorted.map((record) => h("details", { class: "item",
    open: unfolded.get(record.id) ?? record.discussed, ontoggle: (event) => unfolded.set(record.id, event.target.open) },
    h("summary", { data: { key: record.id } }, h("b", {}, record.id), h("span", {}, readable(record.summary).replace(`${record.label} ${record.id}, `, ""))),
    record.note && h("p", { class: "remark" }, record.note), facts(record.facts),
    can && h("div", { class: "row" }, record.actions.map((action) => button(setup.actions[action].label, () => act(ticket, action, record),
      { look: "small", data: { key: `${action} ${record.id}` } })))))]);
}

/** What this customer called about besides that. */
function renderOthers({ other_calls }) {
  if (!other_calls) return show($("#others"), null, () => [h("h3", {}, "Other calls"), h("p", { class: "mute" }, "They can't be loaded right now.")]);
  show($("#others"), other_calls, () => other_calls.length > 0 && [h("h3", {}, "Other calls"), other_calls.map(otherCall)]);
}

function otherCall(call, place) {
  const { id, started_at, summary, requests: asked, handoff } = call;
  const tag = ([text, tone]) => h("span", { class: `tag ${tone}` }, text);
  return h("details", { class: "item", open: unfolded.get(id) ?? place === 0, ontoggle: (event) => unfolded.set(id, event.target.open) },
    h("summary", { data: { key: id } }, h("b", {}, moment(started_at, setup.time_zone)), tag(result(call, setup))),
    (summary || !asked.length) && h("p", {}, readable(summary || "Nobody wrote down what it was about.")),
    asked.map((request) => h("p", { class: "row" }, [request.label, request.record_id].filter(Boolean).join(", "), tag(standing(request, call).slice(1)))),
    handoff?.note && h("p", { class: "remark" }, handoff.note),
    handoff && handoff.status !== "resolved" && button("Open this ticket", () => choose(handoff.id), { look: "small", data: { key: `open ${handoff.id}` } }));
}

/** What the phone system in front of us sent, such as the caller's choice in its menu. */
function renderSent({ call: { headers } }) {
  show($("#sent"), headers, () => Object.keys(headers).length > 0 && [h("h3", {}, "Sent along with the call"), known(headers)]);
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
  if (brief) [renderCaller, renderPrepared, renderRecords, renderOthers, renderSent, renderPolicy, renderTimeline].forEach((part) => part(brief));
  else show($("#caller"), null, () => []);
  renderConversation();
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

// ---- the associate's own phone ---------------------------------------------------------------------------------------

function usePhone(which) {
  phone = which;
  if (phone) localStorage.setItem("desk-phone", phone);
  localStorage.setItem("desk-phone-on", phone ? "yes" : "");
  $("#phone").setAttribute("aria-pressed", String(phone !== null));
  $("#phone").title = phone ? `Your phone: ${phone}` : "Use my phone";
}

function togglePhone() {
  if (phone) {
    usePhone(null);
    return render();
  }
  ask({
    title: "Use my phone",
    text: `When you take a call, your phone rings. ${setup.assistant} stays with the caller until you pick up.`,
    fields: [{ name: "desk-phone", label: "SIP address of your phone", value: localStorage.getItem("desk-phone") ?? "",
      placeholder: `name@${setup.phones.domains[0]}`, required: true, maxLength: 200, inputMode: "email", autocomplete: "off",
      autocapitalize: "none", hint: "It's only kept in this browser." }],
    submit: "Use my phone",
    run: async ({ "desk-phone": typed }) => {
      usePhone((await api("POST", "/desk/phone", { phone: typed })).phone);
      render();
    },
  });
}

async function start() {
  try {
    setup = await api("GET", "/desk");
  } catch (error) {
    show($("#conversation"), error.message, () => h("div", { class: "empty" }, h("p", {}, error.message),
      button("Try again", () => location.reload(), { look: "primary" })));
    return;
  }
  const { user, assistant, queues } = setup;
  introduce(setup);
  $("#expired a").href = signInPage(address("/desk"));
  $("#ring").append(icon("bell"), h("span", {}, "Ring for new calls"));
  $("#phone").append(icon("phone"), h("span", {}, "Use my phone"));
  $("#phone").hidden = !setup.phones;
  $("#send").append(icon("send"));
  $("#filter").append(...Object.entries({ "": "All queues", ...queues }).map(([value, label]) => h("option", { value }, label)));
  $("#filter").value = localStorage.getItem("desk-queue") in queues ? localStorage.getItem("desk-queue") : "";
  captions = new Captions({ assistant, caller: "Caller", [user.name]: YOU });
  steps = new Steps(setup);
  if (setup.phones && localStorage.getItem("desk-phone-on")) usePhone(localStorage.getItem("desk-phone"));
  desk = stayConnected("/desk", FROM_DESK);
}

$("#ring").onclick = toggleBell;
$("#phone").onclick = togglePhone;
$("#filter").onchange = () => filterBy($("#filter").value);
$("#microphone").onclick = () => attempt(toggleMicrophone, $("#microphone"));
$("#say").onsubmit = (event) => {
  event.preventDefault();
  const text = $("#message").value.trim(), connected = talk?.joined && !talk.asked;
  if (!text || (connected && desk.send("text", { text }))) $("#message").value = "";
  else toast("That wasn't sent, because the connection was lost. Try again in a moment.", "bad");
};
start();
