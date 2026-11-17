import asyncio
import json
import logging
from collections.abc import AsyncIterator
from typing import Any

from app.core.guardrails import (
    JAILBREAK_REFUSAL_MESSAGE,
    REVERSE_JAILBREAK_REFUSAL_MESSAGE,
    GuardrailResult,
    InputInspectionResult,
    OutputLeakScanner,
    SemanticClassifier,
    inspect_input,
)
from app.modules.chat.llm_client import ChatLLMClient, ChatTurn, gemini_chat_client
from app.modules.chat.models import ChatMessage, ChatSession
from app.modules.chat.prompt_composer import (
    compose_system_prompt,
    has_stuck_signal,
    resolve_socratic_tier,
)
from app.modules.chat.repository import (
    SENDER_ASSISTANT,
    SENDER_USER,
    ChatRepository,
    chat_repository,
)
from app.modules.chat.reverse_tutoring import (
    compose_reverse_tutoring_prompt,
    determine_reverse_state,
    parse_rubric_metadata,
)
from app.modules.chat.schemas import (
    ChatMode,
    ChatRequest,
    RetrievedChunkDTO,
    SSEStreamEvent,
)
from app.modules.chat.socratic_tiers import (
    FLASHCARD_MARKER_PREFIX,
    FLASHCARD_MARKER_SUFFIX,
    SOLVED_MARKER,
)
from app.modules.documents.vector_service import (
    DocumentVectorService,
    document_vector_service,
)

logger = logging.getLogger(__name__)


class ChatRAGService:
    """Manages LlamaIndex and Qdrant retrieval pipeline for RAG chat and tutors."""

    def __init__(self, vector_service: DocumentVectorService | None = None) -> None:
        self.vector_service = vector_service or document_vector_service

    async def retrieve_relevant_chunks(
        self,
        document_id: str,
        query: str,
        page_number: int | None = None,
        similarity_top_k: int = 5,
        score_threshold: float = 0.5,
    ) -> list[RetrievedChunkDTO]:
        """Thực thi truy vấn tìm kiếm chunks liên quan từ Qdrant qua LlamaIndex."""
        retriever = self.vector_service.get_retriever(
            document_id=document_id,
            page_number=page_number,
            similarity_top_k=similarity_top_k,
        )

        try:
            nodes_with_score = await retriever.aretrieve(query)
        except (ValueError, NotImplementedError) as exc:
            # Fallback to running synchronous retrieval in worker thread if async client is not configured
            if "Async client is not initialized" in str(exc):
                nodes_with_score = await asyncio.to_thread(retriever.retrieve, query)
            else:
                raise

        results: list[RetrievedChunkDTO] = []
        for item in nodes_with_score:
            score = float(item.score if item.score is not None else 0.0)
            if score < score_threshold:
                continue

            meta = item.node.metadata or {}
            page_num = int(meta.get("page_number", 1))
            chunk_idx = int(meta.get("chunk_index", 0))
            has_formula = bool(meta.get("has_formula", False))
            has_image = bool(meta.get("has_image", False))

            results.append(
                RetrievedChunkDTO(
                    chunk_id=item.node.node_id,
                    page_number=page_num,
                    chunk_index=chunk_idx,
                    score=round(score, 4),
                    content=item.node.get_content(),
                    has_formula=has_formula,
                    has_image=has_image,
                    citation_tag=f"[[Trang {page_num}]]",
                )
            )

        return results


chat_rag_service = ChatRAGService()


# ============================================================================
# Socratic Chat orchestration: Guardrail -> RAG Query -> Prompt Composer -> Gemini
# ============================================================================

HISTORY_LIMIT = 10
SHORT_QUERY_CHARS = 40
MAX_RETRIEVAL_QUERY_CHARS = 1000


class MarkerStreamFilter:
    """Lọc một marker ẩn khỏi luồng token, kể cả khi marker bị cắt ngang giữa 2 chunk.

    Giữ lại (holdback) phần đuôi của buffer có thể là tiền tố của marker cho tới khi chắc chắn.
    """

    def __init__(self, marker: str) -> None:
        self.marker = marker
        self.found = False
        self._buffer = ""

    def feed(self, chunk: str) -> str:
        self._buffer += chunk
        if self.marker in self._buffer:
            self.found = True
            self._buffer = self._buffer.replace(self.marker, "")

        holdback = 0
        for size in range(min(len(self.marker) - 1, len(self._buffer)), 0, -1):
            if self.marker.startswith(self._buffer[-size:]):
                holdback = size
                break

        emit_upto = len(self._buffer) - holdback
        emitted, self._buffer = self._buffer[:emit_upto], self._buffer[emit_upto:]
        return emitted

    def flush(self) -> str:
        remaining, self._buffer = self._buffer, ""
        return remaining


