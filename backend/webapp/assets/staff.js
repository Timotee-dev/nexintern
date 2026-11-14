import { api, post, list, download, h, form, toast, act, dialog, tag, empty, figure, words, date, dateTime, status, page } from "./core.js";

// --- institution portal --------------------------------------------------------
const STATE_LABEL = { PLACED: "Placed", OFFER_RECEIVED: "Has an offer", APPLYING: "Applying", SEARCHING: "Searching", NOT_STARTED: "Not started" };

export function schoolOverview() {
  return page("Placement overview", async () => {
    const o = await api("/university/overview/");
    return [h("p", { class: "muted" }, o.institution.name),
      h("div", { class: "figures" }, figure(o.students, "students on NEXINTERN"), Object.entries(STATE_LABEL).map(([k, label]) => figure(o.by_state[k], label.toLowerCase())), figure(o.placed_unverified, "placements to verify")),
      o.students ? h("div", { class: "sheet scroll" }, h("h2", {}, "By department"), h("table", {}, h("thead", {}, h("tr", {}, ["Department", "Students", ...Object.values(STATE_LABEL)].map((t) => h("th", {}, t)))),
        h("tbody", {}, o.by_department.map((d) => h("tr", {}, h("td", {}, d.department), h("td", {}, d.students), Object.keys(STATE_LABEL).map((k) => h("td", {}, d[k])))))))
        : empty("No students yet", "Students appear here once they choose your institution in their NEXINTERN profile.")];
  });
}

export function schoolStudents() {
  const filters = { search: "", state: "", department: "" };
  return page("Students", async (reload) => {
    const query = new URLSearchParams(Object.entries(filters).filter(([, v]) => v)).toString();
    const [overview, data] = await Promise.all([api("/university/overview/"), api(`/university/students/?${query}`)]);
    const control = (name, element) => { element.value = filters[name]; element.addEventListener("change", () => { filters[name] = element.value; reload(); }); return element; };
    return [
      h("div", { class: "sheet row" },
        control("search", h("input", { type: "search", placeholder: "Name or matric number", "aria-label": "Search", style: "flex:2;min-width:180px" })),
        control("state", h("select", { "aria-label": "Placement state", style: "flex:1;min-width:140px" }, h("option", { value: "" }, "Any state"), Object.entries(STATE_LABEL).map(([k, l]) => h("option", { value: k }, l)))),
        control("department", h("select", { "aria-label": "Department", style: "flex:1;min-width:140px" }, h("option", { value: "" }, "All departments"), overview.departments.map((d) => h("option", { value: d.id }, d.name)))),
        act("Export CSV", () => download(`/university/export.csv?${query}`, "placements.csv"))),
      data.count ? h("div", { class: "sheet scroll" }, h("table", {}, h("thead", {}, h("tr", {}, ["Student", "Department", "Level", "Placement", "Company", "Acceptance letter", ""].map((t) => h("th", {}, t)))),
        h("tbody", {}, data.results.map((s) => { const p = s.placement; return h("tr", {},
          h("td", {}, h("b", {}, s.full_name), s.matric_number ? [h("br"), h("small", {}, s.matric_number)] : null), h("td", {}, s.department), h("td", {}, s.level),
          h("td", {}, status(p.state), p.state === "APPLYING" ? h("small", {}, ` ${p.applications_sent} sent`) : null), h("td", {}, p.company || ""),
          h("td", {}, p.acceptance_letter_uploaded ? act("Open", () => download(`/university/students/${s.id}/acceptance-letter/`, "acceptance-letter")) : h("small", {}, "Not uploaded")),
          h("td", {}, p.verified_at ? tag(`Verified ${date(p.verified_at)}`, "good") : p.state === "PLACED" && !p.acceptance_letter_uploaded ? h("small", {}, "Waiting for the student's acceptance letter") : p.state === "PLACED" ? act("Verify placement", async () => { await post(`/university/placements/${p.offer_id}/verify/`); toast("Placement verified."); reload(); }, { class: "primary" }) : null)); }))))
        : empty("No students match", "Change the filters to see more."),
      h("p", { class: "muted" }, "You see each student's placement status only. Their CVs, messages and the companies they applied to are not shown."),
    ];
  });
}

// --- platform console ----------------------------------------------------------
const table = (heads, rows) => h("div", { class: "scroll" }, h("table", {}, h("thead", {}, h("tr", {}, heads.map((t) => h("th", {}, t)))), h("tbody", {}, rows)));
const pairs = (object) => Object.entries(object || {}).map(([k, v]) => `${words(k)}: ${v}`).join(", ") || "none";

