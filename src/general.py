"""General PDF extraction. One worksheet per page, with optional OCR."""
import io
import json
import os
import re
from bisect import bisect_left
from pathlib import Path
from statistics import median

import cv2
import numpy as np
import pymupdf as pdf
import pytesseract
from openpyxl import Workbook
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from openpyxl.styles import Font, PatternFill
from openpyxl.utils import get_column_letter

from src.roll_scan import recognize
from src.card_rows import card_rows, HEADERS, grid_rows, reconcile, table_roll, VoterRows
from src.config import TESSERACT_CMD

if TESSERACT_CMD:
    pytesseract.pytesseract.tesseract_cmd = TESSERACT_CMD
os.environ.setdefault("OMP_THREAD_LIMIT", "1")
BIAS, GAP, ALIGN = json.loads(Path(__file__).with_name("spacing.json").read_text())
NUMBER = re.compile(r'-?(?:0|[1-9]\d{0,2}(?:,\d{3})+|[1-9]\d*)(?:\.\d+)?')


def ocr(page, lang):
    rect = page.rect
    # Dense text pages are expensive to recognize and need column reading order.
    probe = page.get_pixmap(matrix=pdf.Matrix(480 / max(rect.width, rect.height, 1),
                                             480 / max(rect.width, rect.height, 1)),
                            colorspace=pdf.csGRAY)
    prose = np.frombuffer(probe.samples, np.uint8).mean() < 240
    scale = min((240 if prose else 300) / 72, (14_000_000 / max(rect.get_area(), 1)) ** .5,
                8000 / max(rect.width, rect.height, 1))
    pix = page.get_pixmap(matrix=pdf.Matrix(scale, scale), colorspace=pdf.csGRAY)
    gray = np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.width)
    ink = 255 - gray
    if prose:
        # Bridge small gaps in dotted borders. Only remove page-spanning lines.
        for shape in [(1, max(100, pix.width // 4)), (max(100, pix.height // 6), 1)]:
            bridge = np.ones(tuple(min(5, n) for n in shape), np.uint8)
            closed = cv2.morphologyEx(ink, cv2.MORPH_CLOSE, bridge)
            lines = cv2.morphologyEx(closed, cv2.MORPH_OPEN, np.ones(shape, np.uint8))
            ink[cv2.dilate(lines, np.ones((5, 5), np.uint8)) > 60] = 0
    else:
        # Short vertical kernels also erase strokes of larger fonts. Only use
        # them for boxed serial numbers with paired short horizontal rules.
        short = cv2.morphologyEx(ink, cv2.MORPH_OPEN,
                                 np.ones((1, max(54, pix.width // 38)), np.uint8))
        contours, _ = cv2.findContours((short > 100).astype(np.uint8),
                                       cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        rules = [(x, y, w) for x, y, w, h in map(cv2.boundingRect, contours)
                 if w < pix.width * .12 and h < 10]
        boxed = any(abs(x-a) < 5 and abs(w-c) < 5 and 20 < b-y < 80
                    for x, y, w in rules[:200] for a, b, c in rules[:200])
        if boxed:
            for shape in [(1, max(54, pix.width // 38)), (max(30, pix.height // 100), 1)]:
                lines = cv2.morphologyEx(ink, cv2.MORPH_OPEN, np.ones(shape, np.uint8))
                ink[cv2.dilate(lines, np.ones((3, 3), np.uint8)) > 80] = 0
        else:
            ink = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY_INV | cv2.THRESH_OTSU)[1]
            mask = np.zeros_like(ink)
            for shape in [(max(60, pix.width // 20), 1), (1, max(60, pix.height // 25))]:
                mask |= cv2.morphologyEx(ink, cv2.MORPH_OPEN, np.ones(shape, np.uint8))
            ink[cv2.dilate(mask, np.ones((5, 5), np.uint8)) > 0] = 0
    image = 255 - ink
    data = pytesseract.image_to_data(image, lang=lang, config="--psm 3" if prose else "--psm 6",
                                    output_type=pytesseract.Output.DICT, timeout=60)
    words = []
    for i, token in enumerate(data['text']):
        if token.strip():
            x, y, w, h = (data[k][i] for k in ('left', 'top', 'width', 'height'))
            # A small solid square or disc at the start of a line is a bullet.
            if (prose and data['word_num'][i] == 1 and len(token.strip()) <= 2
                    and 5 <= w <= 20 and .75 <= w/h <= 1.35
                    and (ink[y:y+h, x:x+w] > 100).mean() > .65):
                token = '•'
            block = data["block_num"][i] if prose else 0
            if prose:
                # Tesseract may group a running header and a page number as
                # one column. Read marginal lines across the page instead.
                center = (y + h/2) / pix.height
                if center < .035:
                    block = -1
                elif center > .965:
                    block = -2
            words.append((x, y, x+w, y+h, token.strip(), block))
    return words


def layout(words, lines_only=False, scanned=False):
    if not words:
        return []
    height = max(1, median(w[3]-w[1] for w in words))
    lines = []
    for word in sorted(words, key=lambda w: w[1]+w[3]):
        center = (word[1]+word[3])/2
        if not lines or center - lines[-1][0] > height * .55:
            lines.append((center, []))
        lines[-1][1].append(word)
    edges = [sorted(w[i] for w in words) for i in (0, 2)]

    def support(edge, x):
        tol = height * .23
        hits = bisect_left(edge, x+tol) - bisect_left(edge, x-tol) - 1
        return min(1, hits / max(2, len(lines)-1))

    rows = []
    for _, line in lines:
        cells = []
        prev = None
        for word in sorted(line):
            x, _, right, _, value = word[:5]
            if prev is not None:
                gap = (x-prev)/height / (2.5 if scanned else 1)
                aligned = max(support(edges[0], x), support(edges[1], prev))
                split = gap > .48 and BIAS + GAP * min(gap, 2) + ALIGN * aligned > 0
            if not cells or (not lines_only and split):
                cells.append([x, value])
            else:
                cells[-1][1] += ' ' + value
            prev = right
        rows.append(cells)
    # Recover blank cells when recurring left edges establish a column grid.
    width = max(map(len, rows))
    full = [row for row in rows if len(row) == width]
    anchors = [median(c[0] for c in col) for col in zip(*full)]
    result = []
    for row in rows:
        if len(full) >= 2 and 1 < len(row) < width <= 100:
            indices = [min(range(width), key=lambda i: abs(anchors[i]-x)) for x, _ in row]
            if len(set(indices)) == len(row) and all(
                    abs(anchors[i]-c[0]) < height for i, c in zip(indices, row)):
                values = [''] * width
                for i, cell in zip(indices, row):
                    values[i] = cell[1]
                result.append(values)
                continue
        result.append([c[1] for c in row])
    return result


def scan_rows(words, mode):
    if isinstance(words, dict):
        return grid_rows(words['cards'], words.get('deletions', False))
    if mode != 'lines' and words:
        cards = card_rows(words)
        if cards:
            return cards
    blocks = {}
    for w in words:
        blocks.setdefault(w[5], []).append(w)
    top = blocks.pop(-1, [])
    bottom = blocks.pop(-2, [])
    return [row for block in [top, *blocks.values(), bottom]
            for row in layout(block, mode == 'lines', scanned=True)]


def extract(page, mode, lang):
    words = page.get_text("words") if mode != 'ocr' else []
    scanned = mode == 'ocr' or (not words and mode != 'digital')
    if mode in ('auto', 'ocr') and page.rect.height > page.rect.width and page.get_images():
        lead = ' '.join(w[4] for w in words[:80]).lower()
        hint = 'assembly constituency' in lead or 'house number' in lead
        if hint or scanned:
            cards = recognize(page, lang, hint)
            if cards:
                return grid_rows(cards[0], cards[1] or 'list of deletions' in lead), True
    if scanned:
        words = ocr(page, lang)
        return scan_rows(words, mode), True
    if mode != 'lines' and words:
        cards = card_rows(words)
        if cards:
            return cards, False
    if mode == 'lines' or not words:
        return layout(words, True), False
    # Avoid table detection overhead on plain text and borderless reports.
    if not page.get_drawings():
        return layout(words), False
    tables = sorted((t for t in page.find_tables(use_layout=False).tables if t.row_count > 1
                     and t.col_count > 1), key=lambda t: t.bbox[1])
    if not tables:
        return layout(words), False
    other = [w for w in words if not any(
        t.bbox[0] <= (w[0]+w[2])/2 <= t.bbox[2] and
        t.bbox[1] <= (w[1]+w[3])/2 <= t.bbox[3] for t in tables)]
    rows = []
    for table in tables:
        top = table.bbox[1]
        rows.extend(layout([w for w in other if w[1] < top]))
        other = [w for w in other if w[1] >= top]
        for ri, row in enumerate(table.extract()):
            if ri < 3 and row.count(None) > len(row) / 2:
                # Grouped headers often have fewer ruling lines than the body.
                box = table.rows[ri].bbox
                grid = next((r.cells for r in table.rows[ri+1:] if all(r.cells)), None)
                if grid and len(row) >= 4:
                    labels = [[] for _ in grid]
                    header = [w for w in words if box[1] <= (w[1]+w[3])/2 < box[3]
                              and box[0] <= w[0] < box[2]]
                    bottom = max((w[1] for w in header), default=0)
                    for w in header:
                        if bottom-w[1] < (w[3]-w[1])*.6:
                            for j, bounds in enumerate(grid):
                                if bounds[0] <= (w[0]+w[2])/2 < bounds[2]:
                                    labels[j].append(w)
                                    break
                    if all(labels):
                        titles = []
                        for group, cell in zip(labels, grid):
                            parent = next((c for c in table.rows[ri].cells if c and
                                           c[0] <= (cell[0]+cell[2])/2 < c[2]), None)
                            prefix = [w for w in header if parent and parent[0] <= w[0] < parent[2]
                                      and bottom-w[1] >= (w[3]-w[1])*.6]
                            titles.append(' '.join(w[4] for w in sorted(prefix) + sorted(group)))
                        rows.append(titles)
                        continue
            # A single ruled band can contain several records. Only split when
            # occupied columns agree on the count and include numeric data.
            parts = [(value or '').splitlines() for value in row]
            counts = {len(col) for col in parts if col}
            numeric = sum(bool(col) and all(re.fullmatch(r'[\d,. %+-]+', v) for v in col)
                          for col in parts)
            if len(counts) == 1 and max(counts) > 1 and numeric >= 2:
                rows.extend([[col[j] if col else '' for col in parts] for j in range(max(counts))])
            elif counts:
                rows.append(row)
    rows.extend(layout(other))
    return rows, False


def write_sheet(sheet, rows, as_text):
    widths = {}
    for r, row in enumerate(rows, 1):
        for col, raw in enumerate(row, 1):
            value = ILLEGAL_CHARACTERS_RE.sub('', raw or '').strip()
            if not value:
                continue
            cell = sheet.cell(r, col)
            clean = value.replace(',', '')
            spaced = re.fullmatch(r'-?[1-9]\d{0,2}(?: \d{3})+', value)
            if spaced:
                clean = value.replace(' ', '')
            identifier = rows[0] == HEADERS and col in (2, 5)
            if not as_text and not identifier and (NUMBER.fullmatch(value) or spaced) and len(clean) <= 15:
                cell.value = float(clean) if '.' in clean else int(clean)
                if '.' in clean:
                    cell.number_format = '0.' + '0' * len(clean.split('.')[1])
            else:
                cell.value = value
                cell.data_type = 's'  # Never execute formulas supplied by PDFs.
            if r == 1:
                cell.fill = PatternFill('solid', fgColor='106C54')
                cell.font = Font(color='FFFFFF', bold=True)
            widths[col] = max(widths.get(col, 10), min(80, len(value)+4))
    for col, width in widths.items():
        sheet.column_dimensions[get_column_letter(col)].width = width
    sheet.freeze_panes = 'A2'


def convert(data, mode='auto', lang='eng', as_text=False, recognized=None, report=False):
    """Use supplied OCR for scanned pages and the original PDF for digital pages."""
    if recognized is not None and data is None:
        if not all(page is not None for page in recognized):
            raise ValueError('Missing source for digital pages.')
        return build_book(((scan_rows(page, mode), True) for page in recognized), as_text, report)
    with pdf.open(stream=data, filetype='pdf') as doc:
        if doc.needs_pass:
            raise ValueError('Unlock the password-protected PDF first.')
        if not 1 <= len(doc) <= 300:
            raise ValueError('Choose a PDF with 1–300 pages.')
        if recognized is not None and len(doc) != len(recognized):
            raise ValueError('Page count mismatch.')
        def pages():
            for i, page in enumerate(doc):
                if recognized is not None and recognized[i] is not None:
                    yield scan_rows(recognized[i], mode), True
                else:
                    yield extract(page, mode, lang)
        return build_book(pages(), as_text, report)


def build_book(pages, as_text, report=False):
    book = Workbook()
    book.remove(book.active)
    scanned, empty, total = [], [], 0
    rolls = []
    stats = {}
    for number, (rows, used_ocr) in enumerate(pages, 1):
        if used_ocr:
            scanned.append(number)
        if not rows:
            empty.append(number)
        total += len(rows)
        roll = rows if isinstance(rows, VoterRows) else table_roll(rows)
        if roll:
            rolls.append(roll)
        elif not rolls:
            write_sheet(book.create_sheet(f'Page {number}'), rows, as_text)
    if rolls:
        book = Workbook()
        sheet = book.active
        sheet.title = 'Voters'
        rows = reconcile(rolls)
        write_sheet(sheet, rows, as_text)
        sheet.auto_filter.ref = sheet.dimensions
        for col, width in zip('ABCDEFG', (14, 20, 42, 42, 23, 11, 14)):
            sheet.column_dimensions[col].width = width
        warning = PatternFill('solid', fgColor='FFF0A6')
        for values, row in zip(rows[1:], sheet.iter_rows(min_row=2)):
            for i in rows.flags.get(id(values), set()):
                row[i].fill = warning
            for i in (1, 4):
                row[i].number_format = '@'
        total = len(rows)-1
        stats = {'X-Voters': str(total),
                 'X-Excluded': str(sum(len(page.excluded) for page in rolls)),
                 'X-Review': str(sum(bool(rows.flags[id(row)]) for row in rows[1:]))}
        empty = []
    if not total and not rolls:
        raise ValueError('No readable text found. Check the document and OCR language.')
    out = io.BytesIO()
    book.save(out)
    result = out.getvalue(), len(book.sheetnames), total, scanned, empty
    return (*result, stats) if report else result


def sample():
    with pdf.open() as doc:
        page = doc.new_page(width=480, height=300)
        for i, row in enumerate([('Product', 'SKU', 'Units', 'Price'),
                                 ('Desk lamp', '00421', '24', '39.50'),
                                 ('Oak tray', '00187', '15', '18.00'),
                                 ('Notebook', '00862', '36', '8.25')]):
            for x, value in zip([40, 190, 290, 380], row):
                page.insert_text((x, 55+i*36), value, fontsize=12)
        return doc.tobytes()
