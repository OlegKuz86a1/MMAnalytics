import test from 'node:test';
import assert from 'node:assert/strict';
import {reportHTML} from '../src/render/documents.js';
import {overviewHTML, researchHTML, progressHTML, openVenture} from '../src/render/venture.js';
import {projectRows} from '../src/render/catalogue.js';

const file={name:'Документ.pdf',parts:13,ocr:[],empty:[],sha:'123'};
const source={file:file.name,part:10,place:'Стр. 10',quote:'10 млн руб.'};
const blocks=['Финансовые данные','Экономика продукта','Условия сделки'].map((title,i)=>({
  id:['finance','unit','investment'][i],title,conclusion:'Период оценки',sources:[source],
  question:'Запрос '+i+'?',
  items:[['reported','forecast'],['assumption','calculated'],['missing','conflict']][i].map(status=>({
    status,label:'Показатель '+i,value:status==='missing'?'Ошибочный ноль':'Цена < 100',detail:'Выдержка '+i,sources:[source,source]
  }))
}));
const finance={
  summary:'Нужно уточнить цену и период.',method:'По документам',blocks,
  scenarios:['Основа','Рост','Спад'].map(title=>({title,condition:'Если',result:'Тогда',check:'Запросить',sources:[source]})),
  benchmark:{title:'Сверка финансов с отчётом ФРИИ',note:'Методика',items:[
    {label:'Проверяемая цифра',reference:'Первая оценка',ours:'Наш расчёт',sources:[source]}
  ]}
};
const record={id:'a',status:'done',filename:file.name,workflow:{stage:'done',message:'Отчёт готов'},result:{slides:[]}};
const report={version:1,date:'2026-12-19',name:file.name,files:[file],page_images:[10],appendix:[],
  sections:[{title:'Показатели для фонда',fields:[{id:'finance',question:'Есть продажи?',answers:[]}]}],
  investment:{title:'Новый проект',finance}};
const data=(only=true)=>({files:[file],messages:[],report:{...report,finance_only:only}});
const render=s=>reportHTML('real',s,true);

test('finance-only summary has financial preview and a path to the full report',()=>{
  const s=data(), html=render(s);
  for(const name of ['Финансовое заключение','Подготовить полный отчёт',
    'Сохранить в PDF','Скачать Word','Финансы и сценарии',
    'data-im-jump="finance"','data-im-target="finance"','data-im-jump="top"','data-im-target="top"',
    'data-action="create"']){
    assert.ok(html.includes(name),name);
  }
  assert.equal(html.split(finance.summary).length-1,1);
  assert.doesNotMatch(html,/Форма фонда|Проверка фактов|data-memo-(?:panel|open|tab)="checks"|Нужно сверить|Сильные стороны|Слабые стороны|Детальный разбор|Вопросы основателям|Материалы для встречи/);
  const preview=overviewHTML(record,s);
  assert.match(preview,/Нужно уточнить цену и период/);
  assert.match(preview,/Запрос 0\?/);
  assert.match(preview,/#project\/a\/report/);
  assert.doesNotMatch(preview,/Недостаточно информации о продукте|Правила ничего не отметили/);
  assert.doesNotMatch(researchHTML(record,s),/Нет подтверждённых сведений о компании|Технология и испытания/);
  assert.match(progressHTML(record,s,'report'),/Финансовый отчёт готов/);
});

test('three blocks, financial status types, evidence and three conditional scenarios stay separate',()=>{
  const html=render(data());
  for(const name of ['По документу','Расчёт','Прогноз','Допущение','Нет данных','Расхождение',
    'Цена &lt; 100','Экономика продукта','Условия сделки','Сценарии инвестирования',
    'Что проверить']){
    assert.ok(html.includes(name),name);
  }
  assert.doesNotMatch(html,/Ошибочный ноль/);
  assert.equal((html.match(/<h5>/g)||[]).length,3);
  assert.equal((html.match(/<table aria-label=/g)||[]).length,3);
  assert.equal((html.match(/real\/slides\/10\/image/g)||[]).length,12);
  assert.doesNotMatch(html,/im-benchmark|ФРИИ|Первая оценка|Наш расчёт|Проверяемая цифра/);
});

test('full report omits both internal comparisons, even when finance has no other data',()=>{
  const s=data(false);
  s.report.investment={...report.investment,thesis:'Тезис',analysis:{
    model:'local',sections:[{title:'Команда',id:'team',status:'ready',evidence:'Состав'}],
    benchmark:{...finance.benchmark,title:'Проверка методики'}}};
  const html=render(s);
  for(const name of ['Разбор проекта','К началу анализа','Финансы и сценарии','Тезис','Обновить отчёт']){
    assert.ok(html.includes(name),name);
  }
  assert.doesNotMatch(html,/im-benchmark|Проверка методики|ФРИИ|Первая оценка|Наш расчёт/);
  s.report.investment.finance={blocks:[],scenarios:[],benchmark:finance.benchmark};
  assert.doesNotMatch(render(s),/Финансы и сценарии|im-fin-block|data-im-target="finance"/);
});

test('an old financial snapshot is not reused after a document changes or while creating a new report',()=>{
  const stale={...data(),stale:true};
  assert.doesNotMatch(render(stale),/Нужно уточнить цену и период|Скачать Word|data-im-target="finance"/);
  assert.doesNotMatch(overviewHTML(record,stale),/Нужно уточнить цену и период|Запрос 0/);
  assert.doesNotMatch(render({...data(),state:'Создание'}),/data-action="create"/);
});

test('financial output remains escaped even in attributes and status labels',()=>{
  const bad='<img src=x onerror="bad()">';
  const s=data();
  const sources=[{url:'javascript:bad()'},{url:'http://u:p@bad.example'},{file:'outside',part:3}];
  s.report.investment={finance:{summary:bad,method:bad,
    blocks:[{title:bad,conclusion:bad,question:bad,sources,items:[{label:bad,status:bad,value:bad,detail:bad,sources}]}],
    scenarios:[{title:bad,condition:bad,result:bad,check:bad,sources}],
    benchmark:{title:bad,note:bad,items:[{label:bad,reference:bad,ours:bad,sources}]}}};
  const html=render(s);
  assert.doesNotMatch(html+overviewHTML(record,s),/<img|javascript:|bad.example|outside/);
  assert.match(html,/&lt;img/);
  assert.match(html,/Нужна проверка/);
});

test('finance-only project can be found by title and the complete report uses the standard endpoint',async t=>{
  assert.equal(projectRows([{investment_title:'Проект 123',workflow:record.workflow}], 'Проект 123').length,1);
  const calls=[];
  t.mock.method(globalThis,'fetch',async(url,params={})=>{
    if(params.method==='POST')calls.push(url);
    return Response.json(url.includes('/analyses/')?record:data());
  });
  const els=new Map();
  function find(sel){
    if(!els.has(sel))els.set(sel,{classList:{toggle(){}},querySelector:find,querySelectorAll:()=>[],scrollIntoView(){},isConnected:true});
    return els.get(sel);
  }
  const main={classList:{add(){}},querySelector:find};
  await openVenture(main,'a','report');
  assert.doesNotMatch(main.innerHTML,/href="[^"]+\/research"/);
  assert.equal(calls.length,0);
  await find('[data-action="create"]').onclick();
  assert.equal(calls.length,1);
  assert.match(calls[0],/projects\/a\/report$/);
});
