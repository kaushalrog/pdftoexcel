"""Read repeated English roll cards using name/age anchors in page coordinates."""
import re
from statistics import median
from collections import Counter

HEADERS = ['Serial No', 'Voter ID', 'Name', 'Father Name', 'House No', 'Age', 'Gender']


def card_rows(words):
    def label(key):
        return [w for w in words if w[4].lower().rstrip(':') == key]

    ages = label('age')
    if not ages or not (label('house') or label('door')) or not (label('gender') or label('sex')):
        return None
    h = median(w[3]-w[1] for w in ages)
    names = label('name')
    ids = [w for w in words if re.fullmatch(r'[a-zA-Z]{3}[0-9]{7}', w[4])]
    if not ids and not label('constituency'):
        return None
    records = VoterRows()
    deletion_page = bool(re.search(r'list of deletions', ' '.join(w[4] for w in words[:80]), re.I))
    # Group aligned Age labels first. Their x coordinates delimit adjacent cards.
    bands = []
    for age in sorted(ages, key=lambda w: w[1]):
        if not bands or age[1]-bands[-1][0][1] > h:
            bands.append([])
        bands[-1].append(age)
    previous = -1
    for band in bands:
        band.sort()
        for index, age in enumerate(band):
            x, y = age[:2]
            anchors = [w for w in names if abs(w[0]-x)<h and previous<w[1]<y-h]
            if not anchors:
                return None
            name_y = max(w[1] for w in anchors)
            top = max(previous, name_y - (y-name_y)*.66)
            right = band[index+1][0]-h*.6 if index+1<len(band) else x+27*h
            card = [w for w in words if x-h*.6 <= w[0] < right and top <= w[1] < y+h]
            header = sorted(w for w in card if w[1]<name_y-.55*h)
            serial = next((w[4] for w in header if w[4].isdigit()), '')
            epic = next((w[4] for w in header if w in ids), '')
            badge = any(w[4].upper() in {'E','S','R','M','Q'} for w in header)
            if deletion_page or badge or any(w[4].strip(' .:').upper() == 'DELETED' for w in card):
                records.excluded.append([serial, epic.upper()])
                if deletion_page:
                    records.removals.append([serial, epic.upper()])
                continue
            lines = []
            for w in sorted(card, key=lambda a:a[1]):
                if w in header or re.fullmatch('photo|available', w[4], re.I):
                    continue
                if not lines or w[1]-lines[-1][0][1] > .65*h:
                    lines.append([])
                lines[-1].append(w)
            text = '\n'.join(' '.join(w[4] for w in sorted(line)) for line in lines)

            def field(pattern):
                match = re.search(pattern + r'\s*:?\s*([^\n:]+)', text, re.I | re.M)
                return match[1].strip() if match else ''

            age_match = re.search(r'\bAge\s*:?\s*(\d{1,3})\b', text, re.I)
            if not age_match or not field('(?:Gender|Sex)'):
                return None
            records.append([serial, epic.upper(), field('^Name'), field(r"^Father(?:['’]?s)?\s+Name"),
                            field(r'^(?:House|Door)\s+(?:Number|No\.?)'), age_match[1], field('(?:Gender|Sex)')])
        previous = max(w[3] for w in band)
    return records if len(records)>1 or records.excluded else None


class VoterRows(list):
    """Keep deletion evidence alongside rows until all supplements are read."""
    def __init__(self):
        super().__init__([HEADERS])
        self.flags = {}
        self.excluded = []
        self.removals = []
        self.singleton_scan = False


EPIC = re.compile(r'[A-Z]{3}[0-9]{7}')


