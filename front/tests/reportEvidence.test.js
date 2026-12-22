import test from 'node:test';
import assert from 'node:assert/strict';
import {contracts,marketSummary} from '../src/render/reportEvidence.js';
import {publicPanel} from '../src/render/independent.js';
import {filterArchive} from '../src/render/standalone.js';

test('Только сопоставимые конкуренты со своим источником, без повторов',()=>{
  const good={domain:'x.com',category:'direct',name:'Фирма',sources:[{url:'https://x.com/item',quote:'Насос'}]};
  const html=marketSummary({intelligence:{topic:'Насосы',rivals:[good,good,{...good,name:'Чужая ссылка',domain:'y.com'}]}},()=>null);
  assert.equal(html.split('Фирма').length,2);
  assert.doesNotMatch(html,/Чужая ссылка/);
});

test('Закупки появляются только при наличии договоров',()=>{
  assert.equal(contracts([]),'');
  const html=contracts([{first:'2024-01-01',last:'2025-02-05',title:'Аналогичная продукция',
    count:1,records:[],annual:[{last:'2025-02-05',year:2025,count:1,buyer:'Завод',url:'https://zakupki.gov.ru/epz/contract/card'}]}]);
  assert.match(html,/Завод/);
  assert.match(html,/05.02.2025/);
  assert.match(html,/<details class="im-eis-items">/);
});

test('Поиск по реестру работает отдельно, фильтр учитывает страну публикации',()=>{
  const html=publicPanel('patents',{rospatent:true,enabled:false});
  assert.match(html,/Роспатент и Google Patents/);
  assert.doesNotMatch(html,/Добавить поиск в интернете/);
  const items=[{number:'RU123456U1'},{number:'CA765432A1'}];
  assert.deepEqual(filterArchive(items,'','ru'),[items[0]]);
  assert.deepEqual(filterArchive(items,'','world'),[items[1]]);
});

test('Упоминания в презентации и кандидаты с сайтов не получают статус прямого конкурента',()=>{
  const html=marketSummary({deck_rivals:[{name:'Проект А',file:'x',part:3}],
    intelligence:{topic:'Пример',rivals:[{domain:'site.ru',name:'Проект Б',category:null,
      proof:{product:{quote:'Сходные изделия',url:'https://site.ru/product'}}}]}},()=>'<a>Слайд 3</a>');
  assert.match(html,/Проект А/);
  assert.match(html,/Слайд 3/);
  assert.match(html,/Кандидаты для сравнения \(1\)/);
  assert.match(html,/Проект Б/);
  assert.doesNotMatch(html,/Прямой конкурент|data-memo-open/);
});


import {companySummary,commercialSummary} from '../src/render/reportEvidence.js';

test('Различаем связанное юрлицо и возможного получателя. Источники открываются отдельно',()=>{
  const report={company_check:{company:'Завод',profile:{inn:'111'},slides:[1],related_entities:[{company:'Бюро',inn:'222'}]},
    recipient:{state:'unknown',text:'Получатель не указан',sources:[{part:3}],
      candidate:{company:'Бюро',inn:'222',text:'Общий директор',sources:[{part:2}]}}};
  const page=companySummary(report,x=>x.sources.map(s=>s.part?'слайд '+s.part:'').join(' '));
  assert.match(page,/Кандидат для проверки/);
  assert.match(page,/слайд 3/);
  assert.match(page,/слайд 2/);
  assert.equal(page.split('Бюро').length,2);
});
test('В сверке видны обе цитаты и нет ссылок на чужой домен',()=>{
  const source={url:'https://demo.org/offer',quote:'Продажа датчика'};
  const evidence=[{supplier:source,k:'business',label:'Поставка',project:{part:5,quote:'Продажа системы'}}];
  const item={name:'Завод',domain:'demo.org',status:'likely',source,evidence,reason:'Сверьте регион.'};
  const html=commercialSummary({intelligence:{commercial:{items:[item,{...item,domain:'bad.com',name:'Ошибка'}]}}},
      row=>row.sources.map(x=>x.url||'№'+x.part).join(''));
  assert.match(html,/Продажа датчика/);
  assert.match(html,/№5/);
  assert.match(html,/https:\/\/demo.org\/offer/);
  assert.doesNotMatch(html,/Ошибка/);
});


