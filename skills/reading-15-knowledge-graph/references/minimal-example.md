# Minimal synthetic invocation

This walkthrough provides an **explicitly synthetic interface example**—it is not an official competition case, a real research paper, or a benchmark answer.

## Input setup and CLI execution

Place `assets/synthetic-primary-material.json` as `primary-material.json` and `assets/synthetic-secondary-material.json` as `secondary-material.json` inside a scratch input folder (`source_id` values: `primary` and `secondary`). `assets/synthetic-candidate.json` supplies a matching example candidate graph.

```bash
export SKILL_DIR=/skills/weekly-skill  # adjust to actual installed directory if different
mkdir -p /tmp/graph-example/input /tmp/graph-example/work /tmp/graph-example/output
cp "$SKILL_DIR/assets/synthetic-primary-material.json" /tmp/graph-example/input/primary-material.json
cp "$SKILL_DIR/assets/synthetic-secondary-material.json" /tmp/graph-example/input/secondary-material.json
python3 "$SKILL_DIR/scripts/graph_tool.py" index --input-dir /tmp/graph-example/input --output /tmp/graph-example/work/material-index.json
python3 "$SKILL_DIR/scripts/graph_tool.py" build --candidate "$SKILL_DIR/assets/synthetic-candidate.json" --index /tmp/graph-example/work/material-index.json --output-dir /tmp/graph-example/output
```

On any real evaluation case, the Agent must read the provided sources and construct a fresh candidate graph; copying the synthetic candidate is strictly forbidden.

## Illustrative output structure

A valid run of this synthetic fixture spans two papers, five nodes, four edges, two alignment entries, one conflict/scope record, and five executed queries. Below is an example query payload illustrating structure only:

```json
{
  "id": "q-measurements",
  "question": "What study-specific measurements are supported for Raman spectroscopy?",
  "type": "neighbors",
  "executed": true,
  "status": "answered",
  "matches": ["edge-measure-primary", "edge-measure-secondary"],
  "subgraph": {
    "nodes": ["full node objects with evidence"],
    "edges": ["full edge objects with source_id, paragraph_id, and original quote"]
  },
  "uncertainty": null
}
```

In this example, `q-unreported` produces `no_result` with a note reminding reviewers that missing graph matches do not demonstrate scientific absence. In actual tasks, `result.json` must also carry every original `output_contract` field and the exact `case_id`.
