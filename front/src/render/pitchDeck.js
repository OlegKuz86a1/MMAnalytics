import {pickerHTML} from './attachments.js';
import {limits,excelHint} from '../api/documents.js';
import { state } from '../state.js';
import { slideImageUrl } from '../api/pitchDeck.js';

export function escapeHtml(value) {
  return String(value ?? '').replace(/[&<>"']/g, char => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
  })[char]);
}

const METRIC_LABELS = {
  signed_contracts: 'Подписанные договоры',
  pipeline: 'На согласовании',
  commission: 'Комиссия платформы',
  equity: 'Доля инвестора',
  gmv: 'Оборот платформы',
  revenue: 'Выручка',
  expenses: 'Расходы',
  ebitda: 'EBITDA',
  net_profit: 'Чистая прибыль',
  market_tam: 'TAM',
  market_sam: 'SAM',
  market_som: 'SOM',
  market_size: 'Объём рынка',
  market_share: 'Доля рынка',
  customer_share: 'Доля клиента',
  growth_rate: 'Темп роста',
  headcount: 'Сотрудники',
  customers: 'Клиенты',
  investment_ask: 'Запрос инвестиций',
  investment_raised: 'Привлечено',
  valuation: 'Оценка',
};

const STATUS_LABELS = {
  fact: { text: 'Факт', cls: 'bg-green-900/[.35] text-green-400' },
  forecast: { text: 'Прогноз', cls: 'bg-primary/[.18] text-primary' },
  target: { text: 'Цель', cls: 'bg-purple-900/[.35] text-purple-400' },
  unknown: { text: 'Не указано', cls: 'bg-[#383838] text-text-secondary' },
};

const SEVERITY = {
  high: { text: 'Высокий', cls: 'bg-[#53252b]' },
  medium: { text: 'Средний', cls: 'bg-[#50391e]' },
  low: { text: 'Низкий', cls: 'bg-[#383838]' },
};

const ENTITY_LABELS = { ogrn: 'ОГРН', inn: 'ИНН', person: 'Люди', organization: 'Организации' };

export function renderSlideLinks(slides = []) {
  return slides.map(n => `
    <button type="button" class="pd-slide-link text-primary hover:underline text-xs" data-slide="${Number(n)}">слайд ${Number(n)}</button>
  `).join(' ');
}

export function renderFlagsHTML(flags = []) {
  if (!flags.length) {
    return '<p class="text-sm text-text-secondary">Правила ничего не отметили. Это не значит, что рисков нет: проверены только извлечённые цифры и текст.</p>';
  }
  return flags.map(flag => {
    const severity = SEVERITY[flag.severity] || SEVERITY.low;
    return `
      <div class="pd-flag text-white rounded-xl p-3 ${severity.cls}">
        <div class="flex items-center justify-between gap-3">
          <strong class="text-sm">${escapeHtml(flag.title)}</strong>
          <span class="text-xs shrink-0">${severity.text}</span>
        </div>
        <p class="text-sm mt-1">${escapeHtml(flag.detail)}</p>
        ${flag.slides?.length ? `<div class="mt-1">${renderSlideLinks(flag.slides)}</div>` : ''}
      </div>
    `;
  }).join('');
}

export function renderFactsHTML(facts = []) {
  if (!facts.length) {
    return '<p class="text-sm text-text-secondary">Числовые показатели не найдены. Просмотрите дек вручную.</p>';
  }
  const rows = [...facts]
    .sort((a, b) => a.slide - b.slide)
    .map(fact => {
      const status = STATUS_LABELS[fact.status] || STATUS_LABELS.unknown;
      const label = METRIC_LABELS[fact.metric] || fact.metric;
      return `
        <tr class="border-t border-card-border ${fact.needs_review ? 'opacity-70' : ''}">
          <td class="py-2 pr-3 text-sm text-text-main">${escapeHtml(label)}${fact.label || fact.entity ? `<div class="text-xs text-text-secondary">${escapeHtml([...new Set([fact.label, fact.entity].filter(v=>v && v!==label))].join(' · '))}</div>` : ''}</td>
          <td class="py-2 pr-3 text-sm font-medium text-text-main whitespace-nowrap">${escapeHtml(`${fact.value_raw} ${fact.unit_raw}`.trim())}</td>
          <td class="py-2 pr-3 text-sm text-text-secondary whitespace-nowrap">${escapeHtml(fact.period_raw || 'не указан')}</td>
          <td class="py-2 pr-3"><span class="px-2 py-0.5 rounded-full text-xs ${status.cls}">${status.text}</span></td>
          <td class="py-2 pr-3 whitespace-nowrap">${renderSlideLinks([fact.slide])}</td>
          <td class="py-2 text-xs ${fact.needs_review ? 'text-amber-400' : 'text-green-400'}">${escapeHtml(fact.review_note || (fact.needs_review ? 'Сверить' : 'Найдено на слайде'))}</td>
        </tr>
      `;
    }).join('');
  return `
    <div class="overflow-x-auto">
      <table class="w-full text-left">
        <thead><tr class="text-xs text-text-secondary">
          <th class="pb-2 font-medium">Показатель</th><th class="pb-2 font-medium">Значение</th><th class="pb-2 font-medium">Период</th>
          <th class="pb-2 font-medium">Статус</th><th class="pb-2 font-medium">Источник</th><th class="pb-2 font-medium">Проверка</th>
        </tr></thead>
        <tbody>${rows}</tbody>
      </table>
    </div>
  `;
}

