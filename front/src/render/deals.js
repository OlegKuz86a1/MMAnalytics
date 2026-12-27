import {managesFunds} from '../api/fundScope.js';
import {fileTypes,projectBase,projectRequest} from '../api/documents.js';
import {fileURL} from './attachments.js';

export const stages={
  screening:'Скрининг',ic1:'ИК1',review:'Комплексная проверка',ic2:'ИК2',
  closing:'Закрытие сделки',monitoring:'Мониторинг',exit:'Выход'
};
const esc=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const date=s=>new Date(s).toLocaleDateString('ru-RU');
const request=(path='',method='GET',body)=>projectRequest('','/deals'+path,method,body);
const options=(items,selected)=>Object.entries(items).map(([v,n])=>
  `<option value="${esc(v)}" ${v===selected?'selected':''}>${esc(n)}</option>`).join('');
const projectLabel=p=>p.company||p.investment_title||p.filename.replace(/\.[^.]+$/,'');
const asNumber=v=>v==null?'Нет плана':String(v).replace('.',',').replace(/\B(?=(\d{3})+(?!\d|.*,))/g,' ');
const empty=s=>`<p class="deal-empty">${s}</p>`;
const listLink=(route,deal)=>'#'+route+'/'+encodeURIComponent(deal.id);

export function selectDeals(data,route,stage,query){
  const normal=s=>s.trim().toLowerCase().replaceAll('ё','е');
  const q=normal(query);
  return data.filter(row=>(stage?row.stage===stage:route!=='portfolio'||row.stage==='monitoring')
    &&normal([row.name,row.owner,row.next_action].join(' ')).includes(q));
}

function catalogue(el,route,data,icon){
  const monitor=route==='portfolio';
  const filters=monitor?{monitoring:'В портфеле',exit:'После выхода'}:{'':'Все этапы',...stages};
  el.innerHTML=`<div class="spread"><h1>${monitor?'Портфель':'Дата-рум'}</h1>
    <a class="btn primary" href="#${route}/new">${icon('plus',17)}${monitor?'Добавить компанию':'Создать сделку'}</a></div>
    <p class="deal-intro">${monitor?'Сравнивайте план и факт за квартал. В отчёт инвесторам попадут только выбранные показатели.':'Здесь хранятся документы сделок по этапам, от первичного отбора до выхода фонда.'}</p>
    <div class="deal-filters"><input type="search" aria-label="Поиск по сделкам" placeholder="Компания или ответственный">
    <select aria-label="Этап сделки">${options(filters)}</select></div>
    <div class="deal-rows"></div>
    <div class="cluster">
    ${monitor?'<a class="textlink" href="#room">Все сделки</a>':
      '<a class="textlink" href="#projects">Открыть проекты</a><a class="textlink" href="#portfolio">Мониторинг портфеля</a>'}
    </div>`;
  const search=el.querySelector('input'),filter=el.querySelector('select');
  const draw=()=>{
    const rows=selectDeals(data,route,filter.value,search.value);
    const none=search.value||(!monitor&&filter.value)||filter.value==='exit'?'Сделок с такими условиями нет.':
      monitor?'В портфеле пока нет компаний. Добавьте компанию или переведите сделку на этап «Мониторинг» в дата-руме.':
      'Создайте сделку для работы с документами. В карточке можно выбрать существующий проект или начать без анализа.';
    el.querySelector('.deal-rows').innerHTML=rows.map(d=>`<a class="deal-row" href="${listLink(route,d)}">
      <span><strong>${esc(d.name)}</strong><small>${esc(d.next_action||d.owner||'Обновлено '+date(d.updated))}</small></span>
      <span>${monitor?esc(d.metrics[0]?.period||'Нет показателей'):stages[d.stage]}</span>
      <span>${monitor?'Показателей '+d.metrics.length:'Файлов '+d.files.length}</span>${icon('caret-right',16)}</a>`).join('')||empty(none);
  };
  search.oninput=filter.onchange=draw;draw();
}

