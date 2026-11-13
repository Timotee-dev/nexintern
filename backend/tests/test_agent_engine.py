from collections import Counter

from apps.accounts.models import Role
from apps.agents import engine
from apps.agents.engine import PermanentError, RetryableError, Step, Workflow, register
from apps.agents.models import AgentAction, AgentApproval, AgentExecution, AgentStep, AgentTask, TaskStatus
from apps.agents.tasks import recover_tasks, run_agent_task
from apps.notifications.models import Notification, NotificationKind

from .base import BaseTest, WorkerKilled

TASKS = "/api/v1/agents/tasks/"

# Test doubles. `calls` counts how often each step body really ran; `behaviour` injects faults.
calls = Counter()
behaviour = {}
sent = []  # stands in for the outside world (emails actually sent)


def _step(name, output=None):
    def fn(ctx):
        calls[name] += 1
        fault = behaviour.get(name)
        if fault:
            fault(ctx)
        return output or {"step": name, "saw": sorted(ctx.outputs)}
    return Step(name, fn)


def _send(ctx):
    calls["send"] += 1
    payload = {"to": "hr@example.com", "body": ctx.outputs["draft"]["step"]}
    approval = ctx.require_approval("application_submission", payload)
    if approval.status != AgentApproval.Status.APPROVED:
        return {"sent": False}

    def deliver():
        sent.append(payload)
        if behaviour.get("die_after_send"):
            behaviour.pop("die_after_send")
            raise WorkerKilled()
        return {"message_id": f"m{len(sent)}"}

    receipt = ctx.action("email.send", "send-1", deliver, request=payload, verify=behaviour.get("verify"))
    fault = behaviour.get("after_send")
    if fault:
        fault(ctx)
    return {"sent": True, **receipt}


register(Workflow("test.placement", (_step("discover"), _step("research"), _step("finish")), user_startable=True))
register(Workflow("test.optional", (_step("a"), Step("b", _step("b").fn, critical=False), _step("c")), user_startable=True))
register(Workflow("test.apply", (_step("draft"), Step("send", _send)), user_startable=True))


def once(exc):
    """Raise `exc` the first time only."""
    state = {"done": False}

    def fault(ctx):
        if not state["done"]:
            state["done"] = True
            raise exc
    return fault


class EngineTest(BaseTest):
    def setUp(self):
        super().setUp()
        calls.clear(), behaviour.clear(), sent.clear()
        self.user = self.make_user()
        self.api = self.client_for(self.user)

    def start(self, workflow="test.placement"):
        res = self.api.post(TASKS, {"workflow": workflow, "input": {"state": "Lagos"}}, format="json")
        self.assertEqual(res.status_code, 202, res.data)
        return AgentTask.objects.get(pk=res.data["id"])

    def status(self, task):
        task.refresh_from_db()
        return task.status


