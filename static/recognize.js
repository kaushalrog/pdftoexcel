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

// Pack only the printed data into a column for a single OCR pass per batch.
// Keep card boundaries independent of how the OCR engine segments lines.
// Bicubic interpolation retains small character strokes in low-DPI scans.
function enlarge(src,width,scale) {
  const height=src.length/width, stride=width*scale;
  function resizeRow(input,offset,step,n,output,base,inc) {
    for(let i=0;i<n*scale;i++) {
      const x=(i+.5)/scale-.5, left=Math.floor(x), t=x-left, u=1-t;
      const a=input[offset+Math.max(0,left-1)*step];
      const b=input[offset+Math.max(0,left)*step];
      const c=input[offset+Math.min(n-1,left+1)*step];
      const d=input[offset+Math.min(n-1,left+2)*step];
      output[base+i*inc]=b*u*u*(1+2*t)+c*t*t*(1+2*u)+.75*t*u*((c-a)*u+(b-d)*t);
    }
  }
  const tmp=new Float32Array(stride*height);
  const out=new Uint8ClampedArray(stride*height*scale);
  for(let y=0;y<height;y++) resizeRow(src,width*y,1,width,tmp,stride*y,1);
  for(let x=0;x<stride;x++) resizeRow(tmp,x,stride,height,out,x,stride);
  return out;
}

function readCards(page, recognize, zoom) {
  const results=[];
  const {gray,width,cards}=page;
  const scale=page.scale||1;
  const px=n=>Math.round(n*scale);
  const pitch=px(150), lineWidth=px(310);
  for(let start=0;start<cards.length;start+=10) {
    const group=cards.slice(start,start+10);
    const stride=lineWidth*zoom;
    const packed=new Uint8Array(lineWidth*pitch*group.length).fill(255);
    const rows=group.map(c=>({deleted:!!c.deleted,lines:['','']}));
    group.forEach(({x,y,w,h,edge,photo},i)=>{
      function copy(left,top,right,bottom,dx,dy) {
        [left,top,right,bottom,dx,dy]=[left,top,right,bottom,dx,dy].map(px);
        for(let r=top;r<bottom;r++) {
          const src=(px(y)+r)*width+px(x)+left;
          const pos=(pitch*i+r-top+dy)*lineWidth+dx;
          packed.set(gray.subarray(src,src+right-left),pos);
        }
      }
      copy(Math.max(9,edge-55),9,edge-2,26,12,8);
      copy(w-122,7,w-5,27,165,6);
      // Separate the three-letter EPIC prefix from the numeric run so
      // the OCR language model doesn't treat the whole ID as a number.
      if(page.scale && zoom===1) {
        const start=(pitch*i+px(6))*lineWidth+px(165);
        let best=Infinity, split=0;
        for(let j=px(54);j<=px(62);j++) {
          let cost=Math.abs(j-px(58))*40;
          for(let r=0;r<px(20);r++) cost+=255-packed[start+r*lineWidth+j];
          if(cost<best) {best=cost;split=j;}
        }
        // Save the ink shape independently of the OCR prediction.
        const mask=[];
        let left=split, top=px(20), bottom=0;
        for(let r=0;r<px(20);r++) for(let j=0;j<split;j++) {
          if(packed[start+r*lineWidth+j]>=150) continue;
          left=Math.min(left,j); top=Math.min(top,r); bottom=Math.max(bottom,r);
        }
        if(bottom>top && left<split) {
          for(let r=top;r<=bottom;r++) for(let j=left;j<split;j++)
            mask.push(255-packed[start+r*lineWidth+j]);
          rows[i].prefix={mask,width:split-left,height:bottom-top+1};
        }
        for(let r=0;r<px(20);r++) {
          const base=start+r*lineWidth;
          packed.copyWithin(base-px(15),base,base+split);
          packed.fill(255,base+split-px(15),base+split);
        }
      }
      copy(6,34,Math.min(photo-3,298),Math.min(h-5,147),10,34);
    });
    const pixels=zoom===1 ? packed : enlarge(packed,lineWidth,zoom);

    const words=recognize({gray:pixels,width:stride,height:pitch*group.length*zoom,packed:true});
    for (const [x,y,r,b,text] of words) {
      const center=(y+b)/(2*zoom);
      const index=Math.floor(center/pitch),cy=(center%pitch)/scale;
      if (!rows[index]) continue;
      const line=cy<30 ? (x/zoom<115*scale ? 0 : 1) : 2+Math.round((cy-41)/16);
      const arr=rows[index].lines;
      while (arr.length<=line) arr.push('');
      arr[line]=(arr[line]+' '+text).trim();
    }
    results.push(...rows);
  }
  return results;
}

