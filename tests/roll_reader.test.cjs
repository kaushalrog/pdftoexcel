const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const context = {module: {exports: {}}};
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
