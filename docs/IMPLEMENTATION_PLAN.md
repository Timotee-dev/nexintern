# NEXINTERN: Implementation Plan

Legend: ✅ done and tested · 🟡 partly done · ⬜ not started.
"Done" means working code with passing tests, never a mockup.

## Phase 1: Architecture and repository structure ✅
- Architecture decisions (`docs/ARCHITECTURE.md`), this plan, database design (`docs/DATABASE.md`).
- Repository: `backend/` (Django), `docs/`, `scripts/`. `mobile/`, `infrastructure/`
  are created in the phase that fills them, not before.

## Phase 2: Database and backend foundation ✅
- Django 6 + DRF project, env-driven settings (dev / production), JSON logging, health endpoint,
  uniform error format, throttling, pagination, OpenAPI docs at `/api/v1/docs/`.
- All 42 tables with UUID keys, constraints, indexes and migrations.
- Application status state machine with approval and delivery-evidence guards.
- Audit log helper; in-app notification records.

## Phase 7 (pulled forward): Persistent background agent infrastructure 🟡
Built now because every later phase runs on it.
- ✅ Durable task kernel: leases, step checkpoints, retries with backoff, runtime / retry /
  tool-call budgets, pause / resume / cancel, approval gate bound to payload hash, idempotent
  external actions with unknown-outcome handling.
- ✅ Celery task + beat recovery sweep; DB-polling worker for local dev.
- ✅ Task and approval API (`/api/v1/agents/tasks/`, `/api/v1/approvals/`).
- ✅ The critical disconnect-and-crash test, both as a unit test and live with `kill -9`
  against PostgreSQL + Redis + Celery (`scripts/worker_kill_test.sh`).
- ⬜ LangGraph orchestrator inside steps (with Phase 5).
- ⬜ Admin inspection / safe-retry endpoints (with Phase 11).

## Phase 3: Authentication and student profiles ✅
- ✅ Register (student / employer), login, token refresh, `me`; password validation; role
  cannot be self-assigned or self-changed.
- ✅ Email verification (signed link, 3 days) and password reset (one-hour, single-use link,
  no account probing). Emails print to the console in dev; Brevo/SMTP by env var in production
  (the Brevo sender is written but has not been run against a live Brevo account).
- ✅ Onboarding API: profile, preferences, skills, projects/certifications/experience,
  institution and department lookup (students can add a missing school; stored unverified),
  a `missing` list of what the placement agent still needs, and an explicit completion step.
- ✅ Document upload: size, extension and real-content checks; random stored names; SHA-256
  de-duplication; owner-only download; delete removes the bytes.
- ✅ CV reading as a background agent task (PDF and DOCX). Skills are suggested by literal
  match against the skill vocabulary and stay unconfirmed until the student confirms them.
- ✅ `seed_reference_data`: 45 institutions and 103 skills to start with.
- ⬜ Scanned/image CVs (OCR). They currently fail with a clear message.
- ⬜ Model-based CV parsing (projects, experience, education) arrives with Phase 5.
- ⬜ Cloud file storage. Files are on local disk today; a host with an ephemeral disk
  (Render) needs Cloudinary/S3 before launch (Phase 12).

## Phase 4: Company and opportunity discovery 🟡
- ✅ Company identity resolution: normalized name + website domain, namesakes with different
  sites kept apart, shared hosts (Facebook, Gmail, job boards) never used as identity.
- ✅ Safe fetcher: public addresses only (checked per redirect hop and on the live socket),
  robots.txt obeyed, per-host rate limit, size cap, no logins/CAPTCHA/403 workarounds.
- ✅ Website research workflow (`companies.research_website`, admin-started): reads a
  company's own pages, stores each page as a source, saves contact emails with the page they
  came from, and records which pages mention SIWES / industrial training / internships.
  Mentions are stored as evidence only; no opportunity is created from a keyword.
- ✅ Browse API with filters for companies and opportunities; admin add-company endpoint.
- ⬜ Discovery from search / job APIs (needs an API key; see open decisions).
- ⬜ Turning stored sources into opportunities with an evidence level (needs the research
  agent, Phase 5).
- ⬜ Employer-registered companies (Phase 9). Source freshness re-checks on a schedule.

## Phase 5: AI intelligence and matching 🟡
- ✅ One model seam (`ai_engine/llm.py`): any OpenAI-compatible chat endpoint, two tiers
  (small / large), every call recorded with tokens and cost, identical requests served from
  the stored result, per-user daily and global daily/monthly spend ceilings with an admin
  alert, structured output validated with one repair attempt. Tested against a stand-in
  provider and mocked HTTP; **not yet run against a real provider**.
