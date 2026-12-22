import {test} from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {investmentHTML} from '../src/render/investment.js';
import {evidenceCoverage} from '../src/render/investmentCoverage.js';
import {progressHTML} from '../src/render/venture.js';

// Synthetic observations, identified using the actual schema so a renamed
// topic or fund field fails the contract test instead of disappearing silently.
const read=name=>JSON.parse(readFileSync(new URL('../../backend/osint-agent/src/osint_agent/pitchdeck/methodology/'+name+'.json',import.meta.url)));
const form=read('form').sections;
const source={file:'A.pdf',part:1,quote:'Подтверждающая цитата',text:'Исходный ответ'};
function example(){
  const sections=Object.entries(form).map(([title,group])=>({
    title,fields:Object.entries(group).map(([id,question])=>({id,question,answers:[{...source}]}))
  }));
  const analysis={sections:read('investment_sections').sections.map(({id,title})=>({
    id,title,status:'ready',evidence:'Пример',conclusion:'Проверить срок.',sources:[source]
  }))};
  return {name:'A.pdf',files:[{name:'A.pdf',parts:2,sha:'a'}],page_images:[1,2],sections,investment:{analysis}};
}
const field=(r,id)=>r.sections.flatMap(s=>s.fields).find(f=>f.id===id);
const of=(r,id)=>evidenceCoverage(r).entries.find(e=>e.row.id===id);

test('each supported field contributes at most once and links to the right report',()=>{
  const report=example();
  const coverage=evidenceCoverage(report);
  assert.equal(coverage.entries.length,9);
  assert.equal(coverage.entries.every(t=>t.score===10),true);
  assert.equal(new Set(coverage.entries.flatMap(t=>t.checks.map(c=>c.id))).size,coverage.entries.reduce((n,t)=>n+t.checks.length,0));
  assert.equal(coverage.total,10);
  assert.equal(coverage.factors.reduce((n,f)=>n+f.weight,0),100);
  const html=investmentHTML('synthetic',report);
  assert.match(html,/Полнота \/ 10/);
  assert.match(html,/полнота 10 из 10/);
  assert.match(html,/data-im-jump="0">\s+<span>Потери заказчика<\/span><span class="im-number">10/);
  assert.match(html,/class="im-mark im-good">10/);
  assert.match(html,/data-im-jump="basis-0"/);
  assert.match(html,/data-im-target="basis-0"/);
  assert.doesNotMatch(html,/data-memo-field="pain"/);
  assert.match(html,/analyses\/synthetic\/slides\/1\/image/);
  assert.doesNotMatch(html,/ФРИИ|Rubius|высокая доходность/i);
});

test('coverage measures source completeness only and missing evidence never gives a zero',()=>{
  const r=example();
  field(r,'team').answers=[];
  field(r,'members').answers=[source,source,source];
  for(const key of ['duties','experience','staff','hiring'])field(r,key).answers=[];
  assert.equal(of(r,'team').score,2);
  assert.equal(evidenceCoverage(r).total,7.6);
  assert.match(investmentHTML('id',r),/class="im-mark im-low">2 /);
  field(r,'staff').answers=[source];
  assert.equal(of(r,'team').score,4);
  assert.match(investmentHTML('id',r),/class="im-mark im-medium">4 /);
  field(r,'staff').note='Уточнение';
  field(r,'members').answers=[];
  assert.equal(of(r,'team').score,null);
  assert.equal(evidenceCoverage(r).total,null);
  assert.match(investmentHTML('id',r),/Доступно 5 из 6/);
  field(r,'pain').answers=[];
  assert.equal(of(r,'problem').score,5);
});

test('unverified, malformed, missing or external references do not count as quotes from project files',()=>{
  const r=example();
  for(const bad of [{url:'javascript:bad'},{public:true},{file:'outside'},{quote:' '},{text:''},{part:3},{part:0},{part:'1'}]){
    field(r,'pain').answers=[{...source,...bad}];
    assert.equal(of(r,'problem').score,5);
  }
  const market=r.investment.analysis.sections.find(row=>row.id==='market');
  market.sources=[{...source,file:'other.pdf'}];
  assert.equal(of(r,'market').score,null);
  market.sources=[source];
  r.files[0].empty=[1];
  assert.equal(evidenceCoverage(r).total,null);
  r.files[0].empty=[];
  r.investment.analysis.sections.find(row=>row.id==='finance').status='missing';
  assert.equal(of(r,'finance').score,null);
  assert.equal(evidenceCoverage(r).total,null);
});

test('project access is scoped to the current project and stale versions cannot create handouts',()=>{
  const rec={status:'done',id:'case/01',workflow:{stage:'done'}};
  const s={report:example()};
  const ready=progressHTML(rec,s,'report');
  assert.match(ready,/#room\/project\/case%2F01/);
  assert.doesNotMatch(ready,/#materials/);
  for(const version of [{...s,stale:true},{...s,state:'Сборка'},null]){
    assert.doesNotMatch(progressHTML(rec,version,'report'),/#materials/);
  }
});
