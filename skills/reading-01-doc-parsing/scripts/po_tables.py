"""Table structure recovery for the PDF reading skill.

Primary backend : pdfplumber (when installed)
Fallback        : geometry-only row/cell split from MuPDF words, confidence 0.5

Every table keeps, per cell, the page and the bbox it came from, so a reviewer can
re-open the page. Tables that continue on a later page are merged back onto the
header row of the page where the table started.
"""
from __future__ import annotations

import re

CAPTION_RE = re.compile(
    r'^\s*(?P<label>Table|TABLE|Tab\.)\s*(?P<num>[0-9]+[A-Za-z]?|[IVX]+)\b'
)
CONT_RE = re.compile(r'\(\s*(?:cont|continued|cont\'d|续)\b|^\s*(?:continued|cont\.)', re.I)


def find_tables(path, pages, page_text_ok):
    """Return {pageno0: [table, ...]} for pages that carry tables."""
    out = {}
    try:
        import pdfplumber
    except Exception:
        return _fallback_tables(path, pages, page_text_ok)
    try:
        pdf = pdfplumber.open(path)
    except Exception:
        return _fallback_tables(path, pages, page_text_ok)
    try:
        for pno, page in enumerate(pdf.pages):
            if not page_text_ok(pno):
                continue
            try:
                found = page.find_tables()
            except Exception:
                found = []
            tables = []
            for tb in found:
                rows = []
                for r in tb.rows:
                    cells = []
                    for c in r.cells:
                        if c is None:
                            cells.append(None)
                            continue
                        x0, top, x1, bottom = c
                        try:
                            txt = (page.crop((x0, top, x1, bottom)).extract_text() or '').strip()
                        except Exception:
                            txt = ''
                        cells.append({'text': txt, 'bbox_page': [round(x0, 1), round(top, 1),
                                                                 round(x1, 1), round(bottom, 1)]})
                    rows.append(cells)
                tables.append({
                    'bbox': [round(v, 1) for v in tb.bbox],
                    'n_rows': len(rows),
                    'n_cols': max((len(r) for r in rows), default=0),
                    'rows': rows,
                    'backend': 'pdfplumber',
                    'confidence': 1.0,
                })
            if tables:
                out[pno] = tables
    finally:
        try:
            pdf.close()
        except Exception:
            pass
    return out


def _fallback_tables(path, pages, page_text_ok):
    """Split paragraphs of the page into pseudo tables using x-gaps (low confidence)."""
    out = {}
    for pno, page in enumerate(pages):
        if not page_text_ok(pno):
            continue
        words = page.get('words') or []
        if not words:
            continue
        rows = {}
        for w in words:
            x0, y0, x1, y1, txt = w[:5]
            key = round(y0 / 3.0)
            rows.setdefault(key, []).append((x0, y0, x1, y1, txt))
        candidate = []
        for key in sorted(rows):
            cells = sorted(rows[key], key=lambda t: t[0])
            if len(cells) < 3:
                continue
            groups = [[cells[0]]]
            for c in cells[1:]:
                if c[0] - groups[-1][-1][2] > 12:
                    groups.append([c])
                else:
                    groups[-1].append(c)
            if len(groups) >= 2:
                candidate.append(groups)
        if len(candidate) >= 2:
            text_rows = [[{'text': ' '.join(g[0][4] for g in grp) if False else
                           ' '.join(w[4] for w in grp),
                           'bbox_page': None} for grp in row] for row in candidate]
            xs0 = min(r[0][0][0] for r in candidate)
            xs1 = max(r[-1][-1][2] for r in candidate)
            ys0 = min(r[0][0][1] for r in candidate)
            ys1 = max(r[0][-1][3] for r in candidate)
            out[pno] = [{'bbox': [xs0, ys0, xs1, ys1],
                         'n_rows': len(text_rows),
                         'n_cols': max(len(r) for r in text_rows),
                         'rows': text_rows,
                         'backend': 'geometry-fallback',
                         'confidence': 0.5}]
    return out


def caption_index(blocks):
    """Map (label, number) -> list of caption block objects for table association."""
    caption_map = {}
    for blk in blocks:
        if blk.get('type') != 'caption':
            continue
        match = CAPTION_RE.match(blk.get('text', ''))
        if not match:
            continue
        key = (match.group('label').lower(), match.group('num').lower())
        caption_map.setdefault(key, []).append(blk)
    return caption_map


def classify_table_number(caption_text):
    """Extract normalized table identifier such as 'table-1' from caption text."""
    match = CAPTION_RE.match(caption_text or '')
    if not match:
        return None
    return f"table-{match.group('num').lower()}"


def merge_continuations(tables):
    """Merge tables that continue across pages.

    A table is treated as a continuation when it starts near the top of a page,
    carries no caption of its own, and matches the previous table column count.
    """
    ordered_tables = sorted(tables, key=lambda tbl: (tbl['page'], tbl['bbox'][1]))
    merged_tables = []
    for tbl in ordered_tables:
        prev_tbl = merged_tables[-1] if merged_tables else None
        same_shape = prev_tbl is not None and prev_tbl['n_cols'] == tbl['n_cols']
        near_top = tbl['bbox'][1] < 0.28 * tbl.get('page_height', 842)
        adjacent = prev_tbl is not None and tbl['page'] in (prev_tbl['page'], prev_tbl['page'] + 1)
        if (prev_tbl is not None and same_shape and near_top and adjacent and
                not tbl.get('caption') and prev_tbl.get('open', True)):
            for row in tbl['rows']:
                prev_tbl['rows'].append(row)
                prev_tbl['row_pages'].append(tbl['page'])
            prev_tbl['continuation_pages'].append(tbl['page'])
            prev_tbl['n_rows'] = len(prev_tbl['rows'])
            prev_tbl['confidence'] = min(prev_tbl['confidence'], tbl['confidence'])
            continue
        entry = dict(tbl)
        entry['row_pages'] = [entry['page']] * len(entry['rows'])
        entry['continuation_pages'] = []
        entry['open'] = True
        merged_tables.append(entry)
    for tbl in merged_tables:
        tbl.pop('open', None)
    return merged_tables


def structure(table):
    """Return header, body rows, and per-cell provenance in a normalized shape."""
    rows = table['rows']
    if not rows:
        return {'header': [], 'rows': [], 'row_pages': []}
    header_idx = 0
    best_score = -1
    for idx, row in enumerate(rows[:3]):
        filled_cnt = sum(1 for cell in row if cell and cell['text'])
        alpha_cnt = sum(1 for cell in row if cell and re.search(r'[^\W\d_]', cell['text']))
        row_score = filled_cnt + alpha_cnt
        if row_score > best_score:
            best_score, header_idx = row_score, idx
    header_cells = [cell['text'] if cell else '' for cell in rows[header_idx]]
    body_rows = [
        [cell['text'] if cell else '' for cell in row]
        for row in rows[header_idx + 1:]
    ]
    row_pages = table.get('row_pages') or [table['page']] * len(rows)
    return {
        'header': header_cells,
        'header_bbox': [cell['bbox_page'] if cell else None for cell in rows[header_idx]],
        'rows': body_rows,
        'row_pages': row_pages[header_idx + 1:],
        'header_page': row_pages[header_idx],
    }
