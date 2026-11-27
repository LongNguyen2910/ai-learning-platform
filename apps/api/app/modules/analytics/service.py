from __future__ import annotations

import logging
from datetime import datetime, time, timedelta, timezone
from typing import TYPE_CHECKING, Any, NamedTuple
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import AsyncSessionLocal
from app.modules.analytics.models import TokenUsageLog
from app.modules.analytics.schemas import (
    FeatureUsageKey,
    TodayTokenUsageResponse,
    TokenUsageFeatureBreakdown,
)

if TYPE_CHECKING:
    from app.modules.auth.models import User

logger = logging.getLogger(__name__)

ADMIN_RESET_ACTION = "admin_reset_today"
ACTION_CHAT_TUTOR = "chat_tutor"
ACTION_QUIZ_GENERATE = "quiz_generate"
ACTION_FLASHCARD_GENERATE = "flashcard_generate"
ACTION_FLASHCARD_EXTRACT = "flashcard_extract"
ACTION_ROADMAP_GENERATE = "roadmap_generate"
ACTION_ROADMAP_EXAM_GENERATE = "roadmap_exam_generate"
ACTION_DOCUMENT_OCR = "document_ocr"

QUOTA_EXEMPT_ACTIONS = frozenset({ACTION_DOCUMENT_OCR, ADMIN_RESET_ACTION})

ACTION_TO_FEATURE: dict[str, FeatureUsageKey] = {
    ACTION_CHAT_TUTOR: "chat",
    "chat_user": "chat",
    "chat_assistant": "chat",
    ACTION_QUIZ_GENERATE: "quiz",
    ACTION_FLASHCARD_GENERATE: "flashcards",
    ACTION_FLASHCARD_EXTRACT: "flashcards",
    ACTION_ROADMAP_GENERATE: "roadmap",
    ACTION_ROADMAP_EXAM_GENERATE: "roadmap",
    ACTION_DOCUMENT_OCR: "ocr",
}

FEATURE_SPECS: list[tuple[FeatureUsageKey, str, bool]] = [
    ("chat", "AI Tutor Chat", True),
    ("quiz", "Quiz Generation", True),
    ("flashcards", "Flashcards", True),
    ("roadmap", "Roadmap & Exam", True),
    ("ocr", "PDF Vision OCR", False),
]


class DailyQuotaExceededError(Exception):
    """Raised when a user has exhausted their daily interactive AI token quota."""

    def __init__(self, used_today: int, daily_limit: int) -> None:
        self.used_today = used_today
        self.daily_limit = daily_limit
        super().__init__(
            f"Daily AI quota reached ({used_today:,} / {daily_limit:,} tokens). "
            "Your quota resets at 00:00 UTC."
        )


class TokenUsageCounts(NamedTuple):
    input_tokens: int
    output_tokens: int
    total_tokens: int


