"""Pytest quality gate for RAG page citation accuracy (> 90%) on 3 real textbooks."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from app.ai_engine.evaluation.citation_runner import (
    DEFAULT_TARGET_CITATION_ACCURACY,
    CitationEvaluationRunner,
)


@pytest.mark.asyncio
@pytest.mark.skipif(
    os.getenv("RUN_CITATION_EVAL") != "1",
    reason="Set RUN_CITATION_EVAL=1 to execute live Qdrant + Gemini citation quality gate.",
)
async def test_textbook_citation_accuracy_meets_target() -> None:
    api_root = Path(__file__).resolve().parents[2]
    dataset_path = api_root / "data" / "evaluation" / "textbooks" / "citation_golden_dataset.json"
    assert dataset_path.exists(), f"Missing citation dataset at {dataset_path}"

    dataset = json.loads(dataset_path.read_text(encoding="utf-8"))
    assert len(dataset) > 0, "Citation dataset must not be empty"

    runner = CitationEvaluationRunner(target_accuracy=DEFAULT_TARGET_CITATION_ACCURACY)
    report = await runner.run(dataset=dataset)

    assert report.overall.citation_accuracy >= DEFAULT_TARGET_CITATION_ACCURACY, (
        f"Citation accuracy {report.overall.citation_accuracy:.2%} is below "
        f"target {DEFAULT_TARGET_CITATION_ACCURACY:.0%}"
    )
