from django.apps import AppConfig


class AgentsConfig(AppConfig):
    name = "apps.agents"
    label = "agents"

    def ready(self):
        from django.utils.module_loading import autodiscover_modules

        autodiscover_modules("workflows")

        # Dev auto-reload also watches backend/.env, so new keys are picked up without a manual restart.
        from django.conf import settings
        from django.utils.autoreload import autoreload_started

        def watch_env(sender, **kwargs):
            sender.extra_files.add(settings.BASE_DIR / ".env")

        autoreload_started.connect(watch_env, weak=False, dispatch_uid="nexintern-watch-env")  # every app may register workflows in its workflows.py
