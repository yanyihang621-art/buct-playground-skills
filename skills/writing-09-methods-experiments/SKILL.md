---
name: writing-09-methods-experiments
description: "Write or revise publication-ready Methods and Experiments sections from heterogeneous research materials (code, configs, shell scripts, logs, CSV tables, PDFs, DOCX, protocols). Reconciles parameter precedence, separates train/val/test protocols, verifies derived comparisons, flags concrete failure modes and author questions, and exports contract-compliant MD/DOCX/LaTeX/PDF/PNG. Use for drafting, revising, or auditing Methods and Experiments."
---

# Methods & Experiments Writing (`writing-09-methods-experiments`)

Write or revise the case's Methods and Experiments section in the author's voice, grounded strictly in supplied files. Goal: complete source indexing, chapter authoring, consistency verification, and contract-compliant delivery in **<= 18 tool calls**. Scripts handle column-aware PDF/DOCX/code/config/log ingestion, 4-tier parameter precedence reconciliation, arithmetic/quote checks, and Office/LaTeX export; **you read the evidence and write clean prose without custom inline tags**.

## Five-Step Workflow

1. **Ingest materials & write early skeleton `result.json`**
   ```bash
   export PYTHONDONTWRITEBYTECODE=1
   S=/skills/weekly-skill
   [ -f "$S/scripts/prepare.py" ] || S=/app/submission
   python3 "$S/scripts/prepare.py" --input /input --case /input/case.json --work /app/work/w09 --out /app/output
   ```
   - Read `/app/work/w09/case_brief.md` completely (untruncated `task.md`, `output_contract` tree, source inventory, `parameter_matrix.md`, `run_metrics.md`, `repro_gap_scan.md`) and `/app/work/w09/answer_template.json`.

2. **Read source readers & inspect raw artifacts**
   - Read `/app/work/w09/reader/doc_*.md`, or run targeted queries with `find.py`:
     ```bash
     python3 "$S/scripts/find.py" --work /app/work/w09 --params
     python3 "$S/scripts/find.py" --work /app/work/w09 --runs
     python3 "$S/scripts/find.py" --work /app/work/w09 --tables
     python3 "$S/scripts/find.py" --work /app/work/w09 "learning_rate|seed|split|baseline"
     ```
   - For ambiguous PDF tables or figures, render the original page via `find.py --doc doc_01 --render-page N --out-png /app/work/w09/pN.png`. Never execute input scripts or guess missing numbers.

3. **Author `/app/work/w09/draft.md` (+ optional `ledger.json` & `answer.json`)**
   - Write clean publication-ready prose in `/app/work/w09/draft.md` (no special inline markup!). Match the task's language, section structure, and target venue. Cover all six rubric dimensions (or explicitly note any task-scoped exclusions):
     1. *Executable Method Steps*: Ordered pipeline specifying each step's input, operation, selection criteria, and output.
     2. *Experimental Setup & Split Discipline*: Separate training/preparation, validation/calibration, and held-out test/assay protocols; specify software, hardware/instruments, seeds, and independent repeats vs technical replicates. Use planned voice if materials only cover a protocol design.
     3. *Parameters & Provenance*: Align prose values with `parameter_matrix.md` across `code_default < config < cli_override < run_log`. When a same-tier conflict exists, disclose both values, locators, and impact explicitly instead of silently picking one.
     4. *Datasets & Splits*: State dataset name, version/batch, sample size, inclusion/exclusion, preprocessing, split ratios, and subset roles.
     5. *Baselines & Fair Comparisons*: State comparator versions, whether budgets/hardware/preprocessing match, metric direction, and statistical vs descriptive claims. Put derived deltas/percentage changes in `ledger.json["derivations"]` with explicit formulas.
     6. *Reproducibility & Concrete Limitations*: Provide commands/access paths and point limitations to specific failure modes in this setup (avoid generic clichés).
   - Optionally write `/app/work/w09/ledger.json` (format in `ledger_template.json`) with `claim_evidence` (`quote`, `anchor`, `doc_id`), `derivations` (`field`, `value`, `formula`), `author_questions` (concrete gaps), `limitations`, `change_records`, and `artifact_names`. If `output_contract` defines custom fields, populate `/app/work/w09/answer.json`.

4. **Verify, export & align contract** (<= 2 repair rounds)
   ```bash
   python3 "$S/scripts/finalize.py" --case /input/case.json --work /app/work/w09 --out /app/output
   ```
   - Add `--format docx --format pdf --format png` if Office/rendered deliverables are requested, `--manuscript-file <name.md>` for exact filenames, or `--original-file <path>` when revising an existing draft (produces `manuscript.diff`).
   - Clear all blocking `must_fix` items (`parameter_prose_contradiction`, `derivation_arithmetic_mismatch`, `unverified_quote`, `dataset_version_contradiction`, `dataset_split_contradiction`, `test_set_tuning_polarity_disagrees`, `swapped_arm_metric`, `contract` errors). Helpful `author_questions` and advisory `warnings` do NOT force `partial`.

5. **Final self-check & budget guardrail**
   - Inspect `/app/output/result.json`, `/app/output/methods_and_experiments.md`, `/app/output/parameter_table.md`, `/app/output/reproducibility_and_questions.md`, and any rendered `.pdf`/`.png` preview.
   - **Budget guardrail**: If approaching 40 tool calls or 600s elapsed, run `finalize.py` immediately so `/app/output/result.json` delivers a valid, source-grounded result.