class CriticalDisconnectAndCrashTest(EngineTest):
    def test_task_survives_client_disconnect_and_worker_crash(self):
        # 1-2. Student starts a task; the API answers immediately with a queued task.
        task = self.start()
        self.assertEqual(task.status, TaskStatus.QUEUED)
        self.assertEqual(calls.total(), 0)  # nothing ran inside the HTTP request

        # 3. Student closes the browser: no further client activity until step 10.
        # 4-6. Worker A completes "discover", then is killed in the middle of "research".
        behaviour["research"] = once(WorkerKilled())
        with self.assertRaises(WorkerKilled):
            engine.run_task(task.pk, "worker-a")
        task.refresh_from_db()
        self.assertEqual((task.status, task.lease_owner, task.current_step), (TaskStatus.RUNNING, "worker-a", "research"))
        self.assertEqual(task.steps.get(name="discover").status, AgentStep.Status.COMPLETED)

        # While worker A's lease is still valid nobody else may touch the task.
        self.assertNotIn(task.pk, engine.find_runnable())
        self.assertIsNone(engine.run_task(task.pk, "worker-b"))

        # 7. The lease expires; the recovery sweep finds the orphan and worker B takes it.
        self.expire_lease(task)
        self.assertIn(task.pk, engine.find_runnable())
        # 8-9. Worker B resumes from the checkpoint and finishes.
        self.assertEqual(engine.run_task(task.pk, "worker-b"), TaskStatus.COMPLETED)
        self.assertEqual(calls["discover"], 1)  # completed work was NOT repeated
        self.assertEqual(calls["research"], 2)  # the interrupted step was
        self.assertEqual(calls["finish"], 1)
        outcomes = list(AgentExecution.objects.filter(task=task).values_list("worker_id", "outcome"))
        self.assertEqual(outcomes, [("worker-a", "ABANDONED"), ("worker-b", "COMPLETED")])

        # 10-11. Student reconnects and sees the real final result.
        res = self.api.get(f"{TASKS}{task.pk}/")
        self.assertEqual(res.data["status"], TaskStatus.COMPLETED)
        self.assertEqual(res.data["result"], {"step": "finish", "saw": ["discover", "research"]})
        self.assertEqual([s["status"] for s in res.data["steps"]], ["COMPLETED"] * 3)
        self.assertTrue(Notification.objects.filter(user=self.user, kind=NotificationKind.TASK_COMPLETED).exists())

        # A late hint for a finished task is a no-op.
        self.assertIsNone(engine.run_task(task.pk, "worker-c"))
        self.assertEqual(calls["finish"], 1)

    def test_dead_workers_late_write_is_rejected(self):
        """A worker that was only slow (not dead) must not overwrite the new owner's work."""
        task = self.start()

        def takeover(ctx):  # lease expires mid-step and another worker completes the task
            self.expire_lease(task)
            behaviour.clear()
            engine.run_task(task.pk, "worker-b")
        behaviour["research"] = takeover
        self.assertIsNone(engine.run_task(task.pk, "worker-a"))
        self.assertEqual(self.status(task), TaskStatus.COMPLETED)
        self.assertEqual(calls["finish"], 1)
        self.assertEqual(task.executions.get(worker_id="worker-a").outcome, "LEASE_LOST")


class RetryTest(EngineTest):
    def test_transient_failure_retries_with_backoff_then_completes(self):
        task = self.start()
        behaviour["research"] = once(RetryableError("provider unavailable"))
        self.assertEqual(engine.run_task(task.pk), TaskStatus.RETRYING)
        task.refresh_from_db()
        self.assertEqual(task.retry_count, 1)
        self.assertIn("provider unavailable", task.last_error)
        self.assertEqual(task.errors.count(), 1)
        self.assertIsNone(engine.run_task(task.pk))  # backoff not elapsed: nothing happens
        self.assertNotIn(task.pk, engine.find_runnable(grace_seconds=0))
        self.make_due(task)
        self.assertEqual(engine.run_task(task.pk), TaskStatus.COMPLETED)
        self.assertEqual(calls["discover"], 1)

    def test_retry_budget_is_finite(self):
        task = self.start()
        AgentTask.objects.filter(pk=task.pk).update(max_retries=2)
        behaviour["research"] = lambda ctx: (_ for _ in ()).throw(ConnectionError("down"))
        for _ in range(10):
            self.make_due(task)
            if engine.run_task(task.pk) == TaskStatus.FAILED:
                break
        self.assertEqual(self.status(task), TaskStatus.FAILED)
        self.assertEqual(calls["research"], 3)  # first try + 2 retries, then stop
        self.assertTrue(Notification.objects.filter(user=self.user, kind=NotificationKind.TASK_FAILED).exists())

    def test_permanent_error_fails_without_retry(self):
        task = self.start()
        behaviour["research"] = once(PermanentError("bad input"))
        self.assertEqual(engine.run_task(task.pk), TaskStatus.FAILED)
        self.assertEqual(calls["research"], 1)

    def test_non_critical_failure_gives_partial_completion(self):
        task = self.start("test.optional")
        behaviour["b"] = once(PermanentError("optional enrichment failed"))
        self.assertEqual(engine.run_task(task.pk), TaskStatus.PARTIALLY_COMPLETED)
        self.assertEqual((calls["a"], calls["b"], calls["c"]), (1, 1, 1))

    def test_tool_call_budget_stops_runaway_loops(self):
        task = self.start()
        AgentTask.objects.filter(pk=task.pk).update(max_tool_calls=5)

        def loop_forever(ctx):
            while True:
                ctx.use_tool_call()
        behaviour["research"] = loop_forever
        self.assertEqual(engine.run_task(task.pk), TaskStatus.FAILED)
        self.assertIn("budget", self.status(task) and task.last_error)

    def test_runtime_ceiling(self):
        task = self.start()
        AgentTask.objects.filter(pk=task.pk).update(runtime_seconds=99999)
        self.assertEqual(engine.run_task(task.pk), TaskStatus.FAILED)
        self.assertEqual(calls.total(), 0)


