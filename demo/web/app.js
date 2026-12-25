// The page of the invoice desk. It hides what a person may not do, for convenience only: every decision is made in the
// database, which this page asks with the token of the person and the public key.
import { TEXTS } from "./texts.js";

const settings = await (await fetch("/settings.json")).json();
const PEOPLE = ["huda", "sami", "rana", "yusuf"];
const HERE = ["invoices", "refunds", "documents", "team", "activity", "assistants"];

const kept = {
  get: (name) => { try { return JSON.parse(sessionStorage.getItem(name)); } catch { return null; } },
  set: (name, value) => { try { value ? sessionStorage.setItem(name, JSON.stringify(value)) : sessionStorage.removeItem(name); } catch { /* the page works without */ } },
};
let session = kept.get("session");
let company = kept.get("company");
let language = kept.get("language") ?? (navigator.language.startsWith("ar") ? "ar" : "en");

// Small helpers ----------------------------------------------------------------------------------------------------

/** An element. Text is always set as text, so nothing that somebody typed can turn into markup. */
function h(tag, given = {}, ...children) {
  const element = document.createElement(tag);
  for (const [name, value] of Object.entries(given)) {
    if (name.startsWith("on")) element.addEventListener(name.slice(2), value);
    else if (typeof value === "boolean") element.toggleAttribute(name, value);
    else if (value != null) element.setAttribute(name, value);
  }
  element.append(...children.flat().filter((child) => child != null && child !== false));
  return element;
}
const own = (text) => h("bdi", {}, String(text));

/** A sentence. Values stand apart, so that a name in one direction does not turn the sentence around. */
function t(key, values) {
  const text = TEXTS[language][key];
  if (!values) return text;
  return h("span", {}, text.split(/\{(\w+)\}/).map((part, index) => (index % 2 ? (values[part] instanceof Node ? values[part] : own(values[part])) : part)));
}
const plain = (key, values) => t(key, values).textContent;
const money = (cents) => own((cents / 100).toLocaleString("en", { minimumFractionDigits: 2 }));
const date = (iso) => own(new Date(iso).toLocaleString(language === "ar" ? "ar-u-nu-latn-ca-gregory" : "en-GB", { dateStyle: "medium", timeStyle: "short" }));

class Problem extends Error {}

const notes = h("div", { role: "status" });
let clearing;
function tell(text) {
  notes.replaceChildren(h("p", {}, text));
  clearTimeout(clearing);
  clearing = setTimeout(() => notes.replaceChildren(), 6000);
}

/** What happens on a press: once at a time, with a sentence if it goes wrong. */
const act = (work) => async (event) => {
  event.preventDefault();
  const buttons = [...document.querySelectorAll("button")].filter((button) => !button.disabled);
  buttons.forEach((button) => (button.disabled = true));
  try {
    await work(event);
  } catch (problem) {
    if (!(problem instanceof Problem)) throw problem;
    tell(problem.message);
  } finally {
    buttons.forEach((button) => (button.disabled = false));
  }
};

// Supabase ---------------------------------------------------------------------------------------------------------

async function send(method, path, { body, headers, token } = {}) {
  try {
    return await fetch(settings.url + path, {
      method,
      headers: { apikey: settings.key, ...(token && { Authorization: `Bearer ${token}` }), ...(body && !(body instanceof Blob) && { "Content-Type": "application/json" }), ...headers },
      body: body instanceof Blob ? body : body && JSON.stringify(body),
    });
  } catch {
    throw new Problem(t("offline"));
  }
}

function keep(given) {
  session = given && { token: given.access_token, again: given.refresh_token, until: Date.now() + (given.expires_in - 60) * 1000, person: given.user.id, email: given.user.email };
  kept.set("session", session);
}

async function ask(method, path, more = {}) {
  if (session.until < Date.now()) {
    const answer = await send("POST", "/auth/v1/token?grant_type=refresh_token", { body: { refresh_token: session.again } });
    if (!answer.ok) return ended();
    keep(await answer.json());
  }
  const answer = await send(method, path, { ...more, token: session.token });
  if (answer.status === 401) return ended();
  if (answer.ok) return more.raw ? answer : answer.status === 204 ? null : answer.json().catch(() => null);
  const told = await answer.json().catch(() => ({}));
  if (told.code === "42501" || answer.status === 403 || told.statusCode === "403") throw new Problem(t("refused"));
  if (told.code === "23505" || told.statusCode === "409") throw new Problem(t("exists"));
  if (told.statusCode === "413") throw new Problem(t("too_large"));
  if (["last_manager", "more_than_the_invoice"].includes(told.message)) throw new Problem(t(told.message));
  throw new Problem(t("failed"));
}

