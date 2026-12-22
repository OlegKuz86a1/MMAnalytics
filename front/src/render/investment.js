import {companyMemo} from './companyMemo.js';
import {claimCheck} from './intelligence.js';
import {companySummary,overviewSummary,marketSummary,contracts} from './reportEvidence.js';
import {evidenceCoverage} from './investmentCoverage.js';
import {slideImageUrl} from '../api/pitchDeck.js';
import {fileURL} from './attachments.js';
import {financeHTML,hasFinance} from './finance.js';

const esc=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));

export function citations(row,report,id){
  const refs=new Map();
  for(const a of rows(row.sources)){
    let url,label;
    if(a.url){
      try{
        const u=new URL(a.url);
        if(!['http:','https:'].includes(u.protocol)||u.username||u.password)continue;
        url=u.href;label=u.hostname;
        const owner=report.company_check?.product_owner;
        if(owner&&a.url===owner.source)label='Лицензия · '+u.hostname;
        if(owner&&a.url===owner.details)label='Реквизиты · '+u.hostname;
        if(u.hostname==='bo.nalog.gov.ru'&&/^20\d\d$/.test(a.place))label='ФНС '+a.place;
      }catch{continue}
    }else if(a.file && a.file===report.name && Number.isSafeInteger(a.part) && a.part>0 && report.page_images?.includes(a.part)){
      url=slideImageUrl(id,a.part);label='Слайд '+a.part;
    }else{
      if(!a.file || !Array.isArray(report.files))continue;
      const index=report.files.findIndex(f=>f.name===a.file);
      if(index<0)continue;
      url=fileURL(id,index,report.files[index]);label=[a.file,a.place].filter(Boolean).join(' · ');
    }
    refs.set(url+'|'+label,`<a href="${esc(url)}" target="_blank" rel="noopener noreferrer">${esc(label)} ↗</a>`);
  }
  return refs.size?`<div class="im-refs">${[...refs.values()].join('')}</div>`:'';
}

const sectionStatus = new Map([
  ['ready', ['Есть сведения в документах', 'neutral']],
  ['limited', ['Данные неполные', 'warning']],
  ['missing', ['Нет данных', 'muted']],
  ['review', ['Нужна проверка аналитика', 'warning']],
  ['unavailable', ['Разбор недоступен', 'muted']]
]);
const pairStatus = new Map([
  ['conflict', ['Противоречие', 'conflict']],
  ['boundary', ['Риск подмены показателя', 'warning']],
  ['gap', ['Недостаточно данных', 'neutral']]
]);
const ordinal = index => String(index + 1).padStart(2, '0');
const rows = items => Array.isArray(items) ? items.filter(x => x && typeof x === 'object') : [];
function crossHTML(cross, sections, cite) {
  const total = sections.length * (sections.length - 1) / 2;
  const checked = Number.isSafeInteger(cross?.checked) && cross.checked >= 0 && cross.checked <= total
    ? cross.checked : 0;
  const items = rows(cross?.items);
  const complete = cross?.status === 'complete' && checked > 0;
  const partial = cross?.status === 'partial' && checked > 0;
  const verified = complete || partial;
  const summary = complete
    ? (items.length ? 'Сверка завершена' : 'В проверенных парах расхождений не найдено')
    : partial ? 'Проверена только часть связей' : 'Сверка недоступна';
  // Keep the report route intact. Only numeric indexes are used as scroll targets.
  const link = key => {
    if (!key) return '';
    const index = sections.findIndex(section => section.id === key);
    if (index < 0) return '';
    return `<button type="button" data-im-jump="${index}">${ordinal(index)} · ${esc(sections[index].title)}</button>`;
  };
  const entry = item => {
    const [label, tone] = pairStatus.get(item.status) || ['Нужна проверка', 'muted'];
    const pair = [...new Set([item.left, item.right])].map(link).filter(Boolean);
    return `<article class="im-pair im-tone-${tone}">
      <div class="im-pair-head"><strong>${label}</strong>
        <div class="im-pair-links">${pair.join('<span aria-hidden="true">↔</span>')}</div>
      </div>
      <p>${esc(item.text)}</p>
      ${item.action ? `<p><b>Что проверить.</b> ${esc(item.action)}</p>` : ''}
      ${cite(item)}
    </article>`;
  };
  return `<div class="im-cross">
    <h4>Сверка между разделами</h4>
    <p class="im-cross-summary ${complete ? '' : 'im-incomplete'}">${summary}${verified ? ' · Проверено пар — ' + checked : ''}</p>
    ${verified ? items.map(entry).join('') : '<p>По этим материалам нельзя судить, согласуются ли выводы разных разделов.</p>'}
  </div>`;
}

