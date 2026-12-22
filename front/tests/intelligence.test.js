import test from 'node:test';
import assert from 'node:assert/strict';
import {intelligenceHTML} from '../src/render/intelligence.js';

test('market contracts show scope, quote and pending suppliers separately',()=>{
  const market_contracts={total:10,contracts:0,checked:1,related:1,buyers:0,repeat:0,new:0,
    regions:['77'],days:['2026-12-15'],laws:['223'],as_of:'2026-12-18',phrases:['товар'],
    suppliers:[{name:'Поставщик',kind:'related',count:1}],skipped:0,batches:1,hits:1,
    entries:[{kind:'related',reg:'123',quote:'<b>Описание</b>',url:'https://zakupki.gov.ru/card',
      date:'2026-11-03',law:'223',region:'77',buyer:'12345',amount:'100 RUB',multiple:true}]};
  const html=intelligenceHTML({intelligence:{topic:'A',market_contracts,rivals:[],metrics:[],additional:[]}});
  assert.match(html,/Спрос по данным ЕИС/);
  assert.match(html,/поставщик по смежной закупке/);
  assert.match(html,/Смежные закупки · 1/);
  assert.match(html,/Юрлицо не установлено/);
  assert.match(html,/за весь заказ/);
  assert.match(html,/https:\/\/zakupki.gov.ru\/card/);
  assert.doesNotMatch(html,/<b>Описание|Закупки по категории продукта/);
});

test('category decisions and EIS statuses stay distinct from leads and unsafe URLs',()=>{
  const groups=['direct','likely','indirect','technical'].map(key=>({key,title:key,count:1,rule:'test'}));
  const rivals=[...groups,{key:null}].map((g,i)=>({name:'Vendor '+i,values:{},sources:[],
    category:g.key,reason:'<img>',category_ref:{quote:'support',url:'javascript:bad'}}));
  const html=intelligenceHTML({intelligence:{topic:'Machines',additional:[],metrics:[],rivals,
    classification:{groups,previous:1,total:5,unresolved:1},procurement:{message:'ЕИС не проверена',
      people:[],items:[{reg:'123',url:'https://zakupki.gov.ru/epz/contract/card',product:'<script>',
      law:'44',name:'Applicant',status:'pointer'}]}}});
  for (const [i,g] of groups.entries()){
    assert.ok(html.includes('<h3>'+g.key+'</h3>'));
    assert.equal(html.split('Vendor '+i).length,2);
  }
  assert.match(html,/Недостаточно данных для сравнения · 1/);
  assert.match(html,/Только Чеко/);
  assert.match(html,/Карточка ЕИС № 123/);
  assert.doesNotMatch(html,/<img>|<script>|javascript:|Сверено с ЕИС|undefined/);
});

test('verified contracts show price without attributing a purchase to the project product',()=>{
  const html=intelligenceHTML({intelligence:{topic:'Machines',additional:[],metrics:[],rivals:[],
    procurement:{message:'Данные ЕИС',people:[],verified:1,items:[{reg:'321',amount:'140 RUB',
      date:'2024-01-02',law:'223',status:'verified',name:'X',related:false}]}}});
  assert.match(html,/140 RUB/);
  assert.match(html,/Сверено с ЕИС/);
  assert.match(html,/Связь с продуктом проекта не установлена/);
  assert.match(html,/0 из 1/);
});

test('market cards keep citations, reject unsafe links and separate leads',()=>{
  const report={name:'Deck.pdf',page_images:[1],intelligence:{
    topic:'<img>',additional:[],metrics:[{title:'10%',label:'Спрос',note:'<script>',sources:[
      {file:'Deck.pdf',part:1,place:'Страница 1'},
      {url:'https://example.com/report',place:'Публикация'},
      {url:'javascript:alert(1)',place:'Bad'}]}],
    rivals:[{name:'Лидер',probable:true,values:{},sources:[]},
      {name:'Аналог',probable:false,values:{},sources:[]}]
  }};
  const html=intelligenceHTML(report,'abc');
  assert.match(html,/Вероятные прямые конкуренты · 1/);
  assert.match(html,/Кандидат для проверки/);
  assert.match(html,/https:\/\/example.com\/report/);
  assert.match(html,/abc\/slides\/1\/image/);
  assert.doesNotMatch(html,/<script>|<img>|javascript:/);
  assert.equal(intelligenceHTML({}),'');
});

