import {commercialSummary,supplySummary} from './reportEvidence.js';
import {slideImageUrl} from '../api/pitchDeck.js';

const escape = s => String(s ?? '').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const plurals = new Intl.PluralRules('ru');
function quantity(value, one, few, many) {
  const form = plurals.select(value);
  return escape(value)+' '+(form==='one'?one:form==='few'?few:many);
}
function links(row, report, id) {
  const anchors = row.sources.map(ref => {
    let href;
    if (ref.url) {
      try {
        const url = new URL(ref.url);
        if (!['https:','http:'].includes(url.protocol) || url.username || url.password) return '';
        href = url.href;
      } catch { return ''; }
    } else if (id && ref.file===report.name && report.page_images?.includes(ref.part)) {
      href = slideImageUrl(id,ref.part);
    }
    const label = escape(ref.place);
    return href ? `<a href="${escape(href)}" target="_blank" rel="noopener noreferrer">${label} ↗</a>` : label;
  });
  return `<div class="intel-links">${anchors.join('')}</div>`;
}

const outcomes={
  supported:'Условие описано в документах проекта',
  partial:'Совпала часть требования',
  review:'Проверить оригинал и модель',
  adjacent:'Связь по смежной задаче',
  conflict:'Возможное противоречие'
};

function technicalItem(item, report, id) {
  const s=item.source;
  const place=s.file?s.file+' · '+s.place:s.place;
  return `<div class="tech-source">
    <strong>${escape(item.label)}${item.model?' · '+escape(item.model):''}</strong>
    <blockquote>${escape(s.quote)}</blockquote>
    ${links({sources:[{...s, place}]},report,id)}
    ${s.ocr?'<small>Текст со скана. Проверьте числа на изображении.</small>':''}
    ${s.copy?'<small>Поисковая выдержка. Сверьте с оригиналом.</small>':''}
  </div>`;
}

function technicalProfile(p, report, id) {
  if (!p) return '';
  const c=p.comparison;
  const groups=[['project','Заявлено в проекте'],['line','Другие сведения о линейке компании'],['plan','Планы разработки']];
  const rows=groups.map(([scope,title])=>{
    const list=p.items.filter(x=>x.scope===scope);
    if (!list.length) return '';
    const cards=list.map(item=>technicalItem(item,report,id));
    return `<article><b>${title} · ${list.length}</b>
      ${scope==='line'?'<p class="intel-caption">Связь конкретной модели с проектом нужно проверить.</p>':''}
      ${cards.slice(0,2).join('')}
      ${cards.length>2?`<details><summary>Ещё характеристик · ${cards.length-2}</summary>${cards.slice(2).join('')}</details>`:''}</article>`;
  }).join('');
  return `<section class="technical-profile"><h3>Технический профиль продукта</h3>
    <p class="intel-caption">В профиле учли ${quantity(p.files,'документ','документа','документов')} проекта и ${quantity(p.copies,'выдержку','выдержки','выдержек')} из поиска.
      Всего открыли страниц и файлов компании ${escape(p.read)}.</p>
    ${!p.complete?'<p>Часть источников проверить не удалось.</p>':''}
    ${rows?`<div class="intel-grid">${rows}</div>`:'<p>Недостаточно информации. Добавьте паспорт продукта или протокол испытаний.</p>'}
    ${c?`<p><b>Сверили с профилем ${quantity(c.checked,'условие','условия','условий')} из ${c.total}.</b>
      С характеристиками продукта связали ${quantity(c.linked,'условие','условия','условий')}. Из них по категории продукта ${c.direct}, по смежным заказам ${c.linked-c.direct}.</p>
      <p>Число условий со ссылками на сведения о продукте до и после сверки (${c.baseline} → ${c.baseline+c.added}).
      Профиль полностью подтверждает ${quantity(c.counts.supported||0,'условие','условия','условий')}.</p>
      <p class="intel-caption">Для условий без ответа в документах нашли ещё ${quantity(c.added,'связь','связи','связей')}.
      Связь с характеристикой ещё не гарантирует выполнение условия. Сверка приведена ниже в разделе закупок.</p>
      ${!c.complete?'<p>Сопоставление завершено частично.</p>':''}`:'<p class="intel-caption">Сопоставление с условиями заказчиков недоступно.</p>'}
  </section>`;
}

const makerLabels={
  corroborated:'Название совпало на нескольких сайтах',
  single:'Один открытый источник',
  conflict:'Названия различаются. Сверьте юридическое лицо',
  snippet:'Только поисковая выдержка'
};

function industryOrders(result,report,id){
  if (!result) return '';
  const title='<h3>Дополнительная проверка по 223-ФЗ</h3>';
  if (result.error) return title+'<p>'+escape(result.error)+'</p>';
  const entries=result.entries;
  const rows=entries.map(e=>`<article>
    <small>${e.kind==='product'?'По категории продукта':'Смежная закупка'} · ${escape(e.date)}</small>
    <p><b>${escape(e.buyer_name||e.buyer)}</b></p>
    <blockquote>${escape(e.quote)}</blockquote>
    <p>${e.code?'Обозначение':'Поисковая фраза'} · ${escape(e.via)}</p>
    <p>Поставщик · ${e.inn?escape(e.supplier)+' · ИНН '+escape(e.inn):'не установлен по данным договора'}</p>
    ${links({sources:[{url:e.url,place:'ЕИС № '+e.reg}]},report,id)}</article>`).join('');
  const previous = result.previous_version ? `<p><b>Сравнение с версией ${escape(result.previous_version)}</b><br>Договоры ${result.previous} → ${result.combined}, заказчики ${result.previous_buyers} → ${result.buyers}.</p>
    <p class="intel-caption">Ниже можно сравнить результаты до и после всех дополнительных проверок по 223-ФЗ.</p>` : '';
  return title+previous+`<p>Договоры по категории продукта <b>${result.prior} → ${result.combined}</b>,
    заказчики ${result.buyers_before} → ${result.buyers}. Дополнительно нашли ${quantity(result.related,'смежную закупку','смежные закупки','смежных закупок')}.</p>
    <p class="intel-caption">На ${escape(result.date)} в архиве по 223-ФЗ всего договоров ${Object.values(result.years).reduce((a,b)=>a+b,0).toLocaleString('ru-RU')}.
      ${Object.entries(result.years).map(([y,n])=>n.toLocaleString('ru-RU')+' за '+escape(y)+' год').join(', ')}.
      Дополнительно проверили ${result.checked} из ${result.selected}. Договоры с одним номером учли один раз.
      Архив неполный. Изменение выборки не означает рост спроса.</p>
    ${!result.complete?'<p>Часть договоров не удалось проверить.</p>':''}
    ${rows?`<details class="supplier-study"><summary>Дополнительные договоры · ${entries.length}</summary><div class="intel-grid">${rows}</div></details>`:'<p>Дополнительные заказы не подтверждены.</p>'}`;
}

