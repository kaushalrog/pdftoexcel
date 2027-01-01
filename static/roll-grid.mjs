// Locate bordered voter cards, including partial final rows. The smaller
// serial box at upper left distinguishes them from ordinary table cells.
export function findCards(gray, width, height) {
  const rules=[];
  for (let y=0;y<height;y++) {
    let start=-1, end=-1;
    for (let x=0;x<=width;x++) {
      if (x<width && gray[y*width+x]<175) {
        if (start<0) start=x;
        end=x;
      } else if (start>=0 && (x-end>2 || x===width)) {
        const w=end-start+1;
        if (w>width*.23 && w<width*.5) {
          const last=rules.slice(-8).find(r=>y-r.y<=3 && Math.abs(r.x-start)<=4);
          if (!last) rules.push({x:start,y,w});
        }
        start=-1;
      }
    }
  }
  const cards=[];
  for (const top of rules) {
    const {x,y,w}=top;
    const bottom=rules.find(r=>r.y>y+4 && Math.abs(x-r.x)<5 && Math.abs(r.w-w)<8);
    if (!bottom) continue;
    const h=bottom.y-y;
    if (h<w*.32 || h>w*.65) continue;
    let edge=0;
    for (let dx=Math.round(w*.18);dx<w*.48;dx++) {
      let count=0;
      for (let dy=4;dy<h*.20;dy++) if (gray[(y+dy)*width+x+dx]<165) count++;
      if (count>h*.10) {edge=dx;break;}
    }
    if (!edge) continue;
    // A vertical edge at the photo box must accompany the serial box.
    let photo=0;
    for (let dx=Math.floor(w*.67);dx<w*.90;dx++) {
      let count=0;
      for (let dy=Math.floor(h*.26);dy<h*.88;dy++) if (gray[(y+dy)*width+x+dx]<165) count++;
      if (count>h*.48) {photo=dx;break;}
    }
    if (!photo) continue;
    let heavy=0, badge=0;
    for (let dy=9;dy<25;dy++) for (let dx=10;dx<30;dx++) {
      if (gray[(y+dy)*width+x+dx]<150) badge++;
    }
    // Wide, heavy strokes crossing several lines in a marked card indicate
    // a diagonal deletion stamp. A modification badge alone is insufficient.
    for (let dy=32;dy<h*.88;dy++) for (let dx=24;dx<photo-20;dx++) {
      const p=(y+dy)*width+x+dx;
      if (gray[p]>=195) continue;
      let solid=true;
      for(let j=-1;j<=1 && solid;j++) for(let k=-1;k<=1;k++)
        if(gray[p+j*width+k]>=195) {solid=false;break;}
      if (solid) heavy++;
    }
    if (heavy > w*h*.08) continue;
    cards.push({x,y,w,h,edge,photo,deleted:badge>=12 && heavy>w*h*.007});
  }
  return cards.sort((a,b)=>Math.abs(a.y-b.y)<6 ? a.x-b.x : a.y-b.y);
}
