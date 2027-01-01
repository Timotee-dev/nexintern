import { api, post, list, download, session, h, go, link, form, toast, act, dialog, tag, empty, figure, words, fileKind, date, dateTime, status, evidence, page, icon, STATES } from "./core.js";

const MISSING = {
  university: "your institution", course_of_study: "your course", academic_level: "your level", state_of_residence: "your state of residence",
  "preference.duration_months": "how long a placement you need", "preference.expected_start_date": "when you can start",
  "preference.preferred_states": "the states you can work in", skills: "at least one confirmed skill",
};
const STEPS = {
  check_profile: "Checking your profile", discover: "Searching the web for organisations", select_companies: "Listing organisations to look at", research: "Reading company websites",
  match: "Ranking opportunities for you", prepare: "Writing your applications", freeze: "Fixing exactly what will be sent", approve: "Waiting for your approval",
  send: "Sending", extract_text: "Reading your CV", suggest_skills: "Looking for skills in your CV",
};
const WORKFLOWS = { "placement.find": "Placement search", "applications.submit": "Application", "documents.extract_cv": "CV reading" };
const ACTIVE = ["QUEUED", "INITIALIZING", "RUNNING", "RETRYING"];

// Refresh a page on a timer only while it is on screen.
function poll(node, every, isLive) {
  const timer = setInterval(() => {
    if (!node.isConnected) return clearInterval(timer);
    const typing = node.contains(document.activeElement) && /INPUT|TEXTAREA|SELECT/.test(document.activeElement.tagName);
    if (isLive() && !typing && !document.querySelector("dialog[open]")) node.reload();
  }, every);
}

function approvalCard(approval, reload) {
  const p = approval.payload;
  return h("li", {}, h("div", { class: "spread" },
    h("div", {}, h("b", {}, p.company?.name || "Application"), " ", evidence(p.opportunity?.evidence || ""), h("br"), h("small", {}, `Goes to ${p.destination || "the employer"}`)),
    link(`/app/applications/${approval.application}`, "Read and decide", { class: "btn primary" })));
}

export function overview() {
  return page(`Welcome, ${session.user.full_name.split(" ")[0]}`, async () => {
    const [profile, approvals, board, tasks] = await Promise.all([api("/students/me/"), list("/approvals/?status=pending"), api("/applications/pipeline/"), api("/agents/tasks/")]);
    const count = (name) => board.columns.find((c) => c.column === name)?.applications.length || 0;
    const running = tasks.results.filter((t) => ACTIVE.includes(t.status) && t.workflow === "placement.find");
    const setup = profile.missing.length ? h("div", { class: "sheet" }, h("h2", {}, "Finish setting up"),
      h("p", {}, "The placement assistant needs these before it can work for you:"),
      h("ul", {}, profile.missing.map((m) => h("li", {}, MISSING[m] || m))), h("div", { class: "row" }, link("/app/welcome", "Set up step by step", { class: "btn primary" }), link("/app/profile", "Or fill in the whole profile", { class: "btn" }))) : null;
    const lead = setup || approvals.length || running.length ? null : h("div", { class: "lead-panel" },
      h("div", {}, h("h2", {}, board.total ? "Look for more placements" : "Ready when you are"), h("p", {}, "NEXINTERN searches for organisations that fit your course and state, then writes the applications for you to approve.")),
      link("/app/assistant", "Find my placement", { class: "btn primary" }));
    return [
      lead,
      setup,
      approvals.length ? h("div", { class: "sheet" }, h("h2", {}, `${approvals.length} application${approvals.length > 1 ? "s" : ""} waiting for your decision`),
        h("ul", { class: "list" }, approvals.map((a) => approvalCard(a)))) : null,
      running.length ? h("div", { class: "notice" }, "Your placement search is running. You can close this page; it carries on. ", link("/app/assistant", "See progress")) : null,
      h("div", { class: "figures" }, figure(count("needs_you"), "need your decision"), figure(count("sent"), "sent"), figure(count("interview"), "interviews"), figure(count("accepted"), "offers")),
    ];
  });
}

function taskCard(task, reload) {
  const controls = [];
  if (ACTIVE.includes(task.status)) controls.push(act("Pause", async () => { await post(`/agents/tasks/${task.id}/pause/`); reload(); }), act("Cancel", async () => { await post(`/agents/tasks/${task.id}/cancel/`); reload(); }, { class: "danger" }));
  if (task.status === "PAUSED") controls.push(act("Resume", async () => { await post(`/agents/tasks/${task.id}/resume/`); reload(); }, { class: "primary" }));
  const result = task.result || {};
  return h("div", { class: "sheet" },
    h("div", { class: "spread" }, h("h3", {}, WORKFLOWS[task.workflow] || task.workflow, " ", status(task.status)), h("small", {}, `Started ${dateTime(task.created_at)}`)),
    h("ol", { class: "rail" }, task.steps.map((s) => h("li", { class: s.status === "COMPLETED" ? "done" : s.status === "FAILED" ? "bad" : s.status === "RUNNING" ? "now" : "" },
      h("b", {}, STEPS[s.name] || words(s.name)), " ", h("small", {}, s.status === "COMPLETED" ? "done" : s.status === "RUNNING" ? "in progress" : words(s.status))))),
    task.status === "QUEUED" && !task.steps.length ? h("p", { class: "muted" }, "Waiting for a worker to pick this up.") : null,
    task.status === "RETRYING" ? h("p", { class: "muted" }, `A step hit a temporary problem and will be retried at ${dateTime(task.next_run_at)}.`) : null,
    task.last_error && task.status === "FAILED" ? h("div", { class: "notice bad" }, task.last_error.replace(/^\w+: \w+: /, "")) : null,
    result.message ? h("p", {}, result.message) : null,
    result.applications?.length ? h("ul", { class: "list" }, result.applications.map((a) => h("li", {}, link(`/app/applications/${a.application_id}`, a.company), ` ${a.score}/100 `, evidence(a.evidence)))) : null,
    result.search ? h("details", {}, h("summary", {}, "What the search did"),
      h("p", {}, result.search.web_search_used ? `Searched the web and found ${result.search.organisations_found.length} organisation website(s). Read ${result.search.websites_read.length} of them.`
        : "Web search is not switched on yet, so only organisations already listed were considered."),
      result.search.organisations_found.length ? h("ul", {}, result.search.organisations_found.map((o) => h("li", {}, o.company, " ", h("small", {}, o.website)))) : null,
      result.search.set_aside.length ? [h("p", { class: "muted" }, "Not used:"), h("ul", {}, result.search.set_aside.map((x) => h("li", {}, h("b", {}, x.company), ` ${x.reason}`)))] : null) : null,
    result.suggested_skills?.length ? h("p", {}, `Skills found in your CV: ${result.suggested_skills.join(", ")}. `, link("/app/profile", "Confirm them")) : null,
    controls.length ? h("div", { class: "row" }, controls) : null);
}

