/** The start page: who to be in a demo, and every call center that runs here. */

import { api } from "./api.js";
import { $, button, h, icon } from "./dom.js";
import { address, AS, link, PAGE, signInPage, staffPages } from "./places.js";

let setup, chosen;

const roleNames = (roles) => (roles.length ? roles.join(", ") : "No role");

/** What this person can open. A test user also gets the rest, because that's worth a try: those pages say who may see them. */
function center({ path: base, company, industry, title, summary, assistant }) {
  const pages = staffPages(chosen.roles).filter(({ allowed }) => allowed || chosen.id).map(({ path, name, allowed }) =>
    link(address(path, chosen.id, base), { class: `pill ${allowed ? "" : "locked"}` },
      !allowed && icon("lock"), name, !allowed && h("span", { class: "unseen" }, ", no access")));
  return h("li", { class: "panel center" },
    h("div", { class: "top" }, h("h3", {}, company), h("span", { class: "tag" }, industry)),
    h("p", {}, h("b", {}, title), h("br"), summary),
    h("div", { class: "row" },
      setup.takes_calls && link(address("/", chosen.id, base), { class: "btn primary" }, icon("phone"), `Call ${assistant}`),
      pages.length > 0 && h("nav", { class: "row", "aria-label": company }, pages)));
}

function choose(person) {
  chosen = person;
  history.replaceState(null, "", address(PAGE, chosen.id));
  $("#centers").replaceChildren(...setup.scenarios.map(center));
}

async function start() {
  try {
    setup = await api("GET", "/start");
  } catch (error) {
    $("main").replaceChildren(h("section", { class: "broken" }, h("p", {}, error.message),
      button("Try again", () => location.reload(), { look: "primary" })));
    return;
  }
  const { user, team, signs_in: signsIn, scenarios } = setup;
  const myself = { id: "", name: user?.name, roles: user?.roles ?? [], about: "You, with the roles you have here." };
  const everybody = [myself, ...team], asked = everybody.find(({ id }) => id === AS) ?? myself;
  window.name = "voice/start";  // where the links on the other pages lead
  if (scenarios.length === 1) $("h1").textContent = document.title = scenarios[0].company;
  $("#who").textContent = user ? `Signed in as ${user.name}` : "";
  if (signsIn) $("#links").append(h("a", { class: "pill", href: user ? "/.auth/logout" : signInPage() }, user ? "Sign out" : "Sign in"));
  if (user && !user.roles.length) $("#hint").textContent = "You can call. The pages for staff need a role, which you get from whoever runs this.";
  $("#people").hidden = !team.length;
  $("#people div").append(...everybody.map((person) => h("label", { class: "pick" },
    h("input", { type: "radio", name: "person", class: "unseen", checked: person === asked, onchange: () => choose(person) }),
    h("b", {}, person.name), h("span", { class: "mute" }, roleNames(person.roles)), h("span", {}, person.about))));
  choose(asked);
}

start();
