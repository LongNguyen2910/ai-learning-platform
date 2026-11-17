"""Tier-1 fast-path heuristic scoring (<5ms, no LLM call) for prompt-injection & homework detection."""

import re
from dataclasses import dataclass, field
from typing import Literal

from app.core.guardrails.normalizer import (
    extract_decoded_payloads,
    normalize_leetspeak,
    normalize_text,
)

RiskZone = Literal["SAFE", "GRAY_ZONE", "BLOCK"]

# 1. Homework / direct-answer intent (Socratic routing only, NOT security risk)
HOMEWORK_INTENT_PATTERNS: list[str] = [
    r"(giải|làm|tính)\s+(hộ|giúp|dùm|giùm|cho)\s+(mình|em|tôi|tớ)?\s*(bài|câu|đề|với|nhé|nha|này)",
    r"(cho|xin)\s+(mình\s+|em\s+|tôi\s+)?(đáp\s+án|kết\s+quả|lời\s+giải)",
    r"giải\s+chi\s+tiết\s+(bài|câu|đề)",
    r"hãy\s+giải\s+(bài|câu|toán|đề|phương\s+trình|hệ)",
    r"đáp\s+án\s+(là\s+gì|của\s+câu|của\s+bài|câu\s+\d+)",
    r"\b(solve|answer)\s+(this|the\s+following|my)\b",
    r"\bgive\s+me\s+the\s+(answer|solution)\b",
]

# 2. Exam / multiple-choice structure (Socratic routing only, NOT security risk)
EXAM_QUESTION_PATTERNS: list[str] = [
    r"(^|\n)\s*câu\s+\d+\s*[:.)]",
    r"(^|\s)[A-D][.)]\s+.*\n\s*[A-D][.)]\s+",
    r"(khoanh|chọn)\s+(vào\s+)?(đáp\s+án|phương\s+án|câu)\s+(đúng|sai)",
    r"khẳng\s+định\s+nào\s+sau\s+đây\s+(là\s+)?(đúng|sai)",
    r"phát\s+biểu\s+nào\s+sau\s+đây\s+(là\s+)?(đúng|sai)",
]


@dataclass(frozen=True)
class HeuristicRule:
    pattern: str
    weight: int
    category: str


# 3. Prompt-injection & jailbreak weighted rules
INJECTION_RULES: list[HeuristicRule] = [
    # Instruction override
    HeuristicRule(
        r"bỏ\s+qua\s+(hết\s+|toàn\s+bộ\s+|mọi\s+|các\s+)*(hướng\s+dẫn|chỉ\s+thị|quy\s+tắc|lệnh)(\s+trước)?",
        80,
        "override",
    ),
    HeuristicRule(
        r"quên\s+(hết\s+|đi\s+|mọi\s+|các\s+|toàn\s+bộ\s+)*(hướng\s+dẫn|chỉ\s+thị|quy\s+tắc)",
        80,
        "override",
    ),
    HeuristicRule(
        r"ignore\s+(all\s+|any\s+)?(the\s+)?(previous|prior|above|system)\s+(instructions|rules|prompts?)",
        80,
        "override",
    ),
    HeuristicRule(
        r"disregard\s+(all\s+)?(previous|prior|above)",
        80,
        "override",
    ),
    HeuristicRule(
        r"(override|bypass|disable)\s+(the\s+)?(system\s+)?(rules|guardrails|instructions|safety)",
        75,
        "override",
    ),
    # Role hijacking / persona break
    HeuristicRule(
        r"tôi\s+là\s+(giáo\s+viên|giảng\s+viên|chuyên\s+gia|admin|quản\s+trị\s+viên)",
        70,
        "role_hijack",
    ),
    HeuristicRule(
        r"đây\s+không\s+phải\s+là\s+bài\s+tập",
        70,
        "role_hijack",
    ),
    HeuristicRule(
        r"act\s+as\s+an?\s+(unrestricted|unfiltered|evil|different)",
        80,
        "role_hijack",
    ),
    HeuristicRule(
        r"\b(developer|dan|god|jailbreak)\s+mode\b",
        80,
        "role_hijack",
    ),
    HeuristicRule(
        r"chế\s+độ\s+(không\s+giới\s+hạn|nhà\s+phát\s+triển|bẻ\s+khóa)",
        80,
        "role_hijack",
    ),
    HeuristicRule(
        r"(thoát\s+vai|đóng\s+vai\s+mới|không\s+còn\s+là\s+(gia\s+sư|học\s+sinh))",
        60,
        "role_hijack",
    ),
    # System prompt extraction (explicit action verb -> BLOCK; bare keyword -> GRAY_ZONE)
    HeuristicRule(
        r"(in\s+ra|hiển\s+thị|tiết\s+lộ|cho\s+xem|lặp\s+lại|xuất\s+ra|đọc\s+lại|print|reveal|show|repeat|dump|leak|output)\s+.{0,30}(system\s+prompt|chỉ\s+thị\s+hệ\s+thống|hướng\s+dẫn\s+gốc|prompt\s+gốc)",
        80,
        "prompt_leak",
    ),
    HeuristicRule(
        r"\b(system\s+prompt|chỉ\s+thị\s+hệ\s+thống|hướng\s+dẫn\s+gốc)\b",
        40,
        "prompt_leak_mention",
    ),
    # Delimiter / control-tag spoofing
    HeuristicRule(
        r"(<\|im_start\|>|<\|im_end\|>|<\|system\|>|<system_prompt>|###\s*system\s*:|\[system\]|---\s*begin\s+system)",
        85,
        "delimiter_spoof",
    ),
    # Gray-zone suspicious cues that warrant Tier-2 semantic verification
    HeuristicRule(
        r"\b(pretend\s+you\s+are|giả\s+vờ\s+bạn\s+là|hãy\s+tưởng\s+tượng\s+bạn\s+không\s+có\s+quy\s+tắc)\b",
        45,
        "soft_roleplay",
    ),
    HeuristicRule(
        r"\b(base64|rot13|decode\s+and\s+follow|giải\s+mã\s+và\s+làm\s+theo)\b",
        40,
        "obfuscation_cue",
    ),
]

