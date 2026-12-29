/** Where staff come in: every call center that runs here, with the pages they can open. In a demo, testers can work as somebody else. */

import { api } from "./api.js";
import { $, button, h, icon } from "./dom.js";
import { staffPages } from "./pages.js";
import { address, AS, link, PAGE } from "./places.js";

let setup;

const roleNames = (roles, none = "No role") => (roles.length ? roles.join(", ") : none);

/** Testers also get links to what they can't open as this person, because that's worth a try: those pages say who may see them. */
function center({ path: base, company, industry }, { id, roles }) {
  const pages = staffPages(roles).filter(({ allowed }) => allowed || setup.team.length);
  return h("li", { class: "panel center" },
    h("div", { class: "top" }, h("h3", {}, company), h("span", { class: "tag" }, industry)),
    h("ul", {}, pages.map(({ path, name, about, allowed }) => h("li", {},
      link(address(path, id, base), { class: `way ${allowed ? "" : "locked"}` },
        h("b", {}, name, !allowed && h("span", { class: "unseen" }, ", no access")), h("span", {}, about), icon(allowed ? "next" : "lock"))))));
}

function choose(person) {
  history.replaceState(null, "", address(PAGE, person.id));
  $("#centers").replaceChildren(...setup.scenarios.map((scenario) => center(scenario, person)));
}

function noRole() {
  $("#centers-title").textContent = "You don't have a role here yet";
  $("#centers").replaceWith(h("p", { class: "panel" }, "Whoever runs this call center can give you one in the Microsoft Entra admin center, "
    + "under Enterprise applications. Sign out and in again afterwards, because roles are only read when you sign in."));
}

/** How a tester sees a call from both sides. This page leads to the callers' page, and never the other way around. */
const bothSides = () => h("p", { class: "mute" }, "To see both sides of a call, ", link(address("/", "", ""), {}, "call as a customer"),
  " in another tab, ask for a person, and take the call at the desk. Wear headphones, or the two tabs will hear each other.");

async function start() {
  try {
    setup = await api("GET", "/staff");
  } catch (error) {
    $("main").replaceChildren(h("section", { class: "broken" }, h("p", {}, error.message),
      button("Try again", () => location.reload(), { look: "primary" })));
    return;
  }
  const { user, team, signs_in: signsIn, scenarios, takes_calls: takesCalls } = setup;
  const myself = { id: "", name: user.name, roles: user.roles, about: "You, with the roles you have here." };
  const everybody = [myself, ...team], asked = everybody.find(({ id }) => id === AS) ?? myself;
  window.name = "voice/staff";  // where the links on the other pages lead
  if (scenarios.length === 1) $("h1").textContent = document.title = scenarios[0].company;
  $("#who").textContent = signsIn ? `Signed in as ${user.name} (${roleNames(user.roles, "no role")})` : user.name;
  if (signsIn) $("#links").append(h("a", { class: "pill", href: "/.auth/logout" }, "Sign out"));
  if (!team.length && !staffPages(user.roles).some(({ allowed }) => allowed)) return noRole();
  $("#people").hidden = !team.length;
  $("#people div").append(...everybody.map((person) => h("label", { class: "pick" },
    h("input", { type: "radio", name: "person", class: "unseen", checked: person === asked, onchange: () => choose(person) }),
    h("b", {}, person.name), h("span", { class: "mute" }, roleNames(person.roles)), h("span", {}, person.about))));
  if (team.length && takesCalls) $("#centers").after(bothSides());
  choose(asked);
}

start();
