// Check isolated printed initials and punctuation on the name line.
// Restrict changes to the original form font and untouched single lines.
function verifyName(gray,width,base,line,top) {
  const m=line.match(/^(Name\s*:\s*|Fathers Name\s*:\s*)(.+)$/i);
  if(!m) return line;
  const uppercase=/^[A-Zl1 .,-]+$/.test(m[2]) && /[A-Z]{2}/.test(m[2]);
  if(!uppercase && !/[A-Za-z][.,]$/.test(m[2])) return line;
  const start=/^Name/i.test(line)?90:164;
  const parts=[];
  for(let x=start;x<456;x++) {
    let low=30,high=-1,count=0;
    for(let dy=0;dy<24;dy++) {
      if(gray[base+(top+dy)*width+x]<150) {
        low=Math.min(low,dy);high=dy;count++;
      }
    }
    if(!count)continue;
    let prev=parts[parts.length-1];
    if(!prev || x>prev.end+1) {
      prev={left:x,end:x,low,high,count:0};
      parts.push(prev);
    }
    prev.end=x;prev.low=Math.min(prev.low,low);prev.high=Math.max(prev.high,high);
    prev.count=Math.max(prev.count,count);
  }
  const marks=parts.filter(v=>v.high-v.low>=1);
  if(!marks.length) return line;
  const first=marks[0],last=marks.at(-1);
  let value=m[2];
  // A punctuation mark occupies a small, separate group near the baseline.
  if(/[A-Za-z][.,]$/.test(value) && last.high-last.low>=12 && last.end<448)
    value=value.slice(0,-1);
  if(uppercase) {
    if(first.end-first.left<=2 && first.count>=14 && first.high-first.low<=19) {
      if(value[0]==='.')value='I'+value;
      else if(/^[1l]/.test(value))value='I'+value.slice(1);
    }
    if(/[l1]/.test(value) && marks.filter(v=>v.end-v.left<=2 && v.count>=14).length===(value.match(/[Il1]/g)||[]).length)
      value=value.replace(/[l1]/g,'I');
    if(last.end-last.left<=2 && last.count>=14 && /[A-HJ-Z]$/.test(value) &&
       marks.length>=2 && last.left-marks.at(-2).end<=5 &&
       marks.filter(v=>v.end-v.left<=2 && v.count>=14).length===(value.match(/I/g)||[]).length+1)
      value+='I';
  }
  return m[1]+value;
}

// Narrow-font IDs can confuse 5 with 6. Only accept a correction when
// the isolated glyph has the long horizontal cap and flat left stroke of 5.
function verifyDigits(gray, stride, offset, text, alternate) {
  const id=text.replace(/\s/g,'');
  if(!/^[A-Z]{2,3}\d{7}$/.test(id) || (id.length===10 && !id.includes('6'))) return text;
  const groups=[];
  let last=-2;
  for(let x=0;x<193;x++) {
    let ink=0;
    for(let y=0;y<32;y++) if(gray[offset+y*stride+x]<150) ink++;
    if(!ink) continue;
    if(last+1!==x) groups.push([x,x]);
    groups[groups.length-1][1]=last=x;
  }
  if(groups.length!==10) return text;
  let result=id;
  if(result.length===9) {
    // A clipped initial can also distort the next letter. Require the
    // second scale to independently confirm all nine remaining characters.
    if(!alternate || !alternate.replace(/\s/g,'').endsWith(id)) return text;
    const [a,b]=groups[0];
    if(b-a>2) return text;
    let height=0;
    for(let y=0;y<32;y++) for(let x=a;x<=b;x++) {
      if(gray[offset+y*stride+x]<150) {height++;break;}
    }
    if(height<16 || height>20) return text;
    result='I'+id;
  }
  for(let j=3;j<10;j++) {
    if(result[j]!=='6') continue;
    const [a,b]=groups[j];
    if(b-a<9 || b-a>12) continue;
    let top=-1, bottom=-1, cap=0;
    for(let y=0;y<32;y++) {
      let ink=0;
      for(let x=a;x<=b;x++) if(gray[offset+y*stride+x]<160) ink++;
      if(ink<2) continue;
      if(top<0) top=y;
      bottom=y;
      if(y-top<3) cap=Math.max(cap,ink);
    }
    if(cap>=7 && bottom-top>=15 && bottom-top<=19)
      result=result.slice(0,j)+'5'+result.slice(j+1);
  }
  return result===id ? text : result;
}

