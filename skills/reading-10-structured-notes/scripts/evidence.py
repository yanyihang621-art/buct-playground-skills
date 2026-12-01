"""Build passage indexes from literature sources and verify claim citations (Python 3.9+)."""

import argparse
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import unicodedata
import xml.etree.ElementTree as ET


MD_HEADING_PATTERN = re.compile(r"^\s{0,3}(#{1,6})\s+(.+?)\s*#*\s*$")
NUM_TOKEN_PATTERN = re.compile(
    r"(?:(?:<=|>=|[<>≤≥])\s*)?[+\-−]?[0-9]+(?:[.,][0-9]+)*(?:[eE][+\-−]?[0-9]+)?[%‰]?"
)
NESTED_JATS_CONTAINERS = {"fig", "fig-group", "table-wrap", "boxed-text", "list", "disp-quote"}
TRAVERSABLE_JATS_TAGS = NESTED_JATS_CONTAINERS | {
    "sec",
    "p",
    "table",
    "caption",
    "list-item",
    "table-wrap-foot",
}
ASCII_DIGITS = "0123456789"


def normalize_whitespace(raw_text):
    """Normalize text with Unicode NFC and collapse internal whitespace runs."""
    return " ".join(unicodedata.normalize("NFC", raw_text).split())


def extract_numeric_tokens(raw_text):
    """Extract normalized numerical and inequality tokens from claim or quote text."""
    tight_units = re.sub(r"(?<=[0-9])\s+([%‰])", r"\1", raw_text)
    tokens = set()
    for match in NUM_TOKEN_PATTERN.findall(tight_units):
        cleaned = (
            re.sub(r"\s+", "", match)
            .replace("≤", "<=")
            .replace("≥", ">=")
            .replace("−", "-")
            .lower()
        )
        tokens.add(cleaned)
    return tokens


def load_json_file(file_path):
    """Read a UTF-8 (with optional BOM) JSON file."""
    return json.loads(file_path.read_text(encoding="utf-8-sig"))


def _digit_boundaries_hold(passage_text, quote_str, start_pos, end_pos):
    """Ensure quote boundaries do not slice inside surrounding digits, signs, or decimals."""
    if quote_str[0].isdigit() and start_pos > 0:
        prev_ch = passage_text[start_pos - 1]
        if prev_ch in ASCII_DIGITS or prev_ch in ".+−-":
            return False
        if prev_ch == "," and start_pos >= 2 and passage_text[start_pos - 2] in ASCII_DIGITS:
            return False
    if quote_str[-1].isdigit() and end_pos < len(passage_text):
        next_ch = passage_text[end_pos]
        if next_ch in ASCII_DIGITS:
            return False
        if next_ch in ".," and end_pos + 1 < len(passage_text) and passage_text[end_pos + 1] in ASCII_DIGITS:
            return False
    return True


def quote_matches_passage(quote_str, passage_text):
    """Scan all candidate substring occurrences to verify verbatim quote alignment with numeric bounds."""
    search_from = 0
    quote_len = len(quote_str)
    while True:
        hit = passage_text.find(quote_str, search_from)
        if hit == -1:
            return False
        if _digit_boundaries_hold(passage_text, quote_str, hit, hit + quote_len):
            return True
        search_from = hit + 1


def split_text_passages(raw_text, parse_markdown=False):
    """Split Markdown or plain UTF-8 text into heading-scoped paragraphs with line spans."""
    heading_stack = []
    buffered_lines = []
    block_start = 0

    def emit_buffered(end_line):
        if not buffered_lines:
            return None
        block = {
            "section": [label for _, label in heading_stack],
            "locator": f"lines {block_start}-{end_line}",
            "text": normalize_whitespace("\n".join(buffered_lines)),
        }
        buffered_lines.clear()
        return block

    for line_idx, raw_line in enumerate([*raw_text.splitlines(), ""], start=1):
        heading_match = MD_HEADING_PATTERN.match(raw_line) if parse_markdown else None
        if heading_match or not raw_line.strip():
            emitted = emit_buffered(line_idx - 1)
            if emitted is not None:
                yield emitted
            if heading_match:
                depth = len(heading_match[1])
                heading_stack = [(lvl, lbl) for lvl, lbl in heading_stack if lvl < depth]
                heading_stack.append((depth, heading_match[2].strip()))
        else:
            if not buffered_lines:
                block_start = line_idx
            buffered_lines.append(raw_line)