function decimal(value){
  return String(value).replace('.',',');
}

function mark(score){
  if(score===null)return '';
  const tone=score>=7?'good':score>=4?'medium':'low';
  return `<span class="im-mark im-${tone}">${decimal(score)} <span>из 10</span></span>`;
}

function basis(item,index,cite){
  if(!item.checks.length)return '';
  const count=item.covered+' из '+item.checks.length;
  const title=item.score===null?'Сведения в документах':'На чём основана оценка полноты';
  return `<div class="im-basis" data-im-target="basis-${index}" tabindex="-1">
    <h5>${title}</h5>
    <p>Вопросы с цитатами в ответах (${count}).${item.score===null?' Оценка недоступна для этой версии раздела.':''}</p>
    <table><thead><tr><th scope="col">Что проверяем</th><th scope="col">Данные</th><th scope="col">Источник</th></tr></thead>
      <tbody>${item.checks.map(check=>`<tr>
        <th scope="row">${esc(check.question)}</th>
        <td>${check.status}</td><td>${check.source?cite({sources:[check.source]}):''}</td></tr>`).join('')}</tbody>
    </table>
  </div>`;
}

function findings(entries,cite){
  return entries.map((item,index)=>{
    const {row,question,score}=item;
    const [label,tone]=sectionStatus.get(row.status)||sectionStatus.get('unavailable');
    const heading=row.status==='missing'?'Пробел в материалах':'По документам';
    const rating=score===null?'':`<button type="button" class="im-why" data-im-jump="basis-${index}"
      aria-label="Полнота данных ${decimal(score)} из 10. Открыть расчёт">${mark(score)}</button>`;
    return `<article class="im-finding" data-im-target="${index}" tabindex="-1">
      <div class="im-head">
        <h4><span>${ordinal(index)}</span>${esc(question)}</h4>${rating}
      </div>
      <p class="im-status im-tone-${tone}">${label}</p>
      ${row.conclusion?`<p><strong>${esc(row.conclusion)}</strong></p>`:''}
      ${row.evidence?`<p><b>${heading}.</b> ${esc(row.evidence)}</p>`:''}
      ${!row.conclusion&&!row.evidence?'<p>Недостаточно информации.</p>':''}
      ${cite(row)}
      ${item.checks.length?`<details class="im-basis-fold"><summary>Основания оценки</summary>${basis(item,index,cite)}</details>`:''}
      ${row.question?`<p class="im-question"><b>Что уточнить у команды.</b> ${esc(row.question)}</p>`:''}
    </article>`;
  }).join('');
}

function scoreHTML({entries,factors,total,required}){
  if(!entries.some(item=>item.checks.length))return '';
  const rated=factors.filter(f=>f.score!==null).length;
  return `<section class="im-total" data-im-target="score" tabindex="-1">
    <div class="im-head"><h3>Насколько полны материалы?</h3>${mark(total)}</div>
    <p>Балл показывает, по какой доле выбранных вопросов есть ответы с цитатой из документов. По нему нельзя судить о доходности проекта.</p>
    <p>Для каждого раздела делим число таких ответов на число вопросов и умножаем на 10. Округляем до десятых. Внешние ссылки и правки аналитика сверяем отдельно.</p>
    ${factors.length?`<table>
      <thead><tr><th scope="col">Раздел</th><th scope="col">Полнота</th><th scope="col">Вес</th><th scope="col">Вклад</th></tr></thead>
      <tbody>${factors.map(item=>`<tr>
        <th scope="row"><button type="button" data-im-jump="${entries.indexOf(item)}">${esc(item.label)}</button></th>
        <td>${mark(item.score)||'Нет оценки'}</td>
        <td>${item.weight}%</td><td>${item.score===null?'':decimal(Number((item.weight*item.score/100).toFixed(3)))}</td>
      </tr>`).join('')}</tbody>
    </table>`:''}
    <p>${total===null?`Для общего балла нужны оценки по всем шести темам. Доступно ${rated} из ${required}.`:
      'Умножаем балл каждой темы на её вес и складываем результаты.'}
    Потери заказчика, пользу для клиента и экономику поставки рассматриваем отдельно.</p>
  </section>`;
}

