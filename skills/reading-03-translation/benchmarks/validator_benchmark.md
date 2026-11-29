# Local Validation & Baseline Comparison (`reading-03-translation`)

> **Disclaimer**: All measurements below come from local synthetic fixtures (`scripts/self_test.py`) run for engineering regression testing. They do not represent official hidden test cases or competition scores.

## 1. Synthetic Regression Suite (`scripts/self_test.py --compare-baseline`)

- **Command**: `PYTHONDONTWRITEBYTECODE=1 python3 -B scripts/self_test.py --out-dir ../r03-selftest --compare-baseline`
- **Result**: `all_passed: true` (all 5 fixture suites + 3 semantic/localization regression groups passing)

| Suite / Group | Focus | Observed Result |
|---|---|---|
| `t1_bilingual_catalysis` | Domain catalysis paper, locked terms (`6`), formula retention (`1` verbatim), 4 negative fault injections (dropped formula, term drift, dropped negation, dropped segment) | `passed: true`, `10` translated / `1` verbatim (`9` sentence pairs), `4/4` negative fault tests caught |
| `t2_multi_page_long` | Cross-page 3-page layout order, section scopes, multi-page coherence, `8` locked terms | `passed: true`, `pages_covered: [1, 2, 3]`, `7/7` translated, `uncertainty_count: 0` |
| `t3_tables_and_regions` | Structured tables (`1` mapped), regional descriptors, `2` locked terms | `passed: true`, `7/7` translated, `protected_token_fidelity: 1.0` |
| `t4a_encrypted_refusal` | Encrypted PDF refusal without guessing | `passed: true`, `status: "refused"` |
| `t4b_scanned_partial` | Scanned image-only PDF honest uncertainty reporting | `passed: true`, `status: "partial"`, `uncertainties: 3` |
| `semantic_regressions` | Scope limit & missing paragraph report, English copy rejection, wrong-clause negation, `12 Hz` unit drift, invented quantity, lost modality | `10/10` booleans `true` |
| `sentence_and_table_regressions` | Multi-sentence character spans, omitted tail detection, swapped N/S quantities, untranslated table cell, clause join via `sentence_targets` | `7/7` booleans `true` |
| `clean_localization_and_contracts` | Numeric cell `auto_verbatim` compaction + `rows_zh` preservation, localized cross-refs & Chinese comma clause merging, closed schema + `contract_values` via `prepare.py` -> `finalize.py` | `5/5` booleans `true` |

## 2. Source-Copy Control Baseline vs Authored Translation (`t1`)

| Metric | Source-Copy Control | Authored Skill Output |
|---|---:|---:|
| `translated_count` | `0 / 11` | `10 / 11` (+`1` verbatim) |
| `alignment_completeness` | `0.0` | `1.0` |
| `protected_token_fidelity` | `0.0` | `1.0` |
| `terminology_consistency` | `0.0` | `1.0` |
| `negation_preservation` | `0.0` | `1.0` |
| `passed` | `false` | `true` (`skill_wins: true`) |
