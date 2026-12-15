import { test } from 'node:test';
import assert from 'node:assert/strict';
import { checkEditorLimits, plainDocument } from './document.js';

const doc = (...content) => ({ type: 'doc', content });
const row = size => ({type:'tableRow', content:Array.from({length:size}, () => ({type:'tableCell'}))});
test('plain text retains line breaks and empty paragraphs', () => {
  assert.deepEqual(plainDocument('a\r\n\nb'), doc(
    {type:'paragraph',content:[{type:'text',text:'a'}]},
    {type:'paragraph'},
    {type:'paragraph',content:[{type:'text',text:'b'}]}
  ));
});
test('valid rectangular table passes', () => {
  assert.doesNotThrow(() => checkEditorLimits(doc({type:'table',content:[row(2),row(2)]})));
});
test('nonrectangular and oversized tables fail', () => {
  assert.throws(() => checkEditorLimits(doc({type:'table',content:[row(2),row(1)]})), /rechteckig/);
  assert.throws(() => checkEditorLimits(doc({type:'table',content:[row(13)]})), /12 Spalten/);
});
test('merged cells fail', () => {
  assert.throws(() => checkEditorLimits(doc({type:'tableCell',attrs:{colspan:2}})), /Tabellenzellen/);
});
test('link and depth limits fail', () => {
  assert.throws(() => checkEditorLimits(doc(...Array.from({length:33}, () => ({type:'clubLink'})))), /32 interne/);
  let nested = {type:'paragraph'};
  for(let i=0;i<11;i++) nested={type:'blockquote',content:[nested]};
  assert.throws(() => checkEditorLimits(doc(nested)), /verschachtelt/);
});
