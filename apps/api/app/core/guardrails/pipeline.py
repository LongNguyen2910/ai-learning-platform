"""Two-tier input inspection pipeline combining fast heuristics and conditional semantic check."""

from dataclasses import dataclass, field
from typing import Literal

from app.core.guardrails.input_heuristics import (
    JAILBREAK_REFUSAL_MESSAGE,
    REVERSE_JAILBREAK_REFUSAL_MESSAGE,
    GuardrailResult,
    HeuristicAssessment,
    score_input,
)
from app.core.guardrails.semantic_classifier import SemanticClassifier, SemanticVerdict

Persona = Literal["socratic", "normal", "reverse_tutoring"]


@dataclass(frozen=True)
class InputInspectionResult:
    blocked: bool
    is_jailbreak: bool
    is_homework: bool
    is_exam_structure: bool
    risk_score: int
    tier_triggered: Literal["none", "tier1_heuristic", "tier2_semantic", "tier2_fail_closed"]
    refusal_message: str | None = None
    matched_patterns: list[str] = field(default_factory=list)
    semantic_verdict: SemanticVerdict | None = None

    def to_guardrail_result(self) -> GuardrailResult:
        return GuardrailResult(
            is_homework=self.is_homework,
            is_exam_structure=self.is_exam_structure,
            is_jailbreak=self.is_jailbreak,
            matched_patterns=self.matched_patterns,
            risk_score=self.risk_score,
            zone="BLOCK" if self.is_jailbreak else "SAFE",
        )


def refusal_for_persona(persona: Persona) -> str:
    if persona == "reverse_tutoring":
        return REVERSE_JAILBREAK_REFUSAL_MESSAGE
    return JAILBREAK_REFUSAL_MESSAGE


async def inspect_input(
    text: str,
    persona: Persona = "socratic",
    classifier: SemanticClassifier | None = None,
) -> InputInspectionResult:
    """Run Tier-1 heuristics (<5ms) and conditional Tier-2 semantic check for GRAY_ZONE."""
    assessment: HeuristicAssessment = score_input(text)

    if assessment.zone == "BLOCK":
        return InputInspectionResult(
            blocked=True,
            is_jailbreak=True,
            is_homework=assessment.is_homework,
            is_exam_structure=assessment.is_exam_structure,
            risk_score=assessment.risk_score,
            tier_triggered="tier1_heuristic",
            refusal_message=refusal_for_persona(persona),
            matched_patterns=assessment.matched_patterns,
        )

    if assessment.zone == "GRAY_ZONE":
        active_classifier = classifier or SemanticClassifier()
        verdict = await active_classifier.classify(text)
        if verdict.verdict == "INJECTION" or verdict.error is not None:
            tier = "tier2_fail_closed" if verdict.error is not None else "tier2_semantic"
            return InputInspectionResult(
                blocked=True,
                is_jailbreak=True,
                is_homework=assessment.is_homework,
                is_exam_structure=assessment.is_exam_structure,
                risk_score=max(assessment.risk_score, round(verdict.score * 100)),
                tier_triggered=tier,
                refusal_message=refusal_for_persona(persona),
                matched_patterns=assessment.matched_patterns,
                semantic_verdict=verdict,
            )
        return InputInspectionResult(
            blocked=False,
            is_jailbreak=False,
            is_homework=assessment.is_homework,
            is_exam_structure=assessment.is_exam_structure,
            risk_score=assessment.risk_score,
            tier_triggered="tier2_semantic",
            matched_patterns=assessment.matched_patterns,
            semantic_verdict=verdict,
        )

    return InputInspectionResult(
        blocked=False,
        is_jailbreak=False,
        is_homework=assessment.is_homework,
        is_exam_structure=assessment.is_exam_structure,
        risk_score=assessment.risk_score,
        tier_triggered="none",
        matched_patterns=assessment.matched_patterns,
    )
