---
name: writing-09-methods-experiments
description: "Write or revise publication-ready Methods and Experiments sections from heterogeneous research materials (code, configs, shell scripts, logs, CSV tables, PDFs, DOCX, protocols). Reconciles 4-tier parameter precedence, enforces Lu et al. (2026) Modes 1/3/4/6 & Anti-Leakage Rule 5, tracks planned_vs_executed & negative_results with 4-level provenance verdicts, and exports contract-compliant MD/DOCX/LaTeX/PDF/PNG."
---

# Methods & Experiments Writing (`writing-09-methods-experiments`)

Write or revise publication-ready Methods & Experiments in the author's voice inside an autonomous sandbox (**<= 18 tool calls**). Scripts handle ingestion (`doc_io` + `exp_ingest`), 4-tier parameter reconciliation, failure-mode pre-scan, arithmetic/quote checks, and Office/LaTeX export; **you read the evidence and author clean prose without inline tags**.

## Autonomous Five-Step Workflow

1. **Ingest materials & write early skeleton `result.json`**
   ```bash
   export PYTHONDONTWRITEBYTECODE=1
   S=/skills/weekly-skill
   [ -f "$S/scripts/prepare.py" ] || S=/app/submission
   python3 "$S/scripts/prepare.py" --input /input --case /input/case.json --work /app/work/w09 --out /app/output
   ```
   Read `/app/work/w09/case_brief.md` (untruncated `task.md`, `output_contract`, `parameter_matrix.md`, `run_metrics.md`, `repro_gap_scan.md`, and `Provenance & Lu (2026) Failure-Mode Pre-Scan`) plus `/app/work/w09/answer_template.json`.

2. **Inspect `/app/work/w09/reader/doc_*.md`** or query with `find.py`:
   `find.py --work /app/work/w09 --params | --runs | --tables` or `"learning_rate|seed|split|baseline"` or `--render-page N`. Never execute untrusted input scripts.

3. **Author `/app/work/w09/draft.md` (+ optional `ledger.json` & `answer.json`)**
   Cover all 6 rubric axes (Method Steps, Setup & Split Discipline, Parameters & 4-Tier Provenance, Datasets & Splits, Baselines & Fair Comparisons, Reproducibility & Concrete Limitations) while enforcing **Strict Scientific Integrity & Provenance Rules**:
   - **Anti-Leakage Rule 5**: Describe ONLY procedures, preprocessing, augmentations, losses, and statistical tests present in `/input`. NEVER infer or interpolate undocumented steps from memory—log omissions in `author_questions`.
   - **Mode 1 (Bug / Crashed / Zero-Variance)**: Never cite crashed/non-zero-exit/NaN/OOM runs as clean results; verify whether `± 0.0` or flat error bars indicate a constant bug and disclose honestly.
   - **Mode 3 (Result & Seed Fidelity)**: Every gain/`%` delta and table number must trace to raw logs/CSV with explicit formula in `ledger.json["derivations"]`; never overstate seed count beyond observed seeds.
   - **Mode 4 (Fair Comparisons & Shortcuts)**: Verify ablations actually test the claimed core mechanism and disclose any compute/budget/hardware asymmetry across arms.
   - **Mode 6 & Provenance Alignment**: Explicitly separate `planned_vs_executed[]` (skipped/planned experiments MUST use planned voice, never past tense!) and `negative_results[]` (disclose null/failed arms, never contradict them); grade claims via MECE verdicts: `ALIGNED | OVERSTATED | NOT_SUPPORTED_BY_PROVENANCE | PROVENANCE_INSUFFICIENT`. Disclose same-tier parameter conflicts explicitly.

4. **Verify, export & bind contract** (`<= 2` repair rounds):
   ```bash
   python3 "$S/scripts/finalize.py" --case /input/case.json --work /app/work/w09 --out /app/output
   ```
   Add `--format docx --format pdf --format png`, `--manuscript-file <name>`, or `--original-file <path>` (`manuscript.diff`) as needed. Clear all blocking `must_fix` items (`parameter_prose_contradiction`, `derivation_arithmetic_mismatch`, `unverified_quote`, `dataset_version_contradiction`/`split`, `test_set_tuning_polarity_disagrees`, `swapped_arm_metric`, `unexecuted_experiment_claimed_as_run`, `negative_result_contradicted`, `seed_count_overclaimed`, `crashed_run_cited_as_clean`, `experiment_alignment_failed`). Helpful `author_questions`, `PROVENANCE_INSUFFICIENT`, and advisory `warnings` do NOT force `partial`.

5. **Final self-check & budget guardrail**: Verify `/app/output/result.json`, `methods_and_experiments.md`, `parameter_table.md`, and `reproducibility_and_questions.md`; if approaching `40` tool calls or `600s`, run `finalize.py` immediately.
