// A narrow receptive field (17 pixels) recognizes local glyphs, without
// storing words, a name dictionary or any voter records.
function lineReader(buffer) {
  const alphabet='_ .,-/0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz';
  const params=new Float32Array(buffer);
  let at=0;
  function take(n) { at+=n; return params.subarray(at-n,at); }
  function layer(inputs,outputs,kernel,stride) {
    const bias=take(outputs), weights=take(kernel*inputs*outputs);
    return src=>{
      const width=src.length/inputs, steps=Math.ceil(width/stride);
      const dst=new Float32Array(steps*outputs);
      for(let x=0;x<steps;x++) {
        const base=x*outputs;
        dst.set(bias,base);
        const left=(x*stride-(kernel>>1))*inputs;
        const end=Math.min(src.length,left+inputs*kernel);
        for(let i=Math.max(0,left);i<end;i++) {
          const v=src[i];
          if(v<=0) continue;
          const off=(i-left)*outputs;
          for(let j=0;j<outputs;j++) dst[base+j]+=weights[off+j]*v;
        }
      }
      return dst;
    };
  }
  const layers=[layer(16,64,5,2),layer(64,64,5,1),layer(64,64,3,1),layer(64,alphabet.length,1,1)];
  if(at!==params.length) throw Error('Invalid OCR weights');
  return function read(page,card,left,top,right) {
    let data=new Float32Array((right-left+16)*16), width=0;
    for(let x=left;x<right;x++) {
      const start=(card.y+top)*page.width+card.x+x;
      for(let y=0;y<16;y++) {
        const ink=255-page.gray[start+y*page.width];
        data[(x-left+4)*16+y]=ink/255;
        if(ink>60) width=x-left+16;
      }
    }
    data=data.subarray(0,width*16);
    for(const run of layers) data=run(data);
    let text='', last=0, certainty=1;
    for(let i=0;i<data.length;i+=alphabet.length) {
      let best=0;
      for(let j=1;j<alphabet.length;j++) if(data[i+j]>data[i+best]) best=j;
      if(best && best!==last) {
        text+=alphabet[best];
        let sum=0;
        for(let j=1;j<alphabet.length;j++) sum+=Math.exp(data[i+j]-data[i+best]);
        certainty=Math.min(certainty,1/sum);
      }
      last=best;
    }
    return [text.trim(), Math.round(certainty*100)];
  };
}
if(typeof module!=='undefined') module.exports=lineReader;
