/** The caller's page: start a call, talk or type, enter the code, agree to changes, and read what everyone says. */

import { api } from "./api.js";
import { microphoneButton, Sound } from "./audio.js";
import { Captions, YOU } from "./captions.js";
import { Keypad, question, receipt } from "./cards.js";
import { $, attempt, button, clock, grouped, h, icon } from "./dom.js";
import { CallersLine } from "./line.js";
import { Orb } from "./orb.js";
import { Reader } from "./reader.js";
import { Steps } from "./steps.js";

const UNNOTICED = 2000;  // ms: most breaks of the connection are over by then, so nobody needs to hear of them
const page = $("main");
const precise = matchMedia("(pointer: fine)");  // a mouse, so there's most likely a keyboard as well

let setup;
let customer = null;  // the sample customer who is calling, in demos
let call = null;

class Call {
  status = { stage: "connecting", associate: null, on_the_line: false, assistant: false };
  sound = new Sound((pcm) => this.line.audio(pcm), () => this.report(), (samples) => this.line.send("played", { samples }));
  writing = false;    // the simulator is in the middle of a line
  shown = null;       // the assistant's last line that's complete
  working = false;    // an answer is on its way
  over = false;
  pressed = new Set();
  requests = new Map();  // the status we last heard of
  receipts = new Map();
  question = null;
  startedAt = Date.now();
  line = new CallersLine({
    audio: (pcm) => this.sound.play(pcm, this.status.stage === "associate"),
    flush: () => this.hush(),
    away: (away) => this.lost(away),
    closed: async () => {
      if (!this.line.call) await api("GET", "/config").catch(() => {});  // goes to the sign-in page if that's why
      this.finish("The connection was lost.", true);
    },
    ended: ({ text, aloud }) => this.finish(text, aloud),
    call: ({ started_at: started }) => { this.steps.started = started; },
    status: (status) => this.change(status),
    working: ({ on }) => { this.working = on; },
    caption: (line) => this.caption(line),
    notice: ({ text, aloud }) => {
      this.pressed.clear();
      this.note(text, aloud);
    },
    keypad: (keypad) => this.enter(keypad),
    proposal: ({ proposal }) => this.decide(proposal),
    behind: ({ event }) => this.explain(event),
  });

  /** `aloud` is the simulator's voice, which is the browser's own. */
  constructor(aloud) {
    this.reader = aloud ? new Reader() : null;
    this.captions = new Captions({ assistant: setup.assistant, caller: YOU });
    this.keypad = new Keypad({ onCode: (code) => this.press("code", { code }), onCancel: () => this.press("keypad_cancel") });
    this.steps = new Steps({ ...setup, ...setup.demo });
    $("#talk").before(this.captions.list, this.captions.spoken);
    $("#dock").replaceChildren(this.keypad.element);
    $("#steps").replaceChildren(this.steps.element);
  }

  // ---- starting and ending -------------------------------------------------------------------------------------------

  /** Must run straight from a click: browsers only let a page make sound, or ask for the microphone, after one. */
  async start(talking) {
    this.talking = talking;
    const opening = this.sound.open({ microphone: talking });  // also for those who type: an associate who joins may talk
    this.keepAwake();
    if (talking) await opening;
    if (this.over) return;
    this.line.open();
    this.report();
  }

  /** Whether to play the assistant. Not to callers who type, as long as they don't turn on the microphone. */
  get audible() {
    return this.sound.speaker !== null && (this.sound.microphone !== null || (setup.speaks && this.talking));
  }

  /** The call center needs to know what works here, and so does the associate: nobody should talk to someone who can't hear them. */
  report() {
    this.captions.announce = !this.audible;
    if (this.line.began) this.line.send("sound", { on: this.audible, hears: this.sound.speaker !== null, talks: this.sound.microphone !== null });
  }

  /** The browser lets go of this whenever the page isn't visible. */
  async keepAwake() {
    this.awake = await navigator.wakeLock?.request("screen").catch(() => null);
    if (this.over) this.awake?.release();
  }

  finish(text, aloud = false) {
    if (this.over) return;
    this.over = true;
    clearTimeout(this.worry);
    this.hush();
    if (aloud) this.read(text);
    this.keypad.hide();  // with whatever was typed into it
    this.sound.close();
    this.awake?.release();
    this.line.close();
    this.duration = (Date.now() - this.startedAt) / 1000;
    showEnd(text, [...this.receipts.values()]);
  }

  // ---- what the caller does --------------------------------------------------------------------------------------------

