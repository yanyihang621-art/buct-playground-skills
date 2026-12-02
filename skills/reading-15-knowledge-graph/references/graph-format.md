# Candidate graph format and conventions

## Command interface

`graph_tool.py` targets Python 3.9+ using standard library modules only, with zero network calls. Pass explicit file paths so execution does not rely on the current working directory.

```bash
python3 scripts/graph_tool.py index --input-dir /input --output /app/work/material-index.json
python3 scripts/graph_tool.py build --candidate /app/work/candidate.json --index /app/work/material-index.json --output-dir /app/output
# Optional, only when a genuine prior graph exists:
python3 scripts/graph_tool.py build --candidate /app/work/candidate.json --index /app/work/material-index.json --previous-graph /input/prior-graph.json --output-dir /app/output
python3 scripts/graph_tool.py check-result --case /input/case.json --result /app/output/result.json --graph /app/output/graph.json --queries /app/output/query-results.json --validation /app/output/validation.json --output /app/output/final-validation.json
```

During indexing, `primary-material.json` and `secondary-material.json` take precedence over `material.json` (which acts as a fallback so aggregate duplicates are not counted as separate papers). Paragraph IDs represent paragraph locators rather than PDF page indices. Unreadable or malformed files are logged individually while readable files remain indexed, setting `incomplete: true`. Under those conditions, set candidate `status` to `partial`, mark affected paper entries `availability: missing` or `availability: unreadable`, and draw evidence solely from readable sources (never mark an unindexed source `available`). Use `secondary-publisher.xml` to inspect unclear linearized equations, while citing the indexed `paragraph_id` and quoting text present in that indexed paragraph.

## Top-level candidate fields

| Field | Type | Description |
|---|---|---|
| `case_id` | string | Exact case identifier taken from `case.json`. |
| `status` | string | Candidate graph status; the final deliverable must obey the original contract. |
| `papers` | array | Metadata entry per independent `source_id`: supplied DOI, title, authors, hash, and license. Defaults `availability` to `available`; partial outputs may specify `partial`, `missing`, or `unreadable`. |
| `nodes` | array | Evidence-backed scientific entities. |
| `edges` | array | Directed, evidence-backed claims/relations. |
| `alignments` | array | Cross-paper or within-paper entity merge/separation decisions and rationale. |
| `conflicts` | array | Contradictions, differing experimental conditions, homonyms, or unresolved disagreements. |
| `uncertainties` | array | Explicit missing, unreadable, unreported, or ambiguous elements. |
| `changes` | array | Concrete initial build, retention, addition, merge, separation, or conflict log entries. |
| `queries` | array | At least three executable query definitions (not merely prose questions). |

Extra top-level keys are preserved inside `graph.json`, allowing runtime-specific fields to coexist cleanly without altering the shared schema. Never exploit this flexibility to drop required original `case.json` fields from `result.json`.

## Nodes

Required structure:

```json
{
  "id": "method-raman",
  "label": "Raman spectroscopy",
  "type": "method",
  "scope": "concept",
  "aliases": ["Raman"],
  "evidence": [
    {"source_id": "primary", "paragraph_id": "p001", "quote": "Raman spectroscopy"}
  ]
}
```

Node/edge IDs must begin with an ASCII letter or digit and use only ASCII letters, digits, `.`, `_`, `:`, or `-`. Keep supplied IDs unchanged when updating an unchanged entity from a prior graph. Standard suggested types cover `researcher`, `material`, `method`, `task`, `metric`, `finding`, `sample`, `condition`, `dataset`, and `other`, with task-defined categories taking priority. Assign `scope: concept` strictly to shared concepts and `scope: study_specific` to samples, model instances, datasets, conditions, measurements, or experiments anchored to one study. Every evidence quote must appear contiguously inside its cited paragraph once whitespace is collapsed.

## Edges

```json
{
  "id": "edge-raman-strain-primary",
  "subject": "method-raman",
  "predicate": "measures",
  "object": "metric-strain-primary",
  "conditions": "synthesized primary-paper sample; no further condition reported in the cited paragraph",
  "claim_mode": "direct",
  "evidence_strength": "direct",
  "evidence": [
    {"source_id": "primary", "paragraph_id": "p001", "quote": "used Raman spectroscopy to measure their strain"}
  ]
}
```

