from datetime import UTC, datetime
import logging
import uuid
from typing import Any

from google import genai
from google.genai import types
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.config import settings
from app.modules.analytics.service import (
    ACTION_QUIZ_GENERATE,
    extract_gemini_usage,
    token_usage_service,
)
from app.modules.documents.models import Document
from app.modules.documents.storage import DocumentStorage, document_storage
from app.modules.quizzes.domain.entities import QuizAnalysisResult
from app.modules.quizzes.domain.interleaving_practice_mixer import (
    InterleavingPracticeMixer,
)
from app.modules.quizzes.domain.knowledge_gap_analyzer import (
    KnowledgeGapAnalyzer,
)
from app.modules.quizzes.exceptions import (
    DocumentNotFoundError,
    DocumentNotReadyError,
    GeminiGenerationError,
    InvalidPageRangeError,
    QuizAttemptNotFoundError,
    QuizNotFoundError,
)
from app.modules.quizzes.models import Quiz, QuizAttempt, QuizAttemptAnswer, QuizQuestion
from app.modules.quizzes.prompt import (
    QUIZ_GENERATOR_SYSTEM_PROMPT,
    build_quiz_generation_prompt,
)
from app.modules.quizzes.schemas import (
    BloomBreakdownSchema,
    DocumentReviewTargetSchema,
    GeneratedQuizPayload,
    QuizAnalysisSchema,
    QuizAttemptAnalysisResponse,
    QuizAttemptCreateRequest,
    QuizAttemptCreateResponse,
    QuizCreateRequest,
    QuizGenerateRequest,
    TopicGapItemSchema,
)

logger = logging.getLogger(__name__)


