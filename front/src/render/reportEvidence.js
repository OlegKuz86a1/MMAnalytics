const esc=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const rows=v=>Array.isArray(v)?v.filter(x=>x&&typeof x==='object'):[];
const date=s=>s.split('-').reverse().join('.');
function external(raw){
  try{
    const url=new URL(raw);
    return !url.username&&!url.password&&['http:','https:'].includes(url.protocol)?url:null;
  }catch{return null;}
}

export function overviewSummary(report,cite){
  const cards=[];
  const seen=new Set([report.investment?.thesis]);
  for(const [label,keys] of [['Продукт',['description','product']],['Покупатели',['buyers']],['Модель продаж',['business']]]){
    const row=keys.map(k=>rows(report.brief).find(x=>x.section===k&&x.text&&!seen.has(x.text)&&x.slide)).find(Boolean);
    if(!row)continue;
    const sources=cite({sources:[{file:report.name,part:row.slide,place:'Стр. '+row.slide}]});
    if(!sources)continue;
    seen.add(row.text);
    cards.push(`<div><dt>${label}</dt><dd>${esc(row.text)}${sources}</dd></div>`);
  }
  return cards.length?`<dl class="im-overview">${cards.join('')}</dl>`:'';
}

function registryLink(raw,text){
  const url=external(raw);
  if(!url||!['zakupki.gov.ru','www.zakupki.gov.ru'].includes(url.hostname))return '';
  return `<a href="${esc(url.href)}" target="_blank" rel="noopener noreferrer">${esc(text)}</a>`;
}
export function contracts(groups){
  if(!groups?.length)return '';
  return `<section class="im-procurement" data-im-target="procurement" tabindex="-1">
    <h3>Закупки по данным ЕИС</h3>
    <p class="im-note">В выборке указаны подписанные договоры и заказчики. Дата относится к подписанию. Цена всего договора не подтверждает оплату.</p>
    ${groups.map(g=>`<article><h4>${esc(g.title)} (${g.count})</h4>
      <p>С ${date(g.first)} по ${date(g.last)}.${g.own?' Договоров с компанией проекта по ИНН — '+g.own+'.':''}</p>
      <table><thead><tr><th>Год</th><th>Договоров</th><th>Сумма</th><th>Последний заказчик</th></tr></thead>
      <tbody>${g.annual.map(y=>`<tr><th scope="row">${esc(y.year)}</th><td>${y.count}</td>
      <td>${esc(y.total)}${y.priced&&y.priced<y.count?' (по '+y.priced+' из '+y.count+')':''}</td>
      <td>${registryLink(y.url,y.buyer)}<br>${date(y.last)}</td></tr>`).join('')}</tbody></table>
      <details class="im-eis-items"><summary>Заказчики и договоры (${g.count})</summary>
      ${g.records.map(x=>`<p>${registryLink(x.url,x.law+'-ФЗ № '+x.number)} от ${date(x.date)}. ${esc(x.buyer)}${x.own?' (поставщик — компания проекта)':''}<br>${esc(x.subject)}${x.amount?' — '+esc(x.amount):''}</p>`).join('')}</details></article>`).join('')}
  </section>`;
}

export function recipientSummary(report,cite){
  const role=report.recipient;
  if(!role?.text)return '';
  const c=role.candidate;
  return `<div class="im-recipient">
    <h4>Получатель инвестиций</h4>
    <p>${esc(role.text)}</p>${cite({sources:rows(role.sources)})}
    ${c?`<p><b>Кандидат для проверки</b><br>${esc(c.company)}, ИНН ${esc(c.inn)}. ${esc(c.text)}</p>
      ${cite({sources:rows(c.sources)})}`:''}
    ${!['named','analyst'].includes(role.state)&&!(c&&report.group_finance)?'<p>Запросите условия сделки с названием и ИНН получателя.</p>':''}
  </div>`;
}

function verifiedOffers(report){
  const seen=new Set();
  return rows(report.intelligence?.commercial?.items).filter(row=>{
    const url=external(row.source?.url);
    if(!url||!row.name||!row.source.quote||url.hostname.replace(/^www\./,'')!==row.domain||seen.has(row.domain))return false;
    seen.add(row.domain);
    return true;
  });
}

