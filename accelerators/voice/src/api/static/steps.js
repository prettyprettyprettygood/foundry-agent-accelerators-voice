/** Turns the audit log and the assistant's tool calls into steps a person can follow. */

import { readable } from "./captions.js";
import { clock, grouped, h, language, words } from "./dom.js";

const OUTCOME = {
  allow: ["Allowed by policy", "ok"],
  human: ["Needs an associate", "warn"],
  refuse: ["Not allowed by policy", "bad"],
};

const said = (text) => (text ? `: “${readable(text)}”` : ".");
const NOT_A_YES = {
  unclear: (d) => `The answer wasn't a clear yes${said(d.caller_said)}`,
  early: () => "The caller answered before hearing all of it.",
  not_read: (d) => `It wasn't read back word for word, or something interrupted it${said(d.assistant_said)}`,
  moved_on: () => "Something else was said after the read-back, so the yes could have been about that.",
  more: (d) => `There was more than a yes in the answer${said(d.caller_said)}`,
  other_language: () => "In another language than the call center's own, only the button counts.",
};

const NOT_REACHED = {
  busy: "It was busy.",
  declined: "The call was declined.",
  "no answer": "Nobody picked up.",
  "didn't ring": "It didn't ring.",
  offline: "It isn't connected to the phone service.",
  unknown: "No phone is signed in with that address.",
  refused: "The phone service turned the call down.",
  "not encrypted": "It doesn't accept our encryption.",
  unreachable: "The phone service can't be reached.",
  "wrong number": "The number can't be called.",
  "not taken": "Somebody picked up, or a mailbox, but nobody pressed 1.",
  "the caller's own": "It's the phone that the caller is on.",
  "in use": "It's in use for another caller.",
  paused: "It has rung too often for nothing, so it doesn't ring for a while.",
  lost: "The connection was lost.",
};

/** For each audit event: title, note and tone. `names` has the assistant's name, and turns IDs into labels. */
const EVENTS = {
  call_started: (d) => ["Call started", d.channel === "phone" ? "By phone" : "In the browser"],
  code_requested: () => ["Asked for the code", "It's typed on a keypad. The assistant never sees it.", "ai"],
  spoken_code_ignored: () => ["Ignored a code said out loud", "Codes only count when they're typed.", "warn"],
  keypad_closed: () => ["Closed the keypad", "", "warn"],
  language_changed: (d) => [`Went on in ${language(d.language)}`, "", "ai"],
  verified: (d) => ["Caller verified", `${d.account}, ${d.method}`, "ok"],
  verification_failed: (d) => ["Wrong code", d.locked ? "The account is locked for 30 minutes."
    : `${d.attempts_left} ${d.attempts_left === 1 ? "attempt" : "attempts"} left`, "bad"],
  customer_deleted: () => ["The customer was deleted", "The caller isn't verified anymore.", "warn"],
  policy_searched: (d) => [d.sections.length ? "Looked up the policy" : "Found no policy for this", d.question, "ai", d.sections],
  records_read: (d) => ["Read the caller's records", d.records.join(", "), "ai"],
  earlier_calls_read: ({ calls }) => ["Read what they called about before", calls.length > 1 ? `Their last ${calls.length} calls` : "Their last call", "ai"],
  record_not_found: (d) => ["Couldn't find a record", d.record, "warn"],
  details_asked: (d, names) => ["Asked for a missing detail", names.action(d.action), "ai"],
  asked_again: (d, names) => ["Asked again", `${names.action(d.action)}, ${d.record}`, "ai"],
  action_proposed: (d, names) => [`${OUTCOME[d.outcome][0]}: ${names.action(d.action)}`, `${d.record}. ${d.reason}`,
    OUTCOME[d.outcome][1], d.policy],
  confirmation_rejected: (d) => ["Didn't take that as a yes", NOT_A_YES[d.why](d), "warn"],
  action_declined: (d) => [d.method === "discarded" ? "Discarded the request" : "The caller said no", "Nothing was changed."],
  recheck_blocked: (d) => ["Stopped at the last check", d.reason, "bad"],
  action_completed: (d, names) => [`${d.exception ? "Exception to policy" : "Done"}: ${names.action(d.action)}`,
    [`${d.record}, reference ${grouped(d.reference)}`, d.note].filter(Boolean).join(". "), d.exception ? "warn" : "ok"],
  handoff_requested: (d, names) => (d.reason === "supervisor" ? ["Stepped in", "", "warn"]
    : ["Asked for an associate", [names.reason(d.reason), d.call_back && "They'd rather be called back"].filter(Boolean).join(". "), "warn"]),
  callback_requested: () => ["Would rather be called back", "", "warn"],
  handoff_updated: () => ["Added something to the request", "", "warn"],
  transfer_failed: () => ["The transfer didn't work", "The caller gets a call back.", "warn"],
  moved_to_callback: () => ["Moved to callbacks", "", "warn"],
  caller_left: () => ["The caller hung up while waiting", "", "warn"],
  ticket_claimed: () => ["Took the call", "", "ok"],
  ticket_released: () => ["Put the call back in the queue", "", "warn"],
  ticket_resolved: (d, names) => [`Finished: ${names.resolution(d.resolution)}`, d.note, "ok"],
  phone_answered: () => ["Answered on the phone", "", "ok"],
  phone_not_answered: (d) => ["Couldn't be reached on the phone", NOT_REACHED[d.why], "warn"],
  phone_lost: () => ["Lost the connection on the phone", "", "bad"],
  call_watched: () => ["Started reading along"],
  scores_checked: ({ completed, sentiment, note }) => {
    const answers = [completed !== null && `Task completed: ${completed ? "yes" : "no"}`, sentiment !== null && `Sentiment: ${sentiment} of 5`].filter(Boolean);
    return [answers.length ? "Checked the scores" : "Went back to the model's scores", [...answers, note].filter(Boolean).join(". ")];
  },
  stray_call_closed: () => ["Closed a duplicate call record"],
  reconnected: (d) => ["The caller's connection broke", `They were back ${d.seconds > 1 ? `after ${d.seconds} seconds` : "at once"}.`, "warn"],
  wrapped_up: (d, names) => [`${names.assistant} wrapped up`, words(d.outcome), "ai"],
  call_ended: (d) => ["Call ended", words(d.reason)],
  tool_refused: (d) => [`Refused ${d.tool}`, words(d.code), "warn"],
  tool_error: (d) => [`${d.tool} failed`, "The caller was offered an associate.", "bad"],
};

