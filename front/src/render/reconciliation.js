import {projectBase,projectRequest} from '../api/documents.js';
import '../reconciliation.css';

const money=n=>Number(n).toLocaleString('ru-RU',{maximumFractionDigits:2})+' ₽';
const status={actual:'Факт',estimate:'Оценка',forecast:'Прогноз',budget:'Статус не указан'};
const role={model:'Модель',statement:'Отчётность',deck:'Презентация'};
const date=t=>new Date(t).toLocaleString('ru-RU',{dateStyle:'short',timeStyle:'short'});

export async function openReconciliation({page,deal,request,link,header,esc,base,address,target,submit}){
  const root=address+'-finance';
  const uid=target.slice('finance-'.length);
  const title=header('Сверка показателей',true);
  const dest=id=>root+'-'+id;
  if(!uid){
    const [library,recent]=await Promise.all([request(),request('/finance')]);
    const choices=()=>[...library.originals,...deal.files].filter(f=>!library.excluded.includes(f.id)&&/\.(pdf|xlsx|pptx)$/i.test(f.name));
    page.innerHTML=title+`<form class="fd-form sf fc">
      <section><h2>Материалы сделки</h2>
      <p class="muted">Выберите финансовую модель Excel для аудита. Чтобы сверить суммы, добавьте презентацию или отчётность. До шести файлов PDF, PowerPoint и Excel общим объёмом до 60 МБ.</p>
      <div data-files></div>
      <label class="sf-attach">Добавить в дата-рум<input type="file" multiple accept=".xlsx,.pdf,.pptx"></label></section>
      <button type="submit" class="btn primary">Сверить показатели</button><p role="status"></p></form>
      ${recent.length?`<section class="fd-group fc"><h2>Прошлые сверки</h2>
        ${recent.map(r=>`<a class="fd-item" href="${dest(r.id)}"><span><strong>${date(r.created)}</strong><span class="sub">${esc(r.files.join(', '))}</span></span></a>`).join('')}</section>`:''}`;
    const slot=page.querySelector('[data-files]'),picker=page.querySelector('input[type=file]');
    const message=page.querySelector('[role=status]'),send=page.querySelector('button[type=submit]');
    const selected=new Set();
    function show(){
      slot.innerHTML=choices().map(f=>`<div class="spread">
        <label><input type="checkbox" value="${esc(f.id)}" ${selected.has(f.id)?'checked':''}> ${esc(f.name)} (версия ${f.version})</label>
        <a href="${link(f)}">Скачать</a></div>`).join('')||'<p>Добавьте исходные документы.</p>';
    }
    show();
    slot.onchange=e=>e.target.checked?selected.add(e.target.value):selected.delete(e.target.value);
    picker.onchange=async()=>{
      const files=[...picker.files];
      if(files.length+selected.size>6){message.textContent='Выберите до шести документов.';picker.value='';return}
      picker.disabled=send.disabled=true;
      try{
        for(const file of files){
          const data=new FormData();data.append('file',file,file.name);
          message.textContent='Загружаем '+file.name;
          const updated=await projectRequest('','/deals/'+deal.id+'/files/'+deal.stage+'?revision='+deal.revision,'POST',data);
          const fresh=updated.files.find(f=>!deal.files.some(old=>old.id===f.id));
          if(fresh)selected.add(fresh.id);
          Object.assign(deal,updated);show();
        }
        message.textContent='';
      }catch(error){message.textContent=error.message}
      finally{picker.disabled=send.disabled=false;picker.value=''}
    };
    submit(async()=>{
      if(!selected.size||selected.size>6)throw new Error('Выберите от одного до шести документов.');
      if(selected.size===1&&!choices().some(f=>selected.has(f.id)&&/\.xlsx$/i.test(f.name)))throw new Error('Добавьте второй документ для сравнения или выберите книгу Excel.');
      picker.disabled=true;
      try{
        const result=await request('/finance','POST',{revision:deal.revision,files:[...selected]});
        if(result.files.some(f=>/\.xlsx$/i.test(f.name))){
          try{await request('/finance/'+result.id+'/audit','POST')}
          catch{ /* Keep the completed comparison available with the retry action. */ }
        }
        if(location.hash===root)location.hash=dest(result.id);
      }finally{picker.disabled=false}
    },'Сопоставляем периоды, единицы измерения и суммы.');
    return;
  }
  const r=await request('/finance/'+encodeURIComponent(uid));
  const evidence=i=>projectBase+base+'/finance/'+r.id+'/source/'+i;
  const source=i=>{
    const row=r.items[i],file=r.files[row.file];
    return `<a href="${evidence(i)}" target="_blank" rel="noopener">${esc(file.name)} (версия ${file.version}), ${esc(row.place)}</a>`;
  };
  const filter=type=>r.groups.filter(g=>g.result===type).sort((a,b)=>a.title.localeCompare(b.title,'ru')||a.period.localeCompare(b.period));
  const cell=i=>{
    const item=r.items[i];
    return `<div class="fc-cell"><span>${role[item.role]}<small>${status[item.status]}${item.visual?', с графика':''}</small></span>
       <strong>${money(item.rubles)}</strong><div>${source(i)}<small>${esc(item.quote)}</small></div></div>`;
  };
  const issue=g=>`<section class="fc-issue"><div class="spread"><h3>${esc(g.title)}, ${esc(g.period)}</h3><strong>Разница ${money(g.gap)}</strong></div>
     ${g.pair.map(cell).join('')}
     ${g.refs.length>2?`<details><summary>Другие упоминания (${g.refs.length-2})</summary>${g.refs.filter(i=>!g.pair.includes(i)).map(cell).join('')}</details>`:''}</section>`;
  const block=(type,name,hint)=>{
    const groups=filter(type);
    return groups.length?`<section class="fd-group"><h2>${name} (${groups.length})</h2>
       <p class="muted">${hint}</p>${groups.map(issue).join('')}</section>`:'';
  };
  const evidenceList=(type,name,hint)=>{
    const groups=filter(type);
    return groups.length?`<details class="fd-group" data-result="${type}"><summary>${name} (${groups.length})</summary>
      <p class="muted">${hint}</p>${groups.map(g=>`<details class="fc-detail"><summary>${esc(g.title)}, ${esc(g.period)}. ${money(r.items[g.refs[0]].rubles)}</summary>${g.refs.map(cell).join('')}</details>`).join('')}</details>`:'';
  };
  const interim=filter('single').filter(g=>g.refs.some(i=>r.items[i].role==='statement')&&g.period.includes('мес.')&&g.metric==='revenue');
  const changes=filter('versions').length+filter('internal').length+filter('conflict').length;
  page.innerHTML=title+`<div class="fc sf"><div class="spread"><span>${esc(deal.name)}, ${date(r.created)}</span><a class="btn" href="${root}">Новая сверка</a></div>
    <p class="fc-summary">${changes?'Различия по показателям ('+changes+'). ':filter('match').length?'Среди сопоставимых сумм расхождений нет. ':r.files.length===1?'Проверка одной книги. ':'Сопоставимых показателей в разных документах нет. '}${filter('match').length?'Совпадения между файлами ('+filter('match').length+').':''}</p>
    <div data-audit></div>
    ${r.notes.map(o=>`<p>${esc(r.files[o.file].name)}. ${esc(o.text)}</p>`).join('')}
    ${r.alerts.map(i=>`<p class="fc-issue"><strong>Проверьте название проекта</strong><br>${esc(r.items[i].quote)}. Лист исключён из сверки.<br>${source(i)}</p>`).join('')}
    ${block('conflict','Разные фактические данные','Сверьте отчётный период и состав компаний в расчёте.')}
    ${block('internal','Различия внутри файла','Сверьте формулы и исходные данные на этих листах. Нажмите на адрес ячейки, чтобы увидеть расчёт.')}
    ${block('versions','Разные оценки и прогнозы','Проверьте даты и сценарии расчёта. Разница между прогнозами сама по себе не доказывает ошибку.')}
    ${interim.length?`<details open class="fd-group"><summary>Выручка за неполный год</summary><p class="muted">Нет второго значения за те же месяцы. Годовые показатели исключены из сравнения с этими суммами.</p>${interim.map(g=>cell(g.refs[0])).join('')}</details>`:''}
    ${evidenceList('match','Совпадения между файлами','Учли округление. Совпадение источников не подтверждает исполнение прогноза.')}
    ${evidenceList('repeat','Повторения в одном файле','В разных местах указаны одинаковые суммы.')}
    ${evidenceList('single','Без пары для сверки','Для этих сумм нет второго значения с сопоставимым периодом и статусом.')}
    <details class="fd-group"><summary>Источники и границы сверки</summary>
    ${r.files.map((f,i)=>`<p><a href="${link(f)}">${esc(f.name)}, версия ${f.version}</a>. Найдено сумм (${r.counts[i]}).</p>`).join('')}
    <p>Проверяем рублёвые показатели. Excel читаем по сохранённым значениям, до 200 строк и 64 столбцов на видимый лист. Результаты пересчёта приведены отдельно в аудите.</p>
    <p>Читаем текст PDF и PowerPoint. Для графиков PDF используем подписи на странице и ранее сохранённые результаты распознавания. Графики требуют сверки с оригиналом. Принадлежность документов одной компании проверяет аналитик.</p>
    <p>EBITDA означает прибыль до вычета процентов, налогов и амортизации. Данные без отметки о статусе не подтверждают фактические суммы.</p></details></div>`;
  if(r.files.some(f=>/\.xlsx$/i.test(f.name))){
    const box=page.querySelector('[data-audit]');
    const path='/finance/'+r.id;
    let timer;
    function draw(a){
      clearTimeout(timer);
      if(!box.isConnected)return;
      const busy=['reading','writing'].includes(a?.status);
      const stale=busy&&Date.now()/1000-a.started>=660;
      const markup=renderAudit(r,a,{esc,source,href:projectBase+base+path+'/audit/source/'});
      const opened=[...box.querySelectorAll('details')].map(d=>d.open);
      let action='';
      if(!a||stale||a.status==='partial'||a.status==='failed'){
        action='<button class="btn" type="button" data-start>'+(a?'Повторить проверку':'Проверить финансовую модель')+'</button>';
      }
      const message=stale?'Проверка прервалась. Можно продолжить.':({
        reading:'Проверяем связи между формами и пересчитываем копию Excel.',
        writing:'Сверка готова. Qwen4 готовит заключение.',
        partial:'Часть пояснений не прошла проверку. Можно повторить запрос для пропущенных пунктов.',
        failed:a?.books?.length?'Заключение Qwen4 получить не удалось. Результаты расчётов сохранены.':'Не удалось завершить аудит. Повторите проверку.',
        unreadable:'Не удалось разобрать модель. Проверьте формат и размер книги.'
      })[a?.status]||'';
      box.innerHTML='<section class="fd-group fc-audit"><h2>Аудит финансовой модели</h2><p role="status">'+message+'</p>'+action+markup+'</section>';
      box.querySelectorAll('details').forEach((d,i)=>{if(i<opened.length)d.open=opened[i]});
      const button=box.querySelector('[data-start]');
      if(button)button.onclick=async()=>{
        button.disabled=true;
        try{await request(path+'/audit','POST');await refresh()}
        catch(error){box.querySelector('[role=status]').textContent=error.message;button.disabled=false}
      };
      if(busy&&!stale)timer=setTimeout(refresh,4000);
    }
    async function refresh(){
      if(!box.isConnected)return;
      try{
        const {audit}=await request(path);
        if(audit?.status===r.audit?.status&&['reading','writing'].includes(audit?.status)&&Date.now()/1000-audit.started<660){
          timer=setTimeout(refresh,4000);return;
        }
        r.audit=audit;draw(audit);
      }catch(error){box.querySelector('[role=status]').textContent=error.message+' Обновите страницу.'}
    }
    draw(r.audit);
  }
}

