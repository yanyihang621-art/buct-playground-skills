"""End-to-end checks for original XML evidence, paper identity, and custom answer fields."""

import contextlib
import io
import json
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

from finalize import run_finalize
from prepare import run_prepare
from evidence import verify


def save(path, data):
    path.write_text(json.dumps(data), encoding="utf-8")


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


class CaseDelivery(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.input = self.root / "input"
        self.work = self.root / "work"
        self.out = self.root / "out"
        self.input.mkdir()
        self.case = self.input / "case.json"
        save(self.case, {"case_id": "optics"})

    def prepare(self):
        with contextlib.redirect_stdout(io.StringIO()):
            run_prepare(self.input, self.case, self.work, self.out, ocr_mode="off")
        return read(self.work / "index.json")

    def finalize(self):
        with contextlib.redirect_stdout(io.StringIO()):
            return run_finalize(self.case, self.work, self.out)

    def test_xml_row_and_caption_are_retraceable(self):
        cells = "".join(f"<tr><td>Filter {n}</td><td>{n * 2}</td></tr>" for n in range(1, 22))
        path = self.input / "optics.xml"
        path.write_text('<article><body><sec><p id="p1">We tested filters.</p>'
                        '<table-wrap id="T1"><caption><p>Reflectance of optical filters</p></caption>'
                        '<table><thead><tr><th>Filter</th><th>Reflectance (%)</th></tr></thead>'
                        f'<tbody>{cells}</tbody></table></table-wrap>'
                        '<fig id="F1"><caption><p>The filter reduces glare.</p></caption></fig>'
                        '<disp-formula id="E1"><tex-math>v=d/t</tex-math></disp-formula>'
                        '</sec></body></article>', encoding="utf-8")
        index = self.prepare()
        row = next(x for x in index if x["text"] == "Filter 21 | 42")
        self.assertIn("Reflectance (%)", row["column_context"])
        self.assertIsNone(row["page"])
        xml = ET.parse(path)
        self.assertEqual("".join(xml.find("." + row["xml_path"].removeprefix("/article")).itertext()), "Filter 2142")
        caption = next(x for x in index if x["location_type"] == "xml_figure")
        formula = next(x for x in index if x["location_type"] == "xml_formula")
        self.assertEqual(verify("v=d/t", formula["anchor"], formula["paper_id"], index)["match"], "exact")
        self.assertEqual(verify("d/t", formula["anchor"], formula["paper_id"], index)["match"], "too_short")
        self.assertEqual(verify("v=d/t", "p1", formula["paper_id"], index)["match"], "too_short")
        save(self.work / "kg_draft.json", {"relations": [{
            "subject": "filter", "relation": "decreases", "object": "glare",
            "source_id": caption["paper_id"], "paragraph_id": caption["anchor"], "quote": caption["text"],
        }]})
        self.assertEqual(self.finalize(), 0)
        edge = read(self.out / "kg.json")["edges"][0]
        self.assertEqual((edge["paragraph_id"], edge["location_type"], edge["pdf_page"]),
                         (caption["anchor"], "xml_figure", None))

    def test_doi_beats_role_and_conflicting_xml_is_not_attached(self):
        save(self.input / "corpus-manifest.json", {"sources": [
            {"id": "A", "role": "primary", "doi": "10.0000/a", "title": "A"},
            {"id": "B", "role": "secondary", "doi": "10.0000/b", "title": "B"},
        ]})
        for filename, suffix in (("primary", "b"), ("secondary", "a")):
            save(self.input / (filename + "-material.json"),
                 {"doi": "https://doi.org/10.0000/" + suffix, "paragraphs": [
                     {"jats_id": "p1", "text": f"This is optical apparatus {suffix}."}]})
        (self.input / "secondary-publisher.xml").write_text(
            '<article><front><article-meta><article-id pub-id-type="doi">10.0000/c</article-id>'
            '</article-meta></front><body><fig><caption><p>Unrelated calibration.</p></caption></fig></body></article>',
            encoding="utf-8")
        idx = self.prepare()
        self.assertFalse(any("Unrelated calibration" in x["text"] for x in idx))
        self.assertEqual({x["paper_id"]: x["text"] for x in idx},
                         {"A": "This is optical apparatus a.", "B": "This is optical apparatus b."})

    def test_generated_fields_and_required_scientific_answer(self):
        save(self.input / "bench.json", {"source_id": "bench", "paragraphs": [
            {"jats_id": "p1", "text": "The filter reduces glare."}]})
        fields = {"case_id": "string", "status": "string", "nodes": "array",
                  "queries": "array", "interpretation": "string"}
        save(self.case, {"case_id": "optics", "output_contract": {"type": "object",
             "additionalProperties": False, "required": list(fields),
             "properties": {k: {"type": v} for k, v in fields.items()}}})
        self.prepare()
        save(self.work / "kg_draft.json", {"relations": [{
            "subject": "filter", "relation": "decreases", "object": "glare", "source_id": "bench",
            "paragraph_id": "p1", "quote": "The filter reduces glare."}]})
        answer = {"fields": {"case_id": "copied-case", "status": "success",
                            "nodes": [{"node_id": "ghost"}], "queries": [{"query_id": "invented"}]}}
        save(self.work / "answer.json", answer)
        self.assertNotEqual(self.finalize(), 0)
        result = read(self.out / "result.json")
        self.assertEqual(result["case_id"], "optics")
        self.assertEqual(result["status"], "partial")
        self.assertEqual(result["nodes"], read(self.out / "kg.json")["nodes"])
        self.assertEqual(result["queries"], read(self.out / "executed_queries.json")["queries"])
        self.assertIn("missing_case_answer", [i["code"] for i in read(self.work / "validation_report.json")["must_fix"]])
        answer["fields"]["interpretation"] = "The tested filter reduced glare (bench:p1)."
        save(self.work / "answer.json", answer)
        self.assertEqual(self.finalize(), 0)
        self.assertEqual(read(self.out / "result.json")["status"], "success")

    def test_incremental_directory_skips_declared_prior_graph(self):
        save(self.input / "paper.json", {"source_id": "new", "paragraphs": [
            {"jats_id": "p1", "text": "The optical relay uses a mirror."}]})
        base = self.input / "previous-delivery.json"
        save(base, {"nodes": [], "edges": [], "sources_manifest": []})
        with contextlib.redirect_stdout(io.StringIO()):
            run_prepare(self.input, self.case, self.work, self.out, base_kg_path=base)
        corpus = read(self.work / "ingested" / "corpus.json")
        self.assertEqual([p["source_file"] for p in corpus["papers"]], ["paper.json"])


if __name__ == "__main__":
    unittest.main()
