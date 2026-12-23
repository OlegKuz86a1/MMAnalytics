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