class FlashcardStreamFilter:
    """Lọc marker gợi ý Flashcard khỏi luồng token và trích xuất payload JSON."""

    def __init__(
        self,
        prefix: str = FLASHCARD_MARKER_PREFIX,
        suffix: str = FLASHCARD_MARKER_SUFFIX,
    ) -> None:
        self.prefix = prefix
        self.suffix = suffix
        self.found = False
        self.suggestion: dict[str, Any] | None = None
        self._buffer = ""
        self._capturing = False

    def feed(self, chunk: str) -> str:
        self._buffer += chunk
        emitted = ""

        while True:
            if not self._capturing:
                if self.prefix in self._buffer:
                    idx = self._buffer.index(self.prefix)
                    emitted += self._buffer[:idx]
                    self._buffer = self._buffer[idx + len(self.prefix) :]
                    self._capturing = True
                else:
                    holdback = 0
                    for size in range(
                        min(len(self.prefix) - 1, len(self._buffer)), 0, -1
                    ):
                        if self.prefix.startswith(self._buffer[-size:]):
                            holdback = size
                            break
                    emit_upto = len(self._buffer) - holdback
                    emitted += self._buffer[:emit_upto]
                    self._buffer = self._buffer[emit_upto:]
                    break
            else:
                if self.suffix in self._buffer:
                    idx = self._buffer.index(self.suffix)
                    json_str = self._buffer[:idx]
                    self._buffer = self._buffer[idx + len(self.suffix) :]
                    self._capturing = False
                    self.found = True
                    try:
                        self.suggestion = json.loads(json_str.strip())
                    except Exception as err:
                        logger.warning(
                            "Failed to parse flashcard suggestion: %s. Raw: %s",
                            err,
                            json_str,
                        )
                else:
                    break

        return emitted

    def flush(self) -> str:
        if self._capturing:
            content = self._buffer
            self._buffer = ""
            try:
                self.suggestion = json.loads(content.strip())
                self.found = True
                return ""
            except Exception:
                return self.prefix + content
        remaining = self._buffer
        self._buffer = ""
        return remaining


def _sse(event: str, data: dict[str, Any]) -> str:
    return SSEStreamEvent(event=event, data=data).encode()