function indexHTML(groups,automatic=false){
  const grade=automatic?'Балл':'Полнота';
  const item=([key,label,score])=>`<button type="button" data-im-jump="${key}">
      <span>${esc(label)}</span>${Number.isFinite(score)?`<span class="im-number">${decimal(score)}<span class="visually-hidden"> из 10</span></span>`:''}
    </button>`;
  return `<nav class="im-index no-print" aria-label="Оглавление анализа">
    ${groups.map(([title,items])=>`<div class="im-group">
      <div class="im-index-heading">${title}${items.some(row=>Number.isFinite(row[2]))?`<span>${grade} / 10</span>`:''}</div>
      ${items.map(item).join('')}</div>`).join('')}
    <label>Раздел анализа<select>${groups.map(([title,items])=>`<optgroup label="${title}">
      ${items.map(([key,label,score])=>`<option value="${key}">${esc(label)}${Number.isFinite(score)?' ('+grade.toLowerCase()+' '+decimal(score)+' из 10)':''}</option>`).join('')}
    </optgroup>`).join('')}</select></label>
  </nav>`;
}

function fullReport(report,cite,finance,id){
  const m=report.investment;
  const coverage=evidenceCoverage(report);
  const {entries,total}=coverage;
  const sections=entries.map(item=>item.row);
  const risks=rows(m.risks), metrics=rows(m.metrics);
  const questions=rows(m.questions);
  const score=scoreHTML(coverage);
  const first=[['top','Обзор проекта']];
  const market=marketSummary(report,cite);
  const purchases=contracts(report.eis_summary);
  if(market)first.push(['external','Рынок и конкуренты']);
  if(purchases)first.push(['procurement','Закупки ЕИС']);
  if(metrics.length)first.push(['metrics','Проверка цифр']);
  first.push(['reasons','Аргументы за и против']);
  const topics=entries.map(({label,score},i)=>[String(i),label,score]);
  const decision=[];
  if(finance)decision.push(['finance','Финансы и сценарии']);
  if(score)decision.push(['score','Полнота данных',total]);
  decision.push(['analysis','Сверка выводов']);
  if(risks.length)decision.push(['risks','Риски сделки']);
  decision.push(['next','Условия решения']);
  if(questions.length)decision.push(['questions','Вопросы команде']);
  const nav=indexHTML([['Первый взгляд',first],['Разбор проекта',topics],['До инвесткомитета',decision]]);
  const evidence=row=>`<article><h4>${esc(row.title)}</h4><p>${esc(row.text)}</p>${cite(row)}</article>`;
  const reason=(label,items)=>`<div><h4>${label}</h4>
    ${rows(items).map(evidence).join('')||'<p>Недостаточно информации.</p>'}</div>`;
  const metric=row=>`<tr><th scope="row">${esc(row.label)}</th><td>${esc(row.value)}</td><td>${esc(row.context)}</td><td>${cite(row)}</td></tr>`;
  const risk=row=>`<article class="im-risk"><h4><span class="${row.level==='high'?'im-low':'im-medium'}">${row.level==='high'?'Высокий риск':'К проверке'}</span>${esc(row.title)}</h4>
    <p>${esc(row.text)}</p>${row.action?`<p><b>Как проверить.</b> ${esc(row.action)}</p>`:''}${cite(row)}</article>`;
  const method=[...new Set([m.method,m.analysis.method].filter(Boolean).flatMap(text=>String(text).split(/(?<=\.)\s+/)))];
  const critical=risks.filter(row=>row.level==='high');
  const conflicts=rows(m.analysis.cross?.items).filter(row=>row.status==='conflict');
  return `<div class="invest-memo im-sheet">
    ${nav}
    <div class="im-content">
      <div class="im-lead" data-im-target="top" tabindex="-1">
        <h2>Обзор проекта</h2>
        ${overviewSummary(report,cite)}${companySummary(report,cite)}
        ${m.cover?`<p class="im-cover">Основной документ (${esc(m.cover)})</p>`:''}
        <h3>Стоит ли продолжать переговоры?</h3>
        ${m.decision?`<p><strong>${esc(m.decision)}</strong></p>`:''}
        <p>${esc(m.thesis||'Недостаточно информации.')}</p>${cite(m)}
        ${critical.length||conflicts.length?`<button type="button" class="im-issue no-print" data-im-jump="${conflicts.length?'analysis':'risks'}">Сверить расхождения</button>`:''}
      </div>
      ${market}${purchases}${claimCheck(report.claim_check,report,id)}
      ${metrics.length?`<section class="im-metrics" data-im-target="metrics" tabindex="-1"><h3>Что стоит за цифрами проекта</h3>
        <table><thead><tr><th>Показатель</th><th>Значение</th><th>Как читать</th><th>Источник</th></tr></thead>
        <tbody>${metrics.map(metric).join('')}</tbody></table>
        <p class="im-note">Данные взяты из документов проекта. Фактические продажи нужно сверить с оплатами.</p></section>`:''}
      <section data-im-target="reasons" tabindex="-1">
        <h3>Аргументы за и против вложения</h3>
        <div class="im-reasons">${reason('В пользу проекта',m.strengths)}${reason('Причины отложить решение',m.weaknesses)}</div>
      </section>
      <section class="im-breakdown"><h3>Разбор проекта</h3>
        ${score?'<p class="im-note">Цифры отражают полноту данных. Нажмите на балл раздела, чтобы проверить расчёт.</p>':''}
        ${findings(entries,cite)}
      </section>
      ${finance?financeHTML(m.finance,cite,m.thesis):''}
      ${score}
      <section class="im-analysis" data-im-target="analysis" tabindex="-1">
        <h3>Согласуются ли выводы?</h3>
        ${crossHTML(m.analysis.cross,sections,cite)}
      </section>
      ${risks.length?`<section data-im-target="risks" tabindex="-1"><h3>Что может сорвать сделку</h3>${risks.map(risk).join('')}</section>`:''}
      <section data-im-target="next" tabindex="-1"><h3>Что нужно для решения фонда?</h3>
        <p><strong>${esc(m.decision||'Недостаточно информации.')}</strong></p>
        ${critical.length?critical.map(row=>`<p>${esc(row.action)}</p>${cite(row)}`).join(''):''}
        ${conflicts.length?`<button type="button" class="no-print" data-im-jump="analysis">Проверить противоречия</button>`:''}

      </section>
      ${questions.length?`<section class="im-ask" data-im-target="questions" tabindex="-1"><h3>Что запросить у команды до встречи</h3>${questions.map(evidence).join('')}</section>`:''}
      ${method.length?`<p class="im-note">${method.map(esc).join(' ')}</p>`:''}
      <button class="im-up no-print" type="button" data-im-jump="top">К началу анализа</button>
    </div>
  </div>`;
}

