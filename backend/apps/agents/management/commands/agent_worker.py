import time

from django.core.management.base import BaseCommand

from apps.agents import engine


class Command(BaseCommand):
    help = (
        "Database-polling agent worker. Runs queued tasks and recovers abandoned ones without "
        "Redis or Celery. Meant for local development (works on Windows); production uses Celery."
    )

    def add_arguments(self, parser):
        parser.add_argument("--interval", type=float, default=2.0, help="Seconds between polls")
        parser.add_argument("--once", action="store_true", help="Process what is due, then exit")

    def handle(self, *args, interval, once, **options):
        self.stdout.write("agent_worker polling the database. Ctrl+C to stop.")
        while True:
            for task_id in engine.find_runnable(grace_seconds=0):
                status = engine.run_task(task_id)
                self.stdout.write(f"task {task_id} -> {status}")
            if once:
                return
            time.sleep(interval)
