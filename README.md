# NEXINTERN

AI-assisted SIWES / industrial training / internship placement platform.

**Current state: backend foundation.** Data model, authentication, and the durable agent-task
engine are built and tested. There is no AI, discovery, email sending or frontend yet.
See `docs/IMPLEMENTATION_PLAN.md` for exactly what is and is not done.

## Run locally (Windows, no PostgreSQL or Redis needed)

```
cd backend
python -m pip install -r requirements\base.txt
python manage.py migrate
python manage.py test tests
python manage.py createsuperuser
python manage.py runserver
```

In a second terminal, run the agent worker (polls the database):

```
cd backend
python manage.py agent_worker
```

API docs: http://127.0.0.1:8000/api/v1/docs/ · Admin: http://127.0.0.1:8000/admin/

## Run like production

Set `DATABASE_URL` and `REDIS_URL` (see `backend/.env.example`), then run three processes:

```
gunicorn config.wsgi                        # web
celery -A config worker -l INFO             # agent workers (on Windows add --pool=solo)
celery -A config beat -l INFO               # recovery sweep
```

`scripts/worker_kill_test.sh` proves crash recovery on a real PostgreSQL + Redis + Celery
stack by killing a worker mid-task (Linux/macOS).

## API so far

| Method | Path | |
|---|---|---|
| GET | `/api/v1/health/` | database / Redis check |
| POST | `/api/v1/auth/register/` | student or employer sign-up |
| POST | `/api/v1/auth/login/`, `/refresh/` | JWT |
| GET/PATCH | `/api/v1/auth/me/` | own account |
| POST | `/api/v1/agents/tasks/` | start a task → 202 + id |
| GET | `/api/v1/agents/tasks/`, `/{id}/` | own tasks, with steps and pending approvals |
| POST | `/api/v1/agents/tasks/{id}/pause/`, `/resume/`, `/cancel/` | |
| GET | `/api/v1/approvals/?status=pending` | own approval requests |
| POST | `/api/v1/approvals/{id}/approve/`, `/reject/` | |

The only workflow registered today is `system.selftest` (admins only), an infrastructure
diagnostic. Product workflows arrive with the agent phases.

## Docs

- `docs/ARCHITECTURE.md`: decisions and open questions
- `docs/IMPLEMENTATION_PLAN.md`: phases and status
- `docs/DATABASE.md`: tables and rules
