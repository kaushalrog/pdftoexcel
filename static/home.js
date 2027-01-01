const el = id => document.getElementById(id);
const zone = el('zone'), file = el('file'), primary = el('primary');
const settings = document.querySelector('details');
const controls = [...document.querySelectorAll('select')];
let busy = false, result, filename;
el('help').onclick = () => document.querySelector('dialog').showModal();
fetch('/api/languages').then(r => r.json()).then(langs => {
  if (!langs.length) {
    el('lang').replaceChildren(new Option('OCR unavailable', 'eng'));
    return;
  }
  for (const code of langs) {
    if (code !== 'eng') el('lang').add(new Option(code, code));
  }
  if (!langs.includes('eng')) el('lang').options[0].remove();
}).catch(() => {});
function reset() {
  if (result) URL.revokeObjectURL(result);
  result = null;
  file.value = '';
  el('title').textContent = 'Drop your PDF here';
  el('detail').textContent = 'or choose a file from your device';
  primary.querySelector('span').textContent = 'Choose PDF';
  primary.querySelector('svg').style.transform = '';
  el('reset').hidden = true;
  el('limit').hidden = false;
}
settings.onchange = () => {
  reset();
  el('summary').textContent = el('mode').selectedOptions[0].text;
};
el('reset').onclick = reset;
primary.onclick = () => {
  if (!result) return file.click();
  const link = document.createElement('a');
  link.href = result;
  link.download = filename;
  link.click();
};
file.onchange = () => { if (file.files.length) convert(file.files[0]); };
el('sample').onclick = () => convert();
zone.ondragover = e => { e.preventDefault(); if (!busy) zone.classList.add('over'); };
zone.ondragleave = () => zone.classList.remove('over');
zone.ondrop = e => {
  e.preventDefault();
  zone.classList.remove('over');
  if (busy) return;
  if (e.dataTransfer.files.length !== 1) {
    reset();
    el('detail').textContent = 'Drop one PDF at a time.';
    return;
  }
  convert(e.dataTransfer.files[0]);
};
async function convert(pdf) {
  if (busy) return;
  reset();
  busy = true;
  for (const c of [primary, el('sample'), ...controls]) c.disabled = true;
  el('title').textContent = pdf?.name || 'Inventory.pdf';
  el('detail').textContent = 'Reading pages and building your workbook…';
  primary.querySelector('span').textContent = 'Converting…';
  const start = performance.now();
  try {
    if (!pdf) {
      const response = await fetch('/api/sample');
      if (!response.ok) throw Error('Sample unavailable. Try uploading a PDF.');
      pdf = new File([await response.blob()], 'Inventory.pdf');
    }
    if (pdf.size > 50*1024*1024) throw Error('Maximum PDF size is 50 MB.');
    const form = new FormData();
    let pagesRead;
    if (el('lang').value === 'eng') {
      try {
        pagesRead = await scanInBrowser(pdf, el('mode').value, message=>el('detail').textContent=message);
      } catch (error) {
        el('detail').textContent = 'Using server OCR for this file…';
      }
    }
    if (pagesRead) {
      form.append('scans', new Blob([JSON.stringify(pagesRead)], {type:'application/json'}), 'words.json');
      el('detail').textContent = 'Building your Excel workbook…';
    }
    if (!pagesRead || pagesRead.includes(null)) form.append('file', pdf);
    const query = new URLSearchParams({mode:el('mode').value,lang:el('lang').value,as_text:el('format').value});
    const res = await fetch('/api/workbook?' + query, {method:'POST',body:form});
    if (!res.ok) throw Error((await res.json()).detail || 'Conversion failed.');
    result = URL.createObjectURL(await res.blob());
    filename = pdf.name.replace(/\.pdf$/i,'') + '.xlsx';
    const pages = res.headers.get('X-Pages'), rows = res.headers.get('X-Rows');
    const empty = res.headers.get('X-Empty'), scans = Number(res.headers.get('X-OCR'));
    el('title').textContent = filename;
    el('detail').textContent = pages + (pages === '1'?' sheet':' sheets') + ' · ' + rows + ' rows · ' +
      ((performance.now()-start)/1000).toFixed(2) + ' s' +
      (pagesRead ? ' · Device OCR' : '') +
      (scans ? ' · Check OCR results on ' + scans + ' page(s).' : '') +
      (empty ? ' No text on pages ' + empty + '.' : '');
    if (res.headers.has('X-Voters')) {
      const review = Number(res.headers.get('X-Review'));
      el('detail').textContent = 'Voters · ' + rows + ' active · ' + res.headers.get('X-Excluded') +
        ' marked for deletion · 1 sheet · 7 columns · ' +
        ((performance.now()-start)/1000).toFixed(1) + ' s' +
        (review ? ' · Check yellow cells in ' + review + ' rows.' : '') +
        (scans ? ' Verify OCR against the roll.' : '');
    }
    primary.querySelector('span').textContent = 'Download Excel';
    primary.querySelector('svg').style.transform = 'rotate(180deg)';
    el('limit').hidden = true;
    el('reset').hidden = false;
  } catch (error) {
    reset();
    el('title').textContent = 'Couldn’t convert this file';
    el('detail').textContent = error.message;
  } finally {
    busy = false;
    for (const c of [primary, el('sample'), ...controls]) c.disabled = false;
  }
}
