import { api, post, session, h, go, link, form, toast, act, icon } from "./core.js";
import * as student from "./student.js";
import * as employer from "./employer.js";
import * as staff from "./staff.js";

const HOME = { STUDENT: "/app", EMPLOYER: "/employer", UNIVERSITY_ADMIN: "/school", PLATFORM_ADMIN: "/console", SUPERADMIN: "/console" };
const NAV = {
  STUDENT: [["/app", "Overview", "home"], ["/app/assistant", "Placement assistant", "spark"], ["/app/matches", "Matches", "target"], ["/app/opportunities", "Opportunities", "briefcase"],
    ["/app/emails", "Emails", "send"], ["/app/applications", "Applications", "send", "approvals"], ["/app/jobs", "Jobs", "briefcase"], ["/app/documents", "Documents", "file"], ["/app/profile", "Profile", "user"], ["/app/siwes", "SIWES workspace", "book"],
    ["/app/notifications", "Notifications", "bell", "unread"], ["/app/settings", "Settings", "gear"]],
  EMPLOYER: [["/employer", "Organisation", "building"], ["/employer/postings", "Postings", "briefcase"], ["/employer/applicants", "Applicants", "users"],
    ["/employer/notifications", "Notifications", "bell", "unread"], ["/employer/settings", "Settings", "gear"]],
  UNIVERSITY_ADMIN: [["/school", "Overview", "home"], ["/school/students", "Students", "users"], ["/school/settings", "Settings", "gear"]],
  PLATFORM_ADMIN: [["/console", "Overview", "activity"], ["/console/verification", "Verification", "shield"], ["/console/tasks", "Agent tasks", "spark"], ["/console/companies", "Companies", "building"],
    ["/console/audit", "Audit log", "list"], ["/console/settings", "Settings", "gear"]],
};
NAV.SUPERADMIN = NAV.PLATFORM_ADMIN;

// path pattern -> [roles, view]. ":id" segments become arguments.
const ROUTES = [
  ["/app", "STUDENT", student.overview], ["/app/assistant", "STUDENT", student.assistant], ["/app/matches", "STUDENT", student.matches],
  ["/app/opportunities", "STUDENT", student.opportunities], ["/app/emails", "STUDENT", student.emails], ["/app/applications", "STUDENT", student.applications], ["/app/jobs", "STUDENT", student.jobs], ["/app/welcome", "STUDENT", student.welcome],
  ["/app/applications/:id", "STUDENT", student.application], ["/app/documents", "STUDENT", student.documents], ["/app/profile", "STUDENT", student.profile],
  ["/app/siwes", "STUDENT", student.siwes], ["/app/notifications", "*", student.notifications], ["/app/settings", "*", student.settings],
  ["/employer", "EMPLOYER", employer.organisation], ["/employer/postings", "EMPLOYER", employer.postings], ["/employer/applicants", "EMPLOYER", employer.applicants],
  ["/employer/applicants/:id", "EMPLOYER", employer.applicant], ["/employer/notifications", "*", student.notifications], ["/employer/settings", "*", student.settings],
  ["/school", "UNIVERSITY_ADMIN", staff.schoolOverview], ["/school/students", "UNIVERSITY_ADMIN", staff.schoolStudents], ["/school/settings", "*", student.settings],
  ["/console", "ADMIN", staff.consoleOverview], ["/console/verification", "ADMIN", staff.verification], ["/console/tasks", "ADMIN", staff.tasks],
  ["/console/companies", "ADMIN", staff.companies], ["/console/audit", "ADMIN", staff.audit], ["/console/settings", "*", student.settings],
];

function match(path) {
  for (const [pattern, roles, view] of ROUTES) {
    const names = [], regex = new RegExp("^" + pattern.replace(/:(\w+)/g, (_, n) => { names.push(n); return "([^/]+)"; }) + "/?$");
    const found = regex.exec(path);
    if (found) return { roles, view, args: found.slice(1) };
  }
  return null;
}
const allowed = (roles, role) => roles === "*" || roles === role || (roles === "ADMIN" && (role === "PLATFORM_ADMIN" || role === "SUPERADMIN"));

async function currentUser() {
  if (!session.store.access) return null;
  if (!session.user) { try { session.user = await api("/auth/me/"); } catch { return null; } }
  return session.user;
}

