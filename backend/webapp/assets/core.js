// Shared plumbing: API client, DOM helper, forms, small widgets. No framework, no build step.
// All data reaches the page through text nodes (never innerHTML), so API content cannot inject markup.

const BASE = "/api/v1";
const store = {
  get access() { return localStorage.getItem("nx.access"); },
  get refresh() { return localStorage.getItem("nx.refresh"); },
  set(access, refresh) { localStorage.setItem("nx.access", access); if (refresh) localStorage.setItem("nx.refresh", refresh); },
  clear() { localStorage.removeItem("nx.access"); localStorage.removeItem("nx.refresh"); },
};
export const session = { store, user: null };

export class ApiError extends Error {
  constructor(status, body) {
    const error = (body && body.error) || {};
    super(error.message || (status === 0 ? "Could not reach the server. Check your connection." : `Request failed (${status}).`));
    this.status = status; this.code = error.code; this.details = error.details || null;
  }
}

async function send(path, options, token) {
  const headers = { Accept: "application/json" };
  if (token) headers.Authorization = `Bearer ${token}`;
  let body;
  if (options.form) body = options.form;
  else if (options.body !== undefined) { headers["Content-Type"] = "application/json"; body = JSON.stringify(options.body); }
  try {
    return await fetch(path.startsWith("http") ? path : BASE + path, { method: options.method || "GET", headers, body });
  } catch { throw new ApiError(0); }
}

let refreshing = null;
async function renew() {
  if (!store.refresh) return false;
  refreshing ||= send("/auth/refresh/", { method: "POST", body: { refresh: store.refresh } }).then(async (r) => {
    if (!r.ok) return false;
    const data = await r.json(); store.set(data.access, data.refresh); return true;
  }).catch(() => false).finally(() => { refreshing = null; });
  return refreshing;
}

export async function api(path, options = {}) {
  let response = await send(path, options, options.anonymous ? null : store.access);
  if (response.status === 401 && !options.anonymous && await renew()) response = await send(path, options, store.access);
  if (response.status === 401 && !options.anonymous) { store.clear(); session.user = null; go("/login"); throw new ApiError(401, { error: { message: "Please sign in again." } }); }
  if (options.blob && response.ok) return response;
  const text = await response.text();
  let data = null;
  try { data = text ? JSON.parse(text) : null; } catch { /* non-JSON error page */ }
  if (!response.ok) throw new ApiError(response.status, data);
  return data;
}
export const post = (path, body = {}) => api(path, { method: "POST", body });

// Every page of a paginated list (capped), or the array itself for unpaginated endpoints.
export async function list(path) {
  let data = await api(path), rows = [];
  if (Array.isArray(data)) return data;
  for (let page = 0; data && page < 10; page++) {
    rows = rows.concat(data.results || []);
    if (!data.next) break;
    data = await api(data.next);
  }
  return rows;
}

export async function download(path, fallbackName = "download") {
  const response = await api(path, { blob: true });
  const name = /filename="?([^";]+)"?/.exec(response.headers.get("Content-Disposition") || "")?.[1] || fallbackName;
  const url = URL.createObjectURL(await response.blob());
  const link = h("a", { href: url, download: name });
  document.body.append(link); link.click(); link.remove();
  setTimeout(() => URL.revokeObjectURL(url), 5000);
}

// --- DOM ---------------------------------------------------------------------
export function h(tag, props, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(props || {})) {
    if (value === false || value == null) continue;
    if (key.startsWith("on")) node.addEventListener(key.slice(2), value);
    else if (key === "class") node.className = value;
    else if (key === "value") node.value = value;
    else if (key === "checked" || key === "disabled" || key === "selected" || key === "required" || key === "multiple") node[key] = Boolean(value);
    else node.setAttribute(key, value === true ? "" : value);
  }
  for (const child of children.flat(Infinity)) {
    if (child === false || child == null) continue;
    node.append(child instanceof Node ? child : document.createTextNode(String(child)));
  }
  return node;
}