def _strip_xml_namespaces(root_elem):
    for elem in root_elem.iter():
        elem.tag = elem.tag.rsplit("}", 1)[-1]


def _render_jats_leaf_text(elem):
    if elem.tag == "table":
        rendered_rows = []
        for row_elem in elem.iter("tr"):
            cell_texts = [normalize_whitespace("".join(cell.itertext())) for cell in row_elem]
            rendered_rows.append(" | ".join(cell_texts))
        return "\n".join(rendered_rows)
    chunks = [elem.text or ""]
    for child in elem:
        if child.tag not in NESTED_JATS_CONTAINERS:
            chunks.extend(child.itertext())
        chunks.append(child.tail or "")
    return normalize_whitespace("".join(chunks))


def _collect_jats_subtree(node, section_path, locator_str, deferred_rows):
    if node.tag == "sec":
        title_elem = node.find("./title")
        heading_text = normalize_whitespace("".join(title_elem.itertext())) if title_elem is not None else ""
        fallback = node.get("id") or locator_str.rsplit("/", 1)[-1]
        section_path = [*section_path, heading_text or fallback]

    label_text = node.findtext("./label")
    if label_text and node.tag in {"fig", "table-wrap"}:
        locator_str = f"{locator_str} ({normalize_whitespace(label_text)})"

    if node.tag in {"p", "caption", "table"}:
        rendered = _render_jats_leaf_text(node)
        if rendered.strip():
            elem_id = node.get("id")
            anchor_locator = f"JATS id={elem_id} ({locator_str})" if elem_id else f"JATS {locator_str}"
            yield {"section": section_path, "locator": anchor_locator, "text": rendered}
            if node.tag == "table":
                for row_num, row_line in enumerate(rendered.splitlines(), start=1):
                    if row_line.strip(" |"):
                        deferred_rows.append(
                            {
                                "section": section_path,
                                "locator": f"{anchor_locator}, row {row_num}",
                                "text": row_line,
                            }
                        )
        for child_idx, child_elem in enumerate(node, start=1):
            if child_elem.tag in NESTED_JATS_CONTAINERS:
                yield from _collect_jats_subtree(
                    child_elem,
                    section_path,
                    f"{locator_str}/{child_elem.tag}[child {child_idx}]",
                    deferred_rows,
                )
        return

    for child_idx, child_elem in enumerate(node, start=1):
        if child_elem.tag in TRAVERSABLE_JATS_TAGS:
            yield from _collect_jats_subtree(
                child_elem,
                section_path,
                f"{locator_str}/{child_elem.tag}[child {child_idx}]",
                deferred_rows,
            )


def extract_jats_passages(xml_path):
    """Extract ordered abstracts, body blocks, footnotes, and individual table rows from JATS XML."""
    root_elem = ET.parse(xml_path).getroot()
    _strip_xml_namespaces(root_elem)
    article_nodes = [root_elem] if root_elem.tag == "article" else root_elem.findall("./article")
    if len(article_nodes) != 1:
        raise ValueError("expected one JATS article per XML source")
    article_elem = article_nodes[0]
    deferred_rows = []

    for abs_idx, abstract_elem in enumerate(article_elem.findall("./front/article-meta/abstract"), start=1):
        yield from _collect_jats_subtree(
            abstract_elem,
            ["Abstract"],
            f"article-meta/abstract[{abs_idx}]",
            deferred_rows,
        )

    body_elem = article_elem.find("./body")
    if body_elem is not None:
        yield from _collect_jats_subtree(body_elem, [], "body", deferred_rows)

    for fn_idx, fn_elem in enumerate(article_elem.findall(".//fn"), start=1):
        fn_text = normalize_whitespace(" ".join("".join(p.itertext()) for p in fn_elem.findall("./p")))
        if fn_text:
            fn_id = fn_elem.get("id")
            fn_locator = f"JATS footnote {fn_idx}" + (f" id={fn_id}" if fn_id else "")
            yield {"section": ["Footnotes"], "locator": fn_locator, "text": fn_text}

    yield from deferred_rows


