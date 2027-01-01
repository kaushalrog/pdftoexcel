from io import BytesIO
import shutil

from fastapi.testclient import TestClient
from openpyxl import load_workbook
import pymupdf as pdf
import pytest

from server import app
from src.general import convert, sample
from training.benchmark_workbook import fixture, score


def test_api_workbook():
    with TestClient(app) as client:
        response = client.post('/api/workbook', files={'file': ('demo.pdf', sample())})
        assert response.status_code == 200
        assert response.headers['X-Rows'] == '4'
        sheet = load_workbook(BytesIO(response.content)).active
        assert list(sheet.values)[1] == ('Desk lamp', '00421', 24, 39.5)
        assert client.post('/api/workbook', files={'file': ('x.pdf', b'bad')}).status_code == 400


@pytest.mark.parametrize('ruled', [True, False])
def test_tables(ruled):
    data, expected = fixture(1, ruled, False)
    assert score(convert(data)[0], expected) == (84, 84)


@pytest.mark.skipif(not shutil.which('tesseract'), reason='Tesseract not installed')
@pytest.mark.parametrize('variant', [0, 2])
def test_scanned_grid(variant):
    data, expected = fixture(variant, True, True)
    content, pages, rows, scanned, empty = convert(data)
    assert (pages, scanned, empty) == (1, [1], [])
    hits, count = score(content, expected)
    assert hits/count > .90


def test_safe_strings_and_blank_pages():
    with pdf.open() as doc:
        doc.new_page().insert_text((20, 40), '=1+2')
        doc.new_page()
        doc.new_page().insert_text((20, 40), '1234')
        content, pages, rows, _, empty = convert(doc.tobytes(), mode='digital', as_text=True)
    assert (pages, rows, empty) == (3, 2, [2])
    book = load_workbook(BytesIO(content))
    assert book.active['A1'].data_type == 's'
    assert book['Page 3']['A1'].value == '1234'


def test_password_required():
    with pdf.open() as doc:
        doc.new_page()
        data = doc.tobytes(encryption=pdf.PDF_ENCRYPT_AES_256, owner_pw='owner', user_pw='user')
    with pytest.raises(ValueError, match='Unlock'):
        convert(data)


def test_card_grid_becomes_records():
    with pdf.open() as doc:
        page = doc.new_page()
        for i in range(4):
            x = 30 + (i % 2) * 210
            y = 60 + (i // 2) * 110
            page.insert_text((x, y), str(i+1), fontsize=9)
            page.insert_text((x+110, y), f'XYZ765432{i}', fontsize=9)
            for j, label in enumerate(['Name : Test Person', "Father's Name : Test Parent",
                                       'House Number : 134', 'Age : 38 Gender : Female']):
                page.insert_text((x, y+16*(j+1)), label, fontsize=9)
        result = convert(doc.tobytes())[0]
    sheet = load_workbook(BytesIO(result)).active
    assert sheet.max_row == 5 and sheet.max_column == 7
    for i, row in enumerate(list(sheet.values)[1:]):
        assert row == (i+1, f'XYZ765432{i}', 'Test Person', 'Test Parent', '134', 38, 'Female')


def test_device_ocr_preserves_page_order_and_handles_mixed_input():
    import json
    words = [[20, 20, 90, 35, "00145", 0], [240, 20, 300, 35, "21", 0]]
    with TestClient(app) as client:
        def post(pages, data=None):
            files = {"scans": ("text.json", json.dumps(pages))}
            if data:
                files["file"] = ("test.pdf", data)
            return client.post("/api/workbook", files=files)

        res = post([words, [], words])
        assert res.status_code == 200
        assert res.headers['X-Empty'] == '2'
        assert res.headers['X-OCR'] == '3'
        book = load_workbook(BytesIO(res.content))
        assert book['Page 3']['A1'].value == '00145'
        assert book['Page 1']['B1'].value == 21
        assert post([None]).status_code == 422
        assert post([words, None], sample()).status_code == 422
        assert post([[[4, 3, 2, 1, 'bad', 0]]]).status_code == 400
        with pdf.open(stream=sample()) as doc:
            doc.new_page()
            res = post([None, words], doc.tobytes())
        book = load_workbook(BytesIO(res.content))
        assert book['Page 1']['B2'].value == '00421'
        assert book['Page 2']['B1'].value == 21