class ControlTest(EngineTest):
    def test_cancel_queued_task(self):
        task = self.start()
        res = self.api.post(f"{TASKS}{task.pk}/cancel/")
        self.assertEqual(res.data["status"], TaskStatus.CANCELLED)
        self.assertIsNone(engine.run_task(task.pk))
        self.assertEqual(calls.total(), 0)
        self.assertEqual(self.api.post(f"{TASKS}{task.pk}/cancel/").status_code, 409)

    def test_cancel_running_task_stops_at_next_step(self):
        task = self.start()
        behaviour["discover"] = lambda ctx: self.api.post(f"{TASKS}{task.pk}/cancel/")
        engine.run_task(task.pk)
        self.assertEqual(self.status(task), TaskStatus.CANCELLED)
        self.assertEqual((calls["discover"], calls["research"]), (1, 0))

    def test_pause_and_resume(self):
        task = self.start()
        behaviour["discover"] = lambda ctx: self.api.post(f"{TASKS}{task.pk}/pause/")
        engine.run_task(task.pk)
        self.assertEqual(self.status(task), TaskStatus.PAUSED)
        self.assertEqual(engine.find_runnable(grace_seconds=0), [])  # paused tasks are left alone
        behaviour.clear()
        self.assertEqual(self.api.post(f"{TASKS}{task.pk}/resume/").data["status"], TaskStatus.QUEUED)
        self.assertEqual(engine.run_task(task.pk), TaskStatus.COMPLETED)
        self.assertEqual(calls["discover"], 1)

    def test_only_explicit_cancel_cancels(self):
        """There is no code path from 'client went away' to CANCELLED: the task has no client link."""
        fields = {f.name for f in AgentTask._meta.get_fields()}
        self.assertFalse({"connection", "socket", "client_session", "device"} & fields)


class ApprovalAndIdempotencyTest(EngineTest):
    def approve(self, task, action="approve"):
        approval = task.approvals.get()
        return self.api.post(f"/api/v1/approvals/{approval.pk}/{action}/")

    def test_nothing_is_sent_without_approval(self):
        task = self.start("test.apply")
        self.assertEqual(engine.run_task(task.pk), TaskStatus.WAITING_FOR_APPROVAL)
        self.assertEqual(sent, [])
        # Re-running, recovering, sweeping: none of it gets past the gate.
        self.assertIsNone(engine.run_task(task.pk))
        self.assertEqual(engine.find_runnable(grace_seconds=0), [])
        res = self.api.get(f"{TASKS}{task.pk}/")
        self.assertEqual(res.data["pending_approvals"][0]["payload"]["to"], "hr@example.com")
        self.assertTrue(Notification.objects.filter(kind=NotificationKind.APPROVAL_REQUESTED).exists())

    def test_approved_action_runs_exactly_once(self):
        task = self.start("test.apply")
        engine.run_task(task.pk)
        self.assertEqual(self.approve(task).status_code, 200)
        self.assertEqual(self.status(task), TaskStatus.QUEUED)
        # Worker sends the email, then crashes before checkpointing the step.
        behaviour["after_send"] = once(WorkerKilled())
        with self.assertRaises(WorkerKilled):
            engine.run_task(task.pk, "worker-a")
        self.assertEqual(len(sent), 1)
        self.expire_lease(task)
        self.assertEqual(engine.run_task(task.pk, "worker-b"), TaskStatus.COMPLETED)
        self.assertEqual(len(sent), 1)  # NOT sent twice
        self.assertEqual(task.actions.get().status, AgentAction.Status.SUCCEEDED)
        self.assertEqual(AgentTask.objects.get(pk=task.pk).result["message_id"], "m1")
        self.assertEqual(self.approve(task).status_code, 409)  # decisions are final

    def test_interrupted_action_with_unknown_outcome_is_not_repeated(self):
        task = self.start("test.apply")
        engine.run_task(task.pk)
        self.approve(task)
        behaviour["die_after_send"] = True  # dies inside the provider call: did it send? unknown
        with self.assertRaises(WorkerKilled):
            engine.run_task(task.pk, "worker-a")
        self.expire_lease(task)
        self.assertEqual(engine.run_task(task.pk, "worker-b"), TaskStatus.FAILED)
        self.assertEqual(len(sent), 1)
        self.assertIn("outcome is unknown", self.status(task) and task.last_error)

    def test_interrupted_action_is_reconciled_when_verifiable(self):
        task = self.start("test.apply")
        engine.run_task(task.pk)
        self.approve(task)
        behaviour["die_after_send"] = True
        with self.assertRaises(WorkerKilled):
            engine.run_task(task.pk, "worker-a")
        self.expire_lease(task)
        behaviour["verify"] = lambda: {"message_id": "found-in-sent-folder"}
        self.assertEqual(engine.run_task(task.pk, "worker-b"), TaskStatus.COMPLETED)
        self.assertEqual(len(sent), 1)

    def test_rejection_sends_nothing(self):
        task = self.start("test.apply")
        engine.run_task(task.pk)
        self.approve(task, "reject")
        self.assertEqual(engine.run_task(task.pk), TaskStatus.COMPLETED)
        self.assertEqual(sent, [])
        self.assertEqual(AgentTask.objects.get(pk=task.pk).result, {"sent": False})

    def test_approval_does_not_cover_a_changed_payload(self):
        task = self.start("test.apply")
        engine.run_task(task.pk)
        self.approve(task)
        AgentStep.objects.filter(task=task, name="draft").update(output={"step": "tampered"})
        self.assertEqual(engine.run_task(task.pk), TaskStatus.FAILED)
        self.assertEqual(sent, [])