function editor(deal,projects,data,route,selected){
  const linked=new Set(data.map(d=>d.project_id));
  const projectOptions=projects.filter(p=>!linked.has(p.id)).map(p=>`<option value="${esc(p.id)}" ${p.id===selected?'selected':''}>${esc(projectLabel(p))} (${esc(p.id.slice(0,6))})</option>`).join('');
  const project=projects.find(p=>p.id===selected);
  return `<form class="deal-form" data-profile>
    ${deal?.project_id?'':`<label class="deal-wide">Связать с анализом<select name="project_id"><option value="">Без привязки к проекту</option>${projectOptions}</select></label>`}
    <label class="deal-wide">Название компании или сделки<input name="name" required maxlength="180" value="${esc(deal?.name||(project?projectLabel(project):''))}"></label>
    <label>Этап<select name="stage">${options(stages,deal?.stage||(route==='portfolio'?'monitoring':'screening'))}</select></label>
    <label>Ответственный<input name="owner" maxlength="120" value="${esc(deal?.owner)}"></label>
    <label class="deal-wide">Следующее действие<textarea name="next_action" maxlength="600" rows="2">${esc(deal?.next_action)}</textarea></label>
    <div class="cluster deal-wide"><button class="btn primary">${deal?'Сохранить изменения':'Создать'}</button>
    <a class="textlink" href="#${route}">К списку</a></div><p role="alert"></p></form>`;
}

function history(deal){
  return `<details><summary>История изменений</summary>
    ${deal.history.map(e=>`<p><time>${date(e.stamp)}</time> ${esc(e.description)}</p>`).join('')}</details>`;
}

export function filesHTML(deal,stage){
  return deal.files.filter(f=>f.stage===stage).map(f=>`<div class="deal-file">
    <a href="${projectBase}/deals/${deal.id}/files/${f.id}" download>${esc(f.name)}</a>
    <small>Версия ${f.version} от ${date(f.added)}</small>
    <button class="textlink" data-remove="${f.id}" aria-label="Удалить ${esc(f.name)}, версия ${f.version}">Удалить</button>
    </div>`).join('')||empty('На этом этапе пока нет файлов.');
}

function room(deal,selected){
  const stage=Object.hasOwn(stages,selected)?selected:deal.stage;
  return `<section class="deal-section"><h2>Документы по этапам</h2>
    <nav class="deal-tabs" aria-label="Этапы сделки">${Object.entries(stages).map(([s,name])=>{
      const n=deal.files.filter(f=>f.stage===s).length;
      return `<a href="#room/${deal.id}/${s}" ${stage===s?'aria-current="page"':''}>${name}${n?' ('+n+')':''}</a>`;
    }).join('')}</nav>
    <div class="deal-rows">${filesHTML(deal,stage)}</div>
    <form class="deal-upload" data-upload="${stage}">
      <label>Добавить в раздел «${stages[stage]}»<input name="file" type="file" accept="${fileTypes}" required></label>
      <button class="btn primary">Сохранить файл</button>
      <p class="muted">PDF, Word, Excel или PowerPoint до 25 МБ. На сделку доступно 250 МБ. Файл с тем же именем создаёт новую версию.</p>
      <p role="alert"></p></form>
    <p class="muted">Эти документы остаются в сделке. Загрузка не запускает анализ и не публикует файл в базе знаний.</p></section>`;
}

function indicatorForm(){
  const today=new Date();
  const field=(title,key,limit=180,required=true)=>`<label>${title}<input name="${key}" maxlength="${limit}" ${required?'required':''}></label>`;
  return `<details data-metric-editor><summary>Записать показатель</summary>
    <form class="deal-form" data-metric>
      <label>Год<input type="number" min="2000" max="2099" name="year" required value="${today.getFullYear()}"></label>
      <label>Квартал<select name="quarter">${options({Q1:'Первый',Q2:'Второй',Q3:'Третий',Q4:'Четвёртый'},'Q'+(Math.floor(today.getMonth()/3)+1))}</select></label>
      ${field('Показатель','indicator') }${field('Единица измерения','unit',30)}
      ${field('План, если есть','plan',24,false)}${field('Факт','actual',24)}
      ${field('Источник и страница','source',400)}${field('Пояснение','note',600,false)}
      <div class="deal-wide"><button class="btn primary">Сохранить показатель</button></div><p role="alert"></p>
    </form></details>`;
}

export function metricsHTML(deal){
  return `<section class="deal-section"><h2>План и факт по кварталам</h2>
    ${deal.metrics.length?`<div class="deal-measures">${deal.metrics.map((m,i)=>
      `<article><div class="spread"><h3>${esc(m.indicator)}, ${esc(m.unit)}</h3><span>${esc(m.period)}</span></div>
      <dl><div><dt>План</dt><dd>${asNumber(m.plan)}</dd></div><div><dt>Факт</dt><dd>${asNumber(m.actual)}</dd></div>
      <div><dt>Отклонение</dt><dd>${m.change!=null?asNumber(m.change):'Нет плана'}${m.percent!=null?' ('+asNumber(m.percent)+'%)':''}</dd></div></dl>
      <p>${esc(m.note)}</p><div class="spread"><small>По данным документа ${esc(m.source)}</small>
      <button class="textlink" data-edit="${i}">Уточнить</button></div></article>`).join('')}</div>`:
      empty('Добавьте фактическое значение и его источник. Если есть план, MMA рассчитает отклонение.')}
    ${indicatorForm()}</section>`;
}