function renderRegistration(item) {
  if (item.kind !== 'ogrn') return '';
  if (item.checksum_valid !== true) {
    return `<div class="text-xs">${item.checksum_valid === false ? 'Ошибка формата или контрольной цифры' : 'Номер не проверен'}</div>`;
  }
  const ref = item.reference;
  const source = ref && /^https:\/\//i.test(ref.url) ?
    `<div>${escapeHtml(ref.company)} · ИНН ${escapeHtml(ref.inn)}</div>
     <a class="text-xs underline" href="${escapeHtml(ref.url)}" target="_blank" rel="noopener noreferrer">${escapeHtml(ref.source)}</a>
     <span class="text-xs"> · ${escapeHtml(ref.checked_on.split('-').reverse().join('.'))}</span>` :
    '<div class="text-xs">Принадлежность компании не проверена</div>';
  return `<div class="text-xs">Контрольная цифра верна</div>${source}`;
}

export function renderEntitiesHTML(entities = []) {
  if (!entities.length) {
    return '<p class="text-sm text-text-secondary">В тексте дека имена не найдены.</p>';
  }
  return Object.entries(ENTITY_LABELS).map(([kind, title]) => {
    const items = entities.filter(e => e.kind === kind);
    if (!items.length) return '';
    return `
      <div class="mb-3">
        <div class="text-sm font-semibold mb-1">${title} (${items.length})</div>
        <ul class="pd-entities space-y-2" data-kind="${kind}">
          ${items.map(e => `<li>
            <strong>${escapeHtml(e.text)}</strong>
            ${e.role ? `<div class="text-xs">${escapeHtml(e.role)}</div>` : ''}
            ${renderRegistration(e)}
            <div class="flex flex-wrap gap-x-2">${renderSlideLinks(e.slides)}</div>
          </li>`).join('')}
        </ul>
      </div>
    `;
  }).join('');
}

export function renderSlidePreview(analysisId, result, number=state.pitchDeckSlide) {
  if (!number) {
    return '<p class="text-sm text-text-secondary">Нажмите на номер слайда рядом с именем, фактом или флагом.</p>';
  }
  const slide = (result.slides || []).find(s => s.number === number);
  if (!slide?.has_image) {
    return `<p class="text-sm text-text-secondary">Для слайда ${number} нет изображения. Текст слайда:</p>
      <pre class="text-xs text-text-main whitespace-pre-wrap mt-2">${escapeHtml(slide?.text || '')}</pre>`;
  }
  return `
    <div class="text-xs text-text-secondary mb-2">Слайд ${number}</div>
    <img src="${escapeHtml(slideImageUrl(analysisId, number))}" alt="Слайд ${number}" class="w-full rounded-lg border border-card-border" />
  `;
}

export function renderAnalysisHTML(record) {
  const result = record?.result;
  if (!result) return '';
  if (result.report_version >= 2) return renderBrief(record);
  const summary = result.summary;
  return `
    <div class="grid grid-cols-1 xl:grid-cols-3 gap-4 mt-4">
      <div class="xl:col-span-2 space-y-4">
        <section class="bg-card border border-card-border rounded-2xl p-5">
          <div class="flex items-center justify-between gap-3 mb-2">
            <h3 class="font-semibold text-text-main">Краткая сводка</h3>
            <span class="text-xs text-text-secondary">${summary?.generated_by === 'llm' ? 'Составлена моделью' : 'Собрана из фактов'}</span>
          </div>
          <p class="text-sm text-text-main leading-relaxed">${escapeHtml(summary?.text || 'Сводка недоступна')}</p>
          ${summary?.note ? `<p class="text-xs text-amber-400 mt-2">${escapeHtml(summary.note)}</p>` : ''}
          <p class="text-xs text-text-secondary mt-2">Все показатели — заявления компании. Их достоверность здесь не проверялась.</p>
        </section>
        <section class="bg-card border border-card-border rounded-2xl p-5">
          <h3 class="font-semibold text-text-main mb-3">Красные флаги <span class="text-text-secondary font-normal">(${(result.red_flags || []).length})</span></h3>
          <div class="space-y-2">${renderFlagsHTML(result.red_flags)}</div>
        </section>
        <section class="bg-card border border-card-border rounded-2xl p-5">
          <h3 class="font-semibold text-text-main mb-3">Факты <span class="text-text-secondary font-normal">(${(result.facts || []).length})</span></h3>
          ${renderFactsHTML(result.facts)}
        </section>
      </div>
      <div class="space-y-4">
        <section class="bg-card border border-card-border rounded-2xl p-5">
          <h3 class="font-semibold text-text-main mb-3">Исходный слайд</h3>
          <div id="pd-preview">${renderSlidePreview(record.id, result)}</div>
          <dialog id="pd-dialog" aria-label="Исходный слайд" class="rounded-xl p-4">
            <form method="dialog" class="flex justify-end mb-2"><button type="submit" autofocus>Закрыть</button></form>
            <div id="pd-source"></div>
          </dialog>
        </section>
        <section class="bg-card border border-card-border rounded-2xl p-5">
          <h3 class="font-semibold text-text-main mb-3">Упомянутые имена и реквизиты</h3>
          ${renderEntitiesHTML((result.entities||[]).filter(e=>e.kind!=='organization'))}
          <p class="text-xs text-text-secondary">Имена взяты из презентации. Сверьте написание и сокращения с оригиналом.</p>
        </section>
        ${(result.limitations || []).length ? `
          <section class="bg-card border border-card-border rounded-2xl p-5">
            <h3 class="font-semibold text-text-main mb-2">Ограничения</h3>
            ${result.limitations.map(l => `<p class="text-xs text-amber-400 mb-1">${escapeHtml(l)}</p>`).join('')}
          </section>
        ` : ''}
      </div>
    </div>
  `;
}

