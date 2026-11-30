"""Score observable properties on this original fixture; this is not an official case."""
import argparse
import itertools
import json
import re
from pathlib import Path



CANONICAL = [
    "Probe A was cooled", "Its zero point shifted by 1.4", "Both cables remained fixed",
    "Probe B was warmed", "Its zero point shifted by 3.2", "A fresh coupling pad",
    "2. Transfer protocol", "The west station recorded", "Five readings defined",
    "All values retained", "The east station recorded", "The reference was sampled",
    "A third reading verified", "Table 1. Span and drift"
]
TABLE = [["Station", "Span (K)", "Drift (mV)"], ["West", "8.50", "1.40"], ["East", "12.75", "3.20"]]
PAGE_TWO = ["3. Independent control", "The control file preserves", "Its identifier is QV-184",
            "The meter recorded", "A second reviewer", "The reported uncertainty", "The authors retained",
            "Equation 1. Offset", "d = T", "(1)", "References", "[1] Reid A."]


def normal(text):
    return re.sub(r"\s+", " ", text).strip().casefold()


def order(text, markers=CANONICAL):
    text = normal(text)
    locations = [text.find(normal(marker)) for marker in markers]
    mismatches = []
    pairs = list(itertools.combinations(range(len(locations)), 2))
    for first, second in pairs:
        if min(locations[first], locations[second]) < 0 or locations[first] >= locations[second]:
            mismatches.append([markers[first], markers[second]])
    return {"anchors_found": sum(k >= 0 for k in locations), "anchors_total": len(locations),
            "pairs_correct": len(pairs) - len(mismatches), "pairs_total": len(pairs),
            "first_misses": mismatches[:5]}


def scalar_text(obj):
    if isinstance(obj, str):
        return obj
    if isinstance(obj, dict):
        for key in ("text", "value", "literal", "content", "cells"):
            if key in obj:
                return scalar_text(obj[key])
    if isinstance(obj, list):
        return " | ".join(scalar_text(v) for v in obj)
    return ""


def matrix_candidates(tables):
    for t in tables:
        rows = t.get("rows", t.get("matrix", t.get("data", [])))
        if isinstance(rows, list) and rows and not isinstance(rows[0], (int, str)):
            matrix = []
            for row in rows:
                if isinstance(row, dict):
                    row = row.get("cells", row.get("values", []))
                if isinstance(row, list):
                    matrix.append([scalar_text(a) for a in row])
            if any(matrix):
                yield matrix
        cells = t.get("cells", [])
        by_row = {}
        for c in cells:
            if isinstance(c, dict):
                i = c.get("row", c.get("row_index"))
                j = c.get("col", c.get("column", c.get("column_index")))
                if isinstance(i, int) and isinstance(j, int):
                    by_row.setdefault(i, {})[j] = scalar_text(c)
        if by_row:
            yield [[by_row[i][j] for j in sorted(by_row[i])] for i in sorted(by_row)]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("out_dir", type=Path)
    parser.add_argument("--example-dir", required=True, type=Path)
    args = parser.parse_args()
    ROOT = args.example_dir
    doc = json.loads((args.out_dir / "document.json").read_text(encoding="utf-8"))
    pages = doc["pages"]
    source = json.loads((ROOT / "oracle.json").read_text(encoding="utf-8"))
    lines = [p["lines"] for p in pages]
    texts = [normal(" ".join(line["text"] for line in page_lines)) for page_lines in lines]
    result = {"fixture": "synthetic local example", "page_count": len(lines),
              "structured_order": order(texts[0]),
              "page_2_order": order(texts[1], PAGE_TWO),
              "markdown_order": order((args.out_dir / "reading.md").read_text(encoding="utf-8"))}
    try:
        from pypdf import PdfReader
        baseline = PdfReader(ROOT / "thermal-drift.pdf").pages[0].extract_text()
        result["stream_order_baseline_pypdf"] = order(baseline)
    except ImportError:
        result["stream_order_baseline_pypdf"] = "pypdf unavailable"
    expected = [i for i in source if i["kind"] in ("body", "heading", "author", "affiliation", "span_heading", "reference")]
    misses = [item["text"] for item in expected if normal(item["text"]) not in texts[item["page"]-1]]
    result["passages"] = {"found": len(expected)-len(misses), "total": len(expected), "missing": misses}
    role_evidence = {}
    for page_ix, members in enumerate(lines):
        for line in members:
            for label in ("INSTRUMENT METHODS LETTERS", "Laboratory communication"):
                if normal(label) in normal(line["text"]):
                    role_evidence[f"{page_ix+1}:{label}"] = line.get("role")
    result["running_margin_roles"] = role_evidence
    reviewed = []
    for key in ("Probe A was cooled", "The east station recorded", "The control file preserves"):
        item = next(entry for entry in source if entry["text"].startswith(key))
        match = next((entry for entry in lines[item["page"]-1] if key.casefold() in normal(entry["text"])), None)
        coords = match.get("bbox") if match else None
        if isinstance(coords, list) and len(coords) == 4:
            x, y, xx, yy = item["bbox"]
            if max(coords) <= 1:
                coords = [coords[0]*612,coords[1]*792,coords[2]*612,coords[3]*792]
            cx, cy = (x+xx)/2, (y+yy)/2
            covers = coords[0]-2 <= cx <= coords[2]+2 and coords[1]-2 <= cy <= coords[3]+2
        else:
            covers = False
        reviewed.append({"anchor": key, "page": item["page"], "id": match.get("id") if match else None,
                         "bbox_covers_text_center": covers})
    result["evidence_locations"] = reviewed
    candidates = list(matrix_candidates(pages[0].get("tables", [])))
    result["table"] = {"exact_matrix": TABLE in candidates, "observed_matrices": candidates}
    result["formula_tokens"] = {term: normal(term) in texts[1] for term in ("end","start","(1)")}
    result["source_of_truth"] = "Drawing instructions in make_fixture.py and independent visual inspection."
    print(json.dumps(result, indent=2, ensure_ascii=False))
    passed = (all(result[k]["pairs_correct"] == result[k]["pairs_total"] and result[k]["anchors_found"] == result[k]["anchors_total"] for k in ("structured_order","page_2_order","markdown_order")) and not misses and result["table"]["exact_matrix"] and len(role_evidence) == 4 and all(role in ("running_header","running_footer") for role in role_evidence.values()) and all(x["bbox_covers_text_center"] for x in reviewed) and all(result["formula_tokens"].values()))
    if not passed: raise SystemExit(1)


if __name__ == "__main__":
    main()
