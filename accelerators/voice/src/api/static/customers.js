/** The customers page: who can call, and what the call center knows about them. The assistant works with what's changed here from its next
 * question on. */

import { api } from "./api.js";
import { readable } from "./captions.js";
import { $, ask, attempt, button, h, show, toast, words } from "./dom.js";
import { fill, written } from "./forms.js";
import { counted, introduce, moment, newest, resetSamples, soon } from "./staff.js";

const EVERY = 15000;

let setup;
let person = "customer";  // what this company calls them
let found = null;     // the list on the left
let changes = null;   // the last ones, to anybody
let chosen = null;    // the number of who's on the screen
let opened = null;    // and what's known about them

const newestList = newest(), newestCustomer = newest(), newestChanges = newest();

// ---- what's here -----------------------------------------------------------------------------------------------------

async function search() {
  found = await newestList(api("POST", "/customers/search", { search: $("#search").value })) ?? found;
  renderList();
}

async function load() {
  if (!chosen) {
    changes = await newestChanges(api("GET", "/customers/changes")) ?? changes;
    return render();
  }
  const number = chosen;
  try {
    update(await newestCustomer(api("POST", "/customers/open", { number })));
  } catch (error) {
    if (error.status !== 404 || chosen !== number) throw error;
    toast(error.message, "bad");
    choose(null);
  }
}

const searchSoon = soon(search, 250), loadSoon = soon(load);

/** Shows fresh details, unless somebody else was chosen while they were on their way. */
function update(fresh) {
  if (fresh?.customer.id !== chosen) return;
  opened = fresh;
  render();
}

function choose(number) {
  chosen = number;
  opened = null;
  renderList();
  render();
  if (number) $("#one").scrollIntoView();  // on a small screen it's below the list
  loadSoon(0);
  if (!number) searchSoon(0);
}

/** Runs what the admin decided. The answer replaces everything that is still on its way, because that may be older. */
async function decide(request) {
  try {
    const fresh = await request;
    update(await newestCustomer(fresh));
    searchSoon(0);
    return fresh;
  } catch (error) {
    if (error.status === 409) loadSoon(0);  // so what somebody else changed is on the page when the dialog closes
    throw error;
  }
}

// ---- the list --------------------------------------------------------------------------------------------------------

function renderList() {
  if (!found) return;  // the first search didn't work, and there will be another one
  const { everyone, found: fits, customers } = found;
  $("#count").textContent = fits < everyone ? `${fits.toLocaleString("en-US")} of ${everyone.toLocaleString("en-US")}` : everyone.toLocaleString("en-US");
  $("#more").hidden = fits <= customers.length;
  $("#more").textContent = `These are the first ${customers.length}. Search for the one you need.`;
  show($("#people"), [customers, chosen], () => (customers.length ? customers.map((each) => h("li", {}, entry(each)))
    : h("li", { class: "empty" }, everyone ? "Nobody fits that." : "There's nobody here yet.")));
}

const entry = ({ id, name, phone, sample, can_call: canCall }) => h("button", {
  type: "button", class: "ticket", data: { key: id }, "aria-current": id === chosen && "true", onclick: () => choose(id) },
h("span", { class: "top" }, h("b", {}, name), tags(sample, canCall)), h("span", { class: "mute" }, [id, phone].filter(Boolean).join(", ")));

const tags = (sample, canCall) => [sample && h("span", { class: "tag vio" }, "Sample"), !canCall && h("span", { class: "tag warn" }, "No code")];

// ---- one of them -----------------------------------------------------------------------------------------------------

function render() {
  show($("#one"), opened ?? (chosen ? "loading" : changes), () => (opened ? details(opened)
    : chosen ? h("p", { class: "empty later" }, "Loading…") : overview()));
}