  /** For buttons. The same again within two seconds is a double click, unless a notice said meanwhile that it didn't work. */
  press(type, fields) {
    const what = JSON.stringify([type, fields]);
    if (this.pressed.has(what)) return;
    this.pressed.add(what);
    setTimeout(() => this.pressed.delete(what), 2000);
    this.line.send(type, fields);
  }

  hangUp() {
    this.line.send("hang_up");
    setTimeout(() => this.finish("The call has ended."), this.line.began ? 2000 : 0);  // in case nobody answers
  }

  async toggleMicrophone() {
    if (this.sound.microphone) this.sound.toggleMute();
    else await this.sound.open({ microphone: true });
  }

  // ---- what the call center sends --------------------------------------------------------------------------------------

  change(status) {
    const before = this.status;
    this.status = status;
    if (status.stage === "associate" && before.stage !== "associate") this.hush();
    if (status.on_the_line && !before.on_the_line) this.captions.note(`${status.associate ?? "An associate"} joined the call.`);
  }

  caption(line) {
    this.captions.show(line);
    if (line.speaker !== "assistant") return;
    this.writing = !line.final;
    if (line.final && !line.cut) this.shown = line.id;
    this.reader?.follow(line);
  }

  /** The connection broke, or it's back. */
  lost(away) {
    clearTimeout(this.worry);
    if (away) this.worry = setTimeout(() => {
      this.worried = true;
      this.note("The connection was lost. We're trying to get you back.", true);
    }, UNNOTICED);
    else if (this.worried) {
      this.worried = false;
      Reader.stop();  // from here on, the assistant talks again
      this.note("You're connected again.");
    }
  }

  hush() {
    this.sound.flush();
    Reader.stop();
  }

  /** `aloud` is for what nobody on the line can say. */
  note(text, aloud = false) {
    if (aloud && this.read(text)) this.captions.insert(h("p", { class: "event" }, text));  // a screen reader needn't say it as well
    else this.captions.note(text);
  }

  /** For callers who listen: they may not be looking. Returns whether it could. */
  read(text) {
    return (this.reader !== null || this.audible) && Reader.say(text);
  }

  enter({ open, account, error }) {
    if (error) this.pressed.clear();  // the same code again is a new attempt
    if (open) {
      const digits = (text) => text.replaceAll("-", "");
      const sample = setup.demo?.callers.find((each) => account && digits(each.id) === account);
      if (account && customer) this.hint = this.help(sample);
      this.keypad.show({ account: sample?.id ?? account, error, hint: this.hint });
    } else {
      if (error) this.captions.note(error);
      if (this.keypad.hide()) focusOnTalking();
    }
    refresh();
  }

  /** Only demos can: with the sample caller's code, or with a number they know. */
  help(sample) {
    const look = { look: "small quiet" };
    if (sample) return button(`Fill in the sample code ${sample.code}`, () => this.keypad.type(sample.code), look);
    return h("div", { class: "row" }, h("span", { class: "mute" }, "This demo doesn't know that number."),
      button(`Say ${customer.id} instead`, () => this.press("text", { text: introduction(), seen: this.shown }), look));
  }

  decide(proposal) {
    const { id, status, label } = proposal;
    if (this.requests.get(id) === status) return;  // after a hiccup we hear everything again
    this.requests.set(id, status);
    if (status === "awaiting_confirmation") {
      this.question?.remove();
      this.question = question(proposal, (kind) => {
        focusOnTalking();
        this.press(kind, { proposal_id: id });
      });
      this.question.dataset.id = id;
      $("#dock").append(this.question);
    } else if (this.question?.dataset.id === id) {
      const focused = this.question.contains(document.activeElement);
      this.question.remove();
      this.question = null;
      if (focused) focusOnTalking();
    }
    if (status === "executed") {
      this.receipts.set(id, proposal);
      this.captions.insert(receipt(proposal));
      this.captions.say(`${label}: done. Reference ${grouped(proposal.reference)}`);
    }
    if (status === "needs_associate") this.captions.note(`An associate has to approve this: ${label}`);
    refresh();
  }

  explain(event) {
    const steps = $("#steps"), following = steps.scrollHeight - steps.scrollTop - steps.clientHeight < 80;
    this.steps.add(event);
    if (following) steps.scrollTop = steps.scrollHeight;
    if (event.event === "verified") $("#chips .account")?.remove();
  }

  // ---- who has the floor -----------------------------------------------------------------------------------------------

  get speaking() {
    return this.sound.playing || this.writing || (this.reader?.speaking ?? false);
  }

