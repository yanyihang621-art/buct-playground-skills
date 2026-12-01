import copy
import importlib.util
import csv
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[1]
SPEC=importlib.util.spec_from_file_location('prepare_source',ROOT/'scripts/prepare_source.py')
prepare=importlib.util.module_from_spec(SPEC);SPEC.loader.exec_module(prepare)

class TranslationTests(unittest.TestCase):
    def test_grouped_decimal_and_translated_citation_delimiters(self):
        self.source["source"] = "A mass of 1,234.56 mg was reported [2–4]."
        self.translation.update(source=self.source["source"], target="报告的质量为 1234.56 mg［2—4］。")
        self.audit()
        self.translation["target"] = "报告的质量为 1,234.57 mg［2—4］。"
        self.audit(1, "number_mismatch")
        self.translation["target"] = "报告的质量为 1234.56 mg，对应数值 2 和 4。"
        self.audit(1, "citation_mismatch")

    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.base=Path(self.temp.name)
        self.source={'unit_id':'P0001-S01','paragraph_id':'P0001','pages':[1],'source_type':'text','section':'Methods','kind':'body','source':'Use 2 mg and 5 mL.','status':'pending'}
        self.translation={**self.source,'target':'使用2 mg和5 mL。','status':'translated','term_ids':[],'translation_note':'保留数值和剂量单位。','relation_checked':True}
        self.glossary=self.base/'glossary.csv'
        self.glossary.write_text('term_id,source,target,source_variants,forbidden_targets,basis\n',encoding='utf-8')
    def write(self):
        for name,row in [('units',self.source),('translation',self.translation)]:
            (self.base/(name+'.jsonl')).write_text(json.dumps(row,ensure_ascii=False)+'\n',encoding='utf-8')
    def audit(self,expected=0,code=None,rewrite=True,extra=()):
        if rewrite:self.write()
        proc=subprocess.run([sys.executable,str(ROOT/'scripts/audit_translation.py'),'--units',str(self.base/'units.jsonl'),'--translations',str(self.base/'translation.jsonl'),'--glossary',str(self.glossary),'--out',str(self.base/'audit.json')]+list(extra),capture_output=True,text=True,encoding='utf-8')
        self.assertEqual(proc.returncode,expected,proc.stdout+proc.stderr)
        report=json.loads((self.base/'audit.json').read_text(encoding='utf-8'))
        if code:self.assertIn(code,[x['code'] for x in report['errors']])
        return report
    def render(self,expected=0):
        proc=subprocess.run([sys.executable,str(ROOT/'scripts/render_bilingual.py'),'--units',str(self.base/'units.jsonl'),'--translations',str(self.base/'translation.jsonl'),'--glossary',str(self.glossary),'--audit',str(self.base/'audit.json'),'--case-id','demo','--source-name','demo.txt','--out',str(self.base/'bilingual.md')],capture_output=True,text=True,encoding='utf-8')
        self.assertEqual(proc.returncode,expected,proc.stdout+proc.stderr)
    def test_positive_audit_render(self):
        self.audit();self.render();self.assertIn('使用2 mg',(self.base/'bilingual.md').read_text(encoding='utf-8'))
    def test_pymupdf_fallback_preserves_requested_page(self):
        try:
            import pymupdf
        except ImportError:
            self.skipTest("PyMuPDF is optional")
        pdf = self.base / "two-pages.pdf"
        with pymupdf.open() as document:
            for text in ("First source page", "Second source page"):
                document.new_page().insert_text((50, 50), text)
            document.save(pdf)
        with patch.object(prepare.shutil, "which", return_value=None):
            raw, warning, backend = prepare.extract_pdf(pdf, self.base / "raw.txt",
                                                        SimpleNamespace(layout=False, first_page=2, last_page=2))
        self.assertEqual(backend, "pymupdf")
        self.assertIn("Second source page", raw)
        self.assertNotIn("First source page", raw)
        self.assertIn("fallback", warning)
        self.assertTrue(raw.endswith("\f"), "page separator must also preserve a final blank PDF page")
    def test_quantity_unit_swap(self):
        self.translation['target']='使用5 mg和2 mL。';self.audit(1,'unit_mismatch')
    def test_missing_traceability(self):
        del self.translation['pages'];self.audit(1,'source_field_missing')
    def test_source_changed(self):
        self.translation['source']='Different source.';self.audit(1,'source_field_changed')
    def test_stale_audit(self):
        self.audit();self.translation['target']='错误译文。';self.write();self.render(1)
    def test_glossary_changed_after_audit(self):
        self.audit();self.glossary.write_text(self.glossary.read_text()+'t1,Use,使用,,,synthetic\n',encoding='utf-8');self.render(1)
    def test_missing_number(self):
        self.translation['target']='使用mg和mL。';self.audit(1,'number_mismatch')

    def test_target_cannot_drop_a_repeated_figure_reference(self):
        self.source['source'] = 'Figure 2(a) is shown. Figure 2(a) is compared with Table 2.'
        self.translation.update(source=self.source['source'], target='图 2（a）有展示。它与 2 对应的表 2 比较。')
        self.audit(1, 'label_mismatch')

    def test_supplement_panel_and_equation_have_equivalent_chinese_labels(self):
        self.source['source'] = 'Use Fig. S2a and Equation (3).'
        self.translation.update(source=self.source['source'], target='使用图 S2a 和式（3）。')
        self.audit()
    def test_locked_glossary(self):
        self.glossary.write_text(self.glossary.read_text()+'t1,Use,使用,,,synthetic\n',encoding='utf-8');self.audit(1,'term_id_missing')
    def test_pending_not_complete(self):
        self.translation.update(status='pending',target='');report=self.audit(2,extra=['--require-complete']);self.assertFalse(report['complete'])
        self.assertEqual(report['summary']['metrics']['number_preservation_rate'], 0)
    def test_preserved_bibliography_not_required_to_translate_terms(self):
        self.glossary.write_text(self.glossary.read_text()+'t1,Use,使用,,,synthetic\n',encoding='utf-8')
        self.translation.update(status='preserved',target=self.source['source'])
        report=self.audit()
        self.assertIsNone(report['summary']['metrics']['locked_term_compliance_rate'])
        self.assertEqual(report['summary']['metrics']['number_preservation_rate'], 1)
    def test_duplicate_json_key(self):
        self.write();(self.base/'translation.jsonl').write_text('{"unit_id":"x","unit_id":"y"}\n',encoding='utf-8');self.audit(1,'input_error',rewrite=False)
    def test_extraction_fresh_directory(self):
        source=self.base/'source.txt';source.write_text('Synthetic heading\n\nThis text has enough content for extraction.',encoding='utf-8')
        command=[sys.executable,str(ROOT/'scripts/prepare_source.py'),'--source',str(source),'--out',str(self.base/'source')]
        proc=subprocess.run(command,capture_output=True,text=True);self.assertEqual(proc.returncode,0,proc.stderr)
        before=(self.base/'source/units.jsonl').read_bytes()
        proc=subprocess.run(command,capture_output=True,text=True);self.assertEqual(proc.returncode,3)
        self.assertEqual(before,(self.base/'source/units.jsonl').read_bytes())
    def test_empty_source_manifest(self):
        source=self.base/'empty.txt';source.write_text('',encoding='utf-8')
        proc=subprocess.run([sys.executable,str(ROOT/'scripts/prepare_source.py'),'--source',str(source),'--out',str(self.base/'source')],capture_output=True,text=True)
        self.assertEqual(proc.returncode,2)
        self.assertEqual(json.loads((self.base/'source/manifest.json').read_text(encoding='utf-8'))['status'],'failed')
    def blocks(self, texts, pages=None):
        return [{'pages':[page],'kind':'body','source':text,'normalization':[]}
                for page,text in zip(pages or range(1,len(texts)+1),texts)]
    def test_continuation_across_three_pages(self):
        blocks,_=prepare.merge_cross_page(self.blocks(['We observe','a continued','response.']))
        self.assertEqual(len(blocks),1)
        self.assertEqual(blocks[0]['pages'],[1,2,3])
        self.assertEqual(blocks[0]['source'],'We observe a continued response.')
    def test_missing_intervening_page_not_merged(self):
        blocks,warnings=prepare.merge_cross_page(self.blocks(['We observe','a response.'],[1,3]))
        self.assertEqual(len(blocks),2)
        self.assertTrue(warnings)
    def test_cross_page_hyphen_requires_review(self):
        blocks,warnings=prepare.merge_cross_page(self.blocks(['The inter-','vention worked.']))
        self.assertIn('inter-',blocks[0]['source'])
        self.assertIn('cross_page_hyphen_requires_review',[w['type'] for w in warnings])

if __name__=='__main__':unittest.main(verbosity=2)
