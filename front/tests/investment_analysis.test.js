import test from 'node:test';
import assert from 'node:assert/strict';
import {reportHTML,bindReport} from '../src/render/documents.js';
import {bindInvestment} from '../src/render/investment.js';

const file={name:'Документ.pdf',parts:13,ocr:[],empty:[],sha:'123'};
const source={file:file.name,part:10,place:'Стр. 10',quote:'10 млн руб.'};
const titles=['Команда','Продукт','Проблема','Решение','Рынок','Продажи','Финансы','Сделка','Риски'];
const sections=titles.map((title,i)=>({
  id:'s'+i,title,status:['ready','limited','missing','review','unavailable'][i%5],
  evidence:'По состоянию на 2021 год',conclusion:'Показатели устарели',
  question:'Каковы результаты за этот год?',sources:[source,source]
}));
const items=['conflict','boundary','gap'].map((status,i)=>({
  left:'s1',right:'s'+(i+2),status,text:'Сравнить периоды',action:'Запросить план',sources:[source]
}));
const cross={status:'complete',checked:36,items};
const analysis={model:'qwen4',method:'Обработаны исходные материалы.',sections,cross};
const memo={
  title:'Проект',thesis:'Тезис',decision:'Запросы',strengths:[],weaknesses:[],risks:[],metrics:[],
  questions:[],topics:[{title:'Пункт из старого отчёта',text:'Исходный вывод'}],method:'По документам'
};
const snapshot=analysis=>({files:[file],report:{
  files:[file],date:'2026-12-19',version:1,investment:{...memo,analysis},
  name:file.name,page_images:[10],sections:[],appendix:[]
}});
const render=a=>reportHTML('real',snapshot(a),true);

test('nine numbered sections replace legacy topics only on a fresh analysis',()=>{
  const html=render(analysis);
  assert.match(html,/Оглавление анализа/);
  assert.match(html,/Разбор проекта/);
  assert.equal((html.match(/class="im-finding"/g)||[]).length,9);
  assert.doesNotMatch(html,/Пункт из старого отчёта|im-benchmark|ФРИИ/);
  assert.ok(html.indexOf('data-im-jump="analysis"')<html.indexOf('В пользу проекта'));
  assert.ok(html.indexOf('Сверка между разделами')>html.indexOf('class="im-finding"'));
  for(const item of ['<span>09</span>','По состоянию на 2021 год','Показатели устарели',
    'Каковы результаты за этот год?','Разбор недоступен','Нужна проверка аналитика','Данные неполные',
    'Противоречие','Риск подмены показателя','Недостаточно данных','Проверено пар — 36',
    'data-im-jump="1">02 · Продукт','data-im-jump="4">05 · Рынок','data-im-target="4"']){
    assert.ok(html.includes(item),item);
  }
  assert.equal((html.match(/real\/slides\/10\/image/g)||[]).length,12);
  for(const absent of [undefined,{}, {sections:[]}]){
    assert.match(render(absent),/Пункт из старого отчёта/);
    assert.doesNotMatch(render(absent),/data-im-jump|im-analysis/);
  }
  assert.doesNotMatch(reportHTML('real',{...snapshot(analysis),stale:true}),/im-analysis|Разбор проекта|Оглавление анализа/);
});

test('missing, partial and unavailable checks never imply validation',()=>{
  const clean={status:'complete',checked:36,items:[]};
  assert.match(render({...analysis,cross:clean}),/В проверенных парах расхождений не найдено/);
  const partial=render({...analysis,cross:{...cross,status:'partial',checked:2}});
  assert.match(partial,/Проверена только часть связей · Проверено пар — 2/);
  assert.match(partial,/Противоречие/);
  for (const data of [undefined,{status:'unavailable'}, {...clean,checked:0},{...clean,checked:37}]){
    const text=render({...analysis,cross:data});
    assert.match(text,/Сверка недоступна/);
    assert.doesNotMatch(text,/Сверка завершена|расхождений не найдено/);
  }
});

test('internal comparison stays out of the report without removing references to the fund',()=>{
  const data={...analysis,sections:[{...sections[0],evidence:'Проект участвовал в акселераторе ФРИИ.'},...sections.slice(1)]};
  const benchmark={title:'Сравнение с отчётом ФРИИ',note:'Внутреннее примечание',
    items:[{label:'Пилот',reference:'Первая оценка',ours:'Вторая оценка',sources:[{url:'https://internal.test/'}]}]};
  const html=render({...data,benchmark});
  assert.equal(html,render(data));
  assert.match(html,/Проект участвовал в акселераторе ФРИИ/);
  assert.doesNotMatch(html,/im-benchmark|internal\.test|Внутреннее примечание/);
});

test('section identifiers, citations and values remain inert',()=>{
  const unsafe='"><svg onload="error()">';
  const sources=[null,{url:'javascript:alert()'},{url:'https://user:pass@bad.example'},
    {file:'outer',part:10},{file:file.name,part:'10/../../bad',place:unsafe},
    {url:'https://public.test/path?a=1&b=2'}];
  const html=render({...analysis,
    sections:[{id:unsafe,title:unsafe,status:unsafe,conclusion:unsafe,sources},sections[1]],
    cross:{status:'partial',checked:1,items:[{...items[0],left:unsafe,right:'bogus',text:unsafe}]}
  });
  assert.match(html,/&lt;svg/);
  assert.match(html,/data-im-jump="0"/);
  assert.match(html,/https:\/\/public.test\/path\?a=1&amp;b=2/);
  assert.match(html,/real\/slides\/10\/image/);
  assert.doesNotMatch(html,/<svg|javascript:|bad.example|\.\.\/|bogus/);
});

test('section jumps are scoped to this report and focus only their target',()=>{
  const visited=[];
  const target={dataset:{imTarget:'3'},scrollIntoView:()=>visited.push('scroll'),focus:()=>visited.push('focus')};
  const link={dataset:{imJump:'3'}};
  const el={
    querySelector:key=>key==='.im-nav'?{}:null,
    querySelectorAll:key=>key==='[data-im-target]'?[target]:key==='[data-im-jump]'?[link]:[]
  };
  bindInvestment(el);
  link.onclick();
  assert.deepEqual(visited,['focus','scroll']);
});

test('printing opens only evidence and appendices and restores their closed state',t=>{
  const proof={open:false}, appendix={open:false}, comparison={open:false};
  const details=new Map([['.more-proof',proof],['.data-appendix',appendix],['.im-benchmark',comparison]]);
  const print={};
  const el={
    querySelector:k=>k.includes('data-action="print"')?print:k==='.im-nav'?null:{},
    querySelectorAll:k=>[...details].filter(([name])=>k.includes(name)).map(([,node])=>node)
  };
  const existing=globalThis.window;
  t.after(()=>{if(existing===undefined)delete globalThis.window;else globalThis.window=existing;});
  let open;
  globalThis.window={print:()=>{open=[proof.open,appendix.open,comparison.open];}};
  bindReport(el,'real',snapshot(analysis));
  print.onclick();
  assert.deepEqual(open,[true,true,false]);
  assert.deepEqual([proof.open,appendix.open,comparison.open],[false,false,false]);
});
