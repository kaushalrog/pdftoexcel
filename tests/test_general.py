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
def test_scanned_grid():
    data, expected = fixture(0, True, True)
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
