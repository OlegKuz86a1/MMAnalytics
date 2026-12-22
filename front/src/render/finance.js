// Display stored evidence and scenarios. Never infer prices or silently add up
// amounts from different periods, companies, or scenarios in the client.
const esc = s => String(s ?? '').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const rows = items => Array.isArray(items) ? items.filter(x=>x && typeof x==='object') : [];
const statuses = new Map([
  ['reported', ['По документу','neutral']],
  ['calculated', ['Расчёт','neutral']],
  ['forecast', ['Прогноз','warning']],
  ['assumption', ['Допущение','warning']],
  ['missing', ['Нет данных','muted']],
  ['conflict', ['Расхождение','conflict']],
  ['review', ['Нужна проверка','warning']]
]);

const status = item => statuses.has(item.status) ? item.status : 'review';
const shown = block => block.conclusion || block.question || rows(block.items).length;
const cases = f => rows(f?.scenarios).filter(row => row.condition || row.result || row.check);

export function hasFinance(f) {
  return Boolean(f && (f.summary || rows(f.blocks).some(shown) || cases(f).length));
}

function counters(blocks) {
  const counts = new Map();
  for (const block of blocks) {
    for (const row of rows(block.items)) {
      const key=status(row);
      counts.set(key,(counts.get(key)||0)+1);
    }
  }
  if(!counts.size)return '';
  return `<ul class="im-fin-stats" aria-label="Количество финансовых показателей по статусам">
    ${[...statuses].filter(([key])=>counts.has(key)).map(([key,[label,tone]])=>
      `<li class="im-tone-${tone}"><b>${counts.get(key)}</b> ${label}</li>`
    ).join('')}</ul>`;
}

// The project overview stays useful even before the full report is built.
export function financeOverview(id,report,stale) {
  const memo=report.investment;
  const f=memo?.finance;
  const text=stale ? 'Материалы изменились. Обновите отчёт, чтобы сверить финансовые показатели.' :
    f?.summary || memo?.thesis || 'Финансовый разбор доступен в отчёте.';
  const questions=stale?[]:rows(f?.blocks).filter(block=>block.question);
  return `<div class="invest-memo im-fin-preview">
    <h3>Финансы и сценарии</h3>
    <p>${esc(text)}</p>
    ${stale?'':counters(rows(f?.blocks))}
    ${questions.length?`<h4>Что уточнить у команды</h4>
      <ul class="venture-concerns">${questions.map(block=>`<li>${esc(block.question)}</li>`).join('')}</ul>`:''}
    <p class="im-note">В этой версии учтены финансовые данные из документов. Для проверки рынка и конкурентов подготовьте полный отчёт.</p>
    <a class="btn" href="#project/${encodeURIComponent(id)}/report">Открыть отчёт</a>
  </div>`;
}

function valueRow(row,cite) {
  const [label,tone]=statuses.get(status(row));
  return `<tr>
    <th scope="row">${esc(row.label)}</th>
    <td>${row.status==='missing'?'':`<strong>${esc(row.value)}</strong>`}<span class="im-fin-state im-tone-${tone}">${label}</span></td>
    <td>${esc(row.detail)}${cite(row)}</td>
  </tr>`;
}

function financialBlock(block,index,cite) {
  const entries=rows(block.items);
  return `<div class="im-fin-block">
    <div class="im-fin-heading">
      <h4><span>${String(index+1).padStart(2,'0')}</span>${esc(block.title)}</h4>
      ${block.conclusion?`<p>${esc(block.conclusion)}</p>`:''}
      ${cite(block)}
    </div>
    ${entries.length?`<table aria-label="${esc(block.title)}">
      <thead><tr><th scope="col">Показатель</th><th scope="col">Значение и статус</th><th scope="col">Основание и ограничения</th></tr></thead>
      <tbody>${entries.map(item=>valueRow(item,cite)).join('')}</tbody>
    </table>`:''}
    ${block.question?`<p class="im-fin-question"><b>Вопрос команде.</b> ${esc(block.question)}</p>`:''}
  </div>`;
}

function scenarios(items,cite) {
  if(!items.length)return '';
  const line=(label,text)=>text?`<div><dt>${label}</dt><dd>${esc(text)}</dd></div>`:'';
  return `<div class="im-scenarios">
    <h4>Сценарии инвестирования</h4>
    <p class="im-note">Показан возможный результат при каждом условии. Сверьте исходные данные перед расчётом доходности.</p>
    ${items.map(row=>`<article>
      <h5>${esc(row.title)}</h5>
      <dl>${line('Условие',row.condition)}${line('Результат',row.result)}${line('Что проверить',row.check)}</dl>
      ${cite(row)}
    </article>`).join('')}
  </div>`;
}

export function financeHTML(f,cite,lead) {
  const blocks=rows(f.blocks).filter(shown);
  const summary=(!blocks.length&&!cases(f).length)||f.summary!==lead ? f.summary : '';
  return `<section class="im-finance" data-im-target="finance" tabindex="-1">
    <div class="im-analysis-title"><h3>Финансы и сценарии</h3>
      <button class="no-print" type="button" data-im-jump="top">К началу ↑</button>
    </div>
    ${summary?`<p class="im-fin-summary">${esc(summary)}</p>`:''}
    ${counters(blocks)}
    ${f.method?`<p class="im-note">${esc(f.method)}</p>`:''}
    ${blocks.map((b,i)=>financialBlock(b,i,cite)).join('')}
    ${scenarios(cases(f),cite)}
    <button class="im-up no-print" type="button" data-im-jump="top">К началу заключения ↑</button>
  </section>`;
}
