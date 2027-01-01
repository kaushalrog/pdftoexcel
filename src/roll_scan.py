"""Server fallback for portrait roll grids when device OCR is unavailable."""
import cv2
import numpy as np
import pymupdf as pdf
import pytesseract


def detect(gray):
    mask = (gray < 160).astype(np.uint8)
    contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    found = []
    for x, y, w, h in map(cv2.boundingRect, contours):
        if not (gray.shape[1]*.23 < w < gray.shape[1]*.5 and .32*w < h < .65*w):
            continue
        tile = gray[y:y+h, x:x+w]
        edge = np.flatnonzero((tile[4:int(.2*h)] < 165).sum(0) > .1*h)
        edge = edge[(edge > .18*w) & (edge < .48*w)]
        photo = np.flatnonzero((tile[int(.26*h):int(.88*h)] < 165).sum(0) > .48*h)
        photo = photo[(photo > .67*w) & (photo < .90*w)]
        if not edge.size or not photo.size:
            continue
        body = tile[32:int(.88*h), 24:photo[0]-20]
        heavy = cv2.erode((body < 195).astype(np.uint8), np.ones((3, 3), np.uint8)).sum()
        badge = (tile[9:25, 10:30] < 150).sum()
        if heavy < .08*w*h:
            found.append((y,x,tile,edge[0],photo[0],bool(badge>=12 and heavy>.007*w*h)))
    return sorted(found, key=lambda c: (c[0]//8,c[1]))


def recognize(page, lang, hint):
    rect = page.rect
    scale = 1224 / max(rect.width, rect.height / 2, 1)
    pix = page.get_pixmap(matrix=pdf.Matrix(scale,scale), colorspace=pdf.csGRAY)
    grid = detect(np.frombuffer(pix.samples,np.uint8).reshape(pix.height,pix.width))
    if not grid or (len(grid)<2 and not hint):
        return None
    cards = []
    for start in range(0,len(grid),10):
        group = grid[start:start+10]
        packed = np.full((150*len(group),310),255,np.uint8)
        for i,(_,_,tile,edge,photo,deleted) in enumerate(group):
            card = packed[i*150:][:150]
            serial = tile[9:26,max(9,edge-55):edge-2]
            card[8:25,12:12+serial.shape[1]] = serial
            card[6:26,165:282] = tile[7:27,-122:-5]
            body = tile[34:min(tile.shape[0]-5,147),6:min(photo-3,298)]
            card[34:34+body.shape[0],10:10+body.shape[1]] = body
            cards.append({'deleted':deleted, 'lines':['','']})
        image = cv2.resize(packed,None,fx=2.5,fy=2.5,interpolation=cv2.INTER_CUBIC)
        data = pytesseract.image_to_data(image,lang=lang,config='--psm 6',
                                         output_type=pytesseract.Output.DICT,timeout=120)
        for k, text in enumerate(data['text']):
            if not text.strip():
                continue
            center = (data['top'][k]+data['height'][k]/2)/2.5
            i = int(center//150)
            cy = center%150
            j = int(data['left'][k] >= 115*2.5) if cy < 30 else 2+round((cy-41)/16)
            lines = cards[start+i]['lines']
            while len(lines)<=j:
                lines.append('')
            lines[j] = (lines[j]+' '+text).strip()
    top = min(180,grid[0][0]-2)
    heading = ''
    if top>=18:
        heading = pytesseract.image_to_string(
            np.frombuffer(pix.samples,np.uint8).reshape(pix.height,pix.width)[:top],
            lang=lang,config='--psm 6',timeout=30)
    return cards, 'list of deletions' in ' '.join(heading.lower().split())
