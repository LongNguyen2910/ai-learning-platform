from datetime import date
from pathlib import Path
import re
from typing import Annotated

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile, status
from fastapi.responses import FileResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.database import get_db
from app.modules.analytics.service import token_usage_service
from app.modules.auth.dependencies import get_current_active_user
from app.modules.auth.exceptions import (
    AccountSuspendedException,
    EmailAlreadyExistsException,
    InvalidCredentialsException,
)
from app.modules.auth.models import User
from app.modules.auth.schemas import (
    ChangePasswordRequest,
    DailyCheckinResponse,
    DeleteAccountRequest,
    MessageResponse,
    TokenResponse,
    UserLoginRequest,
    UserRegisterRequest,
    UserResponse,
    UserUpdateRequest,
)
from app.modules.auth.service import auth_service

router = APIRouter(prefix="/auth", tags=["Auth"])

_SAFE_AVATAR_FILENAME_RE = re.compile(r"^[a-f0-9_]+\.(?:jpg|png|webp|gif)$")


@router.post(
    "/register",
    response_model=TokenResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Register a new user account",
)
async def register(
    req: UserRegisterRequest,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> TokenResponse:
    try:
        return await auth_service.register_user(db, req)
    except EmailAlreadyExistsException as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc


@router.post(
    "/login",
    response_model=TokenResponse,
    status_code=status.HTTP_200_OK,
    summary="Authenticate user and issue access token",
)
async def login(
    req: UserLoginRequest,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> TokenResponse:
    try:
        return await auth_service.authenticate_user(db, req)
    except InvalidCredentialsException as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=str(exc),
            headers={"WWW-Authenticate": "Bearer"},
        ) from exc
    except AccountSuspendedException as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=str(exc),
        ) from exc


@router.get(
    "/me",
    response_model=UserResponse,
    status_code=status.HTTP_200_OK,
    summary="Get current authenticated user profile",
)
async def get_me(
    current_user: Annotated[User, Depends(get_current_active_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> UserResponse:
    used_today = int(current_user.used_token_today or 0)
    try:
        used_today, _ = await token_usage_service.get_today_quota_status(
            db, current_user.id
        )
    except Exception:
        pass
    return UserResponse.model_validate(current_user).model_copy(
        update={"used_token_today": used_today}
    )


@router.post(
    "/me/daily-checkin",
    response_model=DailyCheckinResponse,
    status_code=status.HTTP_200_OK,
    summary="Record daily login check-in and update user streak",
)
async def daily_checkin(
    current_user: Annotated[User, Depends(get_current_active_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
    local_date: date | None = None,
) -> DailyCheckinResponse:
    return await auth_service.process_daily_checkin(db, current_user, local_date)


@router.patch(
    "/me",
    response_model=UserResponse,
    status_code=status.HTTP_200_OK,
    summary="Update current user profile information",
)
async def update_me(
    req: UserUpdateRequest,
    current_user: Annotated[User, Depends(get_current_active_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> UserResponse:
    try:
        updated = await auth_service.update_profile(db, current_user, req)
        return UserResponse.model_validate(updated)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc


@router.post(
    "/me/avatar",
    response_model=UserResponse,
    status_code=status.HTTP_200_OK,
    summary="Upload and update current user's profile avatar image",
)
async def upload_me_avatar(
    file: Annotated[UploadFile, File(...)],
    current_user: Annotated[User, Depends(get_current_active_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> UserResponse:
    try:
        file_bytes = await file.read()
        updated = await auth_service.upload_avatar(
            db=db,
            user=current_user,
            filename=file.filename,
            content_type=file.content_type,
            file_bytes=file_bytes,
        )
        return UserResponse.model_validate(updated)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc


@router.get(
    "/avatars/{filename}",
    status_code=status.HTTP_200_OK,
    summary="Serve user avatar image",
)
async def get_avatar_image(filename: str) -> FileResponse:
    if not _SAFE_AVATAR_FILENAME_RE.match(filename):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Avatar not found.",
        )
    avatar_path = Path(settings.UPLOAD_DIR) / "avatars" / filename
    if not avatar_path.is_file():
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Avatar not found.",
        )
    return FileResponse(avatar_path)


@router.post(
    "/change-password",
    response_model=MessageResponse,
    status_code=status.HTTP_200_OK,
    summary="Change user password with current password verification",
)
async def change_password(
    req: ChangePasswordRequest,
    current_user: Annotated[User, Depends(get_current_active_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> MessageResponse:
    try:
        await auth_service.change_password(db, current_user, req)
        return MessageResponse(message="Password updated successfully.")
    except InvalidCredentialsException as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc


@router.post(
    "/me/toggle-role",
    response_model=UserResponse,
    status_code=status.HTTP_200_OK,
    summary="Toggle current user's role between user and admin (for local/dev testing)",
)
async def toggle_my_role(
    current_user: Annotated[User, Depends(get_current_active_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> UserResponse:
    updated = await auth_service.toggle_role(db, current_user)
    return UserResponse.model_validate(updated)


@router.delete(
    "/account",
    response_model=MessageResponse,
    status_code=status.HTTP_200_OK,
    summary="Permanently delete user account and all cascaded data",
)
async def delete_account(
    req: DeleteAccountRequest,
    current_user: Annotated[User, Depends(get_current_active_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> MessageResponse:
    try:
        await auth_service.delete_account(db, current_user, req)
        return MessageResponse(message="Account permanently deleted.")
    except InvalidCredentialsException as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc
