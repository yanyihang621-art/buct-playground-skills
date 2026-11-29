---
name: reading-15-knowledge-graph
description: Build verified, queryable multi-paper scientific literature knowledge graphs (GraphML/DOT/Markdown/PNG) from JATS XML, JSON manifests, PDFs, DOCX, and Markdown. Use whenever tasked with 文献知识图谱构建, knowledge graph extraction, entity/relation alignment across papers, abbreviation disambiguation, contradiction detection, graph queries, or incremental --base-kg updates, even when the prompt simply asks to map entities, compare paper findings, or bind claims to source paragraphs.
---

# Literature Knowledge Graph Construction (`reading-15-knowledge-graph`)

Goal: Build an evidence-grounded, queryable multi-paper knowledge graph and deliver `result.json` cleanly in **<= 18 tool calls**. Scripts handle layout-aware PDF/JATS ingestion, verbatim quote verification, per-paper acronym isolation, `instance_of` splitting, conflict detection, replayable graph queries, and GraphML/PNG export so your model budget stays focused on scientific reading and reasoning.

## Five-Step Workflow

1. **Ingest corpus, build readers & inspect the full brief**
   ```bash
   export PYTHONDONTWRITEBYTECODE=1
   S=/skills/weekly-skill
   [ -f "$S/scripts/prepare.py" ] || S=/app/submission
   python3 "$S/scripts/prepare.py" --input /input --case /input/case.json --work /app/work/r15 --out /app/output
   ```
   - For incremental updates, append `--base-kg <path/to/prior_kg.json>`.
   - Read `/app/work/r15/case_brief.md` (contains untruncated `task.md`, full `output_contract` schema, per-paper `source_id`/`doi`/`location_type` manifest, acronym conflicts, and candidate shared terms) and `/app/work/r15/answer_template.json`.

2. **Read per-paper files or search targeted passages**
   - Inspect `/app/work/r15/reader/*.md` directly, or query with `find.py`:
     ```bash
     python3 "$S/scripts/find.py" --work /app/work/r15 --abbreviations
     python3 "$S/scripts/find.py" --work /app/work/r15 --boundaries
     python3 "$S/scripts/find.py" --work /app/work/r15 --xml-formulas
     python3 "$S/scripts/find.py" --work /app/work/r15 --paper paper_2 --tables
     python3 "$S/scripts/find.py" --work /app/work/r15 "baseline|accuracy|Table"
     ```
   - Visually verify dense tables or multi-line equations via `--render-page N --out-png /app/work/r15/pN.png`.

3. **Draft `/app/work/r15/kg_draft.json` (plus `/app/work/r15/answer.json` if needed)**
   - Match `/app/work/r15/kg_draft_template.json` and `schemas/kg_ontology.yaml` (large corpora may split into `kg_draft_1.json`, `kg_draft_2.json`):
     - `entities`: `label`, `entity_type` (prefer specific types like `Material`/`Method`/`Model`/`Dataset`/`Instrument`/`Metric`/`Condition`/`Researcher`/`Finding` rather than generic `Concept`), `aliases`, `source_id`, `paragraph_id`, `quote`.
     - `relations`: `subject`, `subject_type`, `relation`, `object`, `object_type`, `polarity` (`affirmative|negative`), `conditions`, `evidence_strength`, `source_id`, `paragraph_id`, `quote`.
     - `merge_decisions` & `do_not_merge_notes`: explain why shared concepts align OR why homonym acronyms (`AP`) and paper-specific experimental instances remain distinct.
     - `queries`: supply >= 3 substantive queries using natural `question` prompts covering the corpus (e.g., `relation_evidence_probe` for specific claims, `cross_paper_comparison` or `path_search`, and `conflict_and_boundary_audit`).
   - If `output_contract` asks for case-specific Q&A fields or custom keys, write them in `/app/work/r15/answer.json` matching `answer_template.json`.

4. **Compile, replay queries, export artifacts & resolve `must_fix` (max 2 fix passes)**
   ```bash
   python3 "$S/scripts/finalize.py" --case /input/case.json --work /app/work/r15 --out /app/output
   ```
   - Resolve any `must_fix` (`unverified_quote`, `contract_*`, `doi_leak`, `fake_pdf_page`, `insufficient_queries`, `invalid_graphml`, `base_node_ids_dropped`) and review `warnings`.

5. **Inspect deliverables & protect budget**
   - Verify `/app/output/result.json`, `kg.json`, `executed_queries.json`, `kg.graphml`, `kg_report.md`, and `graph_preview.png`.
   - **Budget guardrail**: If approaching 40 tool calls or 600s, run `finalize.py` on verified items immediately so an honest `partial` result is safely saved.

## Scenario Routing Table

| Case Scenario | Critical Action |
|---|---|
| Revised JATS / JSON manifest | Verify distinct per-paper DOIs & `jats_paragraph_id`; keep `pdf_page: null` and inspect `--xml-formulas`. |
| Multi-PDF academic papers | Check `--tables` + `--render-page`; record exact `pdf_block`/`pdf_table` anchors and page numbers. |
| Incremental `--base-kg` update | Pass `--base-kg` to both `prepare.py` and `finalize.py`; check `incremental_changelog.all_base_node_ids_preserved`. |
| Closed `output_contract` | Populate all required custom fields cleanly in `answer.json`; zero extra root keys leak into `result.json`. |

## Scientific & Provenance Guardrails (Why Each Rule Matters)

- **True extraction over completion**: Only include entities and relations explicitly supported by a verbatim `quote` copied from `reader/*.md` or `find.py`, preventing hallucinated domain priors.
- **Calibrated strength & conditions**: Separate `direct_author_evidence` / `direct_tabular_evidence` from `prior_work_citation` and `indirect_speculation`; preserve `polarity`, units, and experimental `conditions` so comparisons stay faithful.
- **Conservative cross-paper alignment**: Resolve acronyms locally per paper (e.g. different meanings of `AP`), let `instance_of` preserve paper-specific `Material`/`Method`/`Model`/`Dataset`/`Instrument` runs under generic concepts, never apply Paper 1's root DOI/authors to Paper 2, and never count deduplicated multi-format files (`json` + `md`) as two papers.
- **Honest provenance & gaps**: Use native `jats_paragraph_id` (`pdf_page=null` — never invent page `1` for JATS/JSON) and state missing/unreported facts explicitly in `uncertainties` or `no_direct_evidence_unverifiable`.
