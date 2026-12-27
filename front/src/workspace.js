import "../../prototype/tokens.css";
import './workspace.css';
import icons from '../../prototype/assets/icons.json';
import './venture.css';
import './investment.css';
import './standalone.css';
import './projects.css';
import {draft,wirePicker,ordered} from './render/attachments.js';
import {uploadDocuments,projectRequest,limits,excelHint} from './api/documents.js';
import {fetchModelStatus} from './api/pitchDeck.js';
import {setupIndustrySearch,researchLabel} from './render/research.js';
import {searchNames, setupSearch} from './render/searchChoice.js';
import {openVenture} from './render/venture.js';
import {openTools} from './render/standalone.js';
import {companyArchive,companyHistory} from './render/companyKnowledge.js';
import {projects,projectRoute} from './render/catalogue.js';
import {openDeals} from './render/deals.js';
import './fund.css';
import {fundPicker,headerTitle,wireFunds,showFunds} from './render/organization.js';
import {organization,selectedFund,fundURL,fundPrefix} from './api/fundScope.js';
import './deals.css';
import {openPortal,logout,ends} from './access.js';

const $=s=>document.querySelector(s), root=document.documentElement;

const esc=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
function i(n,size=20){return `<svg aria-hidden="true" focusable="false" width="${size}" height="${size}" viewBox="0 0 256 256" fill="currentColor">${icons[n]||icons.file}</svg>`}
const brand=`<svg width="33" height="32" viewBox="0 0 36 32" fill="currentColor" aria-hidden="true"><path d="M1 27V12L9 4v23zM13 27V12l8-8v23zM25 27V12l8-8v23z"/><path opacity=".6" d="M9 4l4 4v13l-4-4zm12 0 4 4v13l-4-4z"/></svg>`;
const nav=[
 ['projects','briefcase','Проекты'],['tools','squares-four','Инструменты'],
 ['portfolio','chart-line-up','Портфель'],
 ['room','folder-simple','Дата-рум'],['library','books','База знаний'],
 ['settings','gear-six','Настройки']
];
const mobile=()=>matchMedia('(max-width:60rem)').matches;
const main=$('#main');
const read=k=>localStorage.getItem('mma.workspace.'+k);
const save=(k,v)=>localStorage.setItem('mma.workspace.'+k,v);
root.dataset.mode=read('mode')==='dark'?'dark':'light';
root.classList.toggle('fold',read('fold')==='yes');
let route,model,focusSearch=false,access,directory,overview=false;
const demo=()=>access?.mode==='demo';
function demoNotice(){
  if(!demo())return '';
  return `<p class="portal-limit">Демо до ${esc(ends(access))}. Затем материалы удалятся. Доступно проверок (${access.remaining} из 2).</p>`;
}
function chrome(){
 const dark=root.dataset.mode==='dark';
 const group=route==='project'||route==='new'?'projects':route;
 const section=nav.find(t=>t[0]===group)?.[2];
 const navLink=([r,n,l])=>`<a href="#${r}" class="navitem ${group===r?'active':''}" aria-label="${l}" title="${l}" ${group===r?'aria-current="page"':''}>${i(n,21)}<span>${l}</span></a>`;
 document.title=section+' — MacroMind';
 $('#side').innerHTML=`<div class="brand spread"><a aria-label="MacroMind, главная" href="#projects" class="logo">${brand}MacroMind</a><button type="button" class="icon" data-menu aria-label="Свернуть меню">${i('sidebar-simple')}</button></div>
 ${fundPicker(directory,overview)}
 <a href="#new" class="btn primary new" id="start" title="Новый проект">${i('plus',19)}<span>Новый проект</span></a>
 <nav aria-label="Основное меню">${nav.map(t=>navLink(t)).join('')}</nav>
 <div class="sidefoot"><button id="theme" class="navitem" role="switch" aria-label="Тёмная тема" aria-checked="${dark}">${i('moon',21)}<span>Тёмная тема</span><span class="toggle"></span></button>
 ${access?`<button id="leave" class="navitem" aria-label="Выйти" title="Выйти">${i('arrow-square-out',21)}<span>Выйти</span></button>`:''}
 <div class="rule"></div><div class="user"><span class="avatar">М</span><span class="grow">${demo()?'Демоверсия':esc(access?.name||'Аналитик')}<span class="sub">${demo()?'До '+esc(ends(access)):access?'Кабинет фонда':'Домашний сервер'}</span></span></div></div>`;
 $('#bar').innerHTML=`<div class="cluster"><button type="button" data-menu id="drawer" class="soft" aria-label="Открыть меню">${i('list',22)}Меню</button>
 <span class="cluster workspace-fund">${i('buildings')}<span class="fund-name">${headerTitle(directory,overview)}</span></span><span class="breadcrumb">${i('caret-right',13)}</span><span class="topname">${section}</span></div>
 <div class="cluster"><button type="button" id="search-projects" class="soft" aria-label="Найти проект">${i('magnifying-glass')}<span class="searchtext">Найти проект</span> <kbd>Ctrl K</kbd></button>
 <span class="vline"></span><span class="cluster small" id="model-indicator">${i('cpu',17)}<span>${modelText()}</span></span></div>`;
 wireFunds($('#side'),()=>{
   if(uploading){window.alert('Дождитесь загрузки документов.');return true}
   return !!main.querySelector('form[data-fund-dirty]')&&!window.confirm('Сменить фонд и оставить несохранённые изменения?');
 });
 $('#theme').onclick=()=>{root.dataset.mode=dark?'light':'dark';save('mode',root.dataset.mode);chrome()};
 if(access)$('#leave').onclick=logout;
 $('#search-projects').onclick=search;
 document.querySelectorAll('[data-menu]').forEach(b=>b.onclick=()=>{
  if(mobile()){const open=root.classList.toggle('drawer');$('#shade').hidden=!open;$('#work').inert=open;}
  else{save('fold',root.classList.toggle('fold')?'yes':'no')}
 });
}
function closeMenu(){root.classList.remove('drawer');$('#shade').hidden=true;$('#work').inert=false}
$('#shade').onclick=closeMenu;
$('#side').addEventListener('click',e=>{if(e.target.closest('a'))closeMenu()});
const modelText=()=>model===undefined?'Проверяю модель':model?.model_installed?(model.gigachat_available?'Локально · ':'')+esc(model.model):'Модель недоступна';
function search(){
  if(route==='projects')$('.catalogue-search input')?.focus();
  else{focusSearch=true;location.hash='projects'}
}
const selection=draft();
let uploading=false;
function createProject(el){
  el.innerHTML=`<a href="#projects" class="textlink">← Проекты</a>
    <h1>Новый проект</h1>${demoNotice()}
    <p>Добавьте материалы одного стартапа. По основному документу MMA определит компанию и продукт.</p>
    <form class="project-upload">
      <input id="upload" type="file" accept=".pdf,.pptx,.docx,.xlsx" multiple hidden>
      <button type="button" data-pick>${i('upload-simple',32)}<strong>Выберите документы</strong><span>Или перетащите сюда PDF, Word, Excel и PowerPoint</span></button>
      <div data-queue></div>
      <div class="file-error" role="alert"></div>
      <p class="muted">${limits}</p>
      <details class="file-limits"><summary>Как обрабатываются данные</summary>
        <p>${excelHint}</p>
        <p>Документы читает локальная модель. Для сверки MMA передаёт в Чеко реквизиты или название компании. Поисковые сервисы получают запросы по открытым сведениям о продукте.</p>
      </details>
      <div class="report-writer" hidden>
        <label for="report-model">Модель для выводов отчёта</label>
        <select id="report-model" aria-describedby="model-hint">
          <option value="qwen4">Qwen4 · локально</option>
          <option value="gigachat-708b">GigaChat 708B · Cloud.ru</option>
        </select>
        <p id="model-hint" class="muted">Qwen4 читает документы и пишет выводы. MMA проверяет компанию через Чеко и ищет открытые источники.</p>
        <p class="muted" data-relay hidden></p>
        <label class="cloud-consent" hidden><input type="checkbox">
          <span>Разрешаю передачу обезличенных признаков в Cloud.ru для этого проекта и его обновлений.</span>
        </label>
      </div>
      <div class="report-writer search-service">
        <label for="project-search">Поиск в интернете</label>
        <select id="project-search" data-search-service aria-describedby="search-note" disabled>
          <option value="">Проверяю настройки…</option>
        </select>
        <p id="search-note" class="muted" data-search-note></p>
      </div>
      <div class="spread submit-project"><p role="status">MMA сверит сведения с источниками и подготовит анализ проекта.</p>
      <button class="btn primary" type="submit">Анализировать ${i('caret-right',16)}</button></div>
    </form>`;
  const form=el.querySelector('form'),submit=form.querySelector('[type=submit]'),status=form.querySelector('[role=status]');
  const writer=form.querySelector('#report-model'), consent=form.querySelector('.cloud-consent input');
  const provider=form.querySelector('#project-search');
  const ready=projectRequest('','/settings').catch(()=>null).then(info=>{
    setupSearch(form,info,read('search'),v=>save('search',v));
  });
  const hint=form.querySelector('#model-hint'),localHint=hint.textContent;
  writer.onchange=()=>{
    const cloud=writer.value==='gigachat-708b';
    consent.checked=false;
    consent.required=cloud;
    consent.parentElement.hidden=!cloud;
    hint.textContent=cloud?'Qwen4 читает документы и проверяет источники локально. GigaChat пишет выводы по признакам, например «пилот» или «план продаж». Файлы, цитаты, имена и контакты в GigaChat не передаются. Поиск по ФИО и почте отключён.':localHint;
  };
  wirePicker(form,selection,{disabled:uploading,onChange:q=>{submit.disabled=uploading||!q.files.length||(demo()&&!access.remaining)}});
  if(demo()&&!access.remaining){
    submit.disabled=true;
    status.textContent='Вы уже запустили два проекта. Готовые отчёты остаются доступны до конца демо.';
  }
  form.onsubmit=async e=>{
    e.preventDefault();
    if(uploading||!selection.files.length)return;
    uploading=true;
    form.inert=true;
    status.textContent='Загружаю и читаю документы…';
    try{
      await ready;
      const data=await uploadDocuments(ordered(selection),'',writer.value,consent.checked,provider.value);
      Object.assign(selection,draft());
      if(route==='new')location.hash='project/'+data.id;
    }catch(err){
      status.textContent=err.message;
      status.setAttribute('role','alert');
    }finally{
      uploading=false;form.inert=false;
      if(!el.isConnected&&route==='new')render();
    }
  };
}