export function assistant() {
  let live = false;
  const node = page("Placement assistant", async (reload) => {
    const [profile, tasks, batch, auto] = await Promise.all([api("/students/me/"), api("/agents/tasks/"), api("/approvals/batch-summary/"), api("/agents/auto-search/")]);
    const shown = tasks.results.filter((t) => t.workflow !== "applications.submit");
    live = shown.some((t) => ACTIVE.includes(t.status));
    const start = form([
      { name: "mode", label: "What are you looking for?", type: "select", value: "SIWES", options: [["SIWES", "SIWES, internship or placement"], ["JOB", "A remote job"]],
        hint: "Choose a remote job and the assistant searches remote job boards that accept people in Nigeria. You can also just write \"remote job\" below." },
      { name: "request_text", label: "What do you need?", type: "textarea", rows: 3,
        placeholder: `Leave empty and NEXINTERN uses your profile${profile.course_of_study ? `: ${profile.course_of_study}` : ""}${(profile.preference?.preferred_states || []).length ? `, in ${profile.preference.preferred_states.slice(0, 3).join(", ")}` : ""}. Or write it yourself, for example: "I need a six-month SIWES placement in Ibadan at a laboratory or pharmaceutical company. Not software or IT."`,
        hint: "Name a state and the assistant searches it town by town, big and small organisations alike, and widens to the rest of Nigeria only if that state comes up short. Leave it empty to search all of Nigeria." },
      { name: "max_applications", label: "How many applications to prepare", type: "number", value: 30, min: 1, max: 30, hint: "The assistant looks all over Nigeria, across many sectors, and writes a personal email to each organisation it finds. Nothing is sent until you approve." },
    ], async (v) => { await post("/agents/tasks/", { workflow: "placement.find", input: { ...v, mode: v.mode || "SIWES" } }); toast("Search started. You can leave this page."); reload(); }, "Start the search");
    const missing = profile.missing;
    const blocked = missing.length > 0;
    const standing = auto.available ? h("div", { class: "sheet" },
      h("h2", {}, "Keep searching for me"),
      h("p", {}, `While this is on, NEXINTERN looks for new organisations by itself every ${auto.every_hours} hours and writes the emails for you to approve. ${auto.auto_send ? "Emails are sent automatically." : "Nothing is sent without your approval."} ${auto.runs ? `It has started ${auto.runs} searches so far.` : ""}`),
      form([
        { name: "enabled", label: "Search continuously", type: "checkbox", value: auto.enabled },
        { name: "focus", label: "What to look for (optional)", type: "text", value: auto.focus, placeholder: "software engineering in Ondo State", hint: "Empty means NEXINTERN uses your profile: your course and the states you chose." },
      ], async (v) => { await api("/agents/auto-search/", { method: "PUT", body: v }); toast(v.enabled ? "Continuous search is on." : "Continuous search is off."); reload(); }, "Save")) : null;
    const autonomous = h("div", { class: "sheet" },
      h("h2", {}, "Send automatically"),
      h("p", {}, auto.auto_send
        ? `Autonomous mode is on. Every email is sent from your Gmail as soon as it is written, up to ${batch.daily_limit} a day. Addresses it is not sure about (Gmail or Yahoo boxes, or ones it could not check) and applications that need a website or a phone call still wait for you.`
        : "Off: you read each email and approve it before it is sent. Switch it on and NEXINTERN sends each email from your Gmail as soon as it is written, and sends every email already waiting right now."),
      auto.gmail_connected ? form([{ name: "auto_send", label: "Send my emails automatically", type: "checkbox", value: auto.auto_send }],
        async (v) => {
          const r = await api("/agents/auto-search/", { method: "PUT", body: { auto_send: v.auto_send } });
          toast(r.auto_send ? (r.released_now ? `Autonomous mode is on. ${r.released_now} waiting email${r.released_now === 1 ? " is" : "s are"} being sent now.` : "Autonomous mode is on. New emails will be sent as soon as they are written.") : "Autonomous mode is off. You approve each email again.");
          reload();
        }, "Save") : h("p", { class: "notice" }, "Connect your Gmail first, so there is somewhere to send from. ", link("/app/settings", "Connect Gmail")));
    return [
      standing,
      autonomous,
      batch.waiting ? h("div", { class: "notice good" },
        h("p", {}, `${batch.waiting} personal email${batch.waiting === 1 ? " is" : "s are"} written and waiting for you. Open them under Applications to read them first.`),
        batch.can_approve_now ? h("button", { class: "btn primary", onclick: async () => {
          const r = await post("/approvals/approve-all/", {});
          toast(`Approved ${r.approved_now}. They are being sent now.` + (r.waiting ? ` ${r.waiting} more are waiting for tomorrow's limit (${r.daily_limit} a day keeps your Gmail safe).` : ""));
          reload();
        } }, `Approve and send ${batch.can_approve_now}`) : h("p", { class: "muted" }, `Today's limit of ${batch.daily_limit} emails is used. The rest can be approved tomorrow.`),
      ) : null,
      blocked ? h("div", { class: "notice" }, "Finish your profile first: ", missing.map((m) => MISSING[m] || m).join(", "), ". ", link("/app/welcome", "Set up step by step"), " or ", link("/app/profile", "go to your profile")) : h("div", { class: "sheet" }, start),
      h("p", { class: "muted" }, "Searches run on NEXINTERN's servers. Closing the app, logging out or losing signal does not stop them."),
      shown.length ? shown.map((t) => taskCard(t, reload)) : empty("Nothing has run yet", "Your searches and their progress will appear here."),
    ];
  });
  node.then((n) => poll(n, 4000, () => live));
  return node;
}

function factorRows(explanation) {
  return (explanation?.factors || []).map((f) => h("div", { class: "factor" }, h("span", {}, words(f.factor)), h("div", { class: "bar", title: `${f.points} of ${f.weight} points` }, h("i", { style: `width:${Math.round(f.value * 100)}%` })), h("span", {}, f.reason)));
}

export function matches() {
  return page("Matches", async () => {
    const data = await api("/matches/?all=true&limit=50&scope=placements");
    if (!data.results.length) return empty("No opportunities to rank yet", "Matches appear as employers post openings and companies are added.");
    const eligible = data.results.filter((m) => m.eligible), blocked = data.results.filter((m) => !m.eligible);
    return [
      eligible.map((m) => h("div", { class: "sheet" },
        h("div", { class: "spread" }, h("div", {}, h("h3", {}, m.title), h("p", {}, m.company, " ", evidence(m.evidence))), h("div", { class: "score", title: "Out of 100" }, m.score)),
        factorRows(m), m.missing_skills?.length ? h("p", { class: "muted" }, `Asks for skills you haven't listed: ${m.missing_skills.join(", ")}`) : null)),
      eligible.length ? h("p", {}, link("/app/assistant", "Prepare applications for your best matches", { class: "btn primary" })) : null,
      blocked.length ? h("div", { class: "sheet" }, h("h2", {}, "Not a match"), h("ul", { class: "list" }, blocked.map((m) => h("li", {}, h("b", {}, m.title), ` at ${m.company}`, h("br"), h("small", {}, m.blockers.join("; ")))))) : null,
    ];
  }, "Scores come from fixed rules, shown below each result. Nothing here is a guess.");
}

export function opportunities() {
  const filters = { search: "", state: "", siwes: "" };
  const node = page("Opportunities", async (reload) => {
    const query = new URLSearchParams(Object.entries(filters).filter(([, v]) => v)).toString();
    const rows = await list(`/opportunities/?scope=placements&${query}`);
    const control = (name, element) => { element.value = filters[name]; element.addEventListener("change", () => { filters[name] = element.value; reload(); }); return element; };
    return [
      h("div", { class: "sheet row" },
        control("search", h("input", { type: "search", placeholder: "Search title or company", "aria-label": "Search", style: "flex:2;min-width:180px" })),
        control("state", h("select", { "aria-label": "State", style: "flex:1;min-width:130px" }, h("option", { value: "" }, "Any state"), STATES.map((s) => h("option", {}, s)))),
        control("siwes", h("select", { "aria-label": "Type", style: "flex:1;min-width:150px" }, h("option", { value: "" }, "All types"), h("option", { value: "true" }, "Confirmed SIWES only")))),
      rows.length ? rows.map((o) => h("div", { class: "sheet" },
        h("div", { class: "spread" }, h("h3", {}, o.title), evidence(o.evidence)),
        h("p", {}, o.company_name, o.locations.length ? ` · ${o.locations.map((l) => [l.city, l.state].filter(Boolean).join(", ")).join("; ")}` : "", ` · ${words(o.work_mode)}`),
        o.description ? h("p", {}, o.description) : null,
        h("p", { class: "muted" }, [o.duration_months_min || o.duration_months_max ? `${o.duration_months_min || "?"}-${o.duration_months_max || "?"} months` : null,
          o.deadline ? `Apply by ${date(o.deadline)}` : null, o.eligible_courses.length ? `Courses: ${o.eligible_courses.join(", ")}` : "Any course",
          o.skills.length ? `Skills: ${o.skills.map((s) => s.name).join(", ")}` : null].filter(Boolean).join(" · ")),
        o.application_email ? h("p", {}, "Email: ", h("a", { href: `mailto:${o.application_email}` }, o.application_email), " ",
          o.email_check === "VALID" ? tag("Mailbox confirmed", "good") : o.email_check === "RISKY" ? tag("Domain works, mailbox not confirmed", "wait") : null) : null,
        o.kind === "JOB" && o.application_url ? h("p", {}, h("a", { class: "btn primary", href: o.application_url, target: "_blank", rel: "noopener noreferrer" }, "Open the job posting and apply")) : null,
        o.application_phone ? h("p", {}, "Phone / WhatsApp: ", h("a", { href: `tel:${o.application_phone}` }, o.application_phone)) : null,
        o.source_url ? h("small", {}, "Source: ", h("a", { href: o.source_url, target: "_blank", rel: "noopener noreferrer" }, o.source_url)) : null))
        : empty("Nothing matches these filters", "Try another state, or clear the search."),
    ];
  }, "Each listing shows how sure we are that the placement exists.");
  return node;
}

