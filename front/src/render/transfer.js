import {currentTitle,selectedFund,fundURL,organization} from '../api/fundScope.js';
import {projectRequest} from '../api/documents.js';

const esc=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const unassigned='Без привязки';
const logLink='<a href="#settings/transfers">История переносов</a>';
const keys={filings:'Версии документов сделки',reports:'Версии отчёта',changes:'Записи в истории сделки',
  financial_checks:'Финансовые проверки',form_runs:'Документы по образцу',meetings:'Редакции заседаний',
  metrics:'Показатели',quarter_reports:'Квартальные отчёты',research:'Связанные исследования'};
export function destinations(funds,source){
  const to=funds.filter(f=>f.id!==source);
  if(source)to.push({id:'archive',title:unassigned});
  return to;
}

function contents(record,archived=false){
  const {project,deal,project_name,deal_name,counts}=record;
  const rows=Object.entries(keys).filter(([key])=>counts[key]);
  return `<section class="fd-part">
    <div><h2>${archived?'Перенесённые материалы':'Что перейдёт'}</h2>
      ${deal?`<p>Сделка «${esc(deal_name)}»</p>`:''}
      ${project?`<p>Проект «${esc(project_name)}»</p>`:''}
      ${project&&deal&&!archived?'<p class="muted">Проект и связанная сделка перейдут вместе.</p>':''}</div>
    ${rows.length?`<dl class="move-counts">${rows.map(([key,title])=>
       `<div class="spread"><dt>${title}</dt><dd>${Number(counts[key])}</dd></div>`).join('')}</dl>`:''}
    ${archived?'':`<p>${record.destination&&counts.access?
      `Материалы увидят управляющий и сотрудники выбранного фонда. Число учётных записей сотрудников · ${Number(counts.access)}.`:
      'Материалы будут доступны только управляющему.'}
      Прежние ссылки перестанут работать.</p>
    ${counts.meetings?'<p class="muted">Сохранённые редакции заседаний останутся без изменений. Для новых заседаний проверьте профиль комитета.</p>':''}
    ${counts.templates?'<p class="muted">Черновики можно будет скачать. Для выпуска документа потребуется действующий шаблон выбранного фонда.</p>':''}`}
  </section>`;
}

async function history(el){
  const rows=await organization('/transfers');
  if(!el.isConnected)return;
  el.innerHTML=`<a class="fd-return" href="#settings/funds">← Организация и фонды</a>
    <h1>История переносов</h1>
    <p class="muted">${rows.length?'Последние переносы. Названия фондов указаны на дату переноса.':'Переносов пока нет.'}</p>
    <div class="fd-form">${rows.map(r=>`<details class="fd-part">
      <summary><b>${esc(r.deal_name||r.project_name)}</b>
      <span class="sub">${esc(r.source_name)} → ${esc(r.destination_name)}</span>
      <span class="sub">${new Date(r.stamp).toLocaleString('ru-RU')} · ${r.actor==='owner'?'Управляющий':esc(r.actor)}</span></summary>
      ${contents(r,true)}
    </details>`).join('')}</div>`;
}

export async function showTransfer(el,directory,route,tab){
  el.classList.add('fund-docs','org-page');
  if(route==='transfers')return history(el);
  const match=/^(project|deal)-([a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12})$/.exec(tab);
  if(!match)throw Error('Откройте перенос из проекта или сделки.');
  const [,kind,key]=match;
  const deal=kind==='deal';
  const original=deal?await projectRequest('','/deals/'+key):await projectRequest(key,'/progress');
  if(!el.isConnected)return;
  const back=deal?'room/'+key:'project/'+key;
  const options=destinations(directory.funds,selectedFund);
  const title=deal?original.name:original.filename;
  el.innerHTML=`<a class="fd-return" href="#${back}">← ${deal?'К сделке':'К проекту'}</a>
    <h1>${deal?'Перенос сделки':'Перенос проекта'}</h1>
    <div class="fd-form">
      <div><h2>${esc(title)}</h2><p class="muted">Откуда · «${esc(currentTitle()||unassigned)}»</p></div>
      ${options.length?`<label>Куда перенести<select name="destination" required>
        <option value="">Выберите фонд</option>
        ${options.map(o=>`<option value="${esc(o.id)}">${esc(o.title)}</option>`).join('')}</select></label>`:
        '<a href="#settings/funds/add">Добавить первый фонд</a>'}
      <p role="status"></p><div data-plan hidden></div>
      <div class="cluster"><button type="button" class="btn primary" hidden>Подтвердить перенос</button>
        <a href="#${back}">Отмена</a></div>
    </div>`;
  const select=el.querySelector('select');
  if(!select)return;
  const preview=el.querySelector('[data-plan]');
  const status=el.querySelector('[role=status]');
  const button=el.querySelector('button');
  let generation=0,confirmation=null;
  select.onchange=async()=>{
    const id=++generation;
    button.hidden=preview.hidden=true;
    confirmation=null;
    status.textContent='';
    if(!select.value)return;
    const body={kind,key,source:selectedFund||null,destination:select.value==='archive'?null:select.value};
    status.textContent='Проверяем состав материалов…';
    try{
      const data=await organization('/transfers/preview',body,'POST');
      if(!el.isConnected||id!==generation)return;
      confirmation={...body,fingerprint:data.fingerprint};
      status.textContent='';
      preview.innerHTML=contents(data);
      button.textContent='Перенести в «'+data.destination_name+'»';
      preview.hidden=button.hidden=false;
    }catch(error){
      if(id===generation){
        status.textContent=error.message;
        select.value='';
      }
    }
  };
  button.onclick=async()=>{
    if(!confirmation||button.disabled)return;
    select.disabled=button.disabled=true;
    status.textContent='Переносим материалы…';
    try{
      const done=await organization('/transfers',confirmation,'POST');
      const to=fundURL(done.destination,done.deal?'room/'+done.deal:'project/'+done.project);
      el.innerHTML=`<h1>Перенос завершён</h1><div class="fd-form">
        <p role="status">${esc(done.deal_name||done.project_name)} · ${esc(done.destination_name)}</p>
        <div class="cluster"><a class="btn primary" href="${esc(to)}">${done.deal?'Открыть сделку':'Открыть проект'}</a>${logLink}</div></div>`;
    }catch(error){
      confirmation=null;
      select.value='';
      select.disabled=button.disabled=false;
      button.hidden=preview.hidden=true;
      status.textContent=error instanceof TypeError?'Нет связи с сервером. Проверьте историю переносов перед повтором.':error.message;
      status.insertAdjacentHTML('beforeend',' '+logLink);
    }
  };
}
