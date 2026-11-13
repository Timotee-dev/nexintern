#!/usr/bin/env bash
# Live proof of persistent execution, against real PostgreSQL + Redis + Celery.
#
#   1. A user starts a task over HTTP and the client disconnects.
#   2. Celery worker A picks it up and completes the first step.
#   3. Worker A is killed with SIGKILL in the middle of the second step.
#   4. Worker B + beat start. The recovery sweep finds the orphaned task once the lease expires.
#   5. Worker B resumes from the checkpoint and finishes; the client reconnects and reads the result.
#
# Requires DATABASE_URL and REDIS_URL to point at disposable instances. Linux/macOS only.
set -euo pipefail
cd "$(dirname "$0")/../backend"

: "${DATABASE_URL:?set DATABASE_URL}" "${REDIS_URL:?set REDIS_URL}"
export AGENT_LEASE_SECONDS=6 AGENT_RECOVERY_INTERVAL=2 AGENT_REDISPATCH_GRACE_SECONDS=5 LOG_LEVEL=WARNING
PORT=8765; API="http://127.0.0.1:$PORT/api/v1"; LOGS=$(mktemp -d)
EMAIL="selftest-$RANDOM@example.com"; PASSWORD="selftest-$RANDOM-$RANDOM"

cleanup() { pkill -9 -f "celery -A config" 2>/dev/null || true; kill "${SERVER:-0}" 2>/dev/null || true; }
trap cleanup EXIT
json() { python -c "import sys,json; print(json.load(sys.stdin)$1)"; }

python manage.py migrate -v 0
python manage.py shell -c "
from apps.accounts.models import User, Role
User.objects.create_user(email='$EMAIL', password='$PASSWORD', full_name='Self Test', role=Role.PLATFORM_ADMIN)"
python manage.py runserver $PORT --noreload >"$LOGS/server.log" 2>&1 & SERVER=$!
sleep 3

TOKEN=$(curl -s "$API/auth/login/" -H 'Content-Type: application/json' -d "{\"email\":\"$EMAIL\",\"password\":\"$PASSWORD\"}" | json "['access']")
TASK=$(curl -s "$API/agents/tasks/" -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
  -d '{"workflow":"system.selftest","input":{"seconds":8}}' | json "['id']")
echo "1. task $TASK queued over HTTP; client disconnected"
status() { python manage.py shell -c "
from apps.agents.models import AgentTask
t = AgentTask.objects.get(pk='$TASK'); print(t.status, t.current_step or '-')" 2>/dev/null | tail -1; }

celery -A config worker -n A@%h --concurrency=1 -l WARNING >"$LOGS/worker-a.log" 2>&1 &
for _ in $(seq 30); do [[ "$(status)" == "RUNNING work" ]] && break; sleep 1; done
echo "2. worker A: $(status)"
[[ "$(status)" == "RUNNING work" ]] || { echo "FAIL: worker A never reached the second step"; cat "$LOGS/worker-a.log"; exit 1; }

pkill -9 -f "celery -A config worker -n A@" && echo "3. worker A killed with SIGKILL"
sleep 1; echo "   task left as: $(status) (orphaned, lease still held by the dead worker)"

celery -A config worker -n B@%h --concurrency=1 -B -l WARNING >"$LOGS/worker-b.log" 2>&1 &
echo "4. worker B + beat started"
for _ in $(seq 60); do [[ "$(status)" == COMPLETED* ]] && break; sleep 1; done

echo "5. client reconnects:"
curl -s "$API/agents/tasks/$TASK/" -H "Authorization: Bearer $TOKEN" | python -c "
import sys, json
t = json.load(sys.stdin)
print('   status :', t['status'])
print('   steps  :', [(s['name'], s['status'], 'attempts=%d' % s['attempt_count']) for s in t['steps']])
print('   result :', t['result'])
r = t['result'] or {}
ok = t['status'] == 'COMPLETED' and t['steps'][0]['attempt_count'] == 1 and r.get('prepared_by') != r.get('finished_by')
print('PASS: resumed from checkpoint on a different worker' if ok else 'FAIL')
sys.exit(0 if ok else 1)"
