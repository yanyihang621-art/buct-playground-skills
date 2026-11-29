# Writing 09 Validation & Benchmark Summary

- **v7 Slim & Rigorous Architecture**: Removed 9 bloated Reading-track PDF/OCR/table modules (`37 -> 29` files), replaced by standalone `scripts/doc_io.py`.
- **Self-test Suite (`scripts/self_test.py`)**: **12/12 automated tests passed** covering:
  1. ML repository 4-tier parameter precedence (`code_default < config < cli_override < run_log`) + `author_questions` preserving `status="success"`
  2. Same-tier conflict detection vs scoped run isolation
  3. Wet-lab synthesis protocol (no ML seeds required, unit conversion `80 °C == 353.15 K`, `120 min == 2 h`)
  4. Revision mode & `manuscript.diff`
  5. 2-column PDF ingestion & `IndexStore` quote relocation
  6. 8 adversarial core fault injections (parameter contradiction, derivation arithmetic mismatch, unverified quote, dataset version, split ratio, test-set tuning leakage, swapped arm metrics, reversed negation)
  7. Closed `additionalProperties: false` schema projection & open contracts
  8. DOCX table export
  9. Empty/unreadable input graceful `unable` status
  10. Lu et al. (2026) Mode 1 (crashed run cited as clean blocks + zero-variance advisory warning) & Mode 3 (seed-count overclaim `OVERSTATED` blocks)
  11. Mode 6 (`executed: false` skipped run claimed in past tense blocks + Anti-Leakage Rule 5 `Mixup`/`SMOTE` advisory warning) & clean planned-voice protocol pass
  12. `negative_results[]` contradiction blocks, disclosure advisory visibility, & 4-level alignment verdicts (`OVERSTATED` / `NOT_SUPPORTED_BY_PROVENANCE` block; `PROVENANCE_INSUFFICIENT` non-blocking)