export function supplySummary(report,cite){
  const supply=report.intelligence?.supply;
  if(!supply?.summary)return '';
  const items=rows(supply.items).filter(r=>external(r.url));
  return `<section class="im-market-summary">
    <h4>Поставки и запросы заказчиков</h4>
    <p>${esc(supply.summary)}</p>
    ${items.map(r=>{
      const proof=r.proof;
      const title=r.supplier||r.buyer_name||r.published||'Дата не указана';
      const text=r.subject;
      return `<details class="im-market-more">
        <summary><b>${esc(r.heading)}</b> (${esc(title)})</summary>
        <p>${esc(r.label)}. ${esc(r.note)}</p>
        ${text?'<p>'+esc(text)+'</p>':''}
        ${r.requirement?'<p><b>Требование заказчика</b><br>'+esc(r.requirement.quote)+'</p>':''}
        ${r.detail?'<p>'+esc(r.detail)+'</p>':''}
        ${proof?`<p><b>${proof.buyer_document?'На сайте заказчика':'В открытой публикации'}</b><br>${esc(proof.article.quote)}</p>
          ${proof.compared?`<p><b>Предложение поставщика</b><br>${esc(proof.product.quote)}</p>
            <p><b>Проект</b><br>${esc(proof.project.quote)}</p>`:''}`:''}
        ${cite({sources:rows(r.sources)})}
      </details>`;
    }).join('')}
  </section>`;
}

export function commercialSummary(report,cite,withSupply=true){
  const offers=verifiedOffers(report);
  const supply=withSupply?supplySummary(report,cite):'';
  if(!offers.length)return supply;
  const labels={direct:'Прямой конкурент',likely:'Вероятный конкурент',review:'Требует проверки'};
  const ordered=['direct','likely','review'].flatMap(status=>offers.filter(r=>r.status===status));
  const checked=report.intelligence.commercial.checked;
  const lines=ordered.map(row=>{
    const evidence=rows(row.evidence).filter(x=>{
      const host=external(x.supplier?.url)?.hostname.replace(/^www\./,'');
      const act=x.k==='deployment'&&x.registry&&host==='zakupki.gov.ru'&&external(x.registry.url)?.hostname==='checko.ru';
      return x.supplier?.quote&&(host===row.domain||act);
    });
    return `<details class="im-market-more">
      <summary><b>${esc(row.name)}</b> (${esc(labels[row.status])})</summary>
      ${row.status==='likely'?'':'<p>'+esc(row.reason)+'</p>'}
      ${!evidence.length?`<p>${esc(row.source.quote)}</p>${cite({sources:[row.source]})}`:''}
      ${evidence.map(x=>`<p><b>${esc(x.label)}</b>${x.state==='different'?' — различие':''}</p>
        ${x.project?`<p><b>Проект</b><br>${esc(x.project.quote)}</p>${cite({sources:[x.project]})}`:''}
        <p><b>${x.registry?'Приёмка':'Поставщик'}</b><br>${esc(x.supplier.quote)}</p>${cite({sources:[x.supplier,x.registry].filter(Boolean)})}`).join('')}
    </details>`;
  }).join('');
  return `<section class="im-market-summary"><h4>Проверка прямой конкуренции</h4>
    <p>${esc(report.intelligence.commercial.summary)}
      ${checked?'Дата сверки '+esc(date(checked))+'.':''}</p>
    <p class="im-note">Сравниваем задачу, покупателей, географию и условия поставки. Для прямого конкурента нужен пример внедрения.</p>

    ${ordered.filter(x=>x.status==='likely').map(x=>`<p><b>${esc(x.name)}</b>. ${esc(x.reason)}</p>`).join('')}
    ${lines}</section>${supply}`;
}

const axes={product:'Назначение',buyers:'Покупатели',business:'Условия поставки',region:'Рынок сбыта',deployment:'Внедрение'};

