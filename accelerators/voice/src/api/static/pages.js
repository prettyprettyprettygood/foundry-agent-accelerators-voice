/** The pages for staff: who may open them, and the links from one to the other. The callers' pages never load this. */

import { $, h, icon } from "./dom.js";
import { address, AS, link, PAGE } from "./places.js";

const PAGES = [  // with the roles that may open them
  ["/desk", "Desk", "Take calls the assistant hands over", "Associate", "Supervisor"],
  ["/supervisor", "Supervisor", "Live calls, settings and call history", "Supervisor"],
  ["/admin", "Admin", "All calls in numbers, with their cost", "Supervisor", "Admin"],
  ["/customers", "Customers", "Customers, their records and codes", "Admin"],
  ["/assistant", "Assistant", "What it can do, and under which rules", "Supervisor", "Admin"],
];

/** All of them, and whether somebody with these roles may open each. */
export const staffPages = (roles) => PAGES.map(([path, name, about, ...needed]) => (
  { path, name, about, allowed: needed.some((role) => roles.includes(role)) }));

/** Fills the top bar with links to the start page and to what this person may open. */
export function pageLinks(roles) {
  const start = link(address("/staff", AS, ""), { class: "pill", target: "voice/staff", title: "Start page", "aria-label": "Start page" }, icon("home"));
  $("#links").replaceChildren(start, ...staffPages(roles).filter(({ allowed }) => allowed).map(({ path, name }) => (
    link(address(path), { class: "pill", ...(path === PAGE && { target: "", "aria-current": "page" }) }, name))));
}
