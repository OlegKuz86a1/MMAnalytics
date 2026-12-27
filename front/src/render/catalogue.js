import {managesFunds} from '../api/fundScope.js';
import {projectRequest} from '../api/documents.js';
import {deleteAnalysis} from '../api/pitchDeck.js';

const esc=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const normalize=s=>String(s||'').toLocaleLowerCase('ru').replace(/ё/g,'е').replace(/[^a-zа-я0-9]/g,'');
const current=p=>p.report_date||p.updated_at||p.created_at;
const label={reading:'Чтение файлов',checking:'Сверка данных',report:'Сборка отчёта',done:'Отчёт готов',review:'Нужна проверка',idle:'Документы прочитаны',failed:'Ошибка обработки'};
const filters={all:'Все',running:'В работе',ready:'С отчётом',review:'Нужна проверка'};
const active=p=>['reading','checking','report'].includes(p.workflow.stage);
export function projectRoute(hash){
  const [route,key='',tab='']=hash.slice(1).split('/').map(s=>{try{return decodeURIComponent(s)}catch{return ''}});
  if(route==='pitch')return key?['project',key,'overview']:['new'];
  if(route==='materials')return ['room'];
  if(route==='report')return key?['project',key,'report']:['room'];
  if(route==='company')return ['library',key];
  if(route==='market')return ['tools','market',key];
  return ['project','projects','library','settings','new','tools','room','portfolio'].includes(route)?[route,key,tab]:['projects'];
}

export function projectRows(rows,query='',mode='all'){
  const q=normalize(query);
  return rows.filter(r=>{
    if(q&&!normalize([r.company,r.inn,r.filename,r.product,r.investment_title,r.comparison_label].join(' ')).includes(q))return false;
    if(mode==='all')return true;
    if(mode==='ready')return Boolean(r.brief_version)||r.workflow.stage==='done';
    if(active(r))return mode==='running';
    return mode==='review'&&r.workflow.stage!=='done';
  }).sort((a,b)=>Date.parse(current(b))-Date.parse(current(a)));
}

function row(p,icon){
  const stage=p.workflow.stage;
  const only=p.finance_only===true;
  const title=p.comparison_label||p.investment_title||(!only&&p.company)||p.filename.replace(/\.(pdf|docx|xlsx|pptx)$/i,'');
  const subtitle=only?'Финансы и сценарии':[p.inn?'ИНН '+p.inn:'',p.product,p.company?p.filename:''].filter(Boolean).join(' · ');
  const href='#project/'+encodeURIComponent(p.id);
  const date=new Date(current(p)).toLocaleDateString('ru-RU');
  const info=active(p)?p.workflow.message:
    !only&&p.coverage?.total?`${p.coverage.answered} из ${p.coverage.total} · ${date}`:date;
  return `<li class="project-row">
    <a class="project-main" href="${href}/report"><span class="project-mark">${icon('folder-simple',23)}</span>
      <span class="project-ident"><strong>${esc(title)}</strong><small>${esc(subtitle)}</small></span></a>
    <a class="project-count" href="${href}/documents" aria-label="Документы · ${esc(title)}">${icon('paperclip',16)} ${Number(p.file_count)}</a>
    <span class="project-status" data-stage="${stage}"><b>${icon(stage==='done'?'check-circle':active(p)?'clock':'warning-circle',16)}${esc(label[stage])}</b><small>${esc(info)}</small></span>
    <div class="project-open">${p.brief_version?`<a class="btn" href="${href}/report" aria-label="Отчёт по проекту ${esc(title)}">Отчёт ${icon('caret-right',13)}</a>`:`<a class="btn" href="${href}">Открыть</a>`}
      ${managesFunds()&&!active(p)?`<a class="icon" title="Перенести проект" aria-label="Перенести проект ${esc(title)}" href="#settings/transfer/project-${encodeURIComponent(p.id)}">${icon('folder-simple',16)}</a>`:''}
      <button type="button" class="icon" title="Удалить проект" aria-label="Удалить проект ${esc(title)}" data-remove="${esc(p.id)}" ${active(p)?'disabled':''}>${icon('trash',15)}</button>
    </div>
  </li>`;
}

export async function projects(el,query,icon){
  el.innerHTML=`<div class="project-heading spread"><h1>Проекты</h1><a class="btn primary" href="#new">${icon('plus',18)}Новый проект</a></div>
    <div class="catalogue-bar"><div class="catalogue-tabs" aria-label="Фильтр по статусу"></div>
      <label class="catalogue-search">${icon('magnifying-glass',18)}<input type="search" aria-label="Поиск проектов" placeholder="Проект, ИНН или продукт" maxlength="160"></label>
    </div><p role="status">Загружаю проекты…</p><ul class="project-list"></ul>`;
  const input=el.querySelector('input'),tabs=el.querySelector('.catalogue-tabs');
  const list=el.querySelector('ul'),status=el.querySelector('[role=status]');
  input.value=query||'';
  let data=[],mode='all',timer,loaded=false;
  const draw=()=>{
    if(!loaded)return;
    tabs.innerHTML=Object.entries(filters).map(([k,l])=>`<button data-mode="${k}" aria-pressed="${mode===k}">${l} <span>${projectRows(data,'',k).length}</span></button>`).join('');
    const shown=projectRows(data,input.value,mode);
    status.textContent=shown.length?'':data.length?'Проектов с такими условиями нет.':'Создайте первый проект и добавьте документы стартапа.';
    list.innerHTML=shown.map(p=>row(p,icon)).join('');
  };
  const load=async()=>{
    clearTimeout(timer);
    try{
      data=await projectRequest();
      if(!el.isConnected)return;
      loaded=true;
      draw();
    }catch(err){
      status.textContent=err.message;
      const retry=document.createElement('button');
      retry.className='textlink';retry.textContent='Повторить';retry.onclick=load;status.append(' ',retry);
    }
    if(el.isConnected&&data.some(active))timer=setTimeout(()=>{if(el.isConnected)load()},5000);
  };
  input.oninput=draw;
  tabs.onclick=e=>{const b=e.target.closest('[data-mode]');if(b){mode=b.dataset.mode;draw();}};
  list.onclick=async e=>{
    const button=e.target.closest('[data-remove]');
    if(!button)return;
    const project=data.find(p=>p.id===button.dataset.remove);
    if(!project ||active(project)||!confirm('Удалить проект «'+(project.company||project.filename)+'», его исходники, чат и версии анализа? Отдельно сохранённые документы сделки останутся в дата-руме.'))return;
    button.disabled=true;
    try{await deleteAnalysis(project.id);await load()}catch(err){button.disabled=false;status.textContent=err.message}
  };
  await load();
}
