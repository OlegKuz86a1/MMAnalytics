import test from 'node:test';
import assert from 'node:assert/strict';
import {handout,materialRequest} from '../src/render/standalone.js';

test('minutes keep only what the analyst entered, independent of checkboxes',()=>{
  const parts={date:'',participants:'',decisions:'Уточнить',tasks:''};
  assert.deepEqual(materialRequest('minutes',2,new Set([0]),{...parts,extra:'x'}),
    {kind:'minutes',version:2,minutes:{...parts,date:null}});
  for(const kind of ['presentation','bulletin']){
    assert.deepEqual(materialRequest(kind,2,new Set([2,4]),parts),{kind,version:2,sections:[2,4]});
  }
});

test('PDF shows external warnings, literal text and disputed figures with references',()=>{
  const fields=[{question:'Доля рынка',answers:[{url:'https://example.org/',text:'Прогноз',literal:true}],
                 review:[{file:'Баланс',place:'B27'}]}];
  const html=handout({sections:[{title:'Показатели',note:'Пояснение',fields}]},new Set([0]));
  for(const text of ['Пояснение','Цитата. Прогноз','Нужно проверить','https://example.org/','Баланс · B27']){
    assert.ok(html.includes(text));
  }
});