// Original 1983px election form. Use ink in the scanned image, not a
// dictionary of names, to check whitespace and the diagonal deletion mark.
function checkRollPixels(page, cards) {
  if(page.width!==1983 || page.height!==2806 || !page.scale) return;
  const {gray,width,scale}=page;
  // Approximate glyph advances measured from unambiguous single words.
  const alphabet='ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789.-/';
  const advances=[14.4,14.5,16.2,15.3,13.3,12.3,16.6,15.5,4.9,11.2,14.4,12,18.2,
    15.4,16.8,13.8,15.6,14.6,14.3,13,15.4,13.8,20,12.2,14.2,13.3,
    11.8,12.8,12.1,12.8,11.7,6.9,12.5,11.9,4.4,4.4,11.5,4.4,18.4,12,12.6,
    12.7,11.7,7.3,10.9,6.9,12.1,10.4,16.6,11.5,10.8,10.7,
    12.3,9.7,12.2,12.2,13,12.4,12.4,12.1,12.3,12.4,6,10,9.5];

  function stamped(base) {
    // Count solid 4x4 ink patches in the diagonal stamp, ignoring the
    // badge and photo. Ordinary small print rarely has strokes this thick.
    let upper=0, lower=0;
    for(let y=44;y<201;y++) {
      const left=Math.max(70,Math.round(305-1.6*y));
      for(let x=left;x<Math.min(390,left+192);x++) {
        const pos=base+y*width+x;
        if(gray[pos]>=155 || gray[pos+3]>=155) continue;
        let solid=true;
        for(let k=0;k<4 && solid;k++) for(let dx=0;dx<4;dx++)
          if(gray[pos+k*width+dx]>=155) {solid=false;break;}
        if(solid) { if(y<108) upper++; else lower++; }
      }
    }
    return upper>40 && lower>40 && upper+lower>140;
  }

  function spaced(base,line,top) {
    const m=line.match(/^(Name\s*:\s*|Fathers Name\s*:\s*|House Number\s*:\s*)([A-Za-z0-9. /-]+)$/i);
    if(!m) return line;
    const text=m[2].trim(), joined=text.replaceAll(' ','');
    if(!joined || joined.length>40) return line;
    const left=/^Name/i.test(line)?90:/^Father/i.test(line)?164:180;
    const groups=[];
    let start=-1,last=-1;
    for(let x=left;x<456;x++) {
      let dark=false;
      for(let y=top;y<top+24;y++) if(gray[base+y*width+x]<150) {dark=true;break;}
      if(!dark) continue;
      if(start<0 || x-last>=7) {
        if(start>=0) groups.push(last-start+1);
        start=x;
      }
      last=x;
    }
    if(start>=0) groups.push(last-start+1);
    if(groups.length<=text.split(/ +/).length || groups.length>10) return line;
    // Split only if all runs agree with the measured widths. Require
    // existing spaces to remain intact.
    const words=[];
    let at=0;
    for(const w of groups) {
      let sum=0,end=at,best=Infinity;
      for(let j=at;j<joined.length && sum<w+8;j++) {
        sum+=advances[alphabet.indexOf(joined[j])];
        const cost=Math.abs(sum-w-2);
        if(cost<best) {best=cost;end=j+1;}
      }
      if(best>5 || end===at) return line;
      words.push(joined.slice(at,end));
      at=end;
    }
    if(at!==joined.length) return line;
    let count=0;
    const bounds=new Set(words.map(word=>count+=word.length));
    count=0;
    for(const part of text.split(/ +/)) if(!bounds.has(count+=part.length)) return line;
    return m[1]+words.join(' ');
  }

  cards.forEach((c,i)=>{
    const b=page.cards[i];
    if(c.deleted || Math.abs(b.w-384)>5 || Math.abs(b.photo-287)>5) return;
    const base=Math.round(b.y*scale)*width+Math.round(b.x*scale);
    if(stamped(base)) { c.deleted=true;return; }
    const original=c.lines.slice();
    const idStart=(Math.round(b.y*scale)+11)*width+Math.round((b.x+b.w)*scale)-198;
    c.lines[1]=verifyDigits(gray,width,idStart,c.lines[1],c.alternate?.[1]);
    for(let j=2;j<Math.min(8,c.lines.length);j++)
      c.lines[j]=spaced(base,c.lines[j],54+Math.round((j-2)*26.5));
    for(let j=2;j<Math.min(5,c.lines.length);j++)
      c.lines[j]=verifyName(gray,width,base,c.lines[j],54+Math.round((j-2)*26.5));
    if(!c.alternate && original.some((v,j)=>v!==c.lines[j])) c.alternate=original;
  });
}
if(typeof module!=='undefined') {
  module.exports=checkRollPixels;
  module.exports.verifyDigits=verifyDigits;
  module.exports.verifyName=verifyName;
}