function buyerReview(data,report,id){
  if(!data) return '';
  const heading='<h3>Проверка со стороны покупателя</h3>';
  if(data.error) return heading+'<p>'+escape(data.error)+'</p>';
  const labels={claim:'Из документа',order:'Договор целиком',repeat:'Повторные договоры',
    requirement:'Требование заказчика',test:'Проверить при сравнении'};
  const evidence=src=>{
    const place=[src.file,src.place||'Открыть источник'].filter(Boolean).join(' · ');
    return `<blockquote>${escape(src.quote)}</blockquote>
      ${links({sources:[{...src,place}]},report,id)}
      ${src.ocr||src.copy?'<small>Сверьте с оригиналом</small>':''}`;
  };
  const entry=item=>`<article>
    <small>${escape(item.role||labels[item.kind])}</small>
    <strong>${escape(item.title)}</strong>
    ${item.refs.map(evidence).join('')}
    <p>${escape(item.text)}</p>
    </article>`;
  const group=(s,i)=>{
    const rows=s.items;
    const visible=i===1 && rows[0]?.kind==='claim'?2:1;
    const rest=rows.slice(visible);
    return `<section class="buyer-part">
      <h4>${escape(s.title)}</h4><p>${escape(s.summary)}</p>
      ${rows.slice(0,visible).map(entry).join('')}
      ${rest.length?`<details><summary>Ещё материалов · ${rest.length}</summary>${rest.map(entry).join('')}</details>`:''}
      <div class="buyer-check"><b>Что проверить</b><p>${escape(s.check)}</p></div></section>`;
  };
  return `<section class="buyer-review">${heading}
    <p class="intel-caption">Поиск от ${escape(data.date)}. Прочитали страниц и документов ${escape(data.pages)}. Запросы с результатом (${escape(data.responses)} из ${escape(data.requests)}).</p>
    ${!data.complete||data.responses<data.requests||!data.requests?'<p>Проверка частичная. Отсутствие сведений не доказывает отсутствие спроса.</p>':''}
    <div class="buyer-columns">${data.sections.map(group).join('')}</div>
  </section>`;
}

function matrixConclusion(c,report,id){
  if(!c) return '';
  const heading='<h3>Заключение по конкурентам</h3>';
  if(c.error) return heading+'<p>'+escape(c.error)+'</p>';
  const evidence=ref=>{
    const s=ref.source;
    const title=[ref.name,ref.role].filter(Boolean).join(' · ');
    const place=[s.file,s.place||'Источник'].filter(Boolean).join(' · ');
    return `<div class="mx-evidence"><b>${escape(title)}</b>
      ${s.model?'<small>'+escape(s.model)+'</small>':''}
      <blockquote>${escape(s.quote)}</blockquote>
      ${links({sources:[{...s,place}]},report,id)}
      ${s.copy?'<small>Поисковая выдержка. Сверьте с оригиналом.</small>':''}
      ${s.ocr?'<small>Проверьте распознанный текст на изображении.</small>':''}</div>`;
  };
  const direct=refs=>{
    const sources=new Map();
    for(const {source:s,name} of refs){
      const key=s.url||JSON.stringify([s.file,s.part]);
      if(!sources.has(key)) sources.set(key,{...s,place:s.file?[s.file,s.place].join(' · '):[name,s.place].filter(Boolean).join(' · ')});
    }
    return links({sources:[...sources.values()]},report,id);
  };
  const finding=(item,j)=>`<article>
    <div class="mx-label">${j+1}. ${escape(item.label)} · ${escape(item.title)}</div>
    <p>${escape(item.finding)}</p>
    ${item.question?'<p><b>Что уточнить</b> · '+escape(item.question)+'</p>':''}
    ${item.review?'<small>Нужна сверка с оригиналом</small>':''}
    ${direct(item.refs)}
    <details><summary>Источники и цитаты · ${item.refs.length}</summary>
      ${item.refs.map(evidence).join('')}</details></article>`;
  const lead=c.lead;
  return `<section class="mx-conclusion">${heading}
    ${lead?`<div class="mx-results"><strong>${escape(lead.meaning)}</strong>
      <p>${escape(lead.test)}</p><small>Основание · ${lead.items.map(i=>i+1).join(', ')}</small>
      ${direct(lead.items.flatMap(i=>c.items[i].refs))}</div>`:''}
    ${!c.complete?'<p>Проверка завершена частично. Непроверенные выводы пропущены.</p>':''}
    ${!c.compared?'<p>Недостаточно проверенных данных для вывода о различиях.</p>':
      !c.directional?'<p>По приведённым данным нельзя установить, кто предлагает лучшие условия.</p>':''}
    <div class="mx-findings">${c.items.map(finding).join('')}</div>
    <p class="intel-caption">Сравнение основано на заявлениях участников и материалах матрицы. Статус конкурента оценивается отдельно.</p>
    </section>`;
}

function competitorMatrix(m,report,id) {
  if(!m) return '';
  const heading='<h3>Сравнительная матрица конкурентов</h3>';
  if(m.error) return heading+'<p>'+escape(m.error)+'</p>';
  const cell=item=>{
    if(!item) return '<span class="mx-empty">Нет сведений</span>';
    const s=item.source;
    const label=[s.model,s.scope==='line'?'Линейка':null,s.copy?'Поисковая выдержка':null,s.ocr?'Сверить со сканом':null].filter(Boolean).join(' · ');
    const place=[s.file,s.place||'Источник'].filter(Boolean).join(' · ');
    const quote=s.quote===item.value?'':'<details><summary>Цитата</summary>'+escape(s.quote)+'</details>';
    const badge=item.found?'<b class="mx-found">Найдено дополнительно</b>':'';
    const page=s.page?'<small>'+escape(s.page)+'</small>':'';
    return badge+page+(label?'<small>'+escape(label)+'</small>':'')+escape(item.value)+quote+
      links({sources:[{...s,place}]},report,id);
  };
  const panels=m.tables.map(t=>{
    const title=t.kind==='offers'?'Предложения компаний':'Характеристики отдельных изделий';
    return `<h4>${title}</h4>
      <p class="intel-caption">${t.kind==='offers'?'В каждой строке показано, что именно заявляют участники. Условия и территории могут различаться.':'Сопоставьте назначение и комплектацию. Параметры из закупки описывают требования заказчика. Совпадение отдельных значений не доказывает взаимозаменяемость.'}</p>
      <div class="mx-scroll" role="region" aria-label="${title}" tabindex="0">
      <table><thead><tr><th scope="col">Критерий</th>${t.columns.map(c=>`<th scope="col">${escape(c.title)}<small>${escape(c.role)}</small></th>`).join('')}</tr></thead>
      <tbody>${t.rows.map(r=>`<tr><th scope="row">${escape(r.title)}</th>${r.cells.map(c=>'<td>'+cell(c)+'</td>').join('')}</tr>`).join('')}</tbody></table></div>
      ${t.alternatives?.length?`<details><summary>Другие условия по тем же обозначениям · ${t.alternatives.length}</summary>
        <p>Показаны отдельно. Условия другой закупки или исполнения могут отличаться.</p>
        ${t.alternatives.map(a=>`<article><b>${escape(a.code)} · ${escape(a.title)}</b> ${cell(a)}</article>`).join('')}</details>`:''}`;
  }).join('');
  const x=m.search;
  const summary=x?`<div class="mx-results">
    <strong>Новые значения после дополнительного поиска (${escape(x.added)})</strong>
    <p>Строки с данными проекта и альтернативы до и после поиска (${escape(x.before.comparable)} → ${escape(x.after.comparable)}).
    Новых строк для сравнения ${escape(x.promoted)}.</p>
    <small>${escape(x.date)} изучили страницы и документы (${escape(x.pages)}). Сведения поставщиков требуют проверки.</small>
    ${!x.complete?'<p>Часть данных проверить не удалось.</p>':''}
    ${x.requests&&!x.responses?'<p>Поисковые сервисы не вернули результатов.</p>':''}
    </div>`:'';
  return `${matrixConclusion(m.conclusion,report,id)}<section class="competitor-matrix">${heading}
    ${summary}${m.search_error?'<p>'+escape(m.search_error)+'</p>':''}
    ${!m.complete?'<p>Проверка завершена частично. Показаны только строки с подтверждёнными источниками.</p>':''}
    ${m.count?`<p><b>Данные по обеим сторонам есть в ${escape(m.comparable)} из ${escape(m.count)} строк.</b>
    Пробел означает, что в источниках нет подтверждения. Статус конкурента оценивается отдельно.</p>`:'<p>Недостаточно данных для общей таблицы.</p>'}
    ${m.project_gaps.length?'<p><b>Что уточнить у проекта</b> · '+escape(m.project_gaps.join(' · '))+'</p>':''}
    ${panels}
    ${m.gaps.length?`<details><summary>Другие факты проекта без пары для сравнения · ${m.gaps.length}</summary>${m.gaps.map(g=>'<article><b>'+escape(g.title)+'</b><div>'+cell(g.cell)+'</div></article>').join('')}</details>`:''}
    ${m.left_out.length?'<p class="intel-caption">Не хватило сопоставимых данных у следующих компаний · '+escape(m.left_out.join(', '))+'</p>':''}
    </section>`;
}