export function parseMetric(fields){
  const decimal=value=>value.trim().replace(/\s/g,'').replace(',','.');
  const {year,quarter,actual,plan,...meta}=fields;
  const out={...meta,period:year+'-'+quarter,plan:decimal(plan)||null,actual:decimal(actual)};
  if([out.plan,out.actual].some(v=>v!==null&&!/^-?\d{1,15}(\.\d{1,6})?$/.test(v)))
    throw Error('Укажите план и факт числами без единиц измерения. После запятой допустимо до шести цифр.');
  return out;
}

function detail(deal,route,tab,projects,data){
  const monitor=route==='portfolio';
  const analysis=projects.find(p=>p.id===deal.project_id);
  const related=analysis?`<a class="textlink" href="#project/${analysis.id}">Открыть анализ</a>`:
    deal.project_id?'<span class="muted">Связанный анализ недоступен.</span>':'';
  const links=monitor?`<a class="btn" href="#room/${deal.id}">Дата-рум</a>
    <a class="btn primary" href="#room/${deal.id}/prepare-lp">Отчёт инвесторам</a>`:
    `<a class="btn" href="#portfolio/${deal.id}">Показатели</a>
    <a class="btn" href="#room/${deal.id}/prepare">Подготовка документов</a>
    ${deal.document_preparation?'<a class="btn primary" href="#room/'+deal.id+'/prepare-meetings">Подготовить заседание</a>':''}`;
  return `<a class="textlink" href="#${route}">${monitor?'К портфелю':'Все сделки'}</a>
    <div class="spread deal-title"><h1>${esc(deal.name)}</h1><div class="cluster">${links}</div></div>
    <div class="cluster deal-data"><b>${stages[deal.stage]}</b> ${esc(deal.owner)} ${related}
      ${managesFunds()?`<a class="textlink" href="#settings/transfer/deal-${deal.id}">Перенести</a>`:''}</div>
    ${deal.next_action?`<p class="deal-next"><b>Следующее действие.</b> ${esc(deal.next_action)}</p>`:''}
    <details><summary>Изменить карточку сделки</summary>${editor(deal,projects,data,route)}</details>
    ${monitor?metricsHTML(deal):room(deal,tab)}
    ${!monitor&&analysis?.status==='done'?'<details data-source-files><summary>Исходные файлы анализа</summary><div></div></details>':''}
    ${history(deal)}`;
}

