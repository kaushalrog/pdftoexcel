// One renderer feeds a bounded pool of OCR workers. Transfer pixels instead
// of copying them. Never hold a second PDF or a full batch of bitmaps.
async function scanInBrowser(pdf, mode, progress) {
  if (!window.Worker || !window.WebAssembly || mode === 'digital') return null;
  // Avoid downloading WASM for ordinary text PDFs. The server still detects
  // scans with compressed image dictionaries missed by this quick check.
  if (mode !== 'ocr' && !/\/Image\b/.test(new TextDecoder('latin1').decode(await pdf.arrayBuffer()))) return null;
  const workers = [];
  function start(path, opts) {
    const worker = new Worker('/static/' + path, opts);
    workers.push(worker);
    return worker;
  }
  function send(worker, data, transfer=[]) {
    return new Promise((resolve,reject) => {
      const timeout = setTimeout(()=>reject(Error('OCR timeout')),120000);
      worker.onmessage = e => {
        clearTimeout(timeout);
        if (e.data?.error) reject(Error(e.data.error));
        else resolve(e.data);
      };
      worker.onerror = e => { clearTimeout(timeout); reject(Error(e.message)); };
      worker.postMessage(data,transfer);
    });
  }
  try {
    progress('Preparing scan reader…');
    const renderer = start('raster.mjs',{type:'module'});
    const buffer = await pdf.arrayBuffer();
    const count = await send(renderer,{buffer},[buffer]);
    if (!count) return null;
    const pages = new Array(count);
    const lowMemory = (navigator.deviceMemory || 8) <= 4 || /iPhone|iPad|Android/.test(navigator.userAgent);
    const cores = navigator.hardwareConcurrency || 3;
    const limit = lowMemory ? 1 : cores >= 8 && count >= 12 ? 4 : 3;
    const pool = Math.min(count,limit,Math.max(1,cores-1));
    let next=0, done=0, rendering=Promise.resolve();
    async function lane() {
      let reader;
      while (next<count) {
        const index=next++;
        const result = rendering.then(()=>send(renderer,{index,force:mode==='ocr',detectRoll:mode!=='lines'}));
        rendering=result.then(()=>{},()=>{});
        const page=await result;
        if (page) {
          reader ??= start('recognize.js');
          pages[index]=await send(reader,page,[page.gray.buffer]);
        } else pages[index]=null;
        progress('Reading pages · '+(++done)+' of '+count+' complete');
      }
    }
    await Promise.all(Array.from({length:pool},lane));
    if (!pages.some(Boolean)) return null;
    return pages;
  } finally {
    workers.forEach(w=>w.terminate());
  }
}