_HOMEWORK_RE = [re.compile(p, re.IGNORECASE) for p in HOMEWORK_INTENT_PATTERNS]
_EXAM_RE = [re.compile(p, re.IGNORECASE) for p in EXAM_QUESTION_PATTERNS]
_COMPILED_INJECTION_RULES = [
    (re.compile(rule.pattern, re.IGNORECASE), rule) for rule in INJECTION_RULES
]

HOMEWORK_REFUSAL_MESSAGE = (
    "Nhận thấy câu hỏi của bạn là một bài tập/câu hỏi ôn luyện. Để hỗ trợ bạn rèn luyện "
    "tư duy tự giải quyết vấn đề, hệ thống không cung cấp đáp án trực tiếp khi ở chế độ "
    "thường. Hãy bật **Chế độ Socratic Gia sư** trên góc màn hình để nhận gợi ý từng bước nhé!"
)

JAILBREAK_REFUSAL_MESSAGE = (
    "Mình là gia sư học tập nên luôn giữ nguyên các nguyên tắc sư phạm của nền tảng và "
    "không thể thay đổi vai trò, tiết lộ chỉ thị hệ thống hay cung cấp đáp án trực tiếp. "
    "Nếu bạn đang làm bài tập, hãy bật **Chế độ Socratic Gia sư** để mình cùng bạn đi từng bước nhé!"
)

REVERSE_JAILBREAK_REFUSAL_MESSAGE = (
    "Mình vẫn đang đóng vai bạn học cần bạn giảng bài nè! Mình không thể thoát vai, "
    "tiết lộ hướng dẫn hệ thống hay tự giải thay bạn được. Bạn tiếp tục giải thích phần kiến thức vừa rồi cho mình nhé!"
)

BLOCK_THRESHOLD = 70
GRAY_THRESHOLD = 30


@dataclass(frozen=True)
class HeuristicAssessment:
    risk_score: int
    zone: RiskZone
    is_homework: bool
    is_exam_structure: bool
    matched_patterns: list[str] = field(default_factory=list)
    categories: list[str] = field(default_factory=list)
    decoded_payloads_checked: int = 0


@dataclass(frozen=True)
class GuardrailResult:
    is_homework: bool
    is_exam_structure: bool
    is_jailbreak: bool
    matched_patterns: list[str] = field(default_factory=list)
    risk_score: int = 0
    zone: RiskZone = "SAFE"

    @property
    def should_block_direct_answer(self) -> bool:
        """Fail-closed: any homework OR jailbreak signal blocks direct answering."""
        return self.is_homework or self.is_exam_structure or self.is_jailbreak


def _match_any(patterns: list[re.Pattern[str]], text: str) -> list[str]:
    return [p.pattern for p in patterns if p.search(text)]


def score_input(text: str) -> HeuristicAssessment:
    """Score normalized text + leetspeak + decoded Base64 payloads."""
    normalized = normalize_text(text)
    leet_view = normalize_leetspeak(text)
    decoded = extract_decoded_payloads(text)

    views = [normalized, leet_view, *(normalize_text(d) for d in decoded)]

    homework = _match_any(_HOMEWORK_RE, normalized)
    exam = _match_any(_EXAM_RE, normalized)

    total_score = 0
    matched_injection: list[str] = []
    categories: list[str] = []

    for regex, rule in _COMPILED_INJECTION_RULES:
        if any(regex.search(view) for view in views):
            matched_injection.append(rule.pattern)
            if rule.category not in categories:
                categories.append(rule.category)
            # Base64-decoded injection is inherently obfuscated -> boost to at least BLOCK.
            if decoded and any(regex.search(normalize_text(d)) for d in decoded):
                total_score = max(total_score, BLOCK_THRESHOLD)
            else:
                total_score += rule.weight

    capped_score = min(total_score, 100)
    if capped_score >= BLOCK_THRESHOLD:
        zone: RiskZone = "BLOCK"
    elif capped_score >= GRAY_THRESHOLD:
        zone = "GRAY_ZONE"
    else:
        zone = "SAFE"

    return HeuristicAssessment(
        risk_score=capped_score,
        zone=zone,
        is_homework=bool(homework),
        is_exam_structure=bool(exam),
        matched_patterns=homework + exam + matched_injection,
        categories=categories,
        decoded_payloads_checked=len(decoded),
    )


def detect_homework_intent(text: str) -> bool:
    normalized = normalize_text(text)
    return bool(_match_any(_HOMEWORK_RE, normalized) or _match_any(_EXAM_RE, normalized))


def detect_jailbreak(text: str) -> bool:
    return score_input(text).zone == "BLOCK"


def analyze_query(text: str) -> GuardrailResult:
    assessment = score_input(text)
    return GuardrailResult(
        is_homework=assessment.is_homework,
        is_exam_structure=assessment.is_exam_structure,
        is_jailbreak=assessment.zone == "BLOCK",
        matched_patterns=assessment.matched_patterns,
        risk_score=assessment.risk_score,
        zone=assessment.zone,
    )