function ended() {
  keep(null);
  show();
  throw new Problem(t("ended"));
}

const rows = (path) => ask("GET", `/rest/v1/${path}`);
/** A change that the rules do not permit touches no row, and that is not an error for the database. So the rows are counted. */
async function change(method, path, body) {
  const done = await ask(method, `/rest/v1/${path}`, { body, headers: { Prefer: "return=representation" } });
  if (!done?.length) throw new Problem(t("refused"));
}

// The parts of the page ---------------------------------------------------------------------------------------------

const field = (label, { value, ...given }) => h("label", {}, t(label), given.rows ? h("textarea", given, value ?? "") : h("input", { ...given, value }));
const list = (items) => (items.length ? h("ul", { class: "list" }, items.map((item) => h("li", {}, item))) : h("p", { class: "dim" }, t("none")));
const line = (...parts) => h("div", { class: "line" }, parts);

/** A button that opens a small form in its place. */
function opens(label, fields, work) {
  const place = h("div", {});
  const closed = () => place.replaceChildren(h("button", { onclick: open }, t(label)));
  const open = () => {
    place.replaceChildren(
      h("form", { onsubmit: act(async (event) => { await work(Object.fromEntries(new FormData(event.target))); }) }, fields.map((given) => field(given.name, given)),
        h("div", { class: "actions" }, h("button", { class: "main" }, t(label === "change_note" ? "save" : "send")), h("button", { type: "button", onclick: closed }, t("cancel")))),
    );
    place.querySelector("input, textarea").focus();
  };
  closed();
  return place;
}

const cents = (text) => Math.round(Number(text) * 100);

