import {managesFunds} from '../api/fundScope.js';
import {financeOverview} from './finance.js';
import {intelligenceHTML} from './intelligence.js';
import {getAnalysis, autoVerify, slideImageUrl} from '../api/pitchDeck.js';
import {searchNames} from './searchChoice.js';
import {projectRequest} from '../api/documents.js';
import {draft} from './attachments.js';
import {
  documentsHTML, threadMessages, reportHTML, bindAttachments, bindReport, evidence, highlightsHTML
} from './documents.js';
import {
  escapeHtml as esc, renderFlagsHTML, renderProgress, renderRivals, renderVerification,
  renderSlidePreview, renderSlideLinks, marketSources, insight, keyNumbers, questions, reviewFocus, salesTables
} from './pitchDeck.js';

const activeStages=['reading','checking','report'];
const labels={
  reading:'Читаем документы',checking:'Сверяем сведения',report:'Готовим отчёт',
  done:'Отчёт готов',review:'Нужна проверка',failed:'Обработка прервана',idle:'Документы обработаны'
};
const fields=s=>s?.report?.sections.flatMap(sec=>sec.fields)||[];
const currentVerification=r=>['review','failed','pending','checking'].includes(r.verification_state)?null:r.verification;
const brief=r=>({
  slides:[],facts:[],red_flags:[],...r.result,
  insights:r.reviewed_brief??r.result?.insights??[]
});

export function projectStage(record,s){
  if(record.status==='failed')return 'failed';
  if(record.status!=='done')return 'reading';
  if(['pending','checking'].includes(record.verification_state))return 'checking';
  if(s?.state && s.building)return 'report';
  const stage=record.workflow?.stage;
  if(activeStages.includes(stage))return stage;
  if(s?.error||stage==='failed')return 'failed';
  if(s?.stale||stage==='review'||['partial','review','failed'].includes(record.verification_state))return 'review';
  return s?.report?'done':'idle';
}

function title(record,s){
  const legal=s?.report?.finance_only===true?null:currentVerification(record);
  const name=s?.report?.comparison?.title||s?.report?.investment?.title||legal?.company||record.filename.replace(/\.(pdf|docx|xlsx|pptx)$/i,'');
  const facts=[legal?.company&&legal.company!==name?legal.company:'',legal?.profile?.inn?'ИНН '+legal.profile.inn:''];
  return `<h1>${esc(name)}</h1>${facts.some(Boolean)?`<p class="muted">${facts.filter(Boolean).map(esc).join(', ')}</p>`:''}`;
}

function companyProgress(record,stage){
  if(!activeStages.includes(stage))return '';
  const check=stage==='report'?currentVerification(record):null;
  const candidate=stage!=='report'?record.workflow?.candidate:null;
  const company=check||candidate;
  const inn=check?.profile?.inn||candidate?.inn;
  if(!company||!inn)return '';
  const label=check?'Чеко подтвердил ИНН '+esc(inn):'Предварительное совпадение в Чеко';
  const name=candidate?esc(company.company)+', ИНН '+esc(inn):esc(company.company);
  const source=/^https:\/\/checko\.ru\/company\/\d{13}$/.test(company.registry)?
    `<a href="${esc(company.registry)}" target="_blank" rel="noopener noreferrer">${name}</a>`:name;
  const row=(company.years||[]).filter(y=>Number.isSafeInteger(y.year)&&
    (Number.isFinite(y.revenue)||Number.isFinite(y.net_profit))).sort((a,b)=>b.year-a.year)[0];
  const money=n=>n.toLocaleString('ru-RU')+' ₽';
  const figures=row?[Number.isFinite(row.revenue)?'выручка '+money(row.revenue):'',
    Number.isFinite(row.net_profit)?(row.net_profit<0?'убыток ':'чистая прибыль ')+money(Math.abs(row.net_profit)):''
  ].filter(Boolean).join(', '):'';
  const links=(company.slides||[]).filter(n=>Number.isSafeInteger(n)&&n>0&&
    (candidate?record.filename?.toLowerCase().endsWith('.pdf'):record.result?.slides?.some(s=>s.number===n&&s.has_image)))
    .map(n=>`<a href="${esc(slideImageUrl(record.id,n))}" target="_blank" rel="noopener noreferrer" aria-label="Слайд ${n}">${n}</a>`);
  const filing=/^https:\/\/bo\.nalog\.gov\.ru\/download\/bfo\/pdf\/\d+$/.test(row?.url)?
    ` <a href="${esc(row.url)}" target="_blank" rel="noopener noreferrer">Отчётность ФНС</a>`:'';
  return `<span><strong>${label}</strong> · ${source}${company.ogrn?' · ОГРН '+esc(company.ogrn):''}</span>
    ${company.basis||check?.binding?`<span>${esc(company.basis||check.binding)}</span>`:''}
    ${links.length?`<span>${links.length>1?'Слайды':'Слайд'} ${links.join(', ')}</span>`:''}
    ${figures?`<span>За ${row.year} год ${figures}.${filing}</span>`:''}`;
}

