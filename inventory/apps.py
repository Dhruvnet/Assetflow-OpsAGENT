import os
from datetime import datetime, timezone as dt_timezone

from django.apps import AppConfig
from django.conf import settings


class InventoryConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "inventory"

    def ready(self):
        fixed = os.environ.get("ASSETFLOW_FIXED_NOW")
        if fixed and settings.DEBUG:
            from django.utils import timezone

            frozen = datetime.fromisoformat(fixed)
            if frozen.tzinfo is None:
                frozen = frozen.replace(tzinfo=dt_timezone.utc)
            timezone.now = lambda: frozen