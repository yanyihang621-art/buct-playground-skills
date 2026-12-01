import hashlib
import importlib.util
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
ROOT=Path(__file__).resolve().parents[1]
SCRIPT=ROOT/'scripts/parse_pdf.py'
spec=importlib.util.spec_from_file_location('parser',SCRIPT)
module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
TEXT='This is a synthetic page with enough text to check extraction and evidence positions.'

def make_pdf(path):
    # Minimal real PDF fixture with one Helvetica text page, no dependencies.
    stream = ('BT /F1 12 Tf 50 700 Td (' + TEXT + ') Tj ET').encode('ascii')
    objects = [b'<< /Type /Catalog /Pages 2 0 R >>',
               b'<< /Type /Pages /Kids [3 0 R] /Count 1 >>',
               b'<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>',
               b'<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>',
               b'<< /Length ' + str(len(stream)).encode() + b' >>\nstream\n' + stream + b'\nendstream']
    data = b'%PDF-1.4\n'; offsets = [0]
    for number, obj in enumerate(objects, 1):
        offsets.append(len(data)); data += str(number).encode() + b' 0 obj\n' + obj + b'\nendobj\n'
    xref = len(data)
    data += b'xref\n0 6\n0000000000 65535 f \n'
    data += b''.join(('%010d 00000 n \n' % offset).encode() for offset in offsets[1:])
    data += b'trailer\n<< /Size 6 /Root 1 0 R >>\nstartxref\n' + str(xref).encode() + b'\n%%EOF\n'
    path.write_bytes(data)


