const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const context = {module: {exports: {}}, require: require("node:module").createRequire(require.resolve("../static/recognize.js"))};
vm.runInNewContext(fs.readFileSync(require.resolve('../static/recognize.js'), 'utf8'), context);

test('matching ink repairs a misread prefix and preserves the numeric suffix and review evidence', () => {
  const card = (prefix, ink=200) => ({
    lines: ['1', prefix+' 0012345'],
    prefix: {width: 32, height: 16, mask: Array(512).fill(ink)}
  });
  const cards = [card('ABC'),card('ABC'),card('ABC'),card('A8C'),card('XYZ',50)];
  context.checkPrefixes(cards);
  assert.equal(cards[3].lines[1], 'ABC0012345');
  assert.equal(cards[3].alternate[1], 'A8C 0012345');
  assert.equal(cards[4].lines[1], 'XYZ 0012345');
  assert.ok(cards.every(c => !('prefix' in c)));
});

test('weak prefix evidence leaves ambiguous text intact', () => {
  const cards = ['ABC','ABC','A8C'].map(s => ({
    lines: ['1',s+' 0000001'],
    prefix: {width: 32, height: 16, mask: Array(512).fill(200)}
  }));
  context.checkPrefixes(cards);
  assert.equal(cards[2].lines[1], 'A8C 0000001');
});

test('checks diagonal stamp separately from the serial badge and restores initial spacing', () => {
  const check = require('../static/roll-pixels.js');
  const width=1983, height=2806, gray=new Uint8Array(width*height).fill(255);
  const box={x:0,y:0,w:384,photo:287};
  const page={width,height,gray,scale:width/1224,cards:[box]};
  const card={lines:['5','ABC0012345','Name : AB'],deleted:false};
  function rect(x,y,w,h) {
    for(let r=y;r<y+h;r++) gray.fill(0,r*width+x,r*width+x+w);
  }
  rect(20,15,8,18);
  rect(95,58,12,16);
  rect(115,58,12,16);
  check(page,[card]);
  assert.equal(card.deleted,false);
  assert.equal(card.lines[2],'Name : A B');
  assert.equal(card.alternate[2],'Name : AB');
  for(let y=55;y<184;y++) rect(352-Math.round(y*1.4),y,12,1);
  check(page,[card]);
  assert.equal(card.deleted,true);
});

test('a printed cap distinguishes a five from a curved six', () => {
  const {verifyDigits}=require('../static/roll-pixels.js');
  const width=200, data=new Uint8Array(32*width).fill(255);
  function mark(x,y,w) {data.fill(0,y*width+x,y*width+x+w)}
  for(let i=0;i<10;i++) {
    const x=10+15*i;
    for(let y=6;y<=23;y++) mark(x,y,2);
    mark(x,21,11);
  }
  const id='ABC6600000';
  assert.equal(verifyDigits(data,width,0,id),id);
  mark(55,6,8);
  assert.equal(verifyDigits(data,width,0,id),'ABC5600000');
  assert.equal(verifyDigits(data,width,0,'XYZ0000000'),'XYZ0000000');
});

test('requires printed evidence to remove punctuation or recover an initial', () => {
  const {verifyName}=require('../static/roll-pixels.js');
  const width=500,data=new Uint8Array(width*24).fill(255);
  const read=s=>verifyName(data,width,0,'Name : '+s,0);
  for(let y=3;y<20;y++) data.fill(0,y*width+93,y*width+95);
  for(let y=3;y<20;y++) data.fill(0,y*width+113,y*width+165);
  assert.equal(read('. EXAMPLE.'),'Name : I. EXAMPLE');
  data.fill(0,19*width+170,19*width+172);
  data.fill(0,18*width+170,18*width+172);
  assert.equal(read('I. EXAMPLE.'),'Name : I. EXAMPLE.');
});

test('a clipped initial requires a matching second read of the suffix', () => {
  const {verifyDigits}=require('../static/roll-pixels.js');
  const data=new Uint8Array(32*200).fill(255);
  for(let i=0;i<10;i++) for(let y=6;y<24;y++) data[y*200+10+15*i]=0;
  const read=alt=>verifyDigits(data,200,0,'AB1234567',alt);
  assert.equal(read('|AB1234567'),'IAB1234567');
  assert.equal(read('ICB1234567'),'AB1234567');
  assert.equal(read(), 'AB1234567');
});