async function library(el,key,tab){
  if(key==='project'&&tab)return companyHistory(el,tab);
  el.innerHTML=`<h1>База знаний</h1>
    <section class="section" data-company-archive></section>
    <div class="rs"><h2>Отраслевые материалы</h2><div class="rs-kb"><form class="rs-controls"><input required minlength="2" maxlength="100" aria-label="Поиск по отраслевым материалам" placeholder="Продукт, технология или код продукции"><button>Найти в базе</button></form>
    <p class="muted">Поиск по отраслевым публикациям и таблицам Росстата. До восьми слов.</p>
    <div class="rs-results" aria-live="polite"></div></div></div>
    <section class="section"><h2>Сохранённые исследования</h2><input class="archive-filter" data-industry-filter type="search" placeholder="Тема, компания или ИНН" aria-label="Найти исследование"><div class="material-rows"></div></section>`;
  async function api(path=''){
    const r=await fetch(fundPrefix+'/api/v2/research'+path,{signal:AbortSignal.timeout(15000)});
    if(!r.ok)throw Error('Не удалось получить материалы. Проверьте подключение к MMA.');
    return r.json();
  }
  setupIndustrySearch(el,api);
  companyArchive(el.querySelector('[data-company-archive]'),key,i);
  const input=el.querySelector('[data-industry-filter]');
  input.value=key||'';
  const data=await api().catch(()=>null);
  if(!data){input.parentElement.querySelector('.material-rows').textContent='Отраслевые исследования временно недоступны.';return;}
  const draw=()=>{
    const q=input.value.toLowerCase().trim();
    input.parentElement.querySelector('.material-rows').innerHTML=data.filter(t=>t.versions.length&&
      [t.ru,t.en,t.company,t.inn].join(' ').toLowerCase().includes(q)).map(t=>
       `<a href="#tools/market/${esc(t.versions[0])}"><strong>${esc(t.company?t.ru:researchLabel(t))}</strong>
        <small>${esc([t.company,t.inn].filter(Boolean).join(' · ')||'Отраслевое исследование')}</small>${i('caret-right',16)}</a>`
    ).join('')||'<p class="muted">В архиве совпадений нет.</p>';
  };
  input.oninput=draw;draw();
}

