"""
Durable workflow kernel.

A workflow is an ordered list of steps. The kernel guarantees:

  * State lives in PostgreSQL. Redis only carries "please look at task X" hints; if a hint is
    lost, the recovery sweep finds the task in the database and re-dispatches it.
  * A worker must hold a time-limited lease to run a task. If the worker dies, the lease
    expires and another worker takes over.
  * Each completed step is a checkpoint. A resumed task skips completed steps.
  * External side effects go through `ctx.action()`, keyed by an idempotency key, so a resumed
    or retried task cannot perform the same action twice.
  * Human approval is a first-class wait state, not a blocked worker.
  * Nothing here knows about HTTP, browsers or devices. Only an explicit cancel cancels a task.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import random
import socket
import traceback
import uuid
from dataclasses import dataclass
from datetime import timedelta
from typing import Any, Callable

from django.conf import settings
from django.core.serializers.json import DjangoJSONEncoder
from django.db import transaction
from django.db.models import F, Q
from django.utils import timezone

from apps.notifications.models import NotificationKind, notify

from .models import (
    ACTIVE, RUNNABLE, TERMINAL,
    AgentAction, AgentApproval, AgentError, AgentExecution, AgentStep, AgentTask, TaskStatus,
)

log = logging.getLogger("nexintern.agents")
Outcome = AgentExecution.Outcome


# --- errors a step may raise --------------------------------------------------
class RetryableError(Exception):
    """Transient failure (provider down, rate limit). Retried with backoff within the task's budget."""


class PermanentError(Exception):
    """Retrying will not help. Fails the step immediately."""


class OutcomeUnknown(PermanentError):
    """Raised inside ctx.action() when a call may or may not have gone through (e.g. a timeout)."""


class WaitForApproval(Exception):
    def __init__(self, approval):
        super().__init__(f"waiting for approval {approval.pk}")
        self.approval = approval


class LeaseLost(Exception):
    """Another worker owns the task now (or it was cancelled). Stop without touching task state."""


class UnknownWorkflow(Exception):
    pass


# --- workflow registry --------------------------------------------------------
@dataclass(frozen=True)
class Step:
    name: str
    fn: Callable[["StepContext"], dict | None]
    critical: bool = True  # a non-critical step may fail; the task then ends PARTIALLY_COMPLETED


@dataclass(frozen=True)
class Workflow:
    name: str
    steps: tuple[Step, ...]
    user_startable: bool = False
    description: str = ""


_REGISTRY: dict[str, Workflow] = {}


def register(workflow: Workflow) -> Workflow:
    names = [s.name for s in workflow.steps]
    if not names or len(names) != len(set(names)):
        raise ValueError(f"Workflow {workflow.name!r} needs at least one step and unique step names")
    _REGISTRY[workflow.name] = workflow
    return workflow


def get_workflow(name: str) -> Workflow:
    try:
        return _REGISTRY[name]
    except KeyError:
        raise UnknownWorkflow(name) from None


def payload_hash(payload: Any) -> str:
    return hashlib.sha256(json.dumps(payload, sort_keys=True, cls=DjangoJSONEncoder).encode()).hexdigest()


