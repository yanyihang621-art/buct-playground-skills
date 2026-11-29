# Local Validation & Baseline Comparison (`reading-01-doc-parsing`)

> **Disclaimer**: All measurements below come from local synthetic fixtures (`scripts/self_test.py`) and public research PDFs run locally for engineering regression testing. They do not represent official hidden test cases or competition scores.

## 1. Synthetic Regression Suite (`scripts/self_test.py --compare-baseline`)

- **Command**: `PYTHONDONTWRITEBYTECODE=1 python3 -B scripts/self_test.py --out-dir ../r01-selftest --compare-baseline`
- **Result**: `all_passed: true` (`8/8` suites passing, including `5/5` fault-injection gates in `t6`)

| Suite | Focus | Observed Result |
|---|---|---|
| `t1_two_column_paper` | XY-cut 2-col reading order, header/footer/marginalia/footnote isolation, dehyphenation, `_{}`/`^{}` & Symbol Greek, citations, provenance | `pass: true`, 20 blocks, provenance `42/42` (`1.0`), `pypdf` recall `0.9643`, `status: "success"` |
| `t2_complex_tables` | `booktabs` + `cmidrule` 3-line multi-header (`Metrics / Precision\|Recall\|F1`), cross-page merge, image table crop | `pass: true`, 3 tables, `colspan="3"` HTML, `Table 2` merged `[1, 2]` (4 rows), `Table 3` cropped & `status: "partial"` |
| `t3a_encrypted` | AES-256 encrypted PDF refusal | `pass: true`, `status: "refused"` |
| `t3b_scanned` | Image-only scanned PDF handling | `pass: true`, `page_type: "scanned_no_text"`, `status: "unverifiable"` |
| `t3c_garbled_and_disordered` | `\uFFFD`/PUA/`(cid:*)` garbled glyphs + non-monotonic printed pages (`3, 5, 4`) | `pass: true`, `["disordered_page_numbers", "garbled_font_cid"]`, `status: "partial"` |
| `t4_table_boundaries_and_sources` | Page-bottom/top continuations, unit case sensitivity (`mW` vs `MW`), multi-source isolation, live `--readback`, closed schema | `pass: true`, `page_2_cell_readback: "92.7"`, `wrong_unit_hits: 0`, closed keys `["answer", "case_id", "status"]` |
| `t5_dehyphen_and_arxiv_stamp` | Vocab-aware dehyphenation (`re-sult` -> `result` while keeping `fine-tuned`/`task-specific`), vertical arXiv stamp exclusion, publisher footer isolation | `pass: true`, `title: "Accurate Scientific Layout Parsing"`, `headers_footers: 1` |
| `t6_answer_verification_gates` | Early `incomplete` checkpoint -> 7-check `finalize.py` -> 5 negative fault injections (forged quote, `mW`/`MW`, wrong table quadruple, unfilled required field, closed schema) | `pass: true`, all 5 negative gates caught (`must_fix_count == 1`), clean digital PDF reaches `case_status: "complete"` / `status: "success"` |

## 2. Raw Single-Stream Baseline vs Skill (`t1` & `t2`)

- **Header/footer leaks into body**: Raw `fitz.get_text("text")` = `2` -> Skill = `0`
- **Subscript/superscript structure**: Raw = `false` -> Skill = `true` (`H_{2}O`, `Fe^{3+}`, `10^{-3}`)
- **Block provenance `bbox`**: Raw = `0` -> Skill = `20`
- **Structured tables**: Raw = `0` -> Skill = `3` (with multi-level `col_paths`, cross-page merge, image-table crop)