export function renderProgress(record) {
  if (record.status === 'failed') {
    return `<p class="text-sm text-red-400 mt-2">${escapeHtml(record.error_message || 'Не удалось обработать файл')}</p>`;
  }
  if (['pending','checking'].includes(record.verification_state)) return '<p role="status">Идёт автоматическая сверка с источниками</p>';
  if (record.status === 'done') return '';
  const total = record.total_slides || 0;
  const done = record.done_slides || 0;
  const finishing = total > 0 && done >= total;
  const percent = total ? Math.min(99, Math.max(0, Math.round((done / total) * 100))) : 0;
  return `
    <div class="mt-3">
      <div class="flex justify-between text-xs text-text-secondary mb-1">
        <span>${finishing ? 'Сверяю выводы и собираю отчёт' : total ? `Обработано фрагментов: ${done} из ${total}` : 'Файл в очереди'}</span><span>${percent}%</span>
      </div>
      <progress class="pd-progress" aria-label="Обработка документа" max="100" value="${percent}"></progress>
    </div>
  `;
}

export function renderPitchDeckTab() {
  const model = state.pitchDeckModel;
  const unavailable = model && (!model.available || model.model_installed === false);
  const items = state.pitchDeckList || [];
  const active = state.pitchDeckActive;
  return `
    <div class="max-w-7xl mx-auto slide-up">
      ${active?.result?.report_version >= 2 ? '<details class="pd-switch"><summary>Новый анализ или другой чат</summary>' : ''}
      <h2 class="text-xl font-semibold text-text-main">Анализ входящих документов</h2>
      <p class="text-sm text-text-secondary mt-1">Выберите основной документ стартапа. Остальные файлы дополняют чат и резюме. При автоматической сверке Чеко получает реквизиты юрлица или его название. Exa и Tavily получают запросы по открытым данным сайта. Сам файл остаётся на сервере.</p>

      <div class="bg-card border border-card-border rounded-2xl p-5 mt-4" id="new-documents">
        ${unavailable ? `<p class="text-sm text-amber-400 mb-3">${escapeHtml(model.message || 'Сервис анализа недоступен')}</p>` : ''}
        <p class="text-sm text-text-main">PDF, PPTX, DOCX или XLSX. ${limits}</p>
        <details class="file-limits"><summary>Ограничения для Excel</summary>${excelHint}</details>
        ${pickerHTML('pitchdeck-file')}
        <div class="flex flex-wrap items-center gap-3">
          <button id="pitchdeck-upload" type="button" class="px-4 py-2 rounded-xl bg-primary text-white text-sm font-semibold disabled:opacity-50" ${state.pitchDeckUploading ? 'disabled' : ''}>
            ${state.pitchDeckUploading ? 'Загружаю и читаю документы…' : 'Проанализировать'}
          </button>
        </div>
        ${state.pitchDeckError ? `<p class="text-sm text-red-400 mt-2">${escapeHtml(state.pitchDeckError)}</p>` : ''}
      </div>

      ${items.length ? `
        <div class="bg-card border border-card-border rounded-2xl p-5 mt-4">
          <h3 class="font-semibold text-text-main mb-2">Чаты по документам</h3>
          <div class="divide-y divide-card-border">
            ${items.map(item => `
              <div class="py-2">
                <div class="flex items-center justify-between gap-3">
                  <button type="button" class="pd-open text-sm text-left ${active?.id === item.id ? 'text-primary font-semibold' : 'text-text-main hover:text-primary'}" data-id="${escapeHtml(item.id)}">${escapeHtml(item.filename)}</button>
                  <button type="button" class="pd-delete text-xs text-text-secondary hover:text-red-400 shrink-0" data-id="${escapeHtml(item.id)}">Удалить</button>
                </div>
                ${renderProgress(item)}
              </div>
            `).join('')}
          </div>
        </div>
      ` : ''}

      ${active?.result?.report_version >= 2 ? '</details>' : ''}
      ${active?.result ? '<div class="project-session">Открываю чат…</div>'+renderAnalysisHTML(active) : ''}
    </div>
  `;
}

const TOPIC_LABELS = {
  description: 'Описание проекта', product: 'Продукт', buyers: 'Для кого', business: 'Как зарабатывают', demand: 'Спрос',
  technology: 'Технология и готовность', market: 'Рынок', rivals: 'Конкуренты и альтернативы',
  team: 'Команда', finance: 'Финансовая модель', deal: 'Условия сделки',
};
const primaryKeys = ['description', 'product', 'buyers', 'business', 'demand'];
export function insight(item) {
  return `<article class="pd-claim">
    <strong>${escapeHtml(TOPIC_LABELS[item.section])}</strong>
    <div>${escapeHtml(item.text)} ${renderSlideLinks([item.slide])}
      <details class="pd-proof"><summary>${item.ocr ? 'Распознано с изображения · показать текст' : 'Показать фрагмент'}</summary>
        <blockquote>${escapeHtml(item.evidence)}</blockquote></details>
    </div></article>`;
}

