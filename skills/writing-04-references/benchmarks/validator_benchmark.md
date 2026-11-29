# Writing 04 Deterministic Local Benchmark (`v5`)

> **Scope notice**: All metrics below were measured locally using deterministic self-tests and real-PDF CLI dogfooding (`scripts/self_test.py` and end-to-end CLI runs). They verify local pipeline behavior and do not represent official competition leaderboard scores.

## 1. Self-Test Suite (`scripts/self_test.py --compare-baseline`)

Executed after final parser and formatter edits: **8 / 8 suites passed** (`all_passed: true`, exit code `0`).

| Suite | Scope Verified | Result |
| :--- | :--- | :--- |
| `t1_multi_source_bilingual_dedup` | Multi-source BibTeX/RIS/plain-text + bilingual CJK/EN deduplication (`5 raw -> 3 canonical`) | Passed |
| `t2_all_11_styles` | Formatting across all 12 style IDs (`gbt7714`, `gbt7714_ay`, `apa7`, `ieee`, `nature`, `vancouver`, `acs`, `chicago`, `harvard`, `footnote`, `bibtex`, `ris`) | Passed |
| `t3_non_citation_brackets_partial_sync` | Preserves non-citation brackets (`[0, 1]`, `arr[2]`, `[2024]`) and keeps partial sync without full rollback | Passed |
| `t4_direct_edit_closed_contract` | Direct draft edit -> `finalize.py` closed JSON Schema projection (`status: "success"`) | Passed |
| `t5_docx_apa_export` | Editable `.docx` APA 7 export + PDF/PNG preview rendering | Passed |
| `t6_tex_project_compile` | LaTeX manuscript `\cite{}` synchronization and bibliography emission | Passed |
| `t7_negative_qa_tests` | Rejects numbering gaps, dangling refs, fake DOIs, unlocated quotes, reviewed mismatches, placeholder leaks, and flags lexical warnings | Passed (`7 / 7`) |
| `t8_worked_example` | End-to-end worked fixture (`examples/example_case.json`) | Passed |

- **Baseline comparison**: Original input contained `4` unformatted keyed tags; synchronized output resolved all `4` tags (`output_keyed_tags: 0`, `observed_change: true`).

## 2. End-to-End CLI Dogfooding (`prepare.py -> find.py -> finalize.py --docx`)

- **Fixture**: Real 2-column arXiv/ACL PDFs (`bert.pdf` + `layernorm.pdf`) + duplicate BibTeX entries + unescaped interval/array brackets + numeric `[7]` reference + closed `output_contract` requiring `revised_manuscript`, `bibliography`, `claim_evidence`, `editable_docx`.
- **Outcome**: `status: "success"`, `sync_status: "ok"`, `case_status: "complete"`, `must_fix_count: 0`, `warnings_count: 0`.
- **Verified**: Non-citation `[0, 1]`, `arr[2]`, `[2024]` preserved; `[7]` and `[@ba2016_ln]` synced to `[1]` and `[2]`; `layernorm.pdf` exact quote located on page 1; BibTeX `--` page dashes normalized (`4171-4186`) without duplicated conference year; `.docx` and multi-page preview rendered cleanly.
