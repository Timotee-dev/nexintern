from celery import shared_task

from . import engine


@shared_task(name="agents.run_task", acks_late=True, ignore_result=True)
def run_agent_task(task_id: str):
    engine.run_task(task_id)


@shared_task(name="agents.recover", ignore_result=True)
def recover_tasks():
    """Beat job: re-dispatch tasks whose worker died or whose queue message was lost."""
    task_ids = engine.find_runnable()
    for task_id in task_ids:
        run_agent_task.delay(str(task_id))
    return len(task_ids)
