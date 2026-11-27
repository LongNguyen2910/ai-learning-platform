from datetime import datetime
from typing import Literal

from pydantic import BaseModel

FeatureUsageKey = Literal["chat", "quiz", "flashcards", "roadmap", "ocr"]


class TokenUsageFeatureBreakdown(BaseModel):
    key: FeatureUsageKey
    label: str
    tokens: int
    input_tokens: int
    output_tokens: int
    requests_count: int
    counts_toward_quota: bool


class TodayTokenUsageResponse(BaseModel):
    daily_token_limit: int
    used_today: int
    remaining_today: int
    quota_percent: int
    is_unlimited: bool
    input_tokens_today: int
    output_tokens_today: int
    ocr_tokens_today: int
    total_tokens_today: int
    resets_at: datetime
    breakdown: list[TokenUsageFeatureBreakdown]