const ICONS = {
  home: "M3 11l9-8 9 8M5 10v10h14V10", spark: "M12 3v4M12 17v4M3 12h4M17 12h4M6 6l2.5 2.5M15.5 15.5L18 18M18 6l-2.5 2.5M8.5 15.5L6 18",
  target: "M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18zM12 16a4 4 0 1 0 0-8 4 4 0 0 0 0 8z", briefcase: "M4 8h16v11H4zM9 8V5h6v3M4 13h16",
  send: "M21 3L3 10.5l7 2.5 2.5 7L21 3zM10 13l5-5", file: "M6 3h8l4 4v14H6zM14 3v4h4M9 13h6M9 17h6",
  user: "M12 12a4 4 0 1 0 0-8 4 4 0 0 0 0 8zM4 21c0-4 4-6 8-6s8 2 8 6", book: "M5 4h11a3 3 0 0 1 3 3v13H8a3 3 0 0 1-3-3zM5 17a3 3 0 0 1 3-3h11",
  bell: "M6 16v-5a6 6 0 1 1 12 0v5l2 2H4zM10 21h4", gear: "M12 15a3 3 0 1 0 0-6 3 3 0 0 0 0 6zM12 3v3M12 18v3M3 12h3M18 12h3M5.6 5.6l2.1 2.1M16.3 16.3l2.1 2.1M18.4 5.6l-2.1 2.1M7.7 16.3l-2.1 2.1",
  building: "M5 21V4h9v17M14 9h5v12M3 21h18M8 8h3M8 12h3M8 16h3", users: "M9 11a3.5 3.5 0 1 0 0-7 3.5 3.5 0 0 0 0 7zM2 20c0-3.5 3-5.5 7-5.5s7 2 7 5.5M16 4.5a3.5 3.5 0 0 1 0 6.5M18 15c2.4.6 4 2.3 4 5",
  shield: "M12 3l8 3v6c0 5-3.5 8-8 9-4.5-1-8-4-8-9V6zM9 12l2 2 4-4", activity: "M3 12h4l3-8 4 16 3-8h4", list: "M8 6h13M8 12h13M8 18h13M3.5 6h.01M3.5 12h.01M3.5 18h.01",
  check: "M5 12.5l4.5 4.5L19 7.5", search: "M11 18a7 7 0 1 0 0-14 7 7 0 0 0 0 14zM20 20l-4-4",
};
export function icon(name, size = 18) {
  const NS = "http://www.w3.org/2000/svg", svg = document.createElementNS(NS, "svg"), path = document.createElementNS(NS, "path");
  for (const [k, v] of Object.entries({ viewBox: "0 0 24 24", width: size, height: size, fill: "none", stroke: "currentColor", "stroke-width": 1.8,
    "stroke-linecap": "round", "stroke-linejoin": "round", "aria-hidden": "true", class: "icon" })) svg.setAttribute(k, v);
  path.setAttribute("d", ICONS[name] || ICONS.list);
  svg.append(path);
  return svg;
}

export function go(path) { history.pushState({}, "", path); window.dispatchEvent(new Event("nx:route")); }
export function link(path, label, props = {}) {
  return h("a", { href: path, ...props, onclick: (e) => { if (e.ctrlKey || e.metaKey) return; e.preventDefault(); go(path); } }, label);
}

export function toast(message, bad = false) {
  const node = h("div", { class: "toast" + (bad ? " bad" : ""), role: bad ? "alert" : "status" }, message);
  document.getElementById("toasts").append(node);
  setTimeout(() => node.remove(), bad ? 7000 : 4000);
}

// Runs an action from a button: disables it meanwhile, reports failure, never fails silently.
export function act(label, handler, props = {}) {
  const button = h("button", { type: "button", ...props, onclick: async () => {
    button.disabled = true;
    try { await handler(); } catch (error) { toast(error.message, true); } finally { button.disabled = false; }
  } }, label);
  return button;
}

export function dialog(title, body, actions = []) {
  const box = h("dialog", {}, h("h2", {}, title), body, h("div", { class: "row end", style: "margin-top:1rem" }, h("button", { type: "button", onclick: () => box.close() }, "Cancel"), actions));
  box.addEventListener("close", () => box.remove());
  document.body.append(box); box.showModal();
  return box;
}