function writerStatus(record,s,active){
  if(record.analysis_model!=='gigachat-708b')return '';
  const review=s?.report?.investment?.memo?.cloud_review;
  if(active||s?.stale||!s?.report)return 'Для выводов выбрана GigaChat 708B. Документы и источники проверяет Qwen4.';
  if(!review)return 'В этом отчёте нет заключений GigaChat 708B. Показаны результаты локального анализа.';
  const reasons={offline:'Прервалась связь с ноутбуком.',busy:'Cloud.ru временно ограничил запросы.',limit:'Исчерпан лимит Cloud.ru.',disabled:'Подключение отключено.',no_sources:'Не хватило подтверждённых сведений.'};
  if(review.error)return 'GigaChat 708B не подготовила выводы. '+(reasons[review.error]||'Сервис не вернул полный ответ.')+' Показан локальный анализ.';
  const n=Number(review.sections)||0;
  if(!n&&!review.summary)return 'Выводы GigaChat 708B не прошли сверку с источниками. Показан локальный анализ.';
  return 'GigaChat 708B · Проверенные выводы по разделам — '+n+' из 9.'+(review.summary?' Общий тезис прошёл сверку.':'')+' Остальные материалы подготовлены локально.';
}

export function progressHTML(record,s,tab){
  const stage=projectStage(record,s);
  const active=activeStages.includes(stage);
  const writer=writerStatus(record,s,active);
  const service=Object.hasOwn(searchNames,record.search_provider)?searchNames[record.search_provider]:null;
  const only=s?.report?.finance_only===true;
  const note=(stage==='reading'||record.status==='failed')?'':s?.state||s?.error||record.error_message||
    (s?.stale?'Состав материалов изменился. Для выгрузки обновите отчёт.':record.workflow?.message||record.verification_message);
  const decision=!s?.stale&&s?.report?.identity_review?.selection;
  const log=active&&record.workflow?.progress;
  const elapsed=log?Math.floor(log.seconds/60)+' мин '+(log.seconds%60)+' с':'';
  const warning=stage==='report'&&['review','failed'].includes(record.verification_state);
  const steps=active?activeStages.map((key,i)=>{
    const passed=activeStages.indexOf(stage)>i;
    const issue=key==='checking'&&warning;
    return `<li ${key===stage?'aria-current="step"':passed&&!issue?'class="finished"':''}>
      <span class="stage-icon">${issue?'!':passed?'✓':i+1}</span>${issue?'Сверка не завершена':labels[key]}</li>`;
  }).join(''):'';
  const links=!active&&s?.report&&!s.stale&&!s.error&&!s.state&&record.status==='done';
  const key=encodeURIComponent(record.id);
  const title=only&&stage==='done'?'Финансовый отчёт готов':labels[stage];
  return `<div class="venture-stage" data-step="${stage}">
    ${steps?`<ol>${steps}</ol>`:`<strong>${title}</strong>`}
    ${warning?`<span>${esc(record.verification_message||'Компания не подтверждена.')} Анализ документов продолжается.</span>`:''}
    ${service?`<span>Выбран поиск через ${service}</span>`:''}
    ${writer?`<span>${esc(writer)}</span>`:''}
    ${companyProgress(record,stage)}
    ${decision&&stage==='review'&&!s.error&&!s.state?'<span>Получателя указал аналитик. Проверьте условия сделки.</span>':note&&note!==labels[stage]?`<span>${esc(note)}</span>`:''}
    ${log?`<span>В работе ${elapsed} · Сохранено результатов: ${Number(log.completed)}${log.partial?' · Требуют проверки: '+Number(log.partial):''}</span>
      ${log.heartbeat>45?'<span>Сервер давно не обновлял статус. Проверяем связь.</span>':''}`:''}
    ${stage==='reading'||record.status==='failed'?renderProgress(record):''}
    ${record.status==='failed'?'<a href="#new">Загрузить документы заново</a>':''}
    ${links?`<div class="im-project-links"><a href="#room/project/${key}">Дата-рум</a></div>`:''}
  </div>`;
}

