"""Read repeated English roll cards using name/age anchors in page coordinates."""
import re
from statistics import median

HEADERS = ['Serial No', 'Voter ID', 'Name', 'Father Name', 'House No', 'Age', 'Gender']


def card_rows(words):
    def label(key):
        return [w for w in words if w[4].lower().rstrip(':') == key]

    ages = label('age')
    if not ages or not label('house') or not label('gender'):
        return None
    h = median(w[3]-w[1] for w in ages)
    names = label('name')
    ids = [w for w in words if re.fullmatch(r'[a-zA-Z]{3}[0-9]{7}', w[4])]
    if not ids and not label('constituency'):
        return None
    records = []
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
            if not age_match or not field('Gender'):
                return None
            records.append([serial, epic.upper(), field('^Name'), field(r"^Father(?:['’]s)?\s+Name"),
                            field(r'^House\s+(?:Number|No\.?)'), age_match[1], field('Gender')])
        previous = max(w[3] for w in band)
    return [HEADERS, *records] if records else None
