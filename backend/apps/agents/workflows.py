"""
Built-in workflows.

Only an infrastructure self-test lives here for now. It does no placement work: it exists so
operators (and the worker-kill script in scripts/) can prove that queueing, checkpointing and
crash recovery work on a given deployment. Product workflows arrive with the agent phases.
"""
import time

from django.utils import timezone

from .engine import Step, Workflow, register


def _prepare(ctx):
    return {"prepared_at": timezone.now().isoformat(), "worker": ctx.worker_id}


def _work(ctx):
    seconds = min(float(ctx.input.get("seconds", 0)), 120)
    waited = 0.0
    while waited < seconds:
        time.sleep(min(0.5, seconds - waited))
        waited += 0.5
        ctx.heartbeat()
    return {"worked_seconds": seconds, "worker": ctx.worker_id}


def _finish(ctx):
    return {
        "ok": True,
        "prepared_by": ctx.outputs["prepare"]["worker"],
        "worked_by": ctx.outputs["work"]["worker"],
        "finished_by": ctx.worker_id,
    }


register(Workflow(
    name="system.selftest",
    description="Infrastructure diagnostic (admins only). Not a product feature.",
    steps=(Step("prepare", _prepare), Step("work", _work), Step("finish", _finish)),
))
