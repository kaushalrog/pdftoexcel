import * as pdf from './engines/mupdf.js';

import {findCards} from './roll-grid.mjs';

export function raster(doc, index, force, detectRoll=true) {
  const page = doc.loadPage(index);
  try {
    const text = page.toStructuredText();
    let content;
    try { content = text.asText().trim(); }
    finally { text.destroy(); }
    const [x,y,r,b] = page.getBounds();
    const w = r-x, h = b-y;
    const draw = s => page.toPixmap(pdf.Matrix.scale(s,s),pdf.ColorSpace.DeviceGray,false);
    // Optical text layers can omit the serial boxes or the deletion stamp.
    const rollHint = /assembly constituency|electoral roll|section no and name|list of (additions|deletions)/i.test(content)
      || (content.match(/house number/gi)||[]).length >= 2;
    if (detectRoll && (!content || rollHint || force) && h>w) {
      const grid = draw(1224 / Math.max(w,h/2,1));
      try {
        const gray = new Uint8Array(grid.getPixels());
        const cards = findCards(gray,grid.getWidth(),grid.getHeight());
        const exactForm=w===1983 && h===2806 && cards.length &&
          Math.abs(cards[0].w-384)<=5 && Math.abs(cards[0].photo-287)<=5;
        if (cards.length && (rollHint || cards.length>=2 || exactForm)) {
          // Keep native high-resolution page pixels. The normalized grid
          // above is used only to locate cards and detect deletion marks.
          if (w>=1860 && w<=2200 && h<=3200 && (!content || exactForm)) {
            const original=draw(1);
            try {
              const scale=original.getWidth()/grid.getWidth();
              return {width:original.getWidth(),height:original.getHeight(),scale,
                gray:new Uint8Array(original.getPixels()),cards,
                deletions:/list of deletions/i.test(content.slice(0,500))};
            } finally { original.destroy(); }
          }
          return {width:grid.getWidth(),height:grid.getHeight(),gray,cards,
                  deletions:/list of deletions/i.test(content.slice(0,500))};
        }
      } finally { grid.destroy(); }
    }
    if (!force && content) return null;
    const probe = draw(480 / Math.max(w,h,1));
    const bytes = probe.getPixels();
    let sum = 0;
    for (let i=0; i<bytes.length; i++) sum += bytes[i];
    const prose = sum < bytes.length * 240;
    probe.destroy();
    const pix = draw(Math.min((prose ? 240 : 300)/72, Math.sqrt(14000000/Math.max(w*h,1)),8000/Math.max(w,h,1)));
    try {
      return {width:pix.getWidth(),height:pix.getHeight(),gray:new Uint8Array(pix.getPixels()),prose};
    } finally { pix.destroy(); }
  } finally { page.destroy(); }
}

if (typeof self !== 'undefined') {
  let doc;
  self.onmessage = ({data}) => {
    try {
      if (data.buffer) {
        doc = pdf.Document.openDocument(data.buffer, 'application/pdf');
        if (doc.needsPassword() || doc.countPages() > 300) throw Error('Unsupported PDF');
        self.postMessage(doc.countPages());
      } else {
        const page = raster(doc,data.index,data.force,data.detectRoll);
        self.postMessage(page, page ? [page.gray.buffer] : []);
      }
    } catch (err) { self.postMessage({error:err.message}); }
  };
}
