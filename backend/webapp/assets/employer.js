import { api, post, list, download, h, link, form, toast, act, dialog, tag, empty, words, fileKind, date, dateTime, status, page, STATES } from "./core.js";

export function organisation() {
  return page("Organisation", async (reload) => {
    const org = await api("/employers/organization/");
    if (!org.registered) {
      return h("div", { class: "sheet" }, h("h2", {}, "Register your organisation"),
        h("p", {}, "If your account email is on your company's own website domain and confirmed, you are verified straight away. Otherwise NEXINTERN reviews the registration first."),
        form([{ name: "name", label: "Organisation name", required: true }, { name: "website", label: "Website", type: "url", placeholder: "https://" }, { name: "industry", label: "Industry", placeholder: "Technology, Banking, Manufacturing…" },
          { name: "job_title", label: "Your job title" }, { name: "state", label: "State", type: "select", options: ["", ...STATES] }, { name: "city", label: "City" },
          { name: "description", label: "What the organisation does", type: "textarea", rows: 3 }],
        async (v) => { await post("/employers/organization/", v); toast("Organisation registered."); reload(); }, "Register organisation"));
    }
    const c = org.company;
    return [
      org.verified ? h("div", { class: "notice good" }, "Verified. You can publish openings and receive applicants.")
        : h("div", { class: "notice" }, "Awaiting verification. You can prepare draft postings now; publishing and applicants unlock once NEXINTERN confirms your organisation."),
      h("div", { class: "sheet" }, h("h2", {}, c.name), h("p", {}, [c.industry, c.headquarters, c.locations.map((l) => [l.city, l.state].filter(Boolean).join(", ")).join("; ")].filter(Boolean).join(" · ")),
        c.website ? h("p", {}, h("a", { href: c.website, target: "_blank", rel: "noopener noreferrer" }, c.website)) : null, c.description ? h("p", {}, c.description) : null),
      h("div", { class: "row" }, link("/employer/postings", "Manage postings", { class: "btn primary" }), org.verified ? link("/employer/applicants", "See applicants", { class: "btn" }) : null),
    ];
  });
}

function postingForm(existing, done) {
  const p = existing || {};
  return form([
    { name: "title", label: "Title", required: true, value: p.title, placeholder: "SIWES Software Engineering Intern" },
    { name: "kind", label: "Type", type: "select", options: [["SIWES", "SIWES / industrial training"], ["INTERNSHIP", "Internship"], ["GRADUATE_INTERNSHIP", "Graduate internship"]], value: p.kind },
    { name: "state", label: "State", type: "select", options: ["", ...STATES], value: p.locations?.[0]?.state }, { name: "city", label: "City", value: p.locations?.[0]?.city },
    { name: "work_mode", label: "Work mode", type: "select", options: [["ONSITE", "On site"], ["HYBRID", "Hybrid"], ["REMOTE", "Remote"]], value: p.work_mode },
    { name: "duration_months_min", label: "Shortest duration (months)", type: "number", min: 1, max: 24, value: p.duration_months_min },
    { name: "duration_months_max", label: "Longest duration (months)", type: "number", min: 1, max: 24, value: p.duration_months_max },
    { name: "start_date", label: "Start date", type: "date", value: p.start_date || "" }, { name: "deadline", label: "Apply by", type: "date", value: p.deadline || "" },
    { name: "eligible_courses", label: "Eligible courses", value: (p.eligible_courses || []).join(", "), hint: "Separate with commas. Leave empty for any course." },
    { name: "skills", label: "Skills", value: (p.skills || []).map((s) => s.name + (s.required ? "*" : "")).join(", "), hint: "Separate with commas. Add * after a skill that is required, e.g. Python*, Excel" },
    { name: "description", label: "Description", type: "textarea", rows: 4, value: p.description }, { name: "requirements", label: "Requirements", type: "textarea", rows: 3, value: p.requirements },
  ], async (v) => {
    const names = (text) => text.split(",").map((s) => s.trim()).filter(Boolean);
    const body = { title: v.title, kind: v.kind, work_mode: v.work_mode, description: v.description, requirements: v.requirements,
      duration_months_min: v.duration_months_min, duration_months_max: v.duration_months_max, start_date: v.start_date || null, deadline: v.deadline || null,
      eligible_courses: names(v.eligible_courses), locations: v.state ? [{ state: v.state, city: v.city }] : [],
      skills: names(v.skills).map((s) => ({ name: s.replace(/\*$/, "").trim(), required: s.endsWith("*") })) };
    await api(existing ? `/employers/opportunities/${existing.id}/` : "/employers/opportunities/", { method: existing ? "PATCH" : "POST", body });
    done();
  }, existing ? "Save changes" : "Save as draft");
}

