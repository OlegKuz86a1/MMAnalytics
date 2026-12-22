import assert from 'node:assert/strict';
import test from 'node:test';
import {toolsHome,filterArchive,archiveHTML,card,handout} from '../src/render/standalone.js';

test('workspace tool shelf has two independent research destinations and no separate company check',()=>{
 const html=toolsHome();
 assert.equal((html.match(/<a /g)||[]).length,2);
 for(const k of ['patents','radar'])assert.ok(html.includes('href="#tools/'+k+'"'));
 assert.doesNotMatch(html,/demo|company|#tools\/(market|competitors|technology)/);
});

const patent={version:'a'.repeat(32),topic:'шланги',number:'US12345B1',title:'Hose',
  url:'https://patents.google.com/patent/US12345B1/en',classes:['F16L11/00'],applicants:['OEM'],
  claims:[{number:1,excerpt:'spiral valve'}]};

test('archived patent search uses all terms, including applicant, classification and claims',()=>{
 const results=[patent,{...patent,classes:[],claims:[]}];
 assert.equal(filterArchive(results,'OEM F16L11 spiral').length,1);
 assert.equal(filterArchive(results,'шланги','claims').length,1);
 assert.equal(filterArchive(results,'насос').length,0);
 assert.match(card(patent),/Пункт 1/);
 assert.ok(card(patent).includes('#tools/market/'+patent.version));
 assert.match(archiveHTML('patents',{snapshots:2}),/Только архив фонда/);
});

test('radar preserves sources and distinguishes a first sample from additions',()=>{
 const s={...patent,number:null,category:'demand',quote:'<untrusted>',url:'javascript:alert(1)'};
 assert.doesNotMatch(card(s),/javascript:|<untrusted>|Новый источник/);
 const added={...s,baseline:'b'.repeat(32),added:true};
 assert.equal(filterArchive([added,s],'','added').length,1);
 assert.match(card(added),/Новый источник в подборке/);
 assert.ok(card(added).includes('#tools/market/'+added.baseline));
});

test('printable materials retain source, caveats, notes and only selected sections',()=>{
 const report={sections:[{title:'Показатели',fields:[
   {question:'Продажи',answers:[{text:'Факт',file:'План',place:'B12'}]},
   {question:'Выручка',answers:[{text:'Текст',url:'https://example.org/',public:true}]},
   {question:'Прогноз',answers:[],note:'<bad>'}
 ]},{title:'Лишний',fields:[]}]};
 const html=handout(report,new Set([0]));
 for(const label of ['План · B12','https://example.org/','Нужно проверить','Недостаточно информации','&lt;bad&gt;'])assert.ok(html.includes(label));
 assert.doesNotMatch(html,/Лишний|<bad>/);
});