export const tag = (text, tone = "") => h("span", { class: `tag ${tone}` }, text);
export const empty = (title, text, action) => h("div", { class: "empty" }, h("h3", {}, title), h("p", {}, text), action);
export const figure = (value, label) => h("div", { class: "figure" }, h("b", {}, value ?? 0), h("span", {}, label));
export const words = (code) => String(code || "").replaceAll("_", " ").toLowerCase().replace(/^./, (c) => c.toUpperCase());
const FILE_KINDS = { CV: "CV", SIWES_LETTER: "SIWES introduction letter", STUDENT_ID: "Student ID", TRANSCRIPT: "Transcript", ACCEPTANCE_LETTER: "Acceptance letter", OTHER: "Other document" };
export const fileKind = (kind) => FILE_KINDS[kind] || words(kind);
export const date = (value) => value ? new Date(value).toLocaleDateString(undefined, { day: "numeric", month: "short", year: "numeric" }) : "";
export const dateTime = (value) => value ? new Date(value).toLocaleString(undefined, { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" }) : "";

const TONES = {
  SUBMITTED: "info", UNDER_REVIEW: "info", SUBMITTING: "info", INTERVIEW_INVITED: "good", ACCEPTED: "good", COMPLETED: "good", OPEN: "good", PLACED: "good",
  AWAITING_APPROVAL: "wait", APPROVED: "wait", WAITING_FOR_APPROVAL: "wait", RETRYING: "wait", PAUSED: "wait", PARTIALLY_COMPLETED: "wait", DRAFT: "wait",
  OFFER_RECEIVED: "wait", REJECTED: "bad", FAILED: "bad", CANCELLED: "bad", WITHDRAWN: "", CLOSED: "",
};
export const status = (code) => tag(words(code), TONES[code] || "");
export function evidence(label) {
  const tone = /^Confirmed/.test(label) ? "good" : /invites/.test(label) ? "info" : /Unverified/.test(label) ? "" : "wait";
  return tag(label, tone);
}

// --- forms -------------------------------------------------------------------
// fields: [{name, label, type, value, options, required, hint, placeholder, rows}]
export function form(fields, onSubmit, submitLabel = "Save", extra) {
  const errorBox = h("div", { class: "form-error", role: "alert", hidden: true });
  const controls = {};
  const rows = fields.map((f) => {
    let control;
    if (f.type === "select") control = h("select", { name: f.name, required: f.required }, (f.options || []).map((o) => {
      const [value, label] = Array.isArray(o) ? o : [o, o];
      return h("option", { value, selected: String(value) === String(f.value ?? "") }, label);
    }));
    else if (f.type === "textarea") control = h("textarea", { name: f.name, required: f.required, placeholder: f.placeholder, rows: f.rows || 4 }, f.value || "");
    else if (f.type === "checkbox") control = h("input", { type: "checkbox", name: f.name, checked: f.value, required: f.required });
    else control = h("input", { type: f.type || "text", name: f.name, value: f.value ?? "", required: f.required, placeholder: f.placeholder,
      autocomplete: f.autocomplete, accept: f.accept, min: f.min, max: f.max });
    control.id = `f-${f.name}-${Math.random().toString(36).slice(2, 7)}`;
    controls[f.name] = control;
    const error = h("div", { class: "error", hidden: true });
    control._error = error;
    if (f.type === "checkbox") return h("div", { class: "field" }, h("label", { class: "check", for: control.id }, control, h("span", {}, f.label)), error);
    return h("div", { class: "field" }, h("label", { for: control.id }, f.label), control, f.hint && h("div", { class: "hint" }, f.hint), error);
  });
  const submit = h("button", { class: "primary", type: "submit" }, submitLabel);
  const node = h("form", { novalidate: false, onsubmit: async (event) => {
    event.preventDefault();
    errorBox.hidden = true;
    Object.values(controls).forEach((c) => { c._error.hidden = true; });
    const values = {};
    for (const f of fields) {
      const c = controls[f.name];
      values[f.name] = f.type === "checkbox" ? c.checked : f.type === "file" ? c.files[0] : f.type === "number" ? (c.value === "" ? null : Number(c.value)) : c.value;
    }
    submit.disabled = true;
    try { await onSubmit(values, node); }
    catch (error) {
      let shown = false;
      const details = error.details && typeof error.details === "object" && !Array.isArray(error.details) ? error.details : {};
      for (const [name, messages] of Object.entries(details)) {
        const target = controls[name] || controls[name.split(".").pop()];
        if (target) { target._error.textContent = [].concat(messages).map((m) => typeof m === "string" ? m : JSON.stringify(m)).join(" "); target._error.hidden = false; shown = true; }
      }
      const loose = Object.entries(details).filter(([name]) => !controls[name]).map(([, m]) => [].concat(m).join(" ")).join(" ");
      errorBox.textContent = shown && !loose ? "Check the highlighted fields." : (loose || error.message);
      errorBox.hidden = false;
    } finally { submit.disabled = false; }
  } }, errorBox, f2(rows), h("div", { class: "row" }, submit, extra));
  node.controls = controls;
  return node;
}
function f2(rows) { return rows.length > 3 ? h("div", { class: "grid2" }, rows) : rows; }

// Loads data, then renders; shows the failure instead of a blank page.
export async function page(title, render, intro) {
  const body = h("div", { class: "stack" }, h("p", { class: "muted" }, "Loading…"));
  const node = h("div", {}, h("h1", {}, title), intro && h("p", { class: "muted" }, intro), body);
  node.reload = async () => {
    try { const content = await render(node.reload); body.replaceChildren(...[].concat(content).flat().filter(Boolean)); }
    catch (error) { if (error.status !== 401) body.replaceChildren(h("div", { class: "notice bad" }, error.message), act("Try again", node.reload)); }
  };
  node.reload();
  return node;
}

export const STATES = ["Abia", "Adamawa", "Akwa Ibom", "Anambra", "Bauchi", "Bayelsa", "Benue", "Borno", "Cross River", "Delta", "Ebonyi", "Edo", "Ekiti",
  "Enugu", "FCT", "Gombe", "Imo", "Jigawa", "Kaduna", "Kano", "Katsina", "Kebbi", "Kogi", "Kwara", "Lagos", "Nasarawa", "Niger", "Ogun", "Ondo", "Osun", "Oyo",
  "Plateau", "Rivers", "Sokoto", "Taraba", "Yobe", "Zamfara"];
