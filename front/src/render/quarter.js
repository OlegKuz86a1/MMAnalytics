import {projectBase,projectRequest,fileTypes} from '../api/documents.js';
import {stages} from './deals.js';
import '../quarter.css';

const esc=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const formats={docx:'Word',xlsx:'Excel',both:'Word и Excel'};
const fields={plan:'План',actual:'Факт'};
const money=n=>n==null?'—':Number(n).toLocaleString('ru-RU',{maximumFractionDigits:2})+' ₽';
const stamp=s=>new Date(s).toLocaleString('ru-RU',{dateStyle:'short',timeStyle:'short'});
const periodLabel=p=>p.slice(-1)+' кв. '+p.slice(0,4);
const base=d=>'/deals/'+d.id;
const url=d=>base(d)+'/reports';
const href=(d,id='')=>'#room/'+d.id+'/prepare'+(id?'-quarter-'+id:'');
const fileLink=(d,id)=>projectBase+base(d)+'/files/'+id;
const request=(d,path='',method='GET',body)=>projectRequest('',url(d)+path,method,body);
const output=r=>Object.keys(r.outputs).length>0;
const status=r=>output(r)?'Выпущен':'Черновик';
const label=r=>r.formats.map(k=>formats[k]).join(' и ');

export async function openQuarter(page,deal,tab){
  const list=await request(deal);
  if(tab==='prepare')return create(page,deal,list);
  const state=await request(deal,'/'+encodeURIComponent(tab.slice('prepare-quarter-'.length)));
  review(page,deal,list,state);
}