export function applications() {
  return page("Applications", async () => {
    const board = await api("/applications/pipeline/?scope=placements");
    if (!board.total) return empty("No applications yet", "Start a placement search and they will appear here as they are prepared.", link("/app/assistant", "Start a placement search", { class: "btn primary" }));
    const titles = { preparing: "Being prepared", needs_you: "Needs you", sent: "Sent", interview: "Interview", accepted: "Offer", closed: "Closed" };
    return h("div", { class: "board" }, board.columns.map((c) => h("section", {}, h("h3", {}, titles[c.column], h("span", {}, c.applications.length)),
      c.applications.map((a) => link(`/app/applications/${a.id}`, [h("b", {}, a.company), h("small", {}, words(a.status)), a.next_action ? h("small", {}, h("br"), a.next_action) : null], { class: "card" })))));
  });
}

export function emails() {
  const scope = "placements";
  let live = false;
  const node = page("Emails", async (reload) => {
    const data = await api(`/applications/drafts/?scope=${scope}`);
    live = data.results.some((d) => ["MATCHED", "SUBMITTING"].includes(d.status));
    if (!data.count) return empty("No emails written yet", "Start a placement search. NEXINTERN writes a separate email for every organisation it finds, and they appear here.", link("/app/assistant", "Start a placement search", { class: "btn primary" }));
    const copy = (text) => act("Copy", async () => { await navigator.clipboard.writeText(text); toast("Copied."); }, { class: "quiet" });
    const check = (d) => d.email_check === "VALID" ? tag("Mailbox confirmed", "good") : d.email_check === "RISKY" ? tag("Mailbox not confirmed", "wait") : null;
    const sent = (d) => ["SUBMITTED", "UNDER_REVIEW", "INTERVIEW_INVITED", "ACCEPTED", "REJECTED"].includes(d.status);
    return [h("p", { class: "muted" }, `${data.count} email${data.count === 1 ? "" : "s"}, each written for one organisation. Nothing is sent until you approve it.`),
      data.results.map((d) => h("div", { class: "sheet" },
        h("div", { class: "spread" }, h("div", {}, h("h3", {}, d.company), h("small", {}, d.channel === "PHONE" ? `WhatsApp or call ${d.to_phone}` : d.is_job && !d.to_email ? h("span", {}, "Apply through the company's page: ", h("a", { href: d.apply_url, target: "_blank", rel: "noopener noreferrer" }, "open the job posting")) : `To ${d.to_email}`, " ", check(d))), status(d.status)),
        h("details", { style: "margin-top:.6rem" }, h("summary", {}, d.channel === "PHONE" ? "Read the message" : d.subject || "Read the email"),
          h("div", { class: "letter", style: "margin-top:.6rem" }, d.channel === "PHONE" ? d.body : d.body),
          d.call_script ? h("details", { style: "margin-top:.6rem" }, h("summary", {}, `Message for WhatsApp or a call (${d.to_phone})`), h("div", { class: "letter", style: "margin-top:.6rem" }, d.call_script)) : null),
        d.next_action ? h("p", { class: "muted", style: "margin:.6rem 0 0" }, d.next_action) : null,
        h("div", { class: "row", style: "margin-top:.7rem" },
          link(`/app/applications/${d.id}`, sent(d) ? "View" : d.pending_approval ? "Review and send" : "Open", { class: d.pending_approval ? "btn primary" : "btn" }),
          copy((d.channel === "PHONE" ? "" : `Subject: ${d.subject}\n\n`) + d.body),
          sent(d) && d.channel !== "PHONE" ? act("It bounced", async () => { if (confirm("Did this email bounce in your Gmail? NEXINTERN will stop using this address for everyone.")) { await post(`/applications/${d.id}/bounced/`); toast("Thanks. That address will not be used again."); reload(); } }, { class: "quiet" }) : null,
          d.to_phone ? h("a", { class: "btn", href: `https://wa.me/${d.to_phone.replace(/\D/g, "").replace(/^0/, "234")}`, target: "_blank", rel: "noopener noreferrer" }, "Open WhatsApp") : null)))];
  }, "One email per organisation, written from your profile and what we know about the place.");
  node.then((n) => poll(n, 5000, () => live));
  return node;
}

function letter(p) {
  return h("div", { class: "letter" }, h("header", {},
    h("div", {}, h("span", {}, "To"), p.destination || ""), h("div", {}, h("span", {}, "From"), p.send_from || ""),
    p.subject ? h("div", {}, h("span", {}, "Subject"), p.subject) : null,
    h("div", {}, h("span", {}, "Attached"), [...(p.attachments || []).map((a) => `${fileKind(a.kind)} (${a.name})`), p.cover_letter ? "Cover letter (PDF)" : null].filter(Boolean).join(", ") || "Nothing")),
  p.body);
}

const CHANNEL = {
  PLATFORM: "Delivered straight to the employer's NEXINTERN account.",
  EMAIL: "Sent from your connected Gmail address.",
  MANUAL: "NEXINTERN cannot send this one for you. After you approve, send it yourself from your own email and confirm here.",
};

