import {currentTitle,selectedFund,fundURL,organization} from '../api/fundScope.js';
import '../organization.css';

const esc=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const back='<a class="fd-return" href="#settings/funds">← Организация и фонды</a>';
const archive='Без привязки';

export function fundPicker(state,overview){
  if(!state||(!state.admin&&state.funds.length<=1))return '';
  const choices=[['all','Все фонды'],...state.funds.map(f=>[f.id,f.title])];
  if(state.admin)choices.push(['',archive],['add','Добавить фонд']);
  return `<label class="fund-picker"><span class="visually-hidden">Рабочий фонд</span>
    <select aria-label="Рабочий фонд">${choices.map(([id,name])=>
      `<option value="${esc(id)}" ${(overview?'all':selectedFund)===id?'selected':''}>${esc(name)}</option>`).join('')}</select>
    </label>`;
}

export function headerTitle(state,overview){
  if(!state)return 'Фонд';
  return esc(overview?'Все фонды':currentTitle()||archive);
}

export function wireFunds(page,protect){
  const picker=page.querySelector('.fund-picker select');
  if(!picker)return;
  picker.onchange=()=>{
    if(protect()){
      picker.selectedIndex=Array.from(picker.options).findIndex(o=>o.defaultSelected);
      return;
    }
    const value=picker.value;
    if(value==='all'||value==='add'){
      location.hash='settings/funds'+(value==='add'?'/add':'');
      document.getElementById('shade')?.click();
    }else{
      location.assign(fundURL(value));
    }
  };
}

function managerForm(el,org,after){
  el.innerHTML=back+`<h1>Управляющая организация</h1>
   <form class="fd-form">
   <label>Роль в документах<select name="role">${['Управляющий товарищ','Управляющая компания'].map(r=>
    `<option ${org?.role===r?'selected':''}>${r}</option>`).join('')}</select></label>
   <label>Название организации<input name="name" required maxlength="180" value="${esc(org?.name)}"></label>
   <p class="muted">Название и роль появятся в новых черновиках всех фондов.</p>
   <div><button class="btn primary" type="submit">Сохранить организацию</button></div><p role="status"></p></form>`;
  const form=el.querySelector('form');
  form.onsubmit=async e=>{
    e.preventDefault();
    const button=form.querySelector('button');
    button.disabled=true;
    try{
      await organization('',{...Object.fromEntries(new FormData(form)),version:org?.version||0},'PUT');
      if(el.isConnected)location.hash=after;
    }catch(error){form.querySelector('[role=status]').textContent=error.message;button.disabled=false}
  };
}

const labels={projects:'Проекты',deals:'Сделки',portfolio:'В портфеле',meetings:'Заседания'};
function summary(items,admin){
  return `<section aria-label="Сводка по фондам" class="org-list">
   <div class="org-line org-labels" aria-hidden="true"><span>Фонд</span>${Object.values(labels).map(n=>`<span>${n}</span>`).join('')}</div>
   ${items.map(f=>`<div class="org-line">
    <div class="org-title"><a href="${fundURL(f.id)}">${esc(f.title)}</a>${admin?`<a class="sub" aria-label="Профиль фонда ${esc(f.title)}" href="#settings/funds/${f.id}">Профиль фонда</a>
      <a class="sub" aria-label="Шаблоны фонда ${esc(f.title)}" href="#settings/funds/forms-${f.id}">Шаблоны фонда</a>`:''}</div>
    ${f.counts?Object.entries(labels).map(([k,n])=>`<span class="org-metric"><span>${n}</span>${f.counts[k]}</span>`).join(''):'<span class="org-error">Нет связи с хранилищем</span>'}
    </div>`).join('')}
   </section>`;
}