export function keyNumbers(r) {
  const values = (r.highlights || []).map(id => r.facts.find(f => f.id === id)).filter(Boolean);
  if (!values.length) return '';
  return `<section><h3>Ключевые показатели</h3><div class="pd-numbers">${values.map(f => {
    let title = METRIC_LABELS[f.metric];
    if (['market_size','valuation'].includes(f.metric)) title = f.label;
    if (f.metric === 'valuation' && /pre.money/i.test(f.label)) title = 'Оценка до инвестиций';
    if (f.metric === 'valuation' && /post.money/i.test(f.label)) title = 'Оценка после инвестиций';
    if (f.metric === 'growth_rate' && /выручк/i.test(f.label)) title = 'Рост выручки';
    const status = ['investment_ask','equity','valuation'].includes(f.metric) ? 'Условия сделки' :
      ({fact:'По данным компании',forecast:'Прогноз',target:'Цель',unknown:'По презентации'})[f.status];
    return `<div><div class="pd-caption">${escapeHtml(title||f.label)}</div>
       <b>${escapeHtml([f.value_raw, f.unit_raw].join(' '))}</b>
       <div class="pd-caption">${escapeHtml([status,f.period_raw].filter(Boolean).join(' · '))}</div>
       ${renderSlideLinks([f.slide])} ${f.needs_review ? '<small>Сверить со сканом</small>' : ''}</div>`;
  }).join('')}</div></section>`;
}

export function salesTables(checks) {
  if (!checks?.length) return '';
  return `<section><h3>Договоры и согласования</h3>
    <p class="pd-caption">Суммы из презентации. Оплату проверяют по документам.</p>
    ${checks.map(c => `<article class="pd-calc">
      <strong>${escapeHtml(c.title)}</strong> ${renderSlideLinks([c.slide])}
      <p>В презентации указано ${c.approx?'около ':''}${escapeHtml(c.stated)} ${escapeHtml(c.unit)}. Сумма по строкам составляет ${escapeHtml(c.calculated)} ${escapeHtml(c.unit)}.</p>
      <details><summary>Проверить расчёт (${c.rows.length})</summary>
      ${c.rows.map(row => `<div class="pd-line"><span>${escapeHtml(row.name)}</span><b>${escapeHtml(row.value)}</b></div>`).join('')}
      <div class="pd-line"><strong>Итого</strong><strong>${escapeHtml(c.calculated)} ${escapeHtml(c.unit)}</strong></div>
      </details></article>`).join('')}</section>`;
}

export function questions(r) {
  const items = (r.red_flags || []).filter(f=>f.slides?.length).map(f=>({
    question: ({
      ogrn_conflict:'Какой ОГРН нужно указать в документах сделки?',
      column_total:'Какие строки вошли в итоговую сумму и почему итог отличается от суммы строк?',
      forecast_in_past:'Как соотносятся план и фактическая выручка за прошедшие годы?',
      scan_table:'Можно получить исходную финансовую модель с формулами?',
      historical_growth:'Как менялись выручка и количество оплаченных заказов после указанного периода?',
    })[f.rule],slide:f.slides[0],
  })).filter(f=>f.question);
  const seen = new Set();
  return [...items,...r.insights.filter(i=>i.question)].filter(i=>{
    if (seen.has(i.question)) return false;
    seen.add(i.question); return true;
  }).slice(0,6).map(i=>`<li>${escapeHtml(i.question)} ${renderSlideLinks([i.slide])}</li>`).join('');
}

export function reviewFocus(r) {
  const findings = [];
  const signed = (r.checks||[]).find(c=>/подписан|заключ/i.test(c.title));
  if (signed) {
    findings.push([`В презентации указаны подписанные договоры на ${signed.approx?'сумму около ':''}${signed.stated} ${signed.unit}. Для оценки реального спроса сверьте отгрузки, акты и поступления по этим договорам.`, [signed.slide]]);
  }
  const growth = (r.facts||[]).find(f=>r.highlights?.includes(f.id) && f.metric==='growth_rate' && f.period_raw && /выручк/i.test(f.label));
  if (growth && r.red_flags.some(f=>f.rule==='historical_growth' && f.slides.includes(growth.slide))) {
    findings.push([`Заявленный рост выручки за ${growth.period_raw} год — ${growth.value_raw}${growth.unit_raw}. По этому графику нельзя оценить текущий спрос. Сверьте число оплаченных заказов и выручку за последние периоды.`, [growth.slide]]);
  }
  if (!findings.length) return '';
  return `<div class="pd-focus"><strong>Что важно для проверки</strong>${findings.map(([text,slides])=>`<p>${escapeHtml(text)} ${renderSlideLinks(slides)}</p>`).join('')}</div>`;
}

