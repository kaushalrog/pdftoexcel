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
