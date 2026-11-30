"""Build addressable evidence blocks. Offsets and page numbers are one-based in locators."""
import argparse
import hashlib
import json
import re
import shutil
import subprocess
import unicodedata
import zipfile
from collections import Counter
from pathlib import Path
from xml.etree import ElementTree as ET


def clean(s):
    return " ".join(unicodedata.normalize("NFC", s).split())


def tag(node):
    return node.tag.rsplit("}", 1)[-1]


def mixed_text(node):
    kind=tag(node)
    if kind=="alternatives":
        candidates=list(node)
        pick=next((c for c in candidates if tag(c)=="tex-math"),None)
        if pick is None:
            pick=next((c for c in candidates if tag(c)=="math"),None)
        if pick is not None:
            return mixed_text(pick)
    body=(node.text or "")+"".join(mixed_text(c)+(c.tail or "") for c in node)
    if kind in {"sup","sub"}:
        return ("^(" if kind=="sup" else "_(")+body+")"
    if kind in {"msup","msub","mfrac","msubsup","mroot","msqrt"}:
        terms=[mixed_text(c) for c in node]
        if len(terms)==2 and kind in {"msup","msub"}:
            return terms[0]+("^(" if kind=="msup" else "_(")+terms[1]+")"
        if len(terms)==2 and kind=="mfrac":
            return "("+terms[0]+")/("+terms[1]+")"
        if len(terms)==3 and kind=="msubsup":
            return terms[0]+"_("+terms[1]+")^("+terms[2]+")"
        if kind=="msqrt":
            return "sqrt("+body+")"
        if len(terms)==2 and kind=="mroot":
            return "root("+terms[1]+", "+terms[0]+")"
    if kind in {"semantics","annotation-xml"} and len(node):
        return mixed_text(node[0])
    if kind in {"mtable","munder","mover","munderover","menclose","mmultiscripts"}:
        return "[MathML: inspect original "+kind+" layout]"
    return body


def content(node):
    return clean(mixed_text(node))


def heading(text):
    return bool(re.fullmatch(r"(?i)(?:abstract|introduction|materials and methods|methods|results|discussion|conclusions?|limitations|references|摘要|引言|方法|结果|讨论|结论|局限性|参考文献)", text)) or (
        len(text) < 95 and bool(re.match(r"^(?:\d+(?:\.\d+)*\.?\s+[A-Z\u3400-\u9fff]|第[一二三四五六七八九十0-9]+[章节])", text)))


def xml_blocks(path):
    root = ET.parse(path).getroot()
    if tag(root) not in {"article", "article-set"}:
        raise ValueError("Expected JATS article XML; supply readable text or the original PDF.")
    def walk(node, sections, loc):
        kind = tag(node)
        if kind in {"ref-list", "permissions", "history", "journal-meta", "custom-meta-group"}:
            return
        if kind in {"sec", "abstract", "boxed-text", "ack", "supplementary-material"}:
            label = next((content(n) for n in node if tag(n) == "title"), None)
            sections = sections + [label or {"abstract":"Abstract","ack":"Acknowledgments"}.get(kind, kind)]
        if kind in {"fig", "table-wrap"}:
            label = next((content(n) for n in node if tag(n) == "label"), kind)
            sections = sections + [label]
        if kind in {"p", "article-title", "tr", "disp-formula", "caption"}:
            if kind == "tr":
                text = " | ".join(content(n) for n in node if tag(n) in {"th","td"})
            elif kind in {"p","caption"}:
                # A floated figure, table or nested box has its own locator.
                text = clean((node.text or "") + "".join(
                    ("" if tag(n) in {"fig","table-wrap","boxed-text"} else mixed_text(n)) + (n.tail or "")
                    for n in node))
            else:
                text = content(node)
            if text:
                yield sections, loc, kind, text
            for i, n in enumerate(node, 1):
                if tag(n) in {"fig","table-wrap","boxed-text"}:
                    yield from walk(n, sections, f"{loc}/{tag(n)}[{i}]")
            return
        counts = Counter()
        for child in node:
            key = tag(child)
            counts[key] += 1
            if key == "title":
                continue
            yield from walk(child, sections, f"{loc}/{key}[{counts[key]}]")
    yield from walk(root, [], "/" + tag(root))