function compareProducts(p,report,id){
  if (!p) return '';
  const heading='<h3>Сравнение с продуктом проекта</h3>';
  if (p.error) return heading+'<p>'+escape(p.error)+'</p>';
  function evidence(item){
    return '<div class="intel-grid"><article><b>'+escape(item.project.relation)+'</b>'+
      technicalItem(item.project,report,id)+'</article><article><b>Внешний источник</b><blockquote>'+
      escape(item.other.quote)+'</blockquote>'+links({sources:[item.other]},report,id)+'</article></div>';
  }
  const specs=p.specs.map(s=>`<details class="supplier-study">
    <summary><b>${escape([s.code,...s.names].join(' · '))}</b> · ${escape(s.conclusion)} · совпало ${s.common} из ${s.rows.length}</summary>
    <p>${escape(s.rows[0].project.model||s.rows[0].project.relation)} ↔ ${escape(s.code)}</p>
    <div style="overflow:auto"><table style="text-align:left;width:100%;border-spacing:0.7em"><thead><tr>
      <th>Параметр</th><th>Проект или линейка</th><th>Другая сторона</th><th>Совпадение</th></tr></thead>
      <tbody>${s.rows.map(r=>`<tr><th scope="row">${escape(r.field)}</th><td>${escape(r.left)}</td>
        <td>${escape(r.right)}</td><td>${escape(r.common||'Значения различаются')}</td></tr>`).join('')}</tbody></table></div>
    <p>${escape(s.limits.join(' '))}</p>
    <details><summary>Сверить с источниками</summary>
      ${[...new Map(s.rows.map(r=>[r.project.source.quote,r])).values()].map(evidence).join('')}</details></details>`).join('');
  const hits=p.offers.filter(o=>o.match);
  const firms=hits.map(o=>`<details class="supplier-study">
    <summary><b>${escape(o.name)}</b> · ${escape(o.match.axis)} · ${o.verified?'Прямой конкурент':o.match.strong?'Общая функция':'Частичное сходство'}</summary>
    <p>${escape(o.title)}. ${escape(o.reason)}</p>${evidence(o.match)}</details>`).join('');
  const leads=(p.candidates||[]).map(k=>`<article><b>${escape(k.name)} · ${escape(k.code)}</b>
    <p>${escape(k.reason)}</p></article>`).join('');
  const weak=p.offers.filter(o=>!o.match&&o.category==='direct');
  const graph=(p.links||[]).map(g=>`<details class="supplier-study">
    <summary><b>${escape(g.code)}</b> Договоры (${g.contracts}), заказчики (${g.buyers}), известные поставщики (${g.suppliers})</summary>
    ${g.origins.length?links({sources:g.origins.map(a=>({url:a.url,place:a.name+' · '+(a.basis==='order'?'назван в договоре':'по каталогам')+' · '+a.reg}))},report,id):'<p>Связь с производителем требует проверки.</p>'}
    <div class="intel-grid">${g.examples.map(e=>`<article><b>${escape(e.buyer)}</b>
    <p>Поставщик по договору · ${e.inn?escape(e.seller+' · ИНН '+e.inn):'нет сведений'}</p>
    <blockquote>${escape(e.quote)}</blockquote>${links({sources:[{url:e.url,place:e.date+' · ЕИС № '+e.reg}]},report,id)}
    </article>`).join('')}</div></details>`).join('');
  return heading+`<p>Прямых конкурентов по рыночным данным · ${p.prior}. Из них совпадение функции подтверждено у ${p.direct.length}${p.direct.length?' — '+escape(p.direct.join(', ')):''}.</p>
    ${p.complete?'':'<p>Сравнение функций завершено частично.</p>'}
    ${weak.length?'<p>Нужна дополнительная техническая проверка · '+escape(weak.map(x=>x.name).join(', '))+'</p>':''}
    <p class="intel-caption">Предложений в проверке · ${p.offers.length}. Сравнение учитывает доступные цитаты. Совпадение функции или параметра не гарантирует полной замены.</p>
    ${firms||'<p>Общую функцию по двум описаниям подтвердить не удалось.</p>'}
    ${leads?'<h4>Кого проверить по совпадениям характеристик</h4><p>Совпали минимум два параметра. Подтвердите возможность замены и связь марки с юридическим лицом.</p><div class="intel-grid">'+leads+'</div>':''}
    ${specs?'<h4>Характеристики изделий из закупок</h4>'+specs:''}
    ${p.links===null?'<p>База связей временно недоступна.</p>':''}
    ${graph?'<details><summary>Связи изделий, изготовителей, заказчиков и поставщиков</summary><p>Все упоминания обозначения в архиве. Сюда могут входить услуги, запчасти и другие комплектации. Эти числа не входят в оценку спроса. Показаны до трёх примеров из позиций договоров.</p>'+graph+'</details>':''}`;
}

