import {slideFindings} from './slideFindings.js';
import {investmentHTML,bindInvestment,citations} from './investment.js';
import {companySummary} from './reportEvidence.js';
import {intelligenceHTML} from './intelligence.js';
import {slideImageUrl} from '../api/pitchDeck.js';
import {draft as newQueue,fileURL,pickerHTML,previewFile,savedHTML,wirePicker} from './attachments.js';
import {projectBase,projectRequest,uploadDocuments,limits,excelHint} from '../api/documents.js';

const esc=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const missing='<span class="muted">Недостаточно информации.</span>';
const date=s=>new Date(s).toLocaleString('ru-RU',{dateStyle:'short',timeStyle:'short'});
const btn=(label,action,primary=false)=>`<button type="button" class="btn ${primary?'primary':''}" data-action="${action}">${label}</button>`;
export function evidence(a,link=null) {
  if (a.public) {
    let source;
    try {source=new URL(a.url)} catch {return missing}
    if (!['http:','https:'].includes(source.protocol)) return missing;
    return `<div class="response"><b>Нужно проверить.</b> ${esc(a.text)}
      <a target="_blank" rel="noopener noreferrer" href="${esc(a.url)}">${esc(source.hostname)} ↗</a> <small>${esc(a.place)}</small></div>`;
  }
  return `<div class="response">${a.literal?"<small>Цитата из документа</small><br>":""}${esc(a.text)}
    <details class="proof"><summary>${esc(a.file)} · ${esc(a.place)}</summary><blockquote>${esc(a.quote)}</blockquote>${typeof link==="function"?link(a):""}</details></div>`;
}
function files(id,list){
  return list.map((d,i)=>`<div class="doc-file">
    <a href="${esc(fileURL(id,i,d))}" download>${esc(d.name)}</a>
    <span class="muted">${i?'Вложение':'Основной документ'} · ${d.parts} фр.</span>
    ${d.empty.length?`<small>Нет текста в блоках ${esc(d.empty.join(', '))}</small>`:''}
    ${d.ocr.length?`<small>Сверьте распознанный текст в блоках ${esc(d.ocr.join(', '))}</small>`:''}
    </div>`).join('');
}
export function threadMessages(s){
  const current=new Set(s.files.map(f=>f.sha));
  const historical=m=>m.sources?.some(sha=>!current.has(sha))||m.answers.some(a=>a.file&&!s.files.some(f=>f.name===a.file));
  return s.messages.map(m=>`<div class="ask">${esc(m.question)}</div><div class="reply">
    ${historical(m)?'<small>Ответ из истории. Состав документов изменился.</small>':''}
    ${m.answers.map(a=>evidence(a)).join('')||missing}</div>`).join('');
}

function attachmentControls(s){
  return s.files.length<6?`${pickerHTML('additional')}<button class="btn primary" type="button" data-action="attach" hidden>Добавить в чат</button>`:'';
}
function attachmentTitle(id,s){
  return `<p class="muted">Нажмите на имя файла для просмотра. ${s.report?.finance_only===true?'Сейчас в отчёте только финансовый разбор.':'Чеко сверяет стартап по основному документу.'} Основной документ можно удалить только вместе с проектом.</p>
    <div class="attached"><strong>Материалы проекта · ${s.files.length} из 6</strong>${savedHTML(id,s.files)}</div>`;
}
const formats=`<details class="file-limits"><summary>Форматы и ограничения</summary>PDF, PPTX, DOCX и XLSX. ${limits} ${excelHint}</details>`;
export function documentsHTML(id,s){
  return `<section class="project-box">
    ${attachmentTitle(id,s)}
    <div class="project-question">${attachmentControls(s)}</div>
    ${formats}
  </section>`;
}
export function conversation(id,s){
  return `<section class="project-box">
    <div class="spread"><h2>Чат по документам</h2><div class="cluster">
    ${s.report||s.building?`<a class="btn primary" href="#report/${id}">Открыть отчёт</a>`:btn('Подготовить отчёт','create',true)}
    </div></div>
    ${attachmentTitle(id,s)}
    <div class="thread">${threadMessages(s)}</div>
    <form class="project-question">
    ${attachmentControls(s)}
    <textarea aria-label="Вопрос по документам" maxlength="1500" required placeholder="Например, какие продажи подтверждены договорами?" rows="2"></textarea>
    <div class="spread"><button class="btn" type="submit">Спросить модель</button></div></form>
    ${formats}
    <p role="status">${esc(s.state||s.error||(s.stale?'Изменились материалы или методология. Откройте отчёт для обновления.':''))}</p>
  </section>`;
}