def text_blocks(path):
    sections, buffer = [], []
    first = 1
    lines = path.read_text(encoding="utf-8-sig").splitlines()
    for n, line in enumerate(lines + [""], 1):
        header = re.match(r"^\s{0,3}(#{1,6})\s+(.+?)\s*#*\s*$", line)
        plain = not header and heading(line.strip())
        if not line.strip() or header or plain:
            if buffer:
                yield sections[:], f"lines {first}-{n-1}", "paragraph", clean(" ".join(buffer))
                buffer = []
            if header:
                depth = len(header[1])
                sections = sections[:depth-1] + [header[2]]
            elif plain:
                sections = [line.strip()]
        else:
            if not buffer:
                first = n
            buffer.append(line)


def word_blocks(path):
    ns = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
    with zipfile.ZipFile(path) as book:
        body = ET.fromstring(book.read("word/document.xml")).find(ns + "body")
    sections = []
    def paragraph(node):
        return clean("".join(n.text or "" for n in node.iter(ns + "t")))
    for i, item in enumerate(body, 1):
        if tag(item) == "tbl":
            for j, row in enumerate(item.findall(ns + "tr"), 1):
                cells = [" / ".join(paragraph(p) for p in cell.findall(ns+"p")) for cell in row.findall(ns+"tc")]
                yield sections[:], f"body item {i}, table row {j}", "table-row", " | ".join(cells)
        elif tag(item) == "p":
            text = paragraph(item)
            style = item.find(f"{ns}pPr/{ns}pStyle")
            key = style.get(ns+"val","") if style is not None else ""
            match = re.search(r"(?i)(?:heading|标题)\s*([1-9])$", key)
            if match:
                sections = sections[:int(match[1])-1] + [text]
            elif text:
                yield sections[:], f"body paragraph {i}", "paragraph", text


def pdf_blocks(path, warnings, document=None):
    sections = []
    if shutil.which("pdftotext"):
        command = ["pdftotext","-bbox-layout","-enc","UTF-8",str(path.resolve()),"-"]
        result = subprocess.run(command, capture_output=True, timeout=180)
        if result.returncode:
            raise ValueError(result.stderr.decode(errors="replace")[:300])
        root = ET.fromstring(result.stdout)
        for p, page in enumerate((n for n in root.iter() if tag(n)=="page"), 1):
            if document is not None:
                document["pages"]=p
            count = 0
            for b, block in enumerate((n for n in page.iter() if tag(n)=="block"), 1):
                lines = [clean(" ".join(content(w) for w in line if tag(w)=="word")) for line in block if tag(line)=="line"]
                lines = [s for s in lines if s]
                if not lines:
                    continue
                if heading(lines[0]):
                    sections = [lines[0]]
                box = ",".join(block.get(k,"?") for k in ("xMin","yMin","xMax","yMax"))
                yield sections[:], f"PDF p.{p} block {b} bbox [{box}] pt, top-left", "text-layer", clean(" ".join(lines))
                count += sum(map(len, lines))
            if count < 30:
                warnings.append(f"PDF p.{p}: sparse text layer; render and inspect, OCR if necessary.")
        return
    try:
        import pdfplumber
    except ImportError as exc:
        raise ValueError("PDF text backend unavailable. Use Poppler pdftotext or pdfplumber.") from exc
    warnings.append("pdfplumber line-order fallback; check multi-column pages against a rendering.")
    with pdfplumber.open(path) as doc:
        if document is not None:
            document["pages"]=len(doc.pages)
        for p, page in enumerate(doc.pages, 1):
            lines = page.extract_text_lines(return_chars=False)
            if sum(len(line["text"]) for line in lines)<30:
                warnings.append(f"PDF p.{p}: sparse text layer; inspect original.")
            for i, line in enumerate(lines, 1):
                text = clean(line["text"])
                if heading(text):
                    sections = [text]
                bbox = ",".join(f"{line[k]:.1f}" for k in ("x0","top","x1","bottom"))
                yield sections[:], f"PDF p.{p} line {i} bbox [{bbox}] pt, top-left", "text-layer", text


