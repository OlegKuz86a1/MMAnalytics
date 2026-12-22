import {attachControl} from './projectLinks.js';
import {projectBase,projectRequest} from '../api/documents.js';
import {connectResearch,researchRequest,researchTab} from './research.js';

import {publicPanel,connectPublicPanel} from './independent.js';

const tools=[
  ['patents','Патентный поиск','Похожие разработки, заявители и признаки из формулы изобретения.'],
  ['radar','Радар слабых сигналов','Новые публикации, заявки и закупки по сравнению с прошлым исследованием.']
];
const esc=v=>String(v??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
function link(url,label){
  return /^https?:\/\//i.test(url)?`<a href="${esc(url)}" target="_blank" rel="noopener noreferrer">${esc(label)} ↗</a>`:'';
}
const printButton='<button type="button" class="btn" data-print>Сохранить в PDF</button>';
const actions=`<div class="spread printbar"><a href="#tools">← Инструменты</a>${printButton}</div>`;
const labels={market:'Оценки рынка',competitors:'Кандидаты',technology:'Технологии', patents:'Патенты', demand:'Спрос'};
const signals={
  technology:'Есть ли протокол испытаний или внедрение у заказчика?',
  patents:'Какие признаки совпадают в полных текстах независимых пунктов?',
  demand:'Заключён ли контракт? Есть ли повторные закупки того же продукта?'
};
const versionLink=(id,label)=>/^[a-f0-9]{32}$/.test(id)?`<a href="#tools/market/${id}">${label}</a>`:'';

export function toolsHome(){
  return `<h1>Инструменты</h1>
    <p>Каждый инструмент работает без проекта. Укажите продукт или технологию для поиска.</p>
    <div class="sa-catalogue">${tools.map(([key,title,desc])=>`<a href="#tools/${key}" class="sa-tool">
      <h2>${title}</h2><p>${desc}</p><span aria-hidden="true">›</span></a>`).join('')}</div>`;
}

export function card(row){
  const patent=!!row.number, radar=Object.hasOwn(row,'baseline');
  const title=[row.number,row.title].filter(Boolean).join(' ');
  const origin=[row.company,row.topic].filter(Boolean).join(', ');
  return `<article class="sa-row">
    <small>${esc(origin)}. ${esc(row.date?'Дата публикации '+row.date:'Дата публикации неизвестна')}</small>
    <h3>${link(row.url,title)||esc(title)}</h3>
    ${patent?`
      ${row.registry_url?link(row.registry_url,'Карточка Роспатента'):''}
      ${row.applicants.length?`<p>В публикации ${row.applicants.length===1?'указан заявитель':'указаны заявители'} ${esc(row.applicants.join(', '))}.</p>`:''}
      <small>${esc([row.family,...row.classes].filter(Boolean).join(', '))}</small>
      ${row.claims.length?`<details><summary>Фрагменты формулы (${row.claims.length})</summary>
        ${row.claims.map(c=>`<p><b>Пункт ${esc(c.number)}.</b> ${esc(c.excerpt)}</p>`).join('')}</details>`:
        '<p>Текст формулы не сверяли. Откройте первоисточник.</p>'}
    `:`
      <small>${esc([row.label||labels[row.category],row.level,row.host].filter(Boolean).join(', '))}</small>
      <p>${esc(row.quote)}</p>
      ${radar?`<p><b>Что проверить.</b> ${esc(signals[row.category])}</p>
      <small>${row.baseline?(row.added?'Новый источник в подборке':'Источник уже встречался'):'Нет предыдущей подборки для сравнения'}</small>`:''}
    `}
    <div class="sa-links">${versionLink(row.version,'Исследование от '+esc(row.cutoff))}
      ${row.baseline?versionLink(row.baseline,'Предыдущая версия'):''}
      <div class="printbar" data-attach></div></div>
  </article>`;
}

const normalize=s=>String(s).toLowerCase().replaceAll('ё','е');
export function filterArchive(rows,query,mode=''){
  const tokens=normalize(query).trim().split(/\s+/);
  return rows.filter(r=>{
    if(mode==='ru'&&!r.number?.startsWith('RU'))return false;
    if(mode==='world'&&(!r.number||r.number.startsWith('RU')))return false;
    if(mode==='abstract'&&r.level!=='Аннотация')return false;
    if(Object.hasOwn(filterLabels,mode)&&r.label!==filterLabels[mode])return false;
    if(mode==='claims'?!r.claims?.length:mode==='added'?!r.added:mode&&Object.hasOwn(labels,mode)&&r.category!==mode)return false;
    const text=normalize([r.number,r.topic,r.en,r.company,r.title,r.quote,r.family,r.host,r.label,r.level,...(r.applicants||[]),
      ...(r.classes||[]),...(r.claims||[]).map(c=>c.excerpt)].filter(Boolean).join(' '));
    return tokens.every(token=>text.includes(token));
  });
}

const notes={
  market:'Авторы обзоров могут по-разному определять рынок. Перед сравнением проверьте продукт, период, валюту и географию.',
  competitors:'Подборка показывает возможные аналоги. Для прямой конкуренции нужны общий покупатель, задача и территория поставок.',
  technology:'Результат испытания относится к конкретному образцу. Сверьте методику, условия и длительность до оценки готовности продукта.',
  patents:'Публикации России и других стран. Для оценки прав проверьте действующую редакцию формулы в реестре каждой страны.',
  radar:'Новый источник в подборке указывает на изменение состава материалов. Для вывода о спросе проверьте оплату и повторные заказы.'
};
const filters={
  market:[['market','Оценки рынка'],['demand','Спрос'],['metric','Показатели для сверки'],['forecast','Прогнозы']],
  competitors:[['analog','Возможные аналоги'],['supplier','Поставщики'],['maker','Заявляют о производстве']],
  technology:[['test','Упоминания испытаний'],['abstract','Научные аннотации']],
  patents:[['ru','Россия'],['world','Зарубежные публикации'],['claims','С фрагментами формулы']],
  radar:[['technology','Технологии'],['patents','Патенты'],['demand','Закупки'],['added','Новые в подборке']]
};
const filterLabels={metric:'Показатель для сверки',forecast:'Прогноз',analog:'Возможный аналог',
  supplier:'Возможный поставщик',maker:'Заявляет о производстве',test:'Упоминание испытаний'};

export function journalHTML(rows=[]){
  if(!rows.length)return '';
  const labels={ok:'Получено',partial:'Частичный ответ',empty:'Нет результатов',
    enough_recent_hosts:'Повтор не потребовался',budget_exhausted:'Исчерпан лимит',
    timeout:'Истекло время ожидания',rate_limited:'Лимит сервиса',blocked:'Запрос отклонён'};
  return `<details class="sa-journal"><summary>Журнал открытых запросов</summary>
    <ol>${rows.map(r=>`<li><b>${esc(r.provider)}</b> ${esc(r.text)}
      <small>${esc(labels[r.status]||'Нет ответа')} ${r.received?'('+esc(r.received)+')':''}</small></li>`).join('')}</ol>
    </details>`;
}

export function archiveHTML(tool,data,options,version){
  const title=tools.find(([k])=>k===tool)[1];
  const history=data.history||[];
  const item=history.find(v=>v.version===version);
  return `${actions}<h1>${title}</h1>
    <p>${notes[tool]}</p>
    ${publicPanel(tool,options)}
    <div class="sa-archive-head"><h2>${item?esc(item.topic):'Архив фонда'}</h2>
      ${tool==='market'?'<a class="printbar" href="#tools/market/overview">Все исследования и заключения</a>':''}</div>
    <p class="muted">${item?'Дата исследования '+esc(item.cutoff):'Только архив фонда. Доступно версий '+history.length+'.'}
      ${item?.failed?'Неполная выдача. Запросов с ограничениями '+item.failed+' из '+item.attempts+'.':''}
      ${item?versionLink(item.version,'Открыть исследование и журнал источников'):''}
      ${data.skipped?'Не удалось прочитать часть версий ('+data.skipped+').':''}</p>
    ${journalHTML(data.journal)}
    <div class="sa-filter sa-archive-filter printbar">
      <select aria-label="Версия исследования" data-version><option value="">Весь архив</option>
        ${history.map(v=>`<option value="${esc(v.version)}" ${v.version===version?'selected':''}>${esc([v.company,v.topic,v.cutoff,v.version.slice(0,6)].filter(Boolean).join(', '))}</option>`).join('')}
      </select>
      <input type="search" aria-label="Поиск по архиву" maxlength="160" placeholder="${tool==='patents'?'Номер, заявитель, класс или ключевые слова':'Поиск по архиву'}">
      <select aria-label="Фильтр источников" data-mode><option value="">Все материалы</option>
       ${filters[tool].map(([k,label])=>`<option value="${k}">${label}</option>`).join('')}</select>
    </div>
    <p data-result-status role="status"></p><div data-results></div>`;
}

export function findings(tool,matches) {
  const count=fn=>matches.filter(fn).length;
  const summary={
    market:()=>`Показателей для сверки ${count(r=>r.label===filterLabels.metric)}. Прогнозов ${count(r=>r.label===filterLabels.forecast)}.`,
    technology:()=>`Источников с упоминанием испытаний ${count(r=>r.label===filterLabels.test)}. Научных аннотаций ${count(r=>r.level==='Аннотация')}.`,
    competitors:()=>`Разных сайтов ${new Set(matches.map(r=>r.host).filter(Boolean)).size}. Из них о собственном производстве заявляют ${new Set(matches.filter(r=>r.label===filterLabels.maker).map(r=>r.host)).size}.`,
    patents:()=>`С фрагментами формулы ${count(r=>r.claims?.length)}.`,
    radar:()=>`Новых источников ${count(r=>r.added)}. Без предыдущей версии ${count(r=>!r.baseline)}.`
  };
  return matches.length?`Найдено материалов ${matches.length}. ${summary[tool]()}`:'Совпадений нет. Измените фильтры или начните новый поиск по открытым источникам.';
}

async function archive(main,tool,key){
  const version=/^v-[a-f0-9]{32}$/.test(key)?key.slice(2):'';
  const [data,options]=await Promise.all([
    researchRequest('/archive/'+tool+(version?'?version='+version:'')),
    researchRequest('/independent/options').catch(()=>null)
  ]);
  if(!main.isConnected)return;
  main.innerHTML=archiveHTML(tool,data,options,version);
  const input=main.querySelector('input[type=search]'), filter=main.querySelector('[data-mode]');
  const results=main.querySelector('[data-results]'), print=main.querySelector('[data-print]');
  const chosen=main.querySelector('[data-version]');
  chosen.onchange=()=>{location.hash='tools/'+tool+(chosen.value?'/v-'+chosen.value:'')};
  function draw(){
    const matches=filterArchive(data.rows,input.value,filter.value);
    main.querySelector('[data-result-status]').textContent=matches.length||options?.enabled?findings(tool,matches):
      'Совпадений нет. Измените фильтры или вернитесь к полному архиву.';
    results.innerHTML=matches.map(card).join('');
    results.querySelectorAll('[data-attach]').forEach((el,i)=>{
      const row=matches[i];
      attachControl(el,row.version,[row.company,row.topic].filter(Boolean).join(', '));
    });
    print.disabled=!matches.length;
  }
  input.value=version?'':key||'';
  input.oninput=filter.onchange=draw;
  draw();
  connectPublicPanel(main,tool,options,researchRequest);
}

function cite(answer){
  const source=answer.public||answer.url?'Нужно проверить · '+(link(answer.url,answer.place||'Открытый источник')||'Ссылка отсутствует'):
    esc([answer.file,answer.place].filter(Boolean).join(' · '));
  return `<p>${answer.literal?'Цитата. ':''}${esc(answer.text)}<small>${source}</small></p>`;
}

export function handout(report,indexes){
  return report.sections.map((s,i)=>indexes.has(i)?`<section class="sa-row">
    <h2>${esc(s.title)}</h2>${s.note?`<p>${esc(s.note)}</p>`:''}
    ${s.fields.map(f=>`<div class="sa-field"><h3>${esc(f.question)}</h3>
      ${f.note?`<p><b>Уточнение аналитика</b><br>${esc(f.note)}</p>`:''}
      ${f.answers.map(cite).join('')||'<p class="muted">Недостаточно информации.</p>'}
      ${(f.review||[]).map(item=>cite({...item,text:'Нужно проверить подписи к числам в оригинале.'})).join('')}</div>`).join('')}
  </section>`:'' ).join('');
}

const formats={
  pdf:['Выдержки из резюме · PDF','Сохранить в PDF'],
  presentation:['Презентация · PowerPoint','Скачать презентацию'],
  bulletin:['Бюллетень · Word','Скачать черновик бюллетеня'],
  minutes:['Протокол встречи · Word','Скачать черновик протокола']
};

export function materialRequest(kind,version,sections,fields){
  if(kind!=='minutes')return {kind,version,sections:[...sections]};
  const {date,participants,decisions,tasks}=fields;
  return {kind,version,minutes:{date:date||null,participants,decisions,tasks}};
}

async function download(key,body){
  const res=await fetch(`${projectBase}/${encodeURIComponent(key)}/materials`,{
    method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)
  });
  if(!res.ok){
    const detail=(await res.json().catch(()=>null))?.detail;
    return typeof detail==='string'?detail:'Не удалось собрать документ. Проверьте разделы и поля.';
  }
  const link=document.createElement('a');
  const url=URL.createObjectURL(await res.blob());
  link.href=url;
  link.download=`MMA-${body.kind}-v${body.version}.${body.kind==='presentation'?'pptx':'docx'}`;
  document.body.append(link);
  link.click();
  link.remove();
  setTimeout(()=>URL.revokeObjectURL(url),60000);
}

