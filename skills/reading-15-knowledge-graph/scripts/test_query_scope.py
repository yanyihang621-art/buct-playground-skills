"""Independent optical-bench fixture for replay, scope, polarity and incremental evidence."""
import unittest
import json
import subprocess
import sys
import tempfile
from pathlib import Path

from kg_engine import compile_kg, execute_all_queries, execute_query


def paper(source_id, rows):
    paragraphs = [{"paragraph_id": row[0], "text": row[3]} for row in rows]
    return {"source_id": source_id, "title": source_id, "source_file": source_id + ".json",
            "authors": [], "doi": "not_reported", "year": "not_reported", "status": "success",
            "location_type": "jats_paragraph_id", "paragraphs": paragraphs}


def corpus_input(papers, boundaries=()):
    catalog, entries, relations = [], [], []
    for source_id, rows in papers:
        catalog.append(paper(source_id, rows))
        for pid, subject, obj, text, predicate, polarity, strength in rows:
            entries.append({"paper_id": source_id, "anchor": pid, "location_type": "jats_paragraph_id",
                            "text": text, "page": None})
            relations.append({"subject": subject, "object": obj, "subject_type": "Concept", "object_type": "Concept",
                              "source_id": source_id, "paragraph_id": pid, "quote": text, "relation": predicate,
                              "polarity": polarity, "evidence_strength": strength})
    return {"papers": catalog, "boundary_records": list(boundaries)}, entries, {"relations": relations}


DIRECT = "direct_author_evidence"
FIRST = [
    ("a1", "Prism unit", "optical flux", "Prism unit increased optical flux.", "increases", "affirmative", DIRECT),
    ("a2", "optical flux", "meter reading", "Increasing optical flux increases meter reading.", "increases", "affirmative", DIRECT),
    ("a3", "Prism unit", "image noise", "Prism unit did not reduce image noise.", "decreases", "negative", DIRECT),
    ("a4", "Prism unit", "phase spread", "Prism unit may reduce phase spread.", "decreases", "affirmative", "indirect_speculation"),
]
SECOND = [
    ("b1", "optical flux", "camera response", "Optical flux increased camera response.", "increases", "affirmative", DIRECT),
    ("b2", "Prism unit", "image noise", "Prism unit reduced image noise.", "decreases", "affirmative", DIRECT),
]
BOUNDARY = {"source_id": "bench-a", "paragraph_id": "a3", "quote_snippet": FIRST[2][3],
            "location_type": "jats_paragraph_id", "pdf_page": None, "category": "negative_statement"}


