# Validator & Pipeline Benchmark (`writing-09-methods-experiments` v6)

> **Scope note**: All metrics below were measured locally on synthetic regression suites, worked examples, and real-paper PDF + companion code/config/log dogfood runs. They verify deterministic ingestion, parameter reconciliation, arithmetic/quote checks, and schema alignment—not platform evaluation scores.

## 1. Self-Test Suite (`scripts/self_test.py`)

- **Result**: `9 / 9` test groups passed (`all_passed: true`).
  1. `test_1_ml_repo_4tier_precedence`: Reconciles `train.py` `argparse` default (`1e-3`) < `configs/base.yaml` (`1e-4`) < `scripts/run.sh` CLI override (`5e-5`) == `logs/train.log` (`5e-5`), verifies `status = success` even with active `author_questions`.
  2. `test_2_same_tier_conflict_detection`: Flags same-tier `configs/main.yaml` vs `configs/alt.yaml` conflict while keeping `run_a.log` / `run_b.log` run-scoped values separate (`conflicts = 1`).
  3. `test_3_wetlab_protocol_no_ml_seeds`: Wet-lab chemical synthesis protocol (SI temperature conversion `80 °C == 353.15 K`, `2 h == 120 min`) passes cleanly with `status = success` and zero false ML-seed failures.
  4. `test_4_revision_manuscript_diff`: Generates unified `manuscript.diff` against original draft.
  5. `test_5_twocol_pdf_and_quote_relocation`: Column-aware 2-column PDF reading order + `IndexStore` automatic relocation of a mismatched anchor.
  6. `test_6_adversarial_fault_injections`: `8 / 8` faults caught (`parameter_prose_contradiction`, `derivation_arithmetic_mismatch`, `unverified_quote`, `dataset_version_contradiction`, `dataset_split_contradiction`, `test_set_tuning_polarity_disagrees`, `swapped_arm_metric`, `source_statement_negation_reversed`).
  7. `test_7_closed_and_open_contracts`: Closed `additionalProperties: false` schema + nested closed `parameters` (`param`/`value`/`file`) projection + `methods_report.json` sidecar + custom `answer.json`.
  8. `test_8_docx_export`: Exports `methods_and_experiments.docx` with Markdown table conversion.
  9. `test_9_empty_unable_graceful`: Empty input returns honest `status: unable`.

## 2. Worked Example & Real-Paper Dogfood

- **Worked Example** (`examples/example_case.json`): `pass = true`, `status = success`, `must_fix = []`, `warnings_count = 0`, `parameter_prose_consistency = 1.0`.
- **Dogfood — Real 14-Page `ba2016_layernorm.pdf` + Companion Experiment Repo (`src/train.py`, `configs/train.yaml`, `run.sh`, `results.csv`)**: `prepare = 3.216s`, `finalize = 0.057s`, `table3_found_in_pdf = true` (`0.298`, `0.277`, `0.270`), `parameter_prose_consistency = 1.0`, safe AST derivation `0.277 - 0.298 = -0.021` verified, `must_fix = []`, `warnings_count = 0`, `status = success`.