const brand = (path = "/") => link(path, [h("img", { src: "/assets/logo.svg", alt: "", width: 32, height: 32 }), h("span", {}, "NEX", h("i", {}, "INTERN"))], { class: "brand", "aria-label": "NEXINTERN home" });

async function shell(user, path, content) {
  const counts = {};
  const items = NAV[user.role].map(([href, label, glyph, counter]) => {
    const badge = counter ? h("em", { hidden: true }) : null;
    if (counter) counts[counter] = badge;
    return link(href, [h("span", { class: "nav-label" }, icon(glyph), label), badge], { class: path === href || (href.split("/").length > 2 && path.startsWith(href)) ? "on" : "" });
  });
  const set = (key, n) => { if (counts[key]) { counts[key].textContent = n; counts[key].hidden = !n; } };
  if (counts.unread) api("/notifications/unread-count/").then((d) => set("unread", d.unread)).catch(() => {});
  if (counts.approvals) api("/approvals/?status=pending").then((d) => set("approvals", d.count)).catch(() => {});
  const signOut = h("button", { type: "button", onclick: () => { session.store.clear(); session.user = null; go("/"); } }, "Sign out");
  const topbar = h("header", { class: "topbar" }, brand(HOME[user.role]), h("div", { class: "row" }, h("span", { class: "avatar", "aria-hidden": "true" }, user.full_name.trim().charAt(0).toUpperCase()), signOutTop()));
  const nav = h("nav", { "aria-label": "Main" }, items);
  requestAnimationFrame(() => nav.querySelector("a.on")?.scrollIntoView({ inline: "center", block: "nearest" })); // on a phone, show the page you are on
  function signOutTop() { return h("button", { type: "button", class: "quiet", onclick: () => { session.store.clear(); session.user = null; go("/"); } }, "Sign out"); }
  return h("div", { class: "shell" }, topbar,
    h("aside", { class: "side" }, brand(HOME[user.role]), nav, h("div", { class: "who" }, h("span", { class: "avatar", "aria-hidden": "true" }, user.full_name.trim().charAt(0).toUpperCase()), h("div", {}, h("b", {}, user.full_name), h("br"), user.email), signOut)),
    h("main", { class: "main" }, user.email_verified_at ? null : verifyNotice(), content));
}

function verifyNotice() {
  return h("div", { class: "notice" }, "Confirm your email address using the link we sent you. ",
    act("Send the link again", async () => { await post("/auth/verify-email/request/"); toast("Verification email sent."); }, { class: "quiet" }));
}

// --- public pages --------------------------------------------------------------
const publicPage = (...content) => h("div", { class: "public" }, h("header", {}, brand(), h("div", { class: "row" }, link("/login", "Sign in", { class: "btn" }), link("/register", "Create account", { class: "btn primary" }))), content);

function landing() {
  const sample = h("div", {}, h("div", { class: "letter" },
    h("header", {}, h("div", {}, h("span", {}, "To"), "hr@company.example"), h("div", {}, h("span", {}, "Subject"), "SIWES placement application: Chidinma Okafor (Computer Science)"), h("div", {}, h("span", {}, "Attached"), "CV, SIWES introduction letter, cover letter")),
    "Dear Hiring Team,\n\nMy name is Chidinma Okafor, a 300-level Computer Science student. I am writing to apply for a 6-month SIWES placement starting in March.\n\nMy skills include Python, Django and SQL…"),
    h("p", { class: "sample-note" }, "An example of the letter you review before anything is sent."));
  const sure = [["Confirmed SIWES opportunity", "good", "The organisation's own page says it takes SIWES students."],
    ["Company publicly invites speculative applications", "info", "It asks people to write in, without naming a vacancy."],
    ["Potentially suitable; no confirmed availability", "wait", "It fits your field and state, but nothing says it has a place."]];
  return publicPage(
    h("section", { class: "hero" },
      h("div", {}, h("h1", {}, "Your SIWES applications, written and tracked for you."),
        h("p", {}, "Tell NEXINTERN what placement you need. It goes out and finds organisations that fit your profile, writes each application for you, and sends only the ones you approve."),
        h("div", { class: "row" }, link("/register", "Create a student account", { class: "btn primary" }), link("/login", "Sign in", { class: "btn" }))),
      sample),
    h("ol", { class: "steps" },
      h("li", {}, h("h3", {}, "Set up your profile"), h("p", {}, "Your school, course, skills and where you can work. Upload your CV and SIWES letter once.")),
      h("li", {}, h("h3", {}, "Start the search and close the app"), h("p", {}, "NEXINTERN looks for organisations that fit your course and state. It runs on our servers, so your phone can be off.")),
      h("li", {}, h("h3", {}, "Read each letter, then approve"), h("p", {}, "You see the company, the address it goes to and every attachment. Nothing is sent without your yes.")),
      h("li", {}, h("h3", {}, "Follow every application"), h("p", {}, "Sent, under review, interview, offer. Each step is recorded with how we know."))),
    h("section", { class: "sure" }, h("div", {}, h("h2", {}, "It tells you how sure it is"),
      h("p", { class: "muted" }, "NEXINTERN searches the web for organisations in your field and state and reads their own websites. Every result carries one of these labels, so you know what you are applying to.")),
      h("ul", { class: "list" }, sure.map(([label, tone, meaning]) => h("li", {}, h("span", { class: `tag ${tone}` }, label), h("p", {}, meaning))))),
    h("footer", { class: "foot" }, h("span", {}, "NEXINTERN"), h("span", {}, "Built in Nigeria for SIWES and industrial training students.")));
}