class QueryScope(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        inputs = corpus_input([("bench-a", FIRST), ("bench-b", SECOND)], [BOUNDARY])
        cls.kg, issues, _ = compile_kg(*inputs)
        assert not issues, issues

    def path(self, start, end, **params):
        return execute_query(self.kg, "path_search", entity_a=start, entity_b=end, **params)

    def test_forward_and_reverse(self):
        hit = self.path("Prism unit", "meter reading", source_id="bench-a", direction="forward")
        self.assertEqual(hit["hit_count"], 1)
        self.assertEqual([e["paragraph_id"] for e in hit["paths"][0]], ["a1", "a2"])
        miss = self.path("meter reading", "Prism unit", source_id="bench-a", direction="forward")
        self.assertEqual(miss["hit_count"], 0)
        undirected = self.path("meter reading", "Prism unit", source_id="bench-a", direction="either")
        self.assertEqual([e["traversal"] for e in undirected["paths"][0]], ["reverse", "reverse"])

    def test_cross_paper_path(self):
        self.assertEqual(self.path("Prism unit", "camera response", direction="forward")["hit_count"], 0)
        mapped = self.path("Prism unit", "camera response", direction="forward", path_mode="evidence_map")
        self.assertEqual(mapped["answer_status"], "evidence_map_only")
        self.assertEqual([e["source_id"] for e in mapped["paths"][0]], ["bench-a", "bench-b"])

    def test_negation_and_speculation(self):
        for obj, expected in [("image noise", "negative_evidence_only"), ("phase spread", "indirect_evidence_only")]:
            with self.subTest(obj=obj):
                probe = execute_query(self.kg, "relation_evidence_probe", entity_a="Prism unit", entity_b=obj,
                                      direction="forward", source_id="bench-a", relation="decreases")
                self.assertEqual(probe["answer_status"], expected)
                self.assertFalse(probe["has_affirmative_direct_observation"])
                self.assertEqual(len(probe["evidence_edges"]), 1)
                self.assertEqual(self.path("Prism unit", obj, source_id="bench-a", direction="forward")["hit_count"], 0)
        mixed = execute_query(self.kg, "relation_evidence_probe", entity_a="Prism unit", entity_b="image noise",
                              direction="forward", relation="decreases")
        self.assertEqual(mixed["answer_status"], "mixed_observations")

    def test_scoped_comparison(self):
        single = execute_query(self.kg, "cross_paper_comparison", entity="Prism unit", source_id="bench-a")
        self.assertEqual(single["hit_count"], 0)
        self.assertEqual({r["source_id"] for r in single["evidence_edges"]}, {"bench-a"})
        multiple = execute_query(self.kg, "cross_paper_comparison", entity="Prism unit")
        self.assertEqual(set(multiple["comparisons"][0]["per_paper_evidence"]), {"bench-a", "bench-b"})

    def test_direct_metric_comparison_separates_attribution(self):
        query = execute_query(self.kg, "method_metric_comparison", source_id="bench-a")
        self.assertEqual({r["paragraph_id"] for r in query["comparison_rows"]}, {"a1", "a2", "a3"})
        self.assertEqual([r["paragraph_id"] for r in query["attributed_rows"]], ["a4"])
        self.assertEqual(query["hit_count"], 3)
        weaker = [e for e in self.kg["edges"] if e["evidence_strength"] == "indirect_speculation"]
        indirect = execute_query({**self.kg, "edges": weaker}, "method_metric_comparison")
        self.assertEqual((indirect["answer_status"], indirect["hit_count"]), ("indirect_evidence_only", 0))
        self.assertEqual(indirect["attributed_rows"][0]["source_id"], "bench-a")

    def test_source_alias_rejections(self):
        data, entries, draft = corpus_input([("bench-a", FIRST[:1]), ("bench-b", SECOND[:1])])
        for row in draft["relations"]:
            row["source_id"] = "legacy"
        conflicting, issues, _ = compile_kg(data, entries, draft)
        self.assertFalse(conflicting["edges"])
        self.assertIn("unresolved_source_alias", [issue["code"] for issue in issues])
        duplicate = dict(entries[0], paper_id="bench-b")
        one = {"relations": [draft["relations"][0]]}
        ambiguous, issues, _ = compile_kg(data, entries + [duplicate], one)
        self.assertFalse(ambiguous["edges"])
        self.assertIn("unresolved_source_alias", [issue["code"] for issue in issues])
        one["relations"][0]["source_id"] = "bench-b"
        wrong, issues, _ = compile_kg(data, entries, one)
        self.assertFalse(wrong["edges"])
        self.assertIn("unverified_quote", [issue["code"] for issue in issues])

    def test_source_alias_workflow_cli(self):
        scripts = Path(__file__).resolve().parent
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src, work, out = root / "input", root / "work", root / "out"
            src.mkdir()
            case = src / "case.json"
            case.write_text(json.dumps({"case_id": "alias-optics"}), encoding="utf-8")
            def run(script, *args):
                call = subprocess.run([sys.executable, "-B", str(scripts / script), *map(str, args)],
                                      capture_output=True, text=True, encoding="utf-8", errors="replace")
                self.assertEqual(call.returncode, 0, call.stdout + call.stderr)

            papers = [("north", FIRST[:1]), ("south", SECOND[:1])]
            _, _, draft = corpus_input(papers)
            aliases = {"north": "obsolete-Y", "south": "obsolete-X"}
            for sid, rows in papers:
                material = {"source_id": sid, "title": sid, "paragraphs": [
                    {"jats_id": row[0], "text": row[3]} for row in rows]}
                (src / (sid + ".json")).write_text(json.dumps(material), encoding="utf-8")
            for row in draft["relations"]:
                row["source_id"] = aliases[row["source_id"]]
            nested = {"anchor": "obsolete-Y:a1", "quote": FIRST[0][3]}
            draft["entities"] = [{"label": "Prism unit", "entity_type": "Concept", "evidence": [nested]}]
            draft["queries"] = [{"query_id": "old_query", "query_type": "paper_evidence", "source_id": "obsolete-X"}]
            run("prepare.py", "--input", src, "--case", case, "--work", work, "--out", out)
            (work / "kg_draft.json").write_text(json.dumps(draft), encoding="utf-8")
            run("finalize.py", "--case", case, "--work", work, "--out", out)
            graph = json.loads((out / "kg.json").read_text(encoding="utf-8"))
            self.assertEqual(graph["source_id_aliases"], {"obsolete-X": "south", "obsolete-Y": "north"})
            self.assertEqual([e["source_id"] for e in graph["edges"]], ["north", "south"])
            queries = json.loads((out / "executed_queries.json").read_text(encoding="utf-8"))["queries"]
            original = next(q for q in queries if q["query_id"] == "old_query")
            self.assertEqual(original["parameters"]["source_id"], "south")
            self.assertEqual(original["evidence_edges"][0]["paragraph_id"], "b1")

    def test_replay_and_anchor(self):
        quotes = {(sid, row[0]): row[3] for sid, rows in [("bench-a", FIRST), ("bench-b", SECOND)] for row in rows}
        for q in execute_all_queries(self.kg, []):
            self.assertEqual(execute_query(self.kg, query_id=q["query_id"], **q["parameters"]),
                             {k: v for k, v in q.items() if k != "parameters"})
            for row in q.get("evidence_edges", []) + [r for path in q.get("paths", []) for r in path]:
                self.assertIn(row["quote_snippet"], quotes[row["source_id"], row["paragraph_id"]])

    def test_no_edge_source_stays_partial(self):
        corpus, entries, draft = corpus_input([("bench-a", FIRST), ("bench-b", SECOND)])
        draft["relations"] = draft["relations"][:len(FIRST)]
        result, errors, _ = compile_kg(corpus, entries, draft)
        self.assertFalse(errors)
        self.assertEqual(result["status"], "partial")
        self.assertIn(("paper_without_edges", "bench-b"), [(u["code"], u.get("source_id")) for u in result["uncertainties"]])

    def test_incremental_boundary_retained(self):
        old, _, _ = compile_kg(*corpus_input([("bench-a", FIRST)], [BOUNDARY]))
        new_input = corpus_input([("bench-b", SECOND)])
        combined, errors, _ = compile_kg(*new_input, base_kg=old)
        self.assertFalse(errors)
        repeated, _, _ = compile_kg(*new_input, base_kg=combined)
        self.assertEqual(repeated["boundary_records"], [BOUNDARY])
        self.assertTrue({n["node_id"] for n in old["nodes"]} <= {n["node_id"] for n in repeated["nodes"]})
        self.assertEqual(len(repeated["edges"]), len(combined["edges"]))


if __name__ == "__main__":
    unittest.main()
