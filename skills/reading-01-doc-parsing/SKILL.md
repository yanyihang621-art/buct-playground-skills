---
name: reading-01-doc-parsing
description: Deterministic scientific PDF & multi-format document parsing with XY-cut multi-column reading order, header/footer isolation, booktabs/lattice/cross-page table reconstruction, cell readback, formula/Greek fidelity, OCR fallback, and 7-check evidence verification. Use for Harbor /input and /app/output document parsing and evidence-grounded scientific QA.
---

# Scientific Document Parsing (`reading-01-doc-parsing`)

First read `/input/case.json` and `/input/task.md` carefully to extract `case_id`, exact `output_contract` field names/types/enums, input file paths, and every question or structural element requested.

Target: **<= 12 tool calls** per case using deterministic scripts for layout, tables, formulas, and 7-check evidence verification, while you read the parsed sections and author verified answers.

## Path Discovery & Environment

Resolve `SKILL_DIR` dynamically (never hardcode drive letters or user homes):
- Prefer `/skills/weekly-skill` if present; otherwise use the directory containing this `SKILL.md` (or `/app/submission`).
- Run Python with `PYTHONDONTWRITEBYTECODE=1` (`python3 -B` or `python -B`).

## Workflow

### Step 1: Parse All Materials & Read `case_brief.md`
Run `prepare.py` first. It writes an immediate honest checkpoint to `/app/output/result.json` (`parse_status`, `case_status="incomplete"`), parses all PDF/DOCX/MD/JSON/XML/HTML/TeX/CSV materials, computes `independent_pypdf_recall`, and produces `/app/work/r01/case_brief.md` + `answer_template.json`:

```bash
export PYTHONDONTWRITEBYTECODE=1
S=/skills/weekly-skill
[ -f "$S/scripts/prepare.py" ] || S=/app/submission
python3 -B "$S/scripts/prepare.py" --input /input --case /input/case.json --work /app/work/r01 --out /app/output
```

Read `/app/work/r01/case_brief.md` and `/app/work/r01/answer_template.json` in full before reading sections or answering fields.

### Step 2: Inspect Sections, Tables, Cells (`--readback`), Formulas & Crops
Read `/app/work/r01/reader/paper_*.md` (tables are inlined in reading order) or query slices with `find.py`:

```bash
python3 -B "$S/scripts/find.py" --work /app/work/r01 --section sec_1
python3 -B "$S/scripts/find.py" --work /app/work/r01 --tables
python3 -B "$S/scripts/find.py" --work /app/work/r01 --cells --table "Table 2" --row "BERT" --column "Test / F1" --readback
python3 -B "$S/scripts/find.py" --work /app/work/r01 "ablation|limitation|93.2"
python3 -B "$S/scripts/find.py" --work /app/work/r01 --page 7 --raw
```

- For multi-layer tables, verify parent/leaf `col_paths`, case-sensitive units (`mW` vs `MW`), table notes, and continuation captions; always pass `--readback` so cell values are verified against the live PDF text layer.
- For raster image tables (`image_based_table`), scanned pages (`scanned_no_text`), or complex 2D equations (`complex_2d_formula`), inspect generated PNGs under `/app/work/r01/ingested/papers/*/crops/` or run `--render-page N --out-png /app/work/r01/pN.png`. Never guess unreadable digits.

### Step 3: Author Evidence-Grounded `/app/work/r01/answer.json`
Using `/app/work/r01/answer_template.json`, write `/app/work/r01/answer.json` with exact `output_contract` field names and types:
- Copy `quote` verbatim from `reader/paper_*.md` or `find.py` (never paraphrase a quote).
- Attach `anchor` (`p7_b02` or `tab_2`, or `paper_2:p3_b04` for multi-paper cases) in `evidence["/<field>"]`.
- Record table verifications in `table_checks`: `[{"paper_id": "paper_1", "table": "Table 2", "row": "...", "column": "...", "value": "..."}]`.
- Record computed differences/ratios in `derived_values`: `[{"field": "/delta", "value": "-0.021", "formula": "0.277 - 0.298", "inputs": [{"anchor": "tab_3", "quote": "..."}]}]`.
- If any requested item is absent or unreadable in the source, record it in `missing_information` (`{"field": "<name>", "reason": "not_reported|unreadable|conflict", "checked": ["sec_4", "tab_2"]}`) instead of fabricating values.

### Step 4: Verify & Publish `/app/output/result.json`
Run `finalize.py` to execute the 7 deterministic checks and write compact `/app/output/result.json`, `/app/output/parsed_report.md`, and `/app/output/parsed/`:

```bash
python3 -B "$S/scripts/finalize.py" --case /input/case.json --work /app/work/r01 --out /app/output
```