function create(page,d,list,parent){
  const date=new Date(),current=parent?.period||date.getFullYear()+'-Q'+(1+Math.floor(date.getMonth()/3));
  const mode=parent?.formats.length===1?parent.formats[0]:'both';
  const excluded=new Set(list.flatMap(s=>Object.values(s.outputs)));
  const selected=new Set(parent?.files.map(f=>f.id)||[]);
  const token=crypto.randomUUID();
  page.innerHTML=`<div class="spread">
    <a class="fd-return" href="#room/${d.id}">← ${esc(d.name)}</a>
    <a class="fd-return" href="#room/${d.id}/prepare-summary">Другие формы</a></div>
    <h1>${parent?'Обновить материалы':'Подготовка документов'}</h1>
    ${parent?'':`<div class="cluster fd-group"><a class="btn primary" href="#room/${d.id}/prepare-forms">По образцу Word или Excel</a><a class="btn" href="#room/${d.id}/prepare-forms-finance">Сверить показатели</a><a class="btn" href="#room/${d.id}/prepare-meetings">Подготовить заседание</a></div><h2 class="fd-group">Квартальный отчёт</h2>`}
    <p class="muted">${parent?'Сохраним пояснение и бланки в новом черновике. Предыдущая версия останется в дата-руме.':'Квартальный отчёт о выручке. Перед выпуском вы сможете сверить суммы с источниками.'}</p>
    <form class="fd-form qr">
      <div class="qr-top"><label>Название документа<input name="title" value="${esc(parent?.title||'Квартальный отчёт')}" maxlength="140" required></label>
      <label>Квартал<select name="quarter" ${parent?'disabled':''}>${[1,2,3,4].map(q=>`<option value="${q}" ${current.endsWith(q)?'selected':''}>${q} кв.</option>`).join('')}</select></label>
      <label>Год<input type="number" name="year" required min="2000" max="2099" value="${current.slice(0,4)}" ${parent?'readonly':''}></label></div>
      <fieldset><legend>Формат выпуска</legend><div class="qr-modes">${Object.entries(formats).map(([v,name])=>`<label><input type="radio" name="formats" value="${v}" ${v===mode?'checked':''}><span>${name}</span></label>`).join('')}</div></fieldset>
      <details><summary>${parent?'Заменить бланки':'Скачать бланки или загрузить свои'}</summary>
        <p class="muted">Загрузите пустой бланк до 5 МБ с метками {{project}}, {{period}} и {{actual}}. Дополнительно доступны {{title}}, {{plan}}, {{delta}}, {{percent}}, {{note}}. Суммы в рублях. В Excel выделите отдельную ячейку каждому числу. Процент хранится как доля.</p>
        ${['docx','xlsx'].map(k=>`<div data-format="${k}"><a href="${projectBase+url(d)}/blank/${k}">Бланк ${formats[k]}</a><input type="file" aria-label="Свой бланк ${formats[k]}" name="${k}" accept=".${k}"></div>`).join('')}
      </details>
      <section class="fd-part"><div class="spread"><h2>Источники</h2><span class="muted" data-count></span></div>
        <label data-search hidden>Найти источник<input type="search" placeholder="Название, этап или версия"></label>
        <div data-files></div>
        <div class="qr-drop"><button class="btn" type="button" data-add>Добавить файлы</button> <span>или перетащите их сюда</span><input type="file" multiple hidden accept="${fileTypes}"></div>
        <p class="muted">До 6 файлов из дата-рума или с компьютера. До 25 МБ каждый и 60 МБ вместе. Новые файлы сохраняются на этапе «${stages[d.stage]}».</p>
        <details><summary>Какие данные распознаются</summary><p>Укажите проект и период отдельными строками, например «Проект: ${esc(d.name)}» и «Период: 2026-Q4». В Excel нужны столбцы «Показатель», «Единица», «План», «Факт» и строка «Выручка». В Word подойдёт «Выручка за квартал составила 12 млн руб.».</p></details>
      </section>
      <div class="cluster"><button type="submit" class="btn primary">Подготовить черновик</button>${parent?' <button class="btn" type="button" data-cancel>Отмена</button>':''}</div>
      <p role="status"></p></form>
    ${!parent&&list.length?`<section class="fd-group"><h2>Документы проекта</h2>${list.map(s=>`<a class="fd-item" href="${href(d,s.id)}"><span><strong>${esc(s.title)}</strong><span class="sub">${periodLabel(s.period)} · ${label(s)} · ${stamp(s.updated)}</span></span><span>${status(s)}</span></a>`).join('')}</section>`:''}`;
  const form=page.querySelector('form'),el=form.elements,info=form.querySelector('[role=status]');
  const container=form.querySelector('[data-files]'),picker=form.querySelector('.qr-drop input'),drop=picker.parentElement;
  const count=()=>form.querySelector('[data-count]').textContent='Выбрано '+selected.size+' из 6';
  const toggle=()=>form.querySelectorAll('[data-format]').forEach(row=>{
    row.hidden=!['both',row.dataset.format].includes(el.formats.value);
    row.querySelector('input').disabled=row.hidden;
  });
  form.onchange=toggle;
  toggle();
  const search=form.querySelector('[data-search] input');
  search.oninput=()=>{
    for(const row of container.children)row.hidden=!row.textContent.toLowerCase().includes(search.value.trim().toLowerCase());
  };
  function files(){
    container.innerHTML=d.files.filter(f=>!excluded.has(f.id)).map(f=>`<div class="qr-file"><label><input type="checkbox" value="${f.id}" ${selected.has(f.id)?'checked':''}>
      <span>${esc(f.name)}<span class="sub">${stages[f.stage]} · версия ${f.version} · ${Math.ceil(f.size/1024)} КБ</span></span></label><a href="${fileLink(d,f.id)}">Скачать</a></div>`).join('');
    search.parentElement.hidden=container.children.length<6;
    search.oninput();count();
  }
  files();
  function limit(size,n=1){
    if(selected.size+n>6)return 'Можно выбрать до шести файлов.';
    if(size>25*1024**2)return 'Один файл может занимать до 25 МБ.';
    return d.files.filter(f=>selected.has(f.id)).reduce((acc,f)=>acc+f.size,size)>60*1024**2?'Общий размер превышает 60 МБ.':'';
  }
  container.onchange=e=>{
    const f=d.files.find(item=>item.id===e.target.value);
    info.textContent=e.target.checked?limit(f.size):'';
    if(info.textContent)e.target.checked=false;
    if(e.target.checked)selected.add(f.id);else selected.delete(f.id);
    count();
  };
  const button=form.querySelector('[type=submit]'),add=drop.querySelector('button');
  async function upload(batch){
    if(button.disabled)return;
    button.disabled=add.disabled=true;
    const errors=[];
    for(const f of batch){
      try{
        const issue=limit(f.size);
        if(issue)throw new Error(issue);
        info.textContent='Загружаем '+f.name;
        const body=new FormData();
        body.set('file',f);
        const result=await projectRequest('',base(d)+'/files/'+d.stage+'?revision='+d.revision,'POST',body);
        const added=result.files.find(item=>!d.files.some(old=>old.id===item.id));
        d=result;
        if(added)selected.add(added.id);
        files();
      }catch(err){errors.push(f.name+' — '+err.message)}
    }
    info.textContent=errors.join(' ');
    picker.value='';
    button.disabled=add.disabled=false;
  }
  add.onclick=()=>picker.click();
  picker.onchange=()=>upload([...picker.files]);
  drop.ondragover=e=>e.preventDefault();
  drop.ondrop=e=>{e.preventDefault();upload([...e.dataTransfer.files])};
  if(parent)form.querySelector('[data-cancel]').onclick=()=>review(page,d,list,parent);
  form.onsubmit=async e=>{
    e.preventDefault();
    if(button.disabled)return;
    if(!selected.size){info.textContent='Выберите хотя бы один источник.';return}
    const body=new FormData();
    for(const id of selected)body.append('files',id);
    for(const k of ['docx','xlsx'])if(!el[k].disabled&&el[k].files.length)body.set(k,el[k].files[0]);
    body.set('period',el.year.value+'-Q'+el.quarter.value);
    body.set('title',el.namedItem('title').value);
    body.set('formats',el.formats.value);
    body.set('token',token);
    body.set('revision',d.revision);
    if(parent){body.set('parent',parent.id);body.set('parent_version',parent.version)}
    button.disabled=add.disabled=true;
    info.textContent='Проверяем бланки и сравниваем выручку';
    try{const item=await request(d,'','POST',body);location.hash=href(d,item.id)}
    catch(err){info.textContent=err.message;button.disabled=add.disabled=false}
  };
}

