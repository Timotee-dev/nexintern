from django.apps import AppConfig


class AgentsConfig(AppConfig):
    name = "apps.agents"
    label = "agents"

    def ready(self):
        from django.utils.module_loading import autodiscover_modules

        autodiscover_modules("workflows")  # every app may register workflows in its workflows.py