export function application(id) {
  let live = false;
  const node = page("Application", async (reload) => {
    const app = await api(`/applications/${id}/`);
    // Between a decision and the worker acting on it the record is about to change: keep it fresh.
    live = !app.pending_approval && ["MATCHED", "DOCUMENTS_PREPARED", "AWAITING_APPROVAL", "SUBMITTING"].includes(app.status);
    const approval = app.pending_approval ? await api(`/approvals/${app.pending_approval}/`) : null;
    const email = app.documents.find((d) => d.kind === "EMAIL_BODY"), cover = app.documents.find((d) => d.kind === "COVER_LETTER");
    const decide = (verb, label, props) => act(label, async () => { await post(`/approvals/${approval.id}/${verb}/`); toast(verb === "approve" ? "Approved. Sending now." : "Declined. Nothing was sent."); setTimeout(reload, 1500); }, props);
    const revise = () => {
      const [first, ...rest] = (email?.content || "").split("\n");
      const subject = first.toLowerCase().startsWith("subject:") ? first.slice(8).trim() : "";
      const body = subject ? rest.join("\n").replace(/^\n+/, "") : email?.content || "";
      const box = dialog("Edit this application", form([{ name: "subject", label: "Subject", value: subject }, { name: "body", label: "Message", type: "textarea", rows: 12, value: body },
        { name: "cover_letter", label: "Cover letter", type: "textarea", rows: 10, value: cover?.content || "" }],
      async (v) => { await post(`/applications/${id}/revise/`, v); box.close(); toast("Saved. The new version needs your approval."); setTimeout(reload, 1500); }, "Save changes"));
    };
    const sections = [link("/app/applications", "← All applications", { class: "back" }),
      h("div", { class: "spread" }, h("div", {}, h("h2", {}, app.company), h("p", {}, app.opportunity_title, " ", evidence(app.evidence))), status(app.status)),
      app.next_action ? h("div", { class: "notice" }, app.next_action) : null];

    if (approval) {
      const p = approval.payload;
      sections.push(h("div", { class: "sheet" }, h("h2", {}, "Review before it is sent"), h("p", {}, CHANNEL[p.channel] || ""), letter(p),
        p.cover_letter ? h("details", {}, h("summary", {}, "Cover letter"), h("div", { class: "letter", style: "margin-top:.6rem" }, p.cover_letter.text)) : null,
        h("p", { class: "muted" }, `Shared with ${p.company.name}: ${p.personal_information_shared.join(", ")}.`),
        h("div", { class: "row" }, decide("approve", p.channel === "MANUAL" ? "Approve this version" : "Approve and send", { class: "primary" }), h("button", { type: "button", onclick: revise }, "Edit"), decide("reject", "Don't send"))));
    } else if (app.status === "APPROVED") {
      sections.push(h("div", { class: "sheet" }, h("h2", {}, "Send it yourself, then confirm"), h("p", {}, "Copy the message below into your own email, attach your CV and the cover letter, and send it. Then confirm here so it is tracked."),
        email ? h("div", { class: "letter" }, email.content) : null,
        h("div", { class: "row" }, cover ? act("Download cover letter (PDF)", () => download(`/applications/${id}/documents/${cover.id}/pdf/`, "cover-letter.pdf")) : null,
          act("I have sent it", async () => { await post(`/applications/${id}/confirm-manual-submission/`); toast("Recorded as sent by you."); reload(); }, { class: "primary" }))));
    } else if (email) {
      sections.push(h("div", { class: "sheet" }, h("h2", {}, "Your application"), h("div", { class: "letter" }, email.content),
        h("div", { class: "row" }, cover ? act("Cover letter (PDF)", () => download(`/applications/${id}/documents/${cover.id}/pdf/`, "cover-letter.pdf")) : null,
          ["DOCUMENTS_PREPARED", "FAILED"].includes(app.status) ? h("button", { type: "button", onclick: revise }, "Edit and resubmit") : null)));
    }
    if (app.offer) sections.push(h("div", { class: "sheet" }, h("h2", {}, "Offer"), h("p", {}, `${app.company} offered you a placement`, app.offer.start_date ? ` starting ${date(app.offer.start_date)}` : "", ". ", status(app.offer.status === "EXTENDED" ? "AWAITING_APPROVAL" : app.offer.status)),
      app.offer.status === "EXTENDED" ? h("div", { class: "row" }, act("Accept offer", async () => { await post(`/applications/${id}/offer/accept/`); toast("Offer accepted."); reload(); }, { class: "primary" }),
        act("Decline", async () => { await post(`/applications/${id}/offer/decline/`); reload(); })) : null));
    if (app.interviews.length) sections.push(h("div", { class: "sheet" }, h("h2", {}, "Interviews"), h("ul", { class: "list" }, app.interviews.map((i) => h("li", {}, h("b", {}, dateTime(i.scheduled_at)), ` · ${words(i.mode)}`, i.location ? ` · ${i.location}` : "", i.notes ? h("p", {}, i.notes) : null)))));
    if (app.submissions.length) sections.push(h("div", { class: "sheet" }, h("h2", {}, "Proof of sending"), h("ul", { class: "list" }, app.submissions.map((s) => h("li", {}, status(s.status), ` ${words(s.channel)} to ${s.destination}`, h("br"),
      h("small", {}, s.channel === "MANUAL" ? "You told us you sent this yourself; NEXINTERN did not send it." : s.channel === "EMAIL" ? `Gmail message ${s.provider_reference}` : s.channel === "PLATFORM" ? "In the employer's applicant list on NEXINTERN." : "", s.completed_at ? ` · ${dateTime(s.completed_at)}` : "", s.error ? ` · ${s.error}` : ""))))));
    if (app.match_explanation) sections.push(h("div", { class: "sheet" }, h("div", { class: "spread" }, h("h2", {}, "Why this was chosen"), h("div", { class: "score", title: "Out of 100" }, Number(app.match_score))), factorRows(app.match_explanation)));
    const who = { STUDENT: "you", EMPLOYER: "the employer", AGENT: "NEXINTERN", ADMIN: "an administrator", SYSTEM: "the system" };
    sections.push(h("div", { class: "sheet" }, h("h2", {}, "History"), h("ol", { class: "rail" }, app.events.map((e) => h("li", { class: "done" }, h("b", {}, words(e.to_status)), ` by ${who[e.actor_type] || "NEXINTERN"}`, h("br"), h("small", {}, dateTime(e.created_at), e.note ? ` · ${e.note}` : ""))))));
    if (!["WITHDRAWN", "REJECTED"].includes(app.status)) sections.push(act("Withdraw this application", async () => { if (confirm("Withdraw this application?")) { await post(`/applications/${id}/withdraw/`); reload(); } }, { class: "danger" }));
    return sections;
  });
  node.then((n) => poll(n, 3000, () => live));
  return node;
}

const KINDS = [["CV", "CV"], ["SIWES_LETTER", "SIWES introduction letter"], ["STUDENT_ID", "Student ID"], ["TRANSCRIPT", "Transcript"], ["ACCEPTANCE_LETTER", "Acceptance letter"], ["OTHER", "Other"]];
export function documents() {
  let live = false;
  const node = page("Documents", async (reload) => {
    const rows = await list("/documents/");
    live = rows.some((d) => d.extraction_status === "PENDING");
    const upload = form([{ name: "kind", label: "What is it?", type: "select", options: KINDS }, { name: "file", label: "File", type: "file", required: true, accept: ".pdf,.docx,.png,.jpg,.jpeg", hint: "PDF, DOCX, PNG or JPG, up to 5 MB. A CV must be PDF or DOCX." }],
      async (v) => { const data = new FormData(); data.append("kind", v.kind); data.append("file", v.file); const made = await api("/documents/", { method: "POST", form: data });
        toast(made.extraction_task ? "Uploaded. Your CV is being read for skills." : "Uploaded."); reload(); }, "Upload");
    const reading = { PENDING: tag("Being read", "wait"), DONE: tag("Read", "good"), FAILED: tag("Could not be read", "bad") };
    return [h("div", { class: "sheet" }, h("h2", {}, "Upload a document"), upload),
      rows.length ? h("div", { class: "sheet" }, h("ul", { class: "list" }, rows.map((d) => h("li", {}, h("div", { class: "spread" },
        h("div", {}, h("b", {}, fileKind(d.kind)), " ", reading[d.extraction_status] || null, h("br"), h("small", {}, `${d.original_name} · ${Math.ceil(d.size_bytes / 1024)} KB · ${date(d.created_at)}`)),
        h("div", { class: "row" }, act("Download", () => download(`/documents/${d.id}/download/`, d.original_name)),
          act("Delete", async () => { if (confirm(`Delete ${d.original_name}? The file is removed permanently.`)) { await api(`/documents/${d.id}/`, { method: "DELETE" }); reload(); } }, { class: "danger" }))))))) : empty("No documents yet", "Upload your CV and SIWES introduction letter to get started."),
      h("div", { class: "sheet" }, h("h2", {}, "CV from your profile"), h("p", {}, "No CV yet? You do not need one. NEXINTERN builds a plain CV from the details and skills you have confirmed and attaches it to your applications. Upload your own and that one is used instead."), act("Download CV (PDF)", () => download("/students/me/cv.pdf", "cv.pdf")))];
  }, "Private to you. An employer sees a file only when you approve sending it with an application.");
  node.then((n) => poll(n, 5000, () => live));
  return node;
}