def fields(lines):
    serial, epic, *body = lines
    serial = re.sub(r'\D', '', serial.replace('§', '5'))
    epic = re.sub(r'[^A-Za-z0-9]', '', epic).upper()
    house_index = next((i for i, line in enumerate(body)
                        if re.match(r'^House\s+N', line, re.I)), None)
    if house_index is not None and house_index >= 2:
        # A long address can occupy the final line, leaving no age printed.
        end = len(body)-1 if re.search(r'\b(?:Ag[eo]|Gender|Male|Female|Transgender)\b', body[-1], re.I) else len(body)
        body = body[:house_index] + [' '.join(body[house_index:end]),
                                    body[-1] if end < len(body) else '']
    detail = ' '.join(body[:-2])
    # A name may itself start with Hus, Mot or Fat. Prefer the printed
    # relationship label at the beginning of a later line.
    relation = next((i for i, line in enumerate(body[1:-2], 1)
                     if re.match(r"^(?:Fa[tn]|Hus|Mo[tn]|Wife|Other|Guardian)\w*[’']?s?\s*Na", line, re.I)), None)
    split = re.split(r"\b(Fa[tn]\w*|Hus\w*|Mo[tn]\w*|Wife\w*|Other\w*|Guardian\w*)[’']?s?\s*(?:Na\w*)?",
                     ' '.join(body[relation:-2]) if relation else detail, maxsplit=1, flags=re.I)
    if relation:
        split[0] = ' '.join(body[:relation])
    name = re.sub(r'^\s*Na\w*', '', split[0], flags=re.I)
    father = split[2] if len(split)==3 and split[1].lower().startswith('fa') else ''

    def clean(val):
        val = re.sub(r'(?<=[a-zA-Z])\s*_+\s*(?=[a-zA-Z])', ' ', val)
        return val.strip(' :;=+!|>~').replace('!', 'I').replace('|', 'I')

    house = re.sub(r'^.*?House\s+\w+\.?', '', body[-2] if len(body)>1 else '', flags=re.I)
    house = re.sub(r'(?<=\d)°(?=\d)', '-', house.strip(' :;=+!|'))
    last = body[-1] if body else ''
    age = re.search(r'\b(\d{2,3})\b', last)
    gender = re.search(r'\b(F[eo]m\w*|Ma[il]\w*|Third Gender|Transgender)\b', last, re.I)
    sex = gender[1].title() if gender else ''
    if sex.startswith('F'):
        sex = 'Female'
    elif sex.startswith('M'):
        sex = 'Male'
    return [serial, epic, clean(name), clean(father), house, age[1] if age else '', sex]


