"""Render the actual editable DOCX with Word or LibreOffice and bind its PDF proof to the source hash."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
from zipfile import ZipFile


def digest(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def render_word(source,out,requested):
    source=source.resolve(strict=True)
    if source.suffix.lower()!=".docx":
        raise ValueError("Supply the final editable .docx")
    with ZipFile(source) as z:
        if z.testzip() or "word/document.xml" not in z.namelist():
            raise ValueError("The editable file is not a readable Word package")
    out.mkdir(parents=True,exist_ok=True)
    identity=digest(source)
    folder=out/identity[:20];folder.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=folder) as temp:
        tmp=Path(temp).resolve()
        paper=tmp/(source.stem+".pdf")
        office=shutil.which("soffice") or shutil.which("libreoffice")
        if office:
            renderer="LibreOffice"
            args=[office,"-env:UserInstallation="+(tmp/"office-profile").as_uri(),"--headless",
                  "--convert-to","pdf:writer_pdf_Export","--outdir",str(tmp),str(source)]
        elif os.name=="nt":
            renderer="Microsoft Word"
            args=[sys.executable,"-B",str(Path(__file__).resolve()),"--word-native",str(source),str(paper)]
        else:
            raise ValueError("Word/LibreOffice unavailable; retain the editable manuscript and report the missing native-rendered proof")
        result=subprocess.run(args,capture_output=True,timeout=120)
        if not paper.is_file() or not paper.read_bytes().startswith(b"%PDF-") or result.returncode:
            raise ValueError(renderer+" failed to produce a readable PDF: "+result.stderr.decode("utf8","replace")[-300:])
        count=None
        if shutil.which("pdfinfo"):
            info=subprocess.run(["pdfinfo",str(paper)],capture_output=True,check=True,timeout=20)
            match=re.search(rb"(?m)^Pages:\s*(\d+)",info.stdout)
            count=int(match[1]) if match else None
        if count is None:
            try:
                from pypdf import PdfReader
                count=len(PdfReader(paper).pages)
            except ImportError:
                pass
        if count==0:
            raise ValueError("Rendered PDF contains no pages")
        pages=sorted(set(requested))
        if pages and (pages[0]<1 or count and pages[-1]>count):
            raise ValueError("Requested proof page is outside the physical document")
        images=[]
        if pages and not shutil.which("pdftoppm"):
            raise ValueError("Install Poppler or omit --page to deliver the native-rendered PDF")
        for n in pages:
            prefix=tmp/f"page-{n:03d}"
            subprocess.run(["pdftoppm","-f",str(n),"-l",str(n),"-r","135","-singlefile","-png",str(paper),str(prefix)],
                           capture_output=True,check=True,timeout=60)
            png=prefix.with_suffix(".png")
            images.append(dict(page=n,path=png.name,sha256=digest(png)))
        if digest(source)!=identity:
            raise ValueError("The editable manuscript changed while rendering; export its new version")
        for image in images:
            (tmp/image["path"]).replace(folder/image["path"])
        pdf=folder/"preview.pdf";paper.replace(pdf)
        receipt=dict(renderer=renderer,source=source.name,source_sha256=identity,pdf=pdf.name,pdf_sha256=digest(pdf),
                     physical_pages=count,images=images)
        record=tmp/"preview.json";record.write_text(json.dumps(receipt,ensure_ascii=False,indent=2),encoding="utf8")
        record.replace(folder/record.name)
    return folder


def native(source,paper):
    try:
        import pythoncom
        from win32com.client import DispatchEx
    except ImportError as exc:
        raise ValueError("Install the optional pywin32 package for Microsoft Word, or use LibreOffice") from exc
    pythoncom.CoInitialize()
    app=None
    try:
        app=DispatchEx("Word.Application")
        app.Visible=False;app.DisplayAlerts=0;app.AutomationSecurity=3
        doc=app.Documents.Open(str(source),ReadOnly=True,AddToRecentFiles=False,Visible=False)
        doc.ExportAsFixedFormat(str(paper),17)
    finally:
        if app is not None:
            try:
                app.Quit(0)
            except Exception:
                if not paper.is_file():
                    raise
        pythoncom.CoUninitialize()


if __name__=="__main__":
    if len(sys.argv)==4 and sys.argv[1]=="--word-native":
        try:
            native(Path(sys.argv[2]),Path(sys.argv[3]))
        except (OSError,ValueError) as exc:
            raise SystemExit(str(exc))
        raise SystemExit(0)
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("source",type=Path);p.add_argument("--out",required=True,type=Path)
    p.add_argument("--page",type=int,action="append",default=[],help="Also render this 1-based physical page as PNG (repeatable)")
    a=p.parse_args()
    try:
        print(render_word(a.source,a.out,a.page))
    except (OSError,ValueError,subprocess.SubprocessError) as exc:
        p.exit(2,str(exc)+"\n")