export function profile() {
  return page("Profile", async (reload) => {
    const [me, skills, experiences, tasks, docs] = await Promise.all([api("/students/me/"), api("/students/me/skills/"), api("/students/me/experiences/"), api("/agents/tasks/"), list("/documents/")]);
    const reading = tasks.results.some((t) => t.workflow === "documents.extract_cv" && ACTIVE.includes(t.status));
    const pref = me.preference;
    // Institution picker: type a name or short name (UNILAG, FUTA), then choose from the matches.
    const chosen = { id: me.university || "", name: me.university_name || "" };
    const chosenBox = h("div", {});
    const results = h("ul", { class: "results", hidden: true });
    const search = h("input", { type: "search", placeholder: "Type your school's name, e.g. UNIMED or Lagos", "aria-label": "Search institutions", autocomplete: "off" });
    const showChosen = () => chosenBox.replaceChildren(chosen.id ? h("div", { class: "chosen" }, icon("check", 18), chosen.name) : h("p", { class: "muted" }, "No institution chosen yet."));
    const choose = (u) => { chosen.id = u.id; chosen.name = u.name; showChosen(); results.hidden = true; search.value = ""; toast("Chosen. Save your profile to keep it."); };
    let lookup = 0;
    search.addEventListener("input", async () => {
      const term = search.value.trim(), ticket = ++lookup;
      if (term.length < 2) { results.hidden = true; return; }
      const found = (await api(`/universities/?search=${encodeURIComponent(term)}`)).results;
      if (ticket !== lookup) return;
      results.replaceChildren(...found.map((u) => h("li", {}, h("button", { type: "button", onclick: () => choose(u) }, h("span", {}, u.name), h("small", {}, [u.short_name, u.state].filter(Boolean).join(" · "))))),
        h("li", {}, h("button", { type: "button", onclick: async () => { const name = prompt("Full name of your institution", term); if (name) choose(await post("/universities/", { name })); } },
          h("span", {}, found.length ? "Mine isn't in this list: add it" : `No match for "${term}": add it`))));
      results.hidden = false;
    });
    showChosen();
    const picked = new Set(pref.preferred_states);
    const states = h("div", { class: "chips", role: "group", "aria-label": "States you can work in" }, STATES.map((name) => {
      const chip = h("button", { type: "button", class: "chip", "aria-pressed": String(picked.has(name)), onclick: () => {
        picked.has(name) ? picked.delete(name) : picked.add(name);
        chip.setAttribute("aria-pressed", String(picked.has(name)));
      } }, name);
      return chip;
    }));
    const details = form([
      { name: "course_of_study", label: "Course of study", value: me.course_of_study, required: true },
      { name: "academic_level", label: "Level", value: me.academic_level, placeholder: "300, ND2, HND1…" },
      { name: "matric_number", label: "Matric number", value: me.matric_number },
      { name: "state_of_residence", label: "State of residence", type: "select", options: ["", ...STATES], value: me.state_of_residence },
      { name: "placement_type", label: "Placement type", type: "select", options: [["SIWES", "SIWES / industrial training"], ["INTERNSHIP", "General internship"], ["GRADUATE", "Graduate internship"]], value: pref.placement_type },
      { name: "duration_months", label: "Duration (months), for placements", type: "number", value: pref.duration_months, min: 1, max: 24 },
      { name: "expected_start_date", label: "Start date, for placements", type: "date", value: pref.expected_start_date || "" },
      { name: "preferred_industries", label: "Industries you want", value: pref.preferred_industries.join(", "), hint: "Separate with commas" },
      { name: "interests", label: "Interests", type: "textarea", rows: 2, value: me.interests },
      { name: "remote_ok", label: "I can take a remote placement", type: "checkbox", value: pref.remote_ok },
      { name: "attach_cv", label: "Attach a CV to my applications", type: "checkbox", value: pref.attach_cv !== false, hint: "Off: no CV is attached and the emails do not mention one. On: your uploaded CV is attached, or the one NEXINTERN builds from this page if you have not uploaded one." },
    ], async (v) => {
      const body = { course_of_study: v.course_of_study, academic_level: v.academic_level, matric_number: v.matric_number, state_of_residence: v.state_of_residence, interests: v.interests,
        preference: { placement_type: v.placement_type, duration_months: v.duration_months, expected_start_date: v.expected_start_date || null, remote_ok: v.remote_ok, attach_cv: v.attach_cv,
          preferred_states: STATES.filter((name) => picked.has(name)), preferred_industries: v.preferred_industries.split(",").map((s) => s.trim()).filter(Boolean) } };
      if (chosen.id) body.university = chosen.id;
      await api("/students/me/", { method: "PATCH", body }); toast("Profile saved."); reload();
    }, "Save profile");
    const suggested = skills.filter((s) => !s.confirmed), confirmed = skills.filter((s) => s.confirmed);
    // Your CV: upload one here, or use the one NEXINTERN builds from this page.
    const cvs = docs.filter((d) => d.kind === "CV"), ownCv = cvs.find((d) => !d.original_name.startsWith("CV (built by NEXINTERN)"));
    const cvUpload = form([{ name: "file", label: ownCv ? "Replace your CV" : "Upload your CV", type: "file", required: true, accept: ".pdf,.docx", hint: "PDF or DOCX, up to 5 MB. We read it and suggest skills for you to confirm." }],
      async (v) => { const data = new FormData(); data.append("kind", "CV"); data.append("file", v.file); const made = await api("/documents/", { method: "POST", form: data });
        toast(made.extraction_task ? "Uploaded. Your CV is being read for skills." : "Uploaded."); reload(); }, ownCv ? "Replace CV" : "Upload CV");
    const cvSheet = h("div", { class: "sheet" }, h("h2", {}, "Your CV"),
      ownCv ? h("div", { class: "spread", style: "margin-bottom:.8rem" }, h("div", {}, h("b", {}, ownCv.original_name), h("br"), h("small", {}, `${Math.ceil(ownCv.size_bytes / 1024)} KB · ${date(ownCv.created_at)}`)),
        h("div", { class: "row" }, act("Download", () => download(`/documents/${ownCv.id}/download/`, ownCv.original_name)),
          act("Delete", async () => { if (confirm(`Delete ${ownCv.original_name}? NEXINTERN will go back to building a CV from your profile.`)) { await api(`/documents/${ownCv.id}/`, { method: "DELETE" }); reload(); } }, { class: "danger" })))
        : h("p", {}, "You have not uploaded a CV, and you do not need one. NEXINTERN builds a plain CV from the details, skills and coursework on this page and attaches it to your applications. If you have a CV, upload it here and it is used instead."),
      cvUpload, ownCv ? null : act("Preview the CV NEXINTERN builds for me", () => download("/students/me/cv.pdf", "cv.pdf"), { class: "quiet" }));
    const skillForm = form([{ name: "name", label: "Add a skill or area you know", required: true, placeholder: "Python, or Network Security" },
      { name: "level", label: "How well do you know it?", type: "select", options: [["beginner", "I have studied it (theory)"], ["intermediate", "I have used it"], ["advanced", "I use it confidently"]], hint: "Be honest: applications describe it exactly as you say here." }], async (v) => { await post("/students/me/skills/", v); reload(); }, "Add");
    const expForm = form([{ name: "kind", label: "Type", type: "select", options: [["COURSEWORK", "Course or topic I have studied"], ["PROJECT", "Project"], ["CERTIFICATION", "Certification"], ["EXPERIENCE", "Work experience"]] },
      { name: "title", label: "Title", required: true }, { name: "organization", label: "Organisation or what it is" }, { name: "url", label: "Link (optional)", type: "url", placeholder: "https://" },
      { name: "description", label: "What you did", type: "textarea", rows: 4, hint: "One point per line. Each line becomes a bullet on your CV." }],
    async (v) => { await post("/students/me/experiences/", v); reload(); }, "Add");
    return [
      reading ? h("div", { class: "notice" }, "Your CV is still being read. Skills found in it will appear here. ", act("Check again", reload, { class: "quiet" })) : null,
      me.missing.length ? h("div", { class: "notice" }, "Still needed: ", me.missing.map((m) => MISSING[m] || m).join(", "), ".") : h("div", { class: "notice good" }, "Your profile has everything the placement assistant needs."),
      h("div", { class: "sheet" }, h("h2", {}, "Institution"), chosenBox, h("div", { class: "picker" }, search, results)),
      h("div", { class: "sheet" }, h("h2", {}, "Studies and placement"), h("div", { class: "field" }, h("label", {}, "States you can work in"), states, h("div", { class: "hint" }, "Tap every state you could work in. Placements elsewhere are not suggested.")), details),
      cvSheet,
      h("div", { class: "sheet" }, h("h2", {}, "Skills"),
        suggested.length ? h("div", { class: "notice" }, h("b", {}, "Found in your CV. Confirm the ones that are true:"), h("div", { class: "row", style: "margin-top:.5rem" }, suggested.map((s) => h("span", { class: "row" },
          act(`✓ ${s.name}`, async () => { await post(`/students/me/skills/${s.id}/confirm/`); reload(); }), act("✕", async () => { await api(`/students/me/skills/${s.id}/`, { method: "DELETE" }); reload(); }, { class: "quiet", "aria-label": `Remove ${s.name}` }))))) : null,
        h("div", { class: "row", style: "margin-bottom:.8rem" }, confirmed.length ? confirmed.map((s) => h("span", { class: "tag good" }, s.name, " ", h("button", { class: "quiet", type: "button", style: "padding:0 .2rem", "aria-label": `Remove ${s.name}`,
          onclick: async () => { await api(`/students/me/skills/${s.id}/`, { method: "DELETE" }); reload(); } }, "✕"))) : h("small", {}, "No confirmed skills yet.")), skillForm),
      h("div", { class: "sheet" }, h("h2", {}, "Projects, certifications and experience"), h("p", { class: "muted" }, "Only what you list here can appear in your applications."),
        experiences.length ? h("ul", { class: "list", style: "margin-bottom:1rem" }, experiences.map((e) => h("li", {}, h("div", { class: "spread" }, h("div", {}, h("b", {}, e.title), " ", tag(words(e.kind)), e.organization ? h("small", {}, ` · ${e.organization}`) : null, e.description ? h("p", {}, e.description) : null),
          act("Remove", async () => { await api(`/students/me/experiences/${e.id}/`, { method: "DELETE" }); reload(); }, { class: "quiet" }))))) : null, expForm),
    ];
  });
}

