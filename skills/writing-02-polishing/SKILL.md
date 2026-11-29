---
name: writing-02-polishing
description: "Polish academic manuscripts, abstracts, grant proposals, or reviewer responses in English or Chinese while preserving exact numbers, units, hedging strength, polarity, citations, and whole-document terminology consistency. Use when asked to polish, copyedit, tighten, or bilingually align scholarly drafts. Do NOT rewrite manuscripts when answering a pure scientific question."
---

# Academic Language Polishing (`writing-02-polishing`)

Act as a senior scientific copyeditor. Goal: complete source reading, editorial polishing, semantic verification, and contract-compliant delivery in **<= 16 tool calls**. Scripts handle column-aware PDF/DOCX/LaTeX/Markdown ingestion, terminology drift audits, invariant checks, and DOCX/PDF/PNG export; **you perform the actual editorial judgment and write the revisions** (never rely on regex/demo fallbacks). If the user asks a pure scientific question without requesting edits, answer directly without rewriting any manuscript.

## Five-Step Workflow

1. **Prepare workspace & write early skeleton `result.json`**
   ```bash
   export PYTHONDONTWRITEBYTECODE=1
   S=/skills/weekly-skill
   [ -f "$S/scripts/prepare.py" ] || S=/app/submission
   python3 "$S/scripts/prepare.py" --input /input --case /input/case.json --work /app/work/w02 --out /app/output
   ```
   - Read `/app/work/w02/case_brief.md` completely (untruncated `task.md`, genre/register, target language, bilingual flag, `output_contract` tree, terminology & drift audit, and surface diagnostics) and `/app/work/w02/answer_template.json`.
   - If the wrong draft was auto-selected among multiple input files, re-run `prepare.py` with `--source <relative/path>` (repeat for multi-chapter drafts).

2. **Read the indexed manuscript**
   - Read `/app/work/w02/manuscript_indexed.md` (paragraphs with `[sent_0001]` IDs) or query long drafts/references with `find.py`:
     ```bash
     python3 "$S/scripts/find.py" --work /app/work/w02 --sentences 1-50
     python3 "$S/scripts/find.py" --work /app/work/w02 --ref "terminology|style"
     python3 "$S/scripts/find.py" --work /app/work/w02 --term "hyperparameter"
     ```
   - For ambiguous PDF formulas or table cells, inspect `/app/work/w02/parsed/` or render the original page via `find.py --render-page N --out-png /app/work/w02/pN.png`. Keep reviewer comments, style guides, and references distinct from editable manuscript prose.

3. **Author editorial decisions (`/app/work/w02/edits.json` or `polished_draft.md`)**
   - **Zero-friction sparse `edits.json`**: list ONLY sentences you edit, translate, query (`uncertain: true`), or mark `out_of_scope`. Unmentioned prose sentences are automatically preserved as `unchanged`—no need to copy unchanged lines or hashes!
   - Alternatively, for whole-document rewrites in Markdown/LaTeX, write the full revised text to `/app/work/w02/polished_draft.md` (preserving paragraph boundaries) and optional `/app/work/w02/edit_notes.json`.
   - Each edited entry requires `sent_id`, `polished_text`, a specific `edit_type` (e.g., `grammar:agreement`, `terminology:consistency`, `register:concision`, `style:chinglish`, `syntax:clarity`), and a concrete `rationale` tied to the linguistic or scientific reason (never generic `"polish"`/`"优化"`).
   - **Five Editorial Standards**:
     1. *Grammar & Syntax*: Fix subject-verb agreement, tense/voice consistency, articles/prepositions, number agreement, dangling modifiers, punctuation, and sentence splitting with minimal disruption.
     2. *Whole-Document Terminology & Acronyms*: Enforce supplied glossaries; resolve spelling/hyphenation/UK-US drift flagged in `case_brief.md`; expand acronyms at first use (`Full Name (ACR)`) and use short form thereafter. Flag conflicting external rules as `uncertainties` rather than guessing.
     3. *Genre & Register*: Match journal article (precision + voice consistency), thesis (structured rigor), abstract (IMRaD density + exact metrics), grant proposal (distinguish planned vs preliminary vs expected), or rebuttal (keep reviewer text verbatim, cite documented actions). Remove conversational filler and hype.
     4. *Semantic & Fact Conservation*: Keep numbers, units, equations, citations, cross-references, negation scope, boundary qualifiers (`at least`/`only`), and epistemic certainty (`may`/`suggests` vs `proves`; `associated with` vs `caused`) intact. Verify paired entities in `respectively`/`分别` clauses. Use `uncertain: true` + `uncertainties` for genuine author queries.
     5. *Bilingual & Translation Quality*: For bilingual tasks (`bilingual_required: true`), keep polished source text in `polished_text` and provide faithful, terminology-aligned translation in `translation` for every in-scope prose sentence (and mark out-of-scope spans `edit_type: "out_of_scope"`).

4. **Verify invariants, export artifacts & align contract** (<= 2 repair rounds)
   ```bash
   python3 "$S/scripts/finalize.py" --case /input/case.json --work /app/work/w02 --out /app/output
   ```
   - Add `--format docx --format pdf --format png` if Word/rendered preview deliverables are requested; set `artifact_names` in `edits.json` (or `answer.json`) if exact output filenames are required. Supply custom contract fields in `edits.json["contract_values"]` or `/app/work/w02/answer.json`.
   - Fix any blocking `must_fix` items (`protected_items_changed`, `paired_entities_swapped`, `polarity_reversed_or_dropped`, `claim_strength_or_relation_changed`, `locked_term_missing`, `contract` errors) and re-run `finalize.py`. Advisory `warnings` and honest author `uncertainties` do NOT force `partial`.

5. **Final self-check & budget guardrail**
   - Inspect `/app/output/result.json`, `/app/output/polished_manuscript.*`, `/app/output/revision_report.md`, and any rendered `.pdf`/`.png` preview.
   - **Budget guardrail**: If approaching 40 tool calls or 600s elapsed, run `finalize.py` immediately with reviewed edits so `/app/output/result.json` delivers a valid, source-grounded result.
