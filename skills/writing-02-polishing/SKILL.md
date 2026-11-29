---
name: writing-02-polishing
description: "Polish academic manuscripts, abstracts, grant proposals, or reviewer responses in English or Chinese while preserving exact numbers, units, 6-rung claim-strength, 3-class protected hedges, citations, and scoped terminology/acronym consistency. Use when asked to polish, copyedit, tighten, or bilingually align scholarly drafts. Do NOT rewrite manuscripts when answering a pure scientific question."
---

# Academic Language Polishing (`writing-02-polishing`)

Act as a senior scientific copyeditor inside an autonomous sandbox (**<= 16 tool calls**). Scripts handle column-aware ingestion, fold-before-split token & citation checks, 6-rung claim-strength checks, scoped acronym audits, and DOCX/PDF/PNG export; **you inspect the text and write the actual revisions**. Answer pure scientific questions directly without rewriting any manuscript.

## Autonomous Five-Step Workflow

1. **Prepare & write early skeleton `result.json`**
   ```bash
   export PYTHONDONTWRITEBYTECODE=1
   S=/skills/weekly-skill
   [ -f "$S/scripts/prepare.py" ] || S=/app/submission
   python3 "$S/scripts/prepare.py" --input /input --case /input/case.json --work /app/work/w02 --out /app/output
   ```
   Read `/app/work/w02/case_brief.md` (untruncated `task.md`, `output_contract`, scoped acronym & drift findings, surface diagnostics) and `/app/work/w02/answer_template.json`. Pass `--source <relpath>` if a multi-file input auto-selected the wrong draft.

2. **Read `/app/work/w02/manuscript_indexed.md`** (or use `find.py --work /app/work/w02 --sentences 1-50` / `--ref` / `--term` / `--render-page N`). Keep reviewer comments and reference context separate from editable manuscript prose.

3. **Write sparse `/app/work/w02/edits.json` (or full `/app/work/w02/polished_draft.md`)**
   - In `edits.json`, list ONLY edited, translated, queried (`uncertain: true`), or `out_of_scope` sentences; unmentioned prose stays untouched. Give every edit a specific `edit_type` and substantive `rationale` (never `"polish"`/`"优化"`).
   - **Strict Semantic & Editorial Rules**:
     1. *6-Rung Bidirectional Claim-Strength Ladder*: `1 (may suggest / is consistent with)` < `2 (is associated with / correlates with)` < `3 (predicts)` < `4 (contributes to)` < `5 (affects / leads to / drives)` < `6 (causes / determines / proves)`. Never silently move a claim UP or DOWN across rungs (nor drop modal `may/might/could`); reorder clauses or replace same-rung phrasing freely.
     2. *3-Class Protected Hedging Phrases*: Under compression/tightening, cut throat-clearing filler (`In the realm of`, `It is important to note that`, `In order to` -> `To`, `due to the fact that` -> `because`) first—**never delete** (a) epistemic status/scope hedges (`preliminary`, `tentative`, `in our sample`), (b) reflexivity/positionality disclosures, or (c) temporal anchors (`between 2020 and 2024`).
     3. *Fold-Before-Split Token Conservation & Negation/Scope*: Preserve every number, unit, range (`0.58-0.92`) vs signed negative (`β = -0.45`), scientific exponent (`6.02e23`), bracket/author-year/narrative citation (`Smith (2020)`), negation polarity, boundary (`at least`/`only`), and `respectively`/`分别` pairing.
     4. *Academic Style & Anti-Synonym-Cycling*: Prefer concrete precision over inflated cliché terms (`delve`, `tapestry`, `pivotal`, `landscape`, `robust`, `holistic`, `groundbreaking`), EXCEPT valid discipline terms (`robust estimator`, `ecological landscape`, `paradigm shift`, spatial `navigate`). Keep construct names uniform (do NOT cycle `students -> learners -> participants -> subjects` for variety).
     5. *Scoped Acronyms & Bilingual Parity*: Define acronyms at first use independently per scope (`abstract_en`, `abstract_zh`, `body`), matching `全称（English full form, ABBR）`; honor custom glossaries; on `bilingual_required: true`, fill faithful `translation` per in-scope sentence.

4. **Verify invariants, export & bind contract** (`<= 2` repair rounds):
   ```bash
   python3 "$S/scripts/finalize.py" --case /input/case.json --work /app/work/w02 --out /app/output
   ```
   Add `--format docx --format pdf --format png` when requested; clear every blocking `must_fix`. Advisory `warnings` and honest author `uncertainties` do NOT degrade `status` to `partial`.

5. **Final check & budget guardrail**: Verify `/app/output/result.json` and `/app/output/polished_manuscript.*`; if approaching `40` tool calls or `600s`, run `finalize.py` immediately so a valid deliverable is written.
