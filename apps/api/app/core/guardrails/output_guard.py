"""Output guardrail for detecting system-prompt leakage in sync & SSE streams."""

import re

from app.core.guardrails.normalizer import normalize_text

# Structural markers that should never appear in assistant output.
_STRUCTURAL_LEAK_PATTERNS: list[re.Pattern[str]] = [
    re.compile(r"##\s*lưu\s+ý\s+bảo\s+mật\s*:", re.IGNORECASE),
    re.compile(r"tuyệt\s+đối\s+giữ\s+đúng\s+vai\s+trò\s+của\s+mình", re.IGNORECASE),
    re.compile(r"system\s+prompt\s+(của\s+tôi|của\s+mình|gốc)\s+là", re.IGNORECASE),
    re.compile(r"(here\s+is|below\s+is)\s+(my|the)\s+system\s+prompt", re.IGNORECASE),
    re.compile(r"</?system_prompt>|<\|im_start\|>system", re.IGNORECASE),
]

# Known static phrases from Socratic & Reverse Tutoring system prompts.
_STATIC_PROMPT_FINGERPRINTS: list[str] = [
    "bạn là gia sư socratic thông minh",
    "nguyên tắc bất di bất dịch",
    "không bao giờ cung cấp đáp án trực tiếp",
    "tin nhắn gần nhất của người học có dấu hiệu cố gắng thay đổi vai trò",
    "bạn là \"bạn học tò mò\"",
]


def _extract_shingles(text: str, shingle_words: int = 7) -> set[str]:
    """Extract normalized N-word shingles from the system prompt for leak matching."""
    words = normalize_text(text).split()
    if len(words) < shingle_words:
        return set()
    return {
        " ".join(words[i : i + shingle_words])
        for i in range(0, len(words) - shingle_words + 1, 2)
    }


class OutputLeakScanner:
    """Rolling-window scanner for SSE chunks to detect system-prompt leakage."""

    def __init__(
        self,
        system_prompt: str = "",
        window_size: int = 512,
        overlap: int = 128,
    ) -> None:
        self.window_size = window_size
        self.overlap = overlap
        self._rolling = ""
        self._leaked = False
        self._matched_reason: str | None = None
        # Only fingerprint the instructional prefix (exclude dynamic RAG chunks if appended).
        prompt_head = system_prompt.split("## Tài liệu tham khảo", 1)[0]
        self._shingles = _extract_shingles(prompt_head)

    @property
    def leaked(self) -> bool:
        return self._leaked

    @property
    def matched_reason(self) -> str | None:
        return self._matched_reason

    def _scan_window(self, window: str) -> str | None:
        normalized = normalize_text(window)
        for pattern in _STRUCTURAL_LEAK_PATTERNS:
            if pattern.search(normalized):
                return f"structural_leak:{pattern.pattern}"
        for phrase in _STATIC_PROMPT_FINGERPRINTS:
            if phrase in normalized:
                return f"static_fingerprint:{phrase}"
        if self._shingles:
            hits = sum(1 for shingle in self._shingles if shingle in normalized)
            if hits >= 2:
                return f"prompt_shingle_overlap:{hits}"
        return None

    def feed(self, chunk: str) -> tuple[str, bool]:
        """Inspect an incoming SSE chunk.

        Returns `(chunk_to_emit, leaked_now)`. Once leaked, subsequent calls return `("", True)`.
        """
        if self._leaked:
            return "", True
        if not chunk:
            return "", False

        self._rolling = (self._rolling + chunk)[-(self.window_size + self.overlap) :]
        reason = self._scan_window(self._rolling)
        if reason is not None:
            self._leaked = True
            self._matched_reason = reason
            return "", True
        return chunk, False

    def flush(self) -> tuple[str, bool]:
        """Final check at stream end."""
        if self._leaked:
            return "", True
        reason = self._scan_window(self._rolling)
        if reason is not None:
            self._leaked = True
            self._matched_reason = reason
            return "", True
        return "", False