const parts = {
  async invoices(role) {
    const all = await rows(`invoices?company_id=eq.${company}&order=number.desc&select=*`);
    return [
      list(all.map((one) => [
        line(h("strong", {}, t("invoice", { number: one.number }), " · ", own(one.customer)), h("span", {}, money(one.amount_cents))),
        one.refunded_cents > 0 && h("p", { class: "small" }, t("refunded", { amount: money(one.refunded_cents) })),
        h("p", { class: one.note ? "" : "dim" }, one.note ? own(one.note) : t("no_note")),
        h("div", { class: "actions" },
          opens("change_note", [{ name: "note", rows: 2, maxlength: 1000, value: one.note }], async ({ note }) => { await change("PATCH", `invoices?id=eq.${one.id}`, { note }); await show(); tell(t("saved")); }),
          opens("ask_refund", [{ name: "amount", type: "number", step: "0.01", min: "0.01", max: (one.amount_cents - one.refunded_cents) / 100, required: true }, { name: "reason", maxlength: 300, required: true }],
            async ({ amount, reason }) => { await ask("POST", "/rest/v1/refunds", { body: { invoice_id: one.id, amount_cents: cents(amount), reason } }); await show(); tell(t("asked")); })),
      ])),
      role === "manager" && opens("add_invoice", [{ name: "number", type: "number", min: 1, required: true }, { name: "customer", maxlength: 120, required: true }, { name: "amount", type: "number", step: "0.01", min: "0.01", required: true }, { name: "note", maxlength: 1000 }],
        async ({ number, customer, amount, note }) => { await ask("POST", "/rest/v1/invoices", { body: { company_id: company, number: Number(number), customer, note, amount_cents: cents(amount) } }); await show(); tell(t("added")); }),
    ];
  },

  async refunds(role, names) {
    const all = await rows(`refunds?company_id=eq.${company}&order=asked_at.desc&limit=100&select=*,invoices(number,customer)`);
    const decide = (one, approve) => act(async () => { await ask("POST", "/rest/v1/rpc/decide_refund", { body: { refund: one.id, approve } }); await show(); tell(t(approve ? "approved" : "declined")); });
    return list(all.map((one) => [
      line(h("strong", {}, t("invoice", { number: one.invoices.number }), " · ", own(one.invoices.customer)), money(one.amount_cents)),
      h("p", {}, own(one.reason)),
      line(h("span", { class: "dim small" }, t("asked_by", { who: by(names, one.asked_by, one.asked_through) }), " · ", date(one.asked_at)), h("span", {}, t(one.approved === null ? "waiting" : one.approved ? "approved" : "declined"))),
      one.approved === null && role === "manager" && h("div", { class: "actions" }, h("button", { class: "main", onclick: decide(one, true) }, t("approve")), h("button", { onclick: decide(one, false) }, t("decline"))),
    ]));
  },

  async documents(role) {
    const all = await ask("POST", "/storage/v1/object/list/documents", { body: { prefix: company, limit: 100, sortBy: { column: "name", order: "asc" } } });
    const at = (name) => `/storage/v1/object/documents/${company}/${encodeURIComponent(name)}`;
    const open = (name) => act(async () => {
      const file = await (await ask("GET", at(name), { raw: true })).blob();
      // Saved and never shown in the page, because anybody in the company may have uploaded it.
      const link = h("a", { href: URL.createObjectURL(new Blob([file], { type: "application/octet-stream" })), download: name });
      link.click();
      setTimeout(() => URL.revokeObjectURL(link.href), 1000);
    });
    const remove = (name) => act(async () => {
      if (!confirm(plain("sure_document", { name }))) return;
      await ask("DELETE", at(name));
      await show();
      tell(t("removed"));
    });
    const add = act(async (event) => {
      const [file] = event.target.files;
      if (!file) return;
      if (file.size > 5 * 1024 * 1024) throw new Problem(t("too_large"));
      // The storage service only takes plain letters. Names that lose some get a few of their own, so that two do not become one.
      const simple = file.name.replace(/[^\w.\- ]+/g, "_").slice(-100);
      const name = simple === file.name ? simple : `${crypto.randomUUID().slice(0, 8)}-${simple}`;
      await ask("POST", at(name), { body: file, headers: { "Content-Type": file.type || "application/octet-stream" } });
      await show();
      tell(t("added"));
    });
    return [
      list(all.map(({ name }) => line(own(name), h("span", { class: "actions" }, h("button", { onclick: open(name) }, t("open")), role === "manager" && h("button", { onclick: remove(name) }, t("remove")))))),
      h("label", { class: "button" }, t("upload"), h("input", { type: "file", onchange: add })),
    ];
  },

  async team(role) {
    const all = await rows(`members?company_id=eq.${company}&order=name&select=person_id,name,role`);
    const place = (one) => `members?company_id=eq.${company}&person_id=eq.${one.person_id}`;
    const other = (one) => (one.role === "manager" ? "staff" : "manager");
    return list(all.map((one) => [
      line(h("strong", {}, own(one.name), one.person_id === session.person && ` (${t("you")})`), h("span", {}, t(one.role))),
      role === "manager" && h("div", { class: "actions" },
        h("button", { onclick: act(async () => { await change("PATCH", place(one), { role: other(one) }); await show(); tell(t("saved")); }) }, t(`make_${other(one)}`)),
        h("button", { onclick: act(async () => { if (confirm(plain("sure_member", { name: one.name }))) { await change("DELETE", place(one)); await show(); tell(t("left")); } }) }, t("remove_member"))),
    ]));
  },

  async activity(_, names) {
    const all = await rows(`activity?company_id=eq.${company}&order=id.desc&limit=100&select=*`);
    return list(all.map((one) => line(h("span", {}, one.person_id ? by(names, one.person_id, one.through) : t("by_nobody"), " · ", t(one.action, { about: one.about })), h("span", { class: "dim small" }, date(one.at)))));
  },

  async assistants() {
    const all = (await ask("GET", "/auth/v1/user/oauth/grants")) ?? [];
    const end = (id) => act(async () => { await ask("DELETE", `/auth/v1/user/oauth/grants?client_id=${encodeURIComponent(id)}`); await show(); tell(t("disconnected")); });
    return [
      h("p", {}, t("assistants_text")),
      h("p", {}, t("connect"), " ", h("code", { dir: "ltr" }, `${settings.url}/functions/v1/assistant`)),
      h("h2", {}, t("connected")),
      all.length ? list(all.map((one) => line(h("span", {}, own(one.client.name), " ", h("span", { class: "dim small" }, t("since", { date: date(one.granted_at) }))), h("button", { onclick: end(one.client.id) }, t("disconnect"))))) : h("p", { class: "dim" }, t("none_connected")),
    ];
  },
};

function by(names, person, through) {
  const who = names.get(person) ?? t("somebody");
  return through ? t("through", { who }) : own(who);
}

// The pages --------------------------------------------------------------------------------------------------------

const switcher = () => h("button", { class: "plain", lang: language === "ar" ? "en" : "ar", onclick: () => { language = language === "ar" ? "en" : "ar"; kept.set("language", language); show(); } }, t("other"));

function draw(...main) {
  document.documentElement.lang = document.body.lang = language;
  document.documentElement.dir = language === "ar" ? "rtl" : "ltr";
  document.title = t("title");
  document.body.replaceChildren(
    h("header", {}, h("strong", {}, t("title")), session && h("span", { class: "dim small email" }, own(session.email)), switcher(),
      session && h("button", { class: "plain", onclick: act(async () => { await ask("POST", "/auth/v1/logout?scope=local"); keep(null); await show(); }) }, t("sign_out"))),
    h("main", {}, main), notes);
}