export class Steps {
  /** Takes a page's setup: what the assistant is called, and the labels of actions, reasons and resolutions by ID. */
  constructor({ assistant, actions, reasons, resolutions }) {
    const names = (labels = {}) => (id) => labels[id]?.label ?? labels[id] ?? words(id);
    this.names = { assistant, action: names(actions), reason: names(reasons), resolution: names(resolutions) };
    this.element = h("ol", { class: "steps" });
    this.started = null;  // when the call began, by the server's clock
  }

  add(event) {
    this.element.append(event.type === "tool" ? this.toolCall(event) : this.step(event));
  }

  replace(events, started) {
    this.started = started;
    this.element.replaceChildren();
    events.forEach((event) => this.add(event));
  }

  step({ at, actor, event, detail }) {
    const [title, note, tone, sections = []] = EVENTS[event]?.(detail, this.names) ?? [words(event)];
    const who = { ai: this.names.assistant, caller: "Caller", system: "" }[actor] ?? actor.split(":")[1];
    return h("li", { class: "step", data: { tone: tone ?? "" } },
      h("div", { class: "top" }, h("b", {}, title), h("span", { class: "who" }, who), this.time(at)),
      note && h("p", { class: "note" }, note), sections.map((section) => h("span", { class: "tag vio" }, section)));
  }

  /** How far into the call it happened. The full time is in the tooltip. */
  time(at) {
    this.started ??= at;
    return h("time", { class: "when", datetime: at, title: new Date(at).toLocaleString() }, clock((new Date(at) - new Date(this.started)) / 1000));
  }

  toolCall({ tool, status, milliseconds, arguments: input, result }) {
    return h("li", { class: "step", data: { tone: "tool" } }, h("details", {},
      h("summary", {}, h("code", {}, tool), h("span", { class: "grow" }, status === "ok" ? "OK" : words(status)), h("span", {}, `${Math.round(milliseconds)} ms`)),
      h("pre", { tabindex: 0, role: "region", "aria-label": `${tool}, arguments and result` }, JSON.stringify({ arguments: input, result }, null, 2))));
  }
}