# --- what a step can do -------------------------------------------------------
class StepContext:
    def __init__(self, task: AgentTask, step: AgentStep, worker_id: str, outputs: dict[str, Any]):
        self.task, self.step, self.worker_id = task, step, worker_id
        self.input: dict = task.input
        self.outputs = outputs  # outputs of completed earlier steps, by step name

    def heartbeat(self) -> None:
        """Call during long work to keep the lease. Raises LeaseLost if the task was taken away."""
        _update_owned(self.task.pk, self.worker_id, **_lease_fields())

    def use_tool_call(self, n: int = 1) -> None:
        """Count a tool/model call against the task's budget; a runaway loop hits the ceiling and stops."""
        AgentTask.objects.filter(pk=self.task.pk).update(tool_calls_used=F("tool_calls_used") + n)
        self.task.refresh_from_db(fields=["tool_calls_used", "max_tool_calls"])
        if self.task.tool_calls_used > self.task.max_tool_calls:
            raise PermanentError(f"Tool-call budget exhausted ({self.task.max_tool_calls})")

    def action(self, kind: str, key: str, fn: Callable[[], dict | None], *, request: dict | None = None,
               verify: Callable[[], dict | None] | None = None) -> dict | None:
        """
        Perform an external side effect at most once.

        `key` identifies the action within this task (e.g. "send-application:<application id>").
        If an earlier attempt already succeeded, its recorded response is returned and `fn` is not
        called. If an earlier attempt started but never reported back (the worker died mid-call),
        the outcome is unknown: `verify()` is asked whether it actually happened; without a
        verifier the action is NOT repeated and the step fails for human review.
        """
        idem = f"{self.task.pk}:{key}"
        with transaction.atomic():
            row, created = AgentAction.objects.select_for_update().get_or_create(
                idempotency_key=idem, defaults={"task": self.task, "step": self.step, "kind": kind, "request": request or {}}
            )
            if row.status == AgentAction.Status.SUCCEEDED:
                return row.response
            interrupted = not created and row.status == AgentAction.Status.STARTED
            row.status, row.attempts = AgentAction.Status.STARTED, row.attempts + 1
            row.save(update_fields=["status", "attempts", "updated_at"])

        if interrupted:
            if verify is None:
                raise PermanentError(f"Action {kind!r} was interrupted and its outcome is unknown; not repeating it")
            found = verify()
            if found is not None:
                row.status, row.response = AgentAction.Status.SUCCEEDED, found
                row.save(update_fields=["status", "response", "updated_at"])
                return found
        try:
            response = fn()
        except OutcomeUnknown as exc:
            row.error = str(exc)  # stays STARTED: it must be verified, never blindly repeated
            row.save(update_fields=["error", "updated_at"])
            raise
        except Exception as exc:
            row.status, row.error = AgentAction.Status.FAILED, f"{type(exc).__name__}: {exc}"
            row.save(update_fields=["status", "error", "updated_at"])
            raise
        row.status, row.response = AgentAction.Status.SUCCEEDED, response
        row.save(update_fields=["status", "response", "updated_at"])
        return response

    def request_approval(self, kind: str, payload: dict, *, application=None, expires_in: timedelta | None = None) -> AgentApproval:
        """
        Create (or fetch) an approval request without waiting. Lets a step ask for several
        decisions at once: request them all, then `raise WaitForApproval` if any is PENDING.

        `payload` must be built from checkpointed data so it is identical when the step re-runs
        after the decision: an approval only counts for the exact payload the user saw.
        """
        digest = payload_hash(payload)
        approval, created = AgentApproval.objects.get_or_create(
            task=self.task, step=self.step, kind=kind,
            defaults={
                "user": self.task.user, "application": application, "payload": payload, "payload_hash": digest,
                "expires_at": timezone.now() + expires_in if expires_in else None,
            },
        )
        if created:
            notify(self.task.user, NotificationKind.APPROVAL_REQUESTED, "Your approval is needed",
                   data={"task_id": str(self.task.pk), "approval_id": str(approval.pk)})
        if approval.status == AgentApproval.Status.PENDING and approval.expires_at and approval.expires_at <= timezone.now():
            approval.status = AgentApproval.Status.EXPIRED
            approval.save(update_fields=["status", "updated_at"])
        if approval.status == AgentApproval.Status.APPROVED and approval.payload_hash != digest:
            raise PermanentError("What is about to be executed differs from what was approved; refusing")
        return approval

    def require_approval(self, kind: str, payload: dict, *, application=None, expires_in: timedelta | None = None) -> AgentApproval:
        """Park the task until the user decides. Returns the approval once decided (check `.status`)."""
        approval = self.request_approval(kind, payload, application=application, expires_in=expires_in)
        if approval.status == AgentApproval.Status.PENDING:
            raise WaitForApproval(approval)
        if approval.status == AgentApproval.Status.EXPIRED:
            raise PermanentError("Approval request expired")
        return approval


# --- task creation and dispatch ----------------------------------------------
def create_task(user, workflow_name: str, input: dict | None = None, session=None) -> AgentTask:
    get_workflow(workflow_name)
    task = AgentTask.objects.create(user=user, workflow=workflow_name, input=input or {}, session=session)
    dispatch(task.pk)
    return task