function renderAudit(r,a,{esc,source,href}){
  if(!a?.books)return '';
  const count=key=>a.books.reduce((n,b)=>n+(b.totals[key]||0),0);
  const links=ids=>ids.map(i=>{
    const row=a.refs[i],file=r.files[row.file];
    return `<a target="_blank" rel="noopener" href="${href+i}" title="${esc(file.name+', '+row.quote)}">${esc(row.place)}${row.rubles?' · '+money(row.rubles):''}</a>`;
  }).join(' · ');
  const original=ids=>ids.map(source).join(' · ');
  const tests=a.checks.flatMap(g=>g.checks);
  const gaps=tests.filter(t=>t.level!=='ok').length;
  const names={broken:'Повреждённые ссылки',error:'Другие ячейки с ошибками Excel',external:'Ссылки на внешние книги',uncached:'Нет сохранённого значения'};
  const issues=a.findings.map((row,i)=>{
    const note=a.opinion?.[i];
    return `<article><strong>${esc(row.title)}</strong><p>${esc(row.fact)}</p>
      <small>${links(row.refs)}${original(row.original)}</small>
      ${row.code==='range'?'<small>Возможны разные сценарии. Разница сама по себе не доказывает ошибку в прогнозе.</small>':''}
      ${note?`<p data-opinion><strong class="fc-question">Комментарий Qwen4</strong>${esc(note.impact)}</p>
      <p><strong class="fc-question">Что уточнить</strong>${esc(note.question)}</p>`:''}</article>`;
  });
  const stat=`<div class="fc-numbers"><span>Формул ${count('formulas').toLocaleString('ru-RU')}</span><span>Ячеек с ошибками ${count('broken')+count('error')}</span><span>Сверок ${tests.length}</span><span>Расхождений между формами ${gaps}</span></div>`;
  const bookName=i=>esc(r.files[i].name);
  const alerts=a.warnings.map(i=>`<p>Пропущена книга ${bookName(i)}. Проверьте формат и ограничения.</p>`).join('');
  if(!a.books.length)return alerts;
  const signals={range:'Разница между версиями выручки',margin:'Доля EBITDA в выручке',growth:'Рост выручки к предыдущему году'};
  const review=a.books.map(b=>modelReview(b.deep,{esc,links,name:bookName(b.file),multiple:a.books.length>1})).join('');
  return stat+alerts+review+`
    ${issues.length?`<h3>${a.opinion?'Заключение Qwen4':'Что требует проверки'}</h3>
      <p class="muted">MMA сверяет суммы по документам. ${a.opinion?'Пояснения модели требуют проверки по источникам.':''}</p>
      ${issues.slice(0,2).join('')}
      ${issues.length>2?`<details data-findings><summary>Остальные замечания (${issues.length-2})</summary>${issues.slice(2).join('')}</details>`:''}`
      :'<p>По доступным данным замечаний для заключения нет. Проверьте охват ниже.</p>'}
    <h3>Расчёты и источники</h3>
    <details data-formulas><summary>Формулы и ссылки Excel</summary>
      <p>Проверили сохранённые результаты. Внешние книги не открывали. Несколько ошибок могут иметь одну причину.</p>
      ${a.books.map(b=>`<h4>${bookName(b.file)}</h4>
        <p>Проверено формул ${b.totals.formulas||0}. По каждой группе показываем до 60 примеров, включая скрытые листы.</p>
        ${Object.entries(names).map(([k,title])=>b.totals[k]?`<p><strong>${title} (${b.totals[k]})</strong></p><small>${links(b.samples[k])}</small>`:'').join('')}`).join('')}
    </details>
    <details data-ties><summary>Баланс, прибыль и движение денег (${tests.length})</summary>
      <p>Сравниваем суммы за одинаковые периоды с одинаковым статусом. Разницы меньше копейки пропускаем. Отдельно отмечаем отклонения меньше рубля или 0,01 % от большей суммы.</p>
      ${a.checks.map(g=>`<details><summary>${a.books.length>1?bookName(g.file)+' · ':''}${esc(g.title)}. ${g.checks.length?'Совпадений '+g.checks.filter(t=>t.level==='ok').length+' из '+g.checks.length:'Нет сопоставимых строк'}</summary>
        ${g.checks.map(t=>`<p>${esc(t.period)} · ${status[t.status]} · ${t.level==='ok'?'Совпадает':(t.level==='small'?'Малая разница ':'Разница ')+money(t.gap)}</p><small>${links(t.refs)}</small>`).join('')}
      </details>`).join('')}
    </details>
    <details data-assumptions><summary>Допущения прогноза (${a.signals.length})</summary>
      <p>Повод запросить обоснование дают разница версий от 20 % к меньшей сумме, рост выручки от 50 % за год или доля EBITDA от 40 %. Эти пороги не доказывают завышение прогноза.</p>
      ${a.signals.map(t=>`<p>${signals[t.code]}, ${esc(t.period)} · <strong>${Number(t.percent).toLocaleString('ru-RU')} %</strong></p><small>${original(t.refs)}</small>`).join('')||'<p>Среди сопоставимых сумм таких отклонений не найдено.</p>'}
    </details>
    <p class="muted">Проверка охватывает сохранённые значения и типовые связи. Ошибки в методике расчёта могут остаться незамеченными.</p>`;
}

