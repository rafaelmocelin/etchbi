from fastapi import APIRouter
from pydantic import BaseModel

from backend.shared.config import get_settings

router = APIRouter(prefix="/api", tags=["rollout"])


class RolloutFlagsResponse(BaseModel):
    destructive_lifecycle: bool
    public_share_resolution: bool
    active_workspace_switching: bool
    new_shell: bool


@router.get("/rollout-flags", response_model=RolloutFlagsResponse)
async def get_rollout_flags() -> RolloutFlagsResponse:
    """Hydrate authenticated clients with non-sensitive presentation gates."""
    settings = get_settings()
    return RolloutFlagsResponse(
        destructive_lifecycle=settings.etchbi_rollout_destructive_lifecycle,
        public_share_resolution=settings.etchbi_rollout_public_share_resolution,
        active_workspace_switching=settings.etchbi_rollout_active_workspace_switching,
        new_shell=settings.etchbi_rollout_new_shell,
    )