function renderBrief(record) {
  const r = record.reviewed_brief ? {...record.result, insights:record.reviewed_brief} : record.result;
  const primary = primaryKeys.map(key=>r.insights.find(i=>i.section===key)).filter(Boolean);
  const hasDescription=primary.some(i=>i.section==='description');
  const hasProduct=primary.some(i=>i.section==='product');
  const legal=record.verification;
  const overview=primary.map(insight).join('');
  const technical=(r.limitations||[]).filter(x=>!x.startsWith('Автоматически распознан текст на страницах'));
  const failed=(r.slides||[]).filter(s=>s.error || s.skipped).map(s=>s.number);
  const other = r.insights.filter(i=>!primaryKeys.includes(i.section));
  const missing = Object.keys(TOPIC_LABELS).filter(k=>k!=='description' && !r.insights.some(i=>i.section===k));
  const ask = questions(r);
  const entities = r.entities || [];
  const ids = entities.filter(e=>['ogrn','inn'].includes(e.kind));
  const people = entities.filter(e=>e.kind==='person');
  const scans = r.slides.filter(s=>s.ocr_used).length;
  const byInn = [...new Set(ids.map(e=>e.reference?.inn|| (e.kind==='inn'?e.text:'')).filter(v=>/^\d{10,12}$/.test(v)))];
  return `<div class="pd-report">
    <header><h2>${escapeHtml(record.filename)}</h2>
      <p class="pd-caption">${Number(r.slide_count)} фрагментов · ${escapeHtml(r.model)} · ${record.reviewed_brief?"Сводка по основному документу · версия отчёта "+Number(record.brief_version):"Первичный анализ основного документа"}</p>
      ${failed.length ? `<p class="pd-focus">Обработка неполная. Проверьте слайды ${renderSlideLinks(failed)}.</p>` : ''}
      ${scans ? `<p class="pd-caption">С изображений прочитано ${scans} из ${r.slides.length} слайдов. Сверьте таблицы и подписи с оригиналом.</p>` : ''}
    </header>
    <div class="pd-columns">
      <div>
        <section><h3>Краткая сводка</h3><p class="pd-caption">${record.verification || record.auto_enabled?'Заявления авторов документа.':'По заявлениям авторов. Внешняя проверка бизнеса не выполнена.'}</p>
          ${record.verification ? '<button class="pd-jump" type="button">Перейти к расхождениям и источникам ↓</button>':''}
          ${record.verification?.rival_stats?.pages ? `<button class="pd-jump pd-to-rivals" type="button">Конкуренты и аналоги · ${record.verification.competitor.length} ↓</button>` : ''}
          ${legal?.company && record.verification_state!=='review' ? `<p class="pd-caption">${escapeHtml(legal.company)} · ИНН ${escapeHtml(legal.profile.inn)} · ${refLink({url:legal.registry,label:'Чеко'})}</p>` : ''}
          ${!hasDescription && !hasProduct ? '<p class="pd-focus">По слайдам не удалось определить, что предлагает проект.</p>' : ''}
          ${overview}
          ${reviewFocus(r)}
        </section>
        ${renderRivals(record.verification)}
        ${renderVerification(record)}
        ${keyNumbers(r)}
        ${salesTables(r.checks)}
        ${other.length?`<section><h3>Разбор проекта</h3>${other.map(insight).join('')}</section>`:''}
        ${missing.length?`<section><h3>Что осталось без подтверждения</h3><p>${missing.map(k=>TOPIC_LABELS[k]).join(' · ')}</p>
          <p class="pd-caption">Для этих разделов не удалось подобрать надёжный фрагмент. Проверьте оригинал.</p></section>`:''}
      </div>
      <div>
        <section><h3>Красные флаги (${r.red_flags.length})</h3><div class="space-y-2">${renderFlagsHTML(r.red_flags)}</div></section>
        ${ask?`<section><h3>Вопросы основателям</h3><ol>${ask}</ol></section>`:''}
        ${ids.length?`<section><h3>Реквизиты</h3>${renderEntitiesHTML(ids)}
          ${byInn.map(inn=>`<a class="pd-related" href="#history/${inn}">Найти в истории по ИНН ${inn}</a>`).join('')}</section>`:''}
        ${people.length?`<section><details><summary>Люди в презентации · ${people.length}</summary>${renderEntitiesHTML(people)}</details></section>`:''}
      </div>
    </div>
    <section><details class="pd-raw"><summary>Исходные данные и проверка (${r.facts.length})</summary>
    <p class="pd-caption">Все извлечённые значения, включая спорные. Здесь могут встречаться повторы и ошибки.</p>
    ${renderFactsHTML(r.facts)}
    ${technical.length?`<details><summary>Как прочитан документ</summary>${technical.map(t=>`<p>${escapeHtml(t)}</p>`).join('')}</details>`:''}
    </details></section>
    <dialog id="pd-dialog" aria-label="Исходный слайд" class="rounded-xl p-4">
      <form method="dialog" class="flex justify-end mb-2"><button type="submit" autofocus>Закрыть</button></form>
      <div id="pd-source"></div>
    </dialog>
  </div>`;
}

