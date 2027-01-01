import io
import json
import pymupdf as pdf
from fastapi.testclient import TestClient
from openpyxl import load_workbook

from server import app
from src.card_rows import HEADERS, table_roll
from src.general import convert


def roll():
    with pdf.open() as doc:
        doc.new_page().insert_text((30,40), 'Electoral roll cover')
        for n in range(3):
            page = doc.new_page()
            heading = ['Assembly Constituency', 'List of additions', 'List of deletions'][n]
            page.insert_text((30,25), heading)
            for j in range(3 if n==0 else 1):
                serial = 1+j if not n else (4 if n==1 else 3)
                x = 20+j*190
                page.insert_text((x,55), str(serial), fontsize=9)
                page.insert_text((x+95,55), f'XYZ123456{serial}', fontsize=9)
                labels = ['Name : Sample Person', 'Husbands Name : Other' if n==1 else 'Fathers Name : Parent',
                          'House Number : 003', 'Age : 42 Gender : Female']
                for k, text in enumerate(labels):
                    page.insert_text((x,70+12*k), text, fontsize=9)
                if serial==2:
                    page.insert_text((x+110,88), 'DELETED', fontsize=9)
        doc.new_page().insert_text((30,45), 'Summary of electors')
        return doc.tobytes()


def test_automatic_single_sheet():
    content, count, total, _, _ = convert(roll())
    book = load_workbook(io.BytesIO(content))
    assert book.sheetnames == ['Voters'] and count==1 and total==2
    assert list(book.active.values) == [
        tuple(HEADERS),
        (1,'XYZ1234561','Sample Person','Parent','003',42,'Female'),
        (4,'XYZ1234564','Sample Person',None,'003',42,'Female'),
    ]


def test_device_grid_deletions_and_shared_id():
    def card(n, deleted=False):
        return dict(lines=[str(n),'ABC1234567','Name : Example','Father Name : Parent',
                           'House Number : 02','Age : 26 Gender : Male'],deleted=deleted)
    pages = [{'cards':[card(1),card(2,True)]},{'cards':[card(3)]}]
    with TestClient(app) as client:
        response = client.post('/api/workbook',files={'scans':('cards.json',json.dumps(pages))})
    assert response.headers['X-Voters']=='2' and response.headers['X-Excluded']=='1'
    sheet = load_workbook(io.BytesIO(response.content)).active
    assert [row[0] for row in sheet.values] == ['Serial No',1,3]
    assert sheet['D2'].value=='Parent'


def test_tabular_status():
    rows = table_roll([['Sl. No.', 'Name', 'EPIC No', 'Sex', 'Status'],
                       ['8','Test','ABC1234567','Male','Active'],
                       ['9','Sample','ABC1234568','Female','Deleted']])
    assert rows==[HEADERS,['8','ABC1234567','Test','','','','Male']]
