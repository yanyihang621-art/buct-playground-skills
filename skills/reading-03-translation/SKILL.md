---
name: reading-03-translation
description: "Source-anchored academic literature translation with XY-cut reading order, terminology locking, number/unit/formula/citation protection, table cell localization, bilingual & pure-target rendering, and 7-check translation QA. Use for verifiable bilingual scientific reading under Harbor /input and /app/output."
---

# Academic Literature Translation (`reading-03-translation`)

First read `/input/case.json` and `/input/task.md` carefully to identify the assigned paper(s), requested `translation_scope` (full text, section, page range, or passage IDs), direction (`source_lang` -> `target_lang`, default `en` -> `zh`), required `custom_glossary`, and exact `output_contract` fields/types/enums.

Target: **<= 15 tool calls** per case using deterministic scripts for layout, segmentation, fact protection, and 8-check QA verification, while you read batches in context and author faithful academic translations.

## Path Discovery & Environment

Resolve `SKILL_DIR` dynamically (never hardcode drive letters or user homes):
- Prefer `/skills/weekly-skill` if present; otherwise use the directory containing this `SKILL.md` (or `/app/submission`).
- Run Python with `PYTHONDONTWRITEBYTECODE=1` (`python3 -B` or `python -B`).

## Workflow

### Step 1: Parse Source, Extract Segments & Read `case_brief.md`
Run `prepare.py` first. It writes an early honest checkpoint to `/app/output/result.json` (`parse_status`, `case_status="incomplete"`), extracts layout-ordered blocks and tables, filters auto-verbatim elements (author lists, references, standalone equations, numeric/code table cells), computes terminology locks, and generates `/app/work/r03/case_brief.md` + `answer_template.json`:

```bash
export PYTHONDONTWRITEBYTECODE=1
S=/skills/weekly-skill
[ -f "$S/scripts/prepare.py" ] || S=/app/submission
python3 -B "$S/scripts/prepare.py" --input /input --case /input/case.json --work /app/work/r03 --out /app/output
```

Read `/app/work/r03/case_brief.md` and `/app/work/r03/translation/glossary.json` before translating.
- If the case specifies scope in prose rather than `translation_scope`, verify the matching `section_path` / `pages` / `block_ids` in `/app/work/r03/translation/segments.json` and save a scoped copy of `case.json` in `/app/work/r03/case_scoped.json` if needed (preserving `case_id`, `custom_glossary`, `output_contract`, and source paths), then pass `--case /app/work/r03/case_scoped.json` to both `prepare.py` and `finalize.py`.

### Step 2: Read Translatable Batches in Context
Use `read_batch.py` (`--count 20`) to inspect translatable segments (`auto_verbatim` items are skipped automatically while adjacent preceding/following excerpts resolve cross-window pronouns):

```bash
python3 -B "$S/scripts/read_batch.py" --work /app/work/r03 --start 0 --count 20
```

Advance `--start` using `next_start` until `next_start` is `null`. Pay close attention to `must_preserve` (numbers, units, inequalities, equations, citations, negations, modal hedges) and `locked_terms_in_segment`.

### Step 3: Author Drafts in `/app/work/r03/drafts/`
Write one JSON file per batch under `/app/work/r03/drafts/001.json`, `002.json`, ... (or `/app/work/r03/translations.json` for short inputs):

```json
{
  "segments": [
    {
      "segment_id": "seg_0001_p1_b01",
      "target_text": "在 12 Hz 下仅上层发生了变化。",
      "rationale": "only 限定发生变化的层，保留 12 Hz 与上层术语。"
    }
  ],
  "glossary_additions": {"upper layer": "上层"},
  "contract_values": {}
}
```

Authoring rules:
- **Natural academic prose**: You may write clean Chinese directly (with real numbers, localized `图 1` / `表 2` / `第 3 节` / `式 (1)` references, and fluent clause merging with commas `，`) OR keep `__NUM_001__` / `__EQ_001__` / `__CIT_001__` / `__REF_001__` placeholders from `masked_text` (expanded deterministically).
- **Sentence alignment**: For multi-sentence segments where Chinese punctuation merges or reorders clauses, either write complete `target_text` or supply `sentence_targets` (one Chinese string per source sentence in source order). Never drop a trailing or contrasting clause.
- **Polarity, hedges & comparisons**: Preserve negations (`no`, `not`, `without`, `only`, `neither...nor`), comparison directions (`higher than`, `>=`, `p < 0.05`), and modal hedges (`may`, `might`, `suggests`, `appears to`) at the matching clause.
- **Terminology & abbreviations**: Follow locked `custom_glossary` equivalents strictly. For ambiguous acronyms whose expansion varies by paper, record paper-appropriate choices in `glossary_additions` or `rationale`.
- **Tables & captions**: Translate captions, headers, and descriptive table-body text cells; numeric/code cells stay `auto_verbatim` so tables preserve exact figures.
- **Contract fields & uncertainties**: Fill any custom `output_contract` fields in `contract_values` (or `/app/work/r03/answer.json` from `answer_template.json`). Mark unreadable or ambiguous passages with `"uncertain": true` and a concise `rationale`.

