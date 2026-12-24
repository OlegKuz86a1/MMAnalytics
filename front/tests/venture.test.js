import assert from 'node:assert/strict';
import test from 'node:test';
import {progressHTML,projectStage,projectFrame,overviewHTML,researchHTML,openVenture} from '../src/render/venture.js';
import {documentsHTML,threadMessages,reportHTML} from '../src/render/documents.js';

const record=()=>({
  id:'abc',status:'done',filename:'Проект.pdf',verification_state:'complete',
  workflow:{stage:'done',message:'Отчёт готов'},
  result:{insights:[{section:'product',slide:1,text:'Старый текст'}],slides:[],red_flags:[]},
  reviewed_brief:[{section:'product',slide:5,text:'Уточнённая модель',evidence:'Уточнённая модель'}],
  verification:{company:'Стартап',checked:'2026-03-01',profile:{inn:'1111111111',ru:'Датчики'},
    alerts:[],attempts:[],years:[],slides:[1],reviewed:[],rows:[
      {title:'План поставок',kind:'plan',deck:'План',external:'Нет данных',slides:[2],links:[]}
    ],
    market:[{label:'Обзор',quote:'Исследование рынка',url:'https://audit.test/doc'}],
    library:[{label:'Таблица',quote:'Выпуск товаров',url:'https://public.test/doc'}],
    competitor:[{label:'Аналог',url:'https://other.test/product',quote:'Предложение'}]
  }
});
const snapshot=()=>({
  files:[{name:'Проект.pdf',sha:'xyz',parts:5,empty:[],ocr:[]}],messages:[],
  report:{version:2,name:'Проект.pdf',date:'2026-12-17T00:00:00Z',sections:[],appendix:[],page_images:[3],
      highlights:[
        {kind:'technology',title:'Прототип',text:'Заявлен образец',sources:[{file:'Проект.pdf',part:3,place:'Стр. 3',quote:'Есть образец'}]},
        {kind:'risk',title:'Риск',text:'Нужен поставщик',sources:[],note:'<script>'},
        {kind:'comparison',title:'План поставок',text:'По данным Чеко',sources:[{url:'javascript:evil',label:'<a>'},{url:'https://public.test/registry',label:'Реестр'}]}
      ]}
});

