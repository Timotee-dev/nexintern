# NEXINTERN: Architecture Decisions

Status: living document. Last updated after the backend loop was completed (Phases 3-9, with gaps listed in the plan).

## 1. Shape of the system

```
React web / React Native  ──HTTPS──▶  Django REST API  ──▶  PostgreSQL  (source of truth)
   (control surface only)                 │                      ▲
                                          │ "look at task X"     │ leases, checkpoints,
                                          ▼                      │ approvals, action records
                                        Redis  ──▶  Celery workers + beat
                                                     (run the agent workflows)
```

The client never runs or keeps alive any agent work. It starts a task (gets an id back in the
same request), and later reads state. Everything between those two moments happens on workers.

## 2. Decisions

**D1. PostgreSQL is the queue of record; Redis is only a hint.**
A task is a row (`agent_tasks`). Redis carries "please look at task X" messages and nothing
else. If Redis is flushed or a message is lost, a beat job (`agents.recover`, every 30 s) finds
due tasks in the database and re-dispatches them. Consequence: Redis can be replaced or lost
without losing work, and local development needs no Redis at all (`manage.py agent_worker`
polls the database).

**D2. Workers hold a lease; a dead worker's lease expires.**
To run a task a worker writes `lease_owner` + `lease_expires_at` under a row lock and refreshes
it at every step (and on `ctx.heartbeat()` inside long steps). Every state write is conditional
on still owning the lease, so a worker that was merely slow cannot overwrite the worker that
replaced it. This, not Celery's `acks_late`, is what makes a `kill -9` recoverable.

**D3. Steps are checkpoints.**
A workflow is an ordered list of named steps. A step's output is committed to `agent_steps`
when it finishes; a resumed task skips completed steps and receives their outputs. Work is
repeated only for the one step that was in flight.