export function postings() {
  return page("Postings", async (reload) => {
    const [org, rows] = await Promise.all([api("/employers/organization/"), list("/employers/opportunities/")]);
    if (!org.registered) return empty("Register your organisation first", "Postings belong to an organisation.", link("/employer", "Register organisation", { class: "btn primary" }));
    const open = (existing) => { const box = dialog(existing ? "Edit posting" : "New posting", postingForm(existing, () => { box.close(); toast("Saved."); reload(); })); };
    const change = (p, verb, message) => act(words(verb), async () => { await post(`/employers/opportunities/${p.id}/${verb}/`); toast(message); reload(); }, verb === "publish" ? { class: "primary" } : {});
    return [
      h("button", { class: "primary", type: "button", onclick: () => open() }, "New posting"),
      !org.verified ? h("div", { class: "notice" }, "Your organisation is not verified yet, so postings stay as drafts.") : null,
      rows.length ? rows.map((p) => h("div", { class: "sheet" },
        h("div", { class: "spread" }, h("div", {}, h("h3", {}, p.title, " ", status(p.status)), h("p", { class: "muted" }, [words(p.kind), p.locations.map((l) => l.state).join(", "), p.deadline ? `apply by ${date(p.deadline)}` : null].filter(Boolean).join(" · "))),
          p.applicants ? link(`/employer/applicants?opportunity=${p.id}`, `${p.applicants} applicant${p.applicants > 1 ? "s" : ""}`, { class: "btn" }) : h("small", {}, "No applicants yet")),
        h("div", { class: "row" }, h("button", { type: "button", onclick: () => open(p) }, "Edit"),
          p.status !== "OPEN" ? change(p, "publish", "Published. Matching students can now apply.") : change(p, "close", "Closed to new applications."),
          p.status === "DRAFT" ? act("Delete", async () => { if (confirm("Delete this draft?")) { await api(`/employers/opportunities/${p.id}/`, { method: "DELETE" }); reload(); } }, { class: "danger" }) : null)))
        : empty("No postings yet", "Create your first SIWES or internship opening. It is saved as a draft until you publish it."),
    ];
  });
}

export function applicants() {
  return page("Applicants", async () => {
    const query = new URLSearchParams(location.search).toString();
    let rows;
    try { rows = await list(`/employers/applicants/?${query}`); }
    catch (error) { if (error.status === 403) return empty("Not available yet", error.message, link("/employer", "Go to organisation", { class: "btn" })); throw error; }
    if (!rows.length) return empty("No applicants yet", "Applications appear here as soon as a student approves sending one to you.");
    return h("div", { class: "sheet scroll" }, h("table", {}, h("thead", {}, h("tr", {}, ["Applicant", "Institution", "Course", "Posting", "Received", "Status"].map((t) => h("th", {}, t)))),
      h("tbody", {}, rows.map((a) => h("tr", {}, h("td", {}, link(`/employer/applicants/${a.id}`, a.applicant.full_name)), h("td", {}, a.applicant.institution), h("td", {}, `${a.applicant.course} (${a.applicant.level})`),
        h("td", {}, a.opportunity_title), h("td", {}, date(a.submitted_at)), h("td", {}, status(a.status)))))));
  });
}

export function applicant(id) {
  return page("Applicant", async (reload) => {
    const a = await api(`/employers/applicants/${id}/`);
    const base = `/employers/applicants/${id}`;
    const run = (path, body, message) => post(`${base}/${path}/`, body).then(() => { toast(message); reload(); });
    const interview = () => { const box = dialog("Invite to interview", form([{ name: "scheduled_at", label: "Date and time", type: "datetime-local", required: true },
      { name: "mode", label: "How", type: "select", options: [["physical", "In person"], ["video", "Video call"], ["phone", "Phone call"]] }, { name: "location", label: "Address or link" }, { name: "notes", label: "Notes for the student", type: "textarea", rows: 2 }],
    async (v) => { await run("invite-to-interview", { ...v, scheduled_at: new Date(v.scheduled_at).toISOString() }, "Invitation sent."); box.close(); }, "Send invitation")); };
    const offer = () => { const box = dialog("Offer a placement", form([{ name: "start_date", label: "Start date", type: "date" }, { name: "note", label: "Message to the student", type: "textarea", rows: 3 }],
      async (v) => { await run("offer", { start_date: v.start_date || null, note: v.note }, "Offer sent."); box.close(); }, "Send offer")); };
    const reject = () => { const box = dialog("Not selected", form([{ name: "note", label: "Message to the student (optional)", type: "textarea", rows: 3 }], async (v) => { await run("reject", v, "The student has been told."); box.close(); }, "Confirm")); };
    const final = ["ACCEPTED", "REJECTED"].includes(a.status);
    return [link("/employer/applicants", "← All applicants", { class: "back" }),
      h("div", { class: "spread" }, h("div", {}, h("h2", {}, a.applicant.full_name), h("p", {}, `${a.applicant.course}, ${a.applicant.level} level, ${a.applicant.institution}`)), status(a.status)),
      h("div", { class: "sheet" }, h("p", {}, h("b", {}, "Applied for: "), a.opportunity_title, h("br"), h("b", {}, "Email: "), h("a", { href: `mailto:${a.applicant.email}` }, a.applicant.email), a.applicant.phone ? [h("br"), h("b", {}, "Phone: "), a.applicant.phone] : null),
        h("p", {}, h("b", {}, "Skills: "), a.applicant.skills.length ? a.applicant.skills.map((s) => [tag(s), " "]) : "none listed"),
        h("div", { class: "row" }, a.files.map((f) => act(`Download ${fileKind(f.kind)}`, () => download(`${base}/files/${f.document_id}/`, f.name))),
          a.message.cover_letter ? act("Cover letter (PDF)", () => download(`${base}/cover-letter/`, "cover-letter.pdf")) : null)),
      h("div", { class: "letter" }, h("header", {}, h("div", {}, h("span", {}, "Subject"), a.message.subject)), a.message.body),
      a.interviews.length ? h("div", { class: "sheet" }, h("h2", {}, "Interviews"), h("ul", { class: "list" }, a.interviews.map((i) => h("li", {}, h("b", {}, dateTime(i.scheduled_at)), ` · ${words(i.mode)}`, i.location ? ` · ${i.location}` : "")))) : null,
      a.offer ? h("div", { class: "notice good" }, `Offer ${a.offer.status === "EXTENDED" ? "sent; waiting for the student's answer" : words(a.offer.status).toLowerCase() + " by the student"}.`) : null,
      final ? null : h("div", { class: "row" }, a.status === "SUBMITTED" ? act("Shortlist for review", () => run("review", {}, "Marked as under review.")) : null,
        h("button", { type: "button", onclick: interview }, "Invite to interview"), h("button", { class: "primary", type: "button", onclick: offer }, "Offer a placement"), h("button", { class: "danger", type: "button", onclick: reject }, "Not selected")),
      h("p", { class: "muted" }, "You are seeing what this student approved sharing with your organisation for this application."),
    ];
  });
}