test('unbound product research keeps deck and web evidence separate',()=>{
  const data={topic:'Датчики',anchor:{file:'deck.pdf',part:1,quote:'Выпускаем датчики',place:'Слайд'},
    collection:{read:3,archived:0,added:2,checked:'2026-12-17'},metrics:[],additional:[],
    rivals:[{name:'А',values:{product:'Совпадает'},sources:[],proof:{
      product:{part:1,quote:'Решение <script>',url:'https://test.example/product'}}}]};
  const html=intelligenceHTML({intelligence:data,name:'deck.pdf',page_images:[1]},'abc');
  assert.match(html,/В базу добавили 2 фрагмента/);
  assert.match(html,/Выпускаем датчики/);
  assert.match(html,/Открыть источник/);
  assert.doesNotMatch(html,/<script>/);
});
test('supplier review includes quotations, secondary sites and evidence gaps',()=>{
  const row={name:'Supplier',probable:false,values:{},sources:[],secondary:true,study:{pages:1,urls:['https://vendor.test/'],
    findings:{deployment:{quote:'Смонтировано 5 ячеек <unsafe>',url:'https://vendor.test/case'}}}};
  const html=intelligenceHTML({intelligence:{topic:'A',metrics:[],additional:[],rivals:[row],
    diligence:{total:1,pages:1,cases:1,checked:'2026-12-17'}}},'1');
  assert.match(html,/Другие проверенные сайты · 1/);
  assert.match(html,/Смонтировано 5 ячеек/);
  assert.match(html,/При углублённой проверке отдельную цитату не нашли/);
  assert.match(html,/https:\/\/vendor.test\/case/);
  assert.doesNotMatch(html,/<unsafe>/);
});

test('outside research keeps new candidates separate from likely direct rivals',()=>{
  const item={values:{},name:'Example <test>',probable:false,sources:[],from_outside:true,
    external:[{quote:'Обзор <b>категории</b>',url:'https://expo.test/offer',place:'Выставка'}]};
  const html=intelligenceHTML({intelligence:{topic:'A',metrics:[],additional:[],rivals:[item],
    outside:{before:0,after:1,prior:0,now:0,added:1,sources:1,pages:8,ok:1,queries:2}}},'1');
  assert.match(html,/До поиска в списке было поставщиков 0, после поиска 1/);
  assert.match(html,/Вероятных прямых конкурентов было 0, стало 0/);
  assert.match(html,/https:\/\/expo.test\/offer/);
  assert.match(html,/Часть поисковых запросов/);
  assert.doesNotMatch(html,/<test>|<b>категории/);
});

test('EIS coverage and quotation from the linked specification',()=>{
  const market_contracts={total:10,contracts:1,checked:1,related:0,buyers:1,repeat:0,new:1,
    before:{version:3,contracts:0,related:2,buyers:0,checked:4,specs:0,added:1,left:0},
    start:'2024-01-01',annual:[{year:'2024',contracts:10,regions:1,days:1}],expected:1000,represented:1,
    specs:{attempted:1,read:1,analyzed:1,complete:true},regions:['77'],days:['2024-06-10'],laws:['44'],
    as_of:'2026-12-18',phrases:['товар'],suppliers:[],skipped:0,batches:1,hits:1,
    entries:[{kind:'product',reg:'123',quote:'Товар',url:'https://zakupki.gov.ru/card',
      spec:{name:'ТЗ.docx',origin:'Извещение',number:'123',url:'https://zakupki.gov.ru/file',
      facts:[{label:'Параметр',place:'стр. 1',quote:'<input> 50 кг',warning:'Сверьте числа'}]}}]};
  market_contracts.fit={checked:1,total:1,complete:true,counts:{review:1}};
  market_contracts.entries[0].spec.facts.push({label:'Условия',place:'стр. 2',quote:'Есть гарантия',
    fit:{status:'review',label:'Нужна сверка',question:'Каков срок гарантии?',source:{
      file:'test.pdf',part:1,place:'стр. 1',quote:'<input> test',ocr:true,comparison:true}}});
  const html=intelligenceHTML({name:'test.pdf',page_images:[1],intelligence:{topic:'A',market_contracts,rivals:[],metrics:[],additional:[]}},'id',45);
  assert.match(html,/Сравнение с версией 3/);
  assert.match(html,/После отчёта база пополнилась/);
  assert.match(html,/Сверьте числа/);
  assert.match(html,/Требования заказчиков и продукт стартапа/);
  assert.match(html,/Каков срок гарантии/);
  assert.match(html,/&lt;input&gt; test/);
  assert.match(html,/Проверьте столбец/);
  assert.match(html,/Проверили 1 условие из 1\. Из них по категории продукта 1, по смежным закупкам 0/);
  market_contracts.entries[0].kind='related';
  const indirect=intelligenceHTML({intelligence:{topic:'A',market_contracts,rivals:[],metrics:[],additional:[]}},'id');
  assert.match(indirect,/Все проверенные условия относятся к смежным/);
  assert.doesNotMatch(indirect,/Что спросить у команды/);
  assert.match(html,/id\/slides\/1\/image/);
  assert.match(html,/Технические задания/);
  assert.match(html,/2024-01-01/);
  assert.match(html,/https:\/\/zakupki.gov.ru\/file/);
  assert.match(html,/&lt;input&gt; 50 кг/);
  assert.doesNotMatch(html,/<input>|730 дней/);
});