export function investmentHTML(id,r){
  const m=r.investment;
  const only=r.finance_only===true;
  const finance=hasFinance(m.finance);
  const thesis=m.thesis||(only?m.finance?.summary||'В материалах недостаточно данных для финансового разбора.':'');
  if(!only && m.memo?.chapters?.length)return companyMemo(r,row=>citations(row,r,id),{indexHTML,mark,esc,decimal,financeHTML,finance,id});
  if(!only && rows(m.analysis?.sections).length)return fullReport(r,row=>citations(row,r,id),finance,id);
  const metrics=only?[]:rows(m.metrics);
  const questions=only?[]:rows(m.questions);
  const topics=only?[]:rows(m.topics);
  const cite=row=>citations(row,r,id);
  const card=row=>`<article><h4>${esc(row.title)}</h4><p>${esc(row.text)}</p>${cite(row)}</article>`;
  const risks=rows(m.risks).filter(x=>x.level==='high'||!x.field);
  const gaps=rows(m.risks).filter(x=>!risks.includes(x));
  const alert=row=>`<article class="im-alert ${row.level==='high'?'im-conflict':''}">
    <h4>${esc(row.title)}</h4><p>${esc(row.text)}</p><p><b>Что проверить.</b> ${esc(row.action)}</p>${cite(row)}</article>`;
  const column=(title,rows)=>`<section><h3>${title}</h3>${rows.length?rows.map(card).join(''):'<p>В материалах мало данных для вывода.</p>'}</section>`;
  const metric=row=>`<tr><th scope="row">${esc(row.label)}</th><td>${esc(row.value)}</td><td>${esc(row.context)}</td><td>${cite(row)}</td></tr>`;
  return `<div class="invest-memo">
    <div class="im-lead"${finance?' data-im-target="top" tabindex="-1"':''}>
      <div class="im-top"><span>${only?'Финансовое заключение':'Инвестиционный тезис'}</span><span>${m.cover?esc(m.cover):'По материалам проекта'}</span></div>
      <h2>${esc(m.title||r.name)}</h2>${thesis?`<p>${esc(thesis)}</p>`:''}${cite(m)}
    </div>
    ${m.decision?`<div class="im-decision"><span>Следующий шаг</span><strong>${esc(m.decision)}</strong></div>`:''}
    ${finance?`<button class="im-jump no-print" type="button" data-im-jump="finance">
      <span>Финансы и сценарии</span></button>`:''}
    ${only?'':overviewSummary(r,cite)+companySummary(r,cite)+marketSummary(r,cite)+contracts(r.eis_summary)+claimCheck(r.claim_check,r,id)}
    ${only?'':risks.map(alert).join('')}
    ${metrics.length?`<section class="im-metrics"><h3>Ключевые показатели</h3>
      <table><thead><tr><th>Показатель</th><th>Значение</th><th>Как читать</th><th>Источник</th></tr></thead>
      <tbody>${metrics.map(metric).join('')}</tbody></table>
      <p class="im-note">Цифры приведены по документу. Их наличие на слайде само по себе не подтверждает результат.</p></section>`:''}
    ${only?'':`<div class="im-columns">${column('Сильные стороны',rows(m.strengths))}${column('Слабые стороны',rows(m.weaknesses))}</div>`}
    ${finance?financeHTML(m.finance,cite,thesis):''}
    ${!only&&gaps.length?`<section class="im-review"><h3>Риски и рекомендации</h3>
    ${gaps.map(row=>`<article><div><h4>${esc(row.title)}</h4>${cite(row)}</div><div><p>${esc(row.text)}</p>
      <p><b>Запрос команде.</b> ${esc(row.action)}</p></div></article>`).join('')}</section>`:''}
    ${questions.length?`<section class="im-ask"><h3>Вопросы основателям</h3>${questions.map(card).join('')}</section>`:''}
    ${topics.length?`<section class="im-details"><h3>Детальный разбор</h3>${topics.map(card).join('')}</section>`:''}
    ${!only && m.method && m.method!==m.finance?.method?`<p class="im-note">${esc(m.method)}</p>`:''}

    </div>`;
}