def estimate_tokens(text: str) -> int:
    return max(1, len(text) // 4) if text else 0


def extract_gemini_usage(
    response_or_meta: Any,
    fallback_input_text: str = "",
    fallback_output_text: str = "",
) -> TokenUsageCounts:
    """Extracts actual token counts from Gemini usage_metadata, falling back to text estimation."""
    meta = (
        getattr(response_or_meta, "usage_metadata", response_or_meta)
        if response_or_meta is not None
        else None
    )
    if meta is not None:
        prompt = int(getattr(meta, "prompt_token_count", 0) or 0)
        candidates = int(getattr(meta, "candidates_token_count", 0) or 0)
        total = int(getattr(meta, "total_token_count", 0) or 0)
        if prompt > 0 or candidates > 0 or total > 0:
            input_t = max(0, prompt)
            total_t = max(total, input_t + max(0, candidates))
            output_t = max(max(0, candidates), total_t - input_t)
            return TokenUsageCounts(input_t, output_t, total_t)

    in_t = estimate_tokens(fallback_input_text)
    out_t = estimate_tokens(fallback_output_text)
    return TokenUsageCounts(in_t, out_t, in_t + out_t)


class TokenUsageService:
    """Single source of truth for logging, querying, and enforcing daily AI token usage."""

    @staticmethod
    def get_utc_day_bounds(
        now: datetime | None = None,
    ) -> tuple[datetime, datetime]:
        current = now.astimezone(timezone.utc) if now else datetime.now(timezone.utc)
        today_start = datetime.combine(
            current.date(),
            time.min,
            tzinfo=timezone.utc,
        )
        next_reset = today_start + timedelta(days=1)
        return today_start, next_reset

    async def _get_effective_cutoff(
        self,
        db: AsyncSession,
        user_id: UUID,
        today_start: datetime,
    ) -> tuple[datetime, bool]:
        last_reset = await db.scalar(
            select(func.max(TokenUsageLog.created_at)).where(
                TokenUsageLog.user_id == user_id,
                TokenUsageLog.action_type == ADMIN_RESET_ACTION,
                TokenUsageLog.created_at >= today_start,
            )
        )
        if last_reset is not None:
            return last_reset, True
        return today_start, False

    async def get_today_usage_summary(
        self,
        db: AsyncSession,
        user: User,
        now: datetime | None = None,
    ) -> TodayTokenUsageResponse:
        today_start, next_reset = self.get_utc_day_bounds(now)
        cutoff, has_reset = await self._get_effective_cutoff(db, user.id, today_start)
        time_filter = (
            TokenUsageLog.created_at > cutoff
            if has_reset
            else TokenUsageLog.created_at >= today_start
        )

        rows = (
            await db.execute(
                select(
                    TokenUsageLog.action_type,
                    func.coalesce(func.sum(TokenUsageLog.input_tokens), 0),
                    func.coalesce(func.sum(TokenUsageLog.output_tokens), 0),
                    func.coalesce(func.sum(TokenUsageLog.total_tokens), 0),
                    func.count(TokenUsageLog.id),
                )
                .where(
                    TokenUsageLog.user_id == user.id,
                    TokenUsageLog.action_type != ADMIN_RESET_ACTION,
                    time_filter,
                )
                .group_by(TokenUsageLog.action_type)
            )
        ).all()

        buckets: dict[FeatureUsageKey, dict[str, int]] = {
            key: {
                "tokens": 0,
                "input_tokens": 0,
                "output_tokens": 0,
                "requests_count": 0,
            }
            for key, _, _ in FEATURE_SPECS
        }

        has_chat_assistant_rows = any(
            row[0] == "chat_assistant" and int(row[4] or 0) > 0 for row in rows
        )

        for action_type, in_sum, out_sum, tot_sum, req_count in rows:
            feature_key = ACTION_TO_FEATURE.get(str(action_type))
            if feature_key is None:
                continue

            in_val = int(in_sum or 0)
            out_val = int(out_sum or 0)
            tot_val = int(tot_sum or 0)
            cnt_val = int(req_count or 0)

            bucket = buckets[feature_key]
            bucket["input_tokens"] += in_val
            bucket["output_tokens"] += out_val
            bucket["tokens"] += tot_val

            # Avoid double-counting legacy chat_user + chat_assistant pairs as 2 requests
            if action_type == "chat_user" and has_chat_assistant_rows:
                continue
            bucket["requests_count"] += cnt_val

        breakdown: list[TokenUsageFeatureBreakdown] = []
        used_today = 0
        input_tokens_today = 0
        output_tokens_today = 0
        ocr_tokens_today = 0

        for key, label, counts_toward_quota in FEATURE_SPECS:
            bucket = buckets[key]
            item = TokenUsageFeatureBreakdown(
                key=key,
                label=label,
                tokens=bucket["tokens"],
                input_tokens=bucket["input_tokens"],
                output_tokens=bucket["output_tokens"],
                requests_count=bucket["requests_count"],
                counts_toward_quota=counts_toward_quota,
            )
            breakdown.append(item)
            if counts_toward_quota:
                used_today += item.tokens
                input_tokens_today += item.input_tokens
                output_tokens_today += item.output_tokens
            else:
                ocr_tokens_today += item.tokens

        daily_limit = max(0, int(user.daily_token_limit or 0))
        is_unlimited = daily_limit == 0
        remaining_today = 0 if is_unlimited else max(0, daily_limit - used_today)
        quota_percent = (
            0
            if is_unlimited
            else min(100, int(round((used_today / daily_limit) * 100)))
        )

        return TodayTokenUsageResponse(
            daily_token_limit=daily_limit,
            used_today=used_today,
            remaining_today=remaining_today,
            quota_percent=quota_percent,
            is_unlimited=is_unlimited,
            input_tokens_today=input_tokens_today,
            output_tokens_today=output_tokens_today,
            ocr_tokens_today=ocr_tokens_today,
            total_tokens_today=used_today + ocr_tokens_today,
            resets_at=next_reset,
            breakdown=breakdown,
        )

    async def get_today_quota_status(
        self,
        db: AsyncSession,
        user_id: UUID,
        now: datetime | None = None,
    ) -> tuple[int, int]:
        from app.modules.auth.models import User

        daily_limit_raw = await db.scalar(
            select(User.daily_token_limit).where(User.id == user_id)
        )
        if daily_limit_raw is None:
            return 0, 0

        today_start, _ = self.get_utc_day_bounds(now)
        cutoff, has_reset = await self._get_effective_cutoff(db, user_id, today_start)
        time_filter = (
            TokenUsageLog.created_at > cutoff
            if has_reset
            else TokenUsageLog.created_at >= today_start
        )

        used_today_raw = await db.scalar(
            select(func.coalesce(func.sum(TokenUsageLog.total_tokens), 0)).where(
                TokenUsageLog.user_id == user_id,
                TokenUsageLog.action_type.notin_(list(QUOTA_EXEMPT_ACTIONS)),
                time_filter,
            )
        )
        return int(used_today_raw or 0), max(0, int(daily_limit_raw or 0))

    async def get_users_today_usage_map(
        self,
        db: AsyncSession,
        user_ids: list[UUID],
        now: datetime | None = None,
    ) -> dict[UUID, int]:
        if not user_ids:
            return {}

        today_start, _ = self.get_utc_day_bounds(now)
        reset_rows = (
            await db.execute(
                select(
                    TokenUsageLog.user_id,
                    func.max(TokenUsageLog.created_at),
                )
                .where(
                    TokenUsageLog.user_id.in_(user_ids),
                    TokenUsageLog.action_type == ADMIN_RESET_ACTION,
                    TokenUsageLog.created_at >= today_start,
                )
                .group_by(TokenUsageLog.user_id)
            )
        ).all()
        reset_cutoff_by_user: dict[UUID, datetime] = {
            row[0]: row[1] for row in reset_rows if row[0] is not None and row[1] is not None
        }

        usage_map: dict[UUID, int] = {}
        non_reset_ids = [uid for uid in user_ids if uid not in reset_cutoff_by_user]
        if non_reset_ids:
            batch_rows = (
                await db.execute(
                    select(
                        TokenUsageLog.user_id,
                        func.coalesce(func.sum(TokenUsageLog.total_tokens), 0),
                    )
                    .where(
                        TokenUsageLog.user_id.in_(non_reset_ids),
                        TokenUsageLog.action_type.notin_(list(QUOTA_EXEMPT_ACTIONS)),
                        TokenUsageLog.created_at >= today_start,
                    )
                    .group_by(TokenUsageLog.user_id)
                )
            ).all()
            for uid, total in batch_rows:
                if uid is not None:
                    usage_map[uid] = int(total or 0)

        for uid, cutoff in reset_cutoff_by_user.items():
            post_reset_total = await db.scalar(
                select(func.coalesce(func.sum(TokenUsageLog.total_tokens), 0)).where(
                    TokenUsageLog.user_id == uid,
                    TokenUsageLog.action_type.notin_(list(QUOTA_EXEMPT_ACTIONS)),
                    TokenUsageLog.created_at > cutoff,
                )
            )
            usage_map[uid] = int(post_reset_total or 0)

        return usage_map

    async def enforce_daily_quota(
        self,
        db: AsyncSession,
        user_id: UUID,
    ) -> tuple[int, int]:
        used_today, daily_limit = await self.get_today_quota_status(db, user_id)
        if daily_limit > 0 and used_today >= daily_limit:
            raise DailyQuotaExceededError(used_today=used_today, daily_limit=daily_limit)
        return used_today, daily_limit

    async def record_usage(
        self,
        db: AsyncSession,
        user_id: UUID,
        action_type: str,
        input_tokens: int,
        output_tokens: int,
        total_tokens: int | None = None,
        commit: bool = False,
    ) -> None:
        in_t = max(0, int(input_tokens or 0))
        out_t = max(0, int(output_tokens or 0))
        tot_t = (
            max(0, int(total_tokens)) if total_tokens is not None else (in_t + out_t)
        )
        if tot_t <= 0:
            return

        try:
            db.add(
                TokenUsageLog(
                    user_id=user_id,
                    action_type=action_type,
                    input_tokens=in_t,
                    output_tokens=out_t,
                    total_tokens=tot_t,
                )
            )
            await db.flush()

            if action_type not in QUOTA_EXEMPT_ACTIONS:
                from app.modules.auth.models import User

                used_today, _ = await self.get_today_quota_status(db, user_id)
                user = await db.scalar(select(User).where(User.id == user_id))
                if user is not None:
                    user.used_token_today = used_today
                    db.add(user)

            if commit:
                await db.commit()
        except Exception as exc:
            logger.warning(
                "Failed to record token usage (%s) for user %s: %s",
                action_type,
                user_id,
                exc,
            )

    async def record_usage_standalone(
        self,
        user_id: UUID | str | None,
        action_type: str,
        input_tokens: int,
        output_tokens: int,
        total_tokens: int | None = None,
    ) -> None:
        if user_id is None:
            return
        try:
            uid = user_id if isinstance(user_id, UUID) else UUID(str(user_id))
        except (ValueError, TypeError):
            return

        try:
            async with AsyncSessionLocal() as db:
                await self.record_usage(
                    db=db,
                    user_id=uid,
                    action_type=action_type,
                    input_tokens=input_tokens,
                    output_tokens=output_tokens,
                    total_tokens=total_tokens,
                    commit=True,
                )
        except Exception as exc:
            logger.warning(
                "Standalone token usage recording failed (%s) for user %s: %s",
                action_type,
                uid,
                exc,
            )


token_usage_service = TokenUsageService()
