"""RAG Evaluation module for AI Learning Platform."""

from app.ai_engine.evaluation.adapters import GeminiRagasEmbeddings, GeminiRagasLLM
from app.ai_engine.evaluation.citation_metrics import (
    GroupCitationSummary,
    SampleCitationMetrics,
    SampleCitationResult,
    aggregate_citation_metrics,
    compute_sample_citation_metrics,
    extract_cited_pages,
)
from app.ai_engine.evaluation.citation_runner import (
    CitationEvaluationReport,
    CitationEvaluationRunner,
    save_citation_report,
)
from app.ai_engine.evaluation.metrics import get_ragas_metrics
from app.ai_engine.evaluation.reporter import EvaluationReport, generate_markdown_report
from app.ai_engine.evaluation.runner import RAGEvaluationRunner
from app.ai_engine.evaluation.textbook_ingestor import (
    DEFAULT_EVAL_COLLECTION,
    TextbookSpec,
    generate_hybrid_citation_dataset,
    ingest_textbooks_to_qdrant,
    load_textbook_manifest,
)

__all__ = [
    "GeminiRagasLLM",
    "GeminiRagasEmbeddings",
    "get_ragas_metrics",
    "EvaluationReport",
    "generate_markdown_report",
    "RAGEvaluationRunner",
    "CitationEvaluationRunner",
    "CitationEvaluationReport",
    "save_citation_report",
    "GroupCitationSummary",
    "SampleCitationMetrics",
    "SampleCitationResult",
    "aggregate_citation_metrics",
    "compute_sample_citation_metrics",
    "extract_cited_pages",
    "DEFAULT_EVAL_COLLECTION",
    "TextbookSpec",
    "load_textbook_manifest",
    "ingest_textbooks_to_qdrant",
    "generate_hybrid_citation_dataset",
]