function modelReview(deep,{esc,links,name,multiple}){
  if(!deep)return '';
  if(deep.status==='failed')return '<p>Расширенный аудит этой книги прервался. Сверка сохранённых значений доступна ниже.</p>';
  const {calc,sections}=deep;
  const number=(n,d=2)=>Number(n).toLocaleString('ru-RU',{maximumFractionDigits:d});
  const percent=n=>n==null?'Нет оценки':number(n*100)+' %';
  const months=(n,t)=>n==null?(t.deficit?'Дольше прогноза':'Нет дефицита'):number(n,1)+' мес.';
  const millions=n=>number(n/1e6,2);
  const table=(title,labels,rows)=>`<div class="fc-ledger" tabindex="0" role="region" aria-label="${esc(title)}">
    <table><caption>${esc(title)}</caption><thead><tr>${labels.map(h=>`<th scope="col">${h}</th>`).join('')}</tr></thead>
    <tbody>${rows.map(([head,...cols])=>`<tr><th scope="row">${head}</th>${cols.map(c=>`<td>${c}</td>`).join('')}</tr>`).join('')}</tbody></table></div>`;
  function calcDetails(){
    if(calc.status!=='done')return '<p>Пересчёт Calc недоступен. Остальные проверки используют значения из файла.</p>';
    const counts=calc.counts;
    const label={match:'Числа совпали',changed:'Числа различаются',repeat:'Ошибка сохранилась',new_error:'Появилась ошибка',resolved:'Ошибка исчезла',fresh:'Получено число без сохранённого значения',unsupported:'В Calc нет сопоставимой формулы',text:'Текстовые ответы без числовой сверки'};
    const val=v=>v==null?'Нет числа':v==='error'?'Ошибка':v==='unsupported'?'Нет сравнения':number(v,10);
    return `<details data-recalc><summary>Пересчёт LibreOffice Calc. Совпало чисел ${number(counts.match||0)}, различий ${number(counts.changed||0)}</summary>
      <p>Проверили копию без сети и макросов. Оригинал не изменяли. Ошибка Excel может повлиять на другие результаты.</p>
      ${Object.entries(label).filter(([k])=>counts[k]).map(([k,v])=>`<p>${v} <strong>${number(counts[k])}</strong></p>`).join('')}
      ${calc.samples.length?table('До 20 примеров каждого типа в единицах книги',['Источник','В файле','В Calc','Результат'],calc.samples.map(s=>[links([s.ref]),s.status==='repeat'||s.status==='resolved'?'Ошибка':val(s.old),val(s.new),label[s.status]])):''}
      <p>Разницу в пределах одной десятимиллионной единицы или одной миллиардной от большего значения считаем округлением. Различия могут быть связаны с поддержкой функций Excel.</p></details>`;
  }
  function logic(part){
    const text=issue=>({
      exit:`В заголовке указан выход в конце ${esc(issue.year)} года. Последняя выплата датирована ${esc(issue.date)}. Сверьте дату сделки со сроком расчёта.`,
      blank:'Формулы ставки обращаются к пустой ячейке. Проверьте, от какой ставки отсчитывают отклонения.',
      flat:'При разных ставках оценка компании в таблице не меняется. Проверьте связь таблицы с исходной ставкой.',
      components:`За ${esc(issue.period)} свободный поток отличается от суммы его составляющих на ${money(Math.abs(issue.gap))}.`,
      irr:'Доходность по датам отличается от результата книги более чем на 0,01 процентного пункта.'
    })[issue.code];
    return part.issues.length?`<details data-logic><summary>Проверить логику расчёта (${part.issues.length})</summary>
      ${part.issues.map(t=>`<p>${text(t)}</p><small>${links(t.refs)}</small>`).join('')}</details>`:'';
  }
  function company(p){
    if(!p)return '<p>Для оценки окупаемости нужны свободные денежные потоки, ставка и непрерывный ряд прогнозных периодов.</p>';
    const names={base:'Базовый расчёт',sales:'Выручка −10 %',cost:'Расходы +10 %',both:'Оба изменения'};
    const base=p.cases[0],last=p.cases.at(-1),first=p.periods[0].period,end=p.periods.at(-1).period;
    const summary=c=>c.payback!=null?`покрывается за ${months(c.payback)}`:c.deficit?'не покрывается до конца прогноза':'не возникает';
    return `<div data-stress>
      <p>С учётом ставки ${percent(p.rate)} дефицит денежных потоков компании ${summary(base)}${base.payback==null?'': ' с начала прогноза'}.${last!==base?` При падении выручки на 10 % и росте расходов на 10 % дефицит ${summary(last)}.`:''}</p>
      ${table('Стресс-тест компании, млн ₽',['Сценарий','Максимальный дефицит','Сумма с учётом ставки','Простой срок','Со ставкой'],p.cases.map(c=>[names[c.code],millions(c.deficit),millions(c.present),months(c.simple,c),months(c.payback,c)]))}
      ${last===base?'<p>Для стресс-теста нужны выручка и EBITDA за каждый период.</p>':''}
      <details data-periods><summary>Допущения и потоки по периодам</summary>
      <p>Прогноз с ${esc(first)} по ${esc(end)}. Берём свободный денежный поток компании. Стоимость продажи бизнеса и остаточную стоимость исключаем.</p>
      <p>Расходы оцениваем как выручку за вычетом EBITDA. В каждом периоде меняем только один или оба показателя. Налоги, вложения и оборотный капитал оставляем без изменений.</p>
      <p>Суммируем потоки после деления каждого на (1 + ставка) в степени срока в годах. ${p.timing==='source'?'Сроки берём из книги.':'Используем конец периода.'} Ставка ${links([p.rate_ref])}.</p>
      <p>Дефицит равен наибольшему минусу накопленного потока без скидки на время. Для срока берём последний переход из минуса в плюс. Поток внутри периода распределяем равномерно.</p>
      ${table('Прогноз потоков, млн ₽',['Период',...p.cases.map(c=>names[c.code]),'Источники'],p.periods.map((t,i)=>[esc(t.period),...p.cases.map(c=>millions(c.details[i].flow)),links(t.refs)]))}
      ${table('Как ставка меняет сумму потоков',['Ставка','Сумма с учётом ставки, млн ₽'],p.sensitivity.map(s=>[percent(s.rate),millions(s.present)]))}
      <p>Ставку меняем на пять процентных пунктов. Это независимый тест базового прогноза без стоимости продажи компании.</p>
      </details></div>`;
  }
  function fund(flows){
    if(!flows.length)return '<p>Нет однозначного графика взносов и выплат фонда. Доходность фонда не рассчитана.</p>';
    const title={revenue:'По выручке',ebitda:'По EBITDA',dividends:'Дивиденды и выход',cash:'Поток инвестора'};
    return `<div data-fund>
      ${table('Прогноз для фонда, млн ₽',['Сценарий','Внесено','Выплаты','Возврат','Годовая доходность','Окупаемость'],flows.map(t=>[title[t.code],millions(t.paid),millions(t.returned),number(t.multiple)+'×',percent(t.irr),t.pay||'Нет возврата']))}
      <details data-dated><summary>Взносы, выплаты и проверка доходности</summary>
      <p>Считаем годовую ставку, при которой сумма потоков с учётом дат равна нулю. Год принимаем равным 365 дням. Возврат равен сумме выплат, делённой на вложения.</p>
      <p>Дата окупаемости соответствует выплате, после которой взносы покрыты до конца графика. Здесь нет предположения о равномерном поступлении денег.</p>
      ${flows.map(t=>`${table(title[t.code],['Дата','Сумма, ₽','Источники'],t.events.map(([d,v],i)=>[esc(d),money(v),links(t.refs[i])]))}
      <p>Расчёт MMA ${percent(t.irr)}. ${t.stated!=null?`В книге ${percent(t.stated)}. ${links([t.irr_ref])}.`:'Сопоставимая формула в книге не найдена.'}
      ${t.days!=null?`До возврата взносов ${t.days} дн.`:''}</p>`).join('')}
      </details></div>`;
  }
  return `<section class="fc-review" data-review><h3>${multiple?name:'Проверка расчётов'}</h3>
    ${calcDetails()}
    ${sections.map(part=>`${multiple||sections.length>1?`<strong>${esc(part.sheet)}</strong>`:''}${logic(part)}${company(part.projection)}${fund(part.fund)}`).join('')||'<p>Не удалось выделить денежные потоки с датами и единицами. Прогноз не рассчитан.</p>'}
    <p class="muted">Для независимого расчёта используем сохранённые данные книги. Сценарии показывают чувствительность прогноза. Фактические выплаты требуют подтверждения.</p>
  </section>`;
}