test('technical profile distinguishes public leads, plans, citations and geography',()=>{
  const technical_profile={files:1,read:1,copies:1,complete:true,items:[
    {label:'Технические параметры',model:'ABC <x>',scope:'line',relation:'Линейка',source:{
      quote:'Диаметр 100 мм <script>',copy:true,place:'Поисковая выдержка',url:'https://example.com/model'}},
    {label:'Условия',model:'',scope:'plan',source:{quote:'Срок <img>',place:'Файл',url:'javascript:bad'}}],
    comparison:{checked:2,total:2,linked:1,direct:1,added:1,baseline:0,counts:{review:1},complete:true}};
  const market_contracts={total:10,contracts:1,checked:1,buyers:1,related:0,suppliers:[],regions:[],days:[],laws:[],phrases:[],
    fit:{checked:2,total:2,counts:{missing:2},complete:true},
    entries:[{kind:'product',reg:'123',quote:'Поставка',url:'https://zakupki.gov.ru/card',
      spec:{name:'ТЗ.docx',origin:'Извещение',url:'https://zakupki.gov.ru/file',facts:[
        {quote:'100 мм',profile_check:'review',profile_ref:1,profile_notes:['Сверьте размер <em>'],fit:{label:'Нет данных',status:'missing'}},
        {quote:'Условия',profile_check:'missing',profile_exclusion:'Другой регион',fit:{label:'Нет данных',status:'missing'}}]}}]};
  const html=intelligenceHTML({intelligence:{topic:'A',technical_profile,market_contracts,rivals:[],metrics:[],additional:[]}},'id');
  assert.match(html,/Технический профиль продукта/);
  assert.match(html,/Планы разработки/);
  assert.match(html,/Сверьте размер &lt;em&gt;/);
  assert.match(html,/Другой регион/);
  assert.match(html,/Число условий со ссылками на сведения о продукте до и после сверки \(0 → 1\)/);
  assert.match(html,/https:\/\/example.com\/model/);
  assert.doesNotMatch(html,/<script>|<img>|javascript:|<em>|<x>/);
});

test('reverse procurement links inputs, contracts and catalogue without assuming the seller',()=>{
 const technical_profile={items:[{scope:'project',relation:'Продукт',source:{quote:'Серия',file:'deck.pdf',part:3,place:'стр. 3'}}]};
 const reverse={before:{contracts:1,related:3,buyers:1},suppliers_before:1,new_suppliers:[],direct:[],
   catalogue:[{code:'XA-233',name:'Завод',source:'Модель <input>',reference:'https://example.com/product',url:'https://zakupki.gov.ru/card',reg:'1234'}],
   queries:[{anchor:1,phrase:'Датчик давления'}],checked:4,selected:4,unlinked:1};
 const market_contracts={reverse,total:10,contracts:2,related:3,buyers:2,suppliers:[],regions:[],days:[],laws:[],phrases:[],
   entries:[{kind:'product',reg:'1234',probe:{ref:1,phrase:'Датчик давления',markers:{1:['100мм']}},quote:'Прибор',url:'https://zakupki.gov.ru/card'}]};
 const report={name:'deck.pdf',page_images:[3],intelligence:{topic:'A',technical_profile,market_contracts,rivals:[],metrics:[],additional:[]}};
 const html=intelligenceHTML(report,'id');
 assert.match(html,/Обратный поиск по техническому профилю/);
 assert.match(html,/1 → 2/);
 assert.match(html,/XA-233/);
 assert.match(html,/Совпало написание · 100мм/);
 assert.match(html,/Датчик давления/);
 assert.match(html,/https:\/\/example.com\/product/);
 assert.match(html,/id\/slides\/3\/image/);
 assert.doesNotMatch(html,/<input>/);
 market_contracts.reverse={error:'Поиск недоступен'};
 assert.match(intelligenceHTML(report,'id'),/Поиск недоступен/);
});