export function siwes() {
  return page("SIWES workspace", async (reload) => {
    const [space, outline, defence] = await Promise.all([api("/siwes/"), api("/siwes/report-outline/"), api("/siwes/defence-questions/")]);
    const entry = form([{ name: "week", label: "Week", type: "number", required: true, min: 1, max: 60, value: (space.logbook.weeks.at(-1)?.week) || 1 }, { name: "date", label: "Date", type: "date", required: true, value: new Date().toISOString().slice(0, 10) },
      { name: "activities", label: "What you did", type: "textarea", required: true, rows: 3 }, { name: "skills_learned", label: "Skills or tools learned", placeholder: "Separate with commas" },
      { name: "challenges", label: "Challenges", type: "textarea", rows: 2 }], async (v) => { await post("/siwes/logbook/", v); toast("Entry added."); reload(); }, "Add entry");
    return [
      h("div", { class: "sheet" }, h("h2", {}, "Checklist"), h("ol", { class: "rail" }, space.checklist.map((c) => h("li", { class: c.done ? "done" : "" }, h("b", {}, c.item), h("br"), h("small", {}, c.how))))),
      h("div", { class: "sheet" }, h("h2", {}, "Logbook"), h("ul", {}, space.guidance.map((g) => h("li", {}, g))), entry),
      space.logbook.weeks.map((w) => h("div", { class: "sheet" }, h("h3", {}, `Week ${w.week}`), h("ul", { class: "list" }, w.entries.map((e) => h("li", {}, h("div", { class: "spread" },
        h("div", {}, h("b", {}, date(e.date)), h("p", {}, e.activities), e.skills_learned ? h("small", {}, `Learned: ${e.skills_learned}`) : null, e.challenges ? h("small", {}, h("br"), `Challenge: ${e.challenges}`) : null),
        act("Delete", async () => { if (confirm("Delete this entry?")) { await api(`/siwes/logbook/${e.id}/`, { method: "DELETE" }); reload(); } }, { class: "quiet" }))))))),
      h("div", { class: "sheet" }, h("h2", {}, "Technical report outline"), h("p", { class: "muted" }, outline.note),
        outline.chapters.map((c) => { const m = c.your_material || {};
          return h("details", {}, h("summary", {}, h("b", {}, c.title)), h("p", {}, c.what_goes_here),
            m.company ? h("p", {}, `Company: ${m.company}`) : null,
            m.from_your_logbook?.length ? h("ul", {}, m.from_your_logbook.map((x) => h("li", {}, `Week ${x.week}: ${x.activities}`))) : null,
            m.skills_you_recorded?.length ? h("p", {}, `Skills you recorded: ${m.skills_you_recorded.join(", ")}`) : null,
            m.challenges_you_recorded?.length ? h("ul", {}, m.challenges_you_recorded.map((x) => h("li", {}, `Week ${x.week}: ${x.challenge}`))) : null); }),
        h("h3", { style: "margin-top:1rem" }, "Presentation outline"), h("ol", {}, outline.presentation_outline.map((s) => h("li", {}, s)))),
      h("div", { class: "sheet" }, h("h2", {}, "Defence practice"), defence.note ? h("p", { class: "muted" }, defence.note) : null,
        defence.from_your_logbook.length ? [h("h3", {}, "About your own work"), h("ol", {}, defence.from_your_logbook.map((q) => h("li", {}, q.question)))] : null,
        h("h3", {}, "Questions most panels ask"), h("ol", {}, defence.general.map((q) => h("li", {}, q)))),
    ];
  }, "Everything here is built from what you record. NEXINTERN never writes activities or signatures for you.");
}

export function notifications() {
  return page("Notifications", async (reload) => {
    const rows = await list("/notifications/");
    if (!rows.length) return empty("Nothing yet", "Approvals, replies, interviews and offers will show up here.");
    const target = (n) => n.data?.application_id ? (session.user.role === "EMPLOYER" ? `/employer/applicants/${n.data.application_id}` : `/app/applications/${n.data.application_id}`) : n.data?.task_id && session.user.role === "STUDENT" ? "/app/assistant" : null;
    return [rows.some((n) => !n.read_at) ? act("Mark all as read", async () => { await post("/notifications/read-all/"); reload(); }) : null,
      h("div", { class: "sheet" }, h("ul", { class: "list" }, rows.map((n) => h("li", {}, n.read_at ? null : tag("New", "info"), " ", target(n) ? link(target(n), h("b", {}, n.title)) : h("b", {}, n.title),
        n.body ? h("p", {}, n.body) : null, h("small", {}, dateTime(n.created_at))))))];
  });
}

export function settings() {
  return page("Settings", async (reload) => {
    const user = await api("/auth/me/");
    const isStudent = user.role === "STUDENT";
    const [accounts, prefs] = await Promise.all([isStudent ? api("/email/accounts/") : [], api("/notifications/preferences/")]);
    const flag = new URLSearchParams(location.search);
    const account = form([{ name: "full_name", label: "Full name", value: user.full_name, required: true }, { name: "phone", label: "Phone number", value: user.phone }],
      async (v) => { session.user = await api("/auth/me/", { method: "PATCH", body: v }); toast("Saved."); }, "Save");
    const remove = () => { const box = dialog("Delete your account", form([{ name: "password", label: "Enter your password to confirm", type: "password", required: true }],
      async (v) => { await post("/auth/me/delete/", v); box.close(); session.store.clear(); session.user = null; toast("Your account and personal data have been deleted."); go("/"); }, "Delete everything")); };
    return [
      flag.get("connected") ? h("div", { class: "notice good" }, "Gmail connected. Approved applications will be sent from that address.") : null,
      flag.get("error") ? h("div", { class: "notice bad" }, "Gmail was not connected. Try again, and allow the permission to send email.") : null,
      h("div", { class: "sheet" }, h("h2", {}, "Account"), h("p", { class: "muted" }, user.email, user.email_verified_at ? " (confirmed)" : " (not confirmed yet)"), account),
      isStudent ? h("div", { class: "sheet" }, h("h2", {}, "Send applications from your Gmail"),
        h("p", {}, "NEXINTERN asks Google only for permission to send messages you approve. It cannot read your inbox and never sees your password."),
        accounts.length ? h("ul", { class: "list" }, accounts.map((a) => h("li", {}, h("div", { class: "spread" }, h("div", {}, h("b", {}, a.email_address), " ", status(a.status === "CONNECTED" ? "COMPLETED" : "FAILED")),
          act("Disconnect", async () => { await post(`/email/accounts/${a.id}/disconnect/`); toast("Disconnected and access revoked."); reload(); }))))) :
          act("Connect Gmail", async () => { try { location.href = (await api("/email/connect/")).authorization_url; } catch (e) { if (e.status === 503) toast("Gmail sending is not switched on for this site yet. You can still send applications yourself.", true); else throw e; } }, { class: "primary" })) : null,
      h("div", { class: "sheet" }, h("h2", {}, "Notifications"), h("p", { class: "muted" }, "Choose what appears in your notifications."),
        prefs.map((p) => h("label", { class: "check" }, h("input", { type: "checkbox", checked: p.in_app, onchange: (e) => api("/notifications/preferences/", { method: "PUT", body: [{ kind: p.kind, in_app: e.target.checked, email: p.email, push: p.push }] }).catch((x) => toast(x.message, true)) }), p.label))),
      h("div", { class: "sheet" }, h("h2", {}, "Your data"), h("p", {}, "Download everything NEXINTERN holds about you, or delete your account. Deleting removes your profile, documents and applications and cannot be undone."),
        h("div", { class: "row" }, act("Download my data", () => download("/auth/me/export/", "nexintern-my-data.json")), h("button", { class: "danger", type: "button", onclick: remove }, "Delete my account"))),
    ];
  });
}