  /** The orb's color, and the words under it. */
  floor() {
    const { stage, associate, on_the_line: here } = this.status;
    if (this.line.away) return ["think", "Reconnecting"];
    if (stage === "associate") return here ? ["person", `You're talking with ${associate ?? "an associate"}`] : ["wait", `${associate ?? "An associate"} is joining the call`];
    if (this.speaking) return ["speak", `${setup.assistant} is speaking`];
    if (this.working) return ["think", "One moment"];
    if (this.keypad.open) return ["listen", "Enter your code"];
    if (stage === "waiting") return ["wait", "An associate is on the way"];
    if (stage === "connecting") return ["think", this.line.began ? "Connecting" : "Allow the microphone to start"];
    if (!this.sound.microphone) return ["listen", "Your turn"];
    return ["listen", this.sound.muted ? "You're muted" : "Listening"];
  }

  /** What moves the orb. The simulator has no sound to measure, so it gets a made-up level. */
  level() {
    if (this.writing && !this.sound.playing) return 0.3 + 0.2 * Math.sin(performance.now() / 90) * Math.sin(performance.now() / 370);
    return this.sound.level();
  }
}

// ---- the page around a call --------------------------------------------------------------------------------------------

/** Put the cursor where the caller goes on: the text box if they type, otherwise the microphone button. On a phone, the text box would
 * bring up a keyboard that covers half the page. */
function focusOnTalking() {
  if (!call.sound.microphone && precise.matches) $("#message").focus();
  else ($("#microphone").hidden ? $("#state") : $("#microphone")).focus();
}

/** Shows or hides a part of the page. The focus never stays behind on something that's gone. */
function toggle(element, shown) {
  const used = !shown && element.contains(document.activeElement);
  element.hidden = !shown;
  if (used) focusOnTalking();
}

/** Takes the last call off the page. */
function clear() {
  call?.captions.list.remove();
  call?.captions.spoken.remove();
  Reader.stop();
}

async function begin(talking) {
  clear();
  call = new Call(!setup.speaks && $("#aloud input").checked);
  view("call");
  $("#microphone").disabled = false;  // the browser may still be asking about the last call's
  fillChips();
  refresh();
  await call.start(talking);
  if (!call.over) focusOnTalking();
}

/** Where several businesses take calls, a link leads to the others, except during a call: leaving the page would end it. */
function view(name) {
  page.dataset.view = name;
  $("#others").hidden = name === "call" || location.pathname === "/";
}

function showIdle() {
  clear();
  call = null;
  view("idle");
  $("#state").textContent = `Talk to ${setup.assistant}`;
  $("#steps").replaceChildren(story);
}

function showEnd(text, receipts) {
  view("ended");
  $("#ended").replaceChildren(h("p", {}, text), ...receipts.map(receipt), h("div", { class: "row" },
    button("Call again", () => begin(call.talking), { look: "primary", shape: "phone" }),
    button("Back", () => {
      showIdle();
      $("#start").focus();
    })));
  refresh();
  $("#state").focus();
}

/** `seen` is the last line that this can be an answer to. A yes doesn't count for anything that came later. */
function say(text, seen) {
  if (text.trim()) call.line.send("text", { text: text.trim(), seen });
}

/** The sample customer says which account is theirs. */
function introduction() {
  const number = setup.account.label.replace(/^[A-Z](?=[a-z])/, (letter) => letter.toLowerCase());
  return `My ${number} is ${customer.id}`;
}

/** In demos, one click says something worth trying as this customer. */
function fillChips() {
  const lines = customer ? [introduction(), ...customer.try, ...setup.demo.suggestions] : [];
  $("#chips").replaceChildren(...lines.map((line) => {
    const chip = h("button", { type: "button", class: line === lines[0] ? "pill account" : "pill", onclick: () => {
      say(line, call.shown);
      chip.remove();
      focusOnTalking();
    } }, line);
    return chip;
  }));
}

function round(element, shape, label, extra = "") {
  const key = `${shape} ${label}`;
  if (element.dataset.shows === key) return;
  element.dataset.shows = key;
  element.replaceChildren(h("span", { class: extra }, icon(shape)), label);
}

/** Runs a few times a second during a call. Everything that depends on more than one message is worked out here. */
function refresh() {
  if (!call) return;
  const [mood, words] = call.over ? ["over", "Call ended"] : call.floor();
  orb.mood = mood;
  if ($("#state").textContent !== words) $("#state").textContent = words;
  $("#timer").textContent = clock(call.over ? call.duration : (Date.now() - call.startedAt) / 1000);

  const people = call.status.stage === "associate";
  const { shape, label } = microphoneButton(call.sound);
  toggle($("#microphone"), setup.speaks || people || call.sound.microphone !== null);
  round($("#microphone"), shape, label, people && !call.sound.microphone ? "wanted" : call.sound.muted ? "on" : "");
  toggle($("#person"), ["connecting", "assistant"].includes(call.status.stage));
  toggle($("#chips"), call.status.stage === "assistant" && !call.keypad.open && call.question === null);
}

