# writing-09-methods-experiments

Methods and Experiments writing & reproducibility audit Skill for `product-arena-05-64faa4a2` (方法与实验章节写作).

## Architecture (v6)

1. **`scripts/prepare.py`**: Passively ingests heterogeneous experimental materials (`.pdf` via column-aware `parse_pdf.py`, `.docx`, `.yaml`/`.yml`/`.json`/`.toml`, `.py` AST constants & `argparse` defaults, `.sh`/`.bash` CLI flags, `.log`, `.csv`/`.tsv`/`.jsonl`, `.md`/`.tex`, and inline `case.json`); reconciles 4-tier parameter precedence (`code_default < config < cli_override < run_log` via `param_matrix.py`); extracts run/baseline metrics and reproducibility pre-scan; writes `/app/work/w09/case_brief.md` (untruncated), `reader/*.md`, `answer_template.json`, and an immediate contract-compliant skeleton `/app/output/result.json`.
2. **`scripts/find.py`**: Targeted search over indexed passages, parameter provenance matrix (`--params`), run metrics (`--runs`), tables (`--tables`), or rendered PDF pages (`--render-page`).
3. **`scripts/finalize.py`**: Verifies clean Agent-authored `/app/work/w09/draft.md` + optional `ledger.json` & `answer.json` against source evidence (`verify_methods.py`: parameter prose contradictions with SI-unit & scientific notation equivalence, safe AST `derivations` arithmetic checks, `IndexStore` quote relocation, dataset version/split checks, test-set leakage & negation fidelity, swapped arm metrics), exports MD/DOCX/LaTeX/PDF/PNG + `parameter_table.md` + `reproducibility_and_questions.md`, and binds `/app/output/result.json` cleanly to closed or open `output_contract` schemas.

## Quick Local Run (Example)

```bash
export PYTHONDONTWRITEBYTECODE=1
python3 scripts/prepare.py --input examples/materials --case examples/example_case.json --work /tmp/w09_work --out /tmp/w09_out
python3 scripts/finalize.py --case examples/example_case.json --work /tmp/w09_work --out /tmp/w09_out --draft examples/example_draft.md --ledger examples/example_ledger.json
```
