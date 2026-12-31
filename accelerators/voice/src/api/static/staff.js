/** What the pages for staff share: live updates, times that keep counting, numbers in words, and readable records. */

import { api, connect } from "./api.js";
import { readable } from "./captions.js";
import { $, ask, clock, grouped, h, toast, words } from "./dom.js";
import { pageLinks } from "./pages.js";
import { PAGE } from "./places.js";

const CONNECT_AGAIN = 4000;  // the API checks our role again now and then, which isn't worth a warning

/** Says at the top of the page who works here, and links to what else they may open. */
export function introduce({ user, company }) {
  $("#who").textContent = `${user.name}${user.tester ? " (test user)" : ""}, ${company}`;
  pageLinks(user.roles);
}

/** Keeps a socket for staff open. `on.opened` runs after every connection, so that's the place to load everything. */
export function stayConnected(path, on) {
  let socket, wait = 1000;
  const open = () => {
    socket = connect(path, {
      ...on,
      opened: () => {
        wait = 1000;
        $("#offline").hidden = true;
        on.opened();
      },
      closed: (code) => {
        const planned = code === CONNECT_AGAIN;
        $("#offline").hidden = planned;
        setTimeout(async () => {
          // Goes to the sign-in page if that's why the socket closed. Without the role, the page says so when it reloads.
          await api("GET", PAGE).catch((error) => error.status === 403 && location.reload());
          open();
        }, planned ? 0 : wait);
        if (!planned) wait = Math.min(wait * 2, 15000);
      },
    });
  };
  open();
  return { send: (type, fields) => socket.send(type, fields), audio: (pcm) => socket.audio(pcm), ready: () => socket.ready() };
}

const FOR_NOW = [undefined, 401, 429];  // no answer, signed out, or too much at once: like every error of the server, worth another try

/** Runs `work` once after a burst of events instead of once for each, and again until it works. Otherwise a caller who rang during a
 * hiccup would stay invisible. It only complains once, and not about what the top of the page already says. */
export function soon(work, wait = 150) {
  let timer, pause = 0;
  const run = (after) => {
    clearTimeout(timer);
    const now = timer = setTimeout(async () => {
      try {
        await work();
        pause = 0;
      } catch (error) {
        const { name, message, status } = error;
        if (name !== "Error") console.error(error);  // a fault of ours: requests that fail throw plain errors
        if (status && status !== 401 && !pause) toast(message, "bad");
        pause = FOR_NOW.includes(status) || status >= 500 ? Math.min(Math.max(1000, pause * 2), 15000) : 0;
        if (pause && timer === now) run(pause);  // unless something newer happened meanwhile
      }
    }, after);
  };
  return (after = wait) => run(after);
}

/** Answers can overtake each other. This passes on the newest one, and null for any that comes after a newer one. */
export function newest() {
  let asked = 0, shown = 0;
  return async (request) => {
    const turn = ++asked, answer = await request;
    if (turn < shown) return null;
    shown = turn;
    return answer;
  };
}

/** How long ago something happened. It keeps counting, and turns red when `due` has passed. */
export function ago(iso, due) {
  const time = h("time", { class: "ago", datetime: iso, title: new Date(iso).toLocaleString(), data: { since: iso, ...(due && { due }) } });
  count(time);
  return time;
}

function count(time) {
  const { since, due } = time.dataset, now = Date.now();
  time.textContent = clock((now - new Date(since)) / 1000);
  time.classList.toggle("late", due !== undefined && now > new Date(due));
}
setInterval(() => document.querySelectorAll("[data-since]").forEach(count), 1000);

export const percent = (part, whole) => (whole ? `${Math.round((100 * part) / whole)}%` : "–");
export const counted = (number, thing) => `${number.toLocaleString("en-US")} ${thing}${number === 1 ? "" : "s"}`;
export const seconds = (milliseconds) => `${(milliseconds / 1000).toFixed(1)} s`;
export const day = (iso, timeZone) => new Date(iso).toLocaleDateString("en-US", { month: "short", day: "numeric", timeZone });
export const time = (iso, timeZone) => new Date(iso).toLocaleTimeString("en-US", { timeStyle: "short", timeZone });
/** In two parts, because browsers disagree on what comes between them: a comma, or "at". */
export const moment = (iso, timeZone) => `${day(iso, timeZone)}, ${time(iso, timeZone)}`;

/** Numbers at a glance: `[label, value, notes]`. Notes that don't apply are false. */
export const tiles = (all) => all.map(([label, value, notes]) => h("div", {}, h("dt", {}, label), h("dd", {}, value),
  h("dd", { class: "mute small" }, notes.filter(Boolean).join(", "))));

/** `[label, count]` pairs as bars, the first one being the longest. */
export const bars = (all) => h("ul", { class: "bars" }, all.map(([label, count]) => {
  const fill = h("i");
  fill.style.width = `${(100 * count) / all[0][1]}%`;
  return h("li", {}, h("span", {}, label), h("b", {}, count), h("span", { class: "bar", "aria-hidden": "true" }, fill));
}));

/** What's known about one call. Facts that don't apply are false. */
export const known = (all) => h("dl", { class: "facts" }, Object.entries(all).filter(([, value]) => value)
  .map(([label, value]) => [h("dt", {}, label), h("dd", {}, value)]));