async function materials(main,key){
  if(!key){
    const projects=(await projectRequest()).filter(p=>p.status==='done');
    main.innerHTML=`<div class="printbar"><a href="#tools">← Инструменты</a></div>
      <h1>Подготовка материалов</h1><p>Выберите проект с готовым резюме. Затем укажите вид документа для встречи.</p>
      <div class="sa-list">${projects.map(p=>`<a href="#tools/materials/${encodeURIComponent(p.id)}">${esc([p.company,p.filename].filter(Boolean).join(', '))} <span>(${esc(p.id.slice(0,6))})</span></a>`).join('')||'<a href="#new">Добавить первый проект</a>'}</div>
      <p>Отдельные исследования можно выгрузить в <a href="#tools/market">анализе рынка</a>.</p>`;
    return;
  }
  const session=await projectRequest(key);
  const r=session.report, path='#project/'+encodeURIComponent(key)+'/report';
  const back='<div class="printbar"><a href="#tools/materials">← Выбор проекта</a></div>';
  if(!r||session.stale||session.state||session.error){
    main.innerHTML=back+`<p>${esc(session.state||session.error||(r?'Обновите резюме после изменения материалов.':'Сначала подготовьте резюме проекта.'))}
      <a href="${path}">Открыть отчёт</a></p>`;
    return;
  }
  main.innerHTML=back+`<h1>Материалы для встречи</h1>
    <p>${esc(r.name)} · Версия ${esc(r.version)} от ${esc(new Date(r.date).toLocaleDateString('ru-RU'))}</p>
    <div class="sa-links printbar"><a href="${path}">Открыть резюме</a>
      <a href="${projectBase}/${encodeURIComponent(key)}/docx?version=${encodeURIComponent(r.version)}">Скачать полное резюме в Word</a></div>
    <form class="sa-export printbar">
      <div class="sa-filter"><label>Материал <select aria-label="Материал">
        ${Object.entries(formats).map(([v,[label]])=>`<option value="${v}">${label}</option>`).join('')}
      </select></label><button class="btn" type="submit"></button></div>
      <p role="status"></p>
      <details class="sa-fields" open><summary>Разделы резюме</summary>
        <div>${r.sections.map((s,i)=>`<label><input type="checkbox" value="${i}" ${i===0?'checked':''}>${esc(s.title)}</label>`).join('')}</div>
      </details>
      <fieldset class="sa-minutes" hidden disabled>
        <legend>Данные встречи</legend>
        <p>Поля заполняете только вы. Пустые строки можно заполнить в Word. Приложение не сохраняет записи встречи.</p>
        <label>Дата встречи <input type="date" name="date"></label>
        ${[['participants','Участники'],['decisions','Решения'],['tasks','Поручения, ответственные и сроки']].map(([key,title])=>
          `<label>${title}<textarea rows="3" maxlength="4000" name="${key}"></textarea></label>`).join('')}
      </fieldset>
    </form>
    <div data-preview><p>Сведения из документов отражают заявления авторов. Внешние источники требуют проверки.</p>
      <div data-results></div></div>`;
  const form=main.querySelector('form'), kind=form.querySelector('select');
  const sections=form.querySelector('details'), fields=form.querySelector('fieldset');
  const status=form.querySelector('[role=status]'), submit=form.querySelector('button');
  let chosen, busy=false;
  const draw=()=>{
    const minutes=kind.value==='minutes';
    chosen=new Set([...sections.querySelectorAll('input:checked')].map(el=>Number(el.value)));
    sections.hidden=main.querySelector('[data-preview]').hidden=minutes;
    fields.hidden=fields.disabled=!minutes;
    submit.disabled=busy||(!minutes&&!chosen.size);
    submit.textContent=busy?'Готовлю файл…':formats[kind.value][1];
    status.textContent=!minutes&&!chosen.size?'Выберите хотя бы один раздел.':'';
    main.querySelector('[data-results]').innerHTML=minutes?'':handout(r,chosen);
  };
  form.onchange=draw;
  form.onsubmit=async ev=>{
    ev.preventDefault();
    if(submit.disabled)return;
    if(kind.value==='pdf')return window.print();
    const body=materialRequest(kind.value,r.version,chosen,Object.fromEntries(new FormData(form)));
    busy=true;
    draw();
    let error;
    try{error=await download(key,body);}
    catch{error='Не удалось скачать файл. Проверьте подключение к серверу.';}
    finally{busy=false;draw();}
    if(error)status.textContent=error;
  };
  draw();
}