function choices(d,r,key){
  const entries=r.entries.filter(e=>e.field===key);
  const conflict=new Set(entries.map(e=>e.value)).size>1;
  return `<fieldset class="qr-field"><legend>${fields[key]}${conflict?(output(r)?' · выбор аналитика':' · суммы расходятся'):''}</legend>
    ${entries.map(e=>{
      const file=r.files.find(f=>f.id===e.file_id);
      return `<div class="qr-option">
        <label><input type="radio" name="${key}" value="${e.id}" ${r.selection[key]===e.id?'checked':''}><strong>${money(e.value)}</strong>${output(r)&&r.selection[key]===e.id?'<span class="muted">В отчёте</span>':''}</label>
        <details><summary>${esc(file.name)} · ${esc(e.place)}</summary>
        <p>${esc(e.quote)}</p>${e.place.includes(" · ")?`<p>${fields[key]} в ячейке, ${esc(e.raw)} ${({1:"руб.",1000:"тыс. руб.",1000000:"млн руб.",1000000000:"млрд руб."})[e.scale]}</p>`:""}<a href="${fileLink(d,file.id)}">Скачать оригинал, версия ${file.version}</a></details></div>`;
    }).join('')}
    ${!entries.length&&key==='plan'?'<label><input name="plan" type="radio" value="" '+(!r.selection.plan?'checked':'')+'> План не указан</label>':''}
    <label class="qr-manual" ${output(r)&&r.selection[key]!=='manual'?'hidden':''}><input type="radio" name="${key}" value="manual" ${r.selection[key]==='manual'?'checked':''}> ${output(r)?'Внесено вручную':'Ввести вручную'}</label>
    <input name="${key}Value" placeholder="Сумма в рублях" aria-label="${fields[key]} в рублях" maxlength="24" inputmode="decimal" value="${esc(r.manual[key])}" hidden>
  </fieldset>`;
}

function totals(r){
  const v=r.values;
  const diff=v.delta==null?'—':(Number(v.delta)>0?'+':'')+money(v.delta);
  const pct=v.percent==null?'':Number(v.percent).toLocaleString('ru-RU',{style:'percent',maximumFractionDigits:2,signDisplay:'exceptZero'});
  return `<div class="qr-totals">${[['План',money(v.plan)],['Факт',money(v.actual)],['Отклонение',diff+' '+pct]].map(([k,x])=>`<div><span class="muted">${k}</span><strong>${x}</strong></div>`).join('')}</div>
    ${r.previous?`<p class="muted">Предыдущая версия. План ${money(r.previous.plan)}, факт ${money(r.previous.actual)}.</p>`:''}
    ${v.actual!=null&&r.calculation?`<p class="muted">${esc(r.calculation)}</p>`:''}`;
}

