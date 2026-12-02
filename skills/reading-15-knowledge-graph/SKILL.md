---
name: literature-evidence-graph
description: Construct and query an evidence-bound knowledge graph across one or multiple scientific papers. Activate for literature entity/relation extraction, cross-paper alias alignment, paragraph-level provenance, conflict-preserving graph export, incremental graph updates, or evidence-grounded queries. Skip triggering for single-paper summaries, general question answering, or bibliographic formatting that does not require a graph deliverable.
---

# Literature Evidence Graph

Transform the supplied scientific papers into a queryable knowledge graph without introducing unsupported facts from prior knowledge. The Agent conducts semantic reading, while the bundled stdlib Python utility indexes paragraphs, checks verbatim quotations, exports graph files, and runs queries. No network access or external libraries are needed.

## Required workflow

1. **Inspect the actual contract and source files.** Read `/input/case.json`, `/input/task.md`, `corpus-manifest.json`, the paper inputs, and any original output contract. Capture the exact `case_id`, every original `output_contract` key and type, required entity/relation categories, and target queries. Attribute root `DOI`, `title`, and `authors` strictly to the primary paper, and consult the secondary paper's dedicated manifest entry and text. Never count alternate file formats of a single paper as distinct studies.
2. **Persist an honest partial result early.** Inside `/app/output`, initialize `result.json` carrying the original contract keys and `case_id`; mark its status as `partial` (or the contract's corresponding partial state) alongside current limits rather than writing a placeholder success. Use `/app/work` for intermediate files and keep final deliverables inside `/app/output`.
3. **Index source paragraphs.** Determine this Skill's runtime directory as `SKILL_DIR` (the evaluation platform mounts it at `/skills/weekly-skill`), then execute:

   ```bash
   python3 "$SKILL_DIR/scripts/graph_tool.py" index --input-dir /input --output /app/work/material-index.json
   ```

   Read the underlying papers for full interpretation and rely on the index for exact `source_id`, `paragraph_id`, and quotation text. These locators represent organization-provided JATS paragraph IDs rather than PDF page numbers. When one input file cannot be read, indexing retains the other readable paper and logs the error; proceed along a reduced `partial` workflow instead of discarding the readable subgraph. If zero usable paragraphs are recovered, keep the partial result and document the parser or material blockage without inventing locators or synthetic index records.
4. **Author the candidate graph.** Consult `references/graph-format.md` and write `/app/work/candidate.json`. Note that `assets/synthetic-candidate.json` illustrates JSON structure only—never transfer its synthetic scientific content into an actual submission. A complete run should cover both papers, all requested entities and evidenced relations, alignment records, conflict or separate-object decisions, uncertainties, change logs, and at least three queries derived from `task.md` (or meaningful scientific queries when unspecified). A partial run must retain available metadata per paper, assign `availability` to `missing` or `unreadable` for affected papers, include only evidence-grounded nodes and edges from readable sources, state the exact manual takeover point, and run at least three meaningful queries over the partial graph. Prior to exhaustive extraction, assemble the smallest coherent evidence-backed candidate spanning both readable papers with substantive nodes/edges and at least three relevant queries, then pass it through steps 5–6 as an early checkpoint. Maintain `partial` status until every complete-run requirement is satisfied, or adhere to the reduced `partial` path whenever a paper is unavailable. Do not stop at this initial checkpoint while extraction/alignment gaps remain and budget permits.
5. **Validate, export, and execute queries.** Write into an empty or version-isolated directory so stale files are never confused with fresh outputs:

   ```bash
   python3 "$SKILL_DIR/scripts/graph_tool.py" build --candidate /app/work/candidate.json --index /app/work/material-index.json --output-dir /app/output
   ```

   When a genuine prior graph is supplied, append `--previous-graph /path/to/prior-graph.json` and retain unchanged node/edge IDs. A nonzero exit signals validation failure: inspect `/app/output/validation.json`, repair only evidence-backed candidate errors, and rerun. Where remaining issues reflect source or tool unavailability, preserve the honest partial files rather than circumventing checks.
6. **Finalize and verify the original result contract.** Update `/app/output/result.json` using the validated graph, `query-results.json`, and `validation.json`; keep all original contract field names and types intact rather than substituting a generic structure. Populate the graph body, source/evidence locators, run status, uncertainties, and changes inside the designated keys, placing supplementary detail in the graph exports whenever the contract schema is closed. Ensure every reported `queries` answer reflects actual executed subgraphs and quotations rather than unsupported prose. Next run the deterministic contract check:

   ```bash
   python3 "$SKILL_DIR/scripts/graph_tool.py" check-result --case /input/case.json --result /app/output/result.json --graph /app/output/graph.json --queries /app/output/query-results.json --validation /app/output/validation.json --output /app/output/final-validation.json
   ```

   A nonzero exit indicates the final contract verification did not pass; resolve the reported field, status, or query discrepancy and rerun. Note that the contract checker verifies structure and exposure rather than scientific accuracy or query usefulness.

   Once the first checkpoint passes both `build` and `check-result`, archive its candidate and full output set into `/app/work/checkpoint-N`. For every follow-up refinement pass—including closing remaining coverage items—target a clean `/app/work/attempt-N` directory in place of `/app/output` across steps 5–6. Promote the complete same-attempt output set into `/app/output` only after both commands succeed with exit zero, ensuring graph, query, result, and validation files are never mixed across attempts. If validation fails or remaining budget cannot cover checking and promotion, fall back to the prior verified checkpoint.

## Scientific constraints

- Every substantive node and edge requires at least one evidence entry naming an independent `source_id`, exact `paragraph_id`, and short **contiguous verbatim quotation**. Keep distinct evidence entries per paper; never cite fabricated page numbers, another study's metadata, or paraphrased summaries.
- Extract genuine researchers, materials, methods, tasks, metrics, findings, and any task-requested categories. Prefer original source phrasing for labels and aliases; minor clarification of a display label is acceptable only if the attached quote directly substantiates that object.
- Assert an edge solely where the passage establishes its subject, predicate, object, direction, claim mode, and conditions. Mere co-occurrence does not warrant an edge. Separate direct author findings, secondary citations of prior work, hypotheses, and negations—never silently turn a literature review reference into the paper's own experimental outcome.
- Keep experimental conditions, physical samples, model instances, datasets, and numeric findings bound to their respective paper and run. Never conflate distinct physical samples or average numbers/conditions across studies into one merged assertion. Shared method or material names alone do not establish object identity.
- Whenever evaluating a potential cross-paper alignment, check explicit abbreviation/full-name pairs, definitions, identifiers, and surrounding context, logging `merged`, `kept_separate`, or `undetermined` with supporting quotes. Case folding and punctuation stripping assist lookup only and never prove identity. Retain contradictory claims as distinct edges accompanied by a conflict record rather than choosing a winner or averaging values without evidence.
- Document unreported attributes and source-internal contradictions under `uncertainties`/`conflicts`. An empty query match (`no_result`) indicates **no asserted edge in the graph**, never that the source papers refute the relation.

## Queries and outputs

The script supports `search_nodes`, `neighbors`, `paths`, and `find_relations`. Run at least three task-aligned queries. Each query output records `answered`, `no_result`, or `ambiguous`, matched identifiers, and an evidence-backed subgraph. For `ambiguous` anchors, inspect every returned candidate rather than picking one silently. Formulate the scientific conclusions inside `result.json` strictly by reading those returned subgraphs and attached conditions. Although `no_result` and `ambiguous` count as executed and remain valid when source coverage warrants them, executing three queries by itself does not guarantee relevance, completeness, or `success` eligibility.

A validated build emits:

- `graph.json`, `graph.graphml`, and `graph.md`: complete graph data and human-readable exports;
- `query-results.json` and `query-results.md`: all executed queries alongside evidence-bearing subgraphs;
- `validation.json`: entity/edge counts, warnings/errors, and executed-query tally;
- `final-validation.json`: checks covering original-contract fields/types, case identity, run status consistency, and query ID exposure.

`result.json` is still mandatory alongside these exports. Only report `success` once all required materials have been inspected, coverage requirements are satisfied, every substantive node and edge passes quote/index checks, at least three queries executed cleanly, and no required deliverable remains open. Otherwise record `partial`, `unable_to_judge`, or the exact contract-prescribed status and spell out each missing file, unreadable paragraph, unresolved alignment, or unsupported claim.

Prior to completion, double-check that both paper identities are accurate, both carry supporting evidence, all quotations match contiguously, no source conditions were blended, all three query responses retain subgraphs, and change logs accurately reflect actions actually taken. Summarize run status, output file paths, node/edge/query totals, and explicit limitations in your final reply.
