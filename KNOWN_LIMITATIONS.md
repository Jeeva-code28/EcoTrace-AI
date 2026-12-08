# EcoTrace AI — Known Limitations

Documented honestly based on observed environment checks and lightweight architecture constraints.

1. **Scanned PDF OCR Requires Local Tesseract Binary**
   - `tesseract` is not installed on the current development machine (`shutil.which("tesseract") == None`), and heavy OCR frameworks (PaddleOCR, EasyOCR, Surya) are intentionally excluded.
   - *Mitigation:* `ingestion/pdf_reader.py` detects pages with little/no digital text. If Tesseract is present, the optional OCR adapter runs; otherwise, affected pages are explicitly flagged `UNREADABLE_SCANNED_PAGE` and never falsely reported as extracted.

2. **Excel Uncached Formula Limitation**
   - `openpyxl` reads formulas (`data_only=False`) and cached values (`data_only=True`), but Python without Excel/LibreOffice does not evaluate arbitrary Excel formulas.
   - *Mitigation:* Both raw formula strings and cached values (when saved by Excel) are captured. If a formula cell has no cached value, EcoTrace AI explicitly records `UNCACHED_FORMULA_VALUE` instead of inventing a result.

3. **HTML-Only Web Scraping (No Headless Browser)**
   - Agent 5 (`web_scraping.py`) uses `requests`, `BeautifulSoup`, and `urllib.robotparser` instead of Playwright/Chromium to stay lightweight.
   - *Mitigation:* Standard HTML pages and pagination work reliably while obeying `robots.txt` and rate limits. Client-rendered JavaScript SPAs with minimal static HTML are detected and flagged as `JS_RENDERING_REQUIRED`.

4. **Ephemeral Persistence on Streamlit Community Cloud**
   - Free Streamlit Community Cloud containers do not guarantee permanent disk persistence across app restarts, sleep cycles, or redeployments.
   - *Mitigation:* Cloud deployment ships with a clean public demo dataset and clear in-app/README notices explaining that uploaded files and local SQLite changes in the free cloud instance are session/container-scoped. Enterprise multi-user persistence requires an external database/object store (out of scope for free deployment).

5. **Optional Gemini API Rate Limits, Model Deprecations & Data Privacy**
   - Free-tier Gemini API keys carry rate/quota limits and privacy considerations for confidential corporate documents.
   - `.env.example` lists `GEMINI_MODEL=gemini-3.8-flash` per project convention, which may not match a currently active Gemini model ID; the config layer validates available models dynamically via `google-genai` and falls back to deterministic local extraction, FTS5/FastEmbed RAG, `Decimal` calculations, and rule-based compliance whenever Gemini is unavailable or disabled.

6. **Local Disk Space Constraint on `C:` Drive**
   - At baseline inspection, `C:` had ~388 MB free while `D:` had ~62.5 GB free.
   - *Mitigation:* Virtual environment (`.venv`), `pip` cache, and FastEmbed ONNX model cache paths are configured to reside inside `D:\ECOTRACE_AI`.

7. **Pre-existing Draft Columns in Reference 500-Row CSV**
   - `reference/Impactree_ESG_Questionnaire_500_Rows_draft.csv` contains 6 pre-populated draft output columns (`answer`, `evidence_reference`, `review_status`, `answer_mode`, `retrieval_mode`, `evidence_count`) referencing an external Infosys ESG report.
   - *Mitigation:* These draft columns are NOT treated as ground truth or verified answers; EcoTrace AI generates answers strictly from documents ingested into its own SQLite database.