test('makers separate supplementary 223 orders, seller, variants and catalogue proof',()=>{
  const eis_223={years:{2026:50},prior:2,combined:3,checked:1,selected:1,complete:true,buyers_before:1,buyers:2,related:0,
    entries:[{kind:'product',buyer_name:'Завод',reg:'123',url:'https://zakupki.gov.ru/contract',quote:'Прибор'}]};
  const eis_makers={total:1,complete:true,queries:2,failures:0,items:[{code:'AB-101',related:false,
    refs:[{url:'https://zakupki.gov.ru/file',card:'https://zakupki.gov.ru/contract',equivalent:true,quote:'Прибор AB-101'}],
    catalogues:[{name:'Имя',quote:'AB-101',url:'https://manufacturer.ru/page'}],
    makers:[{role:'Производитель',name:'Марка <input>',status:'conflict',sites:1,
      proof:[{url:'javascript:bad',name:'<script>',quote:'Прибор AB-101',role:'Завод'}]}]}]};
  const intelligence={topic:'Приборы',rivals:[],metrics:[],additional:[],eis_223,eis_makers};
  const page=intelligenceHTML({intelligence},'id');
  assert.match(page,/2 → 3/);
  assert.match(page,/Допускается эквивалент/);
  assert.match(page,/Названия различаются/);
  assert.match(page,/https:\/\/manufacturer.ru\/page/);
  assert.match(page,/Марка &lt;input&gt;/);
  assert.doesNotMatch(page,/javascript:|<script>|<input>/);
  intelligence.eis_makers={total:0,items:[]};
  assert.match(intelligenceHTML({intelligence},'id'),/нет подходящих обозначений/);
});

test('product comparison separates commercial classification, project and public positions',()=>{
  const project={scope:'line',relation:'Линейка',model:'P-1',source:{quote:'Параметр 100 мм',file:'deck.pdf',part:4,place:'стр. 4'}};
  const match={project,axis:'Функция <script>',other:{place:'Источник',quote:'D 120 мм',url:'https://example.com/'}};
  const p={offers:[{title:'Проверить',match,name:'Завод',verified:false}],prior:0,direct:[],complete:true,
    specs:[{code:'X-1',names:['Поставщик <input>'],common:0,limits:['Проверить исполнение'],rows:[{...match,field:'Диаметр',left:'100 мм',right:'120 мм'}]}],
    links:[{code:'X-1',contracts:1,buyers:1,suppliers:0,origins:[],examples:[{quote:'Открытая позиция',buyer:'Заказчик',reg:'103',url:'javascript:bad'}]}]};
  const intel={topic:'Приборы',rivals:[],metrics:[],additional:[],product_comparison:p};
  const render=()=>intelligenceHTML({intelligence:intel,name:'deck.pdf',page_images:[4]},'id');
  const html=render();
  assert.match(html,/Значения различаются/);
  assert.match(html,/Частичное сходство/);
  assert.match(html,/Открытая позиция/);
  assert.match(html,/id\/slides\/4\/image/);
  assert.doesNotMatch(html,/<script>|<input>|javascript:/);
  intel.product_comparison={error:'Сравнение недоступно'};
  assert.match(render(),/Сравнение недоступно/);
});

test('matrix keeps evidence, missing project data, escaped links and source variants separate',()=>{
  const example={value:'<b>42</b>',source:{quote:'Серия 42 мм',model:'A',scope:'line',url:'https://demo.ru/a'}};
  const blocked={value:'<script>',source:{quote:'<b>',url:'javascript:bad'}};
  const competitor_matrix={tables:[{kind:'measures',columns:[{title:'Проект'},{title:'<img>'},{title:'Второй'}],
    rows:[{title:'Диаметр',cells:[null,example,blocked]}]}],count:1,comparable:0,complete:false,
    project_gaps:['Диаметр'],gaps:[{title:'Масса',cell:example}],left_out:['Фирма']};
  const html=intelligenceHTML({intelligence:{topic:'A',metrics:[],additional:[],rivals:[],competitor_matrix}},'id');
  for(const s of ['Сравнительная матрица','Нет сведений','Серия 42 мм','Линейка','частично','https://demo.ru/a','Что уточнить','Масса','Фирма']) assert.ok(html.includes(s),s);
  assert.doesNotMatch(html,/<script>|<img>|javascript:|undefined/);
});