export function bindInvestment(el){
  const targets=new Map([...el.querySelectorAll('[data-im-target]')].map(node=>[node.dataset.imTarget,node]));
  let indicate;
  const jump=key=>{
    const target=targets.get(key);
    const fold=target?.closest?.('details');
    if(fold)fold.open=true;
    target?.focus({preventScroll:true});
    target?.scrollIntoView({block:'start'});
    if(target&&indicate)indicate(key,target);
  };
  for(const button of el.querySelectorAll('[data-im-jump]')){
    button.onclick=()=>jump(button.dataset.imJump);
  }
  const contents=el.querySelector('.im-index');
  if(contents&&targets.size)indicate=bindIndex(contents,targets,jump);
}

function bindIndex(contents,targets,jump){
  const menu=contents.querySelector('select');
  const buttons=[...contents.querySelectorAll('[data-im-jump]')];
  const links=new Map(buttons.map(b=>[b.dataset.imJump,b]));
  const observable=[...targets].filter(([key])=>links.has(key));
  menu.onchange=()=>jump(menu.value);
  let current;
  const setCurrent=key=>{
    const next=links.get(key);
    if(!next||current===next)return;
    current?.removeAttribute('aria-current');
    next.setAttribute('aria-current','location');
    current=next;
    menu.value=key;
    if(next.offsetHeight){
      const box=contents.getBoundingClientRect();
      const bounds=next.getBoundingClientRect();
      if(bounds.top<box.top)contents.scrollTop-=box.top-bounds.top;
      if(bounds.bottom>box.bottom)contents.scrollTop+=bounds.bottom-box.bottom;
    }
  };
  setCurrent('top');
  let chosen=null;
  const indicate=contents.closest('.im-company-report')?(key,target)=>{
    if(!links.has(key))return;
    chosen={key,target,top:target.getBoundingClientRect().top};
    setCurrent(key);
  }:null;
  if(typeof IntersectionObserver==='undefined')return indicate;
  // The targets leave the viewport when the project is replaced or another
  // report tab opens. Do not retain listeners on the global scroll event.
  const observer=new IntersectionObserver(()=>{
    if(!contents.isConnected){observer.disconnect();return}
    if(!contents.offsetHeight)return;
    // Sticky headers can change the visible offset after a jump. Keep the
    // selected entry until the reader scrolls away from the destination.
    if(chosen){
      const offset=chosen.target.getBoundingClientRect().top;
      if(Math.abs(offset-chosen.top)<3){setCurrent(chosen.key);return}
      chosen=null;
    }
    const bottom=window.innerHeight+window.scrollY>=document.documentElement.scrollHeight-4;
    const y=contents.getBoundingClientRect().top+Math.min(contents.offsetHeight,80)+32;
    const active=bottom?observable.at(-1):observable.filter(([,el])=>el.getBoundingClientRect().top<=y).at(-1);
    setCurrent(active?.[0]||'top');
  },{rootMargin:'-88px 0px 0px 0px',threshold:[0,0.2,0.5,0.9,1]});
  for(const [,target] of observable)observer.observe(target);
  return indicate;
}
