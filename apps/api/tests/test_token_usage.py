import uuid
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.modules.analytics.service import (
    DailyQuotaExceededError,
    TokenUsageService,
    extract_gemini_usage,
)


def _run_coro(coro):
    """Drives mock-only async coroutines synchronously without opening an OS event loop socketpair."""
    try:
        while True:
            coro.send(None)
    except StopIteration as stop:
        return stop.value


def test_extract_gemini_usage_reads_metadata_and_absorbs_thinking_tokens() -> None:
    response = SimpleNamespace(
        usage_metadata=SimpleNamespace(
            prompt_token_count=120,
            candidates_token_count=45,
            total_token_count=190,
        )
    )
    usage = extract_gemini_usage(response)
    assert usage.input_tokens == 120
    assert usage.output_tokens == 70
    assert usage.total_tokens == 190


def test_extract_gemini_usage_falls_back_to_char_estimation() -> None:
    usage = extract_gemini_usage(
        None,
        fallback_input_text="a" * 40,
        fallback_output_text="b" * 20,
    )
    assert usage.input_tokens == 10
    assert usage.output_tokens == 5
    assert usage.total_tokens == 15


def test_get_today_usage_summary_aggregates_features_and_exempts_ocr() -> None:
    service = TokenUsageService()
    user = SimpleNamespace(id=uuid.uuid4(), daily_token_limit=10_000)

    mock_rows = [
        ("chat_tutor", 400, 200, 600, 2),
        ("chat_user", 50, 0, 50, 1),
        ("chat_assistant", 0, 150, 150, 1),
        ("quiz_generate", 1200, 800, 2000, 1),
        ("flashcard_generate", 300, 200, 500, 1),
        ("roadmap_generate", 900, 600, 1500, 1),
        ("document_ocr", 3000, 1000, 4000, 2),
    ]
    exec_result = MagicMock()
    exec_result.all.return_value = mock_rows

    db = MagicMock()
    db.scalar = AsyncMock(return_value=None)
    db.execute = AsyncMock(return_value=exec_result)

    now = datetime(2026, 11, 27, 13, 0, 0, tzinfo=timezone.utc)
    summary = _run_coro(service.get_today_usage_summary(db=db, user=user, now=now))

    assert summary.daily_token_limit == 10_000
    assert summary.used_today == 4800
    assert summary.remaining_today == 5200
    assert summary.quota_percent == 48
    assert summary.is_unlimited is False
    assert summary.input_tokens_today == 2850
    assert summary.output_tokens_today == 1950
    assert summary.ocr_tokens_today == 4000
    assert summary.total_tokens_today == 8800
    assert summary.resets_at == datetime(2026, 11, 28, 0, 0, 0, tzinfo=timezone.utc)

    by_key = {item.key: item for item in summary.breakdown}
    assert by_key["chat"].tokens == 800
    assert by_key["chat"].requests_count == 3  # 2 chat_tutor + 1 chat_assistant
    assert by_key["quiz"].tokens == 2000
    assert by_key["flashcards"].tokens == 500
    assert by_key["roadmap"].tokens == 1500
    assert by_key["ocr"].tokens == 4000
    assert by_key["ocr"].counts_toward_quota is False


def test_get_today_usage_summary_handles_unlimited_user() -> None:
    service = TokenUsageService()
    user = SimpleNamespace(id=uuid.uuid4(), daily_token_limit=0)

    exec_result = MagicMock()
    exec_result.all.return_value = [("chat_tutor", 100, 50, 150, 1)]

    db = MagicMock()
    db.scalar = AsyncMock(return_value=None)
    db.execute = AsyncMock(return_value=exec_result)

    summary = _run_coro(service.get_today_usage_summary(db=db, user=user))
    assert summary.is_unlimited is True
    assert summary.quota_percent == 0
    assert summary.remaining_today == 0
    assert summary.used_today == 150


def test_get_today_quota_status_respects_admin_reset_cutoff() -> None:
    service = TokenUsageService()
    uid = uuid.uuid4()
    reset_ts = datetime(2026, 11, 27, 8, 30, 0, tzinfo=timezone.utc)

    db = MagicMock()
    db.scalar = AsyncMock(side_effect=[50_000, reset_ts, 320])

    used, limit = _run_coro(
        service.get_today_quota_status(
            db=db,
            user_id=uid,
            now=datetime(2026, 11, 27, 13, 0, 0, tzinfo=timezone.utc),
        )
    )
    assert (used, limit) == (320, 50_000)
    assert db.scalar.await_count == 3


def test_enforce_daily_quota_blocks_at_limit_and_allows_unlimited() -> None:
    service = TokenUsageService()
    uid = uuid.uuid4()
    db = MagicMock()

    # Over limit -> raises DailyQuotaExceededError
    service.get_today_quota_status = AsyncMock(return_value=(50_000, 50_000))
    with pytest.raises(DailyQuotaExceededError) as exc_info:
        _run_coro(service.enforce_daily_quota(db, uid))
    assert exc_info.value.used_today == 50_000
    assert exc_info.value.daily_limit == 50_000

    # Below limit -> passes
    service.get_today_quota_status = AsyncMock(return_value=(12_500, 50_000))
    used, limit = _run_coro(service.enforce_daily_quota(db, uid))
    assert (used, limit) == (12_500, 50_000)

    # Unlimited (limit == 0) -> passes regardless of usage
    service.get_today_quota_status = AsyncMock(return_value=(250_000, 0))
    used, limit = _run_coro(service.enforce_daily_quota(db, uid))
    assert (used, limit) == (250_000, 0)
