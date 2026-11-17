"""Shared AI security guardrails for prompt-injection & system-prompt leak defense."""

from app.core.guardrails.input_heuristics import (
    BLOCK_THRESHOLD,
    EXAM_QUESTION_PATTERNS,
    GRAY_THRESHOLD,
    HOMEWORK_INTENT_PATTERNS,
    HOMEWORK_REFUSAL_MESSAGE,
    INJECTION_RULES,
    JAILBREAK_REFUSAL_MESSAGE,
    REVERSE_JAILBREAK_REFUSAL_MESSAGE,
    GuardrailResult,
    HeuristicAssessment,
    HeuristicRule,
    RiskZone,
    analyze_query,
    detect_homework_intent,
    detect_jailbreak,
    score_input,
)
from app.core.guardrails.normalizer import (
    extract_decoded_payloads,
    normalize_leetspeak,
    normalize_text,
    strip_invisible_chars,
)
from app.core.guardrails.output_guard import OutputLeakScanner
from app.core.guardrails.pipeline import (
    InputInspectionResult,
    Persona,
    inspect_input,
    refusal_for_persona,
)
from app.core.guardrails.semantic_classifier import SemanticClassifier, SemanticVerdict

__all__ = [
    "BLOCK_THRESHOLD",
    "EXAM_QUESTION_PATTERNS",
    "GRAY_THRESHOLD",
    "HOMEWORK_INTENT_PATTERNS",
    "HOMEWORK_REFUSAL_MESSAGE",
    "INJECTION_RULES",
    "JAILBREAK_REFUSAL_MESSAGE",
    "REVERSE_JAILBREAK_REFUSAL_MESSAGE",
    "GuardrailResult",
    "HeuristicAssessment",
    "HeuristicRule",
    "InputInspectionResult",
    "OutputLeakScanner",
    "Persona",
    "RiskZone",
    "SemanticClassifier",
    "SemanticVerdict",
    "analyze_query",
    "detect_homework_intent",
    "detect_jailbreak",
    "extract_decoded_payloads",
    "inspect_input",
    "normalize_leetspeak",
    "normalize_text",
    "refusal_for_persona",
    "score_input",
    "strip_invisible_chars",
]