function details({ customer, sample, can_call: canCall, records, changes: last }) {
  const { name, id, desk_note: note } = customer, { forms } = setup, whole = sample || canCall;
  return [
    h("div", { class: "top" }, h("h2", {}, name), h("span", { class: "mute" }, id), tags(sample, canCall)),
    note && h("p", { class: "remark" }, note),
    written(besides(forms.customer, "id", "name", "desk_note"), customer),
    h("div", { class: "row" }, whole && button("Edit", editCustomer, { data: { key: "edit" } }),
      sample ? h("p", { class: "mute small grow" }, "Everyone who tries this demo can call as this person, so the number and the code stay.")
        : [whole && button("New code", newCode, { data: { key: "code" } }), button("Delete", deleteCustomer, { data: { key: "delete" } }),
          !whole && h("p", { class: "mute small grow" }, "Adding them was interrupted, so nobody can call as them. Delete them, then add them again.")]),
    Object.entries(forms.records).map(([kind, form]) => h("section", {},
      h("div", { class: "head" }, h("h3", {}, words(form.plural)),
        whole && button("Add", () => addRecord(kind, form), { look: "small", data: { key: `add ${kind}` }, "aria-label": `Add ${article(form.label)}` })),
      h("div", { class: "records" }, records.filter(({ record }) => record.kind === kind).map((record) => item(record, form, whole))),
      !records.some(({ record }) => record.kind === kind) && h("p", { class: "empty" }, "None."))),
    last.length > 0 && h("section", {}, h("h3", {}, "Last changes to these records"),
      h("ul", { class: "trail" }, last.map(({ record, by, at }) => h("li", {}, h("span", { class: "mute" }, moment(at, setup.time_zone)), h("span", {}, `${record}, by ${who(by)}`))))),
  ];
}

function item({ record, version, summary }, form, whole) {
  const { id, desk_note: note } = record, called = `${form.label.toLowerCase()} ${id}`;
  return h("article", { class: "item", data: { tone: summary === null ? "bad" : "" } },
    h("div", { class: "top" }, h("b", {}, id), whole && [
      button("Edit", () => editRecord(form, record, version), { look: "small", data: { key: `edit ${id}` }, "aria-label": `Edit ${called}` }),
      button("Delete", () => deleteRecord(form, record, version), { look: "small", data: { key: `delete ${id}` }, "aria-label": `Delete ${called}` })]),
    h("p", {}, summary === null ? "The scenario's rules can't work with this record. The API's log says why." : `${setup.assistant} says: “${readable(summary)}”`),
    note && h("p", { class: "remark" }, note),
    written(besides(form.fields, "id", "desk_note"), record));
}

/** Two columns, where there's room for them. */
const sideBySide = (elements) => [h("div", { class: "fields" }, elements)];
const besides = (fields, ...names) => fields.filter(({ name }) => !names.includes(name));
const article = (label) => `${/^[aeiou]/i.test(label) ? "an" : "a"} ${label.toLowerCase()}`;
const who = (by) => by.split(":")[1] ?? `${setup.assistant}, on a call`;

// ---- the last changes to anybody -------------------------------------------------------------------------------------

const CHANGED = {
  customer_added: () => `new ${person}`,
  customer_changed: ({ fields }) => `changed ${listed(fields)}`,
  customer_deleted: () => "deleted, with all records",
  code_given: () => "a new code",
  record_added: ({ record }) => `added ${record}`,
  record_changed: ({ record, fields }) => `changed ${record}: ${listed(fields)}`,
  record_deleted: ({ record }) => `deleted ${record}`,
};
const listed = (fields) => fields.map((name) => words(name).toLowerCase()).join(", ");

function overview() {
  return [
    h("h2", {}, "Last changes by people"),
    changes?.length ? h("ul", { class: "trail" }, changes.map(({ at, actor, event, detail }) => h("li", {},
      h("span", { class: "mute" }, moment(at, setup.time_zone)),
      h("span", {}, event === "demo_reset" ? "The sample data was put back" : [
        event === "customer_deleted" ? detail.account : h("button", { type: "button", class: "link", onclick: () => choose(detail.account) }, detail.account),
        `: ${CHANGED[event](detail)}`], h("span", { class: "mute" }, `, by ${who(actor)}`)))))
      : h("p", { class: "empty" }, `Nobody has changed anything yet. Choose ${article(person)} to see their records, or add a new one.`),
  ];
}

// ---- changing them ---------------------------------------------------------------------------------------------------

