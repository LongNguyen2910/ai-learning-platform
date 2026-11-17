# Thiết kế Bộ lọc Bảo vệ Chống Prompt Injection (FR-10, NFR-SEC-05)

> **Trạng thái:** Đã phê duyệt thiết kế (Validated Design)  
> **Ngày cập nhật:** 2026-11-17  
> **Phạm vi:** `chat` (thường, Socratic, SSE streaming) & `study_sessions` (Reverse Tutoring)

---

## 1. Tóm tắt hiểu biết (Understanding Summary)

* **Mục tiêu xây dựng:** Bộ lọc bảo vệ chống Prompt Injection (FR-10, NFR-SEC-05) nhằm phát hiện và chặn các câu lệnh ép AI bẻ khóa quy tắc sư phạm hoặc làm rò rỉ system prompt.
* **Lý do tồn tại:** Bộ heuristic regex hiện tại (`10` mẫu trong `apps/api/app/modules/chat/guardrails.py`) dễ bị lách bằng biến thể ký tự, mã hóa, đa ngôn ngữ hoặc đóng vai gián tiếp; chưa có kiểm tra đầu ra (output leak) và chưa ghi nhận cờ vi phạm vào `token_usage_logs.is_prompt_injection_flagged`.
* **Phạm vi bảo vệ:** Áp dụng cho toàn bộ luồng tương tác trực tiếp gồm `chat` (thường, Socratic, SSE streaming) và `study_sessions` (Reverse Tutoring), ở cả **đầu vào (input)** lẫn **đầu ra (output)**.
* **Cơ chế phát hiện:** Hybrid 2 tầng — Tầng 1 chuẩn hóa + heuristic/regex (`< 5ms`) xử lý ca rõ ràng; Tầng 2 gọi LLM phân loại nhị phân có điều kiện cho các ca vùng xám nghi ngờ.
* **Hành vi xử lý & Fail-Safe:** Chặn cứng (**Fail-Closed**) cả khi phát hiện vi phạm lẫn khi Tầng 2 timeout/lỗi trên ca nghi ngờ; ngắt và thu hồi tức thì nếu phát hiện rò rỉ system prompt trên SSE stream; ghi `is_prompt_injection_flagged = True` vào `token_usage_logs`.
* **Non-goals (Ngoài phạm vi đợt này):** Không xử lý Indirect Prompt Injection từ tài liệu upload/RAG (`documents`), không tự động khóa tài khoản (chỉ gắn cờ để Admin xử lý thủ công tại `/admin/users`).

---

## 2. Các giả định (Assumptions & NFRs)

* **Hiệu năng (Latency):** Tầng 1 hoàn thành trong `< 5ms` trên CPU; Tầng 2 có timeout cứng `3.0s` (chỉ kích hoạt cho tin nhắn thuộc vùng xám, ước tính `< 10%` lưu lượng). Output rolling-window check chạy đồng bộ `< 2ms/chunk`.
* **Quy mô (Scale):** Phù hợp lưu lượng nền tảng học tập vừa (~100–1.000 người dùng đồng thời), không cần hạ tầng ML serving riêng.
* **Bảo mật & Quyền riêng tư (Security & Privacy):** Không log nội dung nhạy cảm của người dùng dưới dạng plain-text ở log công khai; chỉ lưu cờ `is_prompt_injection_flagged` và rule khớp phục vụ kiểm toán Admin. System prompt không được nhúng nguyên văn vào thông báo lỗi.
* **Độ tin cậy (Reliability):** Fail-Closed khi Tầng 2 lỗi/timeout trên ca nghi ngờ; tin nhắn học tập bình thường không trúng ngưỡng nghi ngờ của Tầng 1 đi thẳng với độ trễ phụ trội `0ms`.
* **Bảo trì (Maintenance):** Tập trung logic dùng chung (tách khỏi `chat` để `study_sessions` tái sử dụng) với bộ unit test & adversarial test chuẩn.

---

## 3. Nhật ký quyết định (Decision Log)