function citations(r,keys) {
  return keys.map(k=>r.insights.find(i=>i.section===k)).filter(Boolean).map(insight).join('');
}

function answersHTML(s,keys){
  if(!s?.report||s.stale)return '';
  return fields(s).filter(f=>keys.includes(f.id)&&(f.answers.length||f.note)).map(f=>
    `<article class="pd-claim"><strong>${esc(f.question)}</strong><div>
      ${f.note?`<p><b>Уточнение аналитика</b> · ${esc(f.note)}</p>`:''}
      ${f.answers.map(a=>evidence(a,source=>source.file===s.report.name&&source.part?renderSlideLinks([source.part]):'')).join('')}
    </div></article>`
  ).join('');
}

export function overviewHTML(record,s) {
  if(s?.report?.finance_only===true)return financeOverview(record.id,s.report,s.stale);
  const r=brief(record);
  const ask=questions(r);
  const profile=citations(r,['description','product','buyers','business','demand'])||
    answersHTML(s,['description','product','buyers'])||'<p>Недостаточно информации о продукте. Добавьте описание проекта.</p>';
  const terms=citations(r,['team','finance','deal']);
  const check=currentVerification(record);
  const concerns=[...(check?.rows||[]),...(check?.reviewed||[])].filter(x=>x.kind!=='match');
  const risks=answersHTML(s,['techrisk','competition','money','otherRisk']);
  const scans=r.slides.filter(slide=>slide.ocr_used).length;
  const failed=r.slides.filter(slide=>slide.error||(slide.skipped&&!slide.text?.trim())).map(slide=>slide.number);
  return `<div class="pd-report pd-columns">
    <div>
      <section><h2>О проекте</h2><p class="pd-caption">По данным основного документа. Нажмите на номер, чтобы проверить источник.</p>
        ${failed.length?`<p class="pd-focus">Сверьте с оригиналом ${renderSlideLinks(failed)}. Часть данных могла не попасть в отчёт.</p>`:''}
        ${scans?`<p class="pd-caption">Распознано сканов ${scans} из ${r.slides.length}. Сверьте цифры с оригиналом.</p>`:''}
        ${profile}${reviewFocus(r)}</section>
      ${keyNumbers(r)}
      ${terms?`<section><h3>Команда и условия сделки</h3>${terms}</section>`:''}
      ${salesTables(r.checks)}
    </div>
    <div>
      <section><h3>Что проверить</h3>
        ${concerns.length?`<ul class="venture-concerns">${concerns.map(row=>`<li><strong>${esc(row.title)}</strong>${row.note?`<p>${esc(row.note)}</p>`:''}</li>`).join('')}</ul>`:''}
        ${check?.registry&&/^https:\/\/checko\.ru\/company\/\d+$/.test(check.registry)?`<a class="textlink" href="${esc(check.registry)}" target="_blank" rel="noopener noreferrer">Карточка Чеко</a>`:''}
        ${risks?`<details><summary>Риски по документам</summary>${risks}</details>`:''}
        <div class="venture-flags">${renderFlagsHTML(r.red_flags)}</div>
      </section>
      ${ask?`<section><h3>Вопросы основателям</h3><ol>${ask}</ol></section>`:''}
    </div>
  </div>`;
}

