"""Model availability for a new or resumed Configurator run."""

import uuid

from fastapi import HTTPException, status

from backend.agents.model_config import missing_model_setup


async def require_configurator_model(workspace_id: uuid.UUID) -> None:
    setup = await missing_model_setup(workspace_id)
    if setup is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "model_setup": setup,
                "message": "Set up a model before configuring this Dataset.",
            },
        )
