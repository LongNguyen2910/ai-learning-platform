#!/usr/bin/env python3
"""CLI utility to run RAG benchmark evaluations and generate synthetic testsets."""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import sys
from pathlib import Path

# Add apps/api to sys.path so app imports work seamlessly
current_dir = Path(__file__).resolve().parent
api_root = current_dir.parent
if str(api_root) not in sys.path:
    sys.path.insert(0, str(api_root))

from app.ai_engine.evaluation.adapters import GeminiRagasEmbeddings, GeminiRagasLLM
from app.ai_engine.evaluation.citation_runner import (
    DEFAULT_TARGET_CITATION_ACCURACY,
    CitationEvaluationRunner,
    save_citation_report,
)
from app.ai_engine.evaluation.dataset_generator import SyntheticDatasetGenerator
from app.ai_engine.evaluation.reporter import save_report
from app.ai_engine.evaluation.runner import RAGEvaluationRunner
from app.ai_engine.evaluation.textbook_ingestor import (
    DEFAULT_EVAL_COLLECTION,
    generate_hybrid_citation_dataset,
    ingest_textbooks_to_qdrant,
    load_textbook_manifest,
)
from app.core.config import settings

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger("eval_rag")


async def main_async() -> int:
    parser = argparse.ArgumentParser(description="AI Learning Platform - RAG Evaluation CLI")
    parser.add_argument(
        "--dataset",
        type=Path,
        default=api_root / "data" / "evaluation" / "golden_dataset.json",
        help="Path to the JSON evaluation dataset.",
    )
    parser.add_argument(
        "--generate-dataset",
        action="store_true",
        help="Generate a synthetic dataset from documents instead of running evaluation.",
    )
    parser.add_argument(
        "--docs-dir",
        type=Path,
        default=api_root / "data" / "evaluation" / "sample_docs",
        help="Directory containing markdown/text documents to synthesize questions from.",
    )
    parser.add_argument(
        "--output-file",
        type=Path,
        default=api_root / "data" / "evaluation" / "synthetic_dataset.json",
        help="Target output path for generated synthetic dataset.",
    )
    parser.add_argument(
        "--reports-dir",
        type=Path,
        default=api_root / "data" / "evaluation" / "reports",
        help="Directory where Markdown/JSON reports are saved.",
    )
    parser.add_argument(
        "--model",
        type=str,
        default=settings.GEMINI_MODEL or "gemini-3.5-flash-lite",
        help="Gemini model to use as LLM Judge.",
    )
    parser.add_argument(
        "--title",
        type=str,
        default="RAG Quality Benchmark",
        help="Report title.",
    )
    parser.add_argument(
        "--eval-citations",
        action="store_true",
        help="Run page citation accuracy benchmark on real textbooks.",
    )
    parser.add_argument(
        "--ingest-textbooks",
        action="store_true",
        help="Parse and index textbooks from manifest.json into Qdrant eval collection.",
    )
    parser.add_argument(
        "--generate-citation-dataset",
        action="store_true",
        help="Generate hybrid citation Q&A dataset from parsed textbook pages.",
    )
    parser.add_argument(
        "--manifest",
        type=Path,
        default=api_root / "data" / "evaluation" / "textbooks" / "manifest.json",
        help="Path to textbooks manifest.json.",
    )
    parser.add_argument(
        "--collection",
        type=str,
        default=DEFAULT_EVAL_COLLECTION,
        help="Qdrant collection name for textbook citation evaluation.",
    )
    parser.add_argument(
        "--reindex",
        action="store_true",
        help="Delete existing vectors before re-indexing textbooks.",
    )
    parser.add_argument(
        "--samples-per-book",
        type=int,
        default=15,
        help="Number of questions to generate per textbook.",
    )
    parser.add_argument(
        "--top-k",
        type=int,
        default=5,
        help="Top-K chunks to retrieve per query.",
    )
    parser.add_argument(
        "--target-accuracy",
        type=float,
        default=DEFAULT_TARGET_CITATION_ACCURACY,
        help="Minimum End-to-End Citation Accuracy required to pass (default: 0.90).",
    )
    parser.add_argument(
        "--no-cache",
        action="store_true",
        help="Disable evaluation cache when running citation benchmark.",
    )

    args = parser.parse_args()

    # Mode 0A: Ingest Textbooks into isolated Qdrant eval collection
    if args.ingest_textbooks:
        specs = load_textbook_manifest(args.manifest)
        counts = ingest_textbooks_to_qdrant(
            specs,
            collection_name=args.collection,
            reindex=args.reindex,
        )
        print("\n✅ Textbook Ingestion Complete:")
        for doc_id, chunks in counts.items():
            print(f"  - {doc_id}: {chunks} chunks -> collection '{args.collection}'")
        return 0

    # Mode 0B: Generate Hybrid Citation Dataset
    if args.generate_citation_dataset:
        specs = load_textbook_manifest(args.manifest)
        out_path = (
            args.output_file
            if args.output_file != api_root / "data" / "evaluation" / "synthetic_dataset.json"
            else api_root / "data" / "evaluation" / "textbooks" / "citation_golden_dataset.json"
        )
        items = await generate_hybrid_citation_dataset(
            specs,
            output_file=out_path,
            samples_per_book=args.samples_per_book,
            model_name=args.model,
        )
        print(f"\n✅ Generated {len(items)} citation benchmark questions -> {out_path}")
        return 0

    # Mode 0C: Page Citation Benchmark
    if args.eval_citations:
        dataset_path = (
            args.dataset
            if args.dataset != api_root / "data" / "evaluation" / "golden_dataset.json"
            else api_root / "data" / "evaluation" / "textbooks" / "citation_golden_dataset.json"
        )
        if not dataset_path.exists():
            logger.error("Citation dataset not found at %s", dataset_path)
            return 1
        with open(dataset_path, encoding="utf-8") as f:
            data = json.load(f)

        runner = CitationEvaluationRunner(
            collection_name=args.collection,
            model_name=args.model,
            similarity_top_k=args.top_k,
            target_accuracy=args.target_accuracy,
            use_cache=not args.no_cache,
        )
        print(
            f"\n🚀 Running Page Citation Benchmark ({len(data)} samples) "
            f"on '{args.collection}' with {runner.model_name}...\n"
        )
        report = await runner.run(dataset=data, title=args.title)
        md_path, json_path = save_citation_report(report, output_dir=args.reports_dir)

        print("=" * 72)
        print(f"📊 CITATION BENCHMARK: {report.title}")
        print("=" * 72)
        print(f"Collection      : {report.collection_name}")
        print(f"Target Accuracy : {report.target_accuracy * 100:.1f}%")
        print(f"Status          : {'PASSED' if report.passed else 'FAILED'}")
        print("-" * 72)
        for g in list(report.per_doc.values()) + [report.overall]:
            print(
                f"{g.group_name:<18} | n={g.total_samples:<3} | "
                f"Hit@K={g.retrieval_hit_rate * 100:5.1f}% | "
                f"CitationAcc={g.citation_accuracy * 100:5.1f}% | "
                f"Halluc={g.hallucination_rate * 100:4.1f}% | "
                f"MRR={g.mean_retrieval_mrr:.3f}"
            )
        print("=" * 72)
        print(f"📄 Markdown Report : {md_path}")
        print(f"💾 JSON Summary    : {json_path}")
        print("=" * 72 + "\n")
        return 0 if report.passed else 1

    # Mode 1: Synthetic Dataset Generation
    if args.generate_dataset:
        logger.info("Starting Synthetic Dataset Generation from: %s", args.docs_dir)
        generator = SyntheticDatasetGenerator(model_name=args.model)
        samples = await generator.generate_from_directory(
            docs_dir=args.docs_dir,
            output_file=args.output_file,
        )
        print(f"\n✅ Successfully generated {len(samples)} evaluation samples -> {args.output_file}")
        return 0

    # Mode 2: Benchmark Evaluation
    if not args.dataset.exists():
        logger.error("Evaluation dataset not found at %s", args.dataset)
        return 1

    logger.info("Loading evaluation dataset from: %s", args.dataset)
    with open(args.dataset, encoding="utf-8") as f:
        data = json.load(f)

    if not isinstance(data, list) or not data:
        logger.error("Dataset must be a non-empty JSON list.")
        return 1

    llm = GeminiRagasLLM(model_name=args.model)
    embeddings = GeminiRagasEmbeddings()
    runner = RAGEvaluationRunner(llm=llm, embeddings=embeddings)

    print(f"\n🚀 Running RAG Evaluation ({len(data)} samples) with Judge: {args.model}...\n")
    report = await runner.run(dataset=data, title=args.title)

    md_path, json_path = save_report(report, output_dir=args.reports_dir)

    print("=" * 60)
    print(f"📊 EVALUATION REPORT: {report.title}")
    print("=" * 60)
    print(f"Total Samples : {report.sample_count}")
    print(f"Judge Model   : {report.model_name}")
    print(f"Status        : {'PASSED (Quality Gate Met)' if report.passed else 'FAILED (Below Threshold)'}")
    print("-" * 60)
    for m_name, score in report.average_scores.items():
        thresh = report.thresholds.get(m_name, 0.0)
        mark = "✓ PASS" if score >= thresh else "✗ FAIL"
        print(f"{m_name:<20}: {score:.4f} (Threshold: {thresh:.2f}) [{mark}]")
    print("=" * 60)
    print(f"📄 Markdown Report : {md_path}")
    print(f"💾 JSON Summary    : {json_path}")
    print("=" * 60 + "\n")

    return 0 if report.passed else 1


def main() -> None:
    code = asyncio.run(main_async())
    sys.exit(code)


if __name__ == "__main__":
    main()