**D4. External side effects are recorded before and after, keyed for idempotency.**
`ctx.action(kind, key, fn)` writes an `agent_actions` row (unique key) before calling out and
the response after. On resume: succeeded → return the recorded response, don't call again;
started-but-never-finished → the outcome is *unknown*, so ask a verifier (e.g. "is it in the
Gmail Sent folder?") or stop for human review. It is never blindly repeated. A duplicate
application email is worse than a paused task.

**D5. Approval is a state, and it binds to exact content.**
`ctx.require_approval(kind, payload)` parks the task as `WAITING_FOR_APPROVAL` (no worker is
held). The approval stores the payload and its SHA-256. When the step re-runs after the
decision, the payload it is about to execute must hash identically or the step refuses. Only
the addressed user can decide; admins cannot approve for a student.

**D6. An application's status can only move through `applications.services.transition()`.**
It enforces the state graph and two hard guards: `SUBMITTING` requires an approved approval;
`SUBMITTED` requires a submission record that a real channel accepted. A drafted email cannot
be reported as a submitted application because the database will not accept the transition.

**D7. Budgets are per task and finite.** Retry count, total executing time (waiting for a human
does not count) and tool calls each have a ceiling stored on the task. Spending limits per
user/day/global are added with the AI layer (Phase 5).

**D8. LangGraph sits inside steps, not underneath them.** (Decided, not yet implemented.)
The durability boundary is our own step table, which we can query, display to the student and
reason about transactionally with the rest of the data. LangGraph will be used in Phase 5/7
for what it is good at: the orchestrator's routing between specialist agents and tool-calling
loops *within* a step, with its checkpointer pointed at PostgreSQL. Reason for not making
LangGraph's checkpointer the system of record: approvals, action idempotency and application
status must commit atomically with task state, in tables the API can serve directly.

**D9. Roles are data; isolation is in the queryset.** One `users` table with a role. Every
endpoint scopes its queryset to the caller (a student asking for someone else's task gets 404,
not 403). Self-registration can only create STUDENT or EMPLOYER. University admins are bound
to one institution through `university_admin_profiles`.

**D10. Providers behind seams.** LLM, email, payments, file storage and search each get one
interface with one implementation to start (Phases 5, 8, 11). Nothing provider-specific in
models: e.g. `email_accounts.provider`, `payments.provider`.

**D11. Evidence levels are stored, not inferred.** `opportunities.evidence_level` has the five
levels from the spec (confirmed SIWES → unverified). The UI shows the stored level; nothing in
the system may present a company as "accepting interns" above its recorded evidence.

**D12. One door to the outside web.** Every outbound page fetch goes through
`companies/fetcher.py`. It refuses anything that is not a public http(s) page, obeys
robots.txt, rate-limits per host and never works around a login, 403 or CAPTCHA. What comes
back is treated as data: fixed rules pull out emails, links and keyword mentions. Page text
never reaches a code path that can change permissions, verification status or start work
(there is a test with an injection attempt in the page).

**D13. Nothing about a student is asserted without the student.** CV reading only suggests
skills that literally appear in the text and exist in the vocabulary, marked unconfirmed.
Matching and document generation will read confirmed data only.

**D14. A keyword is not an opening.** Website research records "this page mentions SIWES" with
the URL. Creating an opportunity, and choosing its evidence level, is a separate, later
decision made from stored sources.

**D15. No model produces a number or a fact.** Match scores come from fixed, weighted rules a
student can read. Evidence levels move only on a quote verified against stored page text.
Letters are assembled from confirmed profile facts; a model may rephrase but its draft is
discarded if it mentions an unconfirmed skill. The product works with AI switched off.

**D16. One application, one submission task.** `placement.find` ends by starting an
`applications.submit` task per application. Each freezes the exact message, attachments (by
hash), destination and sending address into the approval payload; approval of one application
never covers another, and editing an application voids its pending approval.

**D17. "Submitted" names its evidence.** Gmail: provider message id. On-platform: the
application is in the verified employer's applicant list. Manual: the student's own statement,
stored as such. A drafted or approved-but-unsent application stays APPROVED.

**D18. Send-only Gmail first.** Sending needs one sensitive scope. Reading replies needs a
restricted scope with a separate Google audit, so reply monitoring is a later, separate opt-in.

**D19. Employers see what was shared, nothing else.** An employer reads an application through
the approval payload behind its delivery, and can download a student file only if that exact
file (by hash) was in that payload.

**D20. The web app is plain HTML, CSS and JavaScript served by Django.** One origin, no build
step, no Node on the developer's machine. ES modules, a small `h()` helper and a router;
every value from the API is written as a text node, never as HTML. The brief asked for React
and TypeScript; this was chosen instead at the owner's request to match the stack he already
maintains. The API is unchanged, so a React or React Native client can be added later.

**D21. The agent finds the organisations; nobody has to list them.** Discovery is the first
step of every placement search. Search results are untrusted leads: filtered by fixed rules,
then judged on the organisation's own pages, then labelled with the evidence actually found.
A company that only a web search vouches for carries that provenance (`company_verifications`,
method `web_search`) and passes an "is this an employer" gate that admin-added and
employer-registered companies skip. Employer self-registration remains but is not the supply.

**D22. One command runs it, and it looks after itself.** `manage.py up` starts the web server
and the agent worker together. In dev both reload on code or `.env` changes; in production it
migrates, then supervises gunicorn and the worker and restarts whichever exits. The worker
polls PostgreSQL directly, so the smallest deployment is one always-on process plus a database.
Celery and Redis remain supported for when one worker is not enough. Web app files are served
with `Cache-Control: no-cache`, so a browser never keeps showing an older version.

## 3. Deviations from the brief, and why

| Brief | What was done | Why |
|---|---|---|
| PostgreSQL only | PostgreSQL in production (enforced at startup); SQLite allowed in dev | Lets the project run on a Windows laptop with zero services. The test suite passes on both. |
| `AGENT_EXECUTIONS` = external actions | Split in two: `agent_executions` (one worker run of a task) and `agent_actions` (one external side effect) | They answer different questions ("which worker ran this?" vs "did this email go out?"). |
| pytest implied | Django's test runner | One fewer dependency; `python manage.py test tests` works everywhere. |

## 4. Open decisions that need the product owner

1. **LLM provider and budget.** A multi-user SaaS needs a metered API key (not a personal
   subscription login). Research + document generation per student costs real money per run;
   the ₦1,500–₦5,000 tiers need to be checked against measured cost per placement task in Phase 5.
2. **Hosting cost of persistence.** The non-negotiable requirement needs an always-on worker
   process and Redis in addition to the web service. Confirm the Render plan covers a
   background worker before launch.
3. **Gmail access.** Reading replies requires Gmail scopes that Google classifies as
   restricted; a public app must pass Google's verification before non-test users can connect.
   Sending-only is far easier to get approved. This affects the Phase 8 timeline.
5. **Search provider for discovery.** Finding companies the platform does not know yet needs
   a search or jobs API (key + cost). Until then companies enter through admins and, later,
   employer registration.
6. **File storage.** Uploads are on local disk. Render's disk does not persist across
   deploys, so Cloudinary or S3 must be wired in before launch.
4. **Plan limits.** The brief gives prices but not the per-plan limits (tasks, applications,
   etc.). Needed before Phase 11.
