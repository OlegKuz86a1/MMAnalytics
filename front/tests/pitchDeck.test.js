import assert from 'node:assert/strict';
import test from 'node:test';
import { deleteAnalysis, getAnalysis, slideImageUrl, uploadDeck } from '../src/api/pitchDeck.js';
import { renderAnalysisHTML, renderEntitiesHTML, renderFactsHTML, renderFlagsHTML, renderSlideLinks } from '../src/render/pitchDeck.js';

test('uploadDeck posts multipart form to the analyses route', async () => {
  let url = '';
  let options = null;
  const file = new File(['%PDF-'], 'deck.pdf', { type: 'application/pdf' });
  const res = await uploadDeck(file, {
    fetchImpl: async (u, o) => {
      url = u;
      options = o;
      return { ok: true, json: async () => ({ id: 'a1', status: 'queued' }) };
    },
  });
  assert.match(url, /\/api\/v1\/pitchdeck\/analyses$/);
  assert.equal(options.method, 'POST');
  assert.ok(options.body instanceof FormData);
  assert.equal(res.id, 'a1');
});

test('API errors surface the server message and code', async () => {
  await assert.rejects(
    () => getAnalysis('x', {
      fetchImpl: async () => ({
        ok: false,
        status: 503,
        json: async () => ({ detail: { code: 'model_missing', message: 'Модель не установлена' } }),
      }),
    }),
    error => error.message === 'Модель не установлена' && error.code === 'model_missing',
  );
});

test('deleteAnalysis throws on failure and ids are encoded', async () => {
  let url = '';
  await deleteAnalysis('a/b', {
    fetchImpl: async u => {
      url = u;
      return { ok: true };
    },
  });
  assert.match(url, /a%2Fb$/);
  assert.match(slideImageUrl('a b', 3), /a%20b\/slides\/3\/image$/);
});

test('deck text is escaped in facts, flags and entities', () => {
  const evil = '<img src=x onerror=alert(1)>';
  const facts = renderFactsHTML([{ slide: 1, metric: 'revenue', value_raw: evil, unit_raw: '', period_raw: evil, status: 'fact', entity: evil }]);
  const flags = renderFlagsHTML([{ title: evil, detail: evil, severity: 'high', slides: [1] }]);
  const entities = renderEntitiesHTML([{ kind: 'organization', text: evil, slides: [1] }]);
  for (const html of [facts, flags, entities]) {
    assert.ok(!html.includes('<img'));
    assert.ok(html.includes('&lt;img'));
  }
});

test('facts show status, source slide and review state', () => {
  const html = renderFactsHTML([
    { slide: 11, metric: 'revenue', value_raw: '1 030', unit_raw: 'млн руб.', period_raw: '2021', status: 'forecast', needs_review: false },
    { slide: 2, metric: 'market_tam', value_raw: '40', unit_raw: 'млрд', period_raw: '', status: 'unknown', needs_review: true },
  ]);
  assert.ok(html.indexOf('TAM') < html.indexOf('Выручка'), 'sorted by slide');
  assert.match(html, /Прогноз/);
  assert.match(html, /Сверить/);
  assert.match(html, /не указан/);
  assert.match(html, /data-slide="11"/);
});

test('empty results explain themselves instead of implying safety', () => {
  assert.match(renderFlagsHTML([]), /не значит, что рисков нет/);
  assert.match(renderFactsHTML([]), /вручную/);
  assert.equal(renderSlideLinks([]), '');
});

test('names and public numbers are readable with individual slide links', () => {
  const html = renderEntitiesHTML([
    {kind:'person', text:'Иван Петров', slides:[3,19]},
    {kind:'ogrn', text:'1195958036482', slides:[23], checksum_valid:true,
      reference:{company:'ООО «Роботех»', inn:'5905062274', url:'https://robotech.digital/contacts/', source:'Сайт компании', checked_on:'2026-12-17'}},
    {kind:'ogrn', text:'1125476062029', slides:[23], checksum_valid:true},
  ]);
  assert.match(html, /Иван Петров/);
  assert.match(html, /1195958036482/);
  assert.match(html, /ИНН 5905062274/);
  assert.match(html, /href="https:\/\/robotech.digital\/contacts\/"/);
  assert.match(html, /Принадлежность компании не проверена/);
  assert.deepEqual([...html.matchAll(/data-slide="(\d+)"/g)].map(m=>m[1]), ['23','23','3','19']);
});

test('flags use light text at every severity', () => {
  for (const severity of ['low','medium','high']) {
    assert.match(renderFlagsHTML([{title:'Проверить',severity}]), /pd-flag text-white/);
  }
});