export function highlightsHTML(items,link=()=>''){
  if(!items?.length)return '';
  return `<section class="form-section project-findings"><h2>Технология, риски и сверка</h2>
    ${items.map(row=>`<article>
    <small>${row.kind==='comparison'?'Нужно сверить':'По заявлению авторов'}</small>
    <h3>${esc(row.title)}</h3><p>${esc(row.text)}</p>
    ${row.note?`<p><b>Что проверить</b> · ${esc(row.note)}</p>`:''}
    ${(row.sources||[]).map(source=>{
      if(source.url){
        try{
          const url=new URL(source.url);
          if(!['http:','https:'].includes(url.protocol)||url.username||url.password)return '';
        }catch{return '';}
        return `<a href="${esc(source.url)}" target="_blank" rel="noopener noreferrer">${esc(source.label||source.url)} ↗</a>`;
      }
      const label=esc(source.file)+' · '+esc(source.place);
      if(!source.quote)return `<p><small>${label}</small> ${link(source)}</p>`;
      return `<details class="proof"><summary>${label}</summary>
        ${link(source)}<blockquote>${esc(source.quote)}</blockquote></details>`;
    }).join(' ')}
    </article>`).join('')}</section>`;
}
export function reportHTML(id,s,embedded=false) {
  const r=s.report;
  const waiting=s.state;
  const memo=r?.investment&&!s.stale;
  const only=r?.finance_only===true;
  const make=only?'Подготовить полный отчёт':r?'Обновить отчёт':'Подготовить отчёт';
  const cite=row=>row.sources.map(a=>{
    if(a.url){
      try{
        const u=new URL(a.url);
        if(['http:','https:'].includes(u.protocol)&&!u.username&&!u.password)return `<a href="${esc(u.href)}" target="_blank" rel="noopener noreferrer">${esc(u.hostname)} ↗</a>`;
      }catch{}
    }else if(a.file===r.name&&r.page_images?.includes(a.part)){
      return `<a href="${esc(slideImageUrl(id,a.part))}" target="_blank" rel="noopener noreferrer">Слайд ${esc(a.part)}</a>`;
    }
    return '';
  }).filter(Boolean).join(' · ');
  const outdated=s.stale?'Изменились материалы или методология. Обновите отчёт перед выгрузкой.':'';
  const refreshing=waiting&&r&&s.stale;
  const status=refreshing?'Обновляем отчёт по новым данным. Он появится здесь автоматически.':
    (embedded&&waiting?'':waiting||s.error||outdated)+(waiting&&r?' Показана предыдущая версия.':'');
  return `<div class="doc-report${embedded?' unified-report':''}">
    <div class="spread no-print">${embedded?(only?'<strong>Финансовое заключение</strong>':`<span class="muted">${r&&!refreshing?'Версия '+r.version+', '+date(r.date):''}</span>`):`<a href="#pitch/${id}">← Чат и документы</a>`}
    <div class="cluster">${waiting||(r?.comparison&&!s.stale&&!only)?'':btn(make,'create',!r||only)}
    ${r&&!s.stale&&!s.error&&!waiting?`<a class="btn" href="${projectBase}/${encodeURIComponent(id)}/docx?version=${r.version}">Скачать Word</a>${btn('Сохранить в PDF','print',true)}`:''}</div></div>
    <h1${embedded?' class="print-only"':''}>${only?'Финансовый отчёт':'Резюме проекта'}</h1>
    <p class="muted"${embedded?' hidden':''}${r?.methodology?' title="Методология '+esc(r.methodology.slice(0,8))+'"':''}>${esc(s.files[0].name)}${r?' · Версия '+r.version+' · '+date(r.date):''}</p>
    <p role="status">${esc(status)}</p>
    ${!r||s.stale?'':memo?investmentHTML(id,r):companySummary(r,cite)+intelligenceHTML(r,id,s.archive_batches)+(r.comparison?'':highlightsHTML(r.highlights,a=>cite({sources:[a]})))}
    ${r?.visual&&!s.stale&&!r.investment?.memo?.chapters?.length?`<div class="invest-memo im-company-report"><div class="im-content">${slideFindings(r.visual,row=>citations(row,r,id),esc)}</div></div>`:''}
    ${!embedded?files(id,s.files):''}
  </div>`;
}