If `must_fix_count > 0`, fix the reported field, anchor, verbatim quote, or table check in `answer.json` and rerun `finalize.py` (at most 2 repair rounds).

### Step 5: Final Pre-Delivery Audit
Open `/app/output/result.json` (and `/app/output/parse_manifest.json` if closed schema) to confirm:
1. `case_id` and every declared `output_contract` key match schema types/enums.
2. `parse_status` and `case_status` match actual verification results (`case_status="complete"` only when `must_fix == []` and all required fields are verified).
3. Every factual claim, numerical reading, table cell, and formula cites `pdf_page` (plus `printed_page` if present), `bbox`, and element anchor.

## Validation (7 Deterministic Checks in `finalize.py`)

1. `contract_schema_compliance`: Exact `case_id`, all required fields filled (or justified in `missing_information`), full JSON Schema / enum / `$ref` / `additionalProperties` check.
2. `provenance_anchors_valid`: Every evidence anchor resolves to a real paper element with valid `1 <= pdf_page <= page_count` and `[x0, y0, x1, y1]` `bbox`.
3. `verbatim_quote_grounding`: Every cited `quote` matches the extracted text layer (exact, normalized, or cross-block continuation; auto-relocates if moved).
4. `numeric_and_unit_grounding`: Numbers and SI units in authored answers match cited quotes or verified `derived_values` inputs without unit/dimension drift.
5. `table_cell_quadruple_verification`: Every `table_checks` quadruple `(table, row, column, value)` matches extracted cells and live PyMuPDF `--readback`.
6. `document_structure_completeness`: `document_structure` retains page-anchored title, authors, abstract, section outline, tables, figures, equations, references, headers/footers, footnotes, and `independent_pypdf_recall`.
7. `status_and_uncertainty_honesty`: `parse_status` (`ok|partial|unverifiable|refused`) and `case_status` (`complete|incomplete|partial|blocked|refused`) are computed strictly from verification checks — never optimistically hardcoded.

## Failure Modes & Recovery

| Symptom / Anomaly | Diagnosis Code | Recovery Action |
|---|---|---|
| Encrypted or corrupt PDF | `encrypted_pdf` / `corrupt_pdf` | `prepare.py` sets `parse_status="refused"`, `case_status="refused"`; do not guess content; run `finalize.py` to publish honest refusal. |
| Scanned PDF without text layer | `scanned_no_text` / `ocr_unavailable` | Automatic 300 DPI preprocessing + Tesseract OCR when available; if OCR absent, inspect `crops/*.png` or `--render-page` and report `partial`/`unverifiable` in `uncertainties`. |
| Garbled font mapping (`\uFFFD`/PUA/`cid`) | `garbled_font_cid` | Non-math garbled pages trigger OCR fallback and `parse_status="partial"`; TeX math-font delimiter glyphs are isolated so healthy LaTeX PDFs stay `ok`. |
| Raster image table | `image_based_table` | Inspect saved 300 DPI `crops/image_table_*.png`; verify values visually or mark `missing_information` with `crop_path`. |
| Complex multi-row 2D formula | `complex_2d_formula` | Treated as non-blocking advisory; inspect `crops/eq_*.png` whenever a case question depends on that equation. |
| Disordered/duplicate printed pages | `disordered_page_numbers` | Bind all provenance to physical `pdf_page` while retaining `printed_page` alongside it. |
| Closed schema (`additionalProperties: false`) | — | `result.json` emits strictly declared keys (+ `case_id` if permitted); full verification and `document_structure` live in `/app/output/parse_manifest.json`. |

## Budget & Guardrails

- **Harbor Execution Budget**: 900 seconds, 64 model requests, 16,384 tokens per response. `prepare.py` writes an early partial `result.json` within the first second so timeouts never lose deliverables.
- **Honest Status Separation**: Never report `case_status="complete"` or `status="success"` while required fields remain empty or `must_fix` is non-empty.
- **No Fabrication**: Never invent missing data, DOIs, table digits, `TODO`/`TBD`/`PLACEHOLDER` strings, or unverified quotes.

## Minimal Worked Example (Synthetic Illustrative Example Only)

See [`examples/example_case.json`](examples/example_case.json), [`examples/example_answer.json`](examples/example_answer.json), and [`examples/example_result.json`](examples/example_result.json):

```bash
python3 -B scripts/prepare.py --input examples --case examples/example_case.json --work /tmp/r01_ex/work --out /tmp/r01_ex/out
python3 -B scripts/find.py --work /tmp/r01_ex/work --tables
python3 -B scripts/finalize.py --case examples/example_case.json --work /tmp/r01_ex/work --out /tmp/r01_ex/out --answers examples/example_answer.json
```
