from django.apps import AppConfig


class AgentsConfig(AppConfig):
    name = "apps.agents"
    label = "agents"

    def ready(self):
        from . import workflows  # noqa: F401  (registers built-in workflows)
