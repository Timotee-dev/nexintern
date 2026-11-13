"""Registers every NEXINTERN model with Django admin (superadmin back-office until the ops dashboard, Phase 11)."""
from django.apps import apps
from django.contrib import admin

HIDDEN = {"EmailAccount"}  # holds encrypted OAuth tokens; never browsable

for model in apps.get_models():
    if model.__module__.startswith("apps.") and model.__name__ not in HIDDEN:
        try:
            admin.site.register(model)
        except admin.sites.AlreadyRegistered:
            pass