const narrow = (title, ...content) => h("div", { class: "auth" },
  h("aside", { class: "auth-side" }, brand(), h("div", {}, h("p", { class: "auth-line" }, "Find a placement without sending fifty emails yourself."),
    h("ul", {}, ["It searches for organisations that fit your course and state.", "It writes each application from your own details.", "Nothing is sent until you approve it."].map((t) => h("li", {}, icon("check", 16), t))))),
  h("main", { class: "auth-main" }, h("div", { class: "narrow" }, h("div", { class: "auth-brand" }, brand()), h("h1", {}, title), content)));

async function signedIn(tokens) {
  session.store.set(tokens.access, tokens.refresh);
  session.user = null;
  const user = await currentUser();
  if (user.role === "STUDENT" && !student.welcomeSeen()) {  // first time in: a few skippable pages about her profile
    try { const me = await api("/students/me/"); if (!me.onboarding_completed_at) { go("/app/welcome"); return; } } catch { /* fall through to the dashboard */ }
  }
  go(HOME[user.role]);
}

function login() {
  return narrow("Sign in",
    form([{ name: "email", label: "Email", type: "email", required: true, autocomplete: "email" },
      { name: "password", label: "Password", type: "password", required: true, autocomplete: "current-password" }],
    async (v) => signedIn(await api("/auth/login/", { method: "POST", body: v, anonymous: true })), "Sign in"),
    h("p", { style: "margin-top:1rem" }, link("/forgot-password", "Forgot your password?"), " ", h("br"), "New here? ", link("/register", "Create an account")));
}

function register() {
  const role = new URLSearchParams(location.search).get("role") === "EMPLOYER" ? "EMPLOYER" : "STUDENT";
  return narrow(role === "EMPLOYER" ? "Create an employer account" : "Create a student account",
    form([{ name: "full_name", label: "Full name", required: true, autocomplete: "name" },
      { name: "email", label: role === "EMPLOYER" ? "Work email" : "Email", type: "email", required: true, autocomplete: "email",
        hint: role === "EMPLOYER" ? "An address on your company's own domain lets us verify you automatically." : null },
      { name: "phone", label: "Phone number", type: "tel", autocomplete: "tel" },
      { name: "password", label: "Password", type: "password", required: true, autocomplete: "new-password", hint: "At least 8 characters; not a common password." },
      { name: "accept_terms", label: "I agree to the terms and to NEXINTERN storing my details to arrange placements.", type: "checkbox", required: true }],
    async (v) => signedIn(await api("/auth/register/", { method: "POST", body: { ...v, role }, anonymous: true })), "Create account"),
    h("p", { class: "muted" }, "Read the ", link("/terms", "terms"), " and ", link("/privacy", "privacy policy"), "."),
    h("p", { style: "margin-top:1rem" }, "Already have an account? ", link("/login", "Sign in"), h("br"),
      role === "EMPLOYER" ? link("/register", "I'm a student instead") : null));
}

function forgot() {
  const done = h("div", { class: "notice good", hidden: true }, "If that email has an account, a reset link is on its way.");
  return narrow("Reset your password", done,
    form([{ name: "email", label: "Email", type: "email", required: true }], async (v, node) => {
      await api("/auth/password-reset/request/", { method: "POST", body: v, anonymous: true }); done.hidden = false; node.hidden = true;
    }, "Send reset link"));
}