Standard predicates include `uses`, `applied_to`, `evaluates`, `measures`, `compares_with`, `outperforms`, `supports`, and `contradicts`; other lowercase `snake_case` predicates are valid when faithful to source wording. Edge direction must match textual claims. Allowed `claim_mode` values are `direct`, `secondary_report`, `hypothesis`, and `negative`; `evidence_strength` is either `direct` or `indirect`. Secondary or indirect statements must stay qualified in final narratives. `conditions` holds a paper-scoped qualifier string—state missing details explicitly as not reported rather than guessing experimental parameters.

## Alignment, conflict, uncertainty, and changes

Alignment structure:

```json
{
  "scope": "cross_paper",
  "decision": "merged",
  "surfaces": ["Raman spectroscopy", "Raman"],
  "node_ids": ["method-raman"],
  "rationale": "The secondary paragraph itself links the abbreviation to the same named method.",
  "evidence": [
    {"source_id": "primary", "paragraph_id": "p001", "quote": "Raman spectroscopy"},
    {"source_id": "secondary", "paragraph_id": "p101", "quote": "Raman spectroscopy"}
  ]
}
```

Allowed `decision` values are `merged`, `kept_separate`, or `undetermined`, with `scope` set to `cross_paper` or `within_paper`. Each `cross_paper` alignment must cite quotations from at least two distinct source IDs. A `merged` alignment names one surviving canonical node whose own `evidence` covers every merged source, whereas `kept_separate` names at least two separate retained nodes. Shared generic wording across papers never suffices to merge study-specific objects, and recording an alignment does not substitute for conflict logging.

Conflict items require `id`, `kind`, `description`, `status`, optional `node_ids`/`edge_ids`, and `evidence`. Valid `kind` values are `contradiction`, `condition_difference`, `homonym`, and `unresolved`, with `status` set to `unresolved` or `resolved_by_source_scope`; retain both conflicting claims and edges intact. Uncertainty entries contain `id`, `description`, and optional `related_ids`. Change entries require `action`, `details`, and optional `target_ids`, supporting `initial_build`, `retained`, `added`, `removed`, `merged`, `kept_separate`, and `conflict_recorded`.

## Executable query specifications

Every query specifies a unique `id`, natural-language `question`, and one query `type`:

- `search_nodes`: `text`; optional `node_type`, `source_id`.
- `neighbors`: `node` (node ID, exact alias, or unambiguous label); optional `direction` (`out`, `in`, `both`), `predicate`, `source_id`.
- `paths`: `from`, `to`; optional `max_depth` (1–8), `directed` (defaults to `true`).
- `find_relations`: at least one filter among `predicate`, `text`, `source_id`, or `claim_mode` (`text` searches IDs, labels, predicates, and conditions).

The builder runs all queries over the validated graph and attaches matched IDs alongside a full evidence-grounded subgraph. Note that `no_result` never establishes a negative scientific fact, and `ambiguous` surfaces candidate anchors requiring Agent review against source text.

## Final contract check

Once `result.json` is written, invoke `check-result` against the actual case, result, graph, query results, and build validation. It extracts declared fields from JSON-Schema `properties`, a `fields` dict/list, a direct key map, or named field objects; confirms exact `case_id`, field presence, and declared JSON primitive types; verifies at least three `executed: true` queries whose IDs appear in `result.json`; and checks consistency between partial graph status and final run status. It outputs `final-validation.json` and exits nonzero upon errors. These structural checks do not judge scientific correctness.

## Self-check and maintenance

Keep this contract stable when updating the utility: verify a two-paper passing run, a broken/unreadable secondary input yielding a partial primary-only graph, an unanswerable query, case-changed or fragmented quotes, a homonym separation record, an invalid cross-paper merge, passing and failing original-contract checks, and a prior-graph increment. Never loosen quotation verification to force validation success. This Skill covers evidence-bound literature graphs only; updates should maintain deterministic outputs, stable identifiers, and explicit nonzero failures.
