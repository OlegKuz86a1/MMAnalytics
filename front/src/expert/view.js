import icons from '../../../prototype/assets/icons.json';
import {documents, escape, sourceIds, topics, verdicts, versionNames} from './report.js';

const icon = (id, size = 18) => `<svg aria-hidden="true" focusable="false" width="${size}" height="${size}" viewBox="0 0 256 256" fill="currentColor">${icons[id]}</svg>`;
const brand = `<span class="logo inline"><svg width="33" height="32" viewBox="0 0 36 32" fill="currentColor" aria-hidden="true"><path d="M1 27V12L9 4v23zM13 27V12l8-8v23zM25 27V12l8-8v23z"/><path opacity=".6" d="M9 4l4 4v13l-4-4zm12 0 4 4v13l-4-4z"/></svg>MacroMind</span>`;
const theme = `<button class="soft theme" data-action="theme" role="switch" aria-label="Тёмная тема">${icon('moon', 20)}${icon('sun', 20)}<span></span></button>`;
const print = `<button class="btn" data-action="print" title="Открыть печать и выбрать «Сохранить как PDF»">${icon('download-simple')}Сохранить PDF</button>`;

export function welcome() {
  return `<div class="welcome">
    <header class="spread">${brand}${theme}</header>
    <main>
      <section>
        <div class="pretitle">Демонстрация для экспертов</div>
        <h1 tabindex="-1">Как проверить сделку перед инвесткомитетом</h1>
        <p>Покупатель принял партию датчиков. Есть ли доказательства оплаты? Сравните выводы аналитика до и после получения выписки.</p>
        <div class="cluster">
          <button class="btn primary" data-action="enter">Открыть демо ${icon('caret-right')}</button>
          <span class="small">Без регистрации</span>
        </div>
        <div id="notice" role="alert"></div>
      </section>
      <figure class="specimen">
        <figcaption class="spread">${icon('file-text', 22)}Заявка команды <span>12.12.2026</span></figcaption>
        <blockquote>«В 2026 году покупатель <strong>принял и оплатил</strong> 10 приборов ММ-10 по договору Д-17»</blockquote>
        <dl>
          <div><dt>Поставщик</dt><dd>Контур-Пример 17</dd></div>
          <div><dt>Покупатель</dt><dd>Учебная лаборатория Л-17</dd></div>
          <div><dt>Сумма</dt><dd>1 200 000 ₽</dd></div>
        </dl>
      </figure>
    </main>
    <footer>Учебный пример. Все компании, суммы и документы вымышлены.</footer>
  </div>`;
}

function source(id, full = false) {
  const {title, date, short} = documents[id];
  const text = full
    ? `${icon('file-pdf', 20)}<span>${title}<span class="sub">${date}</span></span>`
    : short;
  return `<a href="/api/demo/documents/${id}" target="_blank" rel="noopener noreferrer" class="${full ? 'doc-link' : 'proof-link'}" aria-label="${title}, PDF в новой вкладке">${text}${icon('arrow-square-out', 15)}</a>`;
}

function files(version) {
  return `<nav aria-label="Документы версии ${version}">${sourceIds(version).map(id => source(id, true)).join('')}</nav>`;
}

function itemRow(item) {
  const verdict = verdicts[item.status];
  return `<tr>
    <th scope="row">${topics[item.key]}
      <span class="assessment ${item.status}">${icon(verdict.icon)}${verdict.label}</span>
    </th>
    <td class="statement">${escape(item.text)}</td>
    <td class="sources">${item.sources.map(id => source(id)).join('') || 'Нет источников'}</td>
  </tr>`;
}

function findings({version, request, items}) {
  return `<section class="findings">
    <h2 class="paper">Договор Д-17. Версия ${version}. ${versionNames[version - 1]}</h2>
    <table aria-label="Выводы по документам">
      <thead><tr><th>Что проверяли</th><th>Вывод</th><th>Источник</th></tr></thead>
      <tbody>${items.map(itemRow).join('')}</tbody>
    </table>
    ${request ? `<div class="request">${icon('chat-text', 23)}<div><h2>Следующее действие</h2><p>${escape(request)}</p></div></div>` : ''}
    <div class="paper"><h3>Документы</h3>${sourceIds(version).map(id => `<p>${documents[id].title}, ${documents[id].date} г., стр. 1.</p>`).join(' ')}</div>
  </section>`;
}