function alternatives(items,cite,withTarget){
  const displayed=new Set();
  const levels={direct:'Прямой конкурент',likely:'Вероятный конкурент',technical:'Технологический аналог'};
  const list=[];
  for(const item of rows(items)){
    const {name,domain,category,pairs}=item;
    if(!name||!domain||displayed.has(domain)||!item.text||!Object.hasOwn(levels,category))continue;
    const valid=Object.keys(axes).filter(axis=>{
      const [own,supplier]=rows(pairs?.[axis]);
      const host=external(supplier?.url)?.hostname;
      return (axis==='deployment'||own?.file&&own.part&&own.quote)&&supplier?.quote&&
        (host===domain||host?.endsWith('.'+domain));
    });
    if(!valid.includes('product')||category==='direct'&&valid.length!==5||category==='likely'&&!valid.includes('buyers'))continue;
    const identity=external(item.identity?.url)?.hostname.replace(/^www\./,'')===domain?[item.identity]:[];
    const refs=cite({sources:[...pairs.product,...identity]});
    if(!refs)continue;
    displayed.add(domain);
    const evidence=valid.map(key=>{
      const [slide,ref]=pairs[key];
      return `<p><b>${axes[key]}</b><br>${esc(ref.quote)}</p>${cite({sources:[slide,ref].filter(x=>x?.file||x?.url)})}`;
    }).join('');
    const gaps=item.gaps?.length?`<p class="im-note">Требуют проверки (${esc(item.gaps.join(', '))}).</p>`:'';
    list.push(`<article><p><strong>${esc(name)}</strong> · ${levels[category]}</p>
      <p>${esc(item.text)}</p>${refs}${gaps}
      <details class="im-market-more"><summary>Основания сравнения</summary>${evidence}</details></article>`);
  }
  return `<section class="im-alternatives"${withTarget?' data-im-target="players" tabindex="-1"':''}>
    <h4>Замена продукта и условия поставки</h4>
    <p class="im-note">${list.length?'Для прямой конкуренции проверяем назначение, покупателей, рынок сбыта, способ поставки и пример внедрения.':'Пока нет сопоставимых предложений с подтверждением из двух источников.'}</p>
    ${list.slice(0,4).join('')}${list.length>4?`<details class="im-market-more"><summary>Ещё предложений (${list.length-4})</summary>${list.slice(4).join('')}</details>`:''}</section>`;
}

export function marketSummary(report,cite,embedded=false){
  const i=report.intelligence||{};
  const market=embedded?report.investment?.memo?.chapters?.find(c=>c.id==='market'):null;
  const tables=market?.tables;
  const hasReview=Array.isArray(market?.alternatives);
  const studied=rows(market?.lines).map(x=>x.deck_candidate).filter(Boolean);
  const names=deckNames(report,cite,rows(tables).flatMap(t=>t.sources),studied);
  const topic=i.topic||report.sector?.profile?.ru;
  const issue=report.research_status?.issue;
  const anchor=i.anchor||report.sector?.anchor;
  if(!topic&&!names&&!issue&&!hasReview)return '';
  const measures=rows(i.metrics).map(m=>{
    const ref=cite(m);
    if(!m.title||!ref)return '';
    return `<article><p><strong>${esc(m.title)}</strong> · ${esc(m.label)}.</p>
      <p class="im-note">${esc(m.context)}</p>${m.note?'<p>'+esc(m.note)+'</p>':''}${ref}</article>`;
  }).filter(Boolean);
  const levels=['direct','likely','indirect','technical'];
  const candidates=levels.flatMap(level=>rows(i.rivals).filter(x=>x.category===level));
  const pending=rows(i.rivals).filter(x=>!x.category&&!x.needs_review&&!x.initial?.needs_review);
  const related=[];
  const offers=hasReview?alternatives(market.alternatives,cite,!market.lines?.some(x=>x.topic==='players')):commercialSummary(report,cite,!embedded);
  const seen=new Set(verifiedOffers(report).map(x=>x.domain));
  const rivals=[];
  for(const x of hasReview?[]:[...candidates,...pending]){
    const domain=String(x.domain||'').toLowerCase().replace(/^www\./,'');
    if(!domain||!x.name||seen.has(domain))continue;
    const source=[x.study?.findings?.product,x.proof?.product,x.category_ref,...rows(x.sources),...rows(x.external)].find(a=>{
      const host=external(a?.url)?.hostname.replace(/^www\./,'');
      return host&&(host===domain||host.endsWith('.'+domain))&&a.quote;
    });
    if(!source)continue;
    seen.add(domain);
    if(!x.category){
      const features={buyers:'покупатели',region:'география',business:'условия поставки'};
      const missing=Object.entries(features).filter(([k])=>!x.values?.[k]).map(([,label])=>label);
      const note=missing.length?'Не сверены '+missing.join(', ')+'.':'Не подтверждена взаимозаменяемость.';
      related.push(`<li><a href="${esc(source.url)}" target="_blank" rel="noopener noreferrer">${esc(x.name)}</a> · ${esc(domain)}
        <details><summary>${note} Показать источник</summary><p>${esc(source.quote)}</p></details></li>`);
      continue;
    }
    const kind={direct:'Прямой конкурент',likely:'Вероятный прямой конкурент',indirect:'Косвенный конкурент',technical:'Технологический аналог'}[x.category];
    const product=x.values?.product;
    const description=product&&!/^(совпадает|да|нет|частично|неизвестно)$/i.test(product)?product:x.detail||x.reason;
    rivals.push(`<tr><th scope="row"><a href="${esc(source.url)}" rel="noopener noreferrer" target="_blank">${esc(x.name)}</a></th>
      <td>${esc(kind)}</td><td>${esc(description||source.quote)}</td></tr>`);
  }
  const compact=(list,n)=>list.slice(0,n).join('')+(list.length>n?`<details class="im-market-more"><summary>Другие показатели (${list.length-n})</summary>${list.slice(n).join('')}</details>`:'');
  const table=list=>`<table><thead><tr><th>Компания</th><th>Сопоставимость</th><th>Основание</th></tr></thead><tbody>${list.join('')}</tbody></table>`;
  return `<section class="im-market-summary" ${embedded?'':'data-im-target="external" tabindex="-1"'}>
    ${embedded?'<h4>Конкуренты и отраслевые данные</h4>':'<h3>Рынок и конкуренты</h3>'}
    ${names}${topic?`<p><b>Сегмент рынка</b> · ${esc(topic)}${i.checked?' — сверка на '+esc(i.checked):''}</p>${anchor?cite({sources:[anchor]}):''}`:''}
    ${issue?'<p class="im-note">'+esc(issue)+'</p>':''}
    ${compact(measures,2)||'<p class="im-note">Для оценки объёма рынка недостаточно данных с источниками.</p>'}
    ${offers}
    ${rivals.length?table(rivals.slice(0,4)):related.length||offers?'':'<p class="im-note">Не удалось подтвердить прямых конкурентов.</p>'}
    ${related.length?`<h4>Кандидаты для сравнения (${related.length})</h4>
    <p class="im-note">В источниках есть сходные продукты. Данных для вывода о прямой конкуренции пока недостаточно.</p>
    <ul class="venture-concerns">${related.join('')}</ul>`:''}
    ${rivals.length>4?`<details class="im-market-more"><summary>Другие предложения (${rivals.length-4})</summary>${table(rivals.slice(4))}</details>`:''}
    </section>`;
}

