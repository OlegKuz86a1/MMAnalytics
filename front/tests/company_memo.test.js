import test from 'node:test';
import assert from 'node:assert/strict';
import {investmentHTML} from '../src/render/investment.js';

test('Company report keeps register first, eight topics and procurement last',()=>{
  const keys=['team','market','product','problem','solution','business','finance','traction','deal'];
  const chapters=keys.map(id=>({id,title:id,checks:[],lines:[],score:null}));
  const memo={chapters,companies:[{company:'<script>',inn:'123',people:[{name:'Директор <b>',role:'Директор'}]}],accounts:[],
    total:null,lead:{text:'Решение',sources:[]},strengths:[],weaknesses:[],factors:[],questions:[],metrics:[],risks:[],gates:[],
    demand:{text:'Сопоставимая поставка',sources:[{url:'https://example.org'}]}};
  const page=investmentHTML('project',{investment:{memo},intelligence:{supply:{summary:'Условия договора',items:[]}}});
  const targets=Array.from(page.matchAll(/data-im-target="([^"]+)"/g),x=>x[1]);
  assert.deepEqual(targets,['top','position','metrics','balance',...keys.filter(k=>k!=='finance'),'score','risks','gates','questions','procurement']);
  assert.ok(page.indexOf('Сопоставимая поставка')<page.indexOf('Условия договора'));
  assert.doesNotMatch(page,/<script>|ФРИИ|undefined|NaN/);
  assert.match(page,/Директор &lt;b&gt;/);
  assert.match(page,/https:\/\/example.org/);
});


test('Automatic report separates operating factors from investment readiness',()=>{
  const ref={url:'https://example.org/review'};
  const chapters=[{id:'market',title:'Рынок',score:5,why:'Указан покупатель',
    checks:[],lines:[{text:'Компания продаёт услугу.',sources:[ref]}],verdict:'Нужны акты.'}];
  const memo={automatic:true,coverage:1,chapters,companies:[],accounts:[],business:null,
    total:null,outcome:'Оценка сделки отложена.',lead:{text:'Решение',sources:[]},
    strengths:[],weaknesses:[],factors:[{title:'Рынок',score:5,weight:25,why:'Есть сегмент',sources:[ref]}],
    questions:[],metrics:[],risks:[],gates:[]};
  const page=investmentHTML('project',{investment:{memo}});
  assert.doesNotMatch(page,/полнота|Критерии и основания оценки|undefined|NaN|im-question/i);
  assert.match(page,/Оценка сделки отложена/);
  assert.match(page,/Балл \/ 10/);
  assert.match(page,/Есть сегмент/);
  assert.equal(page.match(/example.org\/review/g).length,2);
});

test('Report links team, competitors, substitution risk and exit to their evidence',()=>{
  const sources=[{url:'https://example.org/company'}];
  const comparison={blocks:[{columns:['Компания','Модель'],rows:[{name:'<svg>',values:['X1'],sources}]}],insights:['Диапазоны пересекаются.'],sources};
  const topics=['players','ai','exit'];
  const chapters=[{id:'market',title:'Рынок',score:5,checks:[],lines:topics.map(topic=>({topic,title:topic,text:'Текст',sources})),tables:[comparison]}];
  const memo={automatic:true,coverage:1,chapters,companies:[],accounts:[],business:null,
    total:null,lead:{text:'Решение',sources:[]},strengths:[],weaknesses:[],factors:[],questions:[],metrics:[],risks:[],gates:[]};
  const page=investmentHTML('project',{investment:{memo}});
  for(const name of topics){
    assert.ok(page.includes('data-im-target="'+name+'"'));
    assert.ok(page.includes('data-im-jump="'+name+'"'));
  }
  assert.match(page,/Диапазоны пересекаются/);
  assert.match(page,/&lt;svg&gt;/);
  assert.doesNotMatch(page,/<svg>|undefined|NaN/);
});

test('Chapter research keeps finance inside business, navigable with linked criteria',()=>{
  const chapters=['business','finance'].map(id=>({id,title:id,score:null,lines:[],
    research_method:'Сверяем отчётные годы.',
    checks:[{label:'Динамика',status:'По юрлицу',text:'Отчётность <проект>',sources:[{url:'https://example.org/balance'}]}]}));
  const memo={automatic:true,chapters,companies:[],accounts:[],business:null,total:null,
    lead:{text:'Решение',sources:[]},strengths:[],weaknesses:[],factors:[],questions:[],metrics:[],risks:[],gates:[]};
  const page=investmentHTML('project',{investment:{memo}});
  assert.match(page,/data-im-jump="project-finance"/);
  assert.match(page,/data-im-target="project-finance"/);
  assert.match(page,/Сверяем отчётные годы/);
  assert.match(page,/Отчётность &lt;проект&gt;/);
  assert.match(page,/im-basis-fold" open/);
  assert.equal(page.match(/example.org\/balance/g).length,2);
});