export async function openDeals(el,route,key,tab,icon){
  el.classList.add('deals');
  const data=await request();
  if(!key)return catalogue(el,route,data,icon);
  const fromProject=key==='project';
  const projects=await projectRequest('','?limit=500');
  const deal=data.find(d=>fromProject?d.project_id===tab:d.id===key);
  if(!deal&&key!=='new'&&(!fromProject||!projects.some(p=>p.id===tab)))
    throw Error('Сделка или проект недоступны. Проверьте ссылку.');
  if(deal&&route==='room'&&/^(prepare|templates)(-|$)/.test(tab)){
    const {openPreparation}=await import('./fundDocs.js');
    return openPreparation(el,deal,tab);
  }
  if(fromProject&&deal){
    if(el.isConnected)location.replace(listLink(route,deal));
    return;
  }
  const goBack=route==='portfolio'?'К портфелю':'Все сделки';
  const createLabel=route==='portfolio'?'Добавить компанию в портфель':'Создать сделку';
  const show=async row=>{
    el.innerHTML=row?detail(row,route,tab,projects,data):
      `<a class="textlink" href="#${route}">${goBack}</a><h1>${createLabel}</h1>
      <p class="deal-intro">Для сделки можно выбрать проект или заполнить карточку самостоятельно. Привязка сохранит доступ к исходным документам анализа.</p>
      ${editor(null,projects,data,route,fromProject?tab:null)}`;
    const run=async (form,send)=>{
      if(el.inert)return;
      const alert=form.querySelector('[role=alert]');
      alert.textContent='Сохраняю…';el.inert=true;
      try{
        const result=await send();
        if(!el.isConnected)return;
        if(!row)location.hash=listLink(route,result);
        else if(route==='portfolio'&&result.stage!==row.stage&&!['monitoring','exit'].includes(result.stage))
          location.hash=listLink('room',result);
        else{
          await show(result);
          const msg=document.createElement('p');
          msg.setAttribute('role','status');
          msg.textContent='Изменения сохранены.';
          el.querySelector('.deal-data').after(msg);
        }
      }catch(err){alert.textContent=err.message}
      finally{el.inert=false}
    };
    const profile=el.querySelector('[data-profile]');
    const picker=profile.elements.project_id;
    if(picker)picker.onchange=()=>{
      const p=projects.find(p=>p.id===picker.value);
      if(p&&(!profile.elements.name.value||profile.elements.name.value===picker.dataset.previous))
        profile.elements.name.value=picker.dataset.previous=projectLabel(p);
    };
    profile.onsubmit=e=>{
      e.preventDefault();
      const values=Object.fromEntries(new FormData(profile));
      values.project_id=row?.project_id||values.project_id||null;
      if(!values.name.trim()){profile.querySelector('[role=alert]').textContent='Укажите название сделки.';return}
      run(profile,()=>request(row?'/'+row.id+'?revision='+row.revision:'',row?'PUT':'POST',values));
    };
    if(!row)return;
    const path='/'+row.id,revision='?revision='+row.revision;
    const form=el.querySelector('[data-upload]');
    if(form){
      form.onsubmit=e=>{
        e.preventDefault();
        const body=new FormData(form);
        if(body.get('file').size>25*1024*1024){
          form.querySelector('[role=alert]').textContent='Размер файла превышает 25 МБ.';return;
        }
        run(form,()=>request(path+'/files/'+form.dataset.upload+revision,'POST',body));
      };
      for(const remove of el.querySelectorAll('[data-remove]')){
        remove.onclick=()=>{
          const file=row.files.find(f=>f.id===remove.dataset.remove);
          if(file&&confirm('Удалить «'+file.name+'», версия '+file.version+', из раздела «'+stages[file.stage]+'»?'))
            run(form,()=>request(path+'/files/'+file.id+revision,'DELETE'));
        };
      }
    }
    const originals=el.querySelector('[data-source-files]');
    if(originals)originals.ontoggle=async()=>{
      if(!originals.open)return;
      const area=originals.querySelector('div');
      area.textContent='Открываю список файлов…';
      try{
        const session=await projectRequest(row.project_id);
        area.innerHTML=`<p class="muted">Оригиналы хранятся в проекте. Выберите нужный этап выше и сохраните на него копию.</p>`+
          session.files.map((f,i)=>`<div class="deal-file"><a href="${esc(fileURL(row.project_id,i,f))}" download>${esc(f.name)}</a>
            <button type="button" class="btn" data-pin="${i}">Сохранить на этап</button></div>`).join('')+'<p role="alert"></p>';
        for(const pin of area.querySelectorAll('[data-pin]')){
          pin.onclick=()=>run(area,async()=>{
            const n=Number(pin.dataset.pin),file=session.files[n];
            const response=await fetch(fileURL(row.project_id,n,file));
            if(!response.ok)throw Error('Не удалось получить оригинал. Обновите список документов.');
            const body=new FormData();
            body.append('file',await response.blob(),file.name);
            return request(path+'/files/'+form.dataset.upload+revision,'POST',body);
          });
        }
      }catch(err){area.textContent=err.message}
    };
    const metric=el.querySelector('[data-metric]');
    if(!metric)return;
    el.querySelectorAll('[data-edit]').forEach(button=>button.onclick=()=>{
      const {period,...m}=row.metrics[Number(button.dataset.edit)];
      const [year,quarter]=period.split('-');
      for(const [key,value] of Object.entries({...m,year,quarter})){
        if(metric.elements.namedItem(key))metric.elements.namedItem(key).value=value??'';
      }
      el.querySelector('[data-metric-editor]').open=true;
      metric.elements.actual.focus();
    });
    metric.onsubmit=e=>{
      e.preventDefault();
      const alert=metric.querySelector('[role=alert]');
      try{
        const body=parseMetric(Object.fromEntries(new FormData(metric)));
        if(!body.source.trim()||!body.indicator.trim()||!body.unit.trim())
          throw Error('Укажите показатель, единицу измерения и источник.');
        const same=row.metrics.find(m=>m.period===body.period&&m.indicator.toLowerCase()===body.indicator.trim().toLowerCase());
        if(same&&!confirm('Заменить показатель «'+same.indicator+'» за '+same.period+'?'))return;
        run(metric,()=>request(path+'/metrics'+revision,'PUT',body));
      }catch(err){alert.textContent=err.message}
    };
  };
  await show(deal);
}
