import uuid

from django.conf import settings
from django.db import models

from apps.common.models import BaseModel


class TaskStatus(models.TextChoices):
    QUEUED = "QUEUED"
    INITIALIZING = "INITIALIZING"
    RUNNING = "RUNNING"
    WAITING_FOR_APPROVAL = "WAITING_FOR_APPROVAL"
    PAUSED = "PAUSED"
    RETRYING = "RETRYING"
    COMPLETED = "COMPLETED"
    PARTIALLY_COMPLETED = "PARTIALLY_COMPLETED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"


RUNNABLE = {TaskStatus.QUEUED, TaskStatus.RETRYING}  # waiting for a worker
ACTIVE = {TaskStatus.INITIALIZING, TaskStatus.RUNNING}  # a worker holds (or held) the lease
TERMINAL = {TaskStatus.COMPLETED, TaskStatus.PARTIALLY_COMPLETED, TaskStatus.FAILED, TaskStatus.CANCELLED}


def default_max_retries():
    return settings.AGENT_MAX_RETRIES


def default_max_runtime():
    return settings.AGENT_MAX_RUNTIME_SECONDS


def default_max_tool_calls():
    return settings.AGENT_MAX_TOOL_CALLS


class AgentSession(BaseModel):
    """A conversation with the placement assistant. Tasks are started from a session."""

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="agent_sessions")
    title = models.CharField(max_length=200, blank=True)
    request_text = models.TextField(blank=True)
    is_active = models.BooleanField(default=True)

    class Meta(BaseModel.Meta):
        db_table = "agent_sessions"


class AgentTask(BaseModel):
    """
    A durable unit of agent work. This row, not Redis and not a worker's memory, is the truth
    about what the task is doing. Nothing in here references a browser or device session.
    """

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="agent_tasks")
    session = models.ForeignKey(AgentSession, null=True, blank=True, on_delete=models.SET_NULL, related_name="tasks")
    workflow = models.CharField(max_length=80)
    input = models.JSONField(default=dict, blank=True)
    status = models.CharField(max_length=24, choices=TaskStatus.choices, default=TaskStatus.QUEUED)
    current_step = models.CharField(max_length=80, blank=True)
    result = models.JSONField(null=True, blank=True)
    last_error = models.TextField(blank=True)
    trace_id = models.UUIDField(default=uuid.uuid4, editable=False, db_index=True)

    # scheduling + lease
    next_run_at = models.DateTimeField(null=True, blank=True)
    lease_owner = models.CharField(max_length=120, blank=True)
    lease_expires_at = models.DateTimeField(null=True, blank=True)
    heartbeat_at = models.DateTimeField(null=True, blank=True)

    # user control, honoured by the worker between steps
    cancel_requested = models.BooleanField(default=False)
    pause_requested = models.BooleanField(default=False)

    # budgets
    retry_count = models.PositiveIntegerField(default=0)
    max_retries = models.PositiveIntegerField(default=default_max_retries)
    run_count = models.PositiveIntegerField(default=0)
    runtime_seconds = models.FloatField(default=0)  # time actually spent executing, not waiting
    max_runtime_seconds = models.PositiveIntegerField(default=default_max_runtime)
    tool_calls_used = models.PositiveIntegerField(default=0)
    max_tool_calls = models.PositiveIntegerField(default=default_max_tool_calls)

    started_at = models.DateTimeField(null=True, blank=True)
    finished_at = models.DateTimeField(null=True, blank=True)

    class Meta(BaseModel.Meta):
        db_table = "agent_tasks"
        indexes = [
            models.Index(fields=["status", "next_run_at"]),
            models.Index(fields=["status", "lease_expires_at"]),
            models.Index(fields=["user", "-created_at"]),
        ]


class AgentStep(BaseModel):
    """Workflow checkpoint. A COMPLETED step's output is durable and the step is never run again."""

    class Status(models.TextChoices):
        PENDING = "PENDING"
        RUNNING = "RUNNING"
        COMPLETED = "COMPLETED"
        FAILED = "FAILED"

    task = models.ForeignKey(AgentTask, on_delete=models.CASCADE, related_name="steps")
    name = models.CharField(max_length=80)
    sequence = models.PositiveIntegerField()
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PENDING)
    output = models.JSONField(null=True, blank=True)
    attempt_count = models.PositiveIntegerField(default=0)
    started_at = models.DateTimeField(null=True, blank=True)
    finished_at = models.DateTimeField(null=True, blank=True)

    class Meta(BaseModel.Meta):
        db_table = "agent_steps"
        ordering = ["sequence"]
        constraints = [models.UniqueConstraint(fields=["task", "name"], name="uniq_step_per_task")]


