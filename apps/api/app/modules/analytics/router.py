from typing import Annotated

from fastapi import APIRouter, Depends, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.modules.analytics.schemas import TodayTokenUsageResponse
from app.modules.analytics.service import token_usage_service
from app.modules.auth.dependencies import get_current_active_user
from app.modules.auth.models import User

router = APIRouter(prefix="/analytics", tags=["Analytics"])


@router.get(
    "/token-usage/today",
    response_model=TodayTokenUsageResponse,
    status_code=status.HTTP_200_OK,
    summary="Get current user's AI token usage breakdown for today (UTC)",
)
async def get_today_token_usage(
    current_user: Annotated[User, Depends(get_current_active_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> TodayTokenUsageResponse:
    return await token_usage_service.get_today_usage_summary(
        db=db,
        user=current_user,
    )
