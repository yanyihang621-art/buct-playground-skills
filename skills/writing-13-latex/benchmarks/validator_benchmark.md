# Writing 13 Deterministic Local Benchmark (`v7`)

> **Scope notice**: All metrics below were measured locally using real MiKTeX builds (`scripts/self_test.py` and end-to-end CLI runs). They verify local pipeline behavior and do not represent official competition leaderboard scores.

## 1. Self-Test Suite (`scripts/self_test.py --compare-baseline`)

Executed after final v7 refactoring (lightweight `pdf_reader.py`, module consolidation, and ARS-inspired guards): **11 / 11 suites passed** (`all_passed: true`, exit code `0`).

| Suite | Scope Verified | Result |
| :--- | :--- | :--- |
| `l1_clean_bibtex_repro` | Clean `pdflatex + bibtex` build + clean-directory reproduction check + preview PNGs | Passed |
| `l2_broken_tex_repair` | Broken TeX repair (`8` initial errors -> `0` final errors, compiled PDF + previews) | Passed |
| `l3_xelatex_unicode` | `xelatex` Unicode & font probing (`fc-list` / `kpsewhich`) | Passed |
| `l4_missing_cls_honest_failure` | Missing custom `.cls` reports honest `unable`/`failed` status with `uncertainties` | Passed |
| `l5_non_adjacent_pdf_row` | `pdf_row` matches non-adjacent visual table columns and rejects swapped rows | Passed |
| `l6_log_stack_biber_blg` | TeX open-file stack tracking (`sections/methods.tex`), undefined ref/Overfull detection, Biber `.blg` errors | Passed |
| `l7_wide_table_clipping` | Detects `page_boundary_clipped` on 10-col overflow table and confirms clean `checked` after `tabularx` | Passed |
| `l8_closed_contract_status_enum` | Closed JSON Schema `status` enum `["success", "partial", "failed"]` (`3 / 3` cases) | Passed |
| `l9_nested_idempotent_prepare` | Nested `paper/main.tex` in spaced directory; re-running `prepare.py` preserves edits | Passed |
| `l10_worked_example_placeholders` | Worked example passes; template placeholders (`Your Paper Title`, `[INSERT RESULTS HERE]`) blocked | Passed |
| `l11_ars_latex_guards_and_diff_preservation` | Advisory lints (`apa7_man_raggedright`, `xurl_before_hyperref`, `natbib_biblatex_mismatch`, `longtable_tabcolsep_overflow`), 6-state provenance separation (`verified_exact_match` vs `source_missing` non-blocking), and `diff_integrity` (`untouched_files_preserved: 3/4`) | Passed |

- **Baseline comparison**: Original broken fixture had `8` compile errors; skill pipeline resolved to `0` final errors (`compiled_after_fix: true`, `png_visual_audit: true`, `skill_wins: true`).

## 2. End-to-End CLI Dogfooding (`prepare.py -> find.py -> compile_check.py -> finalize.py --verify-repro`)

- **Scenario A (Multi-file LaTeX Repair + BibTeX)**: Fixed unescaped `%`, wrong `\ref`, wide table overflow, and `hyperref` order across `main.tex` + `sections/table_sec.tex`. `initial_error_count: 3 -> final_error_count: 0`, `passes_count: 4`, `layout_clipped_pages: []`, `must_fix_count: 0`, `status: "success"`.
- **Scenario B (CSV Migration + Closed Schema)**: Migrated `data.csv` into LaTeX table (`main.tex`), verified non-adjacent `pdf_row` alignment and clean reproduction (`passes_count: 2`, `must_fix_count: 0`), and projected `result.json` to `["case_id", "status", "main_tex", "output_pdf"]` with `status: "success"`.
