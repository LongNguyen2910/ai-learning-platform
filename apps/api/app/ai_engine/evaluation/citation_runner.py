"""Runner for evaluating RAG page citation accuracy across real textbooks."""

from __future__ import annotations

import asyncio
import json
import logging
import random
import re
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from google import genai
from google.genai import types

from app.ai_engine.evaluation.citation_metrics import (
    GroupCitationSummary,
    SampleCitationResult,
    aggregate_citation_metrics,
    compute_sample_citation_metrics,
    extract_cited_pages,
)
from app.ai_engine.evaluation.textbook_ingestor import DEFAULT_EVAL_COLLECTION
from app.core.config import settings
from app.modules.chat.prompt_composer import compose_system_prompt
from app.modules.chat.service import ChatRAGService
from app.modules.documents.vector_service import DocumentVectorService

logger = logging.getLogger(__name__)

DEFAULT_TARGET_CITATION_ACCURACY = 0.90


@dataclass
class CitationEvaluationReport:
    """Complete benchmark report for page citation accuracy."""

    title: str
    collection_name: str
    model_name: str
    target_accuracy: float
    overall: GroupCitationSummary
    per_doc: dict[str, GroupCitationSummary]
    sample_results: list[SampleCitationResult]
    passed: bool
    created_at: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "title": self.title,
            "collection_name": self.collection_name,
            "model_name": self.model_name,
            "target_accuracy": self.target_accuracy,
            "passed": self.passed,
            "created_at": self.created_at,
            "overall": self.overall.to_dict(),
            "per_doc": {k: v.to_dict() for k, v in self.per_doc.items()},
            "samples": [s.to_dict() for s in self.sample_results],
        }


def generate_citation_markdown_report(report: CitationEvaluationReport) -> str:
    """Render a human-readable Markdown report with per-textbook breakdown and failures."""
    status_badge = "PASSED" if report.passed else "FAILED"
    lines = [
        f"# {report.title}",
        "",
        f"- **Timestamp:** {report.created_at}",
        f"- **Collection:** `{report.collection_name}`",
        f"- **Model:** `{report.model_name}`",
        f"- **Target Citation Accuracy:** `{report.target_accuracy * 100:.1f}%`",
        f"- **Overall Status:** **{status_badge}** (`{report.overall.citation_accuracy * 100:.2f}%`)",
        "",
        "## 1. Summary by Textbook & Overall",
        "",
        "| Group | Samples | Retrieval Hit@K | Citation Accuracy | Hallucination Rate | No-Citation Rate | Mean MRR | Avg Retrieval (ms) | Avg Gen (ms) |",
        "| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |",
    ]

    groups = list(report.per_doc.values()) + [report.overall]
    for g in groups:
        label = f"**{g.group_name}**" if g.group_name == "overall" else f"`{g.group_name}`"
        lines.append(
            f"| {label} | {g.total_samples} | {g.retrieval_hit_rate * 100:.1f}% | "
            f"{g.citation_accuracy * 100:.1f}% | {g.hallucination_rate * 100:.1f}% | "
            f"{g.no_citation_rate * 100:.1f}% | {g.mean_retrieval_mrr:.3f} | "
            f"{g.avg_retrieval_latency_ms:.0f} | {g.avg_generation_latency_ms:.0f} |"
        )

    failures = [s for s in report.sample_results if not s.metrics.citation_accurate]
    lines.extend(["", f"## 2. Failed Citations ({len(failures)}/{report.overall.total_samples})", ""])
    if not failures:
        lines.append("All samples passed page citation accuracy!")
    else:
        lines.append("| ID | Doc | Expected | Retrieved | Cited | Hallucinated | Question |")
        lines.append("| :--- | :--- | :--- | :--- | :--- | :--- | :--- |")
        for f_item in failures[:30]:
            q_short = f_item.user_input.replace("|", "\\|")[:70]
            lines.append(
                f"| `{f_item.sample_id}` | `{f_item.doc_id}` | "
                f"{f_item.metrics.expected_pages} | {f_item.metrics.retrieved_pages} | "
                f"{f_item.metrics.cited_pages} | {f_item.metrics.hallucinated_pages} | {q_short} |"
            )

    return "\n".join(lines) + "\n"


