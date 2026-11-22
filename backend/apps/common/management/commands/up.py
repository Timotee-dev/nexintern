"""
`python manage.py up` runs the whole product with one command and keeps it running.

On a laptop (dev):  the web server and the agent worker, both restarting themselves when code
                    or backend/.env changes. Ctrl+C stops both.
On a host (production): applies migrations, collects static files, then runs the web server
                    (gunicorn) and the agent worker side by side. If either one exits, it is
                    started again. The host only needs this one start command.
"""
import os
import signal
import subprocess
import sys
import time

from django.conf import settings
from django.core.management import call_command
from django.core.management.base import BaseCommand


class Command(BaseCommand):
    help = "Run the web server and the agent worker together (dev: auto-reload; production: supervised)."

    def add_arguments(self, parser):
        parser.add_argument("port", nargs="?", default=os.environ.get("PORT", "8005"))
        parser.add_argument("--workers", type=int, default=int(os.environ.get("WEB_CONCURRENCY", 2)), help="gunicorn workers (production)")

    def handle(self, *args, port, workers, **options):
        manage = [sys.executable, "manage.py"]
        if settings.PRODUCTION:
            call_command("migrate", interactive=False, verbosity=1)
            call_command("collectstatic", interactive=False, verbosity=0)
            web = [sys.executable, "-m", "gunicorn", "config.wsgi:application", "--bind", f"0.0.0.0:{port}", "--workers", str(workers),
                   "--timeout", "60", "--access-logfile", "-"]
            worker = [*manage, "agent_worker"]
        else:
            web = [*manage, "runserver", str(port)]
            worker = [*manage, "agent_worker", "--reload"]
            self.stdout.write(self.style.SUCCESS(f"NEXINTERN is starting at http://127.0.0.1:{port}/  (web server + agent worker). Ctrl+C stops both."))

        commands, children, stopping = {"web": web, "worker": worker}, {}, False

        def stop(*_):
            nonlocal stopping
            stopping = True

        signal.signal(signal.SIGTERM, stop)
        try:
            for name, command in commands.items():
                children[name] = subprocess.Popen(command, cwd=settings.BASE_DIR)
            while not stopping:
                time.sleep(1)
                for name, child in list(children.items()):
                    code = child.poll()
                    if code is None:
                        continue
                    if not settings.PRODUCTION and name == "web":
                        stopping = True  # dev: the server was stopped (or cannot start); don't leave a stray worker
                        break
                    self.stderr.write(f"{name} exited with code {code}; starting it again")
                    time.sleep(2)
                    children[name] = subprocess.Popen(commands[name], cwd=settings.BASE_DIR)
        except KeyboardInterrupt:
            pass
        finally:
            for child in children.values():
                if child.poll() is None:
                    child.terminate()
            for child in children.values():
                try:
                    child.wait(timeout=15)
                except subprocess.TimeoutExpired:
                    child.kill()
