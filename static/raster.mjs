import * as pdf from './engines/mupdf.js';

export function raster(doc, index, force) {
  const page = doc.loadPage(index);
  try {
    if (!force) {
      const text = page.toStructuredText();
      try { if (text.asText().trim()) return null; }
      finally { text.destroy(); }
    }
    const [x,y,r,b] = page.getBounds();
    const w = r-x, h = b-y;
    const draw = s => page.toPixmap(pdf.Matrix.scale(s,s),pdf.ColorSpace.DeviceGray,false);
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
        const page = raster(doc,data.index,data.force);
        self.postMessage(page, page ? [page.gray.buffer] : []);
      }
    } catch (err) { self.postMessage({error:err.message}); }
  };
}