test('investment overview separates evidence from raw values and escapes the deck', () => {
  const html = renderAnalysisHTML({filename:'<bad>',result:{
    report_version:2,slides:[{number:8,ocr_used:true}],slide_count:1,model:'qwen4',
    insights:[{section:'product',slide:8,text:'<unsafe>',evidence:'<raw>',ocr:true}],
    red_flags:[],limitations:[],highlights:['a'],entities:[],
    facts:[{id:'a',metric:'commission',value_raw:'18',unit_raw:'%',slide:8,needs_review:true},
      {id:'b',metric:'revenue',value_raw:'9999',unit_raw:'₽',slide:8,needs_review:true}],
  }});
  assert.ok(html.includes('18 %') && html.includes('Сверить со сканом'));
  assert.ok(html.includes('data-slide="8"') && html.includes('Показать'.toLowerCase()));
  assert.ok(!html.includes('<bad>') && !html.includes('<unsafe>') && !html.includes('<raw>'));
  assert.ok(html.indexOf('9999')>html.indexOf('<details class="pd-raw">'));
});

test('verification sends the approved topic only and keeps sources separate', async()=>{
  const {verifyDeck}=await import('../src/api/pitchDeck.js');
  const profile={inn:'7707083893',domain:'example.org',ru:'платежи',en:'payments'};
  await verifyDeck('deck', {...profile, slides:['secret']}, {fetchImpl:async(url, init)=>{
    assert.match(url,/analyses\/deck\/verify$/);
    assert.deepEqual(JSON.parse(init.body),profile);
    return {ok:true,json:async()=>({})};
  }});
  const html=renderAnalysisHTML({filename:'file',verification_enabled:true,
    result:{report_version:2,slides:[],insights:[],entities:[],facts:[],limitations:[],red_flags:[]},
    verification:{profile,company:'<unsafe>',years:[],slides:[3],alerts:[],attempts:[],from_cache:true,
    rows:[{title:'План',deck:'<invalid>',external:'Данные',slides:[9],links:[]}],
    reviewed:[{title:'Аналог',slides:[1],links:[{label:'X',url:'javascript:alert(1)'}]}],
    market:[],competitor:[]}});
  assert.match(html,/Сохранённый поиск/);
  assert.match(html,/Ручная проверка/);
  assert.match(html,/data-slide="9"/);
  assert.ok(!/<unsafe>|<invalid>|javascript:|Внешняя проверка бизнеса не выполнена/.test(html));
});

test('automatic verification runs on the server and distinguishes blocked search from saved results', async () => {
  const {autoVerify} = await import('../src/api/pitchDeck.js');
  await autoVerify('deck',{fetchImpl:async(url, init)=>{
    assert.match(url,/analyses\/deck\/auto$/);
    assert.deepEqual(init,{method:'POST'});
    return {ok:true,json:async()=>({verification_state:'pending'})};
  }});
  const record={filename:'sample',auto_enabled:true,verification_enabled:true,
    result:{report_version:2,slides:[],insights:[],entities:[],facts:[],limitations:[],red_flags:[]}};
  const busy=renderAnalysisHTML({...record,verification_state:'checking'});
  assert.match(busy,/Сервер проверяет компанию/);
  assert.doesNotMatch(busy,/id="pd-auto"/);
  const html=renderAnalysisHTML({...record,verification_state:'partial',verification:{
    profile:{inn:'7707083893',domain:'example.org',ru:'датчики',en:'sensors'},
    company:'Спектр',years:[],slides:[1],alerts:[],attempts:[],from_cache:true,
    failures:{Exa:403,Tavily:403},rows:[],reviewed:[],market:[],competitor:[]}});
  assert.match(html,/Сохранённый поиск/);
  assert.match(html,/Exa HTTP 403/);
  assert.match(html,/Tavily HTTP 403/);
  assert.match(html,/id="pd-auto"/);
});

test('earlier citations have separate dates and do not inflate live counts',()=>{
  const html=renderAnalysisHTML({filename:'file',
    result:{report_version:2,slides:[],insights:[],entities:[],facts:[],limitations:[],red_flags:[]},
    verification:{profile:{inn:'7707083893',ru:'датчики'},company:'Спектр',years:[],slides:[3],alerts:[],attempts:[],
    rows:[],reviewed:[],market:[],competitor:[],previous_sources:{competitor:[
      {label:'example.org',url:'https://example.org/cat',saved_date:'2026-12-10',pages:[],selected:true,quote:'датчики'}]}}});
  assert.match(html,/Возможные конкуренты · 0/);
  assert.match(html,/из прежних проверок · 1/);
  assert.match(html,/Проверено ранее, 10.12.2026/);
});

