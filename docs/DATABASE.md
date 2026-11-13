# NEXINTERN: Database Design

42 tables. Every table has a UUID primary key `id`, `created_at` and `updated_at`.
Migrations live in `backend/apps/<app>/migrations/`. The tables below are generated from the
models, so they match the code.

## Conventions

- **State lives in columns, not blobs.** JSON is used only where the shape is genuinely open:
  workflow inputs/outputs (`agent_tasks.input`, `agent_steps.output`), the approved payload
  snapshot, provider responses kept as evidence, plan limits, and short lists of plain strings
  (preferred states, eligible courses).
- **Uniqueness is enforced by the database**, not by application checks: one application per
  student per opportunity, one submission per idempotency key, one action per idempotency key,
  one step per name per task, one company per domain.
- **Soft deletion** (`deleted_at`) only on `users`, `companies` and `student_documents`, where
  history must survive removal. Everything else deletes for real.
- **Append-only history**: `application_events`, `company_verifications`, `agent_errors`,
  `agent_executions`, `audit_logs`.
- **Money** is stored in minor units (kobo) as integers.

## How the agent tables fit together

```
agent_sessions 1─* agent_tasks 1─* agent_steps        (checkpoint: output of each finished step)
                        │      1─* agent_executions   (one row per worker run; ABANDONED = worker died)
                        │      1─* agent_actions      (one row per external side effect, unique key)
                        │      1─* agent_approvals    (what the user was shown + their decision)
                        │      1─* agent_errors       (every failure, with traceback)
```

`agent_tasks.status` is one of QUEUED, INITIALIZING, RUNNING, WAITING_FOR_APPROVAL, PAUSED,
RETRYING, COMPLETED, PARTIALLY_COMPLETED, FAILED, CANCELLED.

## Application status graph

Enforced in `apps/applications/services.py`:

```
DISCOVERED → RESEARCHING → MATCHED → DOCUMENTS_PREPARED → AWAITING_APPROVAL → APPROVED
   → SUBMITTING* → SUBMITTED** → UNDER_REVIEW → INTERVIEW_INVITED → ACCEPTED | REJECTED
(any pre-terminal state → WITHDRAWN; working states → FAILED → AWAITING_APPROVAL)

*  requires an APPROVED agent_approvals row for this application
** requires an application_submissions row with status SENT or CONFIRMED
```

## Tables

### accounts

| Table | Foreign keys | Uniqueness |
|---|---|---|
| `users` | - | email |

### universities

| Table | Foreign keys | Uniqueness |
|---|---|---|
| `universities` | - | name |
| `departments` | university→universities | (university, name) |
| `university_admin_profiles` | user→users, university→universities | user |

### students

| Table | Foreign keys | Uniqueness |
|---|---|---|
| `student_profiles` | user→users, university→universities, department→departments | user |
| `skills` | - | slug |
| `student_skills` | student→student_profiles, skill→skills | (student, skill) |
| `student_experiences` | student→student_profiles | - |
| `student_documents` | student→student_profiles | - |
| `student_preferences` | student→student_profiles | student |

### employers

| Table | Foreign keys | Uniqueness |
|---|---|---|
| `employer_profiles` | user→users, company→companies | user |

### companies

| Table | Foreign keys | Uniqueness |
|---|---|---|
| `companies` | - | domain |
| `company_locations` | company→companies | (company, state, city) |
| `company_sources` | company→companies | (company, url) |
| `company_contacts` | company→companies, source→company_sources | (company, kind, value) |
| `company_verifications` | company→companies, source→company_sources, verified_by→users | - |

### opportunities

| Table | Foreign keys | Uniqueness |
|---|---|---|
| `opportunities` | company→companies, source→company_sources, posted_by→users | - |
| `opportunity_skills` | opportunity→opportunities, skill→skills | (opportunity, skill) |
| `opportunity_locations` | opportunity→opportunities | (opportunity, state, city) |

### applications

| Table | Foreign keys | Uniqueness |
|---|---|---|
| `applications` | student→student_profiles, opportunity→opportunities | (student, opportunity) |
| `application_documents` | application→applications, source_document→student_documents, ai_generation→ai_generations | (application, kind, version) |
| `application_submissions` | application→applications, approval→agent_approvals | idempotency_key |
| `application_events` | application→applications, actor→users | - |
| `interviews` | application→applications | - |
| `offers` | application→applications | application |

### agents

| Table | Foreign keys | Uniqueness |
|---|---|---|
| `agent_sessions` | user→users | - |
| `agent_tasks` | user→users, session→agent_sessions | - |
| `agent_steps` | task→agent_tasks | (task, name) |
| `agent_executions` | task→agent_tasks | - |
| `agent_actions` | task→agent_tasks, step→agent_steps | idempotency_key |
| `agent_approvals` | task→agent_tasks, step→agent_steps, user→users, application→applications | (task, step, kind) |
| `agent_errors` | task→agent_tasks, step→agent_steps, execution→agent_executions | - |

### ai_engine

| Table | Foreign keys | Uniqueness |
|---|---|---|
| `ai_generations` | user→users, task→agent_tasks | - |
| `ai_usage_records` | generation→ai_generations, user→users, task→agent_tasks | generation |

### integrations

| Table | Foreign keys | Uniqueness |
|---|---|---|
| `email_accounts` | user→users | (user, provider, email_address) |
| `email_messages` | account→email_accounts, application→applications | (account, provider_message_id) |

### notifications

| Table | Foreign keys | Uniqueness |
|---|---|---|
| `notifications` | user→users | - |
| `notification_preferences` | user→users | (user, kind) |

### subscriptions

| Table | Foreign keys | Uniqueness |
|---|---|---|
| `plans` | - | code |
| `subscriptions` | user→users, plan→plans | - |
| `payments` | user→users, subscription→subscriptions | reference |

### audit

| Table | Foreign keys | Uniqueness |
|---|---|---|
| `audit_logs` | actor→users | - |