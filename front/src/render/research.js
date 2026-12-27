import {fundPrefix} from '../api/fundScope.js';
const escape = text => String(text ?? '').replace(/[&<>"']/g, c =>
  ({'&':'&amp;', '<':'&lt;', '>':'&gt;', '"':'&quot;', "'":'&#39;'}[c]));
function link(url, label) {
  if (!/^https?:\/\//i.test(url)) return escape(label);
  return `<a href="${escape(url)}" target="_blank" rel="noopener noreferrer" referrerpolicy="no-referrer">${escape(label)} ↗</a>`;
}
const names = {market:'Рынок', demand:'Спрос', competitors:'Конкуренты', technology:'Технологии', patents:'Патентный поиск'};
const age = {undated:'Дата неизвестна', historical:'Архив', recent:'До двух лет'};
const outcome = {ok:'Получено',partial:'Частично',blocked:'Запрещено',empty:'Ничего не найдено',
  not_configured:'Нет подключения',enough_recent_hosts:'Повтор не нужен',budget_exhausted:'Лимит исчерпан',
  timeout:'Время истекло',rate_limited:'Лимит источника',error:'Ошибка',unavailable:'Недоступен',provider_error:'Ошибка сервиса'};

function article(r) {
  return `<article><small>${escape(r.label)} · ${escape(r.level)} · ${escape(r.date || age[r.freshness])} · ${escape(r.source)}</small>
    <h4>${link(r.url,r.title)}</h4><p>${escape(r.excerpt)}${r.excerpt.length===380?'…':''}</p>
    <small>${escape(r.host)}</small></article>`;
}
function patent(f) {
  return `<article><small>${f.id.startsWith('google:')?'Семейство Google Patents № '+escape(f.id.slice(7)):'Семейство не установлено'}</small>
  ${f.publications.map(p=>`<h4>${link(p.url,p.number+' · '+p.title)}</h4>
    <p>${escape((p.applicants||[]).join(', '))} · Публикация ${escape(p.published||'не проверена')} · Приоритет ${escape(p.priority||'не проверен')}</p>
    <small>${escape((p.classes||[]).join(' · '))}</small>
    ${p.claims.length?p.claims.map(c=>`<p><b>Пункт ${c.number}.</b> ${escape(c.excerpt)}${c.length>340?'…':''}</p>`).join(''):
    '<p>Текст формулы не подтверждён. '+escape(p.status==='unread'?'Документ вне лимита чтения.':p.status)+'</p>'}`).join('')}</article>`;
}
function replacements(tables) {
  if (!tables.length) return '';
  return `<h3>Варианты замены из каталогов</h3><p>Одна строка соответствует одной строке исходной таблицы. Проверьте условия применения по паспортам.</p>`+
    tables.map(t=>`<details><summary>${escape(t.host)} · строк в выборке ${t.rows.length}</summary>
    ${link(t.url,'Открыть таблицу')}${t.rows.map(row=>`<article class="rs-models">${row.map(c=>`<div><small>${escape(c.brand)}</small><br>${escape(c.model)}</div>`).join('')}</article>`).join('')}</details>`).join('');
}
function list(items,render,n=3) {
  return items.slice(0,n).map(render).join('')+(items.length>n?`<details><summary>Показать ещё ${items.length-n}</summary>${items.slice(n).map(render).join('')}</details>`:'');
}
function indicators(rows=[],items=[]) {
  // Older exports may contain cached numbers dated before the measurement period.
  const dates=new Map(items.map(item=>[item.url,item.date]));
  const valid=rows.map(t=>({...t,observations:t.observations.filter(o=>{
    const published=dates.get(o.url);
    return dates.has(o.url) && (!published || Number(published.slice(0,4))>=Number(t.period));
  })})).filter(t=>new Set(t.observations.map(o=>o.host)).size>=2);
  return valid.map(t=>`<h3>Разные оценки за ${escape(t.period)} год</h3>
    <p>${escape(t.warning)}</p>${t.observations.map(o=>`<article><b>${Number(o.million_usd).toLocaleString('ru-RU')} млн долл. США</b> · ${link(o.url,o.title)}</article>`).join('')}`).join('');
}
function context(r,key) {
  const note=r.review?.[key];
  if(!note)return '';
  return `<aside class="rs-note"><small>КОММЕНТАРИЙ К ЭТОЙ ВЕРСИИ · РУЧНАЯ СВЕРКА</small><p>${escape(note.text)}</p>
    ${note.links.map(row=>link(row.url,row.name)).join(' · ')}</aside>`;
}
function section(r,key) {
  const items=r.sections[key];
  const main=items.filter(x=>x.relevant);
  const secondary=key==='patents'?items.filter(x=>!x.relevant && x.publications.some(p=>p.overlap===1 && p.claims.length)):[];
  const rest=items.filter(x=>!x.relevant&&!secondary.includes(x));
  return `<section id="rs-${key}"><h2>${names[key]}</h2><p>${escape(r.summary[key])}</p>
  ${context(r,key)}
  ${key==='market'?indicators(r.market_signals,items):''}
  ${key==='competitors'?replacements(r.comparisons):''}
  ${key==='patents'?
   `<h3>Кандидаты для сверки формулы</h3>${list(main,patent)}${secondary.length?'<h3>Название совпало. Признаки нужно проверить вручную</h3>'+list(secondary,patent):''}<details><summary>Прочие публикации и слабые совпадения · ${rest.length}</summary>${rest.map(patent).join('')}</details>`:
   ['ru','en'].map(lang=>{
     const rows=items.filter(i=>i.language===lang);
     return `<h3>${lang==='ru'?'Поиск на русском':'Поиск на английском'} · ${rows.length}</h3>`+(rows.length?list(rows,article):'<p>Подходящих фрагментов не найдено.</p>');
   }).join('')}
  </section>`;
}
const reviewKeys = ['market','competitors','technology','patents'];

function evidencePanel(section, row) {
  const valid = ['sources','linked'].includes(row?.state) && row.evidence?.sources?.length;
  const linked = valid && row.state==='linked';
  if (!valid) {
    const reason=row?.reason==='abstained'?' Модель не выбрала ни один из найденных материалов.':
      row?.reason==='missing_evidence'?(section==='patents'?
        ' В этой версии нет подходящего фрагмента патентной формулы. Это не исключает существования аналогов.':
        ' В этой версии нет подходящих материалов для проверки.'):'';
    return `<article><h4>${names[section]}</h4><p>${row?.state==='rejected'?
      'Вывод скрыт. Не удалось связать его с источником этого раздела.':
      'Недостаточно оснований для вывода.'+reason}</p><small>${escape(row?.limit)}</small></article>`;
  }
  const ev=row.evidence;
  return `<article class="rs-check-row">
    <h4><a href="#rs-${section}">${names[section]} ↓</a></h4>
    <div><small>${escape(ev.kind)}</small><p class="rs-source-text">${escape(ev.text)}</p>
    <div class="rs-refs">${ev.sources.map(s=>link(s.url,s.label)).join(' · ')}</div>
    <p class="rs-bound">${escape(row.limit)}</p>
    ${linked?`<div class="rs-assumption"><b>Гипотеза · требует проверки</b>
      <p>${escape(row.hypothesis)}</p><b>Что уточнить</b><p>${escape(row.question)}</p></div>`:''}</div></article>`;
}

const linkStatus = {
  gone:'Страница отсутствует', blocked:'Ссылка отклонена',
  matched:'Текст найден на странице', reachable:'Страница доступна, совпадение текста не подтверждено',
  restricted:'Доступ ограничен', unavailable:'Страницу не удалось проверить'
};
function excerpt(key, item) {
  const value=item.period && item.usd_m ? ` · ${escape(item.period)} г. · ${escape(item.usd_m)} млн долл. США` : '';
  return `<p><b>${escape(key)}</b> · ${link(item.url,item.host)}${value}<br>
    <small>${escape(item.kind)} · ${escape(item.date || 'Дата публикации неизвестна')} · ${escape(linkStatus[item.status] || 'Ссылка не проверялась')}</small><br>
    ${escape(item.quote)}</p>`;
}
function comparison(row, market) {
  const [a,b]=row.refs;
  if (!market[a] || !market[b]) return '';
  const message={
    scope:'Описания рынка отличаются. Сверьте состав продуктов перед сравнением.',
    unknown:'Границы рынка неясны. Сравнение отложено.',
    same:'Оценки совпадают. Проверьте, независимы ли источники.',
    conflict:`Разница оценок — ${escape(row.difference)} млн долл. США. Проверьте методики и границы рынка.`
  }[row.kind];
  return message ? `<p class="rs-bound"><b>${escape(a)} и ${escape(b)}</b> · ${message}</p>` : '';
}

const rejection = {
  date_conflict:'Дата публикации раньше указанного периода. Проверьте дату обновления.',
  future_period:'Период позже даты среза. Возможно, это прогноз.',
  machine_summary:'Машинный пересказ закупки. Нужен исходный документ.',
  model_mismatch:'В заголовке и выдержке отличаются номера моделей. Проверьте спецификацию.',
  no_procurement:'В выдержке нет явного упоминания закупки.',
  duplicate:'В подборке уже есть такой текст или номер закупки.'
};

function coveragePanel(stats) {
  const issues=stats?.issues||[];
  const changes=stats?.updates||[];
  const flagged=issues.filter(r=>['date_conflict','model_mismatch'].includes(r.reason));
  const warnings=flagged.map(r=>`<p class="rs-bound"><b>${escape(r.ref)} · ${link(r.card.url,r.card.host)}</b> ${escape(rejection[r.reason])}</p>`).join('');
  const counts=stats?.indexed ?
    `<p>Отобрали для анализа ${escape(stats.selected)} из ${escape(stats.total)} выдержек этой версии. На этом этапе ссылки ещё не проверяли.</p>` :
    '<p>Индекс базы недоступен. Использованы материалы сохранённой версии.</p>';
  const diff=stats?.previous?`<p>По сравнению с версией ${escape(stats.previous.slice(0,8))} новых выдержек ${escape(stats.new)}, изменённых ${escape(stats.changed)}, повторных ${escape(stats.repeated)}. Повтор не даёт независимого подтверждения.</p>
    ${stats.missing?`<p>Материалы из прошлой версии, которые не вошли в выборку (${escape(stats.missing)}). Страницы могут оставаться доступными.</p>`:''}`:'';
  const details=(title,rows,describe)=>rows.length?`<details><summary>${title} · ${rows.length}</summary>
    ${rows.map(r=>`<article><b>${escape(names[r.section])} · ${escape(describe(r))}</b>${excerpt(r.ref,r.card)}</article>`).join('')}</details>`:'';
  return counts+warnings+diff+
    details('Новые и изменённые материалы в базе',changes,r=>r.change==='new'?'Новая выдержка':'Выдержка изменилась')+
    details('Исключено при проверке материалов',issues,r=>rejection[r.reason]||'Требуется сверка.');
}

function renderMemo(review,rid,interactive) {
  const m=review.memo;
  if (!m || m.snapshot!==rid || !m.sources) return '';
  const history=coveragePanel(m.library);
  const excluded=m.unmatched||[];
  const verified=Object.values(m.sources).reduce((n,items)=>n+Object.keys(items).length,0);
  const links=m.generated?`<p>Нашли исходный текст для ${verified} из ${verified+excluded.length} выдержек. Модель получила только совпавшие выдержки.</p>
    ${excluded.length?`<details><summary>Исключено после проверки ссылок · ${excluded.length}</summary>
      ${excluded.map(r=>`<p>${escape(r.ref)} · ${escape(r.host)} · ${escape(linkStatus[r.status]||'Нет подтверждения')}</p>`).join('')}</details>`:''}`:'';
  const measures=Object.entries(m.measures||{}).filter(([ref])=>Object.hasOwn(m.sources.market||{},ref));
  const basis=measures.length ? `<p class="rs-bound">Предварительная разметка по тексту. ${measures.map(([ref,name])=>escape(ref)+' — '+escape(name)).join(' · ')}. Сверьте период и территорию. Показатели разного типа нельзя складывать.</p>` : '';
  const sections=Object.keys(names).filter(k=>!review.deep||!["technology","patents"].includes(k));
  if(m.generated && sections.includes(m.priority)) sections.unshift(...sections.splice(sections.indexOf(m.priority),1));
  const readings=(m.indicators||[]).filter(row=>m.sources.market?.[row.ref]?.status==='matched');
  const metrics=readings.length?`<h3>Цифры из источников</h3>
    <p>Приложение нашло эти числа в тексте страниц. У каждого показателя свой охват. Складывать их нельзя.</p>
    <div class="rs-stats">${readings.map(row=>{
      const source=m.sources.market[row.ref];
      return `<div><small>${escape(row.measure)} · ${escape(row.year)}</small>
        <strong>${escape(row.count)}</strong>${escape(row.unit)} · ${link(source.url,row.ref+' · '+source.host)}
        <details><summary>Сверить текст</summary><p>${escape(source.quote)}</p></details></div>`;
    }).join('')}</div>`:'';
  const body=sections.map(k=>{
    const items=m.sources[k]||{};
    const row=m.generated && m.rows?.[k];
    const valid=row?.fact && row.refs?.length && row.refs.every(ref=>Object.hasOwn(items,ref));
    const refs=valid ? row.refs : [];
    const others=Object.keys(items).filter(key=>!refs.includes(key));
    const relation=valid && refs.length===2 && ({
      contradiction:'Модель отметила возможное противоречие. Сверьте условия по обеим ссылкам.',
      scope:'Модель отметила различия в условиях сравнения.'
    })[row.relation];
    return `<article class="rs-check-row"><h4>${names[k]}${valid && m.priority===k?'<br><small>Проверить в первую очередь</small>':''}</h4>
      <div>${valid?`<p><b>Наблюдение</b> · ${escape(row.fact)}</p>
      ${row.implication?`<p><b>Значение для фонда</b> · ${escape(row.implication)}</p>`:''}
      ${row.action?`<p><b>Что запросить</b> · ${escape(row.action)}</p>`:''}
      ${relation?`<p class="rs-bound">${relation}</p>`:''}
      ${refs.map(key=>excerpt(key,items[key])).join('')}`:
      `<p>${!others.length?'Нет подходящих выдержек.':m.generated?'Вывод не прошёл проверку или модель воздержалась.':'Материалы для проверки'}</p>`}
      ${k==='market'?basis+(m.comparisons||[]).map(r=>comparison(r,items)).join(''):''}
      ${others.length?`<details${k==='market'?' open':''}><summary>Прочитать выдержки · ${others.length}</summary>${others.map(key=>excerpt(key,items[key])).join('')}</details>`:''}
      </div></article>`;
  }).join('');
  return `<section class="rs-checks"><h2>${m.generated?(m.checked?'Аналитическое заключение · черновик Qwen4':'Нет выводов, прошедших проверку'):'Основания для заключения'}</h2>
    ${history}${links}${metrics}
    ${m.generated?`<p>Qwen4 составила и перепроверила текст. После проверки осталось фраз ${escape(m.checked)}. Аналитику нужно сверить смысл и надёжность источников.</p>`:
    '<p>Материалы для проверки доступны ниже. Модель ещё не подготовила заключение.</p>'}
    ${interactive && !m.generated?`<div class="rs-actions"><button data-review="memo" ${review.memo_enabled?'':'disabled'}>Подготовить заключение</button>
    <button data-review="refresh">Обновить статус</button><small>${review.memo_enabled?'Окно открыто для этой версии.':'Нужно открыть окно для двух запросов Qwen4.'}</small></div>`:''}
    <div role="status" aria-live="polite"></div>${review.deep&&!m.checked?`<details><summary>Посмотреть отбор материалов</summary>${body}</details>`:body}</section>`;
}

export function renderReview(review,rid,{interactive=false}={}) {
  if(!review || review.snapshot!==rid || !review.sections) return '';
  if(review.deep) return renderMemo(review,rid,interactive);
  const count=reviewKeys.filter(k=>review.sections[k]?.state==='linked').length;
  const available=reviewKeys.filter(k=>review.sections[k]?.evidence).length;
  const title=review.generated ? 'Проверка выводов · Qwen4' : 'Проверка выводов';
  const info=review.generated?
    `Модель выбрала материалы и направления проверки для ${count} из 4 разделов. Приложение подставило вопросы по шаблонам. Источники взяты из этой версии отчёта.`:
    `В ${available} из 4 разделов есть материалы для сверки. Источники показаны без обращения к модели.`;
  return renderMemo(review,rid,interactive)+`<section class="rs-checks" aria-label="Проверка выводов"><h2>${title}</h2><p>${info}</p>
    <p>Совпадение с источником не подтверждает достоверность его данных.</p>
    ${review.legacy_rejected?'<p class="rs-bound">Предыдущий ответ Qwen4 исключён. В нём нет проверяемой привязки отдельных выводов к материалам.</p>':''}
    ${interactive && !review.generated ? `<div class="rs-actions">
      <button type="button" data-review="generate" ${review.enabled?'':'disabled'}>Проверить с Qwen4</button>
      <button type="button" data-review="refresh">Обновить статус</button>
      <small>${review.enabled?'Окно открыто для одного запроса по этой версии.':'Для запуска требуется согласованное окно на общем стенде.'}</small></div>`:''}
    <div role="status" aria-live="polite"></div>
    ${reviewKeys.map(k=>evidencePanel(k,review.sections[k])).join('')}
  </section>`;
}

const gapNames={
  identity:'Поиск сайта и продуктов по ИНН',
  orders:'Договор за последние два года с этим поставщиком по выбранному продукту',
  profile:'Описание продукта на сайте компании',
  market_global:'Две оценки мирового рынка на разных сайтах',
  market_ru:'Две оценки рынка России на разных сайтах',
  competitors_global:'Три сайта с продуктами для сравнения в международном поиске',
  competitors_ru:'Три сайта с продуктами для сравнения в русскоязычном поиске',
  comparison:'Упоминание кандидата на втором сайте',
  demand:'Сообщение о закупке продукта'
};
const deepKind={context:'Контекст',profile:'Компания',market:'Рынок',competitor:'Сравнение',demand:'Закупки'};
const statusName={lead:'Только выдача',matched:'Цитата найдена',reachable:'Цитата не найдена',blocked:'Ссылка отклонена',gone:'Страница удалена',restricted:'Доступ ограничен',unavailable:'Нет ответа'};
function amountCaption(c){
  if(!c.estimate || c.status!=='matched')return '';
  const year=c.quote.match(/\b20\d{2}\b/)?.[0];
  const usd=c.quote.match(/(?:US\$|USD|\$)\s*(\d{1,3}(?:,\d{3})+|\d+)(?:\.(\d+))?\s+(million|billion)\b/i);
  const local=c.quote.match(/\d+(?:[.,–-]\d+)?\s*(?:млн|млрд|трлн)\s*(?:рублей|руб\.?|долларов США)/i);
  if(!year||(!usd&&!local))return '';
  const label=usd?usd[1].replaceAll(',',' ')+(usd[2]?','+usd[2]:'')+
    (usd[3].toLowerCase()==='million'?' млн':' млрд')+' долл. США':local[0];
  return `<p><strong>${escape(label)}</strong> (в источнике упомянут ${escape(year)} год)</p>`;
}

function citation(c){
  return `<div class="rs-citation">${amountCaption(c)}<small>${escape(c.ref)} · ${link(c.url,c.host)}${c.date?' · '+escape(c.date):''} · Этап ${escape(c.round)}</small>
    <p>${escape(c.quote)}</p></div>`;
}
function deepFindings(estimates,candidates,purchases,d) {
  const anchors=cards=>cards.map(x=>link(x.url,x.ref+' · '+x.host)).join(' · ');
  const global=estimates.filter(c=>c.scope==='global');
  const domestic=estimates.filter(c=>c.scope==='RU');
  const multi=candidates.filter(c=>c.corroboration?.status==='matched');
  const verified=multi.length?multi:candidates;
  const singleView=global.length===1?'Для мирового рынка найден один ориентир. Запросите у автора границы сегмента.':
    global.length>1?'Есть несколько оценок мирового рынка. Сравните состав продуктов и период до расчёта доли.':
    'Для мирового рынка нет оценки с подтверждённым фрагментом, периодом и суммой.';
  return `<section class="rs-outline"><small>ПО СОБРАННЫМ МАТЕРИАЛАМ</small><h2>Что можно проверить</h2>
    <p><b>Ёмкость рынка</b> · ${singleView}</p><small>${anchors(global)}</small>
    <p>${domestic.length?'Оценки по России нужно сверить с продажами именно этого продукта.':'Для России нет оценки по заданным критериям. Переносить мировые цифры на российский рынок нельзя.'}</p>
    <small>${anchors(domestic)}</small>
    <p><b>Сопоставление продуктов</b> · ${d.named?.some(n=>n.second)||multi.length?'Начните с кандидатов, которых упоминают на других сайтах.':'Для кандидатов пока нет второго проверенного упоминания.'}
    ${verified.length?' Сверьте характеристики и продажи одним и тем же категориям покупателей.':''}</p>
    <small>${anchors(verified.slice(0,5))}</small>
    <p><b>Проверка спроса</b> · ${d.contracts?.recent?'Есть договоры с совпадением предмета закупки. Сверьте исполнение в разделе спроса.':purchases.length?'Найдены упоминания закупок. Для проверки выручки понадобятся договоры и акты.':'Для проверки продаж запросите оплаченные заказы с указанием продукта и периода.'}</p>
    <small>${anchors(purchases)}</small>
  </section>`;
}

function companyProfile(d) {
  const i=d.identity;
  if(!i)return '';
  return `<section class="rs-product"><small>ПРОДУКТЫ ПО ИНН · ${link(i.registry,i.inn)} · ОКВЭД ${escape(i.code)}</small>
    <h2>${escape(d.products[0].ru)}</h2>
    <p>Проверяем ${escape(i.legal_name)}. ${link(i.binding,'Основание связи с '+d.domain)}</p>
    <p>${d.extraction==='registry'?'Использовано совпадение вида деятельности со страницей компании.':d.extraction==='previous'?'Прежнее направление повторно сверено с материалами сайта.':'Qwen4 предложила направления по материалам сайта.'} Исследование относится к первой категории. Она может не быть главной по выручке.</p>
    ${d.products.map((item,k)=>`<article><b>${k+1}. ${escape(item.ru)}</b> · ${link(item.url+(item.page?'#page='+item.page:''),item.status==='matched'?'Фраза найдена на странице':'Только фрагмент выдачи')}
    <p>${escape(item.quote)}</p></article>`).join('')}
    <small>Наличие в каталоге не устанавливает собственное производство.</small></section>`;
}

function rivalNames(d) {
  if(!d.identity)return '';
  const xs=d.named||[];
  return `<h3>Названия из источников · ${xs.length}</h3>
    <p>Второе упоминание означает, что название и продукт встречаются ещё на одном сайте. Авторы могут использовать один первоисточник.</p>
    ${xs.map(n=>`<article class="rs-name"><h3>${escape(n.name)}</h3>
      <small>${n.second?'Два сайта':'Один сайт · нужна проверка'} · ${link(n.url,n.ref+' · первая публикация')}</small><p>${escape(n.quote)}</p>
      ${n.second?`<details><summary>Сверить со второй публикацией</summary>${link(n.second.url,'Открыть источник')}<p>${escape(n.second.quote)}</p></details>`:''}</article>`).join('')||'<p>Надёжно связать название с продуктом не удалось.</p>'}
    <h3>Страницы предложений</h3>`;
}

function orders(d){
  const c=d.contracts;
  if(!c)return '';
  return `<div class="rs-orders"><h3>Договоры компании · Checko и ЕИС</h3>
    <p>${Object.entries(c.checked).map(([law,count])=>escape(law)+'-ФЗ — '+(count==null?'источник недоступен':'проверено '+escape(count))).join(' · ')}</p>
    <p>${c.recent?`<b>За 730 дней нашли договоры (${escape(c.recent)}).</b> Всего заказчиков ${escape(c.buyers)}. У ${escape(c.repeat)} из них есть как минимум два договора.`:'В доступной выборке за 730 дней нет совпадений по ИНН поставщика и предмету договора. Частные продажи здесь могут отсутствовать.'}</p>
    <small>Проверяем до 50 последних записей по каждому закону. Договор подтверждает заказ. Для проверки оплаты нужны документы об исполнении.</small>
    ${c.items.length?`<details><summary>Договоры и архив · ${c.items.length}</summary>${c.items.map(x=>`<article><b>${escape(x.customer)}</b><p>${escape(x.product)}</p><small>${x.recent?'':'Архив · '}${escape(x.date)} · ${escape(x.law)}-ФЗ · ${link(x.url,'ЕИС № '+x.reg)}</small></article>`).join('')}</details>`:''}
    <h3>Другие сообщения о спросе на рынке</h3><p>Участие проверяемой компании в этих закупках не установлено.</p></div>`;
}

const kindLabel={catalog:'Каталог и направления',technical:'Документация',spec:'Характеристики',trade:'Поставки и партнёры',production:'Производство и разработка',mixed:'Производство и поставки',rating:'Рейтинг',ranking:'Рейтинг',association:'Ассоциация',exhibition:'Выставка',comparison:'Сравнение',analysis:'Аналитическая публикация',statistics:'Статистика',rosstat:'Росстат'};
function industryQuote(x) {
  const url=x.page?x.url+'#page='+x.page:x.url;
  return `<article class="rs-citation"><small>${escape(kindLabel[x.kind]||'Другая публикация')}${x.page?' · PDF, стр. '+escape(x.page):''}${x.forecast?' · Есть прогноз':''}</small>
  <p>${escape(x.quote)}</p>${link(url,x.title||x.url)}</article>`;
}
function rosRow(x){
  const values=x.years.map(y=>`<div><b>${escape(y.year)} · ${escape(Number(y.value).toLocaleString('ru-RU',{maximumFractionDigits:8}))}</b><br>${link(y.url,'Лист '+y.sheet+', строка '+y.row+' · XLSX')}</div>`);
  return `<article class="rs-citation"><b>${escape(x.product)}</b>
    <p>Код продукции ${escape(x.code)}, единица измерения ${escape(x.unit)}${x.related?' (смежная категория)':''}</p>
    <div class="rs-series">${values.join('')}${x.change!=null?`<div>Изменение за год<br><b>${escape(x.change.replace('.',','))} %</b></div>`:''}</div></article>`;
}
export function renderIndustry(a) {
  if(!a)return '';
  if(a.error)return '<section class="rs-industry"><h2>Отраслевые источники</h2><p>Дополнительная проверка не завершилась. Основной отчёт сохранён.</p></section>';
  const {cards,knowledge:kb,candidates}=a;
  const site=cards.filter(x=>['catalog','technical','production','trade','mixed','spec'].includes(x.kind));
  const pubs=cards.filter(x=>['analysis','statistics'].includes(x.kind));
  const venues=cards.filter(x=>['association','exhibition','comparison','rating'].includes(x.kind));
  const groups=[...new Set(venues.map(x=>x.kind))];
  const byId=new Map(venues.map(x=>[x.ref,x]));
  const showName=n=>{
    const row=byId.get(n.ref);
    if(!row)return '';
    return `<details><summary>${escape(n.name)} · ${escape(kindLabel[row.kind])}${n.second?' · Два сайта':''}</summary>${industryQuote(row)}${n.second?industryQuote(n.second):''}</details>`;
  };
  return `<section class="rs-industry"><small>ДОПОЛНИТЕЛЬНАЯ ПРОВЕРКА · ${escape(a.date)}</small>
    <h2>Продукция и отраслевые источники</h2>
    <div class="rs-stats">${[[a.own,'материалов с сайта'],[a.pdf,'прочитанных PDF'],[candidates.length,'названий для сверки'],[pubs.length,'фрагментов аналитики']].map(([n,s])=>`<div><strong>${escape(n)}</strong>${s}</div>`).join('')}</div>
    <div class="rs-columns"><div><h3>Сайт компании и документация</h3>
    ${site.length?`<p>Проверьте, о каком изделии говорит компания. Каталог может включать продукцию партнёров.</p>${list(site,industryQuote,2)}`:`<p>${a.own?'Подходящего описания продукта нет. Учебные и кадровые документы исключены.':'Сайт не ответил или закрыл доступ. Прямых цитат получить не удалось.'}</p>`}</div>
    <div><h3>С кем сравнить продукт</h3><p>Здесь собраны упоминания компаний и брендов. Для вывода о конкуренции сравните задачи покупателей и характеристики продуктов.</p>
    ${candidates.length?candidates.map(showName).join(''):'<p>Подходящих названий с точной цитатой нет.</p>'}
    ${a.model_unavailable?'<p>Модель не ответила. Доступны первоисточники.</p>':''}
    <h4>Обзоры и списки участников</h4>${groups.map(k=>`<details><summary>${kindLabel[k]} · ${venues.filter(x=>x.kind===k).length}</summary>${venues.filter(x=>x.kind===k).map(industryQuote).join('')}</details>`).join('')||'<p>Нет подходящих фрагментов.</p>'}</div></div>
    <h3>Выпуск продукции в России</h3>
    ${kb.state!=='ready'?'<p>Отраслевая база сейчас недоступна.</p>':kb.stats.length?`<p>Росстат учитывает объём производства. Для расчёта продаж нужны данные о торговле и запасах. Категории могут пересекаться, складывать их нельзя.</p>${list(kb.stats,rosRow,2)}`:'<p>Сопоставимых строк в годовых таблицах промышленного выпуска не найдено.</p>'}
    <h3>Что публикуют отраслевые аналитики</h3>
    ${pubs.length?`<p>Цифры отражают оценки авторов. Перед сравнением проверьте период, единицы измерения и состав рынка.</p>${list(pubs,industryQuote,2)}`:'<p>Свежих фрагментов с показателями не найдено.</p>'}
    ${kb.related?.length?`<details><summary>Ещё из базы знаний</summary>${kb.related.map(industryQuote).join('')}</details>`:''}
    <details><summary>Охват поиска · прочитано ${escape(a.status.read||0)} из ${escape(a.reads)}</summary>
    <p>Для ${escape(a.status.needs_ocr||0)} PDF нужно распознавание сканов. Учебные и кадровые материалы исключили (${escape(a.excluded||0)}). Читаем первые 80 страниц файлов размером до 12 МБ.</p>
    ${Object.entries(a.search).map(([k,x])=>`<p>${escape(kindLabel[k])} · ${escape(x.provider)} · ${escape(outcome[x.status]||x.status)} · ${escape(x.count)}</p>`).join('')}</details></section>`;
}
export function setupIndustrySearch(root,api){
  const form=root.querySelector('.rs-kb form');
  const results=root.querySelector('.rs-kb .rs-results');
  let ticket=0;
  form.onsubmit=async e=>{
    e.preventDefault();
    const id=++ticket;
    const q=form.querySelector('input').value.trim();
    results.textContent='Ищу в открытых материалах…';
    try{
      const data=await api('/industry/search?q='+encodeURIComponent(q));
      if(id===ticket)results.innerHTML=data.rows.length?list(data.rows,industryQuote,4):'<p>Совпадений нет. Попробуйте часть названия продукта или код продукции.</p>';
    }catch(error){if(id===ticket)results.textContent=error.message;}
  };
}


export function renderDeep(r,check){
  const d=r.deep;
  const rows=d.sources.filter(c=>c.status==='matched');
  const profile=rows.find(c=>c.kind==='profile');
  const estimates=rows.filter(c=>c.kind==='market' && c.estimate);
  const candidates=rows.filter(c=>c.kind==='competitor' && ['product','mention'].includes(c.role));
  const purchases=rows.filter(c=>c.kind==='demand');
  const mentions=rows.filter(c=>c.kind==='competitor' && c.role==='context');
  const excluded=d.sources.filter(c=>!['matched','duplicate'].includes(c.status));
  const more=rows.filter(c=>c.round>1).length;
  const list=a=>a.map(x=>`<li>${escape(gapNames[x]||x)}</li>`).join('');
  const markets=scope=>{
    const a=estimates.filter(c=>c.scope===scope);
    return `<div><h3>${scope==='RU'?'Россия':'Мировой рынок'}</h3>
      ${a.length?a.map(citation).join(''):'<p>Нет оценок с явным указанием периода, суммы и территории.</p>'}
      ${a.length===1?'<p class="rs-bound">Один источник. Нужна вторая оценка с теми же границами.</p>':''}</div>`;
  };
  return `<div class="rs rs-deep"><header><small>ИССЛЕДОВАНИЕ КОМПАНИИ · ${escape(r.cutoff)}</small>
    <h1>${escape(d.company)}</h1><p>${escape(d.industry)} · ${escape(r.ru)}</p>
    <div class="rs-stats">${[[r.leads,'адресов в выдаче'],[rows.length,'найденных цитат'],[estimates.length,'оценок рынка'],d.identity?[d.named.length,'названий для проверки']:[candidates.length,'сайтов для сравнения']].map(([n,s])=>`<div><strong>${escape(n)}</strong>${s}</div>`).join('')}</div>
    <nav><a href="#deep-market">Рынок</a><a href="#deep-rivals">Конкуренты</a><a href="#deep-demand">Спрос</a><a href="#deep-gaps">Пробелы</a></nav>
    ${d.identity?'':profile?`<details><summary>Продукт на сайте компании · ${escape(d.domain)}</summary>${citation(profile)}</details>`:
    '<p class="rs-bound">Продукт взят из задания. Цитату на сайте компании сверить не удалось.</p>'}
    <p>Приложение нашло фрагменты на страницах. Достоверность сведений и независимость авторов проверяет аналитик.</p>
    </header>
    ${companyProfile(d)}
    ${renderIndustry(r.industry)}
    <div class="rs-check-slot">${renderReview(check,r.id)}</div>
    ${deepFindings(estimates,candidates,purchases,d)}
    <section id="deep-market"><h2>Оценки рынка</h2>
      <div class="rs-columns">${markets('RU')}${markets('global')}</div>
      ${d.identity?`<h3>Показатели по России</h3><p>Выпуск, экспорт, продажи и прогнозы имеют разные значения. Сравните период и границы каждой оценки.</p>
      ${rows.filter(x=>x.indicator&&!x.estimate).map(citation).join('')||'<p>Дополнительных численных ориентиров нет.</p>'}`:''}
      ${(d.differences||[]).map(pair=>`<p class="rs-bound"><b>${escape(pair.refs.join(' ↔ '))} · ${escape(pair.year)}</b> · ${escape(pair.note)}</p>`).join('')}
      <p>Для расчёта доли нужны продажи по конкретному продукту, территории и периоду. Оценки разных сегментов не складываем.</p>
      <details><summary>Другие материалы о рынке, включая прогнозы</summary>
      ${rows.filter(x=>x.kind==='market'&&!x.estimate&&!x.indicator).map(citation).join('')||'Подходящих фрагментов нет.'}</details>
    </section>
    <section id="deep-rivals"><h2>Конкуренты и аналоги</h2>
      <p>Это кандидаты для сравнения. Проверьте назначение, покупателя, цену и регион поставки. Язык поиска не определяет страну производителя.</p>
      ${rivalNames(d)}\n      ${candidates.map(c=>`<article class="rs-candidate"><div><h3>${link(c.url,c.host)}</h3>
      <small>${c.region==='RU'?'Поиск на русском':'Международный поиск'}</small></div>
      <div><b>${escape(c.title)}</b>
      <p><small>${c.role==='product'?'Есть описание предложения':'Есть упоминание продукта. Роль поставщика требует проверки.'}</small></p>${citation(c)}
      ${c.corroboration?.status==='matched'?`<details><summary>Упоминание на другом сайте · ${link(c.corroboration.url,c.corroboration.host)}</summary><p>${escape(c.corroboration.quote)}</p></details>`:'<small>Второе упоминание не подтверждено.</small>'}
      </div></article>`).join('')||'<p>Подходящие страницы продуктов не подтверждены.</p>'}
      ${mentions.length?`<details><summary>Обзоры и упоминания без подтверждения роли · ${mentions.length}</summary>${mentions.map(citation).join('')}</details>`:''}
    </section>
    <section id="deep-demand"><h2>Сигналы спроса</h2>${orders(d)}
    ${purchases.map(citation).join('')||'<p>Дополнительных сообщений о закупках не найдено.</p>'}
    ${purchases.length?'<p>Упоминание закупки не подтверждает исполнение договора или выручку компании.</p>':''}</section>
    <section id="deep-gaps"><h2>Что дал дополнительный поиск</h2>
    <p>Основное исследование включало поисковые запросы (${escape(r.budget.used_search)}) и проверки страниц (${escape(r.budget.used_reads)}). Цитат из дополнительных запросов ${more}.</p>
    <div class="rs-columns"><div><h3>Удалось найти</h3><ul>${list(d.closed)||'<li>Ни один пробел полностью не закрыт.</li>'}</ul></div>
    <div><h3>Осталось проверить</h3><ul>${list(d.gaps)||'<li>Сопоставимость источников и продуктов.</li>'}</ul></div></div>
    <details><summary>История запросов и причины поиска</summary>${r.attempts.map(a=>`<article><b>${escape(a.round)} · ${escape(gapNames[a.task]||a.task)}</b><p>${escape(a.query)}</p><small>${escape(a.provider)} · ${escape(outcome[a.status]||a.status)} · ${escape(a.received)}</small></article>`).join('')}</details>
    <details><summary>Без подтверждения на странице · ${excluded.length}</summary>${excluded.map(c=>`<p>${escape(deepKind[c.kind])} · ${link(c.url,c.host)} · ${escape(statusName[c.status]||'Не проверено')}</p>`).join('')}</details>
    </section></div>`;
}


export function renderReport(r,check=null) {
  if(r.deep?.version==="deep-1")return renderDeep(r,check);
  return `<div class="rs"><header><small>ПРЕДВАРИТЕЛЬНАЯ ПРОВЕРКА · ${escape(r.cutoff)}</small>
    <h1>${escape(r.ru)}</h1><p>${escape(r.en)}</p>
    <div class="rs-stats"><div><strong>${r.leads}</strong>ссылок до отбора</div><div><strong>${r.claims_read}</strong>публикаций с формулой</div><div><strong>${r.budget.used_search}</strong>поисковых запросов</div></div>
    <p>Охват частичный. Язык запроса не подтверждает географию продаж. Дата относится к источнику, период показателя проверяется отдельно.</p>
    <nav>${Object.keys(names).map(k=>`<a href="#rs-${k}">${names[k]}</a>`).join('')}</nav></header>
    <div class="rs-check-slot">${renderReview(check,r.id)}</div>
    ${Object.keys(names).map(k=>section(r,k)).join('')}
    <details><summary>Охват и ограничения поиска</summary><p>Поиск по открытым публикациям Google Patents. Реестр РФ и действующие права отдельно не проверены.</p>
    ${r.attempts.map(a=>`<p>${names[a.section]} · ${escape(a.lang)} · ${escape(a.provider||a.channel)} · ${escape(outcome[a.status]||a.status)} · ${a.received}</p>`).join('')}</details></div>`;
}

export function researchLabel(topic) {
  const tool=topic.key?.match(/^tool-(market|competitors|technology|patents|radar)-/)?.[1];
  const type=tool==='radar'?'Радар слабых сигналов':names[tool];
  return [topic.company||type,topic.ru].filter(Boolean).join(' · ');
}

export function researchTab() {
  return '<div class="rs" id="research"><h1>Исследования</h1><p>Загружаю список открытых тем…</p></div>';
}
export async function researchRequest(path='',params={},timeout=12000){
  const base=(import.meta.env?.VITE_RESEARCH_API || 'http://localhost:8000')+fundPrefix+'/api/v2/research';
  const response=await fetch(base+path,{...params,signal:AbortSignal.timeout(timeout)});
  const body=await response.json();
  if(!response.ok) throw new Error(typeof body.detail==='string'?body.detail:'Запрос не выполнен');
  return body;
}

export async function connectResearch(preferred="", onSelect=null) {
  const root=document.getElementById('research');
  if (!root) return;
  const api=researchRequest;
  let epoch=0;
  try {
    const topics=await api();
    if(preferred && !topics.some(t=>t.versions.includes(preferred))){
      root.innerHTML='<h1>Архив исследований</h1><p role="alert">Эта версия недоступна. <a href="#library">Открыть базу знаний</a></p>';
      return;
    }
    const canUseInn=topics.some(t=>t.allow_inn);
    const live=topics.some(t=>t.enabled);
    root.innerHTML=`<h1>Архив исследований</h1>
    <p>${canUseInn?'Введите ИНН организации или выберите сохранённое исследование.':
      (live?'Выберите тему исследования.':'Выберите тему и версию. Для нового поиска откройте <a href="#tools">инструменты</a>.')}</p>
    ${canUseInn?'<form class="rs-controls rs-inn"><input aria-label="ИНН юридического лица" pattern="[0-9]{10}" inputmode="numeric" maxlength="10" required placeholder="ИНН юридического лица"><button type="submit">Исследовать по ИНН</button></form>':''}
    <div class="rs-controls"><select aria-label="Тема"></select><select aria-label="Версия"></select><button>Новый поиск</button><button hidden>Остановить</button></div>
    <details class="rs-kb"><summary>База знаний · отраслевая статистика и публикации</summary>
    <p>Поиск по тексту открытых материалов. Введите название продукта, часть слова или код продукции.</p>
    <form class="rs-controls"><input required minlength="2" maxlength="100" aria-label="Поиск по отраслевым материалам" placeholder="Например, матрас"><button>Найти в базе</button></form>
    <div class="rs-results" aria-live="polite"></div></details>
    <div class="rs-directory"></div><p role="status"></p><div class="rs-body"></div>`;
    setupIndustrySearch(root,api);
    const form=root.querySelector('.rs-inn');
    const [topic,version]=root.querySelectorAll('select');
    const [start,stop]=root.querySelectorAll('.rs-controls:not(form) button');
    const status=root.querySelector('[role=status]');
    const output=root.querySelector('.rs-body');
    const message=e=>{status.textContent=e.message;};
    for (const t of topics) topic.add(new Option(researchLabel(t),t.key));
    const companies=topics.filter(t=>t.company).sort((a,b)=>Number(!!b.inn)-Number(!!a.inn));
    if(companies.length){
      const directory=root.querySelector('.rs-directory');
      directory.innerHTML='<details><summary>Исследования компаний · '+companies.length+'</summary><div class="rs-grid"></div></details>';
      for(const entry of companies){
        const button=document.createElement('button');
        button.type='button';
        button.innerHTML='<b>'+escape(entry.company)+'</b><small>'+escape(entry.inn?entry.inn+' · '+entry.ru:entry.industry)+' · версий '+entry.versions.length+'</small>';
        button.onclick=()=>{if(!topic.disabled){topic.value=entry.key;topic.onchange();directory.querySelector('details').open=false;}};
        directory.querySelector('.rs-grid').append(button);
      }
    }
    const selected=()=>topics.find(t=>t.key===topic.value);
    async function checks(rid,ticket,mode='refresh') {
      const memo=mode==='memo';
      const generate=memo || mode==='generate';
      const area=output.querySelector('.rs-check-slot');
      if(!area || epoch!==ticket || !root.isConnected) return;
      const current=()=>epoch===ticket && version.value===rid && area.isConnected;
      if(generate && !confirm(memo?'Проверить открытые ссылки и отправить два запроса локальной Qwen4 для подготовки и сверки заключения?':'Отправить один запрос локальной Qwen4 по открытым материалам этой версии? Модель использует общую видеокарту.'))return;
      area.querySelectorAll('button').forEach(b=>b.disabled=true);
      const note=area.querySelector('[data-review="'+mode+'"]')?.closest('section')?.querySelector('[role=status]') || area.querySelector('[role=status]');
      if(note)note.textContent=memo?'Идёт проверка ссылок и текста. Ожидание до трёх минут…':generate?'Qwen4 выбирает основания и вопросы. Ожидание до трёх минут…':'Проверяем доступность…';
      try{
        const result=await api('/'+rid+(memo?'/memo':'/review'),generate?
          {method:'POST',headers:{'X-MMA-Review':'confirm'}}:{},generate?180000:12000);
        if(!current())return;
        if(result.snapshot!==rid)throw Error('Версия отчёта изменилась.');
        area.innerHTML=renderReview(result,rid,{interactive:true});
        area.querySelectorAll('[data-review]').forEach(btn=>{
          btn.onclick=()=>checks(rid,ticket,btn.dataset.review);
        });
      } catch(e) {
        if(!current())return;
        const text=e.name==='TimeoutError'?'Время ожидания истекло. Повторный запрос не отправлен.':e.message;
        if(note)note.textContent=text;
        else area.innerHTML='<p>Проверка недоступна. Остальные разделы можно читать.</p><button data-review="refresh">Обновить статус</button>';
        const refresh=area.querySelector('[data-review=refresh]');
        if(refresh){refresh.disabled=false;refresh.onclick=()=>checks(rid,ticket);}
      }
    }
    const load=async(t,rid)=>{
      const ticket=++epoch;
      onSelect?.(null);
      start.disabled=true;
      try {
        for(let i=0;i<350 && root.isConnected && ticket===epoch;i++){
          const info=await api('/'+rid);
          if(ticket!==epoch)return;
          if(info.report){
            if(t.fresh){return await connectResearch(rid,onSelect);}
            t.running=null;
            if(!t.versions.includes(rid)){t.versions.unshift(rid);version.add(new Option(rid.slice(0,8),rid),0);}
            version.value=rid;
            output.innerHTML=renderReport(info.report);
            onSelect?.(rid,[info.report.deep?.company,info.report.ru].filter(Boolean).join(' · '));
            const d=info.report.deep;
            if(d?.identity && t.enabled && canUseInn){
              output.querySelectorAll('.rs-product article').forEach((el,k)=>{
                if(!k)return;
                const button=document.createElement('button');
                button.type='button';
                button.textContent='Исследовать это направление';
                button.onclick=()=>{
                  const found=topics.find(x=>x.inn===d.identity.inn && x.ru===d.products[k].ru && x.versions.length);
                  if(found){topic.value=found.key;topic.onchange();return;}
                  void submitPublic('product-'+rid+'-'+k);
                };
                el.append(button);
              });
            }
            void checks(rid,ticket);
            status.textContent='Сохранено · '+new Date(info.report.created_at).toLocaleString('ru-RU');
            return;
          }
          if(info.state!=='running'){
            t.running=null;
            status.textContent=info.message?info.message:info.state==='cancelled'?'Поиск остановлен.':'Поиск не завершён. Проверьте доступность источников.';
            return;
          }
          t.running=rid;
          stop.hidden=false;
          status.textContent=({registry:'Проверяем реквизиты в Checko',products:'Определяем продукты по сайту',contracts:'Проверяем договоры и заказы',industry:'Изучаем каталоги, отраслевые обзоры и статистику',rivals:'Сверяем названия на других сайтах',queue:'В очереди',search:'Идёт поиск материалов',followup:'Ищем недостающие данные',publications:'Читаю патентные публикации',analysis:'Сопоставляю данные'})[info.stage];
          await new Promise(resolve=>setTimeout(resolve,1800));
        }
        if(ticket===epoch)status.textContent='Обновите список для проверки статуса.';
      } catch(e){if(ticket===epoch)message(e);}
      finally{if(ticket===epoch){start.disabled=!t.enabled||!!t.running;stop.hidden=!t.running;}}
    };
    topic.onchange=()=>{
      epoch++;
      const t=selected();
      onSelect?.(null);
      start.hidden=!t.enabled;
      start.disabled=!t.enabled;
      stop.hidden=!t.running;
      version.replaceChildren(...t.versions.map((v,i)=>new Option('Версия '+(t.versions.length-i)+' · '+v.slice(0,6),v)));
      const exact=t.versions.includes(preferred);
      if(exact)version.value=preferred;
      preferred='';
      output.innerHTML='';
      status.textContent=t.running||version.value?'Загружаю исследование…':'Сохранённых версий нет.';
      if(t.running||version.value)load(t,exact?version.value:(t.running||version.value));
    };
    version.onchange=()=>{output.innerHTML='';return load(selected(),version.value);};
    start.onclick=async()=>{
      const t=selected();
      if(!confirm('Публичный поиск. До '+t.queries+' запросов к сервисам. Запустить?'))return;
      topic.disabled=version.disabled=start.disabled=true;
      try {
        const {run_id}=await api('',{method:'POST',headers:{'Content-Type':'application/json','Idempotency-Key':crypto.randomUUID()},body:JSON.stringify({topic:t.key})});
        await load(t,run_id);
      } catch(e){message(e);start.disabled=false;}
      finally{topic.disabled=version.disabled=false;}
    };
    let pending='';
    stop.onclick=()=>api('/'+(pending||selected()?.running)+'/cancel',{method:'POST'}).catch(message);
    if(form)form.onsubmit=async e=>{
      e.preventDefault();
      if(topic.disabled||pending)return;
      const inn=form.querySelector('input').value.trim();
      const saved=companies.find(c=>c.inn===inn && c.versions.length);
      if(saved){topic.value=saved.key;topic.onchange();return;}
      await submitPublic('inn-'+inn);
    };
    async function submitPublic(key){
      if(topic.disabled||pending)return;
      if(!confirm('Передать ИНН юридического лица в Checko и открытый поиск? До 34 поисковых запросов. Локальная модель получит материалы сайта.'))return;
      ++epoch;
      output.innerHTML='';
      status.textContent='Запускаю исследование…';
      topic.disabled=version.disabled=start.disabled=form.querySelector('button').disabled=true;
      try{
        const {run_id}=await api('',{method:'POST',headers:{'Content-Type':'application/json','Idempotency-Key':crypto.randomUUID()},body:JSON.stringify({topic:key})});
        pending=run_id;
        await load({fresh:true,enabled:true,versions:[]},run_id);
      }catch(err){message(err);}
      finally{pending='';stop.hidden=true;topic.disabled=version.disabled=form.querySelector('button').disabled=false;start.disabled=!selected()?.enabled;}
    };
    if(!topics.length){root.querySelector('.rs-controls:not(form)').hidden=true;return;}
    if(companies.length)topic.value=companies.find(c=>c.versions.length)?.key||topics[0].key;
    if(preferred && topics.some(t=>t.versions.includes(preferred)))topic.value=topics.find(t=>t.versions.includes(preferred)).key;
    topic.onchange();
  } catch(e){root.textContent='Не удалось открыть исследования. Проверьте соединение с сервером MMA.';}
}