test('gap search shows before/after, marked cells and variant evidence safely',()=>{
  const example={value:'0,4',found:true,source:{quote:'Класс точности 0,4',page:'<svg>Данные серии',url:'https://demo.ru/a'}};
  const competitor_matrix={tables:[{kind:'measures',columns:[{title:'Проект'},{title:'A'}],
    rows:[{title:'Точность',cells:[{...example,found:false},example]}],
    alternatives:[{code:'<img>',title:'Параметр',value:'3',source:{quote:'Условие',url:'javascript:bad'}}]}],
    search:{before:{comparable:0},after:{comparable:1},promoted:1,date:'2026-12-18',pages:8,complete:true,added:1},
    count:1,comparable:1,complete:true,project_gaps:[],gaps:[],left_out:[]};
  const html=intelligenceHTML({intelligence:{topic:'A',metrics:[],additional:[],rivals:[],competitor_matrix}},'id');
  assert.match(html,/0 → 1/);
  assert.match(html,/другой закупки/);
  assert.equal(html.split('Найдено дополнительно').length,2);
  assert.doesNotMatch(html,/<svg>|<img>|javascript:|undefined/);
});

test('matrix conclusions show the cited sources before details and escape untrusted quotes',()=>{
  const refs=[
    {name:'Проект',source:{file:'deck.pdf',part:3,place:'Слайд 3',quote:'<b>Заявление</b>',ocr:true}},
    {name:'Альтернатива',source:{url:'https://example.org/case',place:'Сайт',quote:'Случай'}},
    {name:'Тест',source:{url:'javascript:alert(1)',quote:'<script>bad</script>'}}
  ];
  const m={tables:[],project_gaps:[],gaps:[],left_out:[],complete:true};
  const render=()=>intelligenceHTML({name:'deck.pdf',page_images:[3],intelligence:{
    topic:'A',rivals:[],metrics:[],additional:[],competitor_matrix:m}},'id');
  assert.doesNotMatch(render(),/Заключение по конкурентам/);
  m.conclusion={lead:{meaning:'Общее <img>',test:'Сравните затраты',items:[0]},
    items:[{title:'Цена',finding:'Тестовый вывод',label:'Различие',refs,review:true}],compared:1,complete:true};
  const html=render();
  assert.match(html,/Заключение по конкурентам[\s\S]+Общее &lt;img&gt;[\s\S]+Сравните затраты/);
  assert.match(html,/Тестовый вывод[\s\S]+example.org\/case[\s\S]+Источники и цитаты[\s\S]+Слайд 3/);
  assert.doesNotMatch(html,/javascript:|<script>|<b>Заявление/);
  m.conclusion={items:[],compared:0,complete:false};
  assert.match(render(),/Проверка завершена частично[\s\S]+Недостаточно проверенных данных/);
});

test('buyer panel distinguishes contract amounts from prices and gives safe access to evidence',()=>{
  const data={topic:'A',rivals:[],metrics:[],additional:[]};
  const render=()=>intelligenceHTML({intelligence:data},'id');
  assert.doesNotMatch(render(),/Проверка со стороны покупателя/);
  const x={kind:'order',title:'Пример',text:'Сумма договора',refs:[
    {url:'https://example.org/case',place:'Сайт',quote:'<b>Условия</b>'},
    {url:'javascript:bad',place:'Недоступно',quote:'<script>bad</script>'}]};
  data.buyer_review={requests:3,responses:2,pages:3,date:'2026-12-18',complete:true,
    sections:[{title:'Экономика покупателя',summary:'Данных мало',items:[x,x],check:'Сверить состав'}]};
  const html=render();
  assert.match(html,/Проверка частичная/);
  assert.match(html,/Договор целиком[\s\S]+&lt;b&gt;Условия[\s\S]+example.org\/case/);
  assert.match(html,/Ещё материалов · 1[\s\S]+Сверить состав/);
  assert.doesNotMatch(html,/javascript:|<script>/);
});

test('startup checks remain visible without market data, link slides and escape claims',()=>{
  const item={status:'conflict',claim:'<b>quote</b>',reason:'проверка',question:'что уточнить',
    refs:[{file:'slide.pdf',part:3,place:'Страница 3',quote:'<svg>',ocr:true},
          {url:'javascript:bad',place:'источник',quote:'<script>'}]};
  const claim_check={note:'Выборочно',labels:{conflict:'Противоречие',partial:'Частично'},items:[item],pages:1};
  const html=intelligenceHTML({name:'slide.pdf',page_images:[3],claim_check},'id');
  assert.match(html,/Сверка заявлений/);
  assert.match(html,/Противоречие · 1/);
  assert.doesNotMatch(html,/Частично · 0/);
  assert.ok(html.includes('slides/3/image'));
  assert.match(html,/Текст со скана/);
  assert.doesNotMatch(html,/<svg>|<script>|<b>quote|javascript:|undefined/);
  assert.equal(intelligenceHTML({}),'');
});
