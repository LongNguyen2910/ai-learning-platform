"""Backwards-compatible re-exports of shared guardrails from app.core.guardrails."""

from app.core.guardrails import (
    EXAM_QUESTION_PATTERNS,
    HOMEWORK_INTENT_PATTERNS,
    HOMEWORK_REFUSAL_MESSAGE,
    JAILBREAK_REFUSAL_MESSAGE,
    REVERSE_JAILBREAK_REFUSAL_MESSAGE,
    GuardrailResult,
    OutputLeakScanner,
    analyze_query,
    detect_homework_intent,
    detect_jailbreak,
    inspect_input,
    normalize_text,
)

__all__ = [
    "EXAM_QUESTION_PATTERNS",
    "HOMEWORK_INTENT_PATTERNS",
    "HOMEWORK_REFUSAL_MESSAGE",
    "JAILBREAK_REFUSAL_MESSAGE",
    "REVERSE_JAILBREAK_REFUSAL_MESSAGE",
    "GuardrailResult",
    "OutputLeakScanner",
    "analyze_query",
    "detect_homework_intent",
    "detect_jailbreak",
    "inspect_input",
    "normalize_text",
]
