"""Create an original, deterministic PDF fixture and an oracle based on its drawing calls."""
from pathlib import Path
import json

from reportlab.lib.colors import Color
from reportlab.lib.pagesizes import letter
from reportlab.pdfbase.pdfmetrics import stringWidth
from reportlab.pdfgen.canvas import Canvas


import sys
HERE = Path(sys.argv[1]) if len(sys.argv) == 2 else Path.cwd()
HERE.mkdir(parents=True, exist_ok=True)
W, H = letter
LEFT, RIGHT = 52.0, 324.0
pdf = Canvas(str(HERE / "thermal-drift.pdf"), pagesize=letter, invariant=1)
pdf.setTitle("Thermal drift in matched probes")
pdf.setAuthor("A. Reid and J. Lorin (fictional fixture)")
oracle = []
page = 1


def draw(text, x, y, *, font="Times-Roman", size=11, kind="body"):
    pdf.setFont(font, size)
    pdf.drawString(x, y, text)
    width = stringWidth(text, font, size)
    oracle.append(dict(page=page, text=text, kind=kind, bbox=[
        x, H - y - 0.85 * size, x + width, H - y + 0.25 * size
    ]))


def linework():
    draw("INSTRUMENT METHODS LETTERS", LEFT, 757, font="Helvetica", size=8, kind="header")
    pdf.setLineWidth(0.5)
    pdf.line(LEFT, 747, W-LEFT, 747)
    draw("Laboratory communication", LEFT, 31, font="Helvetica", size=8, kind="footer")
    draw(str(page), 552, 31, font="Helvetica", size=8, kind="page_number")


def block(lines, x, y):
    for j, s in enumerate(lines):
        draw(s, x, y-17*j)


linework()
draw("Thermal drift in matched probes", LEFT, 704, font="Times-Bold", size=23, kind="heading")
draw("A. Reid and J. Lorin", LEFT, 679, font="Helvetica", size=11, kind="author")
draw("Measurement Laboratory, North Valley Institute", LEFT, 661, size=10, kind="affiliation")
draw("1. Calibration sequence", LEFT, 616, font="Times-Bold", size=15, kind="heading")

# Reverse drawing stream order deliberately; the page is read left first.
block(["Probe B was warmed on the same bench.", "Its zero point shifted by 3.2 mV.",
       "A fresh coupling pad was used for every run."], RIGHT, 581)
block(["Probe A was cooled inside a dry enclosure.", "Its zero point shifted by 1.4 mV.",
       "Both cables remained fixed during acquisition."], LEFT, 581)

draw("2. Transfer protocol across both temperature regimes", LEFT, 481,
     font="Times-Bold", size=16, kind="span_heading")
block(["The east station recorded a second series.", "The reference was sampled twice per minute.",
       "A third reading verified the bridge balance."], RIGHT, 445)
block(["The west station recorded the first series.", "Five readings defined its median offset.",
       "All values retained the original instrument units."], LEFT, 445)

draw("Table 1. Span and drift at two named stations", LEFT, 350, font="Times-Bold", size=13, kind="table_caption")
xs = [52, 231, 399, 560]
top = 332
for j in range(4):
    pdf.line(xs[0], top - 25*j, xs[-1], top-25*j)
for x in xs:
    pdf.line(x, top, x, top - 75)
for row, vals in enumerate([("Station", "Span (K)", "Drift (mV)"),
                            ("West", "8.50", "1.40"), ("East", "12.75", "3.20")]):
    for col, val in enumerate(vals):
        draw(val, xs[col]+7, top-17-25*row, font="Times-Bold" if row==0 else "Times-Roman", kind="cell")

pdf.showPage()
page = 2
linework()
draw("3. Independent control", LEFT, 702, font="Times-Bold", size=15, kind="heading")
block(["The control file preserves raw temperatures.", "Its identifier is QV-184 and the unit is kelvin.",
       "The meter recorded a reference span of 5.25 K."], LEFT, 659)
block(["A second reviewer repeated the arithmetic.", "The reported uncertainty stayed at 0.08 K.",
       "The authors retained all three controls."], RIGHT, 659)
draw("Equation 1. Offset from pre-run reference", LEFT, 533, font="Times-Bold", size=14, kind="equation_caption")
draw("d = T", 205, 494, font="Times-Italic", size=15, kind="equation")
draw("end", 239, 491, font="Times-Italic", size=9, kind="subscript")
draw("- T", 258, 494, font="Times-Italic", size=15, kind="equation")
draw("start", 280, 491, font="Times-Italic", size=9, kind="subscript")
draw("(1)", 514, 494, size=12, kind="equation_tag")
draw("References", LEFT, 415, font="Times-Bold", size=15, kind="heading")
draw("[1] Reid A. The portable reference bridge. Fixture Monographs. 2024.", LEFT, 387, kind="reference")
pdf.save()
(HERE / "oracle.json").write_text(json.dumps(oracle, indent=2), encoding="utf-8")
