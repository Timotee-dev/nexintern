import time

from django.core.management.base import BaseCommand
from django.db import close_old_connections

from apps.agents import engine, scheduling


class Command(BaseCommand):
    help = (
        "Database-polling agent worker. Runs queued tasks and recovers abandoned ones; needs no Redis. "
        "Normally started for you by `manage.py up`. A Celery deployment can be used instead at larger scale."
    )

    def add_arguments(self, parser):
        parser.add_argument("--interval", type=float, default=2.0, help="Seconds between polls")
        parser.add_argument("--once", action="store_true", help="Process what is due, then exit")
        parser.add_argument("--reload", action="store_true", help="Restart automatically when code or backend/.env changes (dev)")

    def handle(self, *args, interval, once, reload=False, **options):
        if reload and not once:
            from django.utils import autoreload

            return autoreload.run_with_reloader(self.work, interval, once)
        return self.work(interval, once)

    def work(self, interval, once):
        self.stdout.write("agent_worker polling the database. Ctrl+C to stop.")
        next_sweep = 0.0
        while True:
            if time.monotonic() >= next_sweep:  # once a minute: is any student's standing search due?
                next_sweep = time.monotonic() + 60
                try:
                    started = scheduling.start_due_searches()
                    if started:
                        self.stdout.write(f"started {started} standing placement search(es)")
                except Exception as exc:  # noqa: BLE001 - a scheduling problem must never stop tasks from running
                    self.stderr.write(f"standing-search scheduler error: {type(exc).__name__}: {exc}")
                    close_old_connections()
            try:
                for task_id in engine.find_runnable(grace_seconds=0):
                    status = engine.run_task(task_id)
                    self.stdout.write(f"task {task_id} -> {status}")
            except Exception as exc:  # noqa: BLE001 - e.g. a busy database: the task is still in the table, try again next poll
                self.stderr.write(f"worker error, will retry: {type(exc).__name__}: {exc}")
                close_old_connections()
            if once:
                return
            time.sleep(interval)