function groupFinances(group,cite){
  if(!group)return '';
  const linked=rows(group.companies).filter(c=>c.connected);
  const other=rows(group.companies).filter(c=>!c.connected);
  const entry=item=>`<p>${esc(item.text)}</p>${cite(item)}`;
  const amounts=a=>`<td data-label="Выручка">${esc(a.revenue)}</td>
    <td data-label="За год">${esc(a.change)}</td>
    <td data-label="Чистая прибыль">${esc(a.profit)}</td>`;
  const line=c=>{
    const annual=rows(c.years).find(a=>a.year===group.year);
    const history=rows(c.years).filter(a=>a!==annual);
    const refs=[...rows(c.sources),...rows(annual?.sources)];
    return `<tr><th scope="row"><strong>${esc(c.company)}</strong><br>ИНН ${esc(c.inn)}
      <div class="im-note">${esc(c.basis)}</div>${cite({sources:refs})}</th>
      ${annual?amounts(annual):`<td colspan="3">${esc(c.note||'Нет данных')}</td>`}</tr>
      ${history.length?`<tr class="im-group-past"><td colspan="4">
        <details class="im-market-more"><summary aria-label="Предыдущие годы · ${esc(c.company)}">Предыдущие годы</summary>
          <table><thead><tr><th>Год</th><th>Выручка</th><th>За год</th><th>Чистая прибыль</th></tr></thead>
          <tbody>${history.map(a=>`<tr><th scope="row">${esc(a.year)}${cite(a)}</th>${amounts(a)}</tr>`).join('')}</tbody></table>
        </details></td></tr>`:''}`;
  };
  const table=list=>`<table><thead><tr><th>Компания</th><th>Выручка</th><th>За год</th><th>Чистая прибыль</th></tr></thead>
    <tbody>${list.map(line).join('')}</tbody></table>`;
  const changes=rows(group.changes);
  return `<article class="im-group im-specs">
    <h4>Финансы и структура группы</h4>
    <p class="im-note">Сверка с Чеко · ${esc(date(group.checked))}</p>
    ${rows(group.insights).map(entry).join('')}
    ${linked.length?`<details class="im-market-more"><summary>Показатели по компаниям · ${esc(group.year)} год (${linked.length})</summary>${table(linked)}</details>`:''}
    ${other.length?`<details class="im-market-more"><summary>Другие совпадения · ${esc(group.year)} год (${other.length})</summary>
      <p>Эти компании не участвуют в сравнении выручки.</p>${table(other)}</details>`:''}
    ${changes.length?`<details class="im-market-more"><summary>Изменения состава учредителей (${changes.length})</summary>
      ${changes.map(entry).join('')}</details>`:''}
  </article>`;
}