export function consoleOverview() {
  return page("Operations", async () => {
    const o = await api("/admin/overview/");
    return [
      o.queue.stuck_with_dead_worker ? h("div", { class: "notice bad" }, `${o.queue.stuck_with_dead_worker} task(s) are held by a worker that stopped. The recovery sweep will re-queue them; if this number stays, check the workers.`) : null,
      h("div", { class: "figures" }, figure(o.people.students, "students"), figure(o.people.employers, "employers"), figure(o.companies.total, "companies"), figure(o.opportunities.open_confirmed, "confirmed open opportunities"),
        figure(o.applications.prepared, "applications prepared"), figure(o.applications.submitted, "applications submitted"), figure(o.applications.placements, "placements"), figure(o.agent_tasks.active, "tasks active"), figure(o.agent_tasks.failed, "tasks failed")),
      h("div", { class: "sheet" }, h("h2", {}, "Needs attention"), h("ul", {}, h("li", {}, `${o.people.employers_awaiting_verification} employer(s) awaiting verification`), h("li", {}, `${o.people.institutions_unverified} institution(s) added by students, unconfirmed`),
        h("li", {}, `${o.agent_tasks.failed_last_24h} task(s) failed in the last 24 hours`), h("li", {}, `${o.email.broken_mailboxes} connected mailbox(es) need reconnecting`))),
      h("div", { class: "sheet" }, h("h2", {}, "Work queue"), h("p", {}, `Dispatch: ${o.queue.dispatch}. Waiting: ${o.queue.waiting}. Oldest waiting: ${o.queue.oldest_waiting_seconds}s. Last worker activity: ${o.queue.last_worker_heartbeat ? dateTime(o.queue.last_worker_heartbeat) : "none recorded"}.`),
        h("p", {}, `Tasks by status: ${pairs(o.agent_tasks.by_status)}. Retries so far: ${o.agent_tasks.retries_total}.`), h("p", {}, `Submitted by channel: ${pairs(o.applications.by_channel)}.`)),
      h("div", { class: "sheet" }, h("h2", {}, "AI and email"), h("p", {}, o.ai.configured ? `AI provider connected. Spent today $${Number(o.ai.cost_today_usd).toFixed(4)} of $${o.ai.daily_limit_usd}; this month $${Number(o.ai.cost_month_usd).toFixed(4)} of $${o.ai.monthly_limit_usd}.`
        : "No AI provider is connected. Matching uses rules and letters use templates."),
        o.ai.by_model_this_month.length ? table(["Model", "Calls", "Input tokens", "Output tokens", "Cost (USD)"], o.ai.by_model_this_month.map((m) => h("tr", {}, [m.model, m.calls, m.input_tokens, m.output_tokens, Number(m.cost_usd).toFixed(4)].map((c) => h("td", {}, c))))) : null,
        h("p", {}, o.email.gmail_configured ? `Gmail sending is on. ${o.email.connected_mailboxes} mailbox(es) connected.` : "Gmail sending is not configured; students send applications themselves or through employers on the platform.")),
    ];
  });
}

export function verification() {
  return page("Verification", async (reload) => {
    const [employers, institutions, admins] = await Promise.all([list("/admin/employers/"), list("/admin/institutions/"), api("/admin/university-admins/")]);
    const allSchools = await list("/universities/?page_size=500");
    const invite = form([{ name: "full_name", label: "Full name", required: true }, { name: "email", label: "Email", type: "email", required: true }, { name: "university", label: "Institution", type: "select", options: allSchools.map((u) => [u.id, u.name]) }, { name: "job_title", label: "Job title" }],
      async (v) => { await post("/admin/university-admins/", v); toast("Account created. They have been emailed a link to set a password."); reload(); }, "Create account");
    return [
      h("div", { class: "sheet" }, h("h2", {}, "Employers awaiting verification"), employers.length ? h("ul", { class: "list" }, employers.map((e) => h("li", {}, h("div", { class: "spread" },
        h("div", {}, h("b", {}, e.company), e.company_website ? [" ", h("a", { href: e.company_website, target: "_blank", rel: "noopener noreferrer" }, e.company_website)] : null, h("br"), h("small", {}, `${e.full_name}, ${e.job_title || "no title given"}, ${e.email}`)),
        act("Verify", async () => { const note = prompt("What did you check? (kept in the record)"); if (note === null) return; await post(`/admin/employers/${e.id}/verify/`, { note }); toast("Employer verified."); reload(); }, { class: "primary" }))))) : h("p", { class: "muted" }, "None waiting.")),
      h("div", { class: "sheet" }, h("h2", {}, "Institutions added by students"), institutions.length ? h("ul", { class: "list" }, institutions.map((u) => h("li", {}, h("div", { class: "spread" }, h("div", {}, h("b", {}, u.name), h("br"), h("small", {}, `${u.students} student(s)`)),
        act("Confirm it exists", async () => { await post(`/admin/institutions/${u.id}/verify/`); reload(); }))))) : h("p", { class: "muted" }, "None waiting.")),
      h("div", { class: "sheet" }, h("h2", {}, "Institution administrators"), admins.length ? table(["Name", "Email", "Institution"], admins.map((a) => h("tr", {}, [a.full_name, a.email, a.university].map((c) => h("td", {}, c))))) : null, h("h3", { style: "margin-top:1rem" }, "Create an account for an institution"), invite),
    ];
  });
}