export function jobs() {
  let live = false;
  const node = page("Jobs", async (reload) => {
    const [profile, tasks, openings, board, matches] = await Promise.all([api("/students/me/"), api("/agents/tasks/"), list("/opportunities/?scope=jobs"),
      api("/applications/pipeline/?scope=jobs"), api("/matches/?scope=jobs&limit=100")]);
    const running = tasks.results.filter((t) => t.workflow === "placement.find" && t.input?.mode === "JOB");
    live = running.some((t) => ACTIVE.includes(t.status));
    const missing = profile.missing.filter((m) => ["course_of_study", "skills"].includes(m));
    const score = new Map(matches.results.map((m) => [m.opportunity, m.score]));
    const applications = board.columns.flatMap((c) => c.applications);
    const applied = new Set(applications.map((a) => a.opportunity));
    const start = form([
      { name: "request_text", label: "What job do you want?", type: "textarea", rows: 3, placeholder: "Remote junior Django or Python backend developer, part-time or full-time.",
        hint: "Name the roles you want. Leave it empty and the assistant picks roles that fit your skills. It only keeps remote jobs that are open to Nigeria." },
      { name: "max_applications", label: "How many applications to prepare", type: "number", value: 15, min: 1, max: 30,
        hint: "Each job gets a message written for it. Most remote jobs use an application form, so you apply on the job's own page with the message and CV we prepare. Nothing is sent without your approval." },
    ], async (v) => { await post("/agents/tasks/", { workflow: "placement.find", input: { ...v, mode: "JOB" } }); toast("Job search started. You can leave this page."); reload(); }, "Search for jobs");
    const opening = (o) => h("div", { class: "sheet" },
      h("div", { class: "spread" }, h("h3", {}, o.title), score.has(o.id) ? h("div", { class: "score", title: "Out of 100" }, score.get(o.id)) : null),
      h("p", {}, o.company_name, " · Remote"), o.description ? h("p", {}, o.description) : null,
      o.skills.length ? h("p", { class: "muted" }, `Skills: ${o.skills.map((s) => s.name).join(", ")}`) : null,
      h("div", { class: "row" }, o.application_url ? h("a", { class: "btn primary", href: o.application_url, target: "_blank", rel: "noopener noreferrer" }, "Open the job posting") : null,
        o.application_email ? h("a", { class: "btn", href: `mailto:${o.application_email}` }, o.application_email) : null, applied.has(o.id) ? tag("Application prepared", "good") : null));
    const titles = { preparing: "Being prepared", needs_you: "Needs you", sent: "Sent", interview: "Interview", accepted: "Offer", closed: "Closed" };
    return [
      h("div", { class: "sheet" }, h("h2", {}, "Find remote jobs"),
        missing.length ? h("div", { class: "notice" }, "Finish your profile first: ", missing.map((m) => MISSING[m] || m).join(", "), ". ", link("/app/profile", "Go to profile")) : start),
      running.length ? running.slice(0, 3).map((t) => taskCard(t, reload)) : null,
      applications.length ? h("div", { class: "sheet" }, h("h2", {}, "Your job applications"),
        board.columns.filter((c) => c.applications.length).map((c) => h("div", {}, h("h3", {}, titles[c.column], " ", h("small", {}, c.applications.length)),
          c.applications.map((a) => link(`/app/applications/${a.id}`, [h("b", {}, a.opportunity_title || a.company), " at ", a.company, " ", h("small", {}, words(a.status)), a.next_action ? h("small", {}, h("br"), a.next_action) : null], { class: "card" }))))) : null,
      h("h2", {}, "Jobs found"),
      openings.length ? openings.map(opening) : empty("No jobs yet", "Start a job search above. Jobs sit here, apart from your placements."),
    ];
  }, "Remote jobs, kept apart from your SIWES and internship search.");
  node.then((n) => poll(n, 4000, () => live));
  return node;
}

// --- first-time setup: a few short pages, every one of them skippable ------------------------------------------
export function welcomeSeen() { try { return localStorage.getItem(`nexintern.welcome.${session.user?.id || session.user?.email}`) === "1"; } catch { return true; } }

