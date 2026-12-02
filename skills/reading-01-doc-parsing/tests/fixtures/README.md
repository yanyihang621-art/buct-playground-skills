# Test fixtures

Both fixture PDFs are generated on demand by `tests/make_fixtures.py`. All sample copy was authored specifically for this project without third-party content, so the fixture scripts can be distributed cleanly.

| file | what it exercises |
|---|---|
| `two_column.pdf` | two-column body drawn in visual row order, full-width title,
spanning heading, figure caption, Table 1 spanning pages 1-2 without a repeated
header, footnote, running head, page number, display formula with sup/sub and `(2)` |
| `scanned.pdf` | page 2 rasterised, no text layer, OCR fallback branch |

`truth.json` records the expected reading order together with the expected Table 1 mapping.
