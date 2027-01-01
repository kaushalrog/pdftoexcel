// Detect continuous ink runs, allowing small gaps only in dotted page borders.
// Mark the lines before erasing them so intersections survive both passes.
function prepare({gray:g,width:w,height:h,prose}) {
  const mask = new Uint8Array(g.length);
  const cutoff = prose ? 195 : 175;
  const gap = prose ? 4 : 0;
  let shortRules = 0;
  function lines(horizontal, min) {
    const stride = horizontal ? 1 : w, length = horizontal ? w : h;
    for (let a=0; a<(horizontal?h:w); a++) {
      const base = horizontal ? a*w : a;
      let start = -1, end = -1;
      for (let b=0; b<=length; b++) {
        if (b<length && g[base+b*stride]<cutoff) {
          if (start<0) start=b;
          end=b;
        } else if (start>=0 && (b-end>gap || b===length)) {
          if (end-start+1>=min) {
            if (horizontal && end-start<w*.12) shortRules++;
            for (let j=start;j<=end;j++) mask[base+j*stride]=1;
          }
          start=-1;
        }
      }
    }
  }
  lines(true,prose ? Math.max(100,w/4) : Math.max(54,w/38));
  const boxed = shortRules >= 4;
  lines(false,prose ? Math.max(100,h/6) : boxed ? Math.max(30,h/100) : Math.max(60,h/25));
  for (let i=0;i<mask.length;i++) {
    if (!mask[i]) continue;
    const radius=boxed ? 1 : 2;
    for (let y=-radius;y<=radius;y++) {
      const pos=i+y*w;
      if (pos>=0 && pos<g.length) g.fill(255,Math.max(0,pos-radius),pos+radius+1);
    }
  }
  if (!boxed && !prose) {
    // Otsu threshold for unshaded tables.
    const counts=new Uint32Array(256);
    let sum=0;
    for (let i=0;i<g.length;i++) { counts[g[i]]++; sum+=g[i]; }
    let n=0, partial=0, best=-1, threshold=127;
    for (let i=0;i<256;i++) {
      n+=counts[i]; partial+=i*counts[i];
      if (!n || n===g.length) continue;
      const score=(partial*g.length-sum*n)**2/(n*(g.length-n));
      if (score>best) { best=score; threshold=i; }
    }
    for (let i=0;i<g.length;i++) g[i]=g[i]>threshold ? 255 : 0;
  }
}

function engine(m, model) {
  m.FS.writeFile('/eng.traineddata',model);
  m.FS.writeFile('/settings','preserve_interword_spaces 0\n');
  const api=new m.TessBaseAPI();
  if (api.Init('/','eng',1,'/settings')!==0) throw Error('Failed to start OCR');
  return page => {
    const {gray,width,height,prose}=page;
    prepare(page);
    const header=new TextEncoder().encode('P5\n'+width+' '+height+'\n255\n');
    const input=new Uint8Array(header.length+gray.length);
    input.set(header); input.set(gray,header.length);
    m.FS.writeFile('/input',input);
    api.SetPageSegMode(prose ? 3 : 6);
    if (api.SetImageFile(1,0)) throw Error('Unreadable scan');
    if (api.Recognize(null)) throw Error('OCR failed');
    const words=[];
    for (const line of api.GetTSVText(0).split('\n')) {
      if (!line.startsWith('5\t')) continue;
      const fields=line.split('\t');
      const [x,y,w,h]=fields.slice(6,10).map(Number);
      let token=fields.slice(11).join(' ').trim();
      if (!token) continue;
      let block=0;
      if (prose) {
        const center=(y+h/2)/height;
        block=center<.035 ? -1 : center>.965 ? -2 : Number(fields[2]);
        if (fields[5]==='1' && token.length<=2 && w>=5 && w<=20 && w/h>=.75 && w/h<=1.35) {
          let ink=0;
          for (let j=y;j<y+h;j++) for (let k=x;k<x+w;k++) if (gray[j*width+k]<155) ink++;
          if (ink>w*h*.65) token='•';
        }
      }
      words.push([x,y,x+w,y+h,token,block]);
    }
    api.Clear();
    return words;
  };
}
if (typeof module !== 'undefined') module.exports=engine;
else {
  importScripts('engines/tesseract-core-simd-lstm.js');
  const ready=Promise.all([TesseractCore({locateFile:name=>'engines/'+name}),
    fetch('engines/eng.traineddata').then(r=>r.arrayBuffer())])
    .then(([core,data])=>engine(core,new Uint8Array(data)));
  self.onmessage=async ({data})=>{
    try { self.postMessage((await ready)(data)); }
    catch (err) { self.postMessage({error:err.message}); }
  };
}