def transcription_header(path):
    with path.open(encoding="utf-8-sig") as stream:
        header=stream.read(2400)
    # Only interpret labelled source metadata. A digest quoted in research prose
    # is not a declaration that the entire file is an OCR/visual transcription.
    parent=re.search(r"(?im)^\s*(?:Parent|原件)\s*[:：]\s*([^\r\n]+?\.pdf)(?=[.。；;\s]|$)",header)
    if not parent:
        return None
    digest=re.search(r"(?i)\bSHA[- ]?256\s*[:：=]\s*([a-f0-9]{64})(?![a-f0-9])",header)
    return dict(filename=parent[1].strip(),sha256=digest[1].lower() if digest else "")


def link_transcriptions(docs, blocks):
    for doc in docs:
        declared=doc.get("transcription_of")
        if not declared:
            continue
        matches=[d for d in docs if d.get("filename")==declared["filename"]
                 and d.get("sha256")==declared["sha256"] and declared["sha256"]]
        if not matches:
            doc["transcription_error"]="Transcription parent filename and SHA-256 do not match an indexed original."
            doc["warnings"].append(doc["transcription_error"])
            doc["status"]="review"
            continue
        parent=matches[0]
        for block in blocks:
            if not block["id"].startswith(doc["sha256"][:12]+"-"):
                continue
            block["original"]=dict(declared)
            labels=" / ".join(block.get("section",[]))
            marker=re.search(r"(?i)\bphysical (?:page|p\.)\s*(\d+)|物理页(?:码)?\s*(\d+)",labels)
            if marker:
                page=int(marker[1] or marker[2])
                block["original"]["page"]=page
                if not 1<=page or (parent.get("pages") and page>parent["pages"]):
                    block["origin_error"]="Physical page does not exist in the declared original."
            else:
                block["origin_error"]="Supply a physical page heading for this transcription passage."


def index(paths):
    docs, blocks = [], []
    used = set()
    for path in paths:
        warnings = []
        doc = {"filename":path.name,"warnings":warnings}
        docs.append(doc)
        try:
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
            doc["sha256"] = digest
            if digest in used:
                doc["status"] = "duplicate"
                continue
            used.add(digest)
            suffix = path.suffix.lower()
            if suffix == ".pdf":
                source = pdf_blocks(path, warnings, doc)
            elif suffix in {".xml",".nxml"}:
                source = xml_blocks(path)
            elif suffix == ".docx":
                source = word_blocks(path)
            elif suffix in {".md",".txt"}:
                parent=transcription_header(path)
                if parent:
                    doc["transcription_of"]=parent
                source = text_blocks(path)
            else:
                raise ValueError("Unsupported format; supply a traceable transcription or a supported source.")
            count = 0
            for section, locator, kind, text in source:
                if not text:
                    continue
                count += 1
                blocks.append({"id":f"{digest[:12]}-{count:04d}", "source":path.name,
                               "section":section, "locator":locator,"kind":kind,"text":text})
            doc["blocks"] = count
            doc["status"] = "review" if warnings else "indexed"
            if not count:
                doc["status"] = "unreadable"
        # Third-party PDF parsers have different exception types for encryption and damage.
        # Isolate errors per document so another supplied source can still be indexed.
        except Exception as exc:
            doc["status"] = "partial" if any(b["source"]==path.name for b in blocks) else "unreadable"
            warnings.append(str(exc)[:400])
    link_transcriptions(docs,blocks)
    return {"version":1,"sources":docs,"blocks":blocks}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("files", nargs="+", type=Path)
    parser.add_argument("-o","--output", required=True, type=Path)
    args=parser.parse_args()
    data=index(args.files)
    args.output.parent.mkdir(parents=True,exist_ok=True)
    args.output.write_text(json.dumps(data,ensure_ascii=False,indent=2),encoding="utf-8")
    print(json.dumps({"blocks":len(data["blocks"]),"sources":data["sources"]},ensure_ascii=True))
    return 0 if data["blocks"] else 2


if __name__=="__main__":
    raise SystemExit(main())
