"""Deterministic metrics for evaluating RAG page citation accuracy and retrieval quality."""

from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any

# Matches [[Trang 14]] or [[Trang 14, 15]] or fallback "Trang 14"
_TAG_PATTERN = re.compile(r"\[\[Trang\s+(\d+(?:\s*,\s*\d+)*)\]\]", re.IGNORECASE)
_FALLBACK_PATTERN = re.compile(r"\bTrang\s+(\d+)\b", re.IGNORECASE)


def extract_cited_pages(response_text: str) -> set[int]:
    """Extract cited 1-indexed page numbers from an LLM response.

    Prioritizes explicit ``[[Trang X]]`` tags and also checks ``Trang X``
    mentions, matching ``ChatService`` citation extraction behavior.
    """
    if not response_text:
        return set()

    pages: set[int] = set()
    for match in _TAG_PATTERN.finditer(response_text):
        for part in match.group(1).split(","):
            part = part.strip()
            if part.isdigit():
                pages.add(int(part))

    for match in _FALLBACK_PATTERN.finditer(response_text):
        pages.add(int(match.group(1)))

    return pages


@dataclass
class SampleCitationMetrics:
    """Per-sample deterministic citation and retrieval metrics."""

    retrieval_hit: bool
    citation_accurate: bool
    has_hallucinated_citation: bool
    has_no_citation: bool
    retrieval_mrr: float
    expected_pages: list[int]
    retrieved_pages: list[int]
    cited_pages: list[int]
    hallucinated_pages: list[int] = field(default_factory=list)


def compute_sample_citation_metrics(
    expected_pages: list[int],
    retrieved_pages: list[int],
    cited_pages: set[int],
) -> SampleCitationMetrics:
    """Compute page-level retrieval and end-to-end citation metrics for one query.

    Rules:
    - Retrieval Page Hit@K: 1 if retrieved_pages intersects expected_pages.
    - End-to-End Citation Accuracy: 1 if cited_pages intersects expected_pages
      AND all cited_pages are a subset of retrieved_pages (zero hallucination).
    - Hallucinated Citation: any cited page not present in retrieved_pages.
    """
    expected_set = set(expected_pages)
    retrieved_set = set(retrieved_pages)

    retrieval_hit = bool(expected_set & retrieved_set)

    retrieval_mrr = 0.0
    for idx, page in enumerate(retrieved_pages):
        if page in expected_set:
            retrieval_mrr = 1.0 / (idx + 1)
            break

    hallucinated_set = cited_pages - retrieved_set
    has_hallucinated = bool(hallucinated_set)
    has_no_citation = len(cited_pages) == 0

    citation_accurate = bool(cited_pages & expected_set) and not has_hallucinated

    return SampleCitationMetrics(
        retrieval_hit=retrieval_hit,
        citation_accurate=citation_accurate,
        has_hallucinated_citation=has_hallucinated,
        has_no_citation=has_no_citation,
        retrieval_mrr=retrieval_mrr,
        expected_pages=sorted(expected_set),
        retrieved_pages=list(retrieved_pages),
        cited_pages=sorted(cited_pages),
        hallucinated_pages=sorted(hallucinated_set),
    )


@dataclass
class SampleCitationResult:
    """Full evaluation record for a single benchmark question."""

    sample_id: str
    doc_id: str
    user_input: str
    response: str
    metrics: SampleCitationMetrics
    retrieval_latency_ms: float = 0.0
    generation_latency_ms: float = 0.0
    question_type: str = "factual"
    error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.sample_id,
            "doc_id": self.doc_id,
            "user_input": self.user_input,
            "question_type": self.question_type,
            "expected_pages": self.metrics.expected_pages,
            "retrieved_pages": self.metrics.retrieved_pages,
            "cited_pages": self.metrics.cited_pages,
            "hallucinated_pages": self.metrics.hallucinated_pages,
            "retrieval_hit": self.metrics.retrieval_hit,
            "citation_accurate": self.metrics.citation_accurate,
            "has_hallucinated_citation": self.metrics.has_hallucinated_citation,
            "has_no_citation": self.metrics.has_no_citation,
            "retrieval_mrr": round(self.metrics.retrieval_mrr, 4),
            "retrieval_latency_ms": round(self.retrieval_latency_ms, 2),
            "generation_latency_ms": round(self.generation_latency_ms, 2),
            "response": self.response,
            "error": self.error,
        }


@dataclass
class GroupCitationSummary:
    """Aggregated citation metrics for a single textbook or overall dataset."""

    group_name: str
    total_samples: int
    retrieval_hit_rate: float
    citation_accuracy: float
    hallucination_rate: float
    no_citation_rate: float
    mean_retrieval_mrr: float
    avg_retrieval_latency_ms: float
    avg_generation_latency_ms: float

    def to_dict(self) -> dict[str, Any]:
        return {
            "group_name": self.group_name,
            "total_samples": self.total_samples,
            "retrieval_hit_rate": round(self.retrieval_hit_rate, 4),
            "citation_accuracy": round(self.citation_accuracy, 4),
            "hallucination_rate": round(self.hallucination_rate, 4),
            "no_citation_rate": round(self.no_citation_rate, 4),
            "mean_retrieval_mrr": round(self.mean_retrieval_mrr, 4),
            "avg_retrieval_latency_ms": round(self.avg_retrieval_latency_ms, 2),
            "avg_generation_latency_ms": round(self.avg_generation_latency_ms, 2),
        }


def _summarize_group(name: str, items: list[SampleCitationResult]) -> GroupCitationSummary:
    n = len(items)
    if n == 0:
        return GroupCitationSummary(
            group_name=name,
            total_samples=0,
            retrieval_hit_rate=0.0,
            citation_accuracy=0.0,
            hallucination_rate=0.0,
            no_citation_rate=0.0,
            mean_retrieval_mrr=0.0,
            avg_retrieval_latency_ms=0.0,
            avg_generation_latency_ms=0.0,
        )

    return GroupCitationSummary(
        group_name=name,
        total_samples=n,
        retrieval_hit_rate=sum(1 for x in items if x.metrics.retrieval_hit) / n,
        citation_accuracy=sum(1 for x in items if x.metrics.citation_accurate) / n,
        hallucination_rate=sum(1 for x in items if x.metrics.has_hallucinated_citation) / n,
        no_citation_rate=sum(1 for x in items if x.metrics.has_no_citation) / n,
        mean_retrieval_mrr=sum(x.metrics.retrieval_mrr for x in items) / n,
        avg_retrieval_latency_ms=sum(x.retrieval_latency_ms for x in items) / n,
        avg_generation_latency_ms=sum(x.generation_latency_ms for x in items) / n,
    )


def aggregate_citation_metrics(
    results: list[SampleCitationResult],
) -> tuple[GroupCitationSummary, dict[str, GroupCitationSummary]]:
    """Compute overall summary and per-document breakdown."""
    overall = _summarize_group("overall", results)

    by_doc: dict[str, list[SampleCitationResult]] = defaultdict(list)
    for res in results:
        by_doc[res.doc_id].append(res)

    per_doc = {
        doc_id: _summarize_group(doc_id, items)
        for doc_id, items in sorted(by_doc.items())
    }
    return overall, per_doc