async function open() {
  try {
    setup = await api("GET", "/config");
  } catch (error) {
    page.replaceChildren(h("section", { class: "panel broken" }, h("p", {}, error.message),
      button("Try again", () => location.reload(), { look: "primary" })));
    page.dataset.view = "broken";
    return;
  }
  const { company, title, assistant, summary, speaks, demo, phone_number: phone } = setup;
  document.title = `${company}: talk to ${assistant}`;
  $("#company").textContent = company;
  $("#title").textContent = title;
  $("#summary").textContent = summary;
  $("#start").prepend(icon("phone"));
  $("#start-typing").prepend(icon("keyboard"));
  $("#start-typing").hidden = !speaks;
  $("#send").append(icon("send"));
  round($("#person"), "person", "Talk to a person");
  round($("#hang-up"), "hangUp", "Hang up", "end");
  if (phone) Object.assign($("#phone a"), { href: `tel:${phone}`, textContent: phone });
  $("#phone").hidden = !phone;
  $("#disclosure").textContent = [
    `${assistant} is an AI assistant, not a person. An associate can join the call, and a supervisor can read along.`,
    setup.keeps_words ? "Your voice isn't recorded, but what is said is kept in writing." : "The call isn't recorded.",
    setup.scores_calls && "Later, an AI model can read it to judge how well we helped you.",
    setup.remembers_callers && `Once you've proved who you are, ${assistant} sees what you called about before.`,
  ].filter(Boolean).join(" ");
  $("#simulated").hidden = speaks;
  const offer = () => { $("#aloud").hidden = !Reader.voice() || speaks; };
  window.speechSynthesis?.addEventListener("voiceschanged", offer);
  offer();  // browsers only load their voices once somebody asks for them
  if (demo) offerCustomers(demo.callers);
  $("#to-behind").hidden = !demo;
  showIdle();
}

function offerCustomers(callers) {
  [customer] = callers;
  $("#callers").hidden = false;
  $("#callers div").replaceChildren(...callers.map((each) => h("label", { class: "pick" },
    h("input", { type: "radio", name: "customer", class: "unseen", checked: each === customer, onchange: () => { customer = each; } }),
    h("b", {}, each.name), h("span", { class: "mute" }, each.id), h("span", {}, each.about))));
}

/** What the assistant and the API do meanwhile. It's only there in demos, and only for those who ask, so the page stays a caller's. */
$("#to-behind").onclick = () => {
  const opens = $("#behind").hidden;
  $("#behind").hidden = !opens;
  $("#to-behind").setAttribute("aria-expanded", opens);
  document.body.toggleAttribute("data-behind", opens);
};
const story = $("#story");
const orb = new Orb($("#orb"), () => (call && !call.over ? call.level() : 0));
$("#start").onclick = () => begin(setup.speaks);
$("#start-typing").onclick = () => begin(false);
$("#microphone").onclick = () => attempt(() => call.toggleMicrophone(), $("#microphone"));
$("#person").onclick = () => call.press("person");
$("#hang-up").onclick = () => call.hangUp();

/** A question can appear while the caller is typing, or just before they press Enter. What they write is no answer to that one. */
let draft = "", seen = null;
$("#message").oninput = ({ target }) => {
  if (!draft) seen = call.shown;
  draft = target.value;
};
$("#write").onsubmit = (event) => {
  event.preventDefault();
  say($("#message").value, seen);
  $("#message").value = draft = "";
};

/** The second half of a double click lands on whatever has taken the button's place: after "Call again", that's "Talk to a person". */
let clicked = null;
document.addEventListener("click", (event) => {
  const { detail, timeStamp: at, clientX: x, clientY: y } = event, { view } = page.dataset;
  if (detail === 0) return;  // a key was pressed
  if (clicked && clicked.view !== view && at - clicked.at < 500 && Math.hypot(x - clicked.x, y - clicked.y) < 10) {
    event.stopPropagation();
    event.preventDefault();
  } else clicked = { view, at, x, y };
}, true);

document.addEventListener("visibilitychange", () => {
  if (!document.hidden && call && !call.over) call.keepAwake();
});
addEventListener("pagehide", () => call?.finish("The call has ended."));  // or the call center would wait for this page to come back
setInterval(refresh, 150);
open();
