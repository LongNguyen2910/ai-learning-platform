"""Textbook PDF ingestor and hybrid citation dataset generator for RAG evaluation."""

from __future__ import annotations

import asyncio
import json
import logging
import random
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pymupdf
from google import genai
from google.genai import types

from app.core.config import settings
from app.modules.documents.schemas import ParsedPageMetadata
from app.modules.documents.vector_service import DocumentVectorService

logger = logging.getLogger(__name__)

DEFAULT_EVAL_COLLECTION = "rag_eval_textbooks"
_PAGE_FILE_RE = re.compile(r"^page_(\d+)\.md$")


@dataclass
class TextbookSpec:
    """Metadata describing a real textbook PDF for citation evaluation."""

    doc_id: str
    title: str
    pdf_path: Path
    parsed_pages_dir: Path | None = None
    language: str = "auto"


def load_textbook_manifest(manifest_path: Path) -> list[TextbookSpec]:
    """Load textbook definitions from manifest.json.

    Relative paths inside manifest.json are resolved relative to the project root.
    """
    with open(manifest_path, encoding="utf-8") as f:
        raw = json.load(f)

    items = raw.get("textbooks", raw) if isinstance(raw, dict) else raw
    specs: list[TextbookSpec] = []
    for entry in items:
        pdf_path = Path(entry["pdf_path"])
        if not pdf_path.is_absolute():
            pdf_path = settings.PROJECT_ROOT / pdf_path

        parsed_dir_raw = entry.get("parsed_pages_dir")
        parsed_dir: Path | None = None
        if parsed_dir_raw:
            parsed_dir = Path(parsed_dir_raw)
            if not parsed_dir.is_absolute():
                parsed_dir = settings.PROJECT_ROOT / parsed_dir

        specs.append(
            TextbookSpec(
                doc_id=entry["doc_id"],
                title=entry.get("title", entry["doc_id"]),
                pdf_path=pdf_path,
                parsed_pages_dir=parsed_dir,
                language=entry.get("language", "auto"),
            )
        )
    return specs


def ensure_parsed_pages(
    spec: TextbookSpec,
    cache_root: Path,
) -> list[ParsedPageMetadata]:
    """Return per-page markdown metadata, reusing cached pages or parsing PDF via PyMuPDF."""
    pages_dir = spec.parsed_pages_dir
    if pages_dir is None or not pages_dir.is_dir():
        pages_dir = cache_root / spec.doc_id / "pages"
        pages_dir.mkdir(parents=True, exist_ok=True)

    existing_files: dict[int, Path] = {}
    for p in pages_dir.glob("page_*.md"):
        m = _PAGE_FILE_RE.match(p.name)
        if m:
            existing_files[int(m.group(1))] = p

    if not existing_files:
        if not spec.pdf_path.is_file():
            raise FileNotFoundError(f"Textbook PDF not found: {spec.pdf_path}")

        logger.info("Parsing PDF '%s' -> %s", spec.pdf_path.name, pages_dir)
        doc = pymupdf.open(spec.pdf_path)
        try:
            for idx, page in enumerate(doc, start=1):
                text = (page.get_text("text") or "").strip()
                out_file = pages_dir / f"page_{idx}.md"
                if not text:
                    text = f"<!-- Trang {idx} để trống -->"
                out_file.write_text(text, encoding="utf-8")
                existing_files[idx] = out_file
        finally:
            doc.close()

    pages_meta: list[ParsedPageMetadata] = []
    for page_num in sorted(existing_files.keys()):
        file_path = existing_files[page_num]
        content = file_path.read_text(encoding="utf-8")
        pages_meta.append(
            ParsedPageMetadata(
                page_number=page_num,
                has_formula="$$" in content or "$" in content,
                has_image="![" in content or "[Hình" in content,
                char_count=len(content),
                file_path=str(file_path),
            )
        )
    return pages_meta


def ingest_textbooks_to_qdrant(
    specs: list[TextbookSpec],
    *,
    collection_name: str = DEFAULT_EVAL_COLLECTION,
    cache_root: Path | None = None,
    reindex: bool = False,
    chunk_size: int = 768,
    chunk_overlap: int = 100,
) -> dict[str, int]:
    """Ingest all textbooks into an isolated Qdrant evaluation collection.

    Returns a mapping of doc_id -> total chunks indexed.
    """
    cache_dir = cache_root or (
        settings.PROJECT_ROOT / "apps" / "api" / "data" / "evaluation" / "textbooks" / "parsed"
    )
    vector_service = DocumentVectorService(
        collection_name=collection_name,
        chunk_size=chunk_size,
        chunk_overlap=chunk_overlap,
    )
    vector_service.ensure_collection_ready()

    chunk_counts: dict[str, int] = {}
    for spec in specs:
        pages_meta = ensure_parsed_pages(spec, cache_dir)
        if reindex:
            logger.info("Deleting existing eval vectors for doc_id=%s", spec.doc_id)
            vector_service.delete_document_vectors(spec.doc_id)

        total_chunks = vector_service.index_document_pages(
            document_id=spec.doc_id,
            pages_meta=pages_meta,
            user_id=None,
            doc_title=spec.title,
        )
        chunk_counts[spec.doc_id] = total_chunks
        logger.info(
            "Indexed textbook '%s' (%d pages -> %d chunks) into '%s'",
            spec.doc_id,
            len(pages_meta),
            total_chunks,
            collection_name,
        )
    return chunk_counts