def refine_fields(card, row, flags):
    """Use the printed-line classifier only for compatible, single-line fields."""
    glyphs = card.get('glyphs')
    if not glyphs:
        return
    from rapidfuzz.distance import Levenshtein
    for j, (value, confidence) in enumerate(glyphs, 1):
        if j > 1 and len(card['lines']) != 6:
            continue  # wrapped names shift the following labels
        if not value or value == row[j]:
            continue
        if j == 3 and not row[j]:
            continue  # other relationship labels have no father field
        flags.add(j)
        if confidence < 92:
            continue
        if j == 1 and not EPIC.fullmatch(value):
            continue
        if j in (2, 3):
            if not row[j] or not re.fullmatch(r"[A-Za-z .,'-]+", value):
                continue
            if j == 3 and not re.match(r"Father", card['lines'][3], re.I):
                continue
        if j == 4 and not re.fullmatch(r"[A-Za-z0-9 ./,-]+", value):
            continue
        if j == 5 and (not value.isdigit() or not 18 <= int(value) <= 120):
            continue
        if Levenshtein.distance(row[j], value) <= max(2, len(row[j])//4):
            row[j] = value


def grid_rows(cards, deletions=False):
    """Compare independent scales and retain review flags for disagreements."""
    rows = VoterRows()
    rows.singleton_scan = len(cards) == 1 and not deletions
    pairs = [(fields(c['lines']), fields(c.get('alternate', c['lines']))) for c in cards]
    offsets = Counter(int(s)-i for i,pair in enumerate(pairs) for s in {v[0] for v in pair}
                      if re.fullmatch('[0-9]{1,6}', s))
    offset, support = offsets.most_common(1)[0] if offsets else (0, 0)
    for index, (card,(row,alt)) in enumerate(zip(cards,pairs)):
        flags = {j for j in range(7) if row[j] != alt[j]}
        for j in range(7):
            if not row[j] and j != 3:
                row[j] = alt[j]
        # Only repair ambiguous serials in a strongly supported sequence.
        if support >= max(3, len(cards)*.65) and offset>0:
            inferred = str(offset+index)
            neighbors = (0 < index < len(cards)-1 and
                         str(offset+index-1) in (v[0] for v in pairs[index-1]) and
                         str(offset+index+1) in (v[0] for v in pairs[index+1]))
            # A second copy at its expected position is independent support
            # even when an adjacent serial is unreadable.
            other = int(row[0])-offset if row[0] else -1
            duplicate = (0 <= other < len(cards) and other != index and
                         pairs[other][0][0] == row[0] and support >= len(cards)*.8)
            if row[0] != inferred and (duplicate or 0 in flags or not row[0] or len(row[0])<len(inferred)
                                       or neighbors or not offset <= int(row[0]) < offset+len(cards)):
                row[0] = inferred
                flags.add(0)
        if not EPIC.fullmatch(row[1]) and EPIC.fullmatch(alt[1]):
            row[1] = alt[1]
        if deletions or card['deleted'] or re.search(r'\bDELETED\b', ' '.join(card['lines']), re.I):
            rows.excluded.append(row[:2])
            if deletions:
                rows.removals.append(row[:2])
            continue
        # Suppress punctuation artifacts only when a second read agrees
        # on the letters. Keep initials and confirmed punctuation intact.
        for j in (2, 3):
            if re.search(r'[A-Za-z]{3,}\.$', row[j]) and row[j][:-1] == alt[j]:
                row[j] = alt[j]
        for j in (2, 3, 4):
            if re.sub(r'(?<=[A-Z])[!\]|]', 'I', row[j]) == alt[j]:
                row[j] = alt[j]
        refine_fields(card, row, flags)
        rows.flags[id(row)] = flags
        rows.append(row)
    return rows


def reconcile(pages):
    """Only explicit deletion lists invalidate earlier records with matching IDs."""
    records = [r for page in pages for r in page[1:]]
    # A one-card page has no neighbours within its own grid. Restore a
    # clipped prefix only between two consecutive runs with one missing
    # serial, and only if the visible suffix duplicates an existing row.
    serials = Counter(r[0] for r in records)
    for left, page, right in zip(pages, pages[1:], pages[2:]):
        if not (getattr(page, 'singleton_scan', False) and len(page) == 2
                and len(left) >= 3 and len(right) >= 3):
            continue
        row = page[1]
        suffix = row[0]
        if not suffix or serials[suffix] < 2 or not re.fullmatch('[0-9]{1,6}', left[-1][0]):
            continue
        n = int(left[-1][0]) + 1
        if (not serials[str(n)] and str(n).endswith(suffix)
                and left[-2][0] == str(n-2) and right[1][0] == str(n+1)
                and right[2][0] == str(n+2)):
            serials[suffix] -= 1
            row[0] = str(n)
            serials[row[0]] += 1
            page.flags.setdefault(id(row), set()).add(0)
    excluded = [r for page in pages for r in getattr(page, 'removals', [])]
    removed_ids = {r[1] for r in excluded if EPIC.fullmatch(r[1])}
    removed_numbers = {r[0] for r in excluded if r[0] and not r[1]}
    result = VoterRows()
    for page in pages:
        result.flags.update(getattr(page, 'flags', {}))
    for r in records:
        if r[1] in removed_ids or r[0] in removed_numbers:
            continue
        flags = result.flags.setdefault(id(r), set())
        if not EPIC.fullmatch(r[1]):
            flags.add(1)
        flags.update(i for i,v in enumerate(r) if not v and i!=3)
        result.append(r)
    return result


def table_roll(rows):
    """Map a tabular roll by column labels, independent of their order."""
    aliases = {
        'serialno':0, 'serialnumber':0, 'slno':0, 'srno':0, 'sno':0,
        'voterid':1, 'epic':1, 'epicno':1, 'epicnumber':1, 'electorid':1,
        'name':2, 'electorname':2, 'electorsname':2, 'votername':2,
        'fathername':3, 'fathersname':3,
        'houseno':4, 'housenumber':4, 'doorno':4,
        'age':5, 'gender':6, 'sex':6, 'status':7, 'remarks':7,
    }
    records = VoterRows()
    mapping = None
    deletion_page = False
    for row in rows:
        cells = [(v or '').strip() for v in row]
        if re.search(r'list of deletions', ' '.join(cells), re.I):
            deletion_page = True
        labels = [aliases.get(re.sub('[^a-z]', '', v.lower())) for v in cells]
        if {0,1,2}.issubset(labels) and (5 in labels or 6 in labels):
            mapping = labels
            continue
        if not mapping:
            continue
        values = ['']*8
        for j,col in enumerate(mapping):
            if col is not None and j<len(cells):
                values[col] = cells[j]
        if not values[0].isdigit() and not EPIC.fullmatch(values[1].upper()):
            continue
        if deletion_page or re.search(r'\b(deleted|removed|deletion)\b',values[7],re.I):
            records.excluded.append(values[:2])
            if deletion_page:
                records.removals.append(values[:2])
        else:
            records.append(values[:7])
    return records if len(records)>1 or records.excluded else None