function makerPanel(result,report,id){
  if (!result) return '';
  const title='<h3>Производители и разработчики по данным закупок</h3>';
  if (result.error) return title+'<p>'+escape(result.error)+'</p>';
  if (!result.total) return title+'<p>В проверенных позициях и приложениях нет подходящих обозначений для поиска производителя.</p>';
  const rows=result.items.map(g=>{
    const names=g.makers.map(x=>escape(x.name)).join(' / ');
    const proof=g.makers.map(m=>`<article>
      <b>${escape(m.role)} · ${escape(m.name)}</b>
      <p>${makerLabels[m.status]} · сайтов ${m.sites}</p>
      ${m.registration?.length?`<p><b>Заказчик прямо указал название и роль в договоре</b></p>
      ${links({sources:g.refs.filter(r=>m.registration.includes(r.reg)&&r.url===r.card).map(r=>({url:r.card,place:'ЕИС № '+r.reg}))},report,id)}`:''}
      ${m.known?'<p>Совпадение по названию в исследовании · '+escape(m.known)+'</p>':''}
      ${m.proof.map(p=>`<blockquote>${escape(p.quote)}</blockquote>
        ${p.role?`<blockquote>${escape(p.role)}</blockquote>`:''}
        ${links({sources:[{url:p.url,place:(p.copy?'Поисковая выдержка · ':'Страница источника · ')+p.name}]},report,id)}`).join('')}
    </article>`).join('');
    const leads=(g.unverified||[]).map(x=>`<blockquote>${escape(x.quote)}</blockquote>
      ${links({sources:[{url:x.url,place:(x.copy?'Поисковая выдержка · ':'Страница · ')+x.site}]},report,id)}`).join('');
    const catalogue=(g.catalogues||[]).map(c=>`<p>Обозначение найдено на сайте «${escape(c.name)}». Роль компании нужно проверить.</p>
      <blockquote>${escape(c.quote)}</blockquote>${links({sources:[{url:c.url,place:'Страница с обозначением'}]},report,id)}`).join('');
    const orders=g.refs.map(r=>`<p>${escape(r.law)}-ФЗ · ${escape(r.place)}${r.equivalent?' · Допускается эквивалент':''}</p>
      <blockquote>${escape(r.quote)}</blockquote>
      ${links({sources:[{url:r.card,place:'ЕИС № '+r.reg},...(r.card!==r.url?[{url:r.url,place:'Приложение к закупке'}]:[])]},report,id)}`).join('');
    return `<details class="supplier-study"><summary><b>${escape(g.code)}</b> · ${names||'Недостаточно данных'} · ${g.related?'Смежная закупка':'По категории продукта'}</summary>
      <div class="intel-grid"><article><b>Что указал заказчик</b>${orders}${catalogue}</article>${proof||`<article>Изготовителя подтвердить не удалось.${leads?'<p>Источники для проверки обозначения</p>'+leads:''}</article>`}</div>
    </details>`;
  }).join('');
  return title+`<p>Проверили ${result.items.length} из ${result.total} обозначений.
      Для ${result.items.filter(g=>g.makers.some(m=>m.status==='corroborated')).length} из них название совпало на нескольких сайтах.</p>
    <p class="intel-caption">В закупках встречаются марки и названия программ. Изготовитель может отличаться от продавца.
      Указание модели не доказывает поставку именно этой версии или прямую конкуренцию.</p>
    ${!result.complete?'<p>Проверена часть данных. Поиск ограничен девятью обозначениями на отчёт.</p>':''}
    ${!result.queries||result.failures===result.queries?'<p>Поисковые сервисы недоступны. Проверьте подключение.</p>':''}
    ${rows}`;
}

export function claimCheck(data,report,id){
  if (!data?.items?.length) return '';
  const groups = Object.entries(data.labels || {}).map(([status,label])=>{
    const rows = (data.items || []).filter(x=>x.status===status);
    if (!rows.length) return '';
    return `<details class="claim-group" ${status==='insufficient'?'':'open'}>
      <summary>${escape(label)} · ${rows.length}</summary>
      ${rows.map(item=>{
        const refs=item.refs.map(s=>({...s,place:s.file && s.file!==report.name?s.file+' · '+s.place:s.place}));
        return `<article>
          <strong>${escape(item.claim)}</strong>
          <p>${escape(item.reason)}</p>
          ${item.question?'<p class="claim-next">'+escape(item.question)+'</p>':''}
          ${refs[0]?.ocr?'<small>Текст со скана. Сверьте с оригиналом.</small>':''}
          ${links({sources:refs},report,id)}
          <details class="claim-proof"><summary>Показать основания</summary>
          ${refs.map(s=>`<blockquote><small>${escape(s.place)}</small>${escape(s.quote)}</blockquote>`).join('')}
          </details>
        </article>`;
      }).join('')}
    </details>`;
  }).join('');
  return `<section class="project-intelligence claim-check">
    <h3>Сверка заявлений</h3>${groups}
  </section>`;
}

function comparisonHTML(report,id){
  const c=report.comparison;
  const cite=row=>links(row,report,id);
  const peer=c.peerId && c.peerLabel?
    `<a class="btn no-print" href="#project/${encodeURIComponent(c.peerId)}/report">Открыть отчёт (${escape(c.peerLabel)})</a>`:'';
  const review=row=>row.review?`<p class="intel-check"><b>Проверка.</b> ${escape(row.review)}</p>`:'';
  const grid=table=>`<div class="compare-scroll"><table>${table.map((row,i)=>
    '<tr>'+row.map((v,j)=>i&&j?`<td>${escape(v)}</td>`:`<th>${escape(v)}</th>`).join('')+'</tr>').join('')}</table></div>`;
  return `<section class="project-intelligence model-comparison">
    <div class="spread"><h2>Заключение · ${escape(c.label)}</h2>${peer}</div>
    <p>${escape(c.method)}</p>
    <div class="compare-scroll"><table><thead><tr><th>Модель</th><th>Ответы по документу</th><th>Разбор</th><th>Сверка</th><th>Проверено заявлений</th></tr></thead>
    <tbody>${c.metrics.map(row=>'<tr>'+row.map(v=>'<td>'+escape(v)+'</td>').join('')+'</tr>').join('')}</tbody></table></div>
    <p class="intel-caption">${escape(c.note)}</p>
    ${c.audit.map(row=>`<div class="intel-check"><b>${escape(row.topic)}</b><p>${escape(row.text)}</p>${cite(row)}</div>`).join('')}
    <h3>Выводы модели</h3><div class="intel-grid">${c.memo.map(row=>
      `<article><h4>${escape(row.topic)}</h4><p>${escape(row.text)}</p>${review(row)}${cite(row)}</article>`).join('')}</div>
    ${commercialSummary(report,cite,false)}
    <h3>${report.intelligence?.commercial?'Исходное сравнение модели':'Конкуренты и альтернативы'} · ${c.rivals.length}</h3>
    <div class="intel-grid">${c.rivals.map(row=>
      `<article><h4>${escape(row.company)}</h4><b>${escape(row.product)}</b><span>${escape(row.category)}</span><p>${escape(row.reason)}</p>${review(row)}${cite(row)}</article>`).join('')}</div>
    <h3>Графики и таблицы презентации</h3>
    ${c.visuals.map(page=>`<section><h4>${page.tables.length?'Таблица':'Графики'} · слайд ${escape(page.part)}</h4>${cite(page)}
      ${page.tables.map(grid).join('')}
      <div class="intel-grid">${page.panels.map(p=>`<article><b>${escape(p.position)}</b><p>${escape(p.observation)}</p>
        <small>${escape(p.axes)}</small><p class="intel-caption">${escape(p.limit)}</p></article>`).join('')}</div></section>`).join('')}
    <p class="intel-caption">Цены и свойства из таблицы указали авторы презентации. Сверяйте значения с оригиналом и предложениями поставщиков.</p>
    ${supplySummary(report,cite)}
    </section>`;
}