def read_pdf_text_pages(pdf_path):
    """Recover per-page text from a PDF using pdftotext first, then pypdf fallback."""
    pdftotext_bin = shutil.which("pdftotext")
    if pdftotext_bin:
        proc = subprocess.run(
            [pdftotext_bin, "-enc", "UTF-8", str(pdf_path.resolve()), "-"],
            capture_output=True,
            check=True,
            timeout=120,
        )
        extracted_pages = proc.stdout.decode("utf-8").split("\f")
        if len(extracted_pages) > 1 and extracted_pages[-1] == "":
            extracted_pages.pop()
        notes = (
            ["pdftotext emitted warnings. Verify affected material in the source PDF."]
            if proc.stderr.strip()
            else []
        )
        return extracted_pages, notes

    try:
        from pypdf import PdfReader
        from pypdf.errors import PdfReadError
    except ImportError as exc:
        raise ValueError(
            "PDF text indexing requires pdftotext or pypdf. Render or OCR the PDF with the available tools."
        ) from exc

    try:
        page_texts = [page.extract_text() or "" for page in PdfReader(pdf_path).pages]
        return page_texts, [
            "pypdf recovered text by physical page. Check multi-column order, figures and tables on the rendered PDF."
        ]
    except PdfReadError as exc:
        raise ValueError(f"PDF text recovery failed: {exc}") from exc


def extract_pdf_passages(pdf_path):
    """Segment extracted PDF pages into physical-page-tagged passages and track blank pages."""
    page_texts, notes = read_pdf_text_pages(pdf_path)
    collected = []
    empty_pages = []
    for page_num, page_body in enumerate(page_texts, start=1):
        page_blocks = list(split_text_passages(page_body))
        if not page_blocks:
            empty_pages.append(page_num)
        for block in page_blocks:
            block["locator"] = f"physical PDF page {page_num}, extracted {block['locator']}"
            collected.append(block)
    if empty_pages:
        notes.append(f"Pages without extractable text: {empty_pages}")
    return collected, notes


def construct_source_index(source_path, source_id):
    """Dispatch extraction by source file type and assign p0001+ sequential passage IDs."""
    ext = source_path.suffix.lower()
    notes = []
    if ext in {".xml", ".nxml"}:
        extracted = list(extract_jats_passages(source_path))
    elif ext in {".md", ".txt"}:
        extracted = list(split_text_passages(source_path.read_text(encoding="utf-8-sig"), parse_markdown=ext == ".md"))
    elif ext == ".pdf":
        extracted, notes = extract_pdf_passages(source_path)
    else:
        raise ValueError("use JATS XML, Markdown, UTF-8 text, or a searchable PDF")

    if not extracted:
        raise ValueError("no readable passages were extracted")

    for seq_num, item in enumerate(extracted, start=1):
        item["id"] = f"p{seq_num:04d}"
    return {
        "source_id": source_id,
        "filename": source_path.name,
        "warnings": notes,
        "passages": extracted,
    }


def _index_passages_by_anchor(index_docs):
    anchor_lookup = {}
    registered_sources = set()
    for index_doc in index_docs:
        src_id = index_doc["source_id"]
        if src_id in registered_sources:
            raise ValueError(f"duplicate source_id: {src_id}")
        registered_sources.add(src_id)
        for passage in index_doc["passages"]:
            anchor_key = (src_id, passage["id"])
            if anchor_key in anchor_lookup:
                raise ValueError(f"duplicate anchor: {src_id}/{passage['id']}")
            anchor_lookup[anchor_key] = normalize_whitespace(passage["text"])
    return anchor_lookup


