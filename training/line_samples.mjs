// Run from the repository root with the browser OCR assets installed.
import fs from 'node:fs';
import {createRequire} from 'node:module';
import {raster} from '../static/raster.mjs';
import * as pdf from '../static/engines/mupdf.js';

const require=createRequire(import.meta.url);
const core=await require('../static/engines/tesseract-core-simd-lstm.js')();
const run=require('../static/recognize.js')(core,fs.readFileSync('static/engines/eng.traineddata'));
const doc=pdf.Document.openDocument(fs.readFileSync(process.argv[2]),'application/pdf');
const output=fs.openSync(process.argv[3],'wx',0o600);
const metadata=[];
for(let i=0;i<doc.countPages();i++){
  const page=raster(doc,i,false);
  if(!page?.cards) continue;
  const result=run(page);
  if(result.deletions) throw Error('Align supplementary deletions before training');
  metadata.push(result.cards);
  page.cards.forEach((card,index)=>{
    const {deleted}=result.cards[index];
    if(deleted) return;
    if(card.w<380 || card.h<145) throw Error('Incompatible grid');
    for(let y=0;y<150;y++) {
      const offset=(card.y+y)*page.width+card.x;
      fs.writeSync(output,page.gray.subarray(offset,offset+380));
    }
  });
}
fs.closeSync(output);
console.log(JSON.stringify(metadata));
