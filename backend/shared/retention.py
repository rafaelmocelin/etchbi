"""The restore period shared by soft deletion, purge and file removal."""

from datetime import timedelta

RESTORE_WINDOW = timedelta(days=30)
