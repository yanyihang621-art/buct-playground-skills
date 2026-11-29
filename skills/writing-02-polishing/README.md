# writing-02-polishing

Academic language polishing Skill for `product-arena-02-7051d92d` (AI 学术语言润色).

## Architecture (v5)

1. **`scripts/prepare.py`**: Column-aware ingestion of `.md`, `.txt`, `.tex`, `.rst`, `.docx`, `.pdf` (via `parse_pdf.py`), and inline `case.json` payloads; extracts custom/auto terminology and cross-section spelling/hyphenation/acronym drift (`terminology_audit.py`); computes advisory surface diagnostics (`verify_polish.language_diagnostics`); generates `/app/work/w02/case_brief.md` (untruncated), `manuscript_indexed.md`, `answer_template.json`, `edits_template.json`, and immediately writes a contract-compliant skeleton `/app/output/result.json`.
2. **`scripts/find.py`**: Targeted lookup over indexed sentence spans, reference/context materials, terminology entries, or rendered PDF pages.
3. **`scripts/finalize.py`**: Accepts sparse `/app/work/w02/edits.json` (only changed/bilingual/queried sentences required) OR full `/app/work/w02/polished_draft.md`, runs high-precision verification (`verify_polish.py`) separating blocking `must_fix` from advisory `warnings`, handles bilingual alignment + translation fact checks, patches/exports `.docx` + `.pdf` + `.png` previews (`export_docx.py`), and aligns `/app/output/result.json` to both closed (`additionalProperties: false` + `polish_audit.json`) and open `output_contract` schemas.

## Quick Local Run (Example)

```bash
export PYTHONDONTWRITEBYTECODE=1
python3 scripts/prepare.py --input examples --case examples/example_case.json --work /tmp/w02_work --out /tmp/w02_out
python3 scripts/finalize.py --case examples/example_case.json --work /tmp/w02_work --out /tmp/w02_out --edits examples/example_edits.json
```

## Dependencies

- Python 3.10+ standard library (core pipeline works zero-dependency on `.md`/`.txt`/`.tex`/`.json`/`.csv`/`.tsv`).
- Optional enhancements preinstalled in Harbor: `PyMuPDF` (`fitz`) / `pypdf` / `pdftotext` for PDFs, `python-docx` + `lxml` + LibreOffice (`soffice`) for `.docx` patching and PDF/PNG preview rendering, `PyYAML` for YAML style/glossary parsing.
