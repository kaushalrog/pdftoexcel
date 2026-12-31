"""Run with python -m training.benchmark_workbook."""
from io import BytesIO
from time import perf_counter
from statistics import median

import pymupdf as pdf
from openpyxl import load_workbook
from src.general import convert


def fixture(n, ruled, scan):
    rows = [['Code', 'Item description', 'Qty', 'Amount']]
    for i in range(1, 21):
        item = ['Office chair', 'Oak table', 'Desk lamp', 'Steel shelf'][(n+i)%4]
        rows.append([f'{100*n+i:05}', item, str(10+i), f'{n*5+i*7}.25'])
    with pdf.open() as doc:
        page = doc.new_page()
        xs = [35, 150, 340, 440, 550]
        if ruled:
            for x in xs:
                page.draw_line((x, 40), (x, 670))
            for y in range(40, 671, 30):
                page.draw_line((35, y), (550, y))
        for j, row in enumerate(rows):
            for x, val in zip(xs, row):
                page.insert_text((x+8, 60+j*30), val, fontsize=11+n%3, fontname=['helv','cour'][n%2])
        if scan:
            image = page.get_pixmap(dpi=200).tobytes()
            page = doc.new_page()
            page.insert_image(page.rect, stream=image)
            doc.delete_page(0)
        return doc.tobytes(), rows


def score(content, expected):
    sheet = load_workbook(BytesIO(content)).active
    actual = {(c.row,c.column): str(c.value) for row in sheet for c in row if c.value is not None}
    truth = {(i,j): value for i,row in enumerate(expected,1) for j,value in enumerate(row,1)}
    keys = truth.keys() | actual.keys()
    return sum(actual.get(k) == truth.get(k) for k in keys), len(keys)


if __name__ == '__main__':
    for ruled, scan in [(False, False), (True, False), (False, True), (True, True)]:
        times = []
        correct = total = 0
        for n in range(6):
            data, expected = fixture(n, ruled, scan)
            start = perf_counter()
            content = convert(data)[0]
            times.append(perf_counter()-start)
            hits, count = score(content, expected)
            correct += hits
            total += count
        print(f'{ruled=} {scan=} {correct}/{total} {correct/total:.2%} median {median(times)*1000:.1f} ms')


def validation(n, scan):
    rows = [['Date', 'Reference', 'Branch', 'Debit', 'Balance']]
    for i in range(1, 16):
        rows.append([f'2025-07-{i:02}', f'TX{3781+n*16+i}',
                     ['New York', 'Boston', 'London'][(n+i)%3],
                     f'{i*13}.75', f'{9842-n-i*13}.25'])
    with pdf.open() as doc:
        page = doc.new_page()
        for j, row in enumerate(rows):
            for x, value in zip([35, 142, 260, 386, 478], row):
                page.insert_text((x, 56+j*24), value, fontsize=10+n%3,
                                 fontname=['tiro','helv'][n%2])
        if scan:
            image = page.get_pixmap(dpi=150+n*10).tobytes()
            page = doc.new_page()
            page.insert_image(page.rect, stream=image)
            doc.delete_page(0)
        return doc.tobytes(), rows


if __name__ == '__main__':
    for scan in [False, True]:
        correct = total = 0
        times = []
        for n in range(6):
            data, expected = validation(n, scan)
            start = perf_counter()
            content = convert(data)[0]
            times.append(perf_counter()-start)
            hits, count = score(content, expected)
            correct += hits
            total += count
        print(f'Validation {scan=} {correct}/{total} {correct/total:.2%} median {median(times)*1000:.1f} ms')
