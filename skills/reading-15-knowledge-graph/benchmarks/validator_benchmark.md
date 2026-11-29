# Reading 15 Local Validator & Real-Paper Verification Benchmark

> **Disclaimer**: All metrics below are from local synthetic test suites and local published-paper dogfooding. They are **not** official Bohrium platform scores.

## 1. Self-Test Suite (`scripts/self_test.py`, 9/9 Passed)

| Suite | Scope Verified | Outcome |
|---|---|---|
| `t1_revised_manifest` | Harbor revised manifest (`corpus-manifest.json`, `primary-material.json`, `secondary-material.json`, `secondary-publisher.xml`), competing `AP` definitions, `MaterialInstance` split via `instance_of`, `pdf_page=null`, GraphML XML round-trip, PNG preview, 12+ replayable queries (`relation_evidence_probe` forward=1 / reverse=0, `cross_paper_comparison`, `path_search`) | **Pass** |
| `t2_order_invariance` | Reversed manifest order produces identical `do_not_merge_records` and abbreviation isolation | **Pass** |
| `t3_multiformat_dedup` | Same-paper JSON + Markdown deduplicated (`paper_count=1`, `duplicate_formats_skipped=1`) | **Pass** |
| `t4_incremental_and_conflict` | `--base-kg` incremental update preserves 100% of prior `node_id`s and flags cross-paper predicate contradiction | **Pass** |
| `t5_closed_contract` | Closed `output_contract` (`additionalProperties: false`, `status.enum`, `answer.json` override, immunity to empty placeholder arrays overwriting KG arrays) with 0 contract issues | **Pass** |
| `t6_fault_injection` | Fabricated quote (`unverified_quote` blocker), unit mismatch `450 nm` vs `450 um` (`unit_mismatch`), dropped hedge (`hedge_dropped`), encrypted PDF (`status="unable"`) | **4/4 Caught** |
| `t7_worked_example` | End-to-end execution of `examples/example_case.json` + `examples/example_kg_draft.json` | **Pass** |
| `t8_flexible_schema_and_status` | Alias fields (`type` vs `entity_type`, nested `evidence[].anchor`) & non-blocking `scope_note` uncertainty preserve `status="success"` | **Pass** |
| `t9_type_unification_and_manifest_pairing` | Non-default `corpus-manifest.json` IDs (`primary`/`secondary` without explicit `file` field) + `material.json` dedup, cross-paper `Model`/`Method` unification without duplicate `Concept` node, Concept/Instance `entity_neighborhood`, and grounded `question`/`answer_summary` | **Pass** |

## 2. `skill-creator` Local A/B Evaluation (`iteration-1`: v5 vs v4 `122418` Snapshot)

- **Eval Suite**: 3 local benchmark cases executed in parallel (`eval-1`: revised JATS/JSON manifest + closed contract; `eval-2`: real published `N19-1423.pdf` + `ba2016-layer-normalization.pdf`; `eval-3`: incremental `--base-kg` contradiction update).
- **Local Benchmark Pass Rate**: `old_skill` (v4 `122418` snapshot) **68.9%** (`eval-1`: 4/6, `eval-2`: 3/5, `eval-3`: 4/5) vs `with_skill` (v5) **100.0%** (`eval-1`: 6/6, `eval-2`: 5/5, `eval-3`: 5/5).
- **Execution Efficiency**: Mean wall time `142.3s -> 135.0s`; `eval-3` tool calls dropped from `26` to `16` (`-38%`).
- **Real PDF Output Metrics (`eval-2` v5)**: 55 verified nodes, 55 substantive edges (`61` total incl. `instance_of`), 13 replayable queries with `question` & `answer_summary`, `must_fix: []`, valid GraphML XML, enriched `kg_report.md` tables, and `graph_preview.png`.
