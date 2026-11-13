# NEXINTERN: Implementation Plan

Legend: ✅ done and tested · 🟡 partly done · ⬜ not started.
"Done" means working code with passing tests, never a mockup.

## Phase 1: Architecture and repository structure ✅
- Architecture decisions (`docs/ARCHITECTURE.md`), this plan, database design (`docs/DATABASE.md`).
- Repository: `backend/` (Django), `docs/`, `scripts/`. `frontend/`, `mobile/`, `infrastructure/`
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

## Not started
- ⬜ Automatic company discovery from search / job APIs (needs an API key).
- ⬜ University portal. ⬜ Interview preparation. ⬜ SIWES documentation workspace.
- ⬜ Phase 10: frontend (React + TypeScript), then React Native.
- ⬜ Phase 11: payments (Paystack/Flutterwave) and plan limits, admin operations dashboard,
  email/push delivery of notifications, account deletion, NDPA compliance work.
- ⬜ Phase 12: cloud file storage, deployment, end-to-end browser tests.

## Next engineering task
The frontend (Phase 10): every endpoint a student and an employer need now exists, and nothing
in it requires an external account. In parallel, connect a real AI provider and a real Google
OAuth client and run the two "not yet run against" items above for real.
