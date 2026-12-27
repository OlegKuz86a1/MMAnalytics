import {selectedFund,currentTitle} from '../api/fundScope.js';
import {projectBase, projectRequest} from '../api/documents.js';
import {attachSources,sourcePicker,selectionError} from './sourceUpload.js';
import {stages} from './deals.js';

const esc=value=>String(value??'').replace(/[&<>"']/g,ch=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[ch]));
const office=kind=>kind==='presentation'?'PowerPoint':'Word';
const item=(file,origin,label)=>`<label><input type="checkbox" name="${origin}" value="${esc(file.id||file.sha)}">
    <span>${esc(file.name)}<span class="sub">${esc(label)}</span></span></label>`;
export function fundIndex(forms,deal,originals=[],kind='summary'){
  const option=([key,meta])=>`<option value="${esc(key)}" ${key===kind?'selected':''}>${esc(meta.title)} · ${office(key)}</option>`;
  const sources=[
    ...deal.files.map(f=>item(f,'files',stages[f.stage]+' · версия '+f.version)),
    ...originals.map(f=>item(f,'originals','Из анализа проекта'))
  ];
  return `<a class="fd-return" href="#room/${deal.id}">← ${esc(deal.name)}</a>
    <h1>Подготовка документов</h1>
    <form class="fd-form" data-select>
      <label>Название документа<input name="title" maxlength="160" required value="${esc((forms[kind].title+' · '+deal.name).slice(0,160))}"></label>
      <label>Шаблон документа<select name="kind">${Object.entries(forms).map(option).join('')}</select></label>
      <section class="fd-part"><h2>Исходные документы</h2>
      ${sourcePicker(stages[deal.stage]||'Текущий этап')}
      <div class="fd-sections" data-sources>${sources.join('')}</div>
      <p class="muted">Отметьте до шести файлов общим размером до 60 МБ. Для черновика используем только отмеченные документы.</p></section>
      <div class="cluster"><button class="btn primary" type="submit" ${sources.length?'':'disabled'}>Подготовить черновик</button>
      <button class="btn" type="button" data-manual>Заполнить вручную</button></div><p role="status"></p>
    </form><div data-editor></div>`;
}

const storageKey=key=>'mma.documents.template.1.'+(selectedFund?selectedFund+'.':'')+key;
export function template(raw){
  const data=JSON.parse(raw||'{}');
  const fund=String(data?.fund||'').trim();
  const extra=(data?.extra||[]).map(label=>String(label).trim()).filter(Boolean);
  if(extra.length>10||new Set(extra).size!==extra.length||[fund,...extra].some(x=>x.length>160))
    throw new Error('Проверьте длину и повторы названий. Допустимо до 10 дополнительных разделов.');
  return {fund,extra};
}
function load(key){
  try{
    const data=template(localStorage.getItem(storageKey(key)));
    return selectedFund?{...data,fund:currentTitle()}:data;
  }
  catch{return template(null);}
}

function settings(page,forms,key,id){
  const link=(route,k)=>'#room/'+id+'/'+(route==='templates'?'templates-'+k:'prepare-'+route);
  const back='<a class="fd-return" href="#room/'+id+'/prepare">Подготовка документов</a>';
  const kind=Object.hasOwn(forms,key)?key:'summary';
  const base=load(kind);
  page.innerHTML=back+`<h1>Шаблоны фонда</h1>
    <p class="muted">Для каждого документа задайте название фонда и дополнительные разделы. Настройки сохраняются в этом браузере. Тексты документов в шаблон не входят.</p>
    <form class="fd-form">
      <label>Документ<select name="kind">${Object.entries(forms).map(([k,f])=>`<option value="${k}" ${k===kind?'selected':''}>${esc(f.title)}</option>`).join('')}</select></label>
      <label>Название фонда<input maxlength="160" name="fund" value="${esc(base.fund)}" ${selectedFund?'readonly':''}></label>
      <div><h2>Постоянные разделы</h2><p class="muted">${esc([...(kind==='lp'?['Показатели компаний']:[]),...Object.values(forms[kind].fields)].join(', '))}.</p></div>
      <label>Дополнительные разделы<textarea name="extra" rows="4" maxlength="1610">${esc(base.extra.join('\n'))}</textarea>
        <span class="sub">До 10 заголовков, каждый с новой строки. Порядок сохранится при выгрузке.</span></label>
      <div class="cluster"><button type="submit" class="btn primary">Сохранить шаблон</button>
        <a class="btn" href="${link(kind)}">Открыть форму</a></div><p role="status"></p>
    </form>`;
  const form=page.querySelector('form'), status=form.querySelector('[role=status]');
  form.elements.kind.onchange=e=>{location.hash=link('templates',e.target.value)};
  form.onsubmit=e=>{
    e.preventDefault();
    try{
      const data=template(JSON.stringify({fund:form.elements.fund.value,extra:form.elements.extra.value.split('\n')}));
      localStorage.setItem(storageKey(kind),JSON.stringify(data));
      status.textContent='Шаблон сохранён. Откройте форму, чтобы заполнить документ.';
    }catch(error){status.textContent=error instanceof DOMException?'Браузер запретил сохранение настроек.':error.message}
  };
}

export function quarterRows(deals,period,id){
  return deals.filter(d=>id==='all'?d.stage==='monitoring':d.id===id).flatMap(d=>{
    const found=d.metrics.filter(m=>m.period===period);
    if(!found.length)return [{name:d.name,indicator:'Данные за период',unit:'нет данных',source:'',note:'В карточке нет показателей за этот квартал.'}];
    return found.map(({indicator,unit,plan,actual,source,note})=>({name:d.name,indicator,unit,plan,actual,source,note}));
  });
}

const metricLabels={name:'Компания',indicator:'Показатель',unit:'Единица',plan:'План',actual:'Факт',source:'Источник и страница',note:'Комментарий'};
function metricRow(row,period=''){
  return `<fieldset class="fd-metric" data-period="${esc(period)}"><legend>Показатель ${esc(period)}</legend>
    ${Object.entries(metricLabels).map(([key,title])=>`<label class="fd-${key}">${title}<input
       ${['plan','actual'].includes(key)?'inputmode="decimal" maxlength="23"':('maxlength="'+({note:1500,source:500}[key]||180)+'"')}
       ${['name','indicator','unit'].includes(key)?'required':''}
       name="${key}" value="${esc(row[key])}"></label>`).join('')}
    <button class="btn" type="button" data-remove>Убрать показатель</button></fieldset>`;
}

export function portfolio(deals,id,unavailable=false){
  const current=deals.find(d=>d.id===id);
  const recent=current?.metrics[0]?.period||'';
  const empty=unavailable?'Не удалось загрузить список компаний. Введите показатели вручную или повторите попытку.':
    'В портфеле пока нет компаний. Введите показатели вручную или <a href="#portfolio/new" target="_blank" rel="noopener">добавьте компанию ↗</a>.';
  return `<section class="fd-part"><h2>Показатели портфеля</h2>
    <p class="muted">Приложение сравнит план и факт по каждой компании. Оставьте пропуск, если значения нет. Укажите источник каждой цифры.</p>
    <label>Отчётный квартал *<input name="period" required placeholder="2026-Q3" pattern="20[0-9]{2}-Q[1-4]" maxlength="7" value="${esc(recent)}"></label>
    ${deals.length?`<div class="fd-pair"><label>Карточки портфеля<select name="deal">${deals.length>1?'<option value="all">Все компании на мониторинге</option>':''}
      ${deals.map(d=>`<option value="${esc(d.id)}" ${id===d.id?'selected':''}>${esc(d.name)}</option>`).join('')}</select></label>
      <button type="button" class="btn" data-import>Добавить за квартал</button></div>`:`<p class="muted">${empty}</p>`}
    <div data-rows></div>
    <button class="btn" type="button" data-add>Ввести показатель вручную</button>
    <p role="status" data-info></p></section>`;
}
function bindMetrics(form,deals){
  const rows=form.querySelector('[data-rows]'), info=form.querySelector('[data-info]');
  const append=(newRows,period='')=>{
    if(rows.childElementCount+newRows.length>100){info.textContent='В документ помещается до 100 показателей. Выберите меньше компаний.';return;}
    rows.insertAdjacentHTML('beforeend',newRows.map(r=>metricRow(r,period)).join(''));
    info.textContent=newRows.length?'Добавлено строк '+newRows.length+'. Перед выпуском сверьте значения.':'На мониторинге нет компаний.';
  };
  form.querySelector('[data-add]').onclick=()=>append([{}]);
  const button=form.querySelector('[data-import]');
  if(button)button.onclick=()=>{
    if(!form.elements.period.reportValidity())return;
    const period=form.elements.period.value;
    append(quarterRows(deals,period,form.elements.deal.value),period);
  };
  rows.onclick=e=>{
    if(e.target.closest('[data-remove]')){e.target.closest('fieldset').remove();info.textContent='';}
  };
}

function metrics(form,period){
  const rows=[...form.querySelectorAll('.fd-metric')];
  if(!rows.length)throw new Error('Добавьте показатели компании или отметку об отсутствии данных.');
  const seen=new Set();
  return rows.map(el=>{
    if(el.dataset.period&&el.dataset.period!==period)throw new Error('Квартал изменился. Уберите строки прежнего периода и добавьте новые.');
    const data=Object.fromEntries([...el.querySelectorAll('input')].map(e=>[e.name,e.value.trim()]));
    for(const key of ['plan','actual']){
      data[key]=data[key].replace(',','.')||null;
      if(data[key]&&!/^-?\d{1,15}(\.\d{1,6})?$/.test(data[key]))throw new Error('Проверьте план и факт. Введите числа без пробелов.');
    }
    if(!data.source&&(data.actual||data.plan))throw new Error('Укажите источник для каждой заполненной строки.');
    const unique=JSON.stringify([data.name,data.indicator,data.unit]).toLowerCase();
    if(seen.has(unique))throw new Error('Один и тот же показатель компании указан дважды.');
    seen.add(unique);
    return data;
  });
}

function editor(kind,meta,base,rows,id,unavailable){
  const quarter=kind==='lp', issued=quarter||kind==='bulletin';
  const date=meta.meeting?'Дата заседания':issued?'Отчётный период':'Дата документа';
  const fields=Object.entries(meta.fields).map(([k,label])=>{
    const required=meta.meeting&&['agenda','person'].includes(k);
    const prompt=kind==='ballot'&&k==='agenda'?'<span class="sub">Каждый вопрос с новой строки. Все поля для голосования останутся пустыми.</span>':'';
    return `<label>${esc(label)}${required?' *':''}${prompt}<textarea name="field-${k}" maxlength="4000" rows="2" ${required?'required':''}></textarea></label>`;
  });
  return `<h2>Проверка черновика</h2>
    <p class="muted">${esc(meta.description)} Сверьте выдержки и заполните обязательные поля со звёздочкой.</p>
    <form class="fd-form">
      <div class="fd-pair"><label>Фонд<input name="fund" maxlength="160" value="${esc(base.fund)}" ${selectedFund?'readonly':''}></label>
        ${quarter?'':`<label>${date}${meta.meeting||issued?' *':''}<input name="period" type="${issued?'text':'date'}" maxlength="80" ${meta.meeting||issued?'required':''}></label>`}
      </div>
      ${quarter?portfolio(rows,id,unavailable):''}
      <section class="fd-part"><h2>${meta.meeting?'Данные заседания':'Содержание'}</h2>
      ${fields.join('')}
      ${base.extra.map((title,i)=>`<label>${esc(title)}<textarea name="extra-${i}" rows="2" maxlength="4000"></textarea></label>`).join('')}</section>
      <div class="cluster"><button type="submit" class="btn primary">Скачать черновик ${office(kind)}</button>
        <a href="#room/${id}/templates-${kind}" target="_blank" rel="noopener">Настроить шаблон</a></div>
      <p class="muted">Заполненные поля останутся только в скачанном файле. Изменения шаблона применятся при следующем открытии.</p>
      <p role="status" data-result></p>
    </form><div data-file></div>`;
}

async function download(body){
  const response=await fetch(projectBase+'/fund/export',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});
  if(!response.ok){
    const detail=(await response.json().catch(()=>null))?.detail;
    const message=detail?.[0]?.msg;
    throw new Error(typeof detail==='string'?detail:message?.startsWith('Value error, ')?message.slice(13):'Проверьте поля и источники. Если ошибка повторится, обновите список проектов.');
  }
  const blob=await response.blob(), url=URL.createObjectURL(blob);
  const a=document.createElement('a');
  a.href=url;
  a.download=fileName(body);
  document.body.append(a);
  a.click();
  a.remove();
  setTimeout(()=>URL.revokeObjectURL(url),60000);
  return {blob,name:a.download};
}

export function fileName(body){
  const subject=body.subject.replace(/[^\p{L}\p{N} -]/gu,'').trim().slice(0,65);
  const period=body.period.replace(/[^\p{L}\p{N} -]/gu,'').trim().slice(0,30);
  return ['MMA',body.kind,subject,period].filter(Boolean).join('-')+
    (body.kind==='presentation'?'.pptx':'.docx');
}

function offerRoom(slot,file,deal){
  slot.innerHTML=`<form class="fd-form"><label>Этап сделки<select name="stage">
    ${Object.entries(stages).map(([key,title])=>`<option value="${key}" ${deal.stage===key?'selected':''}>${esc(title)}</option>`).join('')}
    </select></label><button class="btn" type="submit">Сохранить в дата-рум</button><p role="status"></p></form>`;
  const form=slot.querySelector('form');
  form.onsubmit=async e=>{
    e.preventDefault();
    const stage=form.elements.stage.value,btn=form.querySelector('button');
    if(btn.disabled)return;
    btn.disabled=true;
    const data=new FormData();
    data.append('file',file.blob,file.name);
    try{
      const updated=await projectRequest('','/deals/'+deal.id+'/files/'+stage+'?revision='+deal.revision,'POST',data);
      deal.revision=updated.revision;
      slot.innerHTML=`<p role="status">Черновик сохранён. <a href="#room/${deal.id}/${stage}">Открыть в дата-руме</a></p>`;
    }catch(error){form.querySelector('p').textContent=error.message;btn.disabled=false}
  };
}

export async function openPreparation(page,deal,tab){
  page.classList.add('fund-docs');
  if(deal.document_preparation && tab.startsWith('prepare-meetings')){
    const {openCommittee}=await import('./committee.js');
    return openCommittee(page,deal,tab);
  }
  if(deal.document_preparation && tab.startsWith('prepare-forms')){
    const {openForms}=await import('./sampleForms.js');
    return openForms(page,deal,tab);
  }
  if(deal.document_preparation && (tab==='prepare'||tab.startsWith('prepare-quarter-'))){
    const {openQuarter}=await import('./quarter.js');
    return openQuarter(page,deal,tab);
  }
  const forms=await projectRequest('','/fund/forms');
  const [,key]=tab.split('-');
  if(tab.startsWith('templates'))return settings(page,forms,key,deal.id);
  let files=[],notice='';
  if(deal.project_id){
    try{files=(await projectRequest(deal.project_id)).files||[]}
    catch{notice='Исходные файлы анализа пока недоступны.'}
  }
  page.innerHTML=fundIndex(forms,deal,files,Object.hasOwn(forms,key)?key:'summary');
  const form=page.querySelector('[data-select]'),slot=page.querySelector('[data-editor]');
  const status=form.querySelector('[role=status]:not([data-upload-status])'),title=form.elements.namedItem('title');
  const chosen=()=>[...form.querySelectorAll('input[type=checkbox]:checked')].map(el=>
    (el.name==='originals'?files:deal.files).find(f=>(f.id||f.sha)===el.value)||{});
  const uploading=attachSources(form,deal,chosen,f=>{
    const list=form.querySelector('[data-sources]');
    list.insertAdjacentHTML('afterbegin',item(f,'files',stages[f.stage]+' · версия '+f.version));
    list.firstElementChild.querySelector('input').checked=true;
    form.querySelector('button[type=submit]').disabled=false;
    slot.replaceChildren();
    status.textContent='';
  });
  status.textContent=notice;
  let custom=false;
  title.oninput=()=>{custom=true};
  form.elements.kind.onchange=()=>{
    if(!custom)title.value=(forms[form.elements.kind.value].title+' · '+deal.name).slice(0,160);
  };
  form.oninput=e=>{
    if(e.target.type==='file')return;
    if(e.target!==title){slot.replaceChildren();status.textContent=''}
    else slot.querySelector('form')?.dispatchEvent(new Event('input'));
  };
  async function prepare(manual){
    if(uploading()||form.inert||!form.reportValidity()||!title.value.trim())return;
    const data=new FormData(form),kind=data.get('kind');
    const body={kind,files:data.getAll('files'),originals:data.getAll('originals')};
    const count=body.files.length+body.originals.length;
    if(!manual&&(!count||count>6)){status.textContent='Отметьте от одного до шести документов.';return}
    if(!manual&&selectionError([],chosen())){status.textContent=selectionError([],chosen());return}
    form.inert=true;
    status.textContent='Подбираю выдержки для разделов документа…';
    slot.replaceChildren();
    try{
      const draft=manual?{fields:{},unused:[]}:await projectRequest('','/deals/'+deal.id+'/draft?revision='+deal.revision,'POST',body);
      status.textContent=draft.unused.length?'Нет подходящих выдержек из файлов «'+draft.unused.join('», «')+'». Проверьте их вручную.':'';
      bindDraft(slot,deal,kind,forms[kind],draft,title);
      slot.scrollIntoView({block:'start'});
    }catch(error){status.textContent=error.message}
    finally{form.inert=false}
  }
  form.onsubmit=e=>{e.preventDefault();prepare(false)};
  form.querySelector('[data-manual]').onclick=()=>prepare(true);
}

function bindDraft(page,deal,kind,meta,draft,title){
  const base=load(kind),items=[deal];
  page.innerHTML=editor(kind,meta,base,items,deal.id,false);
  const form=page.querySelector('form'),status=form.querySelector('[data-result]'),submit=form.querySelector('[type=submit]');
  for(const [key,value] of Object.entries(draft.fields)){
    const field=form.elements.namedItem('field-'+key);
    if(field)field.value=value;
  }
  if(kind==='lp')bindMetrics(form,items);
  const fileSlot=page.querySelector('[data-file]');
  let generation=0;
  const invalidate=()=>{generation++;fileSlot.replaceChildren();status.textContent='';};
  form.addEventListener('input',invalidate);
  form.addEventListener('click',e=>{if(e.target.closest('[data-remove],[data-add],[data-import]'))invalidate();});
  form.onsubmit=async e=>{
    e.preventDefault();
    if(submit.disabled)return;
    const read=name=>form.elements.namedItem(name).value.trim();
    try{
      const body={
        kind,subject:title.value.trim(),period:read('period'),fund:read('fund'),
        fields:Object.fromEntries(Object.keys(meta.fields).map(k=>[k,read('field-'+k)])),
        extra:base.extra.map((title,i)=>({title,value:read('extra-'+i)})),
        reference:null
      };
      if(kind==='lp')body.metrics=metrics(form,body.period);
      submit.disabled=true;
      status.textContent='Готовлю черновик…';
      fileSlot.replaceChildren();
      const before=generation, file=await download(body);
      if(before===generation){
        status.textContent='Скачивание началось. Перед выпуском сверьте документ с источниками.';
        offerRoom(fileSlot,file,deal);
      }else status.textContent='Форма изменилась во время сборки. Скачайте обновлённый документ.';
    }catch(error){status.textContent=error instanceof TypeError?'Не удалось получить файл. Проверьте подключение к серверу.':error.message;}
    finally{submit.disabled=false;}
  };
}