class QuizService:
    """Orchestrates quiz generation and interleaved quiz mixing with DB persistence."""

    def __init__(
        self,
        db: Any = None,
        client: genai.Client | None = None,
        storage: DocumentStorage | None = None,
        **kwargs: Any,
    ) -> None:
        if isinstance(db, genai.Client):
            self.db = kwargs.get("db")
            self._client = db
            self.storage = (
                client
                if isinstance(client, DocumentStorage)
                else (storage or kwargs.get("storage") or document_storage)
            )
        else:
            self.db = db if db is not None else kwargs.get("db")
            self._client = client
            self.storage = storage or kwargs.get("storage") or document_storage

    @property
    def client(self) -> genai.Client:
        if self._client is None:
            self._client = genai.Client(api_key=settings.GEMINI_API_KEY)
        return self._client

    async def generate_quiz(
        self,
        db: AsyncSession,
        user_id: uuid.UUID,
        request: QuizGenerateRequest,
    ) -> Quiz:
        """Generates a structured quiz from document pages and saves it atomically."""
        # 1. Verify document existence and ownership (IDOR defense)
        stmt = select(Document).where(Document.id == request.document_id)
        result = await db.execute(stmt)
        document = result.scalar_one_or_none()

        if not document or document.user_id != user_id:
            raise DocumentNotFoundError(request.document_id)

        # 2. Check document status
        if document.status not in ("ready", "completed"):
            raise DocumentNotReadyError(
                request.document_id,
                reason=f"Tài liệu đang ở trạng thái '{document.status}', chưa sẵn sàng tạo quiz.",
            )

        # 3. Validate page range
        page_start = request.page_start or 1
        page_end = request.page_end or document.total_pages

        if (
            page_start < 1
            or page_end < page_start
            or page_end > document.total_pages
            or page_start > document.total_pages
        ):
            raise InvalidPageRangeError(
                f"Khoảng trang [{page_start}, {page_end}] không hợp lệ cho tài liệu có {document.total_pages} trang."
            )

        # 4. Extract context from markdown page files with explicit page delimiters
        doc_dir = self.storage.get_document_dir(str(document.id))
        pages_dir = doc_dir / "pages"

        page_blocks: list[str] = []
        for p in range(page_start, page_end + 1):
            page_file = pages_dir / f"page_{p}.md"
            content = ""
            if page_file.is_file():
                try:
                    content = page_file.read_text(encoding="utf-8").strip()
                except Exception as read_err:
                    logger.warning("Error reading %s: %s", page_file, read_err)

            if not content:
                # Fallback to storage get_document_content if available
                doc_content = self.storage.get_document_content(
                    str(document.id), page_number=p
                )
                if doc_content and doc_content.content:
                    content = doc_content.content.strip()

            if content:
                page_blocks.append(
                    f"=== BẮT ĐẦU TRANG {p} ===\n{content}\n=== KẾT THÚC TRANG {p} ==="
                )

        if not page_blocks:
            raise DocumentNotReadyError(
                request.document_id,
                reason="Không tìm thấy nội dung văn bản của các trang được chọn.",
            )

        context_text = "\n\n".join(page_blocks)

        await token_usage_service.enforce_daily_quota(db, user_id)

        # 5. Build prompt & call Gemini structured output with model fallback on 503
        user_prompt = build_quiz_generation_prompt(
            document_title=document.title,
            context_text=context_text,
            num_questions=request.num_questions,
            topic_tag=request.topic_tag,
        )

        candidate_models = [
            settings.GEMINI_MODEL,
            "gemini-3.1-flash-lite",
            "gemini-3-flash-preview",
        ]
        # Deduplicate while preserving order
        unique_models = list(dict.fromkeys([m for m in candidate_models if m]))

        response = None
        last_error = None

        for model_name in unique_models:
            try:
                logger.info("Generating quiz with Gemini model: %s", model_name)
                response = await self.client.aio.models.generate_content(
                    model=model_name,
                    contents=user_prompt,
                    config=types.GenerateContentConfig(
                        system_instruction=QUIZ_GENERATOR_SYSTEM_PROMPT,
                        response_mime_type="application/json",
                        response_schema=GeneratedQuizPayload,
                        temperature=0.3,
                    ),
                )
                if response:
                    break
            except Exception as exc:
                last_error = exc
                err_str = str(exc)
                if "503" in err_str or "UNAVAILABLE" in err_str:
                    logger.warning(
                        "Model '%s' returned 503 UNAVAILABLE. Falling back to next candidate model...",
                        model_name,
                    )
                    continue
                logger.error(
                    "Gemini API call failed with model '%s': %s", model_name, exc
                )
                raise GeminiGenerationError(str(exc)) from exc

        if not response:
            logger.error("All Gemini model candidates failed: %s", last_error)
            raise GeminiGenerationError(str(last_error)) from last_error

        parsed_payload = getattr(response, "parsed", None)
        if not isinstance(parsed_payload, GeneratedQuizPayload):
            raw_text = getattr(response, "text", None) or ""
            try:
                parsed_payload = GeneratedQuizPayload.model_validate_json(raw_text)
            except Exception as parse_exc:
                logger.error(
                    "Failed to parse Gemini response as GeneratedQuizPayload: %s. Raw: %s",
                    parse_exc,
                    raw_text,
                )
                raise GeminiGenerationError(
                    "Phản hồi từ Gemini không đúng định dạng JSON Schema yêu cầu."
                ) from parse_exc

        if not parsed_payload.questions:
            raise GeminiGenerationError("Mô hình AI không sinh được câu hỏi nào.")

        usage = extract_gemini_usage(
            response,
            fallback_input_text=user_prompt,
            fallback_output_text=getattr(response, "text", None) or "",
        )
        await token_usage_service.record_usage(
            db,
            user_id,
            ACTION_QUIZ_GENERATE,
            usage.input_tokens,
            usage.output_tokens,
            usage.total_tokens,
        )

        # 6. Atomic DB Persistence
        quiz_title = request.title or parsed_payload.title or f"Quiz: {document.title}"
        quiz = Quiz(
            id=uuid.uuid4(),
            user_id=user_id,
            document_id=document.id,
            subject_id=document.subject_id,
            title=quiz_title,
            is_interleaved=False,
            total_questions=len(parsed_payload.questions),
            time_limit_minutes=15,
        )
        db.add(quiz)
        await db.flush()

        for q in parsed_payload.questions:
            bloom_val = (
                q.bloom_level.value
                if hasattr(q.bloom_level, "value")
                else str(q.bloom_level)
            )
            options_json = [
                opt.model_dump() if hasattr(opt, "model_dump") else dict(opt)
                for opt in q.options
            ]
            question_db = QuizQuestion(
                id=uuid.uuid4(),
                quiz_id=quiz.id,
                question_text=q.question_text,
                bloom_level=bloom_val,
                options=options_json,
                correct_option=q.correct_option,
                explanation=q.explanation,
                target_page=q.target_page,
                topic_tag=q.topic_tag,
                source_document_id=document.id,
                source_document_title=document.title,
            )
            db.add(question_db)

        await db.commit()

        # 7. Reload quiz with questions relationship eagerly loaded
        query_stmt = (
            select(Quiz).options(selectinload(Quiz.questions)).where(Quiz.id == quiz.id)
        )
        saved_result = await db.execute(query_stmt)
        return saved_result.scalar_one()

    async def create_interleaved_quiz(
        self,
        user_id: uuid.UUID,
        payload: QuizCreateRequest,
        db: AsyncSession | None = None,
    ) -> Quiz:
        session = db or self.db
        if session is None:
            raise ValueError("AsyncSession must be provided.")

        # 1. Fetch historical review questions from other documents for this user
        stmt = (
            select(QuizQuestion)
            .join(Quiz, QuizQuestion.quiz_id == Quiz.id)
            .where(
                Quiz.user_id == user_id,
                Quiz.document_id != payload.document_id,
            )
        )
        if payload.subject_id is not None:
            stmt = stmt.where(Quiz.subject_id == payload.subject_id)

        result = await session.execute(stmt)
        review_db_questions = result.scalars().all()

        # Format review questions for the mixer
        review_pool: list[dict[str, Any]] = [
            {
                "question_text": q.question_text,
                "bloom_level": q.bloom_level,
                "options": q.options,
                "correct_option": q.correct_option,
                "explanation": q.explanation,
                "target_page": q.target_page,
                "topic_tag": q.topic_tag,
            }
            for q in review_db_questions
        ]

        # Format new questions for the mixer
        new_pool: list[dict[str, Any]] = [
            q.model_dump() for q in payload.new_questions
        ]

        # 2. Run Interleaving Practice Mixer domain algorithm (FR-20)
        mixed_result = InterleavingPracticeMixer.mix(
            new_questions=new_pool,
            review_questions=review_pool,
            total_questions=payload.total_questions,
            seed=payload.seed,
        )

        # 3. Create Quiz entity
        quiz = Quiz(
            user_id=user_id,
            document_id=payload.document_id,
            subject_id=payload.subject_id,
            title=payload.title,
            is_interleaved=mixed_result.is_interleaved,
            total_questions=mixed_result.total_count,
            time_limit_minutes=payload.time_limit_minutes,
        )
        session.add(quiz)
        await session.flush()

        # 4. Create QuizQuestion entities from mixed questions
        for item in mixed_result.questions:
            q_data = item.question
            question_entity = QuizQuestion(
                quiz_id=quiz.id,
                question_text=q_data["question_text"],
                bloom_level=q_data["bloom_level"],
                options=q_data["options"],
                correct_option=q_data["correct_option"],
                explanation=q_data.get("explanation"),
                target_page=q_data.get("target_page"),
                topic_tag=q_data.get("topic_tag"),
            )
            session.add(question_entity)

        await session.commit()

        # Refresh quiz with its questions loaded
        stmt_reload = (
            select(Quiz)
            .options(selectinload(Quiz.questions))
            .where(Quiz.id == quiz.id)
        )
        reloaded = await session.execute(stmt_reload)
        return reloaded.scalar_one()

    async def list_user_quizzes(
        self,
        db: AsyncSession,
        user_id: uuid.UUID,
        subject_id: uuid.UUID | None = None,
    ) -> list[Quiz]:
        """Lists standalone quizzes belonging to the authorized user, newest first."""
        stmt = (
            select(Quiz)
            .options(selectinload(Quiz.questions))
            .where(Quiz.user_id == user_id, Quiz.roadmap_id.is_(None))
        )
        if subject_id is not None:
            stmt = stmt.where(Quiz.subject_id == subject_id)
        stmt = stmt.order_by(Quiz.created_at.desc())
        result = await db.execute(stmt)
        return list(result.scalars().all())

    async def get_quiz(
        self,
        user_id: uuid.UUID,
        quiz_id: uuid.UUID,
        db: AsyncSession | None = None,
    ) -> Quiz:
        session = db or self.db
        if session is None:
            raise ValueError("AsyncSession must be provided.")
        return await self.get_quiz_by_id(
            db=session,
            quiz_id=quiz_id,
            user_id=user_id,
        )
    async def get_quiz_by_id(
        self,
        db: AsyncSession,
        quiz_id: uuid.UUID,
        user_id: uuid.UUID,
    ) -> Quiz:
        """Retrieves a quiz, its questions, and document for the authorized user."""
        stmt = (
            select(Quiz)
            .options(
                selectinload(Quiz.questions),
                selectinload(Quiz.document),
            )
            .where(Quiz.id == quiz_id, Quiz.user_id == user_id)
        )
        result = await db.execute(stmt)
        quiz = result.scalar_one_or_none()
        if not quiz:
            raise QuizNotFoundError(quiz_id)
        return quiz

    async def delete_quiz(
        self,
        db: AsyncSession,
        quiz_id: uuid.UUID,
        user_id: uuid.UUID,
    ) -> None:
        """Deletes a quiz owned by the authorized user."""
        stmt = select(Quiz).where(Quiz.id == quiz_id, Quiz.user_id == user_id)
        result = await db.execute(stmt)
        quiz = result.scalar_one_or_none()
        if not quiz:
            raise QuizNotFoundError(quiz_id)
        await db.delete(quiz)
        await db.commit()

    @staticmethod
    def _map_analysis_result(analysis: QuizAnalysisResult) -> QuizAnalysisSchema:
        return QuizAnalysisSchema(
            score=analysis.score,
            total_questions=analysis.total_questions,
            total_correct=analysis.total_correct,
            total_incorrect=analysis.total_incorrect,
            weak_topics=[
                TopicGapItemSchema(
                    topic_tag=t.topic_tag,
                    is_gap=t.is_gap,
                    severity=t.severity.value if t.severity else None,
                    total_questions=t.total_questions,
                    correct_questions=t.correct_questions,
                    incorrect_questions=t.incorrect_questions,
                    bloom_matrix=BloomBreakdownSchema(
                        remember_correct=t.bloom_matrix.remember_correct,
                        remember_total=t.bloom_matrix.remember_total,
                        understand_correct=t.bloom_matrix.understand_correct,
                        understand_total=t.bloom_matrix.understand_total,
                        apply_correct=t.bloom_matrix.apply_correct,
                        apply_total=t.bloom_matrix.apply_total,
                    ),
                    incorrect_question_ids=t.incorrect_question_ids,
                )
                for t in analysis.weak_topics
            ],
            mastered_topics=[
                TopicGapItemSchema(
                    topic_tag=t.topic_tag,
                    is_gap=t.is_gap,
                    severity=None,
                    total_questions=t.total_questions,
                    correct_questions=t.correct_questions,
                    incorrect_questions=0,
                    bloom_matrix=BloomBreakdownSchema(
                        remember_correct=t.bloom_matrix.remember_correct,
                        remember_total=t.bloom_matrix.remember_total,
                        understand_correct=t.bloom_matrix.understand_correct,
                        understand_total=t.bloom_matrix.understand_total,
                        apply_correct=t.bloom_matrix.apply_correct,
                        apply_total=t.bloom_matrix.apply_total,
                    ),
                    incorrect_question_ids=[],
                )
                for t in analysis.mastered_topics
            ],
            review_recommendations=[
                DocumentReviewTargetSchema(
                    document_id=r.document_id,
                    document_title=r.document_title,
                    pages=r.pages,
                    topics=r.topics,
                )
                for r in analysis.review_recommendations
            ],
            bloom_summary=BloomBreakdownSchema(
                remember_correct=analysis.bloom_summary.remember_correct,
                remember_total=analysis.bloom_summary.remember_total,
                understand_correct=analysis.bloom_summary.understand_correct,
                understand_total=analysis.bloom_summary.understand_total,
                apply_correct=analysis.bloom_summary.apply_correct,
                apply_total=analysis.bloom_summary.apply_total,
            ),
        )

    async def record_quiz_attempt(
        self,
        db: AsyncSession,
        quiz_id: uuid.UUID,
        user_id: uuid.UUID,
        request: QuizAttemptCreateRequest,
    ) -> QuizAttemptCreateResponse:
        """Persists a completed QuizAttempt and calculates knowledge gaps and review pages (FR-21)."""
        quiz = await self.get_quiz_by_id(db=db, quiz_id=quiz_id, user_id=user_id)
        answers_map = {
            a.question_id: a.selected_option.strip().upper()
            for a in request.answers
        }

        total_q = len(quiz.questions)
        total_correct = 0
        now_utc = datetime.now(UTC)

        attempt = QuizAttempt(
            id=uuid.uuid4(),
            quiz_id=quiz.id,
            user_id=user_id,
            score=0.0,
            total_correct=0,
            total_incorrect=0,
            completed_at=now_utc,
        )
        db.add(attempt)
        await db.flush()

        questions_for_analysis: list[dict[str, Any]] = []
        for q in quiz.questions:
            selected = answers_map.get(q.id, "-")
            is_correct = selected == q.correct_option.strip().upper()
            if is_correct:
                total_correct += 1
            ans_row = QuizAttemptAnswer(
                id=uuid.uuid4(),
                attempt_id=attempt.id,
                question_id=q.id,
                selected_option=selected[:20] if selected else "-",
                is_correct=is_correct,
            )
            db.add(ans_row)

            questions_for_analysis.append(
                {
                    "question_id": str(q.id),
                    "is_correct": is_correct,
                    "bloom_level": q.bloom_level,
                    "topic_tag": q.topic_tag,
                    "target_page": q.target_page,
                    "source_document_id": str(q.source_document_id)
                    if q.source_document_id
                    else (str(quiz.document_id) if quiz.document_id else None),
                    "source_document_title": q.source_document_title
                    or (quiz.document.title if quiz.document else "Tài liệu học tập"),
                }
            )

        total_incorrect = max(0, total_q - total_correct)
        score = round((total_correct / total_q) * 100.0, 2) if total_q > 0 else 0.0
        attempt.score = score
        attempt.total_correct = total_correct
        attempt.total_incorrect = total_incorrect

        await db.commit()

        analysis_domain = KnowledgeGapAnalyzer.analyze(
            questions_with_results=questions_for_analysis,
            default_document_id=str(quiz.document_id) if quiz.document_id else None,
            default_document_title=quiz.document.title if quiz.document else "Tài liệu học tập",
        )
        analysis_schema = self._map_analysis_result(analysis_domain)

        return QuizAttemptCreateResponse(
            attempt_id=attempt.id,
            quiz_id=quiz.id,
            score=score,
            total_correct=total_correct,
            total_incorrect=total_incorrect,
            completed_at=now_utc,
            analysis=analysis_schema,
        )

    async def get_quiz_attempt_analysis(
        self,
        db: AsyncSession,
        attempt_id: uuid.UUID,
        user_id: uuid.UUID,
    ) -> QuizAttemptAnalysisResponse:
        """Retrieves and recomputes the analysis of a specific attempt for the authorized user (FR-21)."""
        stmt = (
            select(QuizAttempt)
            .options(
                selectinload(QuizAttempt.answers).selectinload(QuizAttemptAnswer.question),
                selectinload(QuizAttempt.quiz).selectinload(Quiz.document),
            )
            .where(QuizAttempt.id == attempt_id, QuizAttempt.user_id == user_id)
        )
        result = await db.execute(stmt)
        attempt = result.scalar_one_or_none()
        if not attempt:
            raise QuizAttemptNotFoundError(attempt_id)

        quiz = attempt.quiz
        questions_for_analysis: list[dict[str, Any]] = []

        for ans in attempt.answers:
            q = ans.question
            if not q:
                continue
            questions_for_analysis.append(
                {
                    "question_id": str(q.id),
                    "is_correct": ans.is_correct,
                    "bloom_level": q.bloom_level,
                    "topic_tag": q.topic_tag,
                    "target_page": q.target_page,
                    "source_document_id": str(q.source_document_id)
                    if q.source_document_id
                    else (str(quiz.document_id) if quiz and quiz.document_id else None),
                    "source_document_title": q.source_document_title
                    or (quiz.document.title if quiz and quiz.document else "Tài liệu học tập"),
                }
            )

        analysis_domain = KnowledgeGapAnalyzer.analyze(
            questions_with_results=questions_for_analysis,
            default_document_id=str(quiz.document_id) if quiz and quiz.document_id else None,
            default_document_title=quiz.document.title if quiz and quiz.document else "Tài liệu học tập",
        )
        analysis_schema = self._map_analysis_result(analysis_domain)

        return QuizAttemptAnalysisResponse(
            attempt_id=attempt.id,
            quiz_id=attempt.quiz_id,
            score=attempt.score,
            total_correct=attempt.total_correct,
            total_incorrect=attempt.total_incorrect,
            completed_at=attempt.completed_at,
            analysis=analysis_schema,
        )



quiz_service = QuizService()
