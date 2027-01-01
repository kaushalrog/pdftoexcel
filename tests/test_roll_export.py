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


def test_line_model_repairs_only_confident_compatible_fields():
    card = dict(lines=['1', 'ABC1234867', 'Name : SAMP E', 'Husband Name : Other',
                       'House Number : §-3', 'Age : 26 Gender : Male'], deleted=False,
                glyphs=[['ABC1234567', 99], ['SAMPLE', 98], ['Other', 100],
                        ['5-3', 99], ['28', 67]])
    with TestClient(app) as client:
        response = client.post('/api/workbook', files={
            'scans': ('cards.json', json.dumps([{'cards': [card]}]))})
    assert response.headers['X-Review'] == '1'
    sheet = load_workbook(io.BytesIO(response.content)).active
    assert list(sheet.values)[1] == (1, 'ABC1234567', 'SAMPLE', None, '5-3', 26, 'Male')


def test_line_model_respects_wrapping_and_deletions():
    from src.card_rows import grid_rows
    card = dict(lines=['7', 'ABC1234567', 'Name : First', 'Last', 'Father Name : Other',
                       'House Number : 05', 'Age : 36 Gender : Male'], deleted=False,
                glyphs=[['invalid', 100], ['First', 100], ['Others', 100],
                        ['55', 100], ['38', 100]])
    rows = grid_rows([card, dict(card, deleted=True)])
    assert rows[1:] == [['7', 'ABC1234567', 'First Last', 'Other', '05', '36', 'Male']]
    assert len(rows.excluded) == 1


def test_relationship_words_in_names_and_wrapped_address():
    from src.card_rows import fields
    lines = ['5', 'ABC 1234567', 'Name : Hussain', 'Fathers Name : Fatima',
             'House Number : 20/2,', 'FIRST STREET', 'Age : 26 Gender : Male']
    assert fields(lines) == ['5', 'ABC1234567', 'Hussain', 'Fatima',
                             '20/2, FIRST STREET', '26', 'Male']
    assert fields(lines[:-1])[4:] == ['20/2, FIRST STREET', '', '']
    lines[2:4] = ['Name : Fatima_ Ali', 'Husbands Name : Example']
    assert fields(lines)[2:4] == ['Fatima Ali', '']


def test_second_read_confirms_punctuation_noise_but_preserves_initials():
    from src.card_rows import grid_rows
    lines = ['1', 'ABC1234567', 'Name : Test Case.', 'Father Name : Example A.',
             'House Number : 36', 'Age : 34 Gender : Male']
    alt = [*lines[:2], 'Name : Test Case', 'Father Name : Example A', *lines[4:]]
    rows = grid_rows([dict(lines=lines, alternate=alt, deleted=False)])
    assert rows[1][2:4] == ['Test Case', 'Example A.']
    assert rows.flags[id(rows[1])] == {2, 3}
    assert grid_rows([dict(lines=lines, deleted=False)])[1][2] == 'Test Case.'


def test_duplicate_serial_repair_with_unreadable_neighbor():
    from src.card_rows import grid_rows
    serials = list(map(str, range(11, 31)))
    serials[2:4] = ['18', '1%']
    rows = grid_rows([dict(lines=[s, 'ABC1234567'], deleted=False) for s in serials])
    assert [r[0] for r in rows[1:]] == list(map(str, range(11, 31)))
    assert 0 in rows.flags[id(rows[3])]


def test_single_card_page_requires_matching_suffix_and_both_runs():
    from src.card_rows import grid_rows, reconcile

    def page(*numbers):
        return grid_rows([dict(lines=[str(s), 'ABC1234567'], deleted=False) for s in numbers])

    for suffix, following, expected in [(1, 92, '91'), (1, 93, '1'), (2, 92, '2')]:
        rows = reconcile([page(1, 2), page(89, 90), page(suffix), page(following, following+1)])
        assert rows[5][0] == expected
        assert (0 in rows.flags[id(rows[5])]) == (expected == '91')
