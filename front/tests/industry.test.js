import test from 'node:test';
import assert from 'node:assert/strict';
import {renderIndustry} from '../src/render/research.js';

test('industry quotes preserve the page number, context, units and safe external links',()=>{
  const text=renderIndustry({date:'2026-12-16',status:{read:2},reads:3,search:{},
    cards:[{kind:'rating',url:'https://public.example/a.pdf',page:4,ref:'I1',title:'Пример',quote:'<script>bad()</script>'}],
    knowledge:{state:'ready',stats:[{product:'Кабели',unit:'метр',code:'27',years:[{year:2025,sheet:27,row:14,url:'https://public.example/a.xlsx',value:'1300'}]}]},
    candidates:[{name:'Кандидат',ref:'I1'}]});
  assert.match(text,/a\.pdf#page=4/);
  assert.match(text,/Лист 27, строка 14/);
  assert.match(text,/Кандидат/);
  assert.match(text,/метр/);
  assert.doesNotMatch(text,/<script>|Изменение за год/);
});
test('existing snapshots can be viewed without a supplement',()=>{
  assert.equal(renderIndustry(undefined),'');
  assert.match(renderIndustry({error:'timeout'}),/Основной отчёт сохранён/);
});