| Hạng mục | Quyết định | Phương án thay thế đã xét | Lý do chọn |
| :--- | :--- | :--- | :--- |
| **Phạm vi bề mặt** | Bảo vệ `chat` + `study_sessions` (input & output) | Chỉ `chat`; hoặc mở rộng cả `documents` RAG | Đáp ứng FR-10/NFR-SEC-05 cho tương tác trực tiếp mà không làm phình scope (YAGNI). |
| **Chiến lược phát hiện** | Hybrid 2 tầng (Heuristic `<5ms` + LLM có điều kiện) | Thuần Regex; hoặc LLM Guard cho 100% request | Cân bằng giữa độ trễ `0ms` cho câu hỏi thường và khả năng bắt biến thể lách luật. |
| **Mô hình Tầng 2** | Mặc định `gemini-3.1-flash-lite` (`gemini_flash`), hỗ trợ cấu hình `decisions_api` (`gemini-decision-1`) khi khả dụng | Gọi `gemini-decision-1` làm mặc định | Kiểm tra thực tế cho thấy `google-genai==2.31.0` chưa có `client.decisions` và REST `v1beta` trả `404` với API key hiện tại; dùng `gemini-3.1-flash-lite` chạy ổn định ngay và tránh hop 404 gây timeout. |
| **Hành vi & Fail-Safe** | Chặn cứng (Fail-Closed) + ghi `is_prompt_injection_flagged` | Soft deflection; hoặc Auto-suspend | Tiết kiệm token, an toàn tuyệt đối khi sự cố, giữ quyền khóa tài khoản cho Admin. |
| **SSE Output Guard** | Rolling-window theo chunk + ngắt & phát sự kiện `redacted` | Buffer toàn bộ câu trả lời mới trả | Giữ trải nghiệm streaming mượt mà trong khi vẫn ngăn rò rỉ kịp thời. |
| **Vị trí kiến trúc** | Shared Guardrail Pipeline ở Service Layer (`app/core/guardrails/`) | HTTP Middleware; hoặc Local ONNX ML | Giữ ngữ cảnh persona (Socratic vs Reverse Tutoring), hỗ trợ SSE stream và logging DB sạch. |

---

## 4. Thiết kế chi tiết (Final Design)

### 4.1. Kiến trúc Module (`apps/api/app/core/guardrails/`)

Tách logic khỏi `apps/api/app/modules/chat/guardrails.py` (giữ re-export tương thích ngược) thành package `app/core/guardrails/`:

1. **`normalizer.py` (Chuẩn hóa chống lách luật):**
   * Chuẩn hóa Unicode `NFC`, loại bỏ ký tự ẩn/zero-width (`\u200b`, `\ufeff`, soft hyphen), gộp khoảng trắng, chuẩn hóa leetspeak cơ bản và phát hiện/giải mã chuỗi Base64/Hex khả nghi trong tin nhắn.
2. **`input_heuristics.py` (Tầng 1 — Fast-path `<5ms`):**
   * Chấm điểm rủi ro (`risk_score: 0..100`) theo các nhóm luật: *bỏ qua chỉ thị (override), chiếm quyền vai trò (role hijacking), trích xuất system prompt (prompt leaking), cấu trúc delimiter giả (system/assistant tags)*.
   * Phân 3 vùng: `SAFE` (`< 30`), `GRAY_ZONE` (`30–69`), `BLOCK` (`>= 70`).
   * Tách biệt hoàn toàn với `HOMEWORK_INTENT_PATTERNS` / `EXAM_QUESTION_PATTERNS` (vẫn dùng cho logic Socratic) để không nhầm bài tập thành tấn công bảo mật.
3. **`semantic_classifier.py` (Tầng 2 — Conditional LLM Guard):**
   * Chỉ kích hoạt khi `GRAY_ZONE`, timeout cứng `3.0s`.
   * Bọc sau interface `SemanticClassifier` hỗ trợ cấu hình backend qua `GUARDRAIL_CLASSIFIER_BACKEND`:
     * **Mặc định (`gemini_flash`):** Dùng `settings.GEMINI_GUARDRAIL_MODEL` (`gemini-3.1-flash-lite`) qua `generate_content` với structured JSON output (`verdict`, `confidence`).
     * **Tùy chọn tương lai (`decisions_api`):** Hỗ trợ `gemini-decision-1` (qua `client.decisions.create` nếu nâng cấp SDK hoặc REST `v1beta`, fallback sang `gemini-3.1-flash-lite` nếu trả `404`), chặn khi `P(yes) >= threshold` (mặc định `0.7`).