def _audit_single_claim(claim_entry, anchor_lookup, failure_log):
    claim_id = claim_entry["id"]
    claim_text = claim_entry["claim"]
    evidence_list = claim_entry["evidence"]
    if not isinstance(claim_text, str) or not claim_text.strip() or not isinstance(evidence_list, list) or not evidence_list:
        failure_log.append(f"{claim_id}: expected a nonempty claim and evidence list")
        return 0

    verified_count = 0
    supported_numbers = set()
    for ev_item in evidence_list:
        anchor_key = (ev_item["source_id"], ev_item["anchor_id"])
        quote_text = normalize_whitespace(ev_item["quote"])
        if anchor_key not in anchor_lookup:
            failure_log.append(f"{claim_id}: unknown anchor {anchor_key[0]}/{anchor_key[1]}")
        elif not quote_text or not quote_matches_passage(quote_text, anchor_lookup[anchor_key]):
            failure_log.append(f"{claim_id}: quote does not match {anchor_key[0]}/{anchor_key[1]}")
        else:
            verified_count += 1
            supported_numbers.update(extract_numeric_tokens(quote_text))

    missing_numbers = extract_numeric_tokens(claim_text) - supported_numbers
    if missing_numbers:
        failure_log.append(f"{claim_id}: numbers absent from matching quotes: {', '.join(sorted(missing_numbers))}")
    return verified_count


def audit_evidence_claims(claim_entries, index_docs):
    """Validate every claim's cited anchors, exact quotes, and numerical token backing."""
    if not isinstance(claim_entries, list) or not claim_entries:
        raise ValueError("evidence JSON must be a nonempty list of claims")
    anchor_lookup = _index_passages_by_anchor(index_docs)
    failure_log = []
    seen_claim_ids = set()
    total_valid_citations = 0

    for entry in claim_entries:
        claim_id = entry["id"]
        if not isinstance(claim_id, str) or not claim_id.strip() or claim_id in seen_claim_ids:
            raise ValueError("claim ids must be nonempty unique strings")
        seen_claim_ids.add(claim_id)
        total_valid_citations += _audit_single_claim(entry, anchor_lookup, failure_log)

    return {
        "status": "fail" if failure_log else "pass",
        "claims": len(claim_entries),
        "valid_citations": total_valid_citations,
        "failures": failure_log,
    }


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    subcmds = cli.add_subparsers(dest="command", required=True)

    index_cmd = subcmds.add_parser("index", help="extract passages with stable locators")
    index_cmd.add_argument("source", type=Path)
    index_cmd.add_argument("--source-id")
    index_cmd.add_argument("--out", type=Path, required=True)

    check_cmd = subcmds.add_parser("check", help="verify quoted evidence and numeric tokens")
    check_cmd.add_argument("evidence", type=Path)
    check_cmd.add_argument("indexes", nargs="+", type=Path)

    parsed_args = cli.parse_args()
    try:
        if parsed_args.command == "index":
            if parsed_args.source.resolve() == parsed_args.out.resolve():
                raise ValueError("index output must differ from the source")
            index_payload = construct_source_index(
                parsed_args.source,
                parsed_args.source_id or parsed_args.source.name,
            )
            parsed_args.out.parent.mkdir(parents=True, exist_ok=True)
            parsed_args.out.write_text(
                json.dumps(index_payload, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
            print(json.dumps({"passages": len(index_payload["passages"]), "warnings": index_payload["warnings"]}))
            return 0

        report = audit_evidence_claims(
            load_json_file(parsed_args.evidence),
            [load_json_file(idx_path) for idx_path in parsed_args.indexes],
        )
        print(json.dumps(report, ensure_ascii=True, indent=2))
        return 1 if report["failures"] else 0
    except (OSError, ValueError, TypeError, KeyError, ET.ParseError, subprocess.SubprocessError) as exc:
        print(f"evidence: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