export async function openTools(main,tool,key){
  main.classList.add('standalone');
  if(tool==='materials'){location.replace('#room');return;}
  const stored=tool==='market'&&(key==='overview'||/^[a-f0-9]{32}$/.test(key));
  if(!stored&&!tools.some(([name])=>name===tool)){main.innerHTML=toolsHome();return;}
  main.innerHTML='<p role="status">Открываю материалы…</p>';
  try {
    if(stored){
      main.innerHTML=actions+researchTab();
      const print=main.querySelector('[data-print]');
      print.disabled=true;
      const slot=document.createElement('div');
      slot.className='printbar';
      main.append(slot);
      await connectResearch(key==='overview'?'':key,(rid,title)=>{
        print.disabled=!rid;
        slot.replaceChildren();
        if(rid)attachControl(slot,rid,title);
      });
    }else await archive(main,tool,key);
    const print=main.querySelector('[data-print]');
    if(print)print.onclick=()=>{
      const details=main.querySelectorAll('.sa-journal:not([open]),.sa-row details:not([open]),.rs-body details:not([open])');
      details.forEach(el=>el.open=true);
      try { window.print(); } finally { details.forEach(el=>el.open=false); }
    };
  } catch {
    main.innerHTML='<p role="alert">Не удалось загрузить материалы. <a href="#tools">Вернуться к инструментам</a></p>';
  }
}
