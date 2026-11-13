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

## Phase 5: AI intelligence and matching ⬜
- LLM provider interface, structured output, model tiering, usage + cost records, spend limits.
- Embeddings + pgvector; hybrid matcher with configurable weights and per-factor explanations.
- LangGraph orchestrator; Student Profile, Discovery, Research and Matching agents as workflows.

## Phase 6: Document generation ⬜
- CV, cover letter, SIWES application letter, application email: generated only from confirmed
  profile data, each traceable to an `ai_generations` row; PDF export; versioning.

## Phase 8: Email integration and application execution ⬜
- Gmail OAuth (connect / disconnect / revoke), encrypted tokens.
- Send approved applications through `ctx.action` with Sent-folder verification.
- Reply monitoring, classification, application status updates, follow-up drafts.
- Playwright worker for supported web forms; pause for human verification.

## Phase 9: Employer portal ⬜
## Phase 10: Frontend (React + TypeScript), then React Native ⬜
## Phase 11: Monitoring, payments (Paystack/Flutterwave), security hardening, NDPA compliance ⬜
## Phase 12: End-to-end tests and deployment (Render) ⬜

## Next engineering task
Phase 5: the LLM provider layer with usage/cost tracking and spend limits, then the research
agent (sources → opportunities with evidence levels) and the hybrid matcher. This is the first
phase that needs an external account: an AI provider API key.
