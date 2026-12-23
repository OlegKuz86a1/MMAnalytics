import {slideFindings} from './slideFindings.js';
import {companySummary,marketSummary,contracts,supplySummary} from './reportEvidence.js';

function table(head,body){
  return `<table><thead><tr>${head.map(x=>`<th scope="col">${x}</th>`).join('')}</tr></thead>
    <tbody>${body.map(([key,...cells])=>`<tr><th scope="row">${key}</th>${cells.map(c=>`<td>${c}</td>`).join('')}</tr>`).join('')}</tbody></table>`;
}

export function companyMemo(report,cite,{indexHTML,mark,esc,decimal,finance,financeHTML}){
  const m=report.investment;
  const b=m.memo;
  const peer=report.comparison;
  const end=contracts(report.eis_summary);
  const supplies=supplySummary(report,cite);
  const topics=b.chapters.filter(c=>c.id!=='finance');
  const financial=b.chapters.find(c=>c.id==='finance');
  const closing=[['score','Сводная оценка',b.total],['risks','Риски'],['gates','Условия решения'],['questions','Вопросы команде']];
  if(end||supplies)closing.push(['procurement','Закупки и поставки']);
  const subtopics=new Map([['players','Конкуренты'],['ai','ИИ и платформы'],['exit','Выход инвестора']]);
  const index=topics.flatMap(c=>[[c.id,c.title,c.score],...c.lines.filter(x=>subtopics.has(x.topic)).map(x=>[x.topic,subtopics.get(x.topic)]),...(c.id==='market'&&Array.isArray(c.alternatives)&&!c.lines.some(x=>x.topic==='players')?[['players','Конкуренты']]:[]),...(c.id==='business'&&financial?.research_method?[['project-finance',financial.title,financial.score]]:[])]);
  const nav=indexHTML([
    ['Проект',[['top','Сведения о компании'],['position','Вывод по проекту'],['metrics','Показатели'],...(report.visual?[['visual','Данные со слайдов']]:[]),['balance','За и против']]],
    ['Анализ',index],['Решение',closing]
  ],b.automatic);
  const card=x=>`<article>${x.title?`<h4>${esc(x.title)}</h4>`:''}<p>${esc(x.text)}</p>${cite(x)}</article>`;
  const cards=(a)=>a.map(card).join('')||'<p>Недостаточно информации.</p>';
  const people=b.companies.map((c,i)=>[
    esc(c.company)+`<br>ИНН ${esc(c.inn)}${cite({sources:[{url:c.url}]})}`,
    (i?esc(c.status||'Связанная компания'):report.company_check?.maker?'Разработчик или производитель':'Компания проекта'),
    c.people.map(p=>`<b>${esc(p.name)}</b><br>${esc(p.role)}`).join('<br>')||'Нет данных'
  ]);
  const figures=b.accounts.map(a=>[esc(a.year)+cite(a),esc(a.revenue),esc(a.change),esc(a.profit)]);
  const metric=x=>[esc(x.label)+cite(x),esc(x.value),esc(x.reference||'Нет ориентира'),esc(x.context)];
  const specs=block=>'<div class="im-comparison">'+table(block.columns.map(esc),block.rows.map(v=>[
    esc(v.name)+cite(v),...v.values.map(x=>esc(x||'Нет данных'))
  ]))+'</div>';
  const grid=t=>`<p class="im-note">${esc(t.note)}</p>${cite(t)}
    ${specs(t.blocks[0])}
    ${t.insights.map(s=>`<p>${esc(s)}</p>`).join('')}
    ${t.blocks.length>1?`<details class="im-specs"><summary>Все характеристики</summary>${t.blocks.slice(1).map(specs).join('')}</details>`:''}`;
  const line=(x,c)=>subtopics.has(x.topic)?`<article data-im-target="${esc(x.topic)}" tabindex="-1">
    <h4>${esc(x.title)}</h4>${x.topic==='players'&&c.tables?.length?c.tables.map(grid).join(''):`<p>${esc(x.text)}</p>${cite(x)}`}</article>`:card(x);
  const criteria=c=>{
    const checked=c.checks.filter(row=>!row.missing);
    const open=c.research_method||(c.id==='team'&&checked.length>5);
    const missing=c.checks.filter(row=>row.missing);
    const assessment=checked.length?`<details class="im-basis-fold"${open?' open':''}><summary>Критерии и основания оценки</summary>
      ${table(['Критерий','Статус','Основание'],checked.map(x=>[esc(x.label),esc(x.status||(x.text?'Есть данные':'Нет данных')),esc(x.text)+cite(x)]))}
    </details>`:'';
    const gaps=missing.length?`<details class="im-basis-fold"><summary>Недостаточно данных · ${missing.length}</summary>
      ${table(['Критерий','Что уточнить'],missing.map(x=>[esc(x.label),esc(x.text)]))}
    </details>`:'';
    return assessment+gaps;
  };
  const review=c=>`<div class="im-head">
    <h4>${c.id==='finance'?'':`<span>${String(topics.indexOf(c)+1).padStart(2,'0')}</span>`}${esc(c.title)}</h4>${mark(c.score)}
    </div>
    ${c.research_method?`<p class="im-note">${esc(c.research_method)}</p>`:''}
    ${c.why?`<p class="im-note">${esc(c.why)}</p>`:''}
    ${c.lines.length?c.lines.map(x=>line(x,c)).join(''):cards([])}
    ${c.id==='market'?marketSummary(report,cite,true):''}
    ${c.id==='traction'&&b.demand?`<h4>Что подтверждают заказчики</h4>${card(b.demand)}`:''}
    ${criteria(c)}
    ${c.gap?`<p><b>Пробелы в материалах.</b> ${esc(c.gap)}</p>`:''}
    ${c.verdict?`<p><strong>${esc(c.verdict)}</strong></p>${b.automatic?'':cite({sources:c.lines.flatMap(x=>x.sources||[])})}`:''}
    ${c.question?`<p class="im-question">${esc(c.question)}</p>`:''}`;
  const risk=x=>`<article class="im-risk"><h4>${x.level==='high'?'<span class="im-low">Высокий риск</span>':'<span class="im-medium">К проверке</span>'}${esc(x.title)}</h4>
    <p>${esc(x.text)}</p>${x.action?`<p><b>Рекомендация.</b> ${esc(x.action)}</p>`:''}${cite(x)}</article>`;
  return `<div class="invest-memo im-sheet im-company-report">${nav}<div class="im-content">
    <div class="im-lead" data-im-target="top" tabindex="-1">
      <h2>Сведения о компании</h2>
      ${peer?.peerId&&peer.peerLabel?`<a class="btn no-print" href="#project/${encodeURIComponent(peer.peerId)}/report">Открыть отчёт (${esc(peer.peerLabel)})</a>`:''}
      ${companySummary(report,cite)}
      ${report.knowledge_id?`<a class="textlink no-print" href="#library/project/${encodeURIComponent(report.knowledge_id)}">Источники и история выводов</a>`:''}
      ${figures.length?`<h3>Финансовые показатели · ${esc(b.companies[0]?.company)}</h3>
        ${table(['Год','Выручка','За год','Чистая прибыль'],figures)}`:''}
      ${people.length?`<h3>Компании и связанные лица</h3>
        ${table(['Компания','Статус','Руководители и учредители'],people)}
        <p class="im-note">По данным Чеко. В таблице приведены показатели ${report.company_check?.product_owner?'правообладателя':'указанного юрлица'}.</p>`:''}
    </div>
    <section data-im-target="position" tabindex="-1"><h3>Инвестиционная позиция</h3>
      <p><strong>${esc(b.decision)}</strong></p>${card(b.lead)}${(b.corrections||[]).map(card).join('')}
    </section>
    <section data-im-target="metrics" tabindex="-1"><h3>Ключевые показатели</h3>
      ${b.metrics.length?table(['Показатель','Значение','Ориентир','Вывод'],b.metrics.map(metric)):'<p>Нет показателей с источниками.</p>'}
    </section>
    ${slideFindings(report.visual,cite,esc)}
    <section data-im-target="balance" tabindex="-1"><h3>Аргументы за и против вложения</h3>
      <div class="im-reasons"><div><h4>Сильные стороны</h4>${cards(b.strengths)}</div>
      <div><h4>Слабые стороны</h4>${cards(b.weaknesses)}</div></div>
    </section>
    <section class="im-breakdown"><h3>Подробный разбор</h3>
      <p class="im-note">${b.automatic?esc(b.review)+' ':''}${esc(b.method)}</p>
      ${topics.map(c=>`<article class="im-finding" data-im-target="${esc(c.id)}" tabindex="-1">
        ${review(c)}${c.id==='business'&&financial?`<div class="im-finding"${financial.research_method?' data-im-target="project-finance" tabindex="-1"':''}>${review(financial)}</div>
          ${finance?`<details class="im-market-more"><summary>Расчёты и сценарии по документам</summary>${financeHTML(m.finance,cite,m.thesis)}</details>`:''}`:''}
      </article>`).join('')}
    </section>
    <section class="im-total" data-im-target="score" tabindex="-1">
      <div class="im-head"><h3>Сводная оценка проекта</h3>${mark(b.total)}</div>
      ${b.automatic?`<p><b>Оценка бизнеса</b> ${mark(b.business)||'Пока нет оценки'}</p>
        <p class="im-note">${esc(b.business_basis)}</p>
        ${table(['Фактор','Балл','Вес','Основание'],b.factors.map(x=>[esc(x.title),mark(x.score)||'Нет оценки',x.weight+'%',esc(x.why)+cite(x)]))}
        <p>${esc(b.outcome)}</p>`:`${table(['Фактор','Балл','Вес','Вклад'],b.factors.map(x=>[esc(x.title),mark(x.score)||'Нет оценки',x.weight+'%',x.score===null?'':decimal(Number((x.weight*x.score/100).toFixed(2)))]))}
      <p>${b.total===null?'Для общего балла нужны данные по всем шести факторам. ':''}${esc(b.method)}</p>`}
    </section>
    <section data-im-target="risks" tabindex="-1"><h3>Риски и рекомендации</h3>
      ${b.risks.map(risk).join('')||'<p>Недостаточно информации для оценки рисков.</p>'}</section>
    <section data-im-target="gates" tabindex="-1"><h3>Условия для продолжения сделки</h3>
      <p><strong>${esc(b.decision)}</strong></p>
      ${b.gates.length?table(['Критерий','Статус','Следующий шаг'],b.gates.map(x=>[esc(x.title),esc(x.status),esc(x.text)+cite(x)])):''}
    </section>
    <section data-im-target="questions" class="im-ask" tabindex="-1"><h3>Вопросы для встречи</h3>${cards(b.questions)}</section>
    ${end}${supplies&&!end?`<section class="im-procurement" data-im-target="procurement" tabindex="-1"><h3>Закупки и запросы заказчиков</h3>${supplies}</section>`:supplies}
    <button class="im-up no-print" type="button" data-im-jump="top">К началу анализа</button>
  </div></div>`;
}