- ✅ Matching (`opportunities/matching.py`): deterministic, no model. Blockers (wrong course,
  outside the student's states, expired, graduates-only) give no score; otherwise seven
  explained factors with weights in `MATCH_WEIGHTS`. `GET /matches/`.
- ✅ Evidence levels: a company with only a contact address becomes one UNCONFIRMED
  speculative opportunity. With AI on, a level is raised only if the model quotes a sentence
  that is really on a stored page and that sentence says what is claimed.
- ⬜ Embeddings / pgvector semantic similarity. ⬜ LangGraph orchestrator.
- ⬜ Model-based CV parsing and reading the student's free-text request (it is stored, not yet interpreted).

## Phase 6: Document generation ✅
- ✅ Application email and cover letter from the student's confirmed facts only (templates).
  With AI on, a rewritten email is used only if it names no skill the student has not confirmed.
- ✅ Cover letter and any document as PDF; a CV PDF generated from the profile.
- ✅ Versioned documents; the student can edit, which voids any pending approval.

## Phase 7: Persistent agent infrastructure and the placement agent ✅
- ✅ Engine (see above) plus the two product workflows:
  `placement.find` (check profile → pick known companies → research → match → write) and
  `applications.submit` (freeze exact content → student approval → send once → evidence).
- ⬜ Admin inspection / safe-retry endpoints (Phase 11).

## Phase 8: Email integration and application execution 🟡
- ✅ Gmail OAuth with send-only scope, tokens encrypted at rest, disconnect revokes and wipes,
  token refresh, quota/outage retries, timeout treated as "outcome unknown" (never re-sent).
  Tested against a stand-in for Google's API; **not yet run against real Google**.
- ✅ Three delivery channels, each with its own evidence: Gmail (message id), on-platform
  (employer's applicant list), and manual (the student sends it and says so; recorded as the
  student's statement, never as a platform send).
- ⬜ Reply monitoring, classification and follow-ups (needs Gmail's restricted read scope).
- ⬜ Playwright form filling.

## Phase 9: Employer portal ✅ (API)
- ✅ Organization registration; automatic verification by work email on the company domain,
  otherwise platform-admin review; no takeover of an already-managed organization.
- ✅ Postings (draft → publish → close); publishing and applicants need verification.
- ✅ Applicants: only applications delivered to that company, only what the student approved
  sharing; review, interview, offer, reject; student accepts or declines; all notified.

## Also done
- ✅ Notifications API (inbox, unread count, read, per-kind preferences).
- ✅ Student application tracking: list, detail with history, pipeline view, withdraw.

## Web discovery ✅ (built; not yet run against a live search provider)
The product's main path: the student starts a search and the agent goes out and finds
organisations itself. No employer or admin has to add anything.
- ✅ `placement.find` now starts with a web search built only from the student's profile
  (field, states, placement type), through Tavily, Serper or Brave (`SEARCH_PROVIDER`).
- ✅ A search result is only a lead. Job boards, news sites, schools, social pages and
  "how to" articles are set aside before anything is fetched or stored.
- ✅ Each remaining organisation's own website is read (same safe fetcher). It is used only if
  its pages show careers / internship / SIWES information or a recruitment mailbox, and it
  publishes a contact address. With AI on, the model must also agree it is an organisation
  and not a publisher.
- ✅ What is found is labelled "Potentially suitable; no confirmed availability" unless a
  sentence on its own site says it takes students. A state is recorded only if its pages name it.
- ✅ Searches are cached for a day and capped (per search, and per day across all students).
  The task result lists what was searched, what was read and what was set aside, and why.
- ✅ Without a search key the search says so and uses companies already listed.
- The employer portal still exists but is no longer advertised on the site.

## Phase 10: Web app ✅
- ✅ Plain HTML, CSS and JavaScript in `backend/webapp/`, served by Django at the site root.
  No Node, no build step. Screens for every role:
  - Student: overview, placement assistant with live task progress, matches with score
    breakdown, opportunities, applications board and detail (read the letter, approve, edit,
    decline, confirm sending, accept or decline an offer, history, proof of sending),
    documents, profile and skills, SIWES workspace, notifications, settings.
  - Employer: organisation, postings, applicants (shortlist, interview, offer, not selected).
  - Institution: placement overview, students, verify placement, CSV export.
  - Platform admin: operations, verification, agent tasks, companies, audit log.
  - Public: landing, sign-up, sign-in, email confirmation, password reset.
- ✅ Walked through end to end in a headless browser for all four roles
  (`scripts/browser_walkthrough.py`), desktop and phone width.
- ⬜ Interview preparation screen (no backend for it yet). ⬜ React Native mobile app.

## Institution portal ✅
- ✅ An institution administrator (created by a platform admin, sets their own password by
  email link) sees only their own institution: counts by placement state and department,
  student list with filters, CSV export, opening an uploaded acceptance letter, verifying a
  placement. They do not see CVs, messages or which companies a student applied to.

## SIWES workspace ✅
- ✅ Checklist, logbook entries by week, a technical-report outline and defence practice
  questions, all built only from the student's own entries. No model, nothing invented.

## Admin operations ✅
- ✅ Overview (people, companies, applications, placements, task and queue health, AI spend,
  mailboxes), employer and institution verification, failed tasks with safe retry (refused
  when an outside action has an unknown outcome), companies, audit log.

## Privacy ✅
- ✅ Consent recorded at sign-up, download of everything held about you, account deletion
  (password-confirmed) that removes files and personal data and stops running work.
- ⬜ A written privacy policy and terms, and a retention schedule: these need a lawyer's
  wording, not code.

## Not started
- ⬜ Interview preparation. ⬜ Reply monitoring and follow-ups. ⬜ Web-form filling.
- ⬜ Payments (Paystack/Flutterwave) and plan limits. ⬜ Email/push delivery of notifications.
- ⬜ React Native app. ⬜ Scanned-CV reading. ⬜ pgvector, LangGraph.
- ⬜ Phase 12: cloud file storage, deployment.

## Next engineering task
Deployment (Phase 12), then the integrations that need accounts: an AI provider key, a Google
OAuth client, Brevo, Paystack. Each is already wired behind an environment variable.
