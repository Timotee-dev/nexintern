# NEXINTERN

AI-assisted SIWES / industrial training / internship placement platform.

**Current state: a working web app on a working backend.** Open the site root and you get the
product: students onboard, upload a CV, start the placement assistant, review and approve each
application, and track it to an offer; employers post openings and manage applicants;
institutions follow their students' placements; admins run the platform.

The placement assistant searches the web for organisations that fit the student's profile,
reads their websites and prepares applications. That needs one key: `SEARCH_PROVIDER` and
`SEARCH_API_KEY` (Tavily, Serper or Brave). Without it, it only considers companies already listed.

Everything else runs with no external accounts (rule-based matching, template letters). Optional keys switch
on AI wording and evidence checks (`LLM_*`), Gmail sending (`GOOGLE_*`) and real emails
(`BREVO_API_KEY`); none of those three has been run against the live service yet.
Not built: payments, reply monitoring, mobile app, deployment.
See `docs/IMPLEMENTATION_PLAN.md`.

## Run locally (Windows, no PostgreSQL or Redis needed)

```
cd backend
python -m pip install -r requirements\base.txt
python manage.py migrate
python manage.py seed_reference_data
python manage.py createsuperuser
python manage.py up 8005
```

`up` starts the web server and the agent worker together. Both restart themselves when code or
`backend/.env` changes, so there is nothing to restart by hand. Ctrl+C stops both.

Web app: http://127.0.0.1:8005/ · API docs: /api/v1/docs/ · Django admin: /admin/
The account from `createsuperuser` signs in to the web app as the platform admin.

## Run on a host

One start command: `python manage.py up` (also in `backend/Procfile`). With
`NEXINTERN_ENV=production` it applies migrations, collects static files, then runs gunicorn and
the agent worker side by side and starts either one again if it exits. Install
`requirements/production.txt`. Required settings: `DJANGO_SECRET_KEY`, `DATABASE_URL`
(PostgreSQL), `ALLOWED_HOSTS`; the host supplies `PORT`. No Redis is needed: the worker reads
tasks from the database. The host must keep the process running all the time (a plan that
sleeps when idle would pause searches).

Still to do before a public launch: cloud file storage for uploads (they are on local disk).

`scripts/worker_kill_test.sh` proves crash recovery on PostgreSQL + Redis + Celery (the
optional larger-scale setup); `scripts/browser_walkthrough.py` drives the web app end to end.

## API so far

| Method | Path | |
|---|---|---|
| GET | `/api/v1/health/` | database / Redis check |
| POST | `/api/v1/auth/register/` | student or employer sign-up |
| POST | `/api/v1/auth/login/`, `/refresh/` | JWT |
| GET/PATCH | `/api/v1/auth/me/` | own account |
| POST | `/api/v1/auth/verify-email/request/`, `/confirm/` | email verification |
| POST | `/api/v1/auth/password-reset/request/`, `/confirm/` | password reset |
| GET/PATCH | `/api/v1/students/me/` | profile + preferences + what is still missing |
| POST | `/api/v1/students/me/complete-onboarding/` | |
| GET/POST/DELETE | `/api/v1/students/me/skills/`, `/{id}/confirm/` | skills (CV suggestions need confirming) |
| CRUD | `/api/v1/students/me/experiences/` | projects, certifications, experience |
| GET/POST | `/api/v1/universities/?search=`, `/{id}/departments/` | institution lookup |
| GET/POST/DELETE | `/api/v1/documents/`, `/{id}/download/`, `/{id}/text/` | private documents |
| GET | `/api/v1/companies/`, `/api/v1/opportunities/` | browse with filters |
| GET | `/api/v1/matches/` | ranked opportunities with score breakdown |
| GET | `/api/v1/students/me/cv.pdf` | CV generated from the profile |
| GET | `/api/v1/applications/`, `/{id}/`, `/pipeline/` | the student's applications and history |
| POST | `/api/v1/applications/{id}/revise/`, `/withdraw/`, `/confirm-manual-submission/` | |
| POST | `/api/v1/applications/{id}/offer/accept/`, `/offer/decline/` | |
| GET/POST | `/api/v1/email/connect/`, `/accounts/`, `/accounts/{id}/disconnect/` | Gmail (send-only) |
| GET/POST | `/api/v1/notifications/`, `/unread-count/`, `/{id}/read/`, `/read-all/`, `/preferences/` | |
| GET/POST | `/api/v1/employers/organization/` | employer: register organization |
| CRUD | `/api/v1/employers/opportunities/`, `/{id}/publish/`, `/{id}/close/` | employer: postings |
| GET/POST | `/api/v1/employers/applicants/`, `/{id}/review/`, `/invite-to-interview/`, `/offer/`, `/reject/` | employer: applicants |
| GET/POST | `/api/v1/admin/employers/`, `/{id}/verify/` | admin: verify employers |
| POST | `/api/v1/companies/`, `/{id}/research/` | admin: add a company, read its website |
| POST | `/api/v1/agents/tasks/` | start a task → 202 + id |
| GET | `/api/v1/agents/tasks/`, `/{id}/` | own tasks, with steps and pending approvals |
| POST | `/api/v1/agents/tasks/{id}/pause/`, `/resume/`, `/cancel/` | |
| GET | `/api/v1/approvals/?status=pending` | own approval requests |
| POST | `/api/v1/approvals/{id}/approve/`, `/reject/` | |

Workflows: `placement.find` (student), `applications.submit` (started per application),
`documents.extract_cv` (started by a CV upload), `companies.research_website` (admin),
`system.selftest` (admin diagnostic).

## Docs

- `docs/ARCHITECTURE.md`: decisions and open questions
- `docs/IMPLEMENTATION_PLAN.md`: phases and status
- `docs/DATABASE.md`: tables and rules
