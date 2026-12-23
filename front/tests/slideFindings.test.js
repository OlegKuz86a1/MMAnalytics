import test from 'node:test';
import assert from 'node:assert/strict';
import {slideFindings} from '../src/render/slideFindings.js';
import {citations} from '../src/render/investment.js';

const esc=s=>String(s).replaceAll('<','&lt;').replaceAll('>','&gt;');
const cite=r=>citations(r,{name:'test.pdf',page_images:[1,3]},'one');

test('observations stay folded, ordered, escaped and linked to the slide',()=>{
  const rows=[3,1].map(page=>({page,label:'<img>',kind:'logo',value:'<b>',
    sources:[{file:'test.pdf',part:page}]}));
  const html=slideFindings({scanned:3,total:4,rows},cite,esc);
  assert.match(html,/3 из 4/);
  assert.match(html,/Подписи и значения \(2\)/);
  assert.ok(html.includes('slides/1/image')&&html.indexOf('slides/1/image')<html.indexOf('slides/3/image'));
  assert.doesNotMatch(html,/<img>|<b>|<details[^>]*open/);
  assert.match(html,/&lt;img&gt;/);
  assert.equal(rows[0].page,3);
});
test('existing reports keep their layout and empty observations are explicit',()=>{
  assert.equal(slideFindings(null,cite,esc),'');
  const html=slideFindings({scanned:0,total:2,rows:[]},cite,esc);
  assert.match(html,/Нет подписей/);
  assert.doesNotMatch(html,/<table>/);
});