def _is_substantive_page(content: str, page_num: int, min_chars: int = 250) -> bool:
    """Filter out cover pages, empty pages, and pure table-of-contents pages."""
    if page_num <= 1:
        return False
    stripped = content.strip()
    if len(stripped) < min_chars:
        return False
    lower = stripped.lower()
    if "mục lục" in lower or "table of contents" in lower:
        return False
    if stripped.startswith("<!-- Trang") and "để trống" in stripped:
        return False
    return True


async def _sleep_for_rate_limit(exc: Exception, attempt: int, rng: random.Random) -> None:
    """Sleep according to Gemini RetryInfo delay if present, else exponential backoff."""
    msg = str(exc)
    match = re.search(r"retry(?:\s+in|\s+after|Delay['\":\s]+)\s*(\d+(?:\.\d+)?)\s*s", msg, re.IGNORECASE)
    if match:
        delay = float(match.group(1)) + rng.uniform(0.5, 1.5)
    elif "429" in msg or "RESOURCE_EXHAUSTED" in msg:
        delay = max(15.0, (2**attempt) * 5.0) + rng.uniform(0.5, 1.5)
    else:
        delay = (2**attempt) + rng.uniform(0.2, 0.8)
    logger.info("Rate limit / transient error, sleeping %.1fs before retry...", delay)
    await asyncio.sleep(delay)


async def generate_hybrid_citation_dataset(
    specs: list[TextbookSpec],
    *,
    output_file: Path,
    samples_per_book: int = 15,
    model_name: str | None = None,
    seed: int = 42,
    cache_root: Path | None = None,
) -> list[dict[str, Any]]:
    """Generate a draft hybrid Q&A dataset with ground-truth page numbers from parsed pages."""
    cache_dir = cache_root or (
        settings.PROJECT_ROOT / "apps" / "api" / "data" / "evaluation" / "textbooks" / "parsed"
    )
    client = genai.Client(api_key=settings.GEMINI_API_KEY)
    chosen_model = model_name or settings.GEMINI_MODEL or "gemini-2.5-flash"
    rng = random.Random(seed)
    semaphore = asyncio.Semaphore(1)

    dataset: list[dict[str, Any]] = []

    async def _gen_for_page(
        spec: TextbookSpec,
        page_num: int,
        content: str,
        idx: int,
    ) -> dict[str, Any] | None:
        prompt = (
            "You are creating a benchmark question-answer pair to test a RAG textbook tutor.\n"
            f"Textbook: {spec.title}\n"
            f"Source Page Number: {page_num}\n\n"
            "Page Content:\n"
            f"\"\"\"\n{content[:3500]}\n\"\"\"\n\n"
            "Task:\n"
            "1. Write ONE specific, self-contained question that can be answered directly from this page content.\n"
            "   - Use the SAME language as the page content (Vietnamese if Vietnamese, English if English).\n"
            "   - Do NOT mention the page number in the question.\n"
            "   - Make the question specific enough that it targets a concrete concept, definition, formula, example, or vocabulary item on this page.\n"
            "2. Write a concise reference answer (2-4 sentences) grounded strictly in this page.\n"
            "3. Classify question_type as 'factual' or 'conceptual'.\n\n"
            "Return ONLY valid JSON with keys: user_input, reference, question_type."
        )
        async with semaphore:
            for attempt in range(5):
                try:
                    resp = await client.aio.models.generate_content(
                        model=chosen_model,
                        contents=prompt,
                        config=types.GenerateContentConfig(
                            temperature=0.2,
                            response_mime_type="application/json",
                        ),
                    )
                    parsed = json.loads(resp.text or "{}")
                    user_input = (parsed.get("user_input") or "").strip()
                    reference = (parsed.get("reference") or "").strip()
                    q_type = parsed.get("question_type", "factual")
                    await asyncio.sleep(4.2)  # Stay under 15 RPM free-tier limit
                    if not user_input or not reference:
                        return None
                    return {
                        "id": f"{spec.doc_id}_q{idx:02d}",
                        "doc_id": spec.doc_id,
                        "user_input": user_input,
                        "expected_pages": [page_num],
                        "reference": reference,
                        "question_type": q_type,
                    }
                except Exception as exc:
                    if attempt == 4:
                        logger.warning(
                            "Failed generating question for %s page %d: %s",
                            spec.doc_id,
                            page_num,
                            exc,
                        )
                        return None
                    await _sleep_for_rate_limit(exc, attempt, rng)
        return None

    for spec in specs:
        pages_meta = ensure_parsed_pages(spec, cache_dir)
        candidates: list[tuple[int, str]] = []
        for pm in pages_meta:
            text = Path(pm.file_path).read_text(encoding="utf-8")
            if _is_substantive_page(text, pm.page_number):
                candidates.append((pm.page_number, text))

        if len(candidates) > samples_per_book:
            # Spread samples evenly across the textbook instead of clustering
            step = len(candidates) / samples_per_book
            selected = [candidates[int(i * step)] for i in range(samples_per_book)]
        else:
            selected = candidates

        tasks = [
            _gen_for_page(spec, p_num, p_text, idx)
            for idx, (p_num, p_text) in enumerate(selected, start=1)
        ]
        results = await asyncio.gather(*tasks)
        valid = [r for r in results if r is not None]
        dataset.extend(valid)
        logger.info("Generated %d/%d questions for %s", len(valid), len(selected), spec.doc_id)

    output_file.parent.mkdir(parents=True, exist_ok=True)
    with open(output_file, "w", encoding="utf-8") as f:
        json.dump(dataset, f, ensure_ascii=False, indent=2)

    return dataset