test('live offers link to the vendor, distinguish sellers and cite only exact slide mentions',()=>{
  const result={report_version:2,slides:[],insights:[],entities:[],facts:[],limitations:[],red_flags:[]};
  const item={url:'https://demo.example:443/products',label:'Prism',host:'demo.example',
    quote:'Мы производим датчики <x>.',title:'Продукция',language:'ru',role:'manufacturer',pages:[7],mention:true};
  const verification={profile:{inn:'7707083893',ru:'датчики'},company:'Спектр',years:[],slides:[],alerts:[],attempts:[],
    rows:[],reviewed:[],market:[],rival_stats:{pages:7,unread:2,candidates:3,method:'model'},
    competitor:[item,{...item,role:'catalog',label:'Shop',mention:false,pages:[],quote:'Каталог датчиков'}]};
  const html=renderAnalysisHTML({filename:'file',verification,result});
  assert.match(html,/id="pd-rivals"/);
  assert.match(html,/Каталоги · уточнить роль поставщика · 1/);
  assert.match(html,/Источники на русском · 1/);
  assert.match(html,/Из 7 страниц удалось прочитать 5/);
  assert.match(html,/data-slide="7"/);
  assert.match(html,/href="https:\/\/demo.example:443\/products"/);
  assert.match(html,/&lt;x&gt;/);
  assert.doesNotMatch(html,/Возможные конкуренты · 2/);
});

test('ranked comparisons retain both sources, missing evidence and verified slide links',()=>{
  const result={report_version:2,slides:[],insights:[],entities:[],facts:[],limitations:[],red_flags:[]};
  const subject={quote:'Модель А <script>',url:'https://a.example/catalog',value:'Точное измерение'};
  const candidate={quote:'Модель Б & тест',url:'https://b.example/catalog'};
  const match={state:'match',subject,candidate};
  const axes={product:match,buyers:match,business:match,region:match};
  const item={url:'https://b.example/',label:'Beta',host:'b.example',role:'manufacturer',
    quote:'Мы производим датчики.',title:'Продукция',pages:[7],mention:true};
  const verification={profile:{inn:'7707083893',ru:'датчики',domain:'a.example'},company:'Спектр',
    years:[],slides:[],alerts:[],attempts:[],rows:[],reviewed:[],market:[],
    rival_stats:{pages:7,unread:2,candidates:3,method:'model',comparison:{pages:5,reviewed:2,audited:2}},
    competitor:[{...item,label:'Gamma',fit:{kind:'possible',axes:{...axes,region:{state:'unknown',reason:'review'}},reviewed:true,audited:true}},
      {...item,fit:{kind:'direct',axes,reviewed:true,audited:true}}]};
  const html=renderAnalysisHTML({filename:'file',verification,result});
  assert.match(html,/Все четыре признака совпали у 1 из 2/);
  assert.match(html,/Вероятные прямые конкуренты · 1/);
  assert.match(html,/Кандидаты на прямую конкуренцию · 1/);
  assert.ok(html.indexOf('>Beta ↗')<html.indexOf('>Gamma ↗'));
  assert.match(html,/href="https:\/\/a.example\/catalog"/);
  assert.match(html,/href="https:\/\/b.example\/catalog"/);
  assert.match(html,/Модель А &lt;script&gt;/);
  assert.match(html,/Модель Б &amp; тест/);
  assert.match(html,/География продаж/);
  assert.match(html,/Совпадение не подтверждено/);
  assert.match(html,/При повторной проверке цитаты не подтвердили совпадение/);
  assert.match(html,/data-slide="7"/);
  assert.equal((html.match(/<details class="pd-fit-row">/g)||[]).length,8);
});

test('the cited description comes first, no raw organization guesses or topic index',()=>{
  const html=renderAnalysisHTML({filename:'file',result:{
    report_version:2,slides:[{number:2}],slide_count:2,model:'local',
    insights:[
      {section:'buyers',slide:3,text:'Лаборатории',evidence:'для лабораторий'},
      {section:'product',slide:2,text:'Сканеры',evidence:'В линейке сканеры'},
      {section:'description',slide:2,text:'Проект <a> измеряет толщину.',evidence:'измеряет толщину'},
    ],entities:[{kind:'organization',text:'ВЫВОД',slides:[2]}],
    limitations:['Проверьте таблицу'],topics:{'Продукт и технология':[2]},red_flags:[],facts:[],
  }});
  assert.ok(html.includes('Описание проекта'));
  assert.ok(html.indexOf('Описание проекта')<html.indexOf('Сканеры'));
  assert.ok(html.indexOf('Сканеры')<html.indexOf('Лаборатории'));
  assert.match(html,/Проект &lt;a&gt; измеряет толщину/);
  assert.match(html,/data-slide="2"/);
  assert.doesNotMatch(html,/Слайды по темам|ВЫВОД|Организации|Ограничения/);
  assert.ok(html.indexOf('Проверьте таблицу')>html.indexOf('Исходные данные и проверка'));
});