test('one report and one chat, no duplicate composer on documents',()=>{
  const shell=projectFrame('abc','report');
  assert.match(shell,/Отчёт по проекту/);
  assert.doesNotMatch(shell,/Разделы проекта|Результаты|#project\/abc\//);
  assert.equal((shell.match(/class="venture-ask"/g)||[]).length,1);
  const documents=documentsHTML('abc',snapshot());
  assert.match(documents,/data-preview/);
  assert.doesNotMatch(documents,/textarea|Подготовить отчёт/);
  const html=reportHTML('abc',snapshot(),true);
  assert.match(html,/Скачать Word/);
  assert.doesNotMatch(html,/#pitch|#company/);
});

test('registry preview is provisional, escaped, and replaced by checked financials',()=>{
  const candidate={company:'<script>Компания</script>',inn:'1234567890',basis:'<b>Сверка</b>',
    registry:'javascript:alert(1)',slides:[4,16],ogrn:'1027700132195',
    years:[{year:2024,revenue:200,net_profit:-5,url:'https://bo.nalog.gov.ru/download/bfo/pdf/71'}]};
  for(const stage of ['reading','checking']){
    const r={...record(),workflow:{stage,candidate},verification_state:'checking'};
    if(stage==='reading')Object.assign(r,{status:'running',done_slides:2,total_slides:7});
    const html=progressHTML(r,null,'report');
    assert.match(html,/Предварительное совпадение в Чеко/);
    assert.match(html,/ИНН 1234567890/);
    assert.match(html,/убыток 5 ₽/);
    assert.match(html,/ОГРН 1027700132195/);
    assert.match(html,/Отчётность ФНС/);
    assert.match(html,/slides\/16\/image/);
    assert.doesNotMatch(html,/javascript:|<script>|<b>Сверка|Чеко подтвердил|ИНН 1111111111/);
  }
  const r={...record(),workflow:{stage:'report',candidate}};
  r.verification.years=[{year:2025,revenue:0,net_profit:5}];
  r.verification.registry='https://checko.ru/company/1027700132195';
  const html=progressHTML(r,null,'report');
  assert.match(html,/Чеко подтвердил ИНН 1111111111/);
  assert.match(html,/href="https:\/\/checko.ru\/company\/1027700132195"/);
  assert.match(html,/2025 год выручка 0 ₽, чистая прибыль 5 ₽/);
  assert.doesNotMatch(html,/Предварительное|1234567890/);
});

test('workflow does not report completion while verification or generation is running',()=>{
  const data=record(), s=snapshot();
  assert.equal(projectStage(data,s),'done');
  assert.equal(projectStage({...data,status:'running'}),'reading');
  assert.equal(projectStage({...data,status:'failed'}),'failed');
  assert.equal(projectStage({...data,workflow:{stage:'checking'}},s),'checking');
  assert.equal(projectStage(data,{...s,building:true,state:'В работе'}),'report');
  assert.equal(projectStage(data,{...s,error:'Ошибка'}),'failed');
  assert.equal(projectStage(data,{...s,stale:true}),'review');
  const refreshing=reportHTML('abc',{...s,state:'Сверяем',stale:true},true);
  assert.match(refreshing,/Обновляем отчёт по новым данным/);
  assert.doesNotMatch(refreshing,/Показана предыдущая версия|Скачать Word/);
  assert.match(reportHTML('abc',{...s,state:'Сверяем'},true),/Показана предыдущая версия/);
  assert.equal(projectStage({...data,verification_state:'partial'},s),'review');
  assert.equal(projectStage({...data,workflow:{stage:'idle'}},{}),'idle');
});

test('overview prefers reviewed claims; research keeps evidence and conflicts separate',()=>{
  const data=record(), s=snapshot();
  const summary=overviewHTML(data,s);
  assert.match(summary,/Уточнённая модель/);
  assert.match(summary,/data-slide="5"/);
  assert.match(summary,/План поставок/);
  assert.doesNotMatch(summary,/Старый текст|Исследование рынка|javascript:/);
  const research=researchHTML(data,s);
  for(const text of ['data-project-links','Прототип','План поставок','Исследование рынка','Выпуск товаров','https://other.test/product']){
    assert.equal(research.split(text).length-1,1);
  }
  assert.doesNotMatch(research,/<script>|javascript:/);
  const unbound=researchHTML({...data,verification_state:'review'}, {...s,stale:true});
  assert.doesNotMatch(unbound,/other.test|audit.test|public.test|План поставок/);
  const html=reportHTML('abc',s,true);
  for(const text of ['По заявлению авторов','Нужно сверить','План поставок','https://public.test/registry','slides/3/image','&lt;script&gt;'])assert.ok(html.includes(text));
  assert.doesNotMatch(html,/javascript:|<script>/);
});

test('chat messages are escaped and older material is identified',()=>{
  const html=threadMessages({...snapshot(),messages:[{question:'<h1>',sources:['old'],answers:[{file:'old.docx',text:'<script>'}]}]});
  assert.match(html,/Ответ из истории/);
  assert.doesNotMatch(html,/<h1>|<script>/);
});

test('a second click during generation cannot post another job',async t=>{
  const data=record();
  const s={...snapshot(),report:null};
  const calls=[];
  t.mock.method(globalThis,'fetch',async(url,params={})=>{
    if(params.method==='POST')calls.push(url);
    return Response.json(url.includes('/analyses/')?data:s);
  });
  const els=new Map();
  function find(sel){
    if(!els.has(sel))els.set(sel,{classList:{toggle(){}},querySelector:find,querySelectorAll:()=>[],scrollIntoView(){},isConnected:true});
    return els.get(sel);
  }
  const main={classList:{add(){}},querySelector:find};
  await openVenture(main,'abc','report');
  assert.equal(calls.length,0);
  const create=find('[data-action="create"]');
  await Promise.all([create.onclick(),create.onclick()]);
  assert.equal(calls.length,1);
  assert.match(calls[0],/projects\/abc\/report$/);
});

test('checking and generation leave document previews available without edit controls',async t=>{
  const data=record();
  const s=snapshot();
  const writes=[];
  t.mock.method(globalThis,'setTimeout',()=>0);
  t.mock.method(globalThis,'fetch',async(url,params={})=>{
    if(params.method==='POST')writes.push(url);
    return Response.json(url.includes('/analyses/')?data:s);
  });
  for(const phase of ['checking','report']){
    data.workflow.stage=phase;
    const preview={},remove={};
    const card={querySelector:q=>q==='[data-preview]'?preview:remove};
    const els=new Map();
    function find(sel){
      if(sel.startsWith('[data-action='))return null;
      if(!els.has(sel))els.set(sel,{classList:{toggle(){}},querySelector:find,
        querySelectorAll:q=>q==='.attached .file-card'?[card]:[],isConnected:true});
      return els.get(sel);
    }
    const main={classList:{add(){}},querySelector:find};
    await openVenture(main,'abc','documents');
    assert.equal(preview.disabled,false);
    assert.equal(typeof preview.onclick,'function');
    assert.equal(remove.disabled,true);
    assert.equal(find('button').disabled,true);
    await openVenture(main,'abc','report');
    assert.doesNotMatch(find('.venture-content').innerHTML,/data-action="create"/);
  }
  assert.equal(writes.length,0);
});

test('polling only downloads full data on phase changes; no auto-post and no lost chat draft',async t=>{
  const data={...record(),status:'running',workflow:{stage:'reading'},done_slides:2,total_slides:10};
  const calls=[],timers=[];
  t.mock.method(globalThis,'setTimeout',fn=>timers.push(fn));
  t.mock.method(globalThis,'clearTimeout',()=>{});
  t.mock.method(globalThis,'fetch',async(url,params={})=>{
    calls.push({url,method:params.method});
    return Response.json(url.includes('/analyses/')||url.endsWith('/progress')?data:snapshot());
  });
  const els=new Map();
  function find(sel){
    if(!els.has(sel))els.set(sel,{classList:{toggle(){},add(){}},querySelector:find,
      querySelectorAll:()=>[],replaceChildren(){},isConnected:true});
    return els.get(sel);
  }
  await openVenture(find('main'),'poll','overview');
  find('textarea').value='Мой вопрос';
  find('textarea').oninput();
  assert.match(find('.venture-progress').innerHTML,/20%/);
  data.done_slides=3;
  await timers.shift()();
  assert.match(find('.venture-progress').innerHTML,/30%/);
  assert.equal(calls.length,2);
  assert.match(calls[1].url,/progress$/);
  for(const phase of ['checking','report','done']){
    data.status='done';
    data.workflow.stage=phase;
    await timers.shift()();
    assert.match(find('.venture-progress').innerHTML,new RegExp('data-step="'+phase+'"'));
  }
  assert.equal(timers.length,0);
  assert.equal(calls.some(x=>x.method==='POST'),false);
  await openVenture(find('main'),'poll','report');
  assert.equal(find('textarea').value,'Мой вопрос');
});

test('report progress distinguishes unresolved registration from completed document reading',()=>{
  const data={...record(),workflow:{stage:'report',message:'Ищу поставщиков'}};
  const failed=progressHTML({...data,verification_state:'review',verification_message:'Сверьте <ИНН>'},null,'report');
  assert.match(failed,/Сверка не завершена/);
  assert.match(failed,/Сверьте &lt;ИНН&gt; Анализ документов продолжается/);
  assert.doesNotMatch(failed,/✓ Сверяем сведения|Чеко подтвердил/);
  const ok=progressHTML(data,null,'report');
  assert.match(ok,/Чеко подтвердил ИНН 1111111111/);
  assert.match(ok,/Ищу поставщиков/);
  assert.doesNotMatch(reportHTML(data.id,{...snapshot(),state:'Ищу поставщиков'},true),/Ищу поставщиков/);
});

test('registry without a website does not display zero search results during analysis',()=>{
  const data=record();
  data.verification.profile.ru='';
  data.verification.market=[];
  data.verification.competitor=[];
  data.workflow.stage='report';
  const html=researchHTML(data,{state:'Ищу сведения'});
  assert.match(html,/Результаты поиска рынка и конкурентов появятся/);
  assert.doesNotMatch(html,/Источники по рынку · 0|Возможные конкуренты · 0/);
});

test('Показываем ход проверки и задержку ответа сервера',()=>{
  const data=record();
  data.workflow={stage:'report',message:'Сверяем выводы',progress:{seconds:125,completed:3,heartbeat:62}};
  const html=progressHTML(data,null,'report');
  assert.match(html,/2 мин 5 с/);
  assert.match(html,/Сохранено результатов: 3/);
  assert.match(html,/давно не обновлял статус/);
  assert.doesNotMatch(html,/Старый текст/);
});