test('Проверку поставок видно без карточек конкурентов, у запроса цен есть первоисточник',()=>{
  const item={stage:'prices',heading:'Запрос цен',subject:'Поставка <оборудования>',label:'Запрос цен',
    note:'Победитель не указан.',url:'https://market.ru/1',sources:[{url:'https://market.ru/1'}]};
  const html=commercialSummary({intelligence:{supply:{summary:'Нет акта',items:[item,
    {...item,heading:'Неверная ссылка',url:'javascript:void(0)'}]}}},x=>x.sources[0].url);
  assert.match(html,/Поставки и запросы заказчиков/);
  assert.match(html,/Победитель не указан/);
  assert.match(html,/market.ru\/1/);
  assert.doesNotMatch(html,/<оборудования>|Неверная ссылка/);
});


test('Сегмент получает ссылку на документ, пробел поиска виден в отчёте',()=>{
  const report={sector:{profile:{ru:'Датчики давления'},anchor:{part:11}},research_status:{issue:'Уточните рынок.'}};
  const html=marketSummary(report,x=>'Слайд '+x.sources[0].part);
  assert.match(html,/Датчики давления/);
  assert.match(html,/Слайд 11/);
  assert.match(html,/Уточните рынок/);
});

test('Отделяем правообладателя от получателя инвестиций',async()=>{
  const {companySummary}=await import('../src/render/reportEvidence.js');
  const data={company_check:{company:'Компания',profile:{inn:'0000000000'},product_owner:{details:'https://firm.test/legal'}},
    recipient:{state:'unknown',text:'Заявитель неизвестен.'}};
  const html=companySummary(data,item=>item.sources.map(x=>x.url).join(' '));
  assert.match(html,/Правообладатель продукта/);
  assert.match(html,/firm.test\/legal/);
  assert.match(html,/Заявитель неизвестен/);
});

test('Две страницы одного сайта различаются по назначению',async()=>{
  const {citations}=await import('../src/render/investment.js');
  const owner={source:'https://firm.test/product',details:'https://firm.test/legal'};
  const html=citations({sources:[{url:owner.source},{url:owner.details}]},{company_check:{product_owner:owner}},'id');
  assert.match(html,/Лицензия · firm.test/);
  assert.match(html,/Реквизиты · firm.test/);
});

test('Сверка предложений ведёт к слайду и источнику поставщика. Старые кандидаты не дублируются',()=>{
  const product=[{file:'doc.pdf',part:7,quote:'Вопрос о датчике'},{url:'https://test.example/product',quote:'Расходомер промышленный'}];
  const hit={category:'technical',domain:'test.example',name:'Датчик',text:'Контроль расхода',pairs:{product},gaps:['покупатели']};
  const show=items=>marketSummary({intelligence:{topic:'Измерения',rivals:[{name:'Лишний',domain:'test.example',sources:[product[1]]}]},
    investment:{memo:{chapters:[{id:'market',alternatives:items}]}}},x=>x.sources.map(s=>s.url||'стр. '+s.part).join(' '),true);
  const html=show([hit,hit]);
  assert.match(html,/data-im-target="players"/);
  assert.match(html,/Технологический аналог/);
  assert.match(html,/стр. 7 https:\/\/test.example\/product/);
  assert.match(html,/Требуют проверки \(покупатели\)/);
  assert.equal(html.split('Контроль расхода').length,2);
  assert.doesNotMatch(html,/Лишний/);
  for(const item of [{...hit,category:'direct'},{...hit,domain:'other.example'},
    {...hit,pairs:{product:[product[0],{...product[1],url:'javascript:alert(1)'}]}}]){
    assert.doesNotMatch(show([item]),/Контроль расхода/);
  }
});

test('Производитель и получатель денег имеют отдельные основания',async()=>{
  const {companySummary}=await import('../src/render/reportEvidence.js');
  const data={company_check:{company:'Производитель',profile:{inn:'0000000000'},
    binding_url:'https://firm.test/products',maker:{brand:'example'}},
    recipient:{state:'unknown',text:'Заявитель неизвестен.'}};
  const html=companySummary(data,item=>item.sources.map(x=>x.url).join(' '));
  assert.match(html,/Разработчик или производитель/);
  assert.match(html,/firm.test\/products/);
  assert.match(html,/Заявитель неизвестен/);
});
test('Из общего списка уходит только разобранный кандидат',()=>{
  const report={deck_rivals:['Альфа','Бета'].map(name=>({name,file:'file',part:3})),
    investment:{memo:{chapters:[{id:'market',lines:[{deck_candidate:'Альфа'}]}]}}};
  const html=marketSummary(report,()=>'',true);
  assert.doesNotMatch(html,/Альфа/);
  assert.match(html,/Бета/);
});
