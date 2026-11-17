# RAG Page Citation Evaluation Design (3 Real Textbooks)

Tài liệu thiết kế kỹ thuật cho hệ thống kiểm thử chất lượng RAG và đo lường độ chính xác trích dẫn số trang trên **3 tài liệu giáo trình PDF thực tế** (Target: **> 90%**). Tài liệu này mở rộng trực tiếp từ [RAG_EVALUATION_DESIGN.md](file:///home/longnguyen/projects/ai-learning-platform/docs/RAG_EVALUATION_DESIGN.md).

---

## 1. Understanding Summary (Tóm tắt mục tiêu & phạm vi)

* **Hệ thống được xây dựng:** Mở rộng module `apps/api/app/ai_engine/evaluation/` để hỗ trợ ingest giáo trình PDF thực tế, sinh/quản lý bộ câu hỏi gắn nhãn số trang, và đo lường độ chính xác trích dẫn số trang của pipeline RAG.
* **Mục đích:** Định lượng năng lực tìm đúng trang chứa kiến thức (**Retrieval Page Hit@K**) và năng lực LLM trích dẫn đúng tag `[[Trang X]]` (**End-to-End Citation Accuracy**, mục tiêu **> 90%**) đồng thời phát hiện tình trạng bịa số trang (hallucinated citations).
* **Đối tượng phục vụ:** AI Engineers và Backend Developers chạy đánh giá offline qua CLI (`scripts/eval_rag.py`) và kiểm soát chất lượng qua `pytest`.
* **Ranh giới (Explicit Non-Goals):**
  * Không xây dựng UI/Web Dashboard riêng cho việc đánh giá.
  * Không chạy đánh giá trực tiếp lên Qdrant collection hoặc PostgreSQL của môi trường production.
  * Không thay đổi kiến trúc RAG production trong phạm vi thiết kế này (nếu phát hiện lỗi từ kết quả benchmark sẽ tách task khắc phục riêng).

---

## 2. Assumptions & Non-Functional Requirements (Giả định & Yêu cầu phi chức năng)

* **Scale (Quy mô):** 3 tài liệu giáo trình PDF thực tế; dự kiến **15–20 câu hỏi/giáo trình** (tổng **45–60 câu hỏi**), bao phủ câu hỏi factual, conceptual và cross-page.
* **Performance & Rate Limit:** Thời gian chạy benchmark 45–60 câu dưới 5–10 phút (sau khi đã cache trang parse). Áp dụng `asyncio.Semaphore` (2–4 concurrent workers) và Exponential Backoff with Jitter (tối đa 4 lần retry) để tránh HTTP 429 từ Gemini API.
* **Reliability (Độ tin cậy):** Hỗ trợ cache trang đã parse (`page_{n}.md`) và checkpoint kết quả từng câu vào `.citation_eval_cache.json` để có thể resume nếu bị gián đoạn.
* **Security & Privacy:** Các file PDF giáo trình thực tế chỉ lưu cục bộ trong `apps/api/data/evaluation/textbooks/` (được `.gitignore`), không commit file PDF bản quyền/dung lượng lớn lên Git.
* **Page Number Convention:** Thống nhất sử dụng **chỉ số trang vật lý của PDF (1-indexed)**, đồng bộ với `DocumentsService` và PDF viewer của hệ thống (tránh sai lệch do trang bìa/mục lục so với số trang in ở footer).

---

## 3. Decision Log (Nhật ký quyết định)

| ID | Vấn đề quyết định | Lựa chọn được chọn | Các phương án đã cân nhắc | Lý do lựa chọn |
| :--- | :--- | :--- | :--- | :--- |
| **DEC-01** | Tầng đo lường độ chính xác số trang | Cả 2 tầng: **Retrieval Page Hit@K** và **End-to-End Citation Accuracy** (Target > 90%) | Chỉ đo Retrieval, Chỉ đo End-to-End | Giúp phân tách rõ lỗi do tìm kiếm (Qdrant không lấy được trang đúng) hay lỗi do sinh câu trả lời (LLM trích nhầm/quên tag). |
| **DEC-02** | Nguồn dữ liệu & bộ câu hỏi | 3 PDF giáo trình thực tế + **Hybrid Dataset** (sinh tự động từ trang đã parse + kiểm duyệt thủ công) | Thủ công 100%, Chưa có dữ liệu cụ thể | Tận dụng `page_number` chính xác sẵn có từ từng trang đã parse, tiết kiệm thời gian tạo 45–60 câu hỏi chuẩn. |
| **DEC-03** | Môi trường & lớp thực thi | **White-box qua Service thật** (`DocumentsService`, `VectorService`, `PromptComposer`) với Qdrant eval collection riêng | Black-box qua HTTP API, Mock/In-memory | Phản ánh đúng hành vi RAG production, chạy nhanh qua CLI/`pytest`, cô lập hoàn toàn khỏi dữ liệu user. |
| **DEC-04** | Quy tắc chấm "đúng số trang" | **Exact Match theo `expected_pages` + Zero Hallucinated Citation** ($C \cap E \neq \emptyset$ và $C \subseteq R$) | Nới lỏng ±1 trang, Strict All-Pages Match | Đảm bảo độ chính xác nghiêm ngặt cho hệ thống học tập và ngăn chặn tuyệt đối việc LLM tự bịa số trang ngoài context. |
| **DEC-05** | Kiến trúc triển khai | **Mở rộng module `app/ai_engine/evaluation/`** với `textbook_ingestor.py`, `citation_metrics.py`, `citation_runner.py` (tùy chọn `--with-ragas`) | Script độc lập ngoài module, Bắt buộc chạy Ragas mọi lượt | Tái sử dụng 80% hạ tầng sẵn có, không trùng lặp logic `PromptComposer`/`VectorService`, lặp benchmark nhanh không tốn quota Ragas khi tinh chỉnh citation. |

---

## 4. Final Design (Thiết kế chi tiết)

### 4.1. Cấu trúc thư mục & Schema dữ liệu

```text
apps/api/
├── data/evaluation/
│   ├── textbooks/                        # Lưu 3 PDF thực tế + cache trang (gitignored)
│   │   ├── manifest.json                 # Khai báo doc_id, tên file, mô tả 3 giáo trình
│   │   └── citation_golden_dataset.json  # 45–60 câu hỏi chuẩn kèm expected_pages
│   └── reports/                          # Báo cáo Markdown/JSON theo lần chạy
├── app/ai_engine/evaluation/
│   ├── textbook_ingestor.py              # Parse PDF -> page_{n}.md -> index Qdrant eval collection
│   ├── citation_metrics.py               # Tính Hit@K, Citation Accuracy, Hallucination Rate
│   └── citation_runner.py                # Chạy RAG thật (VectorService + PromptComposer + Gemini)
├── scripts/
│   └── eval_rag.py                       # Bổ sung CLI flags cho citation benchmark
└── tests/evaluation/
    ├── test_citation_metrics.py          # Unit tests cho logic tính chỉ số & edge cases
    └── test_citation_accuracy.py         # Pytest quality gate (Target > 90%)
```

**Schema mẫu trong `citation_golden_dataset.json`:**
```json
{
  "id": "book1_q01",
  "doc_id": "textbook_1",
  "user_input": "Độ phức tạp thời gian của thuật toán X là bao nhiêu?",
  "expected_pages": [14, 15],
  "reference": "Đáp án chuẩn tóm tắt để đối chiếu...",
  "question_type": "factual"
}
```

### 4.2. Luồng dữ liệu (Data Flow)

```mermaid
flowchart LR
    A["3 PDF Giáo Trình"] --> B["textbook_ingestor.py<br>(Parse page_n.md + Cache)"]
    B --> C["Qdrant Eval Collection<br>(doc_id + page_number)"]
    B --> D["Sinh câu hỏi Hybrid<br>(Gắn sẵn expected_pages)"]
    D --> E["Human Review<br>(citation_golden_dataset.json)"]
    E --> F["citation_runner.py<br>(VectorService -> PromptComposer -> Gemini)"]
    C --> F
    F --> G["citation_metrics.py<br>(Hit@K & End-to-End Accuracy)"]
```

1. **Ingestion (`textbook_ingestor.py`):** Đọc `manifest.json`, parse từng PDF thành `page_{n}.md` (dùng parser thật của hệ thống và cache), chunk & index vào Qdrant collection riêng (ví dụ `rag_eval_textbooks`) với metadata `document_id` và `page_number`. Hỗ trợ `--reindex` khi thử nghiệm cấu hình chunking khác.
2. **Tạo Dataset Hybrid:** Chọn các trang có nội dung thực (loại bỏ bìa, mục lục, trang trắng) từ `page_{n}.md` của cả 3 giáo trình; dùng Gemini sinh câu hỏi + đáp án tham chiếu gắn sẵn `expected_pages = [n]`, sau đó con người rà soát thành `citation_golden_dataset.json`.
3. **Chạy Benchmark (`citation_runner.py`):** Lọc theo `doc_id` gọi `VectorService.search()` lấy Top-K chunks (mặc định `K=5`), ghép ngữ cảnh qua `PromptComposer` (giữ nguyên format `[[Trang X]]`), gọi Gemini sinh câu trả lời và trích xuất số trang bằng regex `\[\[Trang\s+(\d+)\]\]` (fallback `Trang\s+(\d+)` khớp với `ChatService`).

### 4.3. Chỉ số đo lường (`citation_metrics.py`)

Với $E$ = `expected_pages`, $R$ = tập `page_number` của Top-K chunks từ Qdrant, và $C$ = tập số trang LLM trích dẫn trong response:

* **Retrieval Page Hit@K:** $1$ nếu $R \cap E \neq \emptyset$, ngược lại $0$.
* **End-to-End Citation Accuracy (Target > 90%):** $1$ nếu $(C \cap E \neq \emptyset) \land (C \subseteq R)$, ngược lại $0$.
* **Hallucinated Citation Rate:** Tỷ lệ mẫu có $C \setminus R \neq \emptyset$ (trích dẫn trang không tồn tại trong Top-K chunks).
* **No-Citation Rate:** Tỷ lệ mẫu có $C = \emptyset$ (LLM trả lời nhưng không gắn tag trang).
* **Zero Retrieved Chunks Handling:** Khi Qdrant trả về rỗng ($R = \emptyset$), ghi nhận `Hit@K = 0` và `Citation Accuracy = 0` an toàn, không làm gián đoạn pipeline.

### 4.4. Kiểm thử & Báo cáo

* **Unit test (`test_citation_metrics.py`):** Kiểm tra toàn bộ trường hợp biên (đúng trang, bịa trang ngoài context, thiếu tag `[[Trang X]]`, `R` rỗng).
* **Quality Gate (`test_citation_accuracy.py`):** Chạy trên `citation_golden_dataset.json`, assert `overall_citation_accuracy > 0.90`.
* **Báo cáo (`reports/`):** Xuất bảng tổng hợp theo từng giáo trình + toàn cục (Hit@K, Citation Accuracy, Hallucination Rate, No-Citation Rate) kèm danh sách các câu hỏi sai (`expected_pages`, `retrieved_pages`, `cited_pages`) để phân tích nguyên nhân gốc rễ.