// Compare only the letter crops, aligned by their first ink pixel. Repeated
// identical print on the same page can resolve an ambiguous OCR character.
function checkPrefixes(cards) {
  const labels=cards.map(c=>c.lines[1].match(/^([A-Z]{3})\s+\d{7}$/)?.[1]);
  cards.forEach((card,i)=>{
    const a=card.prefix;
    const match=card.lines[1].match(/^(\S{2,4})\s+(\d{7})$/);
    if(!a || !match) return;
    const counts=new Map();
    for(let j=0;j<cards.length;j++) {
      const b=cards[j].prefix;
      if(!labels[j] || !b || Math.abs(a.width-b.width)>3 || Math.abs(a.height-b.height)>2) continue;
      // Allow one pixel of registration error between boxes.
      const w=Math.min(a.width,b.width)-2, h=Math.min(a.height,b.height)-2;
      if(w<18 || h<8) continue;
      let similar=false;
      for(let dy=-1;dy<=1 && !similar;dy++) for(let dx=-1;dx<=1;dx++) {
        let diff=0;
        for(let y=1;y<=h;y++) for(let x=1;x<=w;x++)
          diff+=Math.abs(a.mask[y*a.width+x]-b.mask[(y+dy)*b.width+x+dx]);
        if(diff<34*w*h) {similar=true;break;}
      }
      if(similar) counts.set(labels[j],(counts.get(labels[j])||0)+1);
    }
    const [winner,second]=[...counts].sort((a,b)=>b[1]-a[1]);
    if(winner && winner[1]>=3 && winner[1]>=3*(second?.[1]||0) && winner[0]!==match[1]) {
      card.alternate=card.lines.slice();
      card.lines[1]=winner[0]+match[2];
    }
  });
  cards.forEach(c=>delete c.prefix);
}

// Use the small line model only when both the geometry and the printed
// text match its layout. Other scans retain the two-scale Tesseract path.
function readGrid(page,cards,read) {
  if (!read || page.width!==1224) return false;
  const boxes=[[260,9,377],[55,34,282],[100,50,282],[111,67,282],[43,83,63]];
  let matched=0, eligible=0;
  const readings=cards.map(({lines,deleted},i)=>{
    const box=page.cards[i];
    if(deleted || Math.abs(box.w-384)>4 || Math.abs(box.photo-287)>3 || box.h<145) return;
    eligible++;
    const values=boxes.map(args=>read(page,box,...args));
    if(lines.length===6 && values[1][0].length>=3 &&
       lines[2].includes(values[1][0]) && lines[4].includes(values[3][0]) &&
       values[3][0] && values[0][0]===lines[1].replace(/[^a-z0-9]/gi,'')) matched++;
    return values;
  });
  if(!eligible || matched<eligible*.30) return false;
  readings.forEach((values,i)=>{
    if(values) cards[i].glyphs=values;
  });
  return true;
}

function engine(m, model, reader) {
  m.FS.writeFile('/eng.traineddata',model);
  m.FS.writeFile('/settings','preserve_interword_spaces 0\n');
  const api=new m.TessBaseAPI();
  if (api.Init('/','eng',1,'/settings')!==0) throw Error('Failed to start OCR');
  return function recognize(page, read=reader) {
    if (page.cards) {
      const cards=readCards(page,recognize,page.scale ? 1 : 2.5);
      if(page.scale) checkPrefixes(cards);
      const compatible=readGrid(page,cards,read);
      // Retry only cards with a shifted layout or incomplete final line.
      const indices=cards.map((_,i)=>i).filter(i=>{
        const {lines,glyphs,deleted}=cards[i];
        if(page.scale) return !deleted && (!/^[A-Z]{3}\d{7}$/.test(lines[1].replace(/\s/g,'')) ||
          lines.slice(2).some(line=>/[a-z]{3,}\.$|[!\]\[|_]/i.test(line)) ||
          (/\bAge\s*:/i.test(lines.at(-1)) && !/\b\d{2,3}\b/.test(lines.at(-1))) ||
          lines.length<6 || !/\b(Female|Male|Third Gender|Transgender)\b/i.test(lines.at(-1)));
        return !compatible || (!deleted && (!glyphs || lines.length!==6 ||
          !/\b(Female|Male|Third Gender|Transgender)\b/i.test(lines[5])));
      });
      const retry=readCards({...page,cards:indices.map(i=>page.cards[i])},recognize,2);
      indices.forEach((index,i)=>{ cards[index].alternate=retry[i].lines; });
      checkRollPixels(page,cards);
      let deletions=!!page.deletions;
      if (!deletions && page.cards[0].y>=20) {
        const height=Math.round(Math.min(180,page.cards[0].y-2)*(page.scale||1));
        const heading=recognize({gray:page.gray.slice(0,height*page.width),
          width:page.width,height,packed:true}).map(w=>w[4]).join(' ');
        deletions=/list of deletions/i.test(heading);
      }
      return {cards,deletions};
    }
    const {gray,width,height,prose}=page;
    if (!page.packed) prepare(page);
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
if (typeof module !== 'undefined') {
  var checkRollPixels=require('./roll-pixels.js');
  module.exports=engine;
}
else {
  importScripts('engines/tesseract-core-simd-lstm.js','roll-pixels.js');
  const ready=Promise.all([TesseractCore({locateFile:name=>'engines/'+name}),
    fetch('engines/eng.traineddata').then(r=>r.arrayBuffer())])
    .then(([core,data])=>engine(core,new Uint8Array(data)));
  let weights;
  self.onmessage=async ({data})=>{
    try {
      const run=await ready;
      if(data.cards && !data.scale && !weights) {
        weights=fetch('letters.bin').then(r=>{
          if (!r.ok) throw Error('Missing weights');
          return r.arrayBuffer();
        }).then(buffer=>{
          importScripts('line-reader.js');
          return lineReader(buffer);
        }).catch(()=>null);
      }
      self.postMessage(run(data, data.cards ? await weights : null));
    }
    catch (err) { self.postMessage({error:err.message}); }
  };
}
