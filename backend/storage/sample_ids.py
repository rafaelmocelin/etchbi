"""Stable identities of the starter data, independent of the provisioning code."""

import uuid

_NAMESPACE = uuid.UUID("1b77b94a-15b5-41e9-99df-f15fbdf1727f")


def daily_kpis_connection_id(workspace_id: uuid.UUID) -> uuid.UUID:
    return uuid.uuid5(_NAMESPACE, f"sample-daily-kpis-connection:{workspace_id}")


def daily_kpis_dataset_id(workspace_id: uuid.UUID) -> uuid.UUID:
    return uuid.uuid5(_NAMESPACE, f"sample-daily-kpis-dataset:{workspace_id}")
