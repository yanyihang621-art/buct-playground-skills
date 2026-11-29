# Writing 04 Deterministic Local Benchmark (`v7`)

> **Scope notice**: All metrics below were measured locally using deterministic self-tests and real-PDF CLI dogfooding (`scripts/self_test.py` and end-to-end CLI runs). They verify local pipeline behavior and do not represent official competition leaderboard scores.

## 1. Package Footprint & Hygiene (`v7`)

- **Files**: `30` files (`SKILL.md`: `38` lines), `391,762` bytes total (UTF-8 LF, zero `__pycache__`, zero CRLF).
- Consolidated `apa_delivery.py` into `scripts/editable_manuscript.py` and `author_date.py` into `scripts/sync_manuscript_citations.py`.

## 2. Self-Test Suite (`scripts/self_test.py --compare-baseline`)

Executed after final v7 refactoring: **10 / 10 suites passed** (`all_passed: true`, exit code `0`).

| Suite | Scope Verified | Result |
| :--- | :--- | :--- |
| `t1_multi_source_bilingual_dedup` | Multi-source BibTeX/RIS/EndNote + bilingual CJK/EN deduplication (`5 raw -> 3 canonical`) | Passed |
| `t2_all_11_styles` | Formatting & sync across all 12 style IDs (`gbt7714`, `gbt7714_ay`, `apa7`, `ieee`, `nature`, `vancouver`, `acs`, `chicago`, `harvard`, `footnote`, `bibtex`, `ris`) | Passed |
| `t3_non_citation_brackets_partial_sync` | Preserves non-citation brackets (`[0, 1]`, `arr[2]`, `[2024]`) and partial sync without rollback | Passed |
| `t4_direct_edit_closed_contract` | Direct draft edit -> `finalize.py` closed JSON Schema projection (`status: "success"`) | Passed |
| `t5_docx_apa_export` | Editable `.docx` APA 7 export + PDF/PNG preview rendering | Passed |
| `t6_tex_project_compile` | LaTeX manuscript `\cite{}` synchronization and bibliography emission | Passed |
| `t7_negative_qa_tests` | Rejects numbering gaps, dangling refs, fake DOIs, unlocated quotes, reviewed mismatches, placeholder leaks | Passed (`7 / 7`) |
| `t8_worked_example` | End-to-end worked fixture (`examples/example_case.json`) | Passed |
| `t9_ars_adversarial_cases` | D4-c uncited 3-cond + 4-layer guard, CJK/EN APA 7, same-year disambiguation, secondary citations (`as cited in`), retraction blocking vs EoC advisory, overclaiming drift, 6-state provenance, fail-closed `block_patches` | Passed (`4 / 4` clusters) |
| `t10_v7_library_only_and_resilience` | Library-only mode (`status: "success"`, `citation_audit_report.md`), alias-key & punctuation tolerance in `claim_reviews`, honest `insufficient_evidence` & no-candidate quantitative claim advisory routing, surname-initial plain parser (`Smith, J. A. Title...`), bold `**References**`, `[1]–[3]` ranges, Unicode superscript `¹` vs `10² m²` unit guard, `## Appendix` placement preservation | Passed (`4 / 4` clusters) |

- **Baseline comparison**: Original input contained `4` unformatted keyed tags; synchronized output resolved all `4` tags (`output_keyed_tags: 0`, `observed_change: true`).

## 3. End-to-End CLI Dogfooding (`prepare.py -> find.py -> finalize.py --docx`)

- **Fixture**: Real 2-column arXiv/ACL PDFs (`bert.pdf` + `layernorm.pdf` via column-aware `pdf_reader.py`) + duplicate BibTeX entries + interval/array brackets + numeric `[7]` + closed `output_contract`.
- **Outcome**: `status: "success"`, `sync_status: "ok"`, `case_status: "complete"`, `must_fix_count: 0`, `warnings_count: 0`, plus generated `/app/output/citation_audit_report.md` (`1,534` bytes).