async function settings(el){
  const info=await projectRequest('','/settings');
  const row=(name,value)=>`<div class="setting-row"><span>${name}</span><b>${value}</b></div>`;
  el.innerHTML=`<h1>Настройки</h1>
    ${directory?'<div class="setting-row"><a href="#settings/funds" class="textlink">Организация и фонды</a><span>'+headerTitle(directory,false)+'</span></div>':''}
    <div class="settings-section"><h2>Рабочее пространство</h2>
      ${row('Оформление','<select aria-label="Тема"><option value="light">Светлая тема</option><option value="dark">Тёмная тема</option></select>')}
      ${row('Локальная модель','<span id="settings-model">'+modelText()+'</span>')}
      ${row('Методология','Версия '+esc(info.methodology.slice(0,8)))}
      ${row('Доступ',demo()?'Демо до '+esc(ends(access)):access?'Кабинет фонда':'Аналитик · домашний сервер')}
    </div><div class="settings-section"><h2>Источники проекта</h2>
      ${row('Чеко · сверка стартапа',info.auto?'Автоматически':'Отключена')}
      <div class="setting-row"><label for="default-search">Поиск для новых проектов</label><select id="default-search" data-search-service aria-describedby="default-hint" disabled></select></div>
      <p class="muted" id="default-hint" data-search-note></p>
      ${Object.entries(searchNames).map(([k,name])=>row(name,info.providers[k.toUpperCase()]?'Ключ задан':'Нет настроек')).join('')}
      <p class="muted">Остаток запросов проверяйте в кабинете поискового сервиса.</p>
    </div>`;
  setupSearch(el,info,read('search'),v=>save('search',v));
  const toggle=el.querySelector('select');
  toggle.value=root.dataset.mode;
  toggle.onchange=()=>{root.dataset.mode=toggle.value;save('mode',toggle.value);chrome()};
}
async function render(){
  closeMenu();
  const [next,key,tab]=projectRoute(location.hash);
  route=next;
  overview=!!directory&&route==='settings'&&key==='funds';
  main.className=route;
  const page=document.createElement('div');
  page.className='workspace-page';
  main.replaceChildren(page);
  chrome();
  window.scrollTo(0,0);
  page.innerHTML='<p class="muted" role="status">Загружаю материалы…</p>';
  fetchModelStatus().catch(()=>null).then(m=>{
    if(!page.isConnected)return;
    model=m;
    const options=page.querySelector('.report-writer:not(.search-service)');
    if(options){
      options.hidden=!(m?.gigachat_available||m?.gigachat_relay)||demo();
      options.querySelector('[value="gigachat-708b"]').disabled=!m?.gigachat_available;
      const relay=options.querySelector('[data-relay]');
      relay.hidden=!m?.gigachat_relay;
      if(!relay.hidden)relay.textContent=m.gigachat_available?
        'Для работы GigaChat оставьте ноутбук включённым до завершения анализа.':
        'Нет связи с ноутбуком. Восстановите подключение и обновите страницу, чтобы выбрать GigaChat.';
    }
    for(const node of document.querySelectorAll('#model-indicator span,#settings-model'))node.innerHTML=modelText();
  });
  try{
    if(route==='projects'){
      const ready=projects(page,key,i);
      if(demo())page.querySelector('.project-heading').insertAdjacentHTML('afterend',demoNotice());
      if(focusSearch){page.querySelector('input')?.focus();focusSearch=false;}
      await ready;
    }else if(route==='new')createProject(page);
    else if(route==='project')await openVenture(page,key,tab);
    else if(route==='tools')await openTools(page,key,tab);
    else if(route==='room'||route==='portfolio')await openDeals(page,route,key,tab,i);
    else if(route==='library')await library(page,key,tab);
    else if(overview)await showFunds(page,tab,fresh=>{directory=fresh;chrome()});
    else if(directory?.admin&&route==='settings'&&['transfer','transfers'].includes(key)){
      const {showTransfer}=await import('./render/transfer.js');
      await showTransfer(page,directory,key,tab);
    }else if(route==='settings')await settings(page);
  }catch(e){page.innerHTML=`<p role="alert">${esc(e.message||'Не удалось открыть раздел.')}</p><a href="#projects">К проектам</a>`}
}