export async function showFunds(el,tab,refresh){
  el.classList.add('fund-docs','org-page');
  const data=await organization('?counts=true');
  if(!el.isConnected)return;
  refresh(data);
  const {organization:org,admin,funds}=data;
  if(tab && admin){
    if(tab.startsWith('forms-'))return showTemplates(el,funds.find(f=>f.id===tab.slice(6)));
    if(tab==='manager'||!org)return managerForm(el,org,tab==='add'?'settings/funds/add':'settings/funds');
    const fresh=tab==='add';
    if(!fresh&&!funds.some(f=>f.id===tab))throw Error('Фонд недоступен.');
    const {profileForm}=await import('./committee.js');
    const path='/funds'+(fresh?'':'/'+tab);
    const record=fresh?{profile:null,accounts:[]}:await organization(path);
    return profileForm(el,{...record,back,save:async(profile,accounts)=>{
      const result=await organization(path,{profile,accounts},fresh?'POST':'PUT');
      if(!el.isConnected)return;
      if(fresh)location.assign(fundURL(result.id));
      else location.hash='settings/funds';
    }});
  }
  el.innerHTML=`<a class="fd-return" href="#settings">← Настройки</a>
    <h1>Организация и фонды</h1>
    <div class="org-manager spread">
    <div><b>${esc(org?.name||'Добавьте управляющую организацию')}</b>
    <span class="sub">${esc(org?.role||'Укажите название и роль для документов.')}</span></div>
    ${admin?`<a class="btn" href="#settings/funds/manager">${org?'Изменить организацию':'Настроить организацию'}</a>`:''}</div>
    <div class="spread"><h2>Все фонды</h2>${admin&&org?'<a class="btn primary" href="#settings/funds/add">Добавить фонд</a>':''}</div>
    ${funds.length?summary(funds,admin):'<p class="muted">Фондов пока нет.</p>'}
    ${admin?`<div class="org-legacy"><a href="${fundURL('','room')}">Сделки без привязки к фонду</a>
    <p class="muted">Эти сделки в сводку не входят. Чтобы выбрать фонд, откройте сделку и нажмите «Перенести».</p>
    <div class="cluster"><a href="${fundURL('','projects')}">Проекты без привязки</a>
    <a href="#settings/transfers">История переносов</a></div></div>`:''}`;
}

async function showTemplates(el,fund){
  if(!fund)throw Error('Фонд недоступен.');
  const url='/funds/'+fund.id+'/templates';
  const data=await organization(url);
  if(!el.isConnected)return;
  const label=f=>`<strong>${esc(f.name)}</strong><span class="sub">${f.fmt==='xlsx'?'Excel':'Word'}, версия ${f.edition}</span>`;
  el.innerHTML=back+`<h1>Шаблоны фонда</h1><p class="muted">${esc(fund.title)}</p>
    <div class="fd-group">
      ${data.forms.length?data.forms.map(f=>`<div class="fd-item"><div>${label(f)}</div></div>`).join(''):'<p>В этом фонде пока нет шаблонов.</p>'}
      <p class="muted">Чтобы заполнить документ, откройте сделку и выберите «Подготовка документов», затем «По образцу Word или Excel».</p>
      <a class="btn" href="${fundURL(fund.id)}">Открыть дата-рум фонда</a>
    </div>
    ${data.available.length?`<form class="fd-form sf">
      <h2>Добавить из раздела «Без привязки»</h2>
      <p>Выберите готовые формы. Документы и черновики сделок останутся на месте. Копии форм в фондах обновляются отдельно.</p>
      ${data.available.map(f=>`<label class="cluster"><input type="checkbox" name="template" value="${f.id}"><span>${label(f)}</span></label>`).join('')}
      <label><input type="checkbox" name="reviewed" required> Я проверил, что в образцах нет данных другой сделки.</label>
      <button class="btn primary" disabled>Добавить выбранные формы</button><p role="status"></p>
    </form>`:''}`;
  const form=el.querySelector('form');
  if(!form)return;
  const send=form.querySelector('button');
  form.onchange=()=>{send.disabled=!form.elements.reviewed.checked||!form.querySelector('[name=template]:checked')};
  form.onsubmit=async e=>{
    e.preventDefault();
    if(send.disabled)return;
    send.disabled=true;
    try{
      const ids=new FormData(form).getAll('template');
      await organization(url,{version:data.version,ids,reviewed:true},'POST');
      if(el.isConnected)await showTemplates(el,fund);
    }catch(error){form.querySelector('[role=status]').textContent=error.message;form.onchange()}
  };
}
