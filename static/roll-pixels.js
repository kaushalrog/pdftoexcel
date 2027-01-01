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
    for(let j=2;j<Math.min(8,c.lines.length);j++)
      c.lines[j]=spaced(base,c.lines[j],54+Math.round((j-2)*26.5));
    if(!c.alternate && original.some((v,j)=>v!==c.lines[j])) c.alternate=original;
  });
}
if(typeof module!=='undefined') module.exports=checkRollPixels;