export const and = new Intl.ListFormat("en-US");
export const MONEY = " in dollars";
export const dollars = (amount) => new Intl.NumberFormat("en-US", { style: "currency", currency: "USD" }).format(amount);
export const amount = (value, unit) => (unit === "USD" ? dollars(value) : `${value} ${unit ?? ""}`.trim());
/** Who decides about a change that the assistant wants to make. */
export const MODES = { autonomous: "On its own", assist: "With approval" };
export const date = (iso) => new Date(`${iso}T00:00`).toLocaleDateString("en-US", { dateStyle: "medium" });
export const dateAndTime = (iso) => `${date(iso.slice(0, 10))}, ${time(iso)}`;

function readableFact(label, value) {
  if (Array.isArray(value)) return value.map((each) => (each.name ? `${each.name} (${dollars(each.price)})` : words(each))).join(", ") || "None";
  if (typeof value === "number" && label.endsWith(MONEY)) return dollars(value);
  if (/^\d{4}-\d\d-\d\d$/.test(value)) return date(value);
  if (/^\d{4}-\d\d-\d\dT\d\d:\d\d(:\d\d)?$/.test(value)) return dateAndTime(value);
  return /^[a-z_]+$/.test(value) ? words(value) : String(value);
}

const STATUS = {
  awaiting_confirmation: ["Waiting for the caller's yes", "warn"],
  needs_associate: ["Needs an associate's approval", "warn"],
  not_eligible: ["Not allowed by policy", "bad"],
  executed: ["Done", "ok"],
  declined: ["The caller said no", ""],
  expired: ["Never confirmed", ""],
};
const READY = ["awaiting_confirmation", "needs_associate", "not_eligible", "expired"];

/** What was asked for on a call, the newest first. `todo` returns what this page offers for one that isn't settled. */
export function requests(proposals, call, assistant, todo = () => null) {
  const shown = proposals.filter((proposal) => proposal.status in STATUS).reverse();
  return shown.length > 0 && [h("h3", {}, "Requests"),
    shown.some((proposal) => proposal.asked_by === "ai") && h("p", { class: "mute small" },
      `${assistant}, an AI model, filled in what the caller wants. The decisions come from your policy.`),
    shown.map((proposal) => request(proposal, call, todo))];
}

/** Where a request stands: `[status, what that means, tone]`. Once a call is over, nobody can say yes anymore. */
export function standing({ status, by, final, expires_at }, call) {
  const late = status === "awaiting_confirmation" && (call.status === "ended" || new Date(expires_at) < new Date());
  const now = late ? "expired" : status, person = by?.split(":")[1];
  const [state, tone] = now === "not_eligible" && final ? ["Not possible", ""] : now === "declined" && person ? ["Discarded", ""] : STATUS[now];
  return [now, person ? `${state} by ${person}` : state, tone];
}

/** How a call went, in a few words, with a tone. */
export function result({ status, handoff, outcome }, { assistant, resolutions }) {
  if (handoff && handoff.status !== "resolved") return [{ waiting: "Waiting for an associate", active: `With ${handoff.claimed_by?.name}`,
    callback: "To be called back" }[handoff.status], "warn"];
  if (handoff) return [`${resolutions[handoff.resolution]}${handoff.claimed_by ? `, ${handoff.claimed_by.name}` : ""}`,
    ["completed", "called_back"].includes(handoff.resolution) ? "ok" : ""];
  if (status === "active") return [`With ${assistant}`, "vio"];
  return { resolved: [`Resolved by ${assistant}`, "ok"], partly_resolved: ["Partly resolved", "warn"], not_resolved: ["Not resolved", "bad"] }[outcome]
    ?? ["Not wrapped up", ""];
}

function request(proposal, call, todo) {
  const { label, read_back, notes, reason, policy, reference, evidence } = proposal, [status, state, tone] = standing(proposal, call);
  return h("article", { class: "item", data: { tone } },
    h("div", { class: "top" }, h("b", {}, label), h("span", { class: `tag ${tone}` }, state)),
    h("p", {}, `“${readable(read_back)}”`),
    Object.entries(notes).map(([name, note]) => h("p", {}, `${words(name)}: ${note}`)), h("p", { class: "mute" }, reason),
    h("div", { class: "tags" }, policy.map((section) => h("span", { class: "tag vio" }, section)),
      reference && h("span", { class: "tag" }, `Reference ${grouped(reference)}`)),
    evidence?.caller_said && h("p", { class: "mute small" }, `The caller said: “${readable(evidence.caller_said)}”`),
    evidence?.method === "reported by the assistant" && h("p", { class: "mute small" }, "The assistant reported the yes. The app couldn't check it."),
    READY.includes(status) && !proposal.final && todo(proposal));
}

export function resetSamples(then) {
  ask({
    title: "Put the sample data back?",
    text: "Records go back to how they were, callbacks are closed and locked accounts are open again. Calls, their logs and the settings stay.",
    submit: "Put it back",
    run: async () => {
      await api("POST", "/supervisor/reset", {});
      toast("The sample data is back.", "ok");
      then?.();
    },
  });
}

/** What a record says, the way a person would write it. */
export function facts(record) {
  return h("dl", { class: "facts" }, Object.entries(record).map(([label, value]) => [
    h("dt", {}, label.replace(MONEY, "")), h("dd", {}, readableFact(label, value))]));
}