export function welcome() {
  return page("Let's set up your profile", async () => {
    const me = await api("/students/me/");
    const pref = me.preference;
    const key = `nexintern.welcome.${session.user.id || session.user.email}`;
    const box = h("div", {});
    let index = 0;
    const leave = async () => {
      try { localStorage.setItem(key, "1"); } catch { /* private browsing: the page is simply offered again next time */ }
      try { await post("/students/me/complete-onboarding/"); } catch { /* still missing something: that is fine, the profile page says what */ }
      const fresh = await api("/students/me/");
      toast(fresh.missing.length ? "You can finish the rest any time from your profile." : "You are all set.");
      go(fresh.missing.length ? "/app" : "/app/assistant");
    };
    const nav = (isLast) => h("div", { class: "row", style: "margin-top:1rem" },
      index > 0 ? h("button", { type: "button", class: "quiet", onclick: () => { index--; draw(); } }, "Back") : null,
      isLast ? null : h("button", { type: "button", class: "quiet", onclick: () => { index++; draw(); } }, "Skip this page"),
      h("button", { type: "button", class: "quiet", onclick: leave }, "Skip setup for now"));
    const go_on = () => { index++; draw(); };

    const school = () => {
      const chosen = { id: me.university || "", name: me.university_name || "" };
      const shown = h("div", {});
      const results = h("ul", { class: "results", hidden: true });
      const search = h("input", { type: "search", placeholder: "Type your school's name, e.g. UNIMED or Lagos", "aria-label": "Search institutions", autocomplete: "off" });
      const showChosen = () => shown.replaceChildren(chosen.id ? h("div", { class: "chosen" }, icon("check", 18), chosen.name) : h("p", { class: "muted" }, "No institution chosen yet."));
      let lookup = 0;
      search.addEventListener("input", async () => {
        const term = search.value.trim(), ticket = ++lookup;
        if (term.length < 2) { results.hidden = true; return; }
        const found = (await api(`/universities/?search=${encodeURIComponent(term)}`)).results;
        if (ticket !== lookup) return;
        results.replaceChildren(...found.map((u) => h("li", {}, h("button", { type: "button", onclick: () => { chosen.id = u.id; chosen.name = u.name; showChosen(); results.hidden = true; search.value = ""; } },
          h("span", {}, u.name), h("small", {}, [u.short_name, u.state].filter(Boolean).join(" · "))))),
          h("li", {}, h("button", { type: "button", onclick: async () => { const name = prompt("Full name of your institution", term); if (name) { const made = await post("/universities/", { name }); chosen.id = made.id; chosen.name = made.name; showChosen(); results.hidden = true; } } },
            h("span", {}, found.length ? "Mine isn't in this list: add it" : `No match for "${term}": add it`))));
        results.hidden = false;
      });
      showChosen();
      return [h("h2", {}, "Where do you study?"), h("p", { class: "muted" }, "Your school and course decide which organisations are worth writing to."),
        h("div", { class: "field" }, h("label", {}, "Institution"), shown, h("div", { class: "picker" }, search, results)),
        form([{ name: "course_of_study", label: "Course of study", value: me.course_of_study }, { name: "academic_level", label: "Level", value: me.academic_level, placeholder: "300, ND2, HND1…" },
          { name: "matric_number", label: "Matric number (optional)", value: me.matric_number }],
        async (v) => { const body = { ...v }; if (chosen.id) body.university = chosen.id; await api("/students/me/", { method: "PATCH", body }); Object.assign(me, v, { university: chosen.id, university_name: chosen.name }); go_on(); }, "Save and continue")];
    };

    const where = () => {
      const picked = new Set(pref.preferred_states || []);
      const chips = h("div", { class: "chips", role: "group", "aria-label": "States you can work in" }, STATES.map((name) => {
        const chip = h("button", { type: "button", class: "chip", "aria-pressed": String(picked.has(name)), onclick: () => { picked.has(name) ? picked.delete(name) : picked.add(name); chip.setAttribute("aria-pressed", String(picked.has(name))); } }, name);
        return chip;
      }));
      return [h("h2", {}, "Where and when?"), h("p", { class: "muted" }, "NEXINTERN only looks in the states you tap, and writes the start date into each application."),
        h("div", { class: "field" }, h("label", {}, "States you can work in"), chips),
        form([{ name: "state_of_residence", label: "State you live in now", type: "select", options: ["", ...STATES], value: me.state_of_residence },
          { name: "placement_type", label: "What are you looking for?", type: "select", options: [["SIWES", "SIWES / industrial training"], ["INTERNSHIP", "General internship"], ["GRADUATE", "Graduate internship"]], value: pref.placement_type },
          { name: "duration_months", label: "How many months?", type: "number", value: pref.duration_months, min: 1, max: 24 },
          { name: "expected_start_date", label: "When can you start?", type: "date", value: pref.expected_start_date || "" }],
        async (v) => {
          const preference = { placement_type: v.placement_type, duration_months: v.duration_months, expected_start_date: v.expected_start_date || null, preferred_states: STATES.filter((n) => picked.has(n)) };
          await api("/students/me/", { method: "PATCH", body: { state_of_residence: v.state_of_residence, preference } });
          me.state_of_residence = v.state_of_residence; Object.assign(pref, preference); go_on();
        }, "Save and continue")];
    };

    const skillsPage = async () => {
      const skills = (await api("/students/me/skills/")).filter((s) => s.confirmed);
      return [h("h2", {}, "What do you know?"), h("p", { class: "muted" }, "Add what you have studied or used, one at a time. Be honest: applications describe each skill exactly as you say it here."),
        h("div", { class: "row", style: "margin-bottom:.8rem" }, skills.length ? skills.map((s) => h("span", { class: "tag good" }, s.name)) : h("small", {}, "Nothing added yet.")),
        form([{ name: "name", label: "A skill or area you know", required: true, placeholder: "Python, or Organic Chemistry" },
          { name: "level", label: "How well do you know it?", type: "select", options: [["beginner", "I have studied it (theory)"], ["intermediate", "I have used it"], ["advanced", "I use it confidently"]] }],
        async (v) => { await post("/students/me/skills/", v); draw(); }, "Add this skill"),
        h("div", { class: "row", style: "margin-top:1rem" }, h("button", { type: "button", class: "primary", onclick: go_on }, "Continue"))];
    };

    // One page per kind of evidence an employer actually reads. Each entry becomes a bullet on the CV and a line in the emails.
    const evidencePage = (heading, intro, kinds, titleLabel, orgLabel, descLabel, descHint, dated) => async () => {
      const items = (await api("/students/me/experiences/")).filter((e) => kinds.some(([k]) => k === e.kind));
      return [h("h2", {}, heading), h("p", { class: "muted" }, intro),
        items.length ? h("ul", { class: "list", style: "margin-bottom:1rem" }, items.map((e) => h("li", {}, h("b", {}, e.title), e.organization ? ` · ${e.organization}` : ""))) : null,
        form([kinds.length > 1 ? { name: "kind", label: "What is it?", type: "select", options: kinds } : null,
          { name: "title", label: titleLabel, required: true }, { name: "organization", label: orgLabel },
          dated ? { name: "start_date", label: "Started", type: "date" } : null, dated ? { name: "end_date", label: "Ended (leave empty if it is ongoing)", type: "date" } : null,
          { name: "description", label: descLabel, type: "textarea", rows: 4, hint: descHint }].filter(Boolean),
        async (v) => { await post("/students/me/experiences/", { ...v, kind: v.kind || kinds[0][0], start_date: v.start_date || null, end_date: v.end_date || null }); draw(); }, "Add this"),
        h("div", { class: "row", style: "margin-top:1rem" }, h("button", { type: "button", class: "primary", onclick: go_on }, "Continue"))];
    };
    const projectsPage = evidencePage("What have you built or worked on?", "Class projects, lab practicals, research, final-year work, anything you made. Employers read this first, so it is the best thing you can add.",
      [["PROJECT", "Project"]], "Name of the project", "Where (school, group or company)", "What did you do, and what came of it?", "One point per line, starting with what you did. Each line becomes a bullet on your CV.", true);
    const experiencePage = evidencePage("Work, leadership or volunteering", "Part-time work, an internship, a class or society role, volunteering. A leadership role at school counts.",
      [["EXPERIENCE", "Work, internship or volunteering"]], "Your role", "Organisation", "What did you do there?", "One point per line. Say what you did, not just what the job was called.", true);
    const certsPage = evidencePage("Courses and certificates", "Training you have completed and subjects you have studied that relate to the work you want.",
      [["CERTIFICATION", "Certificate or training"], ["COURSEWORK", "Course or topic I have studied"]], "Name", "Issued by or taught at", "Anything worth knowing about it (optional)", "", false);
    const goalsPage = () => [h("h2", {}, "What work do you want to do?"), h("p", { class: "muted" }, "Say in your own words what you want to learn or do. NEXINTERN uses it to choose organisations and to write why you want to join them."),
      form([{ name: "interests", label: "The kind of work you are looking for", type: "textarea", rows: 4, value: me.interests,
        placeholder: "e.g. quality control in a pharmaceutical lab, or backend development with Python", hint: "One or two sentences is enough." },
        { name: "preferred_industries", label: "Kinds of organisation you want (separate with commas)", value: (pref.preferred_industries || []).join(", "), placeholder: "Pharmaceuticals, Laboratories, Hospitals" }],
      async (v) => { await api("/students/me/", { method: "PATCH", body: { interests: v.interests, preference: { preferred_industries: v.preferred_industries.split(",").map((x) => x.trim()).filter(Boolean) } } }); me.interests = v.interests; await leave(); }, "Save and finish")];

    const pages = [school, where, skillsPage, projectsPage, experiencePage, certsPage, goalsPage];
    const draw = async () => {
      const bar = h("div", { class: "row", style: "margin-bottom:1rem;align-items:center" }, h("small", {}, `Page ${index + 1} of ${pages.length}`),
        h("div", { class: "bar", style: "flex:1;min-width:6rem" }, h("i", { style: `width:${Math.round(((index + 1) / pages.length) * 100)}%` })));
      box.replaceChildren(h("div", { class: "sheet" }, bar, ...(await pages[index]()), nav(index === pages.length - 1)));
    };
    await draw();
    return [h("p", { class: "muted" }, "A few short pages. Skip any of them: NEXINTERN still works, and you can fill this in later from your profile."), box];
  });
}