function review(page,d,list,r){
  const done=output(r);
  page.innerHTML=`<div class="spread"><a class="fd-return" href="${href(d)}">← Подготовка документов</a><a class="fd-return" href="#room/${d.id}">Дата-рум</a></div>
    <h1>${esc(r.title)}</h1>
    <p class="muted">${esc(r.project)} · ${periodLabel(r.period)} · ${label(r)} · ${status(r)}</p>
    <form class="fd-form qr">
      <section data-totals>${totals(r)}</section>
      ${done?`<div class="cluster">${r.formats.map(fmt=>`<a class="btn primary" href="${fileLink(d,r.outputs[fmt])}">Скачать ${formats[fmt]}</a>`).join('')}</div>`:''}
      ${r.warnings.map(x=>`<p>${esc(x)}</p>`).join('')}
      <section class="fd-part"><h2>Выручка за квартал</h2>${choices(d,r,'plan')}${choices(d,r,'actual')}</section>
      <label>Основание выбора<textarea name="reason" maxlength="500" placeholder="Если суммы расходятся, объясните, какую вы приняли и почему">${esc(r.reason)}</textarea></label>
      <label>Комментарий для отчёта<textarea name="note" maxlength="600" placeholder="Что повлияло на выручку за квартал">${esc(r.note)}</textarea></label>
      <div role="status"></div>
      <div data-preview class="cluster"></div><div data-conflict></div>
      <div class="cluster">${done?'':'<button type="submit" class="btn primary" disabled>Сохранить в дата-рум</button>'}
        <button type="button" class="btn" data-new>Обновить материалы</button></div>
      <details><summary>История решений</summary><div data-history></div></details>
    </form>`;
  const form=page.querySelector('form'),el=form.elements,info=form.querySelector('[role=status]');
  const publish=form.querySelector('[type=submit]'),refresh=form.querySelector('[data-new]');
  const selected=k=>form.querySelector('input[name="'+k+'"]:checked')?.value||'';
  const toggle=()=>Object.keys(fields).forEach(k=>{el[k+'Value'].hidden=selected(k)!=='manual'});
  const render=()=>{
    form.querySelector('[data-totals]').innerHTML=totals(r);
    info.textContent=done?`Выпуск сохранён в дата-руме. Этап «${stages[r.stage||d.stage]}».`:r.issues.join(' ')||'Черновик сохранён. Можно выпускать отчёт.';
    if(publish){
      publish.disabled=!!r.issues.length;
      form.querySelector('[data-preview]').innerHTML=r.formats.map(k=>`<a href="${projectBase+url(d)}/${r.id}/draft/${k}?version=${r.version}">Скачать черновик ${formats[k]}</a>`).join('');
    }
    form.querySelector('[data-history]').innerHTML=r.changes.map(c=>`<p>${stamp(c.stamp)} · ${esc(c.author)}. ${esc(c.after.reason||'Изменены поля черновика')}</p>`).join('')||'Правок пока нет.';
  };
  toggle();render();
  refresh.onclick=async()=>{
    try{create(page,await projectRequest('',base(d)),await request(d),r)}
    catch(err){info.textContent=err.message}
  };
  if(done){
    form.querySelectorAll('input,textarea').forEach(n=>{n.disabled=true});
    for(const control of form.querySelectorAll('textarea')){
      const p=document.createElement('p');
      p.textContent=control.value;
      control.parentElement.hidden=!control.value;
      control.replaceWith(p);
    }
    form.querySelector('[data-preview]').hidden=true;
    return;
  }
  let timer,generation=0,pending=Promise.resolve();
  form.oninput=()=>{
    toggle();
    const sequence=++generation;
    publish.disabled=refresh.disabled=true;
    form.querySelector('[data-preview]').replaceChildren();
    info.textContent='Сохраняем изменения…';
    clearTimeout(timer);
    timer=setTimeout(()=>{
      pending=pending.then(async()=>{
        if(sequence!==generation)return;
        const patch={version:r.version,selection:{},manual:{},note:el.note.value,reason:el.reason.value};
        for(const k of Object.keys(fields)){
          if(selected(k))patch.selection[k]=selected(k);
          if(selected(k)==='manual')patch.manual[k]=el[k+'Value'].value;
        }
        try{
          r=await request(d,'/'+r.id,'PUT',patch);
          if(sequence===generation){render();refresh.disabled=false}
        }catch(error){
          info.textContent=error.message;
          const saved=await request(d,'/'+r.id).catch(()=>null);
          if(saved&&saved.version!==r.version){
            form.querySelector('[data-conflict]').innerHTML=`<h2>Сохранённая версия</h2>${totals(saved)}<p>${esc(saved.reason)}</p><p>${esc(saved.note)}</p><p>Ваши правки остались в полях выше. Скопируйте нужные фрагменты перед обновлением.</p>`;
          }
        }
      });
    },350);
  };
  form.onsubmit=async e=>{
    e.preventDefault();
    if(publish.disabled)return;
    form.querySelectorAll('input,textarea,button').forEach(n=>{n.disabled=true});
    info.textContent='Готовим выпуск';
    try{
      const saved=await request(d,'/'+r.id+'/release','POST',{version:r.version});
      review(page,d,list,saved);
      page.querySelector('h1').scrollIntoView();
    }catch(error){
      form.querySelectorAll('input,textarea,button').forEach(n=>{n.disabled=false});
      info.textContent=error.message;
    }
  };
}