### Step 4: Verify & Publish `/app/output/result.json`
Run `finalize.py` after translating (and optionally mid-way after the first section) to assemble `bilingual.md`, `bilingual.html`, `zh_only.md`, `bilingual_doc.json`, run all 8 QA checks, and emit compact `/app/output/result.json`:

```bash
python3 -B "$S/scripts/finalize.py" --input /input --case /input/case.json --work /app/work/r03 --out /app/output
```

If `must_fix_count > 0`, fix the flagged `segment_id` in the corresponding `drafts/*.json` and rerun `finalize.py` (at most 2 repair rounds). Review `warnings` (`omitted` heuristic or hedge hints) against the source before finalizing.

### Step 5: Final Pre-Delivery Audit
Confirm in `/app/output/result.json`:
1. `case_id` and every `output_contract` key/type/enum match `/input/case.json`.
2. `parse_status` (`ok|partial|unverifiable|refused`) and `case_status` (`complete|incomplete|partial|refused`) honestly match `verification.passed` and document anomalies.
3. No untranslated prose gaps remain in the requested scope unless genuinely unreadable in source (`uncertainties`).

## Validation (8 Deterministic Checks in `finalize.py`)

1. `status_honesty`: `parse_status`, `case_status`, and `status` reflect true extraction & translation completeness (`refused`/`unverifiable`/`partial` never masked as `complete`).
2. `alignment_completeness`: Every segment in the requested scope has an aligned entry (`translated` or `auto_verbatim`), non-empty `source_locator` (`pdf_page`, `bbox` or line/pointer), and sentence-level spans.
3. `protected_token_fidelity`: Equations, citations (`[12]`, `et al.`), cross-references (`Table 2`/`表 2`, `Fig. 1`/`图 1`), and inequalities are preserved without fabrication or drift.
4. `numeric_fidelity`: Quantities and units (normalized: `.5` = `0.5`, `1,000` = `1000`) match source facts across prose and numeric table cells.
5. `sentence_alignment`: Multi-sentence segments stay aligned without omitting source sentences or misordering clauses (`sentence_targets` or natural Chinese comma-merged clauses).
6. `terminology_consistency`: Locked terms from `custom_glossary` and verified document-level terminology appear consistently in `target_text`.
7. `negation_and_scope_preservation`: Negations, restrictive cues (`only`, `not`, `without`, `neither`, `cannot`), and modal hedges (`may`, `might`, `suggest`) remain intact at the matching clause.
8. `placeholder_and_leakage_check`: No unexpanded placeholders (`__NUM_*__`, `__REF_*__`) or raw untranslated English body blocks leak into the delivered Chinese text, and closed/open `output_contract` requirements pass.

## Failure Modes & Recovery

| Symptom / Anomaly | Diagnosis Code | Recovery Action |
|---|---|---|
| Encrypted or corrupt PDF | `encrypted_pdf` / `corrupt_pdf` | `prepare.py` sets `parse_status="refused"`, `case_status="refused"`; do not guess text; run `finalize.py` with no drafts to publish the honest refusal. |
| Scanned PDF without text layer | `scanned_no_text` | Uses 300 DPI preprocessing + Tesseract OCR if installed; if OCR is absent, inspect saved page/crop PNGs and mark unreadable regions `uncertain: true`. |
| Garbled font mapping (`\uFFFD`/PUA/`cid`) | `garbled_font_cid` | Non-math garbled pages route to OCR fallback and set `parse_status="partial"`; TeX math-font glyphs stay isolated so clean LaTeX papers pass as `ok`. |
| Formula / chart / figure labels | `figure_text` / `complex_2d_formula` | Diagram labels (`figure_text`) and publisher footers are filtered from prose; equations stay `auto_verbatim` with crop links preserved. |
| Large numeric/metric tables | — | Numeric/code cells stay `auto_verbatim` (`rows_zh` retains exact numbers) while captions, column headers, and descriptive text cells are translated. |
| Closed schema (`additionalProperties: false`) | — | `result.json` emits strictly declared keys (`+ case_id` if permitted); full bilingual/QA artifacts stay under `/app/output/translation/`. |

## Budget & Guardrails

- **Harbor Execution Budget**: 900 seconds, 64 model requests, 16,384 tokens per response. `prepare.py` writes an early checkpoint right away so deliverables are never lost.
- **No Unbounded Placeholders**: Do not emit `__REF_001__` placeholder soup into final prose unless kept in `masked_text`; render clean natural Chinese with accurate citations and localized references.
- **Honest Status & No Fabrication**: Never report `case_status="complete"` while `must_fix` is non-empty or scoped segments remain untranslated.

## Minimal Worked Example (Synthetic Illustrative Example Only)

See [`examples/example_case.json`](examples/example_case.json), [`examples/example_draft.json`](examples/example_draft.json), and [`examples/example_result.json`](examples/example_result.json):

```bash
python3 -B scripts/prepare.py --input examples --case examples/example_case.json --work /tmp/r03_ex/work --out /tmp/r03_ex/out
python3 -B scripts/read_batch.py --work /tmp/r03_ex/work --start 0 --count 20
python3 -B scripts/finalize.py --input examples --case examples/example_case.json --work /tmp/r03_ex/work --out /tmp/r03_ex/out --translations-json examples/example_draft.json --strict
```