def dispatch(task_id, countdown: float = 0) -> None:
    """Hint a worker to look at the task. Best effort by design: the database is the queue of record."""
    if settings.AGENT_DISPATCH != "celery":
        return  # `manage.py agent_worker` polls the database instead

    def _send():
        try:
            from .tasks import run_agent_task

            run_agent_task.apply_async(args=[str(task_id)], countdown=max(0, int(countdown)))
        except Exception:
            log.exception("dispatch failed; recovery sweep will pick the task up", extra={"task_id": str(task_id)})

    transaction.on_commit(_send)


def find_runnable(grace_seconds: float | None = None, limit: int = 100) -> list:
    """
    Tasks that need a worker right now:
      * a worker died holding them (lease expired), or
      * they are queued/retrying, due, and nobody picked them up within the grace period
        (the Redis hint was lost, or we run without Redis).
    """
    now = timezone.now()
    grace = settings.AGENT_REDISPATCH_GRACE_SECONDS if grace_seconds is None else grace_seconds
    stale = Q(status__in=ACTIVE, lease_expires_at__lt=now)
    due = Q(status__in=RUNNABLE, updated_at__lte=now - timedelta(seconds=grace)) & (
        Q(next_run_at__isnull=True) | Q(next_run_at__lte=now)
    )
    return list(AgentTask.objects.filter(stale | due).order_by("created_at").values_list("pk", flat=True)[:limit])


# --- execution ----------------------------------------------------------------
def new_worker_id() -> str:
    return f"{socket.gethostname()}:{os.getpid()}:{uuid.uuid4().hex[:8]}"


def _lease_fields() -> dict:
    now = timezone.now()
    return {"lease_expires_at": now + timedelta(seconds=settings.AGENT_LEASE_SECONDS), "heartbeat_at": now}


def _update_owned(task_id, worker_id: str, **fields) -> None:
    """Write task state only if this worker still holds the lease."""
    updated = AgentTask.objects.filter(pk=task_id, lease_owner=worker_id).update(updated_at=timezone.now(), **fields)
    if not updated:
        raise LeaseLost(str(task_id))


def _claim(task_id, worker_id: str):
    now = timezone.now()
    with transaction.atomic():
        task = AgentTask.objects.select_for_update().filter(pk=task_id).first()
        if task is None:
            return None
        if task.status in RUNNABLE:
            if task.next_run_at and task.next_run_at > now:
                return None  # retry not due yet
        elif task.status in ACTIVE:
            if task.lease_expires_at and task.lease_expires_at > now:
                return None  # a live worker has it
            task.executions.filter(outcome=Outcome.RUNNING).update(outcome=Outcome.ABANDONED, ended_at=now)
            task.steps.filter(status=AgentStep.Status.RUNNING).update(status=AgentStep.Status.PENDING)
            log.warning("recovering task from dead worker", extra={"task_id": str(task.pk), "trace_id": str(task.trace_id), "dead_worker": task.lease_owner})
        else:
            return None  # paused, waiting for approval, or finished

        if task.cancel_requested:
            task.status, task.finished_at, task.lease_owner, task.lease_expires_at = TaskStatus.CANCELLED, now, "", None
            task.save()
            return None
        if task.pause_requested:
            task.status, task.pause_requested, task.lease_owner, task.lease_expires_at = TaskStatus.PAUSED, False, "", None
            task.save()
            return None

        task.status = TaskStatus.RUNNING if task.started_at else TaskStatus.INITIALIZING
        task.started_at = task.started_at or now
        task.lease_owner = worker_id
        task.run_count += 1
        for field, value in _lease_fields().items():
            setattr(task, field, value)
        task.save()
        execution = AgentExecution.objects.create(task=task, worker_id=worker_id, attempt=task.run_count)
    return task, execution


def _settle(task, worker_id, execution, *, status, outcome, **fields):
    """Release the lease and record how this run ended."""
    now = timezone.now()
    elapsed = (now - execution.created_at).total_seconds()
    if status in TERMINAL:
        fields.setdefault("finished_at", now)
        fields.setdefault("current_step", "")
    _update_owned(task.pk, worker_id, status=status, lease_owner="", lease_expires_at=None,
                  runtime_seconds=F("runtime_seconds") + elapsed, **fields)
    AgentExecution.objects.filter(pk=execution.pk).update(outcome=outcome, ended_at=now, updated_at=now)
    log.info("task settled", extra={"task_id": str(task.pk), "trace_id": str(task.trace_id), "status": status, "worker": worker_id})
    if status in (TaskStatus.COMPLETED, TaskStatus.PARTIALLY_COMPLETED):
        notify(task.user, NotificationKind.TASK_COMPLETED, "Your placement task has finished", data={"task_id": str(task.pk), "status": status})
    elif status == TaskStatus.FAILED:
        notify(task.user, NotificationKind.TASK_FAILED, "A task needs your attention", body=fields.get("last_error", ""), data={"task_id": str(task.pk)})
    return status


