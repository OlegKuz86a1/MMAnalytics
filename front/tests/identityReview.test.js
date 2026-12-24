import test from 'node:test';
import assert from 'node:assert/strict';
import {companySummary} from '../src/render/reportEvidence.js';
import {citations} from '../src/render/investment.js';

const company={company:'ООО «Модуль»',inn:'1111111111',url:'https://example.org/org'};
const row={company:'АО «Контур»',inn:'2222222222',ogrn:'1000000000000',
  members:[company],slides:[3],reasons:['Совпадает учредитель.','Проверьте год.'],
  sources:[{file:'sample',part:3},{url:company.url}]};
const review={checked:'2025-02-05',group:true,editable:true,selection:'',candidates:[row]};
const report={identity_review:review,name:'sample',page_images:[3],
  recipient:{text:'Не указан.',state:'unknown'}};

test('Shows independently linked members and slide, keeps investment recipient separate',()=>{
  const text=companySummary(report,x=>citations(x,report,'sample'));
  assert.match(text,/Учредитель компаний/);
  assert.match(text,/05.02.2025/);
  assert.match(text,/Слайд 3/);
  assert.match(text,/Проверьте год/);
  assert.match(text,/Указать получателем/);
  assert.match(text,/https:\/\/example.org\/org/);
  assert.match(text,/Не указан/);
  assert.doesNotMatch(text,/undefined|NaN|Связь проекта с юрлицом не подтверждена/);
});

test('Disallows changing explicit records and escapes untrusted links and names',()=>{
  const malicious={...row,members:[{...company,url:'javascript:alert(123)',company:'<script>'}]};
  const text=companySummary({...report,identity_review:{...review,editable:false,candidates:[malicious]}},()=> '');
  assert.doesNotMatch(text,/data-recipient|<script>|javascript:/);
  assert.match(text,/&lt;script&gt;/);
});

test('Registry status is quoted without assuming liquidation',()=>{
  const text=companySummary({company_check:{company:company.company,profile:{inn:company.inn}},
    identity_review:{bound:company.inn,active:false,status:'Открыто конкурсное производство',status_date:'2025-01-03',checked:'2025-02-05'}},()=> '');
  assert.match(text,/Открыто конкурсное производство · запись от 03.01.2025/);
  assert.doesNotMatch(text,/не действует|ликвидировано/);
  assert.doesNotMatch(text,/Указать получателем/);
});

test('Group figures stay separate from the recipient, dates, empty revenue and sources survive',()=>{
  const past={year:2023,revenue:'12 ₽',profit:'0 ₽',change:'—',
    sources:[{url:'https://bo.nalog.gov.ru/download/bfo/pdf/45',place:'2023'}]};
  const item={company:'ООО «Демо»',inn:'1111111111',basis:'Доля 1 %',connected:true,
    sources:[{url:'https://example.org/org'}],years:[{...past,year:2024,profit:'−15 ₽',revenue:'Нет данных',sources:[]},past]};
  const group_finance={year:2024,checked:'2025-02-05',insights:[{text:'Отдельная отчётность.'}],
    companies:[item,{...item,company:'<script>',connected:false,years:[],note:'Первый год.'}],
    changes:[{text:'Смена учредителя.',sources:[{url:'javascript:alert(1)'}]}]};
  const html=companySummary({...report,group_finance},x=>citations(x,report,'sample'));
  for(const s of ['Финансы и структура группы','−15 ₽','Нет данных','Доля 1 %','ФНС 2023','Смена учредителя.',
    'Предыдущие годы','Получатель инвестиций','Первый год.','&lt;script&gt;'])assert.ok(html.includes(s),s);
  assert.doesNotMatch(html,/javascript:|<script>|в расчёт не вошли|undefined|NaN/);
  const bound=companySummary({company_check:{company:company.company,profile:{inn:company.inn}},
    group_finance},()=> '');
  assert.match(bound,/Финансы и структура группы/);
  assert.doesNotMatch(bound,/Указать получателем/);
});

test('Foreign entity has two distinct sources and no Russian INN or selection action',()=>{
  const foreign={company:'Example SE',text:'Название совпало с данными сайта.',
    sources:[{file:'sample',part:3},{url:'https://example.org/legal'}]};
  const data={...report,identity_review:{foreign}};
  const text=companySummary(data,x=>citations(x,data,'sample'));
  assert.match(text,/Example SE/);
  assert.match(text,/https:\/\/example.org\/legal/);
  assert.match(text,/Слайд 3/);
  assert.doesNotMatch(text,/data-recipient|ИНН \d|Запросите условия|undefined/);
  foreign.company='<script>x</script>';
  assert.doesNotMatch(companySummary(data,()=>''),/<script>/);
});

test('Registry caveats are cited but cannot be chosen as an active recipient',()=>{
  const notes=[{company:'ООО «Демо»',text:'Статус требует проверки.',sources:row.sources}];
  const data={...report,identity_review:{notes}};
  const text=companySummary(data,x=>citations(x,data,'sample'));
  assert.match(text,/Статус требует проверки/);
  assert.match(text,/Слайд 3/);
  assert.match(text,/https:\/\/example.org\/org/);
  assert.doesNotMatch(text,/data-recipient|undefined/);
});
