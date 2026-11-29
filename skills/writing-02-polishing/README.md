# Academic Language Polishing (`writing-02-polishing`)

Lean, autonomous-sandbox skill for academic manuscript polishing, bilingual alignment, semantic conservation, and contract-compliant delivery.

## Core Modules

1. **`scripts/prepare.py`**: Ingests `.docx` (with Word heading styles), column-aware `.pdf` (via lightweight `scripts/pdf_reader.py`), `.tex`, `.md`, `.txt`, and external glossaries; segments prose while protecting tables/equations/headings; performs scoped acronym lifecycle & cross-section drift audits (`scripts/terminology_audit.py`); writes untruncated `case_brief.md`, `manuscript_indexed.md`, `answer_template.json`, and an early skeleton `/app/output/result.json`.
2. **`scripts/find.py`**: Targeted lookup over manuscript spans, glossaries, references, and PDF page renders.
3. **`scripts/finalize.py`**: Merges sparse `edits.json` or full `polished_draft.md`; verifies semantic/numeric/citation conservation (`verify_polish.py` + `text_utils.py`) including the **6-rung bidirectional claim-strength ladder**, **3-class protected hedging phrases**, **fold-before-split numbers/citations**, **discipline-exempt writing quality diagnostics**, and **anti-synonym-cycling**; exports MD/DOCX/PDF/PNG and aligns `/app/output/result.json`.

## Verification

```powershell
$env:PYTHONDONTWRITEBYTECODE = "1"
python scripts/self_test.py
```