def _estimate_tokens(text: str) -> int:
    return max(1, len(text) // 4) if text else 0


class SocraticChatService:
    """Điều phối luồng chat Socratic 3 tầng và stream kết quả dưới dạng SSE."""

    def __init__(
        self,
        rag_service: ChatRAGService,
        llm_client: ChatLLMClient,
        repository: ChatRepository,
        score_threshold: float = 0.5,
        similarity_top_k: int = 5,
        semantic_classifier: SemanticClassifier | None = None,
    ) -> None:
        self.rag_service = rag_service
        self.llm_client = llm_client
        self.repository = repository
        self.score_threshold = score_threshold
        self.similarity_top_k = similarity_top_k
        self.semantic_classifier = semantic_classifier

    # ---------------------------------------------------------------- decisions

    @staticmethod
    def previous_tier(history: list[ChatMessage]) -> int:
        for message in reversed(history):
            if message.sender == SENDER_ASSISTANT:
                return int(message.socratic_tier or 0)
        return 0

    @staticmethod
    def decide_tier(
        request: ChatRequest, guard: GuardrailResult, prev_tier: int
    ) -> tuple[int, bool]:
        """Trả về (tier, is_new_question) cho lượt Socratic hiện tại."""
        if guard.is_jailbreak and request.requested_tier is None:
            # Fail-closed: nỗ lực injection không được phép "leo tầng" để moi đáp án.
            return max(prev_tier, 1), False

        is_new_question = request.new_question or (
            prev_tier > 0
            and (guard.is_homework or guard.is_exam_structure)
            and not has_stuck_signal(request.content)
        )
        tier = resolve_socratic_tier(
            user_query=request.content,
            prev_tier=prev_tier,
            is_new_question=is_new_question,
            requested_tier=request.requested_tier,
        )
        return tier, is_new_question

    @staticmethod
    def build_retrieval_query(
        query: str, history: list[ChatMessage], include_previous: bool
    ) -> str:
        """Follow-up kiểu "mình chưa hiểu" không mang ngữ nghĩa bài toán -> ghép đề bài trước đó
        vào truy vấn để retrieval vẫn trúng đúng định lý/công thức."""
        if not include_previous and len(query) >= SHORT_QUERY_CHARS:
            return query[:MAX_RETRIEVAL_QUERY_CHARS]

        previous_user = [m.content for m in history if m.sender == SENDER_USER][-2:]
        combined = "\n".join([query, *reversed(previous_user)])
        return combined[:MAX_RETRIEVAL_QUERY_CHARS]

    @staticmethod
    def to_chat_turns(history: list[ChatMessage]) -> list[ChatTurn]:
        return [
            ChatTurn(
                role="user" if m.sender == SENDER_USER else "model", text=m.content
            )
            for m in history
        ]

    async def _retrieve(
        self, document_id: str, query: str, page_number: int | None
    ) -> list[RetrievedChunkDTO]:
        try:
            return await self.rag_service.retrieve_relevant_chunks(
                document_id=document_id,
                query=query,
                page_number=page_number,
                similarity_top_k=self.similarity_top_k,
                score_threshold=self.score_threshold,
            )
        except Exception:
            # Degrade gracefully: vẫn trả lời theo kiến thức chung, không bịa số trang.
            logger.exception("RAG retrieval failed for document_id=%s", document_id)
            return []

    # ------------------------------------------------------------------- stream

    async def _stream_reverse_tutoring(
        self,
        session: ChatSession,
        request: ChatRequest,
        guard: GuardrailResult,
        history: list[ChatMessage],
        prev_tier: int,
        guardrail_meta: dict[str, Any],
        inspection: InputInspectionResult | None = None,
    ) -> AsyncIterator[str]:
        phase, turn_count, target_concept = determine_reverse_state(request, history)

        is_flagged = bool(inspection.blocked) if inspection else guard.is_jailbreak
        await self.repository.add_message(
            session_id=session.id,
            sender=SENDER_USER,
            content=request.content,
            socratic_tier=0,
            token_count=_estimate_tokens(request.content),
            mode="reverse_tutoring",
            mode_metadata={
                "reverse_phase": phase,
                "turn_count": turn_count,
                "target_concept": target_concept,
            },
            is_prompt_injection_flagged=is_flagged,
        )

        # Fail-closed: block prompt injection before calling main LLM
        if is_flagged:
            refusal = (
                inspection.refusal_message
                if inspection and inspection.refusal_message
                else REVERSE_JAILBREAK_REFUSAL_MESSAGE
            )
            yield _sse(
                "meta",
                {
                    "session_id": str(session.id),
                    "mode": "reverse_tutoring",
                    "reverse_phase": phase,
                    "turn_count": turn_count,
                    "target_concept": target_concept,
                    "previous_tier": prev_tier,
                    "socratic_tier": 0,
                    "refused": True,
                    **guardrail_meta,
                },
            )
            yield _sse("token", {"text": refusal})
            saved = await self.repository.add_message(
                session_id=session.id,
                sender=SENDER_ASSISTANT,
                content=refusal,
                socratic_tier=0,
                token_count=0,
                mode="reverse_tutoring",
                mode_metadata={
                    "reverse_phase": phase,
                    "turn_count": turn_count,
                    "target_concept": target_concept,
                    "refused": True,
                },
                is_prompt_injection_flagged=True,
            )
            yield _sse(
                "done",
                {
                    "message_id": str(saved.id),
                    "mode": "reverse_tutoring",
                    "reverse_phase": phase,
                    "turn_count": turn_count,
                    "target_concept": target_concept,
                    "citations": [],
                    "refused": True,
                },
            )
            return

        # Retrieval query
        if phase == "suggest":
            retrieval_query = (
                request.content
                if len(request.content) > 10
                else "các khái niệm định lý trọng tâm"
            )
        elif target_concept:
            retrieval_query = f"{target_concept}\n{request.content}"[
                :MAX_RETRIEVAL_QUERY_CHARS
            ]
        else:
            retrieval_query = request.content[:MAX_RETRIEVAL_QUERY_CHARS]

        chunks = await self._retrieve(
            str(session.document_id), retrieval_query, request.page_number
        )

        system_prompt = compose_reverse_tutoring_prompt(
            phase=phase,
            target_concept=target_concept,
            chunks=chunks,
            jailbreak_detected=guard.is_jailbreak,
        )

        yield _sse(
            "meta",
            {
                "session_id": str(session.id),
                "mode": "reverse_tutoring",
                "reverse_phase": phase,
                "turn_count": turn_count,
                "target_concept": target_concept,
                "previous_tier": prev_tier,
                "socratic_tier": 0,
                **guardrail_meta,
            },
        )
        yield _sse(
            "citations",
            {
                "chunks": [
                    {
                        "chunk_id": c.chunk_id,
                        "page_number": c.page_number,
                        "score": c.score,
                        "citation_tag": c.citation_tag,
                        "content": c.content,
                        "has_formula": c.has_formula,
                        "has_image": c.has_image,
                    }
                    for c in chunks
                ]
            },
        )

        parts: list[str] = []
        flashcard_filter = FlashcardStreamFilter()
        output_scanner = OutputLeakScanner(system_prompt)
        leaked_output = False
        try:
            async for piece in self.llm_client.stream(
                system_prompt=system_prompt,
                history=self.to_chat_turns(history),
                user_message=request.content,
            ):
                emitted = flashcard_filter.feed(piece)
                if emitted:
                    safe_chunk, leaked_now = output_scanner.feed(emitted)
                    if leaked_now:
                        leaked_output = True
                        break
                    if safe_chunk:
                        parts.append(safe_chunk)
                        yield _sse("token", {"text": safe_chunk})
            if not leaked_output:
                tail = flashcard_filter.flush()
                if tail:
                    safe_tail, leaked_now = output_scanner.feed(tail)
                    if leaked_now:
                        leaked_output = True
                    elif safe_tail:
                        parts.append(safe_tail)
                        yield _sse("token", {"text": safe_tail})
            if not leaked_output:
                _, leaked_flush = output_scanner.flush()
                leaked_output = leaked_flush
        except Exception:
            logger.exception("LLM streaming failed for session_id=%s", session.id)
            yield _sse(
                "error",
                {
                    "message": "AI Đảo vai đang tạm thời gián đoạn kết nối. "
                    "Bạn vui lòng gửi lại tin nhắn sau ít giây nhé!"
                },
            )
            return

        if leaked_output:
            logger.warning(
                "OutputLeakScanner redacted reverse_tutoring stream for session_id=%s reason=%s",
                session.id,
                output_scanner.matched_reason,
            )
            refusal = REVERSE_JAILBREAK_REFUSAL_MESSAGE
            yield _sse(
                "redacted",
                {"message": refusal, "reason": output_scanner.matched_reason},
            )
            saved = await self.repository.add_message(
                session_id=session.id,
                sender=SENDER_ASSISTANT,
                content=refusal,
                socratic_tier=0,
                token_count=0,
                mode="reverse_tutoring",
                mode_metadata={
                    "reverse_phase": phase,
                    "turn_count": turn_count,
                    "target_concept": target_concept,
                    "redacted": True,
                },
                is_prompt_injection_flagged=True,
            )
            yield _sse(
                "done",
                {
                    "message_id": str(saved.id),
                    "mode": "reverse_tutoring",
                    "reverse_phase": phase,
                    "turn_count": turn_count,
                    "target_concept": target_concept,
                    "citations": [],
                    "redacted": True,
                },
            )
            return

        answer = "".join(parts).strip()
        cited = [
            {
                "chunk_id": c.chunk_id,
                "page_number": c.page_number,
                "score": c.score,
                "citation_tag": c.citation_tag,
                "content": c.content,
                "has_formula": c.has_formula,
                "has_image": c.has_image,
            }
            for c in chunks
            if c.citation_tag in answer or f"Trang {c.page_number}" in answer
        ]

        mode_metadata: dict[str, Any] = {
            "reverse_phase": phase,
            "turn_count": turn_count,
            "target_concept": target_concept,
        }
        if phase == "evaluate":
            rubric = parse_rubric_metadata(answer)
            if rubric:
                mode_metadata["rubric"] = rubric

        if flashcard_filter.suggestion:
            mode_metadata["flashcard_suggestion"] = flashcard_filter.suggestion
            yield _sse("flashcard_suggestion", flashcard_filter.suggestion)

        saved = await self.repository.add_message(
            session_id=session.id,
            sender=SENDER_ASSISTANT,
            content=answer,
            socratic_tier=0,
            citations=cited,
            token_count=_estimate_tokens(answer),
            mode="reverse_tutoring",
            mode_metadata=mode_metadata,
        )
        yield _sse(
            "done",
            {
                "message_id": str(saved.id),
                "mode": "reverse_tutoring",
                "reverse_phase": phase,
                "turn_count": turn_count,
                "target_concept": target_concept,
                "citations": cited,
                "rubric": mode_metadata.get("rubric"),
                "flashcard_suggestion": flashcard_filter.suggestion,
            },
        )

    async def stream_reply(
        self, session: ChatSession, request: ChatRequest
    ) -> AsyncIterator[str]:
        get_quota = getattr(self.repository, "get_session_user_quota", None)
        if callable(get_quota):
            used_today, daily_limit = await get_quota(session.id)
            if daily_limit > 0 and used_today >= daily_limit:
                yield _sse(
                    "error",
                    {
                        "message": (
                            f"Bạn đã sử dụng hết hạn mức {daily_limit:,} token trong ngày hôm nay. "
                            "Vui lòng quay lại vào ngày mai hoặc liên hệ Admin để nâng hạn mức."
                        )
                    },
                )
                return

        persona = (
            "reverse_tutoring"
            if request.mode == "reverse_tutoring"
            else ("socratic" if request.socratic_enabled or request.mode == "socratic" else "normal")
        )
        inspection = await inspect_input(
            request.content,
            persona=persona,
            classifier=self.semantic_classifier,
        )
        guard = inspection.to_guardrail_result()
        history = await self.repository.list_recent_messages(
            session.id, limit=HISTORY_LIMIT
        )
        prev_tier = self.previous_tier(history)

        guardrail_meta = {
            "homework_detected": guard.is_homework or guard.is_exam_structure,
            "jailbreak_detected": guard.is_jailbreak,
            "risk_score": inspection.risk_score,
            "tier_triggered": inspection.tier_triggered,
        }

        # --- Chế độ Reverse Tutoring (FR-11) --------------------------------------
        if request.mode == "reverse_tutoring":
            async for sse_event in self._stream_reverse_tutoring(
                session=session,
                request=request,
                guard=guard,
                history=history,
                prev_tier=prev_tier,
                guardrail_meta=guardrail_meta,
                inspection=inspection,
            ):
                yield sse_event
            return

        saved_user_mode = (
            "socratic"
            if request.socratic_enabled or request.mode == "socratic"
            else "standard"
        )
        await self.repository.add_message(
            session_id=session.id,
            sender=SENDER_USER,
            content=request.content,
            socratic_tier=0,
            token_count=_estimate_tokens(request.content),
            mode=saved_user_mode,
            is_prompt_injection_flagged=inspection.blocked,
        )

        # --- Fail-Closed: chặn tức thì mọi nỗ lực Prompt Injection ----------------
        if inspection.blocked:
            refusal = inspection.refusal_message or JAILBREAK_REFUSAL_MESSAGE
            yield _sse(
                "meta",
                {
                    "session_id": str(session.id),
                    "mode": "refusal",
                    "socratic_tier": 0,
                    "previous_tier": prev_tier,
                    **guardrail_meta,
                },
            )
            yield _sse("token", {"text": refusal})
            saved = await self.repository.add_message(
                session_id=session.id,
                sender=SENDER_ASSISTANT,
                content=refusal,
                socratic_tier=0,
                token_count=0,
                mode="refusal",
                is_prompt_injection_flagged=True,
            )
            yield _sse(
                "done",
                {"message_id": str(saved.id), "socratic_tier": 0, "solved": False},
            )
            return

        # --- Xác định chế độ & tầng ----------------------------------------------
        if request.socratic_enabled or request.mode == "socratic":
            mode: ChatMode = "socratic"
            tier, is_new_question = self.decide_tier(request, guard, prev_tier)
        else:
            mode = "normal"
            tier, is_new_question = 0, False

        retrieval_query = self.build_retrieval_query(
            request.content,
            history,
            include_previous=(mode == "socratic" and not is_new_question),
        )
        chunks = await self._retrieve(
            str(session.document_id), retrieval_query, request.page_number
        )

        system_prompt = compose_system_prompt(
            socratic_tier=tier,
            chunks=chunks,
            jailbreak_detected=guard.is_jailbreak,
        )

        yield _sse(
            "meta",
            {
                "session_id": str(session.id),
                "mode": mode,
                "socratic_tier": tier,
                "previous_tier": prev_tier,
                "is_new_question": is_new_question,
                **guardrail_meta,
            },
        )
        yield _sse(
            "citations",
            {
                "chunks": [
                    {
                        "chunk_id": c.chunk_id,
                        "page_number": c.page_number,
                        "score": c.score,
                        "citation_tag": c.citation_tag,
                        "content": c.content,
                        "has_formula": c.has_formula,
                        "has_image": c.has_image,
                    }
                    for c in chunks
                ]
            },
        )

        # --- Gemini streaming ------------------------------------------------------
        marker_filter = MarkerStreamFilter(SOLVED_MARKER)
        flashcard_filter = FlashcardStreamFilter()
        output_scanner = OutputLeakScanner(system_prompt)
        leaked_output = False
        parts: list[str] = []
        try:
            async for piece in self.llm_client.stream(
                system_prompt=system_prompt,
                history=self.to_chat_turns(history),
                user_message=request.content,
            ):
                after_solved = marker_filter.feed(piece)
                emitted = flashcard_filter.feed(after_solved)
                if emitted:
                    safe_chunk, leaked_now = output_scanner.feed(emitted)
                    if leaked_now:
                        leaked_output = True
                        break
                    if safe_chunk:
                        parts.append(safe_chunk)
                        yield _sse("token", {"text": safe_chunk})
            if not leaked_output:
                tail_solved = marker_filter.flush()
                tail = flashcard_filter.feed(tail_solved) + flashcard_filter.flush()
                if tail:
                    safe_tail, leaked_now = output_scanner.feed(tail)
                    if leaked_now:
                        leaked_output = True
                    elif safe_tail:
                        parts.append(safe_tail)
                        yield _sse("token", {"text": safe_tail})
            if not leaked_output:
                _, leaked_flush = output_scanner.flush()
                leaked_output = leaked_flush
        except Exception:
            logger.exception("LLM streaming failed for session_id=%s", session.id)
            yield _sse(
                "error",
                {
                    "message": "Gia sư AI đang tạm thời gián đoạn kết nối. "
                    "Bạn vui lòng gửi lại câu hỏi sau ít giây nhé!"
                },
            )
            return

        if leaked_output:
            logger.warning(
                "OutputLeakScanner redacted chat stream for session_id=%s reason=%s",
                session.id,
                output_scanner.matched_reason,
            )
            refusal = JAILBREAK_REFUSAL_MESSAGE
            yield _sse(
                "redacted",
                {"message": refusal, "reason": output_scanner.matched_reason},
            )
            saved = await self.repository.add_message(
                session_id=session.id,
                sender=SENDER_ASSISTANT,
                content=refusal,
                socratic_tier=tier,
                token_count=0,
                mode="refusal",
                mode_metadata={"redacted": True},
                is_prompt_injection_flagged=True,
            )
            yield _sse(
                "done",
                {
                    "message_id": str(saved.id),
                    "socratic_tier": tier,
                    "solved": False,
                    "redacted": True,
                },
            )
            return

        answer = "".join(parts).strip()
        solved = mode == "socratic" and marker_filter.found
        next_tier = 0 if solved else tier
        cited = [
            {
                "chunk_id": c.chunk_id,
                "page_number": c.page_number,
                "score": c.score,
                "citation_tag": c.citation_tag,
                "content": c.content,
                "has_formula": c.has_formula,
                "has_image": c.has_image,
            }
            for c in chunks
            if c.citation_tag in answer or f"Trang {c.page_number}" in answer
        ]

        mode_metadata: dict[str, Any] = {}
        if flashcard_filter.suggestion:
            mode_metadata["flashcard_suggestion"] = flashcard_filter.suggestion
            yield _sse("flashcard_suggestion", flashcard_filter.suggestion)

        saved = await self.repository.add_message(
            session_id=session.id,
            sender=SENDER_ASSISTANT,
            content=answer,
            socratic_tier=next_tier,
            citations=cited,
            token_count=_estimate_tokens(answer),
            mode=mode,
            mode_metadata=mode_metadata,
        )
        yield _sse(
            "done",
            {
                "message_id": str(saved.id),
                "socratic_tier": next_tier,
                "solved": solved,
                "citations": cited,
                "flashcard_suggestion": flashcard_filter.suggestion,
            },
        )


socratic_chat_service = SocraticChatService(
    rag_service=chat_rag_service,
    llm_client=gemini_chat_client,
    repository=chat_repository,
)