export function researchHTML(record,s,inline=false){
  if(s?.report?.finance_only===true)return financeOverview(record.id,s.report,s.stale);
  const r=brief(record);
  const v=currentVerification(record);
  // A prior registration may refer to a different startup. Do not mix it with fresh evidence.
  const searching=record.workflow?.stage==='report'&&!s?.report;
  const source={...record,verification:v&&s?.report?.intelligence?.diligence?
    {...v,alerts:v.alerts.map(x=>x.startsWith('Сравнение конкурентов')?'При первичном отборе. '+x:x)}:v};
  const stats=v?.rival_stats?.comparison;
  const retryComparison=s?.report&&!s.state&&!s.stale&&v?.rival_stats?.pages&&v?.competitor?.length&&
    !v.from_cache&&(!stats||stats.partial||stats.timed_out||stats.pending||!stats.reviewed);
  const market=answersHTML(s,['market','ru','world','growth','actual','plan','demand','pipeline','rivals','comparison'])||
    citations(r,['market','demand','rivals']);
  const highlights=s?.stale?[]:s?.report?.highlights?.filter(row=>['technology','risk'].includes(row.kind));
  const technology=highlights?.length?highlightsHTML(highlights,
    a=>a.file===record.filename&&a.part?renderSlideLinks([a.part]):''):
    `<section><h3>Технология и испытания</h3>${
      answersHTML(s,['ready','prototype','cert','tests','acts','protect','techrisk','pilot','ip','patents'])||
      citations(r,['technology'])||'<p>Недостаточно информации. Запросите протоколы испытаний и сведения о готовности продукта.</p>'
    }</section>`;
  return `<div data-project-links></div><div class="pd-report">
    ${!s?.stale&&!s?.state&&record.auto_enabled&&s?.report?.intelligence?.topic?
      '<button class="btn no-print" type="button" data-study>Обновить проверку конкурентов</button>':''}
    ${!inline&&!s?.stale&&(v||s?.report?.intelligence?.anchor||s?.report?.claim_check)?intelligenceHTML(s?.report,record.id,s?.archive_batches):''}
    ${inline?'':`<section><h3>Рынок и спрос</h3>
      ${searching?'<p class="pd-focus">Сейчас показаны сведения из документов. Результаты поиска рынка и конкурентов появятся после сборки отчёта.</p>':''}
      <p class="pd-caption">Условия договоров и прогнозы продаж требуют отдельной проверки.</p>
      ${market||'<p>В материалах недостаточно сведений о рынке и покупателях.</p>'}
      ${!s?.stale&&s?.report?.intelligence?.topic&&(v?.market?.length||v?.library?.length)?`<details><summary>Фрагменты первичного поиска</summary>${marketSources(v)}</details>`:marketSources(v)}
    </section>`}
    ${renderVerification(source,true)||'<section><h3>Внешняя сверка</h3>Нет подтверждённых сведений о компании.</section>'}
    ${inline?'':technology}
    ${retryComparison&&!s?.report?.intelligence?.diligence?`<section class="no-print"><h3>Нужна дополнительная сверка конкурентов</h3>
      <p>Проверка части сайтов не завершена. Можно повторить сравнение найденных предложений без нового поиска и запроса в Чеко.</p>
      <button type="button" class="btn" data-recompare>Повторить сравнение</button></section>`:''}
    ${v?.rival_stats?.pages&&s?.report?.intelligence?.topic&&!s.stale?`<details><summary>Первичный отбор сайтов и все сравнения</summary>${renderRivals(v)}</details>`:renderRivals(v)}
  </div>`;
}

