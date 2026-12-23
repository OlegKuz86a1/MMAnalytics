// Read-only annotations. All links come from the normal project citation renderer.
const types = new Map([
  ['logo','Логотип'], ['chart','График'], ['table','Таблица'],
  ['image','Изображение'], ['caption','Подпись'], ['diagram','Схема']
]);

export function slideFindings(visual, cite, esc) {
  if (!visual) return '';
  const rows = Array.isArray(visual.rows) ? [...visual.rows].sort((a,b)=>a.page-b.page) : [];
  const notice = visual.scanned < visual.total
    ? `Модель прочитала ${esc(visual.scanned)} из ${esc(visual.total)} слайдов. Часть изображений недоступна.`
    : `Обработано ${esc(visual.scanned)} из ${esc(visual.total)} слайдов.`;
  const hint = rows.length
    ? 'Цифры и подписи взяты из презентации. Логотип сам по себе не подтверждает работу в компании или поставку.'
    : 'Нет подписей, которые удалось уверенно сопоставить с изображениями.';
  return `<section data-im-target="visual" tabindex="-1">
    <h3>Данные со слайдов</h3>
    <p class="im-note">${notice} ${hint}</p>
    ${rows.length?`<details class="im-basis-fold"><summary>Подписи и значения (${rows.length})</summary>
      <div class="im-comparison"><table><thead><tr><th>Источник</th><th>Подпись</th><th>Результат распознавания</th></tr></thead>
      <tbody>${rows.map(r=>`<tr><th scope="row">${types.get(r.kind)||'Слайд'}${cite(r)}</th>
        <td>${esc(r.label)}</td><td>${esc(r.value)}</td></tr>`).join('')}</tbody></table></div>
    </details>`:''}
  </section>`;
}
