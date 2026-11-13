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

## Phase 3: Authentication and student profiles 🟡
- ✅ Register (student / employer), login, token refresh, `me`; password validation; role
  cannot be self-assigned or self-changed.
- ⬜ Email verification, password reset.
- ⬜ Onboarding API: profile, preferences, skills, experiences; university/department lookup.
- ⬜ Document upload: type/size validation, hashing, private storage, authorized download.
- ⬜ CV text extraction, with a review-and-confirm step (extracted items stay `confirmed=false`).

## Phase 4: Company and opportunity discovery ⬜
- Company identity resolution (normalized name + domain) and merge.
- Fetcher with SSRF protection, robots.txt and rate-limit respect; sources stored as evidence.
- Search-API adapter; employer-registered companies; evidence-level assignment rules.
- Browse / filter / search API.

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
Finish Phase 3: onboarding API, document upload with authorized download, CV extraction with
student confirmation. No external accounts are needed for it.