function signIn() {
  const enter = async (email, password) => {
    const answer = await send("POST", "/auth/v1/token?grant_type=password", { body: { email, password } });
    if (!answer.ok) throw new Problem(t("wrong"));
    keep(await answer.json());
    await show();
  };
  draw(
    h("h1", {}, t("welcome")),
    h("form", { onsubmit: act((event) => { const given = new FormData(event.target); return enter(given.get("email"), given.get("password")); }) },
      field("email", { name: "email", type: "email", autocomplete: "username", required: true, dir: "ltr" }), field("password", { name: "password", type: "password", autocomplete: "current-password", required: true, dir: "ltr" }),
      h("button", { class: "main" }, t("sign_in"))),
    h("h2", {}, t("try_as")),
    h("ul", { class: "list" }, PEOPLE.map((one) => h("li", {}, h("button", { class: "plain", onclick: act(() => enter(`${one}@example.com`, "local-demo-only")) }, t(one))))),
  );
}

/** Where Supabase sends a person who has started to connect an assistant. */
async function consent(ticket) {
  const page = `/auth/v1/oauth/authorizations/${encodeURIComponent(ticket)}`;
  const home = h("p", {}, h("a", { href: "/" }, t("back")));
  const go = (address) => {
    if (["javascript:", "data:", "vbscript:", "blob:"].includes(new URL(address).protocol)) throw new Problem(t("failed"));
    location.assign(address);
  };
  let asked;
  try {
    asked = await ask("GET", page);
  } catch (problem) {
    if (session && problem instanceof Problem) draw(h("p", {}, t("expired")), home);
    return;
  }
  if (asked.redirect_url) return go(asked.redirect_url);
  const decide = (action) => act(async () => go((await ask("POST", `${page}/consent`, { body: { action } })).redirect_url));
  const items = (key) => h("ul", {}, t(key).map((one) => h("li", {}, one)));
  draw(
    h("h1", {}, t("wants", { name: asked.client.name })), h("p", {}, t("as", { email: session.email })),
    h("h2", {}, t("may")), items("may_list"), h("h2", {}, t("may_not")), items("may_not_list"),
    h("p", {}, t("unknown"), " ", h("code", { dir: "ltr" }, asked.redirect_uri)),
    h("div", { class: "actions" }, h("button", { class: "main", onclick: decide("approve") }, t("agree")), h("button", { onclick: decide("deny") }, t("refuse"))),
  );
}

let turn = 0;
async function show() {
  const mine = ++turn;
  if (!session) return signIn();
  const ticket = location.pathname === "/connect" && new URLSearchParams(location.search).get("authorization_id");
  if (ticket) return consent(ticket);
  try {
    const all = await rows("members?select=role,company_id,companies(name)&order=company_id&person_id=eq." + session.person);
    const current = all.find((one) => one.company_id === company) ?? all[0];
    if (!current) return draw(h("p", {}, t("no_company")));
    company = current.company_id;
    kept.set("company", company);
    const names = new Map((await rows(`members?company_id=eq.${company}&select=person_id,name`)).map((one) => [one.person_id, one.name]));
    const open = HERE.filter((name) => name !== "activity" || current.role === "manager");
    const wanted = open.includes(location.hash.slice(1)) ? location.hash.slice(1) : open[0];
    const content = await parts[wanted](current.role, names);
    if (mine !== turn) return; // somebody went on already
    draw(
      line(all.length > 1
        ? h("label", {}, h("span", { class: "dim small" }, t("company")), h("select", { onchange: (event) => { company = event.target.value; show(); } }, all.map((one) => h("option", { value: one.company_id, selected: one === current }, one.companies.name))))
        : h("strong", {}, own(current.companies.name)), h("span", { class: "dim" }, t(current.role))),
      h("nav", {}, open.map((name) => h("a", { href: `#${name}`, "aria-current": name === wanted ? "page" : null }, t(name)))),
      ...[content].flat());
    document.querySelector("nav [aria-current]")?.scrollIntoView({ block: "nearest", inline: "center" });
  } catch (problem) {
    if (!(problem instanceof Problem)) throw problem;
    if (session) draw(h("p", { class: "problem" }, problem.message), h("p", {}, h("button", { onclick: () => show() }, "↻")));
    else tell(problem.message);
  }
}

addEventListener("hashchange", () => show());
await show();
