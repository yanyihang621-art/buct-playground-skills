# Writing 02 Validation & Benchmark Summary

- **v6 Slim Architecture**: Removed 8 Reading-track PDF/OCR/table modules (`33 -> 25` files), replaced by standalone `scripts/pdf_reader.py`.
- **Self-test Suite (`scripts/self_test.py`)**: **12/12 automated tests passed** covering:
  1. Sparse `edits.json` + early skeleton `result.json` + Markdown table divider guard
  2. Benign academic polishing (`(Table 1)`, `[3]`, `不仅`, `due to the fact that -> because`, singular/plural acronyms) with 0 false positives
  3. 8 adversarial fault injections (number change, dropped citation, swapped `respectively`, correlational->causal, tentative->absolute, polarity flip, locked glossary variant, generic rationale)
  4. Direct `polished_draft.md` mode
  5. Bilingual alignment & translation numeric/unit invariance
  6. Closed `additionalProperties: false` schema projection + custom `artifact_names`
  7. Run-level OOXML DOCX patching
  8. 2-column PDF reading-order preservation & empty-input `unable` handling
  9. 6-rung bidirectional claim-strength ladder (`predicts -> associated with`, modal hedge drop, same-rung `affects -> influences`)
  10. 3-class protected hedging phrases (epistemic/reflexivity/temporal), discipline exemptions (`robust estimator`, `ecological landscape`, `paradigm shift`), & synonym cycling advisory check
  11. Fold-before-split numeric/citation conservation (`0.58-0.92`, `β = -0.45`, `6.02e23`, `共612名`, `Model-A7` exclusion, `Smith (2020) -> Jones (2020)`, ReDoS `< 0.1s`)
  12. Scoped acronym lifecycle (`abstract_en`/`abstract_zh`/`body`, bilingual `全称（English, ABBR）`, exemptions for `H2O`, `CO2`, `Table IV`, `stage IIIB`, `SD`, `CI`)