def _record_error(task, step, execution, exc, retryable):
    AgentError.objects.create(
        task=task, step=step, execution=execution, error_type=type(exc).__name__, message=str(exc)[:5000],
        traceback="".join(traceback.format_exception(exc))[-10000:], retryable=retryable,
    )


def _backoff(retry_count: int) -> float:
    delay = min(settings.AGENT_RETRY_BASE_SECONDS * (2 ** retry_count), settings.AGENT_RETRY_MAX_SECONDS)
    return delay * random.uniform(0.8, 1.2)


def run_task(task_id, worker_id: str | None = None):
    """Run a task as far as it can go. Safe to call any number of times, from any number of workers."""
    worker_id = worker_id or new_worker_id()
    claimed = _claim(task_id, worker_id)
    if claimed is None:
        return None
    task, execution = claimed
    try:
        return _execute(task, execution, worker_id)
    except LeaseLost:
        AgentExecution.objects.filter(pk=execution.pk).update(outcome=Outcome.LEASE_LOST, ended_at=timezone.now())
        log.warning("lease lost; stopping", extra={"task_id": str(task.pk), "worker": worker_id})
        return None


def _execute(task, execution, worker_id):
    S = AgentStep.Status
    try:
        workflow = get_workflow(task.workflow)
    except UnknownWorkflow:
        return _settle(task, worker_id, execution, status=TaskStatus.FAILED, outcome=Outcome.FAILED,
                       last_error=f"Unknown workflow {task.workflow!r}")

    _update_owned(task.pk, worker_id, status=TaskStatus.RUNNING)
    existing = {s.name: s for s in task.steps.all()}
    outputs = {name: s.output for name, s in existing.items() if s.status == S.COMPLETED}
    failed = [name for name, s in existing.items() if s.status == S.FAILED]

    for sequence, spec in enumerate(workflow.steps):
        if spec.name in outputs or spec.name in failed:
            continue  # checkpoint: already done (or already given up on) in an earlier run

        control = AgentTask.objects.filter(pk=task.pk).values("lease_owner", "cancel_requested", "pause_requested").get()
        if control["lease_owner"] != worker_id:
            raise LeaseLost(str(task.pk))
        if control["cancel_requested"]:
            return _settle(task, worker_id, execution, status=TaskStatus.CANCELLED, outcome=Outcome.CANCELLED)
        if control["pause_requested"]:
            return _settle(task, worker_id, execution, status=TaskStatus.PAUSED, outcome=Outcome.YIELDED, pause_requested=False)
        spent = task.runtime_seconds + (timezone.now() - execution.created_at).total_seconds()
        if spent > task.max_runtime_seconds:
            return _settle(task, worker_id, execution, status=TaskStatus.FAILED, outcome=Outcome.FAILED,
                           last_error=f"Maximum execution time exceeded ({task.max_runtime_seconds}s)")

        step = existing.get(spec.name) or AgentStep.objects.create(task=task, name=spec.name, sequence=sequence)
        step.status, step.attempt_count, step.started_at = S.RUNNING, step.attempt_count + 1, timezone.now()
        step.save()
        _update_owned(task.pk, worker_id, current_step=spec.name, **_lease_fields())

        try:
            output = spec.fn(StepContext(task, step, worker_id, outputs)) or {}
            with transaction.atomic():
                _update_owned(task.pk, worker_id, **_lease_fields())  # no lease, no checkpoint
                step.status, step.output, step.finished_at = S.COMPLETED, output, timezone.now()
                step.save()
            outputs[spec.name] = output
            continue
        except LeaseLost:
            raise
        except WaitForApproval:
            step.status = S.PENDING
            step.save(update_fields=["status", "updated_at"])
            return _settle(task, worker_id, execution, status=TaskStatus.WAITING_FOR_APPROVAL, outcome=Outcome.YIELDED)
        except Exception as exc:  # noqa: BLE001 - every step failure must be recorded, whatever it is
            retryable = not isinstance(exc, PermanentError) and task.retry_count < task.max_retries
            _record_error(task, step, execution, exc, retryable)
            message = f"{spec.name}: {type(exc).__name__}: {exc}"[:2000]
            log.warning("step failed", extra={"task_id": str(task.pk), "trace_id": str(task.trace_id), "step": spec.name, "retryable": retryable, "error": message})

        if retryable:
            delay = _backoff(task.retry_count)
            step.status = S.PENDING
            step.save(update_fields=["status", "updated_at"])
            _settle(task, worker_id, execution, status=TaskStatus.RETRYING, outcome=Outcome.RETRY_SCHEDULED,
                    retry_count=F("retry_count") + 1, next_run_at=timezone.now() + timedelta(seconds=delay), last_error=message)
            dispatch(task.pk, countdown=delay)
            return TaskStatus.RETRYING

        step.status, step.finished_at = S.FAILED, timezone.now()
        step.save()
        if spec.critical:
            return _settle(task, worker_id, execution, status=TaskStatus.FAILED, outcome=Outcome.FAILED, last_error=message)
        failed.append(spec.name)
        _update_owned(task.pk, worker_id, last_error=message)

    final = TaskStatus.PARTIALLY_COMPLETED if failed else TaskStatus.COMPLETED
    return _settle(task, worker_id, execution, status=final, outcome=Outcome.COMPLETED, result=outputs.get(workflow.steps[-1].name))