export function tasks() {
  let filter = "FAILED";
  return page("Agent tasks", async (reload) => {
    const rows = await list(`/admin/tasks/?${filter ? "status=" + filter : ""}`);
    const pick = h("select", { "aria-label": "Status", onchange: (e) => { filter = e.target.value; reload(); } }, [["FAILED", "Failed"], ["WAITING_FOR_APPROVAL", "Waiting for approval"], ["RETRYING", "Retrying"], ["RUNNING", "Running"], ["", "All"]].map(([v, l]) => h("option", { value: v, selected: v === filter }, l)));
    return [h("div", { class: "sheet row" }, pick),
      rows.length ? rows.map((t) => h("div", { class: "sheet" }, h("div", { class: "spread" }, h("div", {}, h("h3", {}, t.workflow, " ", status(t.status)), h("small", {}, `${t.user_email} · ${dateTime(t.created_at)} · trace ${t.trace_id}`)),
        t.status === "FAILED" ? act("Retry from last checkpoint", async () => { await post(`/admin/tasks/${t.id}/retry/`); toast("Re-queued."); reload(); }) : null),
        t.last_error ? h("div", { class: "notice bad" }, t.last_error) : null,
        h("p", { class: "muted" }, t.steps.map((s) => `${s.name} (${words(s.status).toLowerCase()}, ${s.attempts}×)`).join(" → ") || "No steps run."))) : empty("Nothing here", "No tasks with this status."),
      h("p", { class: "muted" }, "Task inputs and results are not shown here. A retry is refused when an outside action may already have happened.")];
  });
}

export function companies() {
  return page("Companies", async (reload) => {
    const rows = await list("/companies/");
    const add = form([{ name: "name", label: "Company name", required: true }, { name: "website", label: "Website", type: "url", placeholder: "https://" }, { name: "industry", label: "Industry" }, { name: "state", label: "State" }, { name: "city", label: "City" }],
      async (v, node) => { await post("/companies/", v); toast("Saved. An existing record is reused if this company is already known."); node.reset(); reload(); }, "Add company");
    return [h("div", { class: "sheet" }, h("h2", {}, "Add a company"), add),
      rows.length ? h("div", { class: "sheet" }, table(["Company", "Industry", "Where", "Verification", "Last read", ""], rows.map((c) => h("tr", {}, h("td", {}, h("b", {}, c.name), c.website ? [h("br"), h("small", {}, c.website)] : null), h("td", {}, c.industry), h("td", {}, c.locations.map((l) => l.state).join(", ")),
        h("td", {}, tag(words(c.verification_status), c.verification_status === "UNVERIFIED" ? "" : "good")), h("td", {}, c.last_checked_at ? date(c.last_checked_at) : "never"),
        h("td", {}, c.website ? act("Read website", async () => { await post(`/companies/${c.id}/research/`); toast("Started. Contacts and sources are saved when it finishes."); }) : null))))) : empty("No companies yet", "Add the first one above.")];
  }, "Reading a website collects public contact addresses and notes pages that mention SIWES or internships. It does not mark a company as accepting students.");
}

export function audit() {
  return page("Audit log", async () => {
    const rows = await api("/admin/audit-log/");
    return rows.length ? h("div", { class: "sheet" }, table(["When", "Who", "Action", "Target", "IP"], rows.map((l) => h("tr", {}, [dateTime(l.at), l.actor || "system", l.action, l.target, l.ip || ""].map((c) => h("td", {}, c))))))
      : empty("No records yet", "Sign-ins, approvals, downloads and admin actions are recorded here.");
  }, "The most recent 200 records.");
}
