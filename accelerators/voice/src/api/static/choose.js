/** Where callers come in when several businesses take calls here. */

import { api } from "./api.js";
import { $, button, h, icon } from "./dom.js";

try {
  const companies = await api("GET", "/companies");
  $("#centers").append(...companies.map(({ path, company, industry, title, summary, assistant }) => h("li", { class: "panel center" },
    h("div", { class: "top" }, h("h3", {}, company), h("span", { class: "tag" }, industry)),
    h("p", {}, h("b", {}, title), h("br"), summary),
    h("a", { class: "btn primary", href: `${path}/` }, icon("phone"), `Call ${assistant}`))));
} catch (error) {
  $("main").replaceChildren(h("section", { class: "broken" }, h("p", {}, error.message),
    button("Try again", () => location.reload(), { look: "primary" })));
}