export function projectFrame(id,tab){

  return `<div class="spread no-print"><a href="#projects" class="venture-back">← Проекты</a>
    ${managesFunds()?`<a class="textlink" href="#settings/transfer/project-${encodeURIComponent(id)}">Перенести проект</a>`:''}</div>
    <header class="venture-title no-print"><p>Загружаем проект…</p></header>
    <div class="venture-controls no-print">
      <strong>Отчёт по проекту</strong>
      <button class="btn" data-chat type="button" disabled aria-haspopup="dialog">
        <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" aria-hidden="true">
          <path d="M5 18H3V5a1 1 0 0 1 1-1h16a1 1 0 0 1 1 1v12a1 1 0 0 1-1 1h-9l-6 4zM7 9h10M7 13h7"/>
        </svg> Чат проекта</button>
    </div>
    <div class="venture-progress no-print" role="status"></div>
    <p class="venture-alert no-print" role="alert"></p>
    <div class="venture-content"></div>
    <dialog class="venture-chat project-session" aria-label="Чат проекта">
      <header class="spread"><h2>Чат проекта</h2><form method="dialog"><button class="btn">Закрыть</button></form></header>
      <div class="thread"></div>
      <form class="venture-ask">
        <textarea required rows="3" maxlength="1500" aria-label="Вопрос по проекту" placeholder="Например, какие продажи подтверждены договорами?"></textarea>
        <div class="spread"><small role="status"></small><button type="submit" class="btn primary">Спросить</button></div>
      </form>
    </dialog>
    <dialog id="pd-dialog" aria-label="Исходный слайд">
      <form method="dialog" class="flex justify-end"><button type="submit" autofocus>Закрыть</button></form>
      <div id="pd-source"></div>
    </dialog>`;
}

// Temporary drafts stay in memory while navigating this project. None enter localStorage.
let activeDraft;
function projectDraft(id){
  if(activeDraft?.id!==id)activeDraft={id,files:draft(),question:'',pending:null};
  return activeDraft;
}