function newCustomer() {
  const { elements, read } = fill(setup.forms.customer);
  ask({
    title: `New ${person}`, text: "They get a code for the phone. You'll see it once, right after this. Records come next.",
    fields: sideBySide(elements), submit: "Add",
    run: async () => {
      const added = await api("POST", "/customers", { customer: read() });
      $("#search").value = "";
      choose(added.customer.id);
      searchSoon(0);
      return () => showCode(added);
    },
  });
}

function showCode({ code, customer: { id, name } }) {
  ask({
    title: `The code for ${name}`, text: [`${setup.account.label} ${id}. The caller types this code when the assistant asks for it.`,
      "Give it to them now. Nobody can look it up later, only replace it."],
    fields: [h("p", { class: "secret" }, code)], submit: "Done", only: true,
  });
}

function editCustomer() {
  const { customer, version } = opened, { elements, read } = fill(besides(setup.forms.customer, "id"), customer);
  ask({
    title: `Change ${customer.name}`, fields: sideBySide(elements), submit: "Save",
    run: async () => saved(await decide(api("PUT", "/customers", { version, customer: { ...read(), id: customer.id } }))),
  });
}

const saved = () => toast("Saved. The assistant knows it from now on.", "ok");

function newCode() {
  const { customer: { id, name } } = opened;
  ask({
    title: `Give ${name} a new code?`, text: "The old one stops working right away. If their account is locked, it opens again.", submit: "Give a new code",
    run: async () => {
      const given = await decide(api("POST", "/customers/code", { number: id }));
      return () => showCode(given);
    },
  });
}

function deleteCustomer() {
  const { customer: { id, name }, records } = opened;
  ask({
    title: `Delete ${name}?`, text: [records.length > 0 && `This also deletes ${counted(records.length, "record")}.`, "What was said and done on their calls stays until it's deleted on its own date."],
    submit: "Delete",
    run: async () => {
      await api("POST", "/customers/delete", { number: id });
      choose(null);
      toast(`${name} is deleted.`, "ok");
    },
  });
}

function addRecord(kind, form) {
  const number = opened.customer.id, { elements, read } = fill(form.fields);
  ask({
    title: `Add ${article(form.label)}`, fields: sideBySide(elements), submit: "Add",
    run: async () => saved(await decide(api("POST", "/customers/records", { number, record: { ...read(), kind } }))),
  });
}

function editRecord(form, record, version) {
  const number = opened.customer.id, { elements, read } = fill(besides(form.fields, "id"), record);
  ask({
    title: `Change ${form.label.toLowerCase()} ${record.id}`, fields: sideBySide(elements), submit: "Save",
    run: async () => saved(await decide(api("PUT", "/customers/records", { number, version, record: { ...read(), kind: record.kind, id: record.id } }))),
  });
}

function deleteRecord(form, record, version) {
  const number = opened.customer.id;
  ask({
    title: `Delete ${form.label.toLowerCase()} ${record.id}?`, text: "The assistant won't find it any more.", submit: "Delete",
    run: async () => {
      await decide(api("POST", "/customers/records/delete", { number, version, record_id: record.id }));
      toast("Deleted.", "ok");
    },
  });
}

// ---- starting --------------------------------------------------------------------------------------------------------

async function start() {
  const broken = (...what) => $("#book").replaceChildren(h("div", { class: "empty" }, what));
  try {
    setup = await api("GET", "/customers");
  } catch (error) {
    broken(h("p", {}, error.message), button("Try again", () => location.reload(), { look: "primary" }));
    return;
  }
  const { company, account, forms, demo } = setup;
  introduce(setup);
  document.title = `Customers, ${company}`;
  if (!forms) {
    broken(h("p", {}, "The customers are in your own system, and that's where you change them."));
    return;
  }
  person = account.person;
  $("#finder-title").textContent = `${words(person)}s`;
  $("#one").setAttribute("aria-label", `Selected ${person}`);
  $("#new").textContent = `New ${person}`;
  $("#reset").hidden = !demo;
  await attempt(() => Promise.all([search(), load()]));
  setInterval(() => document.hidden || $("dialog[open]") || Promise.all([search(), load()]).catch(() => {}), EVERY);
}

$("#search").oninput = () => searchSoon();
$("#new").onclick = newCustomer;
$("#reset").onclick = () => resetSamples(() => {
  searchSoon(0);
  loadSoon(0);
});
start();
