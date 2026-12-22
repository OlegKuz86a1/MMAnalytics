import assert from 'node:assert/strict';
import test from 'node:test';
import {reportHTML} from '../src/render/documents.js';

const sample=()=>({
  files:[{name:'План.xlsx',parts:1,ocr:[],empty:[]}],
  report:{version:2,date:'2026-12-17T00:00:00Z',name:'Проект',files:[],appendix:[],sections:[
   {title:'Проверка',fields:[
     {id:'name',question:'Название',answers:[],note:'<img onerror=alert()>'},
     {id:'growth',question:'Рост',answers:[{public:true,url:'https://test.ru',text:'15%'}]},
     {id:'stage',question:'Стадия',answers:[{file:'Документ',quote:'<script>',text:'Прототип'}]}
   ]}]}
});
test('report keeps exports without rendering the internal form',()=>{
 const html=reportHTML('x',sample());
 for(const s of ['Скачать Word','Сохранить в PDF'])assert.ok(html.includes(s));
 assert.doesNotMatch(html,/<img|<script>|form-section|form-field|Прототип|Форма фонда/);
});
test('stale or updating reports have no export button',()=>{
 for(const patch of [{stale:true},{state:'Обработка'}]){
  assert.doesNotMatch(reportHTML('x',{...sample(),...patch}),/Скачать Word|Сохранить в PDF/);
 }
});
test('versioned report separates the methodology identifier and escapes it',()=>{
 const s=sample();
 s.report.methodology='12<abc>3ignored';
 const html=reportHTML('x',s);
 assert.ok(html.includes('Методология 12&lt;abc&gt;3'));
 assert.doesNotMatch(html,/ignored|<abc>/);
});
test('document workspace keeps fund instructions on the server',async()=>{
 const {renderPitchDeckTab}=await import('../src/render/pitchDeck.js');
 const html=renderPitchDeckTab();
 assert.match(html,/Анализ входящих документов/);
 assert.doesNotMatch(html,/Настроить методологию анализа|document-method|Сохранить инструкции/);
});
test('source page links only target available images of the main file',()=>{
 const s=sample();
 s.report.page_images=[7];
 s.report.company_check={company:'<tag>',profile:{inn:'test'},slides:[7,8],registry:'https://test.ru'};
 const html=reportHTML('real',s);
 assert.equal((html.match(/analyses\/real\/slides\/7\/image/g)||[]).length,1);
 assert.doesNotMatch(html,/slides\/8\/image|<tag>|Сведения по/);
 assert.match(html,/&lt;tag&gt;/);
 assert.match(html,/https:\/\/test.ru/);
});