class ParserTests(unittest.TestCase):
    def test_spanning_title_and_caption_preserve_column_order(self):
        blocks = [
            ("Title", (40, 30, 550, 45)), ("L1", (40, 55, 270, 70)), ("R1", (310, 55, 550, 70)),
            ("L2", (40, 160, 270, 175)), ("R2", (310, 160, 550, 175)), ("Caption", (40, 190, 550, 205)),
        ]
        page = [{"id": name, "type": "text", "bbox": bbox, "text": name} for name, bbox in blocks]
        self.assertEqual([block["id"] for block in module.reading_order_xy_cut(page, 600)],
                         ["Title", "L1", "L2", "R1", "R2", "Caption"])

    def test_typographic_lookup_returns_original_lines_without_folding_exponents(self):
        line = {"id": "L1", "bbox": [1, 2, 3, 4], "text": "The eﬃciency was measured in m²."}
        block = {"id": "B1", "type": "text", "source": "native", "lines": [line]}
        doc = {"source": {"sha256": "abc"}, "pages": [{"page": 1, "blocks": [block]}]}
        path = self.base / "doc.json"
        path.write_text(json.dumps(doc), encoding="utf-8")
        def lookup(quote, *options):
            result = subprocess.run([sys.executable, str(ROOT / "scripts/find_evidence.py"), "--document",
                                     str(path), "--quote", quote, *options], capture_output=True, text=True, encoding="utf-8")
            self.assertEqual(result.returncode, 0, result.stderr)
            return json.loads(result.stdout)
        self.assertEqual(lookup("efficiency")["match_count"], 0)
        hits = lookup("efficiency", "--match-mode", "typography")["matches"]
        self.assertEqual(hits[0]["lines"], [{"line_id": "L1", "bbox": line["bbox"], "text": line["text"]}])
        self.assertEqual(lookup("m2", "--match-mode", "typography")["match_count"], 0)

    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.base=Path(self.temp.name);self.pdf=self.base/'demo.pdf';make_pdf(self.pdf)
    def cli(self,extra=(),expected=0):
        proc=subprocess.run([sys.executable,str(SCRIPT),'--input',str(self.pdf),'--output',str(self.base/'parsed'),'--ocr','never','--no-tables']+list(extra),capture_output=True,text=True,encoding='utf-8')
        self.assertEqual(proc.returncode,expected,proc.stdout+proc.stderr)
        return proc
    @unittest.skipUnless(shutil.which('pdftotext'),'Poppler required')
    def test_real_poppler(self):
        self.cli(['--backend','pdftotext'])
        doc=json.loads((self.base/'parsed/document.json').read_text(encoding='utf-8'))
        self.assertEqual(doc['source']['sha256'],hashlib.sha256(self.pdf.read_bytes()).hexdigest())
        self.assertEqual(doc['pages'][0]['page'],1)
        self.assertIn('synthetic',doc['pages'][0]['blocks'][0]['text'])
        self.assertTrue(doc['pages'][0]['reading_order'])
        qc=json.loads((self.base/'parsed/qc_report.json').read_text(encoding='utf-8'))
        self.assertFalse(qc['backend_capabilities']['embedded_image_inventory'])
        manifest=json.loads((self.base/'parsed/manifest.json').read_text(encoding='utf-8'))
        for name,record in manifest['files'].items():
            self.assertEqual(record['sha256'],hashlib.sha256((self.base/'parsed'/name).read_bytes()).hexdigest())
    @unittest.skipUnless(module.import_pymupdf(), 'PyMuPDF required')
    def test_real_pymupdf_anchored_lookup(self):
        self.cli(['--backend','pymupdf'])
        result = subprocess.run([sys.executable, str(ROOT/'scripts/find_evidence.py'),
                                 '--document', str(self.base/'parsed/document.json'),
                                 '--quote', 'SYNTHETIC   PAGE'], capture_output=True, text=True, encoding='utf-8')
        self.assertEqual(result.returncode, 0, result.stderr)
        found = json.loads(result.stdout)
        self.assertEqual(found['match_count'], 1)
        hit = found['matches'][0]
        self.assertEqual(hit['pdf_page'], 1)
        self.assertIn(TEXT, hit['lines'][0]['text'])
        self.assertEqual(len(hit['lines'][0]['bbox']), 4)
    @unittest.skipUnless(module.import_pymupdf(), 'PyMuPDF required')
    def test_real_pymupdf_table_cells_follow_row_column_geometry(self):
        fitz = module.import_pymupdf()
        with fitz.open() as source:
            page = source.new_page()
            for x in (50, 150, 250):
                page.draw_line((x, 70), (x, 150))
            for y in (70, 110, 150):
                page.draw_line((50, y), (250, y))
            for x, y, text in ((62, 94, 'A'), (163, 94, 'B'), (62, 134, 'C'), (163, 134, 'D')):
                page.insert_text((x, y), text)
            source.save(self.pdf)
        output = self.base / 'detected'
        proc = subprocess.run([sys.executable, str(SCRIPT), '--input', str(self.pdf), '--output',
                               str(output), '--backend', 'pymupdf', '--ocr', 'never'],
                              capture_output=True, text=True, encoding='utf-8')
        self.assertEqual(proc.returncode, 0, proc.stderr)
        tables = json.loads((output/'tables.json').read_text(encoding='utf-8'))
        self.assertEqual(len(tables), 1)
        cells = tables[0]['cell_objects']
        self.assertEqual([cell['value'] for cell in cells], ['A', 'B', 'C', 'D'])
        self.assertEqual([cell['bbox'][:2] for cell in cells], [[50,70],[150,70],[50,110],[150,110]])
        self.assertTrue(all(cell['source_line_ids'] for cell in cells))
    def test_fallback_preserves_disagreement_and_distinct_table_ids(self):
        primary = [{'page': 1, 'id': 'p0001_t01', 'bbox': [0, 0, 10, 10], 'rows': [['A']]}]
        fallback = [
            {'page': 1, 'id': 'p0001_t01', 'bbox': [0, 0, 10, 10], 'rows': [['B']], 'engine': 'other'},
            {'page': 1, 'id': 'p0001_t02', 'bbox': [0, 20, 10, 30], 'rows': [['C']], 'engine': 'other'},
        ]
        module.append_fallback_tables(primary, fallback)
        self.assertEqual([table['id'] for table in primary], ['p0001_t01','p0001_t02'])
        self.assertEqual(primary[0]['fallback_review_candidate']['rows'], [['B']])

    def test_original_and_ocr_evidence_layers_are_distinguished(self):
        source_sha = hashlib.sha256(self.pdf.read_bytes()).hexdigest()
        def block(block_id, source, text):
            return {"id": block_id, "source": source, "type": "text", "lines": [
                {"id": block_id + "-l1", "bbox": [0,0,100,20], "text": text}
            ]}
        document = {
            "source": {"sha256": source_sha},
            "pages": [{"page": 3, "blocks": [block("ocr", "tesseract_ocr", "Measurement 16")],
                       "original_text_blocks_preserved": [block("orig", "pdf_text_layer", "Measurement 18")]}],
        }
        path = self.base / 'document.json'
        path.write_text(json.dumps(document), encoding='utf-8')
        command = [sys.executable, str(ROOT/'scripts/find_evidence.py'), '--document', str(path),
                   '--quote', 'measurement', '--text-layer', 'both', '--source-pdf', str(self.pdf)]
        completed = subprocess.run(command, capture_output=True, text=True, encoding='utf-8')
        self.assertEqual(completed.returncode, 0, completed.stderr)
        found = json.loads(completed.stdout)
        self.assertTrue(found['source_pdf_verified'])
        self.assertEqual([('ocr', 'Measurement 16'), ('original', 'Measurement 18')],
                         [(x['text_layer'], x['lines'][0]['text']) for x in found['matches']])
        self.pdf.write_bytes(b'changed bytes')
        failed = subprocess.run(command, capture_output=True, text=True, encoding='utf-8')
        self.assertEqual(failed.returncode, 2)
        self.assertIn('differs from the document index', failed.stderr)
    def test_nonempty_directory_rejected_without_changes(self):
        out=self.base/'parsed';out.mkdir();sentinel=out/'keep.txt';sentinel.write_text('unchanged')
        self.cli(expected=2);self.assertEqual(sentinel.read_text(),'unchanged')
        self.assertEqual(list(out.iterdir()),[sentinel])
    def test_missing_input(self):
        self.pdf.unlink();self.cli(expected=2)
    def test_invalid_range(self): self.cli(['--first-page','0'],2)
    def test_negative_threshold(self): self.cli(['--ocr-threshold','-1'],2)
    def test_invalid_dpi(self): self.cli(['--dpi','20'],2)
    def test_table_nulls_are_not_copied(self):
        text=module.tables_markdown([{'id':'t','page':1,'rows':[['x',None],['',3]],'bbox':[0,0,10,10],'engine':'synthetic','verification':'unverified'}])
        self.assertIn('x',text);self.assertNotIn('None',text)
    def test_xy_cut_preserves_each_block(self):
        blocks=[{'id':str(i),'type':'text','bbox':box} for i,box in enumerate([[30,30,200,50],[30,60,200,80],[300,30,450,50],[300,60,450,80]])]
        ordered=module.reading_order_xy_cut(blocks,500)
        self.assertEqual([b['id'] for b in ordered],['0','1','2','3'])
    @unittest.skipUnless(shutil.which('pdftotext'),'Poppler required')
    def test_truncated_range_partial(self):
        self.cli(['--backend','pdftotext','--last-page','3'])
        qc=json.loads((self.base/'parsed/qc_report.json').read_text(encoding='utf-8'))
        self.assertEqual(qc['status'],'partial')
        self.assertIn('requested_page_range_truncated',[w['code'] for w in qc['warnings']])
    def test_pymupdf_pure_json_stdout_and_protect_existing_output(self):
        if module.import_pymupdf() is None:
            self.skipTest('PyMuPDF not installed')
        proc = self.cli(['--backend', 'pymupdf', '--ocr', 'never'])
        summary = json.loads(proc.stdout)
        self.assertEqual(summary['backend'], 'pymupdf')
        self.assertEqual(summary['pages'], 1)
        proc2 = self.cli(['--backend', 'pymupdf', '--ocr', 'never'], expected=2)
        self.assertEqual(proc2.returncode, 2)
        self.assertIn("fresh empty output directory", proc2.stderr)
    def test_validate_result_init_and_check_harness_contract(self):
        validator = ROOT / 'scripts/validate_result.py'
        case_path = self.base / 'case.json'
        out_dir = self.base / 'out'
        case_path.write_text(json.dumps({
            'case_id': 'doc-01',
            'output_contract': {
                'type': 'object',
                'properties': {'status': {'type': 'string'}, 'answer': {'type': 'string'}, 'note': {'type': ['string', 'null']}},
                'required': ['status', 'answer'],
            },
        }), encoding='utf-8')
        p_init = subprocess.run([sys.executable, '-B', str(validator), 'init', '--case', str(case_path), '--input', str(self.base), '--output', str(out_dir)], capture_output=True, text=True, encoding='utf-8')
        self.assertEqual(p_init.returncode, 0, p_init.stderr)
        init_out = json.loads(p_init.stdout)
        self.assertEqual(init_out['pdf_count'], 1)
        self.assertEqual(init_out['result_checkpoint'], 'created_partial')
        doc_path = self.base / 'doc.json'
        doc_path.write_text(json.dumps({'pages': [{'page': 1}]}), encoding='utf-8')
        # Valid check with harness-contract
        p_ok = subprocess.run([sys.executable, '-B', str(validator), 'check', '--harness-contract', '--case', str(case_path), '--result', str(out_dir / 'result.json'), '--output-dir', str(out_dir), '--document', str(doc_path)], capture_output=True, text=True, encoding='utf-8')
        self.assertEqual(p_ok.returncode, 0, p_ok.stdout + p_ok.stderr)
        # Out-of-range page should fail
        bad_res = json.loads((out_dir / 'result.json').read_text(encoding='utf-8'))
        bad_res['evidence'] = [{'pdf_page': 9}]
        (out_dir / 'result.json').write_text(json.dumps(bad_res), encoding='utf-8')
        p_bad = subprocess.run([sys.executable, '-B', str(validator), 'check', '--harness-contract', '--case', str(case_path), '--result', str(out_dir / 'result.json'), '--output-dir', str(out_dir), '--document', str(doc_path)], capture_output=True, text=True, encoding='utf-8')
        self.assertEqual(p_bad.returncode, 1)
        self.assertIn('outside parsed document pages', p_bad.stdout)

        doc_path.write_text(json.dumps({'pages': [{'page': 1}], 'source': {'sha256': '0' * 64}}), encoding='utf-8')
        bad_res['evidence'][0]['pdf_page'] = 1
        (out_dir / 'result.json').write_text(json.dumps(bad_res), encoding='utf-8')
        p_hash = subprocess.run([sys.executable, '-B', str(validator), 'check', '--harness-contract',
                                 '--case', str(case_path), '--result', str(out_dir / 'result.json'),
                                 '--output-dir', str(out_dir), '--document', str(doc_path), '--source-pdf', str(self.pdf)],
                                capture_output=True, text=True, encoding='utf-8')
        self.assertEqual(p_hash.returncode, 1)
        self.assertIn('source PDF SHA-256 differs', p_hash.stdout)

if __name__=='__main__': unittest.main(verbosity=2)