function registryReview(report,cite){
  const review=report.identity_review;
  const list=rows(review?.candidates);
  if(!list.length)return '';
  const best=list.find(c=>c.inn===review.recommendation)||list[0];
  const rest=list.filter(c=>c!==best);
  const links=rows(best.members);
  const button=c=>!review.editable||review.selection===c.inn?'':`<button class="btn no-print" type="button" data-recipient="${esc(c.inn)}">Указать получателем</button>`;
  const name=c=>`<strong>${esc(c.company)}</strong> · ИНН ${esc(c.inn)}`;
  const sourceLink=(url,label)=>external(url)?`<a href="${esc(url)}" target="_blank" rel="noopener noreferrer">${esc(label)} ↗</a>`:esc(label);
  const ownSources=rows(best.sources).filter(x=>!links.some(m=>m.url===x.url));
  const row=c=>`<tr><th scope="row">${name(c)}${cite(c)}</th>
    <td>${esc(c.activity||'Вид деятельности не указан')}<br>${esc(c.reasons.join(' '))}
      ${rows(c.members).map(x=>esc(x.company)).join(', ')} ${button(c)}</td></tr>`;
  return `<article class="im-company">
    <h4>${links.length?'Учредитель компаний из презентации':review.group?'Компании со схемы группы':'Возможное юрлицо проекта'}</h4>
    <p>${name(best)} · ОГРН ${esc(best.ogrn)}</p>
    <p>${esc(best.reasons[0])}</p>
    ${links.length?`<ul>${links.map(x=>`<li>${sourceLink(x.url,x.company)} · ИНН ${esc(x.inn)}</li>`).join('')}</ul>`:''}
    <p>${esc(best.activity||'')}</p>
    ${best.reasons.slice(1).map(text=>`<p>${esc(text)}</p>`).join('')}
    ${cite({sources:ownSources})}
    <p class="im-note">Сверка с Чеко · ${esc(date(review.checked))}. ${review.incomplete?'Список неполный. ':''}${report.group_finance?'':'Финансовые показатели этих компаний в расчёт не вошли.'}</p>
    ${button(best)}
    ${rest.length?`<details class="im-basis-fold"><summary>Другие совпадения (${rest.length})</summary>
      <table><thead><tr><th>Организация</th><th>Деятельность и основания</th></tr></thead><tbody>${rest.map(row).join('')}</tbody></table>
    </details>`:''}
    ${review.selection?'<button class="btn no-print" type="button" data-recipient="">Снять выбор получателя</button>':''}
    </article>`;
}