def save_citation_report(
    report: CitationEvaluationReport,
    output_dir: Path,
) -> tuple[Path, Path]:
    """Save citation evaluation report in both Markdown and JSON formats."""
    output_dir.mkdir(parents=True, exist_ok=True)
    ts = datetime.now(UTC).strftime("%Y%m%d_%H%M%S")
    md_path = output_dir / f"citation_eval_report_{ts}.md"
    json_path = output_dir / f"citation_eval_report_{ts}.json"

    md_path.write_text(generate_citation_markdown_report(report), encoding="utf-8")
    json_path.write_text(
        json.dumps(report.to_dict(), ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return md_path, json_path


class CitationEvaluationRunner:
    """Orchestrates real RAG retrieval + generation + deterministic page citation scoring."""

    def __init__(
        self,
        *,
        collection_name: str = DEFAULT_EVAL_COLLECTION,
        model_name: str | None = None,
        similarity_top_k: int = 5,
        score_threshold: float = 0.35,
        target_accuracy: float = DEFAULT_TARGET_CITATION_ACCURACY,
        max_concurrency: int = 1,
        request_spacing_seconds: float = 4.2,
        cache_path: Path | None = None,
        use_cache: bool = True,
    ) -> None:
        self.collection_name = collection_name
        self.model_name = model_name or settings.GEMINI_MODEL or "gemini-2.5-flash"
        self.similarity_top_k = similarity_top_k
        self.score_threshold = score_threshold
        self.target_accuracy = target_accuracy
        self.semaphore = asyncio.Semaphore(max_concurrency)
        self.request_spacing_seconds = request_spacing_seconds
        self.use_cache = use_cache
        self.cache_path = cache_path or (
            settings.PROJECT_ROOT
            / "apps"
            / "api"
            / "data"
            / "evaluation"
            / ".citation_eval_cache.json"
        )
        self.vector_service = DocumentVectorService(collection_name=collection_name)
        self.rag_service = ChatRAGService(vector_service=self.vector_service)
        self.genai_client = genai.Client(api_key=settings.GEMINI_API_KEY)

    def _load_cache(self) -> dict[str, dict[str, Any]]:
        if not self.use_cache or not self.cache_path.exists():
            return {}
        try:
            return json.loads(self.cache_path.read_text(encoding="utf-8"))
        except Exception as exc:
            logger.warning("Could not read citation eval cache: %s", exc)
            return {}

    def _save_cache(self, cache: dict[str, dict[str, Any]]) -> None:
        if not self.use_cache:
            return
        try:
            self.cache_path.parent.mkdir(parents=True, exist_ok=True)
            self.cache_path.write_text(
                json.dumps(cache, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
        except Exception as exc:
            logger.warning("Could not write citation eval cache: %s", exc)

    async def _evaluate_sample(
        self,
        item: dict[str, Any],
        cache: dict[str, dict[str, Any]],
    ) -> SampleCitationResult:
        sample_id = str(item.get("id", "unknown"))
        doc_id = str(item.get("doc_id", ""))
        user_input = str(item.get("user_input", ""))
        expected_pages = [int(p) for p in item.get("expected_pages", [])]
        question_type = str(item.get("question_type", "factual"))

        cache_key = f"{self.collection_name}::{self.model_name}::{doc_id}::{sample_id}::{user_input[:60]}"
        if self.use_cache and cache_key in cache:
            cached = cache[cache_key]
            retrieved_pages = [int(p) for p in cached["retrieved_pages"]]
            response = str(cached["response"])
            cited_pages = extract_cited_pages(response)
            metrics = compute_sample_citation_metrics(expected_pages, retrieved_pages, cited_pages)
            return SampleCitationResult(
                sample_id=sample_id,
                doc_id=doc_id,
                user_input=user_input,
                response=response,
                metrics=metrics,
                retrieval_latency_ms=float(cached.get("retrieval_latency_ms", 0.0)),
                generation_latency_ms=float(cached.get("generation_latency_ms", 0.0)),
                question_type=question_type,
            )

        async with self.semaphore:
            t0 = time.perf_counter()
            chunks = await self.rag_service.retrieve_relevant_chunks(
                document_id=doc_id,
                query=user_input,
                similarity_top_k=self.similarity_top_k,
                score_threshold=self.score_threshold,
            )
            retrieval_ms = (time.perf_counter() - t0) * 1000.0
            retrieved_pages = [c.page_number for c in chunks]

            system_prompt = compose_system_prompt(socratic_tier=0, chunks=chunks)

            response_text = ""
            error_msg: str | None = None
            t1 = time.perf_counter()
            for attempt in range(5):
                try:
                    res = await self.genai_client.aio.models.generate_content(
                        model=self.model_name,
                        contents=user_input,
                        config=types.GenerateContentConfig(
                            system_instruction=system_prompt,
                            temperature=0.0,
                        ),
                    )
                    response_text = res.text or ""
                    error_msg = None
                    break
                except Exception as exc:
                    error_msg = str(exc)
                    if attempt == 4:
                        logger.error("Generation failed for %s: %s", sample_id, exc)
                    else:
                        match = re.search(
                            r"retry(?:\s+in|\s+after|Delay['\":\s]+)\s*(\d+(?:\.\d+)?)\s*s",
                            error_msg,
                            re.IGNORECASE,
                        )
                        if match:
                            delay = float(match.group(1)) + random.uniform(0.5, 1.5)
                        elif "429" in error_msg or "RESOURCE_EXHAUSTED" in error_msg:
                            delay = max(15.0, (2**attempt) * 5.0) + random.uniform(0.5, 1.5)
                        else:
                            delay = (2**attempt) + random.uniform(0.2, 0.8)
                        await asyncio.sleep(delay)
            generation_ms = (time.perf_counter() - t1) * 1000.0
            if self.request_spacing_seconds > 0:
                await asyncio.sleep(self.request_spacing_seconds)

            cited_pages = extract_cited_pages(response_text)
            metrics = compute_sample_citation_metrics(
                expected_pages=expected_pages,
                retrieved_pages=retrieved_pages,
                cited_pages=cited_pages,
            )

            if error_msg is None:
                cache[cache_key] = {
                    "retrieved_pages": retrieved_pages,
                    "response": response_text,
                    "retrieval_latency_ms": retrieval_ms,
                    "generation_latency_ms": generation_ms,
                }
                self._save_cache(cache)

            return SampleCitationResult(
                sample_id=sample_id,
                doc_id=doc_id,
                user_input=user_input,
                response=response_text,
                metrics=metrics,
                retrieval_latency_ms=retrieval_ms,
                generation_latency_ms=generation_ms,
                question_type=question_type,
                error=error_msg,
            )

    async def run(
        self,
        dataset: list[dict[str, Any]],
        *,
        title: str = "RAG Page Citation Benchmark (3 Real Textbooks)",
    ) -> CitationEvaluationReport:
        """Execute citation evaluation across all samples in the dataset."""
        cache = self._load_cache()
        tasks = [self._evaluate_sample(item, cache) for item in dataset]
        sample_results = await asyncio.gather(*tasks)

        overall, per_doc = aggregate_citation_metrics(sample_results)
        passed = overall.citation_accuracy >= self.target_accuracy

        return CitationEvaluationReport(
            title=title,
            collection_name=self.collection_name,
            model_name=self.model_name,
            target_accuracy=self.target_accuracy,
            overall=overall,
            per_doc=per_doc,
            sample_results=sample_results,
            passed=passed,
            created_at=datetime.now(UTC).isoformat(),
        )