export async function connectDocuments(el,id,report=false,queue=newQueue()) {
  if(!el)return;
  const request=(path,method,body)=>projectRequest(id,path,method,body);
  const showError=e=>{
    const target=el.querySelector('[role=status]')||el;
    target.textContent=e.message;
    target.scrollIntoView({block:'nearest'});
  };
  let s;
  try{s=await projectRequest(id)}catch(e){showError(e);return}
  if (!el.isConnected)return;
  const draft=el.querySelector('.project-question textarea')?.value||'';
  el.innerHTML=report?reportHTML(id,s):conversation(id,s);
  const status=el.querySelector('[role=status]');
  const draw=()=>connectDocuments(el,id,report,queue);
  if(s.state){
    el.querySelectorAll('button, input[type=file],.edit-note textarea').forEach(b=>b.disabled=true);
    setTimeout(()=>{if(el.isConnected)draw()},3000);
  }
  async function run(label,fn){
    if(el.ariaBusy==='true'||s.state)return;
    el.ariaBusy='true';
    status.textContent=label;
    try {await fn()}catch(e){showError(e)}finally{el.ariaBusy='false'}
  }
  const action=name=>el.querySelector('[data-action="'+name+'"]');
  if(action('create'))action('create').onclick=()=>run('Готовлю отчёт…',async()=>{
    await request('/report','POST');
    if(!el.isConnected)return;
    if(report)await draw();else location.hash='report/'+id;
  });
  if(!report){
    const form=el.querySelector('.project-question'),input=form.querySelector('textarea');
    input.value=draft;
    const thread=el.querySelector('.thread');
    thread.scrollTop=thread.scrollHeight;
    form.onsubmit=e=>{
      e.preventDefault();
      if(!input.value.trim()||s.state||queue.files.length)return;
      run('Ищу подтверждение в материалах…',async()=>{
        const question=input.value;
        await request('/ask','POST',{question});
        if(question===input.value)input.value='';
        await draw();
      });
    };
    bindAttachments(el,id,s,queue,run,draw);
    return;
  }
  bindReport(el,id,s,run,draw);
}

export function bindAttachments(el,id,s,queue,run,draw){
    const action=name=>el.querySelector('[data-action="'+name+'"]');
    const attach=action('attach');
    const request=(...args)=>projectRequest(id,...args);
    const form=el.querySelector('.project-question');
    const saved=el.querySelectorAll('.attached .file-card');
    saved.forEach((card,i)=>{
      const file=s.files[i];
      const preview=card.querySelector('[data-preview]');
      preview.disabled=false;
      preview.onclick=()=>previewFile(file,id,i);
      const remove=card.querySelector('.file-remove');
      if(!remove)return;
      remove.disabled=!!s.state;
      remove.onclick=()=>{
        if(!confirm('Удалить «'+file.name+'» из проекта? Следующий отчёт и новые ответы не будут использовать этот файл. В прежних версиях и сообщениях могут остаться цитаты.'))return;
        run('Удаляю вложение…',async()=>{
          await request('/files/'+(i+1)+'?sha='+encodeURIComponent(file.sha),'DELETE');
          await draw();
        });
      };
    });
    if(attach&&form?.querySelector('[data-picker]')?.querySelector('input[type=file]')){
      wirePicker(form.querySelector('[data-picker]'),queue,{
        main:false,saved:s.files,drop:form,disabled:!!s.state,
        onChange:q=>{
          const count=q.files.length;
          attach.hidden=!count;
          attach.textContent='Добавить в проект ('+count+')'+(s.report?' и обновить отчёт':'');
          const submit=form.querySelector('[type=submit]');
          if(submit)submit.disabled=!!s.state||!!count;
          if(action('create'))action('create').disabled=!!s.state||!!count;
          saved.forEach(card=>{
            const remove=card.querySelector('.file-remove');
            if(remove)remove.disabled=!!s.state||!!count;
          });
        }
      });
      attach.onclick=()=>run('Читаю вложения…',async()=>{
        if(!queue.files.length)return;
        await uploadDocuments(queue.files,id);
        Object.assign(queue,newQueue());
        await draw();
      });
    }
}

export function bindReport(el,id,s,run,draw){
  const action=name=>el.querySelector('[data-action="'+name+'"]');
  if(!s.report)return;
  bindInvestment(el);
  const review=s.report.identity_review;
  for(const button of el.querySelectorAll('[data-recipient]')){
    button.disabled=!!s.state||!review?.editable||!run;
    button.onclick=()=>{
      const inn=button.dataset.recipient;
      const item=review.candidates.find(c=>c.inn===inn);
      const prompt=inn?`Указать ${item.company} (ИНН ${inn}) получателем инвестиций? В отчёте будет отмечено, что компанию выбрал аналитик. Финансовые показатели останутся без изменений.`:'Снять отметку аналитика о получателе инвестиций?';
      if(!confirm(prompt))return;
      run('Сохраняем выбор…',async()=>{
        await projectRequest(id,'/recipient','POST',{revision:review.revision,inn});
        if(draw)await draw();
      });
    };
  }
  if(action('print'))action('print').onclick=()=>{
    const expandable=[...el.querySelectorAll('.im-basis-fold:not([open]),.im-eis-items:not([open]),.im-market-more:not([open]),.more-proof:not([open]),.data-appendix:not([open])')];
    expandable.forEach(d=>d.open=true);
    try{window.print()}finally{expandable.forEach(d=>d.open=false)}
  };
}