class PermissionTest(EngineTest):
    def test_students_cannot_see_or_control_each_others_tasks(self):
        task = self.start("test.apply")
        engine.run_task(task.pk)
        approval = task.approvals.get()
        other = self.client_for(self.make_user("bola@example.com"))
        self.assertEqual(other.get(TASKS).data["count"], 0)
        self.assertEqual(other.get(f"{TASKS}{task.pk}/").status_code, 404)
        self.assertEqual(other.post(f"{TASKS}{task.pk}/cancel/").status_code, 404)
        self.assertEqual(other.get("/api/v1/approvals/").data["count"], 0)
        self.assertEqual(other.post(f"/api/v1/approvals/{approval.pk}/approve/").status_code, 404)
        self.assertEqual(self.status(task), TaskStatus.WAITING_FOR_APPROVAL)
        # Even a platform admin cannot approve on a student's behalf.
        admin = self.make_user("admin@example.com", Role.PLATFORM_ADMIN)
        with self.assertRaises(engine.ControlError):
            engine.decide_approval(approval, admin, True)

    def test_anonymous_and_restricted_workflows(self):
        from rest_framework.test import APIClient
        self.assertEqual(APIClient().post(TASKS, {"workflow": "test.placement"}, format="json").status_code, 401)
        self.assertEqual(self.api.post(TASKS, {"workflow": "system.selftest"}, format="json").status_code, 403)
        self.assertEqual(self.api.post(TASKS, {"workflow": "nope"}, format="json").status_code, 400)
        admin = self.client_for(self.make_user("admin@example.com", Role.PLATFORM_ADMIN))
        self.assertEqual(admin.post(TASKS, {"workflow": "system.selftest"}, format="json").status_code, 202)


class CeleryWiringTest(EngineTest):
    def test_celery_task_runs_the_engine(self):
        task = self.start()
        run_agent_task.apply(args=[str(task.pk)])
        self.assertEqual(self.status(task), TaskStatus.COMPLETED)

    def test_recovery_beat_redispatches_orphans(self):
        from unittest import mock
        task = self.start()
        behaviour["research"] = once(WorkerKilled())
        with self.assertRaises(WorkerKilled):
            engine.run_task(task.pk, "worker-a")
        self.expire_lease(task)
        with mock.patch.object(run_agent_task, "delay") as delay:
            self.assertEqual(recover_tasks.apply().get(), 1)
        delay.assert_called_once_with(str(task.pk))
