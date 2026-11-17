"""Unit tests for deterministic page citation metrics."""

from __future__ import annotations

from app.ai_engine.evaluation.citation_metrics import (
    SampleCitationResult,
    aggregate_citation_metrics,
    compute_sample_citation_metrics,
    extract_cited_pages,
)


def test_extract_cited_pages_parses_brackets_and_fallback() -> None:
    text = "Theo định nghĩa ở [[Trang 14]] và phần mở rộng tại Trang 15, ta có [[Trang 20, 21]]."
    assert extract_cited_pages(text) == {14, 15, 20, 21}
    assert extract_cited_pages("") == set()


def test_compute_sample_citation_metrics_exact_match_and_zero_hallucination() -> None:
    m = compute_sample_citation_metrics(
        expected_pages=[14],
        retrieved_pages=[12, 14, 15],
        cited_pages={14},
    )
    assert m.retrieval_hit is True
    assert m.citation_accurate is True
    assert m.has_hallucinated_citation is False
    assert m.has_no_citation is False
    assert m.retrieval_mrr == 0.5


def test_compute_sample_citation_metrics_rejects_hallucinated_page() -> None:
    # Cited page 14 (expected) AND page 99 (not in retrieved_pages) -> fails accuracy!
    m = compute_sample_citation_metrics(
        expected_pages=[14],
        retrieved_pages=[14, 15],
        cited_pages={14, 99},
    )
    assert m.retrieval_hit is True
    assert m.has_hallucinated_citation is True
    assert m.hallucinated_pages == [99]
    assert m.citation_accurate is False


def test_compute_sample_citation_metrics_handles_no_citation_and_zero_retrieval() -> None:
    m_no_cite = compute_sample_citation_metrics(
        expected_pages=[5],
        retrieved_pages=[5, 6],
        cited_pages=set(),
    )
    assert m_no_cite.retrieval_hit is True
    assert m_no_cite.has_no_citation is True
    assert m_no_cite.citation_accurate is False

    m_empty = compute_sample_citation_metrics(
        expected_pages=[5],
        retrieved_pages=[],
        cited_pages={5},
    )
    assert m_empty.retrieval_hit is False
    assert m_empty.retrieval_mrr == 0.0
    assert m_empty.has_hallucinated_citation is True
    assert m_empty.citation_accurate is False


def test_aggregate_citation_metrics_computes_overall_and_per_doc() -> None:
    r1 = SampleCitationResult(
        sample_id="q1",
        doc_id="book_a",
        user_input="Q1",
        response="[[Trang 3]]",
        metrics=compute_sample_citation_metrics([3], [3, 4], {3}),
        retrieval_latency_ms=100.0,
        generation_latency_ms=400.0,
    )
    r2 = SampleCitationResult(
        sample_id="q2",
        doc_id="book_b",
        user_input="Q2",
        response="No tag",
        metrics=compute_sample_citation_metrics([8], [8], set()),
        retrieval_latency_ms=200.0,
        generation_latency_ms=600.0,
    )
    overall, per_doc = aggregate_citation_metrics([r1, r2])

    assert overall.total_samples == 2
    assert overall.retrieval_hit_rate == 1.0
    assert overall.citation_accuracy == 0.5
    assert overall.no_citation_rate == 0.5
    assert overall.avg_retrieval_latency_ms == 150.0
    assert per_doc["book_a"].citation_accuracy == 1.0
    assert per_doc["book_b"].citation_accuracy == 0.0