export function intelligenceHTML(report,id,archiveBatches) {
  const data = report?.intelligence;
  const profile=technicalProfile(data?.technical_profile,report,id);
  const claims=claimCheck(report?.claim_check,report,id);
  if (report?.comparison) return comparisonHTML(report,id)+claims;
  if (!data?.topic) return claims+profile+(data?.issue ? '<p>'+escape(data.issue)+'</p>' : '');
  const c=data.collection;
  const count = data.rivals.filter(item=>item.probable).length;
  function figure(m) {
    return `<article>
      <div class="intel-caption">${escape(m.context)}</div>
      <h4>${escape(m.title)}</h4><strong>${escape(m.label)}</strong>
      ${m.forecast?`<p>${escape(m.forecast)}</p>`:''}
      <p>${escape(m.note)}</p>
      ${m.breakdown?`<details><summary>Исходные данные</summary>${m.breakdown.map(v=>`<div>${escape(v)}</div>`).join('')}</details>`:''}
      ${links(m,report,id)}
    </article>`;
  }
  const study = data.diligence;
  const outside = data.outside;
  const split = data.classification;
  function marketContracts(m) {
    if (!m) return '';
    const title = '<h3>Спрос по данным ЕИС</h3>'+(data.eis_223&&!data.eis_223.error?'<p class="intel-caption">Основная выборка до дополнительной проверки по 223-ФЗ. Общий итог приведён выше.</p>':'');
    if (m.error) return title+'<p>'+escape(m.error)+'</p>';
    function reversePanel() {
      const r=m.reverse;
      if (!r) return '';
      const title='<h4>Обратный поиск по техническому профилю</h4>';
      if (r.error) return title+'<p>'+escape(r.error)+'</p>';
      const b=r.before;
      const orders=m.entries.filter(e=>e.probe);
      const direct=r.direct.map(d=>{
        const refs=[{url:d.url,place:'Реквизиты'},{url:d.proof,place:'Продукт конкурента'},
          ...m.entries.filter(e=>d.orders.includes(e.reg)).map(e=>({url:e.url,place:'ЕИС № '+e.reg}))];
        return `<p><b>${escape(d.name)}</b> · ИНН ${escape(d.inn)}</p>${links({sources:refs},report,id)}`;
      }).join('');
      return title+`<p>Из найденных совпадений дополнительно проверили ${r.checked} из ${r.selected}. Договоры по категории продукта <b>${b.contracts} → ${m.contracts}</b>,
        заказчики ${b.buyers} → ${m.buyers}, смежные закупки ${b.related} → ${m.related}.</p>
        <p>Число поставщиков по категории с известным ИНН до и после проверки (${r.suppliers_before} → ${r.suppliers_before+r.new_suppliers.length}).
        Среди поставщиков нашли ${quantity(r.direct.length,'прямого конкурента','прямых конкурентов','прямых конкурентов')}.</p>
        ${direct||'<p class="intel-caption">Не нашли совпадений по ИНН с проверенными прямыми конкурентами. Поставщиком может быть посредник.</p>'}
        ${r.catalogue.map(x=>`<article><b>${escape(x.code)} · ${escape(x.name)}</b>
          <p>Совпало обозначение модели. По нему нельзя установить продавца или подтвердить всю комплектацию.</p>
          <blockquote>${escape(x.quote)}</blockquote><blockquote>${escape(x.source)}</blockquote>
          ${links({sources:[{url:x.url,place:'ЕИС № '+x.reg},{url:x.reference,place:'Описание у компании'}]},report,id)}</article>`).join('')}
        ${r.fallback?'<p>Модель не предложила запросов. Использовали слова из документов проекта.</p>':''}
        ${r.unlinked?`<p>Исключено после проверки связи с профилем · ${r.unlinked}.</p>`:''}
        ${r.batches!==m.batches?'<p>Между проверками архив обновился. Часть изменений может объясняться новыми публикациями.</p>':''}
        ${r.capped?'<small>Проверена часть совпадений. Приоритет получили разные заказчики и технические признаки.</small>':''}
        ${orders.length?`<details class="supplier-study"><summary>Что добавил технический профиль · ${orders.length}</summary>
          ${orders.map(e=>`<p><b>${e.kind==='product'?'По категории продукта':'Смежная закупка'}</b> · ${escape(e.buyer_name||e.buyer)} · ${escape(e.date)}</p>
          <blockquote>${escape(e.quote)}</blockquote>
          <p>Запрос «${escape(e.probe.phrase)}» · ${escape(e.supplier||'Поставщик не установлен')}</p>
          ${links({sources:[{url:e.url,place:'ЕИС № '+e.reg}]},report,id)}
          ${Object.keys(e.probe.markers).map(n=>{
            const item=data.technical_profile?.items[n-1];
            if (!item) return '';
            return `<small>Совпало написание · ${escape(e.probe.markers[n].join(', '))}. ${escape(item.relation)}. Нужна проверка параметра.</small>
              ${links({sources:[item.source]},report,id)}`;
          }).join('')}`).join('')}</details>`:''}
        <details class="supplier-study"><summary>По каким характеристикам искали · запросов ${r.queries.length}</summary>
        <p>Запросы служат для поиска. Совпадение слов не подтверждает соответствие условиям договора.</p>
        ${r.queries.some(q=>!q.anchor)?`<p>Запросы без надёжной связи с цитатой · ${escape(r.queries.filter(q=>!q.anchor).map(q=>q.phrase).join(' · '))}. Не учитывались в выводах.</p>`:''}
        ${[...new Set(r.queries.map(q=>q.anchor).filter(Boolean))].map(n=>{
          const item=data.technical_profile?.items[n-1];
          return item?`<b>${escape(item.relation)}</b> · ${escape(r.queries.filter(q=>q.anchor===n).map(q=>q.phrase).join(' · '))}
            ${technicalItem(item,report,id)}`:'';
        }).join('')}</details>`;
    }
    function fitPanel() {
      const stats=m.fit||{counts:{},total:data.technical_profile?.comparison?.total||0,checked:0,complete:false};
      if (!m.fit&&!data.technical_profile?.comparison) return '';
      const records=m.entries.flatMap(row=>(row.spec?.facts||[]).filter(f=>f.fit||f.profile_check).map(f=>({row,f,
        fit:f.fit||{status:'unchecked',label:'Документы не проверены'}})));
      const order=['conflict','supported','partial','review','adjacent','missing','unchecked'];
      records.sort((a,b)=>Number(b.row.kind==='product')-Number(a.row.kind==='product')||
        Number(!!b.f.profile_ref)-Number(!!a.f.profile_ref)||order.indexOf(a.fit.status)-order.indexOf(b.fit.status));
      const cards=records.map(({row,f,fit},idx)=>{
        const source=fit.source;
        const ref=data.technical_profile?.items[f.profile_ref-1];
        const spec=row.spec;
        const title=String(f.quote).replace(/^\s*[|\s]+/,'').replace(/\s*\|+\s*/g,' · ');
        return `<details class="supplier-study eis-pair" ${idx===0?'open':''}>
          <summary><b>${escape(ref?outcomes[f.profile_check]:fit.label)}</b>${row.kind==='product'?'':' · Смежная закупка'} · ${escape(title.slice(0,104))}${title.length>104?'…':''}</summary>
          <div class="intel-grid"><article>
            <b>Требование заказчика</b>
            <span class="intel-caption">${escape(row.buyer_name)} · ${row.kind==='product'?'по категории продукта':'смежная закупка'}</span>
            <blockquote>${escape(f.quote)}</blockquote>
            <small>${escape(f.place)}${spec.member?' · '+escape(spec.member):''}</small>
            ${links({sources:[{url:spec.url,place:spec.name},{url:row.url,place:'ЕИС № '+row.reg}]},report,id)}
          </article><article>
            ${ref?`<b>Из технического профиля · ${escape(ref.relation)}</b>
              ${technicalItem(ref,report,id)}
              ${(f.profile_notes||[]).map(note=>`<p>${escape(note)}</p>`).join('')}
              <small>${escape(outcomes[f.profile_check])}</small>`:''}
            <b>Материалы проекта · ${escape(fit.label)}</b>
            ${source?`<blockquote>${escape(source.quote)}</blockquote>
              ${links({sources:[{...source,place:source.file+' · '+source.place}]},report,id)}
              ${source.comparison?'<small>На странице сравниваются разные продукты. Проверьте столбец и модель изделия.</small>':''}
              ${source.ocr?'<small>Текст распознан с изображения. Сверьте подписи и значения в оригинале.</small>':''}`
              :`<p>${fit.status==='unchecked'?'Проверить этот пункт не удалось.':'В просмотренных фрагментах подтверждения нет.'}</p>`}
            ${f.profile_exclusion?`<p>${escape(f.profile_exclusion)}</p>`:''}
            ${fit.question?`<p><b>${row.kind==='product'?'Что спросить у команды':'Если проект берёт на себя смежную поставку или услугу'}</b> ${escape(fit.question)}</p>`:''}
          </article></div>
        </details>`;
      });
      const n=stats.counts;
      const verified=records.filter(x=>x.fit.status!=='unchecked');
      const direct=verified.filter(x=>x.row.kind==='product').length;
      return `<section class="eis-check"><h4>Требования заказчиков и продукт стартапа</h4>
        <p>Проверили ${quantity(stats.checked,'условие','условия','условий')} из ${stats.total}. Из них по категории продукта ${direct}, по смежным закупкам ${verified.length-direct}.</p>
        ${!direct&&verified.length?'<p><b>Все проверенные условия относятся к смежным закупкам.</b> По ним нельзя оценить соответствие самого продукта.</p>':''}
        <p>Использовали только документы проекта. Полностью подтвердили ${quantity(n.supported||0,'условие','условия','условий')}, частично ${n.partial||0}.
        Без подтверждения осталось ${n.missing||0}. Совпала только задача (${n.adjacent||0}).
        Отдельно нужно сверить ${quantity((n.review||0)+(n.conflict||0),'условие','условия','условий')}.</p>
        <p class="intel-caption">В выборке до 16 условий. Смежные закупки показывают задачи покупателей. Пригодность продукта для всего договора требует отдельной проверки.</p>
        ${!stats.complete?'<p>Сравнение выполнено частично.</p>':''}
        ${cards.slice(0,3).join('')}
        ${cards.length>3?`<details class="supplier-study"><summary>Ещё условий · ${cards.length-3}</summary>${cards.slice(3).join('')}</details>`:''}
      </section>`;
    }
    function specification(row) {
      const spec=row.spec;
      if (!spec) return row.spec_unavailable?'<small>'+escape(row.spec_reason||'Техническое задание не удалось прочитать.')+'</small>':'';
      return `<details class="supplier-study"><summary>Техническое задание · выдержек ${spec.facts.length}</summary>
        <p>${escape(spec.origin)} № ${escape(spec.number)}</p>
        ${spec.member?`<p>В архиве · ${escape(spec.member)}</p>`:''}
        ${spec.facts.map(f=>`<p><b>${escape(f.label)}</b> · ${escape(f.place)}</p><blockquote>${escape(f.quote)}</blockquote>${f.warning?`<p><b>${escape(f.warning)}</b></p>`:''}`).join('')}
        ${spec.facts.length?'':'<p>Проверенных выдержек нет.</p>'}
        ${links({sources:[{url:spec.url,place:spec.name}]},report,id)}</details>`;
    }
    function card(row) {
      return `<article>
        <div class="intel-caption">${escape(row.date)} · ${escape(row.law)}-ФЗ · регион ${escape(row.region)}</div>
        ${row.probe?`<small>Из технического профиля · запрос «${escape(row.probe.phrase)}»</small>`:''}
        <b>${escape(row.quote)}</b>
        ${row.subject && row.subject!==row.quote?`<p>${escape(row.subject)}</p>`:''}
        <dl><dt>Заказчик</dt><dd>${escape(row.buyer_name)} · ИНН ${escape(row.buyer)}</dd>
        <dt>Поставщик</dt><dd>${row.inn?escape(row.supplier)+' · ИНН '+escape(row.inn):'Юрлицо не установлено'}${row.own?' · сам проект':''}</dd>
        ${row.amount?`<dt>Весь договор</dt><dd>${escape(row.amount)}</dd>`:''}</dl>
        ${row.multiple?'<small>В договоре несколько позиций. Цена показана за весь заказ.</small>':''}
        ${row.prior?'<small>Уже есть в сверке по ИНН.</small>':''}
        ${links({sources:[{url:row.url,place:'ЕИС № '+row.reg}]},report,id)}${specification(row)}</article>`;
    }
    const items = kind=>m.entries.filter(x=>x.kind===kind).map(card).join('');
    return title+`<p>${escape(m.conclusion)}</p>
      <div class="intel-grid">
       <article><span>Договоры по категории продукта</span><h4>${m.contracts}</h4>
        <small>Дополнительно к поиску по ИНН · ${m.new}</small></article>
       <article><span>Заказчики</span><h4>${m.buyers}</h4>
        <small>С несколькими договорами · ${m.repeat}</small></article>
       <article><span>Кандидаты в конкуренты</span><h4>${m.suppliers.filter(x=>x.kind==='product').length}</h4>
        <small>Отдельно по смежным заказам · ${m.suppliers.filter(x=>x.kind==='related').length}</small></article>
      </div>
      ${m.contracts&&!m.suppliers.some(x=>x.kind==='product')?'<p>По закупкам продукта не удалось установить сторонних поставщиков среди юрлиц.</p>':''}
      <p class="intel-caption">Договоры в выборке (${m.total.toLocaleString('ru-RU')}) ${m.start?'с '+escape(m.start):'за последние 730 дней'}. Регионов с договорами ${m.represented??m.regions.length}. Дат публикаций ${m.days.length}. Проверка от ${escape(m.as_of)}.</p>
      ${reversePanel()}
      ${m.before?`<h4>Сравнение с версией ${m.before.version}</h4>
        <p>Договоры по категории продукта ${m.before.contracts} → ${m.contracts}, заказчики ${m.before.buyers} → ${m.buyers}, смежные закупки ${m.before.related} → ${m.related}.</p>
        <p>В подборку по продукту впервые включили ${quantity(m.before.added,'договор','договора','договоров')}. Из прошлой подборки не вошло ${m.before.left}.</p>
        <p>Проверенные договоры ${m.before.checked} → ${m.checked}. Технические задания с выдержками ${m.before.specs} → ${m.specs?.analyzed??0}.</p>
        ${m.before.files_read!=null?`<p>Прочитанные файлы ${m.before.files_read} → ${m.specs?.read??0}. Условия, которые удалось сопоставить, ${m.before.compared} → ${m.fit?.checked??0}.</p>`:''}
        <p class="intel-caption">Изменения результатов проверки не показывают рост или снижение спроса.</p>`:''}
      ${m.annual?`<div class="intel-grid">${m.annual.map(y=>`<article><b>${escape(y.year)} год. Договоров в базе ${y.contracts.toLocaleString('ru-RU')}</b><p>Регионов с договорами ${y.regions}. Дат публикаций ${y.days}.</p></article>`).join('')}</div>
        <p class="intel-caption">Архив ЕИС · обработано наборов ${m.batches.toLocaleString('ru-RU')} из ${m.expected.toLocaleString('ru-RU')}. Каждый набор охватывает один регион, день и закон. По неполным данным нельзя оценивать рост спроса.</p>`:''}
      ${archiveBatches>m.batches?`<p>После отчёта база пополнилась. Сейчас обработано наборов · ${archiveBatches.toLocaleString('ru-RU')}. Для повторного поиска откройте «Исследование» → «Обновить проверку конкурентов».</p>`:''}
      ${m.specs?`<h4>Технические задания</h4>
        <p>Для проверки приложений отобрали ${quantity(m.specs.attempted,'договор','договора','договоров')}.
        Прочитали ${quantity(m.specs.read,'файл','файла','файлов')}. Технические задания с выдержками (${m.specs.analyzed}).</p>
        <p class="intel-caption">${m.specs.complete?'':'Проверка завершена частично. '}Цитаты и файлы есть в карточках закупок. Требования из извещения могли измениться при подписании договора.</p>`:''}
      ${fitPanel()}
      <details class="supplier-study"><summary>Границы поиска и запросы</summary>
        <p>Даты публикаций в ЕИС (${escape(m.days.join(', '))}). Коды регионов (${escape(m.regions.join(', '))}).
        Наборы данных по дате, региону и закону (${m.batches}). Законы (${escape(m.laws.join(', '))}).</p>
        <p>Искали в предмете закупки, позициях и классификаторе продукции. Всего запросов ${m.phrases.length}.</p>
        ${m.matched_terms?.length?`<p>Слова в выбранных закупках · ${escape(m.matched_terms.join(' · '))}.</p>`:''}
        <p>Совпадений по словам ${m.hits}${m.reverse?.queries?" за два прохода, возможны повторы":""}. Модель проверила ${m.checked}. При чтении документов пропустили ${m.skipped}.</p>
      </details>
      ${m.hits>m.checked||m.capped?'<p>Сверили часть совпадений. В итог вошли только проверенные записи.</p>':''}
      ${m.incomplete?'<p>Модель не завершила часть проверок. Результат неполный.</p>':''}
      ${m.mentions?.length?`<h4>Совпадения с названиями из сравнения</h4>
        ${m.mentions.map(x=>`<p><b>${escape(x.name)}</b> · ${escape(x.date)}. Поставщик по договору · ${escape(x.supplier||'не установлен')}.</p>
        ${links({sources:[{url:x.url,place:'ЕИС № '+x.reg}]},report,id)}`).join('')}`:''}
      ${m.suppliers.length?`<h4>Кого проверить по закупкам</h4>
        ${m.suppliers.map(x=>`<p><b>${escape(x.name)}</b> · ИНН ${escape(x.inn)} ·
          ${x.kind==='product'?'кандидат в конкуренты':'поставщик по смежной закупке'} · договоров ${x.count}
          ${x.known?' · уже в исследовании — '+escape(x.known):''}</p>
          ${links({sources:[{url:x.url,place:'ЕИС № '+x.reg}]},report,id)}`).join('')}`:''}
      ${m.contracts?`<details open><summary>Закупки по категории продукта · ${m.contracts}</summary><div class="intel-grid">${items('product')}</div></details>`:''}
      ${m.related?`<details><summary>Смежные закупки · ${m.related}</summary>
       <p>Не включены в число договоров по продукту.</p><div class="intel-grid">${items('related')}</div></details>`:''}
      <p class="intel-caption">Выборка частичная. Договор подтверждает заказ. Исполнение, роль производителя и прямую конкуренцию нужно проверить отдельно.</p>`;
  }
  function procurement(p) {
    if (!p) return '';
    const status={verified:'Сверено с ЕИС',pointer:'Только Чеко',review:'Расхождение или неполные данные',
      unavailable:'Ошибка проверки в ЕИС',absent:'ЕИС не вернула документы'};
    const records=p.items.map(item=>`<article>
      <div class="intel-caption">${escape(status[item.status])} · ${escape(item.date)} · ${escape(item.law)}-ФЗ</div>
      <b>${escape(item.name)} · ИНН ${escape(item.inn)}</b>
      ${item.amount?`<strong>${escape(item.amount)}</strong>`:''}
      ${item.revisions?`<small>Редакция № ${escape(item.version)} · версий в ЕИС ${escape(item.revisions)}</small>`:''}
      <p>${escape(item.product||'Предмет контракта нужно уточнить')}</p>
      <p class="intel-caption">Заказчик · ИНН ${escape(item.buyer)}<br>
      ${item.related?'Есть совпадение по словам. Сверьте спецификацию.':'Связь с продуктом проекта не установлена.'}</p>
      ${links({sources:[{url:item.url,place:'Карточка ЕИС № '+item.reg}]},report,id)}</article>`).join('');
    return `<h3>Госзакупки · сверка с ЕИС</h3>
      <p>${escape(p.message)}</p>
      ${p.eligible!=null?`<p class="intel-caption">Дата проверки · ${escape(p.checked)}. Установили юрлица для ${p.people.filter(x=>x.name!=='Компания проекта').length} из ${p.eligible} кандидатов.</p>`:''}
      ${p.verified?`<p>Совпадений по ключевым словам продукта · ${p.items.filter(x=>x.status==='verified'&&x.related).length} из ${p.verified}. Для вывода о спросе нужна проверка предмета поставки.</p>
        <p class="intel-caption">За последние два года заключено · ${p.items.filter(x=>x.status==='verified'&&x.recent).length} из ${p.verified} проверенных контрактов.</p>`:''}
      ${p.people.length?`<details><summary>Организации с проверенным ИНН · ${p.people.length}</summary>
        ${links({sources:p.people.map(v=>({url:v.url,place:v.company+' · '+v.inn}))},report,id)}</details>`:''}
      ${records?`<details><summary>Контракты и ссылки на ЕИС · ${p.items.length}</summary><div class="intel-grid">${records}</div></details>`
        :p.people.length?'<p>Подходящих записей Чеко не нашли. Это не исключает другие контракты.</p>':''}
      <p class="intel-caption">${escape(p.note)}</p>`;
  }
  const primary = data.rivals.filter(x=>!x.secondary);
  const rest = data.rivals.filter(x=>x.secondary);
  function findings(row){
    const info=row.study;
    if(!info)return '';
    const topics={product:'Продукт',buyers:'Покупатели',deployment:'Внедрения и применение',
      business:'Условия поставки',region:'География продаж'};
    const parts=Object.entries(topics).map(([key,title])=>{
      const fact=info.findings[key];
      const ref=fact?links({sources:[{url:fact.url,place:fact.rechecked?'Цитата повторно найдена на странице':fact.prior?'Источник первичной сверки':'Источник'}]},report,id):'';
      return `<div><b>${title}</b><p>${fact?escape(fact.quote):'При углублённой проверке отдельную цитату не нашли.'}</p>${ref}</div>`;
    }).join('');
    return `<details class="supplier-study"><summary>Что сообщает поставщик · ${info.pages} стр.</summary>
      ${parts}
      ${info.urls.length?`<details><summary>Изученные страницы</summary>${links({sources:info.urls.map((url,i)=>({url,place:'Стр. '+(i+1)}))},report,id)}</details>`:''}</details>`;
  }
  function comparison(row) {
    const labels = {product:'Продукт',buyers:'Покупатели',region:'География',business:'Модель продаж'};
    const state=row.probable?'Вероятный прямой конкурент':row.secondary?'Первичный отбор':'Кандидат для проверки';
    const f=row.study?.findings;
    const orders=data.market_contracts?.mentions?.filter(x=>x.domain===row.domain);
    return `<article>
      <div class="intel-caption">${escape(row.category_label || state)}</div>
      <h4>${escape(row.name)}</h4><p>${escape(row.detail)}</p>
      ${orders?.length?`<p><b>Название упомянуто в ЕИС</b></p>
       ${orders.map(x=>`<p>${escape(x.quote)}</p>${links({sources:[{url:x.url,place:'ЕИС № '+x.reg}]},report,id)}`).join('')}`:''}
      ${row.reason?`<p><b>Основание.</b> ${escape(row.reason)}</p>`:''}
      ${row.category_ref?`<details class="supplier-study"><summary>Цитата поставщика</summary>
        <p>${escape(row.category_ref.quote)}</p>${links({sources:[{url:row.category_ref.url,place:'Перейти к цитируемой странице'}]},report,id)}</details>`:''}
      <dl>${Object.entries(labels).map(([k,label])=>
        `<dt>${label}</dt><dd>${escape(row.values[k] || 'Нужно уточнить')}</dd>`).join('')}</dl>
      ${f?.deployment?`<div class="intel-caption">Есть описание применения у поставщика</div>`:''}
      <p class="intel-caption">${escape(row.basis)}. ${row.reason?'':escape(row.gap)}</p>
      ${row.external?.length?`<details class="supplier-study"><summary>Упоминания в сторонних источниках · ${row.external.length}</summary>
        ${row.external.map(ref=>`<div><p>${escape(ref.quote)}</p>${links({sources:[ref]},report,id)}</div>`).join('')}
      </details>`:''}
      ${findings(row)}
      ${Object.keys(row.proof||{}).length?`<details><summary>На чём основано сравнение</summary>${Object.entries(row.proof).map(([k,a])=>`<p><b>${labels[k]} · стр. ${escape(a.part)}</b><br>${escape(a.quote)}</p>${a.url?links({sources:[{url:a.url,place:'Открыть источник'}]},report,id):''}`).join("")}</details>`:""}
      ${links(row,report,id)}</article>`;
  }
  return claims+`<section class="project-intelligence">
    <h2>Рынок и прямые конкуренты</h2>
    ${data.issue?`<p>${escape(data.issue)}</p>`:""}
    ${data.anchor?`<p>Продукт определён по презентации. Юридические и финансовые сведения проверяются отдельно.</p><details><summary>Основание для поиска</summary><p>${escape(data.anchor.quote)}</p>${links({sources:[data.anchor]},report,id)}</details>`:""}
    ${c?`<p class="intel-caption">Автоматический поиск от ${escape(c.checked)}. Нашли ${quantity(c.read,"страницу","страницы","страниц")} с данными, использовали ${quantity(c.archived,"источник","источника","источников")} из архива. ${c.added==null?"Отраслевая база недоступна.":"В базу добавили "+quantity(c.added,"фрагмент","фрагмента","фрагментов")+"."}</p>`:""}
    <p class="intel-caption">${escape(data.topic)}${data.checked?' · Сверка отраслевых источников '+escape(data.checked):''} · Внешние оценки требуют проверки</p>
    <div class="intel-grid">${(data.metrics.length?data.metrics:data.additional).map(figure).join('')}</div>
    ${!data.metrics.length&&!data.additional.length?'<p>Недостаточно информации для оценки объёма рынка.</p>':''}
    ${data.metrics.length&&data.additional.length?`<details><summary>Дополнительные показатели из поиска · ${data.additional.length}</summary><div class="intel-grid">${data.additional.map(figure).join('')}</div></details>`:''}
    ${profile}
    ${buyerReview(data.buyer_review,report,id)}
    ${competitorMatrix(data.competitor_matrix,report,id)}
    ${compareProducts(data.product_comparison,report,id)}
    ${industryOrders(data.eis_223,report,id)}
    ${makerPanel(data.eis_makers,report,id)}
    ${marketContracts(data.market_contracts)}
    ${data.outside_error?`<p>${escape(data.outside_error)}</p>`:''}
    ${outside?`<h3>Что добавил поиск по сторонним источникам</h3>
      <p>Проверили ${quantity(outside.pages,"страницу","страницы","страниц")}. До поиска в списке было поставщиков ${outside.before}, после поиска ${outside.after}.
      ${split?'':`Вероятных прямых конкурентов было ${outside.prior}, стало ${outside.now}.`}</p>
      <p class="intel-caption">Цитаты из источников (${outside.sources}). Упоминание в каталоге или обзоре само по себе не подтверждает поставку.</p>
      ${outside.added?`<p>Новые кандидаты · ${data.rivals.filter(x=>x.from_outside).map(x=>escape(x.name)).join(', ')}</p>`:''}
      ${outside.ok<outside.queries?'<p>Часть поисковых запросов не дала ответа.</p>':''}`:''}
    ${split?`<h3>Сравнение предложений</h3>
      <p>В списке ${quantity(split.total,"кандидат","кандидата","кандидатов")}. По прежним правилам вероятных прямых конкурентов было ${split.previous}.
      По новым правилам удалось определить категорию для ${split.total-split.unresolved} из них.</p>
      <div class="intel-grid">${split.groups.map(g=>`<article><b>${escape(g.title)} · ${g.count}</b>
        <p class="intel-caption">${escape(g.rule)}</p></article>`).join('')}</div>`:
      `<h3>Вероятные прямые конкуренты · ${count}</h3>
      ${count?'':'<p>Пока нет подтверждения по всем четырём признакам.</p>'}`}
    ${data.study_error?`<p>${escape(data.study_error)}</p>`:''}
    ${study?`<p class="intel-caption">Углублённая проверка от ${escape(study.checked)}. В выборке ${quantity(study.total,'сайт','сайта','сайтов')}.
      Прочитали ${quantity(study.pages,'страницу','страницы','страниц')}, нашли ${quantity(study.cases,'пример','примера','примеров')} применения.</p>
      ${study.assessed<study.total?`<p>Для полной сверки не хватило данных по ${study.total-study.assessed} из ${study.total} сайтов.</p>`:''}
      <p class="intel-caption">Цитаты отражают заявления поставщиков. Сверьте результат и условия с заказчиком.</p>`:''}
    ${split?split.groups.filter(g=>g.count).map(g=>`<h3>${escape(g.title)}</h3>
      <div class="intel-grid">${data.rivals.filter(x=>x.category===g.key).map(comparison).join('')}</div>`).join('')+
      (split.unresolved?`<details><summary>Недостаточно данных для сравнения · ${split.unresolved}</summary>
       <div class="intel-grid">${data.rivals.filter(x=>!x.category).map(comparison).join('')}</div></details>`:''):
      `<div class="intel-grid">${primary.map(comparison).join('')}</div>
      ${rest.length?`<details><summary>Другие проверенные сайты · ${rest.length}</summary><div class="intel-grid">${rest.map(comparison).join('')}</div></details>`:''}`}
    ${procurement(data.procurement)}
    <p class="intel-check"><strong>Что проверить перед решением</strong><br>${escape(data.check)}</p>
  </section>`;
}
