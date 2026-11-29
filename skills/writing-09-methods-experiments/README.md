# Methods & Experiments Writing (`writing-09-methods-experiments`)

Lean, autonomous-sandbox skill for drafting, revising, and integrity-auditing Methods and Experiments sections from heterogeneous research materials.

## Core Modules

1. **`scripts/prepare.py`**: Passively ingests code (`.py` AST `argparse` & constants), shell scripts (`.sh`), configs (`.yaml`/`.json`/`.toml`), logs, CSV/TSV/JSONL, DOCX, and column-aware PDFs (via lightweight `scripts/doc_io.py`); reconciles 4-tier parameter precedence (`code_default < config < cli_override < run_log`); runs Lu et al. (2026) failure-mode & provenance pre-scans (`scan_failure_modes_and_provenance`); writes untruncated `case_brief.md`, `reader/doc_*.md`, `answer_template.json`, and early skeleton `/app/output/result.json`.
2. **`scripts/find.py`**: Targeted lookup over indexed materials, `parameter_matrix.md`, `run_metrics.md`, tables, and PDF page renders.
3. **`scripts/finalize.py`**: Verifies parameter/dataset/split/derivation/quote/negation/swapped-arm invariants plus Modes 1/3/4/6 (`unexecuted_experiment_claimed_as_run`, `negative_result_contradicted`, `seed_count_overclaimed`, `crashed_run_cited_as_clean`), 4-level alignment verdicts, and Anti-Leakage Rule 5 (`verify_methods.py`); exports MD/DOCX/LaTeX/PDF/PNG/`manuscript.diff`; aligns `/app/output/result.json`.

## Verification

```powershell
$env:PYTHONDONTWRITEBYTECODE = "1"
python scripts/self_test.py
```