function refLink({url, label}) {
  if (!/^https:\/\/[a-z\d.-]+(?::443)?\//i.test(url || '')) return '';
  return `<a href="${escapeHtml(url)}" target="_blank" rel="noopener noreferrer">${escapeHtml(label)} ↗</a>`;
}

function verificationForm(record) {
  if (!record.verification_enabled) return '';
  const old = record.verification?.profile || {};
  const inns = [...new Set((record.result.entities||[]).filter(e=>e.kind==='inn').map(e=>e.text).filter(x=>/^\d{10}$/.test(x)))];
  const fields = [['inn','ИНН юрлица',inns.length===1 ? inns[0] : ''],['domain','Сайт без https://',''],
    ['ru','Продукт или услуга',''],['en','Название продукта по-английски','']];
  return `<details class="pd-verify-options"><summary>${record.verification ? 'Обновить сверку' : 'Проверить через Чеко и поиск'}</summary>
    <p>Проверьте юрлицо и укажите публичные названия для поиска. Чеко получит ИНН выбранного юрлица и связанных организаций из справочника. Tavily и Exa получат поисковые запросы по сайту и продукту. Файл останется на сервере.</p>
    <form id="pd-verify">${fields.map(([name,label,value])=>`<label>${label}
      <input name="${name}" required maxlength="${name==='inn'?10:110}" ${name==='inn'?'inputmode="numeric" pattern="[0-9]{10}"':''} value="${escapeHtml(old[name]||value)}"></label>`).join('')}
      <button type="submit">Запустить сверку</button>
      <p role="status" aria-live="polite"></p>
    </form></details>`;
}

const OFFER_TYPES = {
  platform: 'Приложение или платформа',
  software: 'Программное решение',
  manufacturer: 'Разработка или производство',
  integrator: 'Интеграция и внедрение',
  delivery: 'Заказ услуги',
  catalog: 'Товар или решение в каталоге',
};

const FIT_AXES = {product:'Характеристики продукта',buyers:'Покупатели',region:'География продаж',business:'Бизнес-модель'};
const FIT_GROUPS = {direct:'Вероятные прямые конкуренты',possible:'Кандидаты на прямую конкуренцию',
  alternative:'Похожие решения',insufficient:'Недостаточно данных о продукте'};

function renderComparison(item, domain) {
  const {axes,reviewed,audited} = item.fit;
  const evidence = (src,label) => src?.quote
    ? `<div>${refLink({...src,label})}<blockquote>${escapeHtml(src.quote)}</blockquote></div>`
    : `<div class="pd-caption">${escapeHtml(label)} · Нет подтверждения</div>`;
  const rows = Object.entries(FIT_AXES).map(([key,title])=>{
    const row = axes[key];
    const reason = {
      duplicate:'В двух источниках повторяется один и тот же текст. Нужен независимый источник.',
      facilities:'Упоминание собственных производственных площадок не определяет круг покупателей.',
      review:'При повторной проверке цитаты не подтвердили совпадение.',
    }[row.reason];
    const matched = row.state==='match';
    const value = matched ? (row.subject?.value || 'Есть совпадение') :
      (row.state==='different'?'Роли различаются':'Совпадение не подтверждено');
    return `<details class="pd-fit-row">
      <summary><span>${title}</span><span class="${matched?'pd-fit-match':'pd-caption'}">${escapeHtml(value)}</span></summary>
      ${reason?`<p>${escapeHtml(reason)}</p>`:''}
      ${row.subject || row.candidate ? `<div class="pd-fit-sources">${evidence(row.subject,domain)}${evidence(row.candidate,item.label)}</div>`
        : '<p>Нет двух сопоставимых цитат. Это не исключает конкуренцию.</p>'}
    </details>`;
  });
  return `<div class="pd-fit">${rows.join('')}
    ${!reviewed ? '<p class="pd-caption">Не удалось сопоставить страницы этой пары с помощью модели.</p>' :
      !audited && item.fit.kind==='possible' ? '<p class="pd-caption">Повторная проверка не завершена.</p>' : ''}
  </div>`;
}

function renderRanked(v,card) {
  const info=v.rival_stats.comparison;
  const items=v.competitor;
  const count = x=>Object.values(x.fit.axes).filter(a=>a.state==='match').length;
  if (!info.reviewed && v.product?.status==='snippet') {
    return `<p class="pd-rival-note">Сайт компании не удалось прочитать напрямую. В поиске нашлись похожие предложения. Выдержки из каталога недостаточно для проверки прямой конкуренции.</p>
      <details class="pd-rival-method"><summary>Предложения для проверки · ${items.length}</summary>
        ${items.map(card).join('')}</details>`;
  }
  const direct=items.filter(x=>x.fit.kind==='direct');
  const groups=Object.entries(FIT_GROUPS).map(([key,title])=>{
    const rows=items.filter(x=>x.fit.kind===key).sort((a,b)=>count(b)-count(a));
    if(!rows.length) return '';
    return `<div class="pd-rival-group"><h4>${title} · ${rows.length}</h4>${rows.map(card).join('')}</div>`;
  });
  const missing = Object.entries(FIT_AXES).filter(([key])=>items.every(x=>x.fit.axes[key].state==='unknown')).map(([,label])=>label.toLowerCase());
  const origin=info.indexed_subject?'Сведения о стартапе взяты из копии сайта в Exa. Проверьте их актуальность. ':'';
  return `<p class="pd-rival-note">${origin}<strong>${direct.length?`Все четыре признака совпали у ${direct.length} из ${items.length}.`:'Прямые конкуренты по четырём признакам пока не подтверждены.'}</strong>
    ${missing.length?`У всех пар остаются вопросы по критериям — ${missing.join(', ')}.`:''}
    Раскройте признак, чтобы сравнить цитаты с двух сайтов.</p>
    ${groups.join('')}
    <p class="pd-caption">Для сравнения изучили страницы сайтов (${Number(info.pages)}). Модель сопоставила ${Number(info.reviewed)} из ${items.length} предложений. Повторно проверили пары компаний (${Number(info.audited)}).
    ${info.unread?'Часть сайтов не ответила.':''}</p>`;
}


export function renderRivals(v) {
  if (!v?.rival_stats?.pages) return '';
  const stats = v.rival_stats;
  const items = v.competitor || [];
  const ranked=stats.comparison && items.length && items.every(x=>x.fit?.axes);
  const showAxes=ranked && (stats.comparison.reviewed || v.product?.status!=='snippet');
  const checked = Math.max(0, Number(stats.pages) - Number(stats.unread || 0));
  const catalogOnly = item => item.role === 'catalog' &&
    (item.label === item.host || !/\b(?:our|we|offers?|manufacturers?)\b|производим|разрабатываем|предлагаем|выпускаем/iu.test(item.quote || '') &&
    !(item.quote?.length >= 100 && item.quote.toLowerCase().includes(item.label.toLowerCase())));
  const secondary = items.filter(catalogOnly);
  const primary = items.filter(x=>!catalogOnly(x));
  const channels = items.filter(x=>x.role==='platform').length;
  const services = items.filter(x=>x.role==='delivery').length;
  const mentioned = items.filter(x=>x.mention);
  const card = item => `<article class="pd-rival">
    <div class="pd-rival-head"><strong>${refLink(item)}</strong>
      ${item.label!==item.host?`<span class="pd-caption">${escapeHtml(item.host)}</span>`:''}</div>
    <p>${showAxes?`Совпадений — ${Object.values(item.fit.axes).filter(row=>row.state==='match').length} из 4 · `:''}${escapeHtml(OFFER_TYPES[item.role] || 'Сходное предложение')}${item.mention ? ' · В презентации '+renderSlideLinks(item.pages) : ''}</p>
    <details class="pd-rival-proof"><summary>Цитата с сайта</summary>
      <p class="pd-caption">${escapeHtml(item.title)}</p><blockquote>${escapeHtml(item.quote)}</blockquote>
    </details>
    ${showAxes?renderComparison(item,v.profile.domain):''}
  </article>`;
  function group(lang, heading) {
    const rows = lang === 'secondary' ? secondary : primary.filter(x=>x.language === lang);
    if (!rows.length) return '';
    return `<div class="pd-rival-group"><h4>${heading} · ${rows.length}</h4>
        ${rows.map(card).join('')}</div>`;
  }
  const received = Object.keys(v.failures || {}).length > 0;
  return `<section class="pd-rivals" id="pd-rivals" aria-labelledby="pd-rival-heading">
    <h3 id="pd-rival-heading">Конкуренты и аналоги · ${items.length}</h3>
    <p>Искали аналоги по направлению <strong>${escapeHtml(v.profile.ru)}</strong>.</p>
    ${channels && services ? `<p>Отдельно показаны приложения и платформы (<strong>${channels}</strong>) и предложения заказать услугу (<strong>${services}</strong>).</p>` : ''}
    ${!ranked && secondary.length ? `<p>Для сравнения отобрано <strong>${primary.length}</strong>. Ещё у <strong>${secondary.length}</strong> сайтов нужно уточнить роль поставщика.</p>` : ''}
    ${mentioned.length ? `<p>В презентации упомянуты ${mentioned.map(x=>escapeHtml(x.label)).join(', ')}.</p>` : ''}
    <p class="pd-caption">Из ${Number(stats.pages)} страниц удалось прочитать ${checked}.
      ${received?'Часть поиска недоступна.':''}
      ${stats.method === 'rules' ? 'Отбор по тексту без проверки моделью.' : 'Модель оценивала сходство предложений.'}</p>
    ${ranked?renderRanked(v,card):items.length ? `<p class="pd-rival-note">На сайтах найдены похожие предложения. Для подтверждения прямой конкуренции сравните покупателей, регионы продаж и условия поставки.</p>
    ${group('ru','Источники на русском')}${group('en','Источники на английском')}
    ${group('secondary','Каталоги · уточнить роль поставщика')}` :
    '<p class="pd-rival-note">На доступных страницах не удалось подтвердить похожие предложения. Конкуренты могут существовать.</p>'}
    <details class="pd-rival-method"><summary>Как отбирали кандидатов</summary>
      <p>Для сравнения использовали страницы с описанием товара или услуги. Проверяли текст на сайте и исключали повторы.</p>
      <p>Страницы без доступного текста (${Number(stats.unread || 0)}) и сайты для итогового отбора (${Number(stats.candidates || 0)}).</p>
      ${ranked?'<p>Прямую конкуренцию предполагаем, когда совпадают задача продукта, покупатели, территория продаж и способ работы. Модель повторно проверяет пары цитат. Это оценка по открытым данным. Условия конкретной сделки могут отличаться.</p><p>Бизнес-модель здесь означает роль поставщика или способ оплаты. Размер комиссии и выручку по продукту мы не оцениваем.</p>':''}
      <p>По одному каталогу нельзя установить, кто выпускает товар. Язык страницы не определяет страну продаж. Порядок в списке не отражает долю рынка.</p>
    </details>
  </section>`;
}

function sources(title,rows,note){
  const date=d=>escapeHtml((d||'').split('-').reverse().join('.'));
  return `<details><summary>${title} · ${rows.length}</summary><p class="pd-caption">${rows.length?note:'Поиск не дал подходящих цитат. Это не доказывает отсутствие данных.'}</p>
    ${rows.map(s=>`<div class="pd-source-card">${refLink(s)}${s.saved_date?' · Проверено ранее, '+date(s.saved_date):''} ${s.selected?' · Источник выбран вручную':''} ${s.mention?' · Упоминается на слайде':''} ${renderSlideLinks(s.pages)}<blockquote>${escapeHtml(s.quote)}</blockquote></div>`).join('')}</details>`;
}

export function marketSources(v){
  if(!v)return '';
  const showMarket=v.profile?.ru||v.market?.length;
  return (showMarket?sources('Источники по рынку',v.market||[],'Периоды и методики оценки могут отличаться. Сверьте цитаты с первоисточниками.'):'')+
    (v.library?.length?sources('База знаний',v.library,'Выпуск продукции и объём продаж могут различаться.'):'');
}

export function renderVerification(record,splitMarket=false) {
  const v=record.verification;
  const busy=['pending','checking'].includes(record.verification_state);
  const message=(record.verification_state==='review' && v ? (record.verification_message||'')+' Ниже показаны результаты прежней проверки, включая ответы поисковиков.' : record.verification_message) || (busy?'Сервер проверяет компанию. Можно закрыть вкладку.':'');
  const current=message?`<p class="pd-focus" role="status">${escapeHtml(message)}</p>`:'';
  const action=record.auto_enabled && !busy ? '<button id="pd-auto" type="button">Сверить автоматически</button><span role="status"></span>':'';
  const form=busy ? '' : action+verificationForm(record);
  if (!v) return form || busy ? `<section class="pd-verify"><h3>Внешняя проверка</h3>${current}${form}</section>` : '';
  const date=d=>escapeHtml((d||'').split('-').reverse().join('.'));
  const tags={review:'Требует проверки',plan:'План и результат',scope:'Уточнить сравнение',match:'Совпало'};
  const finding=(x,manual)=>`<article class="pd-check">
     <small>${escapeHtml(tags[x.kind]||tags.review)} · ${manual?'Ручная проверка от '+date(v.review_date):'Автоматическая сверка'}</small>
     <h4>${escapeHtml(x.title)}</h4><p><strong>В презентации</strong> ${escapeHtml(x.deck)} ${renderSlideLinks(x.slides)}</p>
     <p><strong>При сверке</strong> ${escapeHtml(x.external)}</p>
     <p>${escapeHtml(x.note)}</p><div class="pd-links">${x.links.map(refLink).join('')}</div></article>`;
  const rub=n=>n==null?'—':(n/1000000).toLocaleString('ru-RU',{maximumFractionDigits:3});
  const found=v.attempts.filter(x=>x.status==='ok').length;
  return `<section class="pd-verify" id="pd-verification">
    <h3>Сверка с внешними источниками</h3>${current}
    <p><strong>${escapeHtml(v.company)}</strong> · ИНН ${escapeHtml(v.profile.inn)} · ОГРН ${escapeHtml(v.ogrn)}</p>
    <p class="pd-caption">${refLink({url:v.registry,label:'Чеко'})} · ${date(v.checked)} · ${escapeHtml(v.binding)} ${renderSlideLinks(v.slides)}</p>
    ${v.binding_url && v.binding_url!==v.registry ? `<p>${refLink({url:v.binding_url,label:'Реквизиты на сайте'})}</p>` : ''}
    ${v.product ? `<p>${v.product.status==='snippet'?'Направление поиска по выдержке с сайта':'Продукт по сайту'} · <strong>${escapeHtml(v.product.ru)}</strong> · ${refLink({url:v.product.url,label:'Страница компании'})}</p><blockquote>${escapeHtml((v.product.quote||'').replace(/\.?\s+(Посмотреть|Скачать)(?:\s+Скачать)?$/iu,''))}</blockquote>${v.product.status==='snippet'?`<p class="pd-caption">Сайт не удалось прочитать напрямую. Использована выдержка из поиска ${escapeHtml(({tavily_search:'Tavily',exa_search:'Exa'})[v.product.provider]||'')}. Данные могут устареть.</p>`:''}` : ''}
    ${Object.entries(v.failures||{}).length ? `<p class="pd-caption">Ответы поисковиков · ${Object.entries(v.failures).map(([name,code])=>escapeHtml(name)+' HTTP '+Number(code)).join(' · ')}</p>` : ''}
    ${v.alerts.map(x=>`<p role="status">${escapeHtml(x)}</p>`).join('')}
    ${v.rows.map(x=>finding(x,false)).join('') || '<p>Для автоматической сверки не хватило сопоставимых показателей.</p>'}
    ${v.reviewed.map(x=>finding(x,true)).join('')}
    <details><summary>Выручка и чистая прибыль по Чеко</summary>
      <p class="pd-caption">В млн ₽ за календарный год. Год открывает отчётность ФНС.</p>
      <table><thead><tr><th>Год</th><th>Выручка</th><th>Чистая прибыль</th></tr></thead><tbody>
      ${[...v.years].reverse().map(y=>`<tr><td>${refLink({url:y.url,label:y.year})||Number(y.year)}</td><td>${rub(y.revenue)}</td><td>${rub(y.net_profit)}</td></tr>`).join('')}</tbody></table>
    </details>
    ${v.profile.ru?`<p class="pd-caption">${v.from_cache?'Сохранённый поиск':'Поиск'} по теме «${escapeHtml(v.profile.ru)}» ${v.research_date?' · '+date(v.research_date):''} · успешных запросов ${found} из ${v.attempts.length}</p>`:''}
    ${splitMarket?'':sources('Рынок',v.market,'Цитаты найдены на страницах источников. Периоды и методики могут отличаться.')}
    ${v.rival_stats?.pages || (!v.profile?.ru&&!v.competitor?.length) ? '' : sources('Возможные конкуренты',v.competitor,'Каталоги показывают схожие предложения. Проверьте географию и покупателей.')}
    ${v.previous_sources?.market?.length?sources('Рынок · из прежних проверок',v.previous_sources.market,'При последнем поиске эти цитаты не проверялись повторно.'):''}
    ${v.previous_sources?.competitor?.length?sources('Возможные конкуренты · из прежних проверок',v.previous_sources.competitor,'Эти ссылки сохранились из прошлых проверок. В новый анализ они не входят.'):''}
    ${!splitMarket&&v.library?.length?sources('База знаний',v.library,'Выпуск продукции и объём продаж могут различаться.'):''}
    ${form}</section>`;
}
