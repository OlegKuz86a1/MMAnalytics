import {projectRequest} from '../api/documents.js';
import {citations} from './investment.js';

const esc=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const norm=s=>String(s||'').toLocaleLowerCase('ru').replace(/ё/g,'е');
const kinds={deck:'Документы проекта',accounts:'Финансовая отчётность',supply:'Закупки',registry:'Реестры',competitor:'Конкуренты',claim:'Заявления команды',web:'Публикации',market:'Исследования рынка',officer:'Сведения о руководителях'};
const status={contract:'Договор',accepted:'Приёмка',prices:'Запрос цен',partial:'Частично подтверждено',insufficient:'Недостаточно данных',conflict:'Расхождение',confirmed:'Подтверждено',likely:'Возможный конкурент',review:'Кандидат',direct:'Прямой конкурент',publication:'Отраслевая оценка'};
const date=value=>String(value||'').slice(0,10).split('-').reverse().join('.');
export function privateRows(rows,q){
  return rows.filter(x=>x.has_knowledge&&norm([x.filename,x.company,x.inn,x.product,x.comparison_label,x.knowledge_title].join(' ')).includes(norm(q).trim()));
}
export async function companyArchive(el,key,icon){
  el.innerHTML=`<h2>Анализ компаний</h2>
    <input type="search" class="archive-filter" aria-label="Поиск по компаниям" placeholder="Компания, файл или ИНН">
    <div class="material-rows" aria-live="polite"></div>`;
  const list=el.querySelector('.material-rows');
  const input=el.querySelector('input');
  input.value=key||'';
  try{
    const rows=await projectRequest('','?limit=500');
    const draw=()=>{list.innerHTML=privateRows(rows,input.value).map(r=>`<a href="#library/project/${encodeURIComponent(r.id)}">
      <strong>${esc(r.knowledge_title||r.company||r.filename)}</strong><small>${esc([r.knowledge_title?r.company:'',r.inn?'ИНН '+r.inn:'',r.company?r.filename:''].filter(Boolean).join(' · '))}</small>${icon('caret-right',16)}</a>`).join('')||
      '<p class="muted">Нет сохранённых материалов по этому запросу.</p>';};
    input.oninput=draw;draw();
  }catch{list.textContent='Не удалось открыть список компаний.';}
}

export function evidenceHTML(data,id,q='',type=''){
  return data.evidence.filter(x=>(!type||x.kind===type)&&norm([x.text,...x.sources.map(s=>s.file||s.url)].join(' ')).includes(norm(q).trim()))
    .map(x=>`<article><small>${esc([kinds[x.kind],status[x.status]].filter(Boolean).join(' · '))} · № ${esc(x.id)}</small>
      <p>${esc(x.text)}</p>${citations(x,data,id)}</article>`).join('')||'<p class="muted">По запросу ничего не найдено.</p>';
}

export function findingsHTML(data,id){
  return data.findings.filter(x=>x.text||x.lines.some(y=>!y.refs?.length)).map(x=>`<details><summary>${esc(x.title)}</summary>
    ${x.lines.filter(y=>!y.refs?.length).map(y=>`<p>${y.title?`<strong>${esc(y.title)}</strong><br>`:'' }${esc(y.text)}</p>${citations(y,data,id)}`).join('')}
    ${x.text?`<p><b>${esc(x.text)}</b></p>`:''}</details>`).join('');
}
export async function companyHistory(el,id){
  const versions=await projectRequest(id,'/knowledge');
  const project=`#project/${encodeURIComponent(id)}/report`;
  el.innerHTML=`<a href="#library" class="textlink">← База знаний</a>
    <section class="section knowledge-view"><div class="spread"><h1>История анализа</h1>
    <a class="textlink" href="${project}">Открыть текущий отчёт</a></div>
    ${versions.length?`<select aria-label="Версия заключения">${versions.map(x=>`<option value="${x.version}">Версия ${x.version} · ${esc(date(x.date))}</option>`).join('')}</select>`:'<p>Нет доступных версий для текущего набора документов.</p>'}
    <div data-edition aria-live="polite"></div></section>`;
  if(!versions.length)return;
  const select=el.querySelector('select'), body=el.querySelector('[data-edition]');
  const draw=async()=>{
    const version=Number(select.value);
    const head=versions.find(x=>x.version===version);
    body.textContent='Загружаю материалы…';
    try{
      const data=await projectRequest(id,'/knowledge?version='+version);
      if(version!==Number(select.value))return;
      body.innerHTML=`<h2>${esc(head.project||head.company||data.name)}</h2>
        <p class="muted">${esc([head.project?head.company:'',head.inn?'ИНН '+head.inn:'',data.name].filter(Boolean).join(' · '))}</p>
        <h3>Выводы по проекту</h3>
        <p><strong>${esc(head.decision||'Оценка сделки отсутствует.')}</strong></p><p>${esc(head.lead)}</p>
        ${head.checked?`<h3>Дополнительные выводы</h3>${data.findings.flatMap(x=>x.lines).filter(x=>x.refs?.length).map(y=>`<p><b>${esc(y.title)}</b></p><p>${esc(y.text)}</p>${citations(y,data,id)}`).join('')}`:''}
        <h3>Разделы отчёта</h3>
        ${findingsHTML(data,id)}
        <h3>Материалы проверки (${data.evidence.length})</h3>
        <p class="muted">Здесь собраны фрагменты документов и внешних источников. Несколько записей могут относиться к одному документу.</p>
        <div class="cluster"><input type="search" aria-label="Поиск по материалам" placeholder="Слово или сумма">
        <select aria-label="Тип материала"><option value="">Все материалы</option>${Object.entries(kinds).filter(([k])=>data.evidence.some(x=>x.kind===k)).map(([k,s])=>`<option value="${k}">${s}</option>`).join('')}</select></div>
        <div data-items></div>`;
      const input=body.querySelector('input'), filter=body.querySelector('select');
      const list=()=>{body.querySelector('[data-items]').innerHTML=evidenceHTML(data,id,input.value,filter.value);};
      input.oninput=list;filter.onchange=list;list();
    }catch{if(version===Number(select.value))body.textContent='Не удалось получить материалы этой версии.';}
  };
  select.onchange=draw;await draw();
}