# --- user control -------------------------------------------------------------
class ControlError(Exception):
    pass


def _lease_alive(task) -> bool:
    return task.status in ACTIVE and task.lease_expires_at is not None and task.lease_expires_at > timezone.now()


@transaction.atomic
def cancel_task(task) -> AgentTask:
    task = AgentTask.objects.select_for_update().get(pk=task.pk)
    if task.status in TERMINAL:
        raise ControlError(f"Task is already {task.status}")
    if _lease_alive(task):
        task.cancel_requested = True  # the worker stops at the next step boundary
    else:
        task.status, task.finished_at = TaskStatus.CANCELLED, timezone.now()
        task.lease_owner, task.lease_expires_at, task.current_step = "", None, ""
    task.save()
    return task


@transaction.atomic
def pause_task(task) -> AgentTask:
    task = AgentTask.objects.select_for_update().get(pk=task.pk)
    if _lease_alive(task):
        task.pause_requested = True
    elif task.status in RUNNABLE or task.status in ACTIVE:
        task.status, task.lease_owner, task.lease_expires_at = TaskStatus.PAUSED, "", None
    else:
        raise ControlError(f"A {task.status} task cannot be paused")
    task.save()
    return task


@transaction.atomic
def resume_task(task) -> AgentTask:
    task = AgentTask.objects.select_for_update().get(pk=task.pk)
    if task.status == TaskStatus.PAUSED:
        task.status, task.next_run_at = TaskStatus.QUEUED, None
    elif task.pause_requested:
        task.pause_requested = False
    else:
        raise ControlError(f"A {task.status} task cannot be resumed")
    task.save()
    dispatch(task.pk)
    return task


@transaction.atomic
def decide_approval(approval, user, approve: bool, note: str = "") -> AgentApproval:
    approval = AgentApproval.objects.select_for_update().get(pk=approval.pk)
    if approval.user_id != user.pk:
        raise ControlError("Only the person the request was addressed to can decide it")
    if approval.status != AgentApproval.Status.PENDING:
        raise ControlError(f"This request is already {approval.status}")
    if approval.expires_at and approval.expires_at <= timezone.now():
        raise ControlError("This request has expired")
    approval.status = AgentApproval.Status.APPROVED if approve else AgentApproval.Status.REJECTED
    approval.decided_at, approval.decision_note = timezone.now(), note
    approval.save()
    task = AgentTask.objects.select_for_update().get(pk=approval.task_id)
    if task.status == TaskStatus.WAITING_FOR_APPROVAL:
        task.status, task.next_run_at = TaskStatus.QUEUED, None
        task.save()
        dispatch(task.pk)
    return approval
