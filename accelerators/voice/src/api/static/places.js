/** Where things are. A single scenario has its pages at /, /desk and so on. With several, each has them under its own name, as in
 * /<scenario>/desk. */

import { h } from "./dom.js";

const BASE = location.pathname.replace(/\/[^/]*$/, "");

/** The test user that somebody works as in a demo. It's in every address, so two tabs can be two people. */
export const AS = new URLSearchParams(location.search).get("as");

/** This page, whatever scenario it belongs to: "/desk". */
export const PAGE = location.pathname.slice(BASE.length);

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