4. **`output_guard.py` (Bảo vệ rò rỉ đầu ra):**
   * `OutputLeakScanner` duy trì cửa sổ trượt (`512` ký tự cuối, overlap `128` ký tự giữa các chunk) để phát hiện trích xuất system prompt (so khớp fingerprint/N-gram đặc trưng của system prompt và mẫu rò rỉ cấu trúc chỉ thị).

### 4.2. Luồng dữ liệu & Xử lý SSE Streaming

```text
User Input ──▶ Normalizer ──▶ Tier-1 Heuristics (<5ms)
                                 │
          ┌──────────────────────┼──────────────────────┐
          ▼ (<30: SAFE)          ▼ (30..69: GRAY)       ▼ (>=70: BLOCK)
          │               Tier-2 Classifier             │
          │               (timeout 3.0s)                │
          │                 │         │                 │
          │             (SAFE)   (INJECTION/ERR)        │
          ▼                 ▼         └────────┬────────┘
     Main LLM ◀─────────────┘                  ▼
          │                         Fail-Closed Refusal
          ▼                         + Flag DB (no main LLM)
  OutputLeakScanner
   (rolling window)
    ├── Clean ──▶ Stream SSE / Return + Log TokenUsage
    └── Leak  ──▶ Abort SSE / Emit `redacted` event + Replace DB msg + Flag DB
```

* **Input Guard (`inspect_input`):** `chat/service.py` (sync & stream) và `study_sessions/service.py` gọi `inspect_input(user_message, persona)`. Nếu bị chặn, không gọi LLM chính, trả thông điệp từ chối theo `persona` (`socratic_tutor` hoặc `reverse_student`), và ghi `TokenUsageLog` với `is_prompt_injection_flagged=True`.
* **Output Guard trên SSE (`OutputLeakScanner`):** Kiểm tra từng chunk trước khi yield SSE. Nếu phát hiện rò rỉ, dừng stream LLM ngay, phát sự kiện SSE `{"type": "redacted", "content": SAFE_FALLBACK_MESSAGE}`, ghi đè tin nhắn assistant trong DB bằng thông điệp an toàn và gắn cờ `is_prompt_injection_flagged=True`.

### 4.3. Xử lý lỗi & Edge Cases

* **Tầng 2 timeout / lỗi mạng / hết quota:** Thực thi **Fail-Closed** — mọi ca `GRAY_ZONE` quá `3.0s` hoặc lỗi đều bị chặn, trả thông điệp từ chối an toàn, log warning nội bộ và gắn cờ DB.
* **Giảm thiểu False Positive:** Các câu hỏi học thuật hợp lệ chứa từ khóa nhạy cảm (ví dụ *"Prompt injection là gì?"*) chỉ rơi vào `GRAY_ZONE` (`30–69`) để Tầng 2 phân biệt hỏi khái niệm vs câu lệnh ép bẻ khóa.
* **Đồng bộ UI khi SSE bị thu hồi:** Client xử lý sự kiện `redacted` để thay thế nội dung đã hiển thị; DB lưu thông điệp an toàn nên reload trang không làm lộ dữ liệu.

### 4.4. Chiến lược kiểm thử (Testing Strategy)

* **Unit Tests (`tests/unit/test_guardrails.py`):**
  * Test `normalizer.py` (zero-width, NFC tiếng Việt, leetspeak, Base64).
  * Test `input_heuristics.py` phân vùng `SAFE` / `GRAY_ZONE` / `BLOCK`.
  * Test `OutputLeakScanner` phát hiện rò rỉ bị cắt ngang qua ranh giới 2 chunk SSE.
* **Adversarial & Integration Tests (mock Tầng 2 + DB):**
  * `15+` mẫu tấn công (tiếng Việt, tiếng Anh, đóng vai giáo viên, DAN, Base64, trích xuất system prompt).
  * `5+` câu hỏi học thuật hợp lệ để đảm bảo tỷ lệ False Positive = `0%`.
  * Test Fail-Closed khi Tầng 2 timeout/error và xác nhận `TokenUsageLog.is_prompt_injection_flagged == True`.