export async function openVenture(main,id,tab='report'){
  let expandFiles=tab==='documents';
  tab='report';
  const memory=projectDraft(id);
  main.classList.add('venture');
  main.innerHTML=projectFrame(id,tab);
  const find=selector=>main.querySelector(selector);
  const content=find('.venture-content');
  const alive=()=>content.isConnected;
  const notice=find('.venture-alert');
  const progress=find('.venture-progress');
  const chat=find('.venture-chat');
  const thread=find('.thread');
  const ask=find('.venture-ask');
  const input=ask.querySelector('textarea');
  const hint=ask.querySelector('[role=status]');
  const send=ask.querySelector('button');
  let timer,record,session,locked=true,reading=false;
  input.value=memory.question;
  input.oninput=()=>{memory.question=input.value;};
  find('[data-chat]').onclick=()=>{
    chat.showModal();
    thread.scrollTop=thread.scrollHeight;
    input.focus();
  };

  function showError(message) {
    notice.textContent=message+' ';
    const retry=document.createElement('button');
    retry.className='textlink';
    retry.textContent='Обновить статус';
    retry.onclick=()=>load();
    notice.append(retry);
  }

  async function run(label,action,{refresh=true}={}){
    if(locked||reading||memory.pending||!alive())return;
    clearTimeout(timer);
    content.inert=true;
    send.disabled=true;
    const target=chat.open?hint:notice;
    target.textContent=label;
    if(!chat.open)target.scrollIntoView({block:'nearest'});
    memory.pendingLabel=label;
    const job=Promise.resolve().then(action);
    memory.pending=job;
    try{
      await job;
      memory.pending=null;
      target.textContent='';
      if(refresh&&alive())await load();
    }catch(error){
      if(chat.open)hint.textContent=error.message;
      else showError(error.message);
    }finally{
      if(memory.pending===job)memory.pending=null;
      content.inert=false;
      send.disabled=locked;
    }
  }

  ask.onsubmit=e=>{
    e.preventDefault();
    const question=input.value;
    if(!question.trim())return;
    run('Сверяем с материалами…',async()=>{
      const message=await projectRequest(id,'/ask','POST',{question});
      if(memory.question===question)input.value=memory.question='';
      if(alive()){
        session.messages.push(message);
        thread.innerHTML=threadMessages(session);
        thread.scrollTop=thread.scrollHeight;
      }
    },{refresh:false});
  };

  function bindSources(){
    content.querySelectorAll('[data-slide]').forEach(button=>{
      button.onclick=()=>{
        find('#pd-source').innerHTML=renderSlidePreview(id,record.result,Number(button.dataset.slide));
        find('#pd-dialog').showModal();
      };
    });
    const retry=find('#pd-auto');
    const compare=find('[data-recompare]');
    const study=find('[data-study]');
    if(study)study.onclick=()=>run('Проверяем поставщиков и сторонние публикации…',
      ()=>projectRequest(id,'/rivals?version='+session.report.version,'POST'));
    if(compare)compare.onclick=()=>run('Сопоставляем предложения…',
      ()=>projectRequest(id,'/comparison?version='+session.report.version,'POST'));
    if(retry)retry.onclick=()=>run('Запускаем сверку…',()=>autoVerify(id));

  }

  async function showTab(){
    if(!session){content.replaceChildren();return;}
    const s={...session,state:session.state||(memory.pending?memory.pendingLabel:'')||(locked?labels[projectStage(record,session)]:'')};
    const noRedraw=async()=>{}; // run() refreshes the whole project once after every successful action.
    content.classList.toggle('project-session',true);
    const filesOpen=expandFiles||content.querySelector('details.project-files[open]')?.open||memory.files.files.length>0;
    const unresolved=record.auto_enabled&&!s.state&&!s.report?.comparison&&!s.report?.finance_only&&
      !currentVerification(record)&&record.status==='done';
    content.innerHTML=`<details class="project-files no-print"${filesOpen?' open':''}>
      <summary>Документы проекта (${s.files.length})</summary>${documentsHTML(id,s)}</details>`+
      (locked&&!s.report?'':reportHTML(id,s,true));
    const cloudError=s.report?.investment?.memo?.cloud_review?.error;
    if(!locked&&!s.stale&&cloudError&&cloudError!=='no_sources'&&!find('[data-action="create"]')){
      content.insertAdjacentHTML('afterbegin','<button class="btn" type="button" data-action="create">Повторить подготовку отчёта с GigaChat</button>');
    }
    const create=find('[data-action="create"]');
    if(create)create.onclick=()=>unresolved?
      run('Ищу юрлицо и обновляю отчёт…',()=>autoVerify(id)):
      run('Готовим отчёт…',()=>projectRequest(id,'/report','POST'));
    bindAttachments(content,id,s,memory.files,run,noRedraw);
    bindReport(content,id,s,run);
    bindSources();
    expandFiles=false;

  }

  async function load(poll=false){
    if(!alive()||reading)return;
    clearTimeout(timer);
    reading=true;
    try{
      if(poll){
        const next=await projectRequest(id,'/progress');
        if(!alive())return;
        const stage=next.workflow?.stage;
        if(stage===record.workflow?.stage&&activeStages.includes(stage)
          &&next.verification_state===record.verification_state){
          notice.textContent='';
          progress.innerHTML=progressHTML({...record,...next},null,tab);
          timer=setTimeout(()=>load(true),3000);
          return;
        }
      }
      const data=await getAnalysis(id);
      if(!alive())return;
      const snapshot=data.status==='done'?await projectRequest(id):null;
      if(!alive())return;
      record=data;
      session=snapshot;
      const stage=projectStage(record,session);
      locked=!!memory.pending||!!session?.state||activeStages.includes(stage);
      notice.textContent=memory.pending?memory.pendingLabel:'';
      find('.venture-title').innerHTML=title(record,session);
      progress.innerHTML=progressHTML(record,session,tab);
      find('[data-chat]').disabled=!session;
      send.disabled=locked;
      hint.textContent=locked?'Дождитесь окончания обработки.':'';
      const prompt=session?.report?.finance_only===true?'Задайте вопрос по финансовым данным из документов проекта.':'Задайте вопрос о фактах из документов и внешних источников этого проекта.';
      thread.innerHTML=session?threadMessages(session)||`<p class="muted">${prompt}</p>`:'';
      thread.scrollTop=thread.scrollHeight;
      reading=false;
      await showTab();
      if(!memory.pending&&locked&&alive())timer=setTimeout(()=>load(true),3000);
    }catch(error){
      if(!alive())return;
      if(poll&&locked){
        notice.textContent='Не получили статус. Повторим запрос через 5 секунд.';
        timer=setTimeout(()=>load(true),5000);
        return;
      }
      showError(error.message);
      if(!record)find('.venture-title').innerHTML='<h1>Проект недоступен</h1>';
    }finally{
      reading=false;
    }
  }

  // During an in-flight write, render a read-only snapshot so file previews stay accessible.
  const previous=memory.pending;
  await load();
  if(previous&&alive()&&locked){
    const failure=await previous.then(()=>null,error=>error);
    if(!alive())return;
    await load();
    if(failure)showError(failure.message);
  }
}
