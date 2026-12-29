/** Where things are. A single scenario has its pages at /, /desk and so on. With several, each has them under its own name, as in
 * /<scenario>/desk. */

import { $, h, icon } from "./dom.js";

const BASE = location.pathname.replace(/\/[^/]*$/, "");

/** The test user that somebody works as in a demo. It's in every address, so two tabs can be two people. */
export const AS = new URLSearchParams(location.search).get("as");

/** This page, whatever scenario it belongs to: "/desk". */
export const PAGE = location.pathname.slice(BASE.length);

const PAGES = [  // for staff, with the roles that may open them
  ["/desk", "Desk", "Associate", "Supervisor"],
  ["/supervisor", "Supervisor", "Supervisor"],
  ["/admin", "Admin", "Supervisor", "Admin"],
  ["/customers", "Customers", "Admin"],
  ["/assistant", "Assistant", "Supervisor", "Admin"],
];

/** The address of a page or an API route of this scenario, for the same person. */
export function address(path, as = AS, base = BASE) {
  const url = new URL(base + path, location.origin);
  if (as) url.searchParams.set("as", as);
  return url;
}

/** Where to sign in, and then come back to a page. */
export const signInPage = ({ pathname, search } = location) =>
  `/.auth/login/aad?post_login_redirect_uri=${encodeURIComponent(pathname + search)}`;

/** A link to one of our pages. It opens in a tab of its own, because leaving a page ends its call. */
export const link = (url, props, ...children) =>
  h("a", { href: url.href, target: `voice${url.pathname}${url.search}`, ...props }, ...children);

/** The pages for staff, and whether somebody with these roles may open them. */
export const staffPages = (roles) => PAGES.map(([path, name, ...needed]) => (
  { path, name, allowed: needed.some((role) => roles.includes(role)) }));

/** Links to the pages that this person may open, and to the start page. The customers of a single call center see none. The top bar of the desk
 * has no room for all of them, so the supervisor's and the admin's page have a link of their own to what the assistant can do. */
export function pageLinks(roles, demo = false) {
  const staff = staffPages(roles).filter(({ path, allowed }) => allowed && (path === PAGE || path !== "/assistant"));
  const pages = staff.length ? [{ path: "/", name: "Caller" }, ...staff] : [];
  const start = link(address("/start", AS, ""), { class: "pill", target: "voice/start", title: "Start page", "aria-label": "Start page" }, icon("home"));
  $("#links").replaceChildren(...(BASE || demo || staff.length ? [start] : []), ...pages.map(({ path, name }) => (
    link(address(path), { class: "pill", ...(path === PAGE && { target: "", "aria-current": "page" }) }, name))));
}