class AgentExecution(BaseModel):
    """One worker's attempt at running a task: who picked it up, and how that run ended."""

    class Outcome(models.TextChoices):
        RUNNING = "RUNNING"
        COMPLETED = "COMPLETED"
        YIELDED = "YIELDED"  # paused or waiting for approval
        RETRY_SCHEDULED = "RETRY_SCHEDULED"
        FAILED = "FAILED"
        CANCELLED = "CANCELLED"
        ABANDONED = "ABANDONED"  # worker died; lease expired and another worker took over
        LEASE_LOST = "LEASE_LOST"

    task = models.ForeignKey(AgentTask, on_delete=models.CASCADE, related_name="executions")
    worker_id = models.CharField(max_length=120)
    attempt = models.PositiveIntegerField()
    outcome = models.CharField(max_length=16, choices=Outcome.choices, default=Outcome.RUNNING)
    ended_at = models.DateTimeField(null=True, blank=True)

    class Meta(BaseModel.Meta):
        db_table = "agent_executions"
        ordering = ["created_at"]


class AgentAction(BaseModel):
    """
    Record of one external side effect (send an email, submit a form). The unique idempotency
    key is what guarantees a retried or recovered task never performs the same action twice.
    """

    class Status(models.TextChoices):
        STARTED = "STARTED"
        SUCCEEDED = "SUCCEEDED"
        FAILED = "FAILED"

    task = models.ForeignKey(AgentTask, on_delete=models.CASCADE, related_name="actions")
    step = models.ForeignKey(AgentStep, null=True, blank=True, on_delete=models.SET_NULL, related_name="actions")
    kind = models.CharField(max_length=64)
    idempotency_key = models.CharField(max_length=200, unique=True)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.STARTED)
    request = models.JSONField(default=dict, blank=True)
    response = models.JSONField(null=True, blank=True)
    error = models.TextField(blank=True)
    attempts = models.PositiveIntegerField(default=0)

    class Meta(BaseModel.Meta):
        db_table = "agent_actions"


class AgentApproval(BaseModel):
    """A human checkpoint. `payload` is the exact thing the user was shown and agreed to."""

    class Status(models.TextChoices):
        PENDING = "PENDING"
        APPROVED = "APPROVED"
        REJECTED = "REJECTED"
        EXPIRED = "EXPIRED"

    task = models.ForeignKey(AgentTask, on_delete=models.CASCADE, related_name="approvals")
    step = models.ForeignKey(AgentStep, null=True, blank=True, on_delete=models.SET_NULL, related_name="approvals")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="agent_approvals")
    application = models.ForeignKey("applications.Application", null=True, blank=True, on_delete=models.CASCADE, related_name="approvals")
    kind = models.CharField(max_length=64)
    payload = models.JSONField(default=dict)
    payload_hash = models.CharField(max_length=64)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PENDING)
    decision_note = models.TextField(blank=True)
    decided_at = models.DateTimeField(null=True, blank=True)
    expires_at = models.DateTimeField(null=True, blank=True)

    class Meta(BaseModel.Meta):
        db_table = "agent_approvals"
        constraints = [models.UniqueConstraint(fields=["task", "step", "kind"], name="uniq_approval_per_step")]
        indexes = [models.Index(fields=["user", "status"])]


class AgentError(BaseModel):
    task = models.ForeignKey(AgentTask, on_delete=models.CASCADE, related_name="errors")
    step = models.ForeignKey(AgentStep, null=True, blank=True, on_delete=models.SET_NULL, related_name="errors")
    execution = models.ForeignKey(AgentExecution, null=True, blank=True, on_delete=models.SET_NULL, related_name="errors")
    error_type = models.CharField(max_length=120)
    message = models.TextField()
    traceback = models.TextField(blank=True)
    retryable = models.BooleanField(default=False)

    class Meta(BaseModel.Meta):
        db_table = "agent_errors"
        ordering = ["created_at"]


class AutoSearch(BaseModel):
    """
    A student's standing placement search. While it is on, the worker starts a fresh placement search for them every
    few hours, so new organisations keep arriving without anyone pressing a button. It only ever prepares drafts:
    nothing is sent until the student approves.
    """

    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="auto_search")
    enabled = models.BooleanField(default=True)
    focus = models.CharField(max_length=500, blank=True)  # e.g. "software engineering in Ondo State"; empty = all of Nigeria
    last_started_at = models.DateTimeField(null=True, blank=True)
    runs = models.PositiveIntegerField(default=0)
    # Autonomous mode: emails go out without waiting for the student, as soon as they are written. Off by default.
    auto_send = models.BooleanField(default=False)

    class Meta:
        db_table = "agent_auto_searches"