export function companySummary(report,cite){
  if(report.sample)return '<p class="im-note">Учебный проект. Компания и цифры вымышлены. Все расчёты опираются на приложенный документ.</p>';
  const c=report.company_check;
  const group=groupFinances(report.group_finance,cite);
  if(!c?.company||!c.profile?.inn){
    if(report.finance_only)return '';
    const foreign=report.identity_review?.foreign;
    if(foreign){
      const recipient=report.recipient;
      return `<article class="im-company"><h4>Компания в презентации</h4>
        <p><strong>${esc(foreign.company)}</strong></p>
        <p>${esc(foreign.text)}</p>${cite(foreign)}
        <p class="im-note">Российский ИНН и финансовые показатели из Чеко к проекту не привязаны.</p></article>
        ${recipient?.state==='named'?recipientSummary(report,cite):''}`;
    }
    const notes=rows(report.identity_review?.notes);
    if(notes.length||report.identity_review?.candidates?.length||group){
      const evidence=notes.length?`<article class="im-company"><h4>Что известно о юрлице</h4>
        ${notes.map(n=>`<p><strong>${esc(n.company)}</strong></p><p>${esc(n.text)}</p>${cite(n)}`).join('')}
        <p class="im-note">Финансовая отчётность этих компаний в расчёт не вошла.</p></article>`:'';
      return registryReview(report,cite)+evidence+recipientSummary(report,cite)+group;
    }
    return recipientSummary(report,cite)+'<p class="im-note">Связь проекта с юрлицом не подтверждена. Финансовая отчётность компании в расчёт не вошла.</p>';
  }
  const record=c.registry_record||{};
  const review=report.identity_review;
  const verified=review?.bound===c.profile.inn;
  const inactive=record.active===false||(verified&&review.active===false);
  const status=(verified&&review.status)||record.status;
  const stamp=verified&&review.status?review.status_date:record.status_date;
  const selected=!report.investment?.memo&&rows(c.years).filter(y=>y.revenue!=null&&Number.isFinite(Number(y.revenue))).sort((a,b)=>b.year-a.year)[0];
  const proof=cite({sources:[...rows(review?.sources),{url:c.registry},{url:c.binding_url},...(c.product_owner?.details?[{url:c.product_owner.details}]:[]),...(c.slides||[]).map(part=>({file:report.name,part,place:'Стр. '+part}))]});
  const related=report.investment?.memo?[]:rows(c.related_entities).filter(x=>x.inn!==report.recipient?.candidate?.inn);
  const deviations=rows(c.rows).filter(x=>x.kind!=='match'&&x.links?.length&&x.slides?.length);
  const title=inactive?'Статус юрлица требует внимания':c.product_owner?'Правообладатель продукта':c.maker?'Разработчик или производитель':'Юрлицо';
  return `<article class="${inactive?'im-alert im-conflict':'im-company'}">
    <h4>${title}</h4>
    <p><strong>${esc(c.company)}</strong> · ИНН ${esc(c.profile.inn)}${c.ogrn?' · ОГРН '+esc(c.ogrn):''}</p>
    ${verified?`<p class="im-note">Сверка с Чеко · ${esc(date(review.checked))}. ${inactive?'Уточните, какая компания продолжает проект.':''}</p>`:''}
    ${status?`<p>${esc(status)}${stamp?' · запись от '+esc(date(stamp)):''}</p>`:''}
    ${c.binding?'<p>'+esc(c.binding)+'</p>':''}${verified&&review.basis&&review.basis!==c.binding?'<p>'+esc(review.basis)+'</p>':''}${proof}
    ${selected?`<p>Выручка за ${esc(selected.year)} г. · ${Number(selected.revenue).toLocaleString('ru-RU')} ₽</p>${cite({sources:[{url:selected.url||c.registry}]})}`:''}
    ${deviations.map(x=>`<p><b>${esc(x.title)}</b>. ${esc(x.deck)}. ${esc(x.external)} ${esc(x.note)}</p>
      ${cite({sources:[...x.links,...x.slides.map(part=>({file:report.name,part,place:'Стр. '+part}))]})}`).join('')}
    ${related.length?`<p>Участники команды также связаны с другими юрлицами. Их финансовые показатели в отчёт не включены.</p>
    ${related.map(x=>`<p>${esc(x.company)} · ИНН ${esc(x.inn)}</p>${cite({sources:[{url:x.url}]})}`).join('')}`:''}
    ${!report.recipient&&(related.length||record.active===false)?'<p><b>До сделки</b> уточните, какое юрлицо привлекает деньги и кому принадлежат права на продукт.</p>':''}
  </article>${recipientSummary(report,cite)}${group}`;
}

function deckNames(report,cite,covered=[],studied=[]){
  const groups=new Map();
  for(const item of rows(report.deck_rivals)){
    if(studied.includes(item.name)||covered.some(s=>s.file===item.file&&s.part===item.part))continue;
    const key=JSON.stringify([item.file,item.part]);
    if(!groups.has(key))groups.set(key,{ref:item,names:[]});
    groups.get(key).names.push(item.name);
  }
  if(!groups.size)return '';
  return '<h4>Кого сравнивает команда</h4>'+Array.from(groups.values()).map(g=>
    `<p>${esc(g.names.join(', '))}</p>${cite({sources:[g.ref]})}`).join('')+
    '<p class="im-note">Названия приведены по документам проекта. Само упоминание не подтверждает прямую конкуренцию.</p>';
}
