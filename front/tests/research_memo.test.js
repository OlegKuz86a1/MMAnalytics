import assert from 'node:assert/strict';
import test from 'node:test';
import {renderReview} from '../src/render/research.js';

function sample(){
  return {snapshot:'a',sections:{},memo:{snapshot:'a',library:{indexed:true,total:8,selected:2,previous:'b',new:2,changed:1,repeated:5},
    sources:{market:{M1:{host:'example.org',url:'https://example.org',quote:'<img>',usd_m:'100',period:'2025'},
                     M2:{host:'another',url:'javascript:alert()',quote:'Сырьё',status:'restricted'}}},
    comparisons:[{refs:['M1','M2'],kind:'scope',difference:null}]}};
}
test('show scope warning and version delta before generation',()=>{
  const r=sample();
  const html=renderReview(r,'a',{interactive:true});
  assert.match(html,/повторных 5/);
  assert.match(html,/Описания рынка отличаются/);
  assert.match(html,/Доступ ограничен/);
  assert.match(html,/data-review="memo" disabled/);
  assert.doesNotMatch(html,/<img|javascript:|Разница оценок/);
  r.memo.snapshot='b';
  assert.doesNotMatch(renderReview(r,'a'),/Описания рынка/);
});
test('only render a grounded draft, with the right links and no export buttons',()=>{
  const r=sample();
  Object.assign(r.memo,{generated:true,checked:1,rows:{market:{fact:'Наблюдение <script>',refs:['M1']},
    patents:{fact:'Чужой текст',refs:['M1']}}});
  const html=renderReview(r,'a');
  assert.match(html,/Наблюдение &lt;script&gt;/);
  assert.doesNotMatch(html,/Чужой текст|<script|data-review=/);
});

test('show exclusions and changed cards separately from model output',()=>{
  const r=sample();
  const card={url:'javascript:alert()',quote:'<iframe>',host:'test'};
  Object.assign(r.memo.library,{missing:3,
    issues:[{section:'market',ref:'M3',reason:'date_conflict',card}],
    updates:[{section:'market',ref:'M1',change:'changed',card}]});
  r.memo.measures={M1:'выпуск',M2:'отгрузки',M3:'СКРЫТО'};
  const html=renderReview(r,'a');
  assert.match(html,/Дата публикации раньше/);
  assert.match(html,/Выдержка изменилась/);
  assert.match(html,/из прошлой версии, которые не вошли в выборку \(3\)/);
  assert.match(html,/M1 — выпуск/);
  assert.doesNotMatch(html,/СКРЫТО|javascript:|<iframe/);
});

import {renderReport} from '../src/render/research.js';
test('do not reuse a cached comparison if the source predates the period',()=>{
  const market=[{url:'https://a.org',date:'2020-01-01'},{url:'https://b.org',date:''}];
  const report={summary:{},sections:{technology:[],market,demand:[],competitors:[],patents:[]},
    budget:{},comparisons:[],attempts:[],leads:2,claims_read:0,
    market_signals:[{period:'2025',observations:market.map(o=>({...o,host:o.url,title:'Оценка',million_usd:50}))}]};
  assert.doesNotMatch(renderReport(report),/Разные оценки за 2025 год/);
  market[0].date='2026-01-01';
  assert.match(renderReport(report),/Разные оценки за 2025 год/);
});

test('explain how many source texts matched and why some were not sent',()=>{
  const r=sample();
  Object.assign(r.memo,{generated:true,checked:1,unmatched:[{ref:'M3',host:'host.example',status:'unavailable'}]});
  const html=renderReview(r,'a');
  assert.match(html,/2 из 3/);
  assert.match(html,/M3 · host.example · Страницу не удалось проверить/);
});

test('show extracted quantities only from matched cards even without a model statement',()=>{
  const r=sample();
  r.memo.indicators=['M1','M2'].map((ref,i)=>({ref,count:i?'HIDDEN':'414',unit:'шт.',year:'2025',measure:'выпуск'}));
  r.memo.sources.market.M1.status='matched';
  const html=renderReview(r,'a');
  assert.match(html,/Цифры из источников/);
  assert.match(html,/<strong>414<\/strong>/);
  assert.doesNotMatch(html,/HIDDEN/);
});