document.addEventListener('keydown',e=>{
  if(e.key==='Escape')closeMenu();
  if((e.ctrlKey||e.metaKey)&&e.key.toLowerCase()==='k'){e.preventDefault();search()}
});
document.addEventListener('click',e=>{
  const a=e.target.closest('.rs-body a[href^="#rs-"],.rs-body a[href^="#deep-"]');
  if(a){e.preventDefault();document.getElementById(a.hash.slice(1))?.scrollIntoView()}
});
window.addEventListener('resize',()=>{if(!mobile())closeMenu()});
async function start(){
  if(root.dataset.portal){
    access=await openPortal(brand,i);
    if(!access)return;
  }
  if(!access){
    try{
      directory=await organization();
      if(directory){
        if(!directory.admin&&!directory.funds.length)throw Error('Для этой учётной записи нет доступных фондов.');
        if(selectedFund!==''&&!directory.funds.some(f=>f.id===selectedFund))throw Error('Этот фонд недоступен.');
        if(!directory.admin&&!selectedFund){
          const target=directory.funds.length===1?(location.hash.slice(1)||'room'):'settings/funds';
          location.replace(fundURL(directory.funds[0].id,target));
          return;
        }
      }
    }catch(error){
      main.innerHTML=`<p role="alert">${esc(error.message)}</p><a href="/">Открыть доступные фонды</a>`;
      return;
    }
  }
  main.addEventListener('input',e=>{
    if(directory&&e.target.form&&e.target.type!=='search')e.target.form.dataset.fundDirty='yes';
  });
  window.addEventListener('hashchange',render);
  render();
}
start();