function resetPassword() {
  const q = new URLSearchParams(location.search);
  return narrow("Choose a new password",
    form([{ name: "new_password", label: "New password", type: "password", required: true, autocomplete: "new-password" }], async (v) => {
      await api("/auth/password-reset/confirm/", { method: "POST", body: { uid: q.get("uid"), token: q.get("token"), ...v }, anonymous: true });
      toast("Password changed. Sign in with the new one."); go("/login");
    }, "Change password"));
}

function verifyEmail() {
  const message = h("p", {}, "Confirming your email…");
  api("/auth/verify-email/confirm/", { method: "POST", body: { token: new URLSearchParams(location.search).get("token") }, anonymous: true })
    .then(() => { session.user = null; message.replaceChildren("Your email is confirmed. ", link(session.store.access ? "/app" : "/login", "Continue")); })
    .catch((error) => { message.textContent = error.message + " Sign in and ask for a new link."; });
  return narrow("Email confirmation", message);
}


const CONTACT = "arifalotimothy@gmail.com";
function privacy() {
  return narrow("Privacy policy",
    h("p", {}, "NEXINTERN is run by Nexora. It helps Nigerian students find SIWES and internship placements and apply by email."),
    h("h3", {}, "What we keep"),
    h("p", {}, "Your name, email, phone, course, school, CV and the details you add to your profile; the organisations we find for you and the applications you approve; and, if you connect Gmail, a sign-in token stored encrypted."),
    h("h3", {}, "How we use Gmail"),
    h("p", {}, "We ask Google only for permission to send email as you. We send an application only after you approve it, and never more than the daily limit. We do not read your inbox. You can disconnect Gmail at any time in your account, or at myaccount.google.com/permissions."),
    h("h3", {}, "Who else sees your data"),
    h("p", {}, "To do the work we send the text of your profile and of public company pages to an AI provider, and search queries to a web search provider. Emails go through Google (your Gmail) or our email provider for account messages. We do not sell your data or share it with advertisers."),
    h("h3", {}, "Your choices"),
    h("p", {}, "Ask us to delete your account and everything we keep about you by writing to ", h("a", { href: `mailto:${CONTACT}` }, CONTACT), "."),
    h("p", {}, link("/terms", "Terms of use"), " · ", link("/", "Home")));
}

function terms() {
  return narrow("Terms of use",
    h("p", {}, "By creating an account you agree to the following."),
    h("p", {}, "NEXINTERN suggests organisations and writes draft applications. It does not promise a placement, and an organisation it lists is not confirmed to be taking students unless the page says so."),
    h("p", {}, "You are responsible for what is sent in your name. Check each application before you approve it. Do not use NEXINTERN to send spam, or to apply with false information."),
    h("p", {}, "We may limit or close an account that misuses the service. The service is provided as it is, and we are not liable for a placement that does not happen."),
    h("p", {}, "Questions: ", h("a", { href: `mailto:${CONTACT}` }, CONTACT), "."),
    h("p", {}, link("/privacy", "Privacy policy"), " · ", link("/", "Home")));
}

const PUBLIC = {"/privacy": privacy, "/terms": terms,  "/": landing, "/login": login, "/register": register, "/forgot-password": forgot, "/reset-password": resetPassword, "/verify-email": verifyEmail };

// --- router --------------------------------------------------------------------
const root = document.getElementById("root");
let render = 0;
async function route() {
  const ticket = ++render, path = location.pathname.replace(/\/+$/, "") || "/";
  const user = await currentUser();
  let node;
  if (PUBLIC[path]) {
    if (user && (path === "/" || path === "/login" || path === "/register")) return go(HOME[user.role]);
    node = PUBLIC[path]();
  } else {
    const found = match(path);
    if (!user) return go("/login");
    if (!found || !allowed(found.roles, user.role)) return path === HOME[user.role] ? null : go(HOME[user.role]);
    node = await shell(user, path, await found.view(...found.args));
  }
  if (ticket !== render) return;  // a newer navigation won
  root.replaceChildren(node);
  window.scrollTo(0, 0);
  root.querySelector("h1")?.setAttribute("tabindex", "-1");
}
window.addEventListener("popstate", route);
window.addEventListener("nx:route", route);
route();
