# Validator & Pipeline Benchmark (`writing-02-polishing` v5)

> **Scope note**: All metrics below were measured locally on synthetic regression suites, worked examples, and real-paper PDF/DOCX dogfood runs. They verify deterministic ingestion, invariant checking, and schema alignment—not platform evaluation scores.

## 1. Self-Test Suite (`scripts/self_test.py`)

- **Result**: `8 / 8` test groups passed (`all_passed: true`).
  1. `test_1_sparse_edits_and_early_skeleton`: Sparse `edits.json` (unmentioned prose defaults cleanly to unchanged), Markdown divider rows protected as `structural`, early skeleton `result.json` written during `prepare.py`, `edited_count = 1`, `must_fix = []`.
  2. `test_2_zero_false_positive_benign_polishing`: Accepts benign `(Table 1)` fronting, `"More and more" -> "An increasing number of"`, `"can make better" -> "improve"`, `"due to the fact that" -> "because"`, Chinese `"不仅...而且..."`, singular/plural acronym `"SVM"`, and `uncertain: true` author queries without triggering false `must_fix` or `partial` status (`must_fix = 0`, `status = success`).
  3. `test_3_adversarial_fault_injections`: `8 / 8` adversarial faults caught (`protected_items_changed` on number & citation mutations, `paired_entities_swapped_at_unchanged_values` on `respectively` swap, `claim_strength_or_relation_changed` on correlation-to-causation & tentative-to-absolute escalations, `polarity_reversed_or_dropped`, `noncanonical_variant` on custom glossary, and `changed_sentence_needs_specific_type_and_rationale` on generic `"polish"`).
  4. `test_4_direct_polished_draft_mode`: Full `polished_draft.md` alignment (`edited_count = 1`, `must_fix = []`).
  5. `test_5_bilingual_and_translation_fact_check`: Bilingual alignment passes on faithful EN-ZH translation and rejects `350 K -> 450 K` translation drift (`translation_numeric_values`).
  6. `test_6_closed_contract_and_artifact_names`: Closed `additionalProperties: false` schema + nested closed `revision_log` (`before`/`after`/`reason`) projection + `polish_audit.json` sidecar + custom `artifact_names`.
  7. `test_7_docx_patching_and_pdf_fallback`: Run-level OOXML `.docx` patching + PDF/PNG preview export (`polished_manuscript.docx` = `36,647` bytes).
  8. `test_8_two_column_pdf_and_empty_input`: Column-aware 2-column PDF reading order preserved and empty input returns honest `status: unable`.

## 2. Worked Example & Real-Paper Dogfood

- **Worked Example** (`examples/example_case.json`): `pass = true`, `status = success`, `edited_count = 1`, `must_fix = []`, `warnings_count = 0`.
- **Dogfood (a) — Bilingual DOCX + Drift + Chinglish**: `rc = 0`, `elapsed = 5.583s`, `drift_detected = 2` (`hyper-parameter`/`hyperparameter` and `modeling`/`modelling`), `cleared_language_flags = 1`, `token_invariance = 1.0`, `must_fix = []`, `warnings_count = 0`, `polished_manuscript.docx` generated.
- **Dogfood (b) — Real 16-Page 2-Column PDF (`devlin2019_bert.pdf`)**: `elapsed = 4.449s`, `spans = 897` (`860` prose), `reading_order_ok = true` (`Abstract < Introduction < Related Work`).
