"""
Fixed identifiers of the model-check system workspace, its Dataset, Connection and
identity.

Every install gets the same ids, so the scenario overrides and the internal session can
name them without a lookup. They are not secrets: access comes from membership and the
signed session, not from knowing these values.
"""

from __future__ import annotations

import hashlib
import uuid

MODEL_CHECK_WORKSPACE_ID = uuid.UUID("66666666-6666-6666-6666-666666666601")
MODEL_CHECK_CONNECTION_ID = uuid.UUID("66666666-6666-6666-6666-666666666602")
MODEL_CHECK_DATASET_ID = uuid.UUID("66666666-6666-6666-6666-666666666603")
MODEL_CHECK_USER_ID = uuid.UUID("66666666-6666-6666-6666-666666666604")

MODEL_CHECK_SCHEMA = "etchbi_model_check"
MODEL_CHECK_READER_ROLE = "etchbi_model_check_reader"


def reader_role_for(database_name: str) -> str:
    """The reader role for one metadata database.

    Postgres roles are shared by every database on a server, so each database gets its
    own reader: setup rotating one database's password never breaks another's (dev, test
    and benchmark databases often share a server).
    """
    digest = hashlib.sha256(database_name.encode("utf-8")).hexdigest()[:10]
    return f"{MODEL_CHECK_READER_ROLE}_{digest}"
MODEL_CHECK_WORKSPACE_SLUG = "etchbi-model-check"
MODEL_CHECK_WORKSPACE_NAME = "Model check (system)"
MODEL_CHECK_CONNECTION_NAME = "Model check test data"
MODEL_CHECK_USER_EMAIL = "model-check@etchbi.invalid"
MODEL_CHECK_USER_NAME = "Model check"