function runPanel(session, live) {
  if (session.status === 'done') {
    return `<div class="spread run-panel">
      <div><h2>${live ? 'Результат проверки' : 'Проверка завершена'}</h2><p>Модель ${escape(session.model)}</p></div>
      <button class="btn" data-action="switch">${live ? 'К учебному примеру' : 'Открыть результат'}</button>
    </div>`;
  }
  if (!session.liveEnabled) return '';
  const label = {
    idle: 'Проверьте обе версии на GPU. В сеансе доступен один запуск.',
    starting: 'Запускаем проверку обеих версий…',
    queued: 'Проверка в очереди. Заключение появится здесь автоматически.',
    running: 'Модель проверяет документы. Пока можно изучить учебный пример.',
    failed: 'Сервер не завершил проверку. Учебный пример по-прежнему доступен.'
  }[session.status];
  return `<div class="spread run-panel">
    <div><h2>Локальная модель ${escape(session.model)}</h2><p>${label}</p></div>
    ${session.status === 'idle' ? `<button class="btn" data-action="run">${icon('cpu')}Запустить анализ</button>` : ''}
  </div>`;
}

export function workspace({session, example, version, live}) {
  const expires = new Date(session.expiresAt).toLocaleTimeString('ru-RU', {hour:'2-digit', minute:'2-digit'});
  const report = live ? session.report : example;
  const reportLabel = live ? `Анализ модели ${escape(report.model || session.model)}` : 'Учебный пример';
  const tabs = versionNames.map((name, i) => `<button data-version="${i + 1}" aria-pressed="${version === i + 1}">${name}</button>`);
  return `<div id="layout">
    <aside id="side">
      <div class="brand spread">${brand}</div>
      <h2 class="sidehead">Документы проекта</h2>
      <div id="side-files">${files(version)}</div>
      <div class="sidefoot">
        ${theme}
        <div class="rule"></div>
        <div class="guest flex"><span class="avatar">Э</span> <div>Эксперт<span class="sub">Гостевой доступ</span></div></div>
      </div>
    </aside>
    <div id="work">
      <header id="bar">
        <div class="desk-title inline">${icon('briefcase', 20)} Демонстрация ${icon('caret-right', 14)} Договор Д-17</div>
        <div class="mobile-title">${brand}</div>
        <div class="cluster">${theme}<span class="inline small expires">${icon('clock', 16)}Сеанс до ${expires}</span>
          <button class="soft" data-action="leave">Выйти</button>
        </div>
      </header>
      <main>
        <div id="notice" role="alert"></div>
        <div class="spread heading">
          <div>
            <div class="pretitle">Контур-Пример 17</div>
            <h1 tabindex="-1">Поставка датчиков ММ-10</h1>
          </div>
          ${print}
        </div>
        <div class="claim">
          <h2>Заявление команды</h2>
          <blockquote>«В 2026 году покупатель принял и оплатил 10 приборов ММ-10 по договору Д-17»</blockquote>
          ${source(1)}
        </div>
        <div class="spread versions">
          <div class="tabs inline" role="group" aria-label="Версия досье">${tabs.join('')}</div>
          <div class="inline small from">${icon(live ? 'cpu' : 'book-open')}${reportLabel}</div>
        </div>
        <div class="current-page">${findings(report.versions[version - 1])}</div>
        <details class="mobile-files"><summary>Документы (${version + 2})</summary>${files(version)}</details>
        <div id="analysis" role="status">${runPanel(session, live)}</div>
        <p class="fineprint">Все сведения в досье вымышлены. ${live ? 'Результат модели требует проверки аналитиком.' : 'Показан подготовленный пример проверки.'}</p>
        <div class="paper">${report.versions.map(findings).join('')}</div>
        <div class="mobile-save">${print}</div>
      </main>
    </div>
  </div>`;
}
