import {attachSources,sourcePicker} from './sourceUpload.js';
import {projectBase,projectRequest,fileTypes} from '../api/documents.js';
import {stages} from './deals.js';
import '../sampleForms.css';

const esc=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const office=f=>f.fmt==='xlsx'?'Excel':'Word';
const option=(choices,current)=>Object.entries(choices).map(([v,t])=>`<option value="${esc(v)}" ${v===current?'selected':''}>${esc(t)}</option>`).join('');
const types={text:'Текст',number:'Число',rub:'Рубли',percent:'Проценты'};
const sourceTypes={any:'Все документы',docx:'Word',xlsx:'Excel',pdf:'PDF',pptx:'PowerPoint'};
const places=f=>esc(f.places.length>1?f.places[0]+' и ещё '+(f.places.length-1):f.places[0]);
const note=text=>`<p class="muted">${esc(text)}</p>`;
function layoutNotes(warnings=[]){
  const hidden=warnings.filter(t=>t.includes('Есть скрытые строки'));
  return warnings.filter(t=>!hidden.includes(t)).map(note).join('')+(hidden.length?
    '<details><summary>Скрытые строки и столбцы на листах ('+hidden.length+')</summary>'+hidden.map(note).join('')+'</details>':'');
}
const button=t=>`<button class="btn primary" type="submit">${t}</button><p role="status"></p>`;

export async function openForms(page,deal,tab){
  const prefix='/deals/'+deal.id, base=prefix+'/forms';
  const address='#room/'+deal.id+'/prepare-forms';
  const request=(path='',method='GET',body)=>projectRequest('',base+path,method,body);
  const target=tab.slice('prepare-forms-'.length);
  const link=(f)=>f.stage==='analysis'?projectBase+'/'+deal.project_id+'/files/'+f.version+'?sha='+f.sha:projectBase+prefix+'/files/'+f.id;
  const header=(title,back=false)=>`<div class="spread"><a class="fd-return" href="${back?address:'#room/'+deal.id+'/prepare'}">${back?'К формам':'Подготовка документов'}</a><a class="fd-return" href="#room/${deal.id}">${esc(deal.name)}</a></div><h1>${esc(title)}</h1>`;
  const el=q=>page.querySelector(q);
  const go=tail=>{location.hash=address+(tail?'-'+tail:'')};
  function submit(fn,msg){
    const form=el('form'),status=el('p[role=status]:not([data-progress])'),send=el('button[type=submit]');
    form.onsubmit=async e=>{
      e.preventDefault();
      if(send.disabled)return;
      send.disabled=true;status.textContent=msg;
      try{await fn(form)}
      catch(err){status.textContent=err.message;send.disabled=false}
    };
  }
  async function archive(id){
    if(!confirm('Убрать форму из списка? Выпущенные документы останутся в дата-руме.'))return;
    try{await request('/library/'+id+'/archive','POST');go('')}
    catch(err){el('p[role=status]:not([data-progress])').textContent=err.message}
  }
  async function home(){
    const {forms,runs,excluded}=await request();
    page.innerHTML=header('Документ по образцу')+`<section class="fd-group sf">
      <div data-materials class="fd-part"><div class="spread"><h2>Исходные документы</h2><a href="#room/${deal.id}/prepare-ballot">Бюллетень для голосования</a></div>
      ${sourcePicker(stages[deal.stage]||'Текущий этап')}
      <details><summary>Документы в дата-руме (<span data-total></span>)</summary><div data-library-files></div></details>
      <p class="muted">Выберите форму ниже, затем отметьте документы для заполнения.</p></div>
      </section><section class="fd-group sf"><div class="spread"><h2>Формы фонда</h2><a href="${address}-finance">Сверить показатели</a><a class="btn primary" href="${address}-new">Загрузить образец</a></div>
      ${forms.length?forms.map(f=>`<a class="fd-item" href="${address}-${f.status==='draft'?'check':'use'}-${f.id}"><span><strong>${esc(f.name)}</strong><span class="sub">${office(f)}, версия ${f.edition}</span></span><span>${f.status==='draft'?'Проверить поля':'Выбрать материалы'}</span></a>`).join(''):note('Загрузите бланк или заполненный пример. После проверки форму можно использовать в других сделках.')}
      </section>${runs.length?`<section class="fd-group"><h2>Документы сделки</h2>${runs.map(r=>`<a class="fd-item" href="${address}-run-${r.id}"><span><strong>${esc(r.name)}</strong><span class="sub">${office(r)}, версия формы ${r.edition}</span></span><span>${r.output?'Выпущен':'Черновик'}</span></a>`).join('')}</section>`:''}`;
    const refresh=()=>{
      const files=deal.files.filter(f=>!excluded.includes(f.id));
      el('[data-total]').textContent=files.length;
      el('[data-library-files]').innerHTML=files.map(f=>`<a class="fd-item" href="${link(f)}">${esc(f.name)}, версия ${f.version}</a>`).join('');
    };
    refresh();
    attachSources(el('[data-materials]'),deal,()=>[],()=>{refresh();el('[data-materials] details').open=true});
  }
  function upload(prev){
    page.innerHTML=header(prev?'Новая версия формы':'Загрузить образец',true)+`<form class="fd-form sf">
      <label>Название формы<input name="name" value="${esc(prev?.name)}" maxlength="100" required placeholder="Например, резюме проекта"></label>
      <label>Что у вас есть<select name="mode">${option({blank:'Пустой бланк',pair:'Бланк и заполненный пример',filled:'Только заполненный пример'},'blank')}</select></label>
      <label><span data-title>Бланк</span><input type="file" name="file" required accept=".docx,.xlsx"></label>
      <label hidden>Пример заполнения<input type="file" name="example" accept=".docx,.xlsx"></label>
      ${note('Word или Excel до 5 МБ. Для сложной формы лучше приложить пустой оригинал. Данные для документа возьмём только из материалов сделки.')}
      ${button('Найти поля')}</form>`;
    const mode=el('[name=mode]'),example=el('[name=example]');
    mode.onchange=()=>{
      example.parentElement.hidden=mode.value!=='pair';
      example.required=mode.value==='pair';
      el('[data-title]').textContent=mode.value==='filled'?'Заполненный пример':'Бланк';
    };
    el('[name=file]').onchange=e=>{
      if(!el('[name=name]').value)el('[name=name]').value=(e.target.files[0]?.name||'').replace(/\.[^.]+$/,'').slice(0,100);
    };
    submit(async form=>{
      const data=new FormData(form);
      if(prev)data.set('previous',prev.id);
      if(mode.value!=='pair')data.delete('example');
      const result=await request('/inspect','POST',data);
      go('check-'+result.id);
    },'Читаем структуру и проверяем связи');
  }
  function check(f){
    page.innerHTML=header(f.name,true)+`<form class="fd-form sf">
      ${note(office(f)+'. Найдено полей: '+f.fields.length+'. Мест заполнения: '+f.count+'.'+(f.sheets.length?' Листов: '+f.sheets.length+'. Формул: '+f.formulas+'.':''))}
      ${f.warnings.length?`<details open><summary>Что проверить при выпуске</summary>${layoutNotes(f.warnings)}</details>`:''}
      <details><summary>Постоянный текст и числа (${f.constants.length})</summary><div class="sf-scroll">${f.constants.map(note).join('')}</div></details>
      <h2>Поля для заполнения</h2>
      ${note('Проверьте подписи и типы значений. Одна правка действует во всех местах этого поля.')}
      <section>${f.fields.map(g=>`<details data-field="${g.id}"><summary>${esc(g.label)}<span class="sub">${places(g)}, ${types[g.kind]}${g.example?', заполнено в примере':''}</span></summary>
        <div class="sf-controls">
        <label>Поле в источнике<input name="label" ${g.year?'readonly':''} value="${esc(g.label)}" maxlength="175" required></label>
        <label>Действие<select name="action">${option({fill:'Заполнить',skip:'Оставить пустым',...(g.repeat?{repeat:'Повторить строку'}:{})},'fill')}</select></label>
        <label>Тип значения<select name="kind" ${g.year?'disabled':''}>${option(types,g.kind)}</select></label>
        <label>Допустимые источники<select name="source">${option(sourceTypes,'any')}</select></label>
        <label><input name="required" type="checkbox" ${g.required?'checked':''}> Обязательное поле</label>
        ${g.places.length>1?note(g.places.join(', ')):''}
        </div></details>`).join('')}</section>
      <label><input type="checkbox" required name="reviewed"> Я проверил форму. В постоянном тексте и числах нет данных другой сделки.</label>
      <div class="cluster">${button('Сохранить форму для фонда')}<button type="button" class="btn" data-remove>Удалить черновик</button></div></form>`;
    el('[data-remove]').onclick=()=>archive(f.id);
    submit(async form=>{
      const fields=[...form.querySelectorAll('[data-field]')].map(row=>{
        const pick=k=>row.querySelector('[name="'+k+'"]');
        return {id:row.dataset.field,label:pick('label').value,action:pick('action').value,source:pick('source').value,kind:pick('kind').value,required:pick('required').checked};
      });
      await request('/library/'+f.id+'/publish','POST',{reviewed:true,fields});go('use-'+f.id);
    },'Сохраняем версию формы');
  }
  async function choose(f,parent){
    const list=await request(),selected=new Set(parent?.files.map(i=>i.id)||[]);
    const token=crypto.randomUUID();
    page.innerHTML=header(f.name,true)+`<form class="fd-form sf">
      <div class="spread"><span>${office(f)}, версия ${f.edition}</span><div class="cluster"><a href="${address}-new-${f.id}">Обновить форму</a><button type="button" data-archive class="textlink">В архив</button></div></div>
      <label>Название документа<input name="name" value="${esc(parent?.name||f.name+' ('+deal.name+')')}" maxlength="130" required></label>
      <section class="fd-part"><h2>Материалы сделки</h2>
      ${parent?note('Выберите новую версию источника вместо старой. Предыдущий выпуск останется в сделке.'):''}
      <div data-files></div>
      <label class="sf-attach">Добавить в дата-рум<input type="file" accept="${fileTypes}" multiple></label>
      ${note('До шести файлов по 25 МБ, вместе до 60 МБ. Для сумм укажите валюту и масштаб. Для процентов используйте знак %.')}
      </section>
      ${f.fmt==='xlsx'&&f.fields.some(x=>x.action!=='skip'&&!x.year&&x.kind!=='text')?`<label>Год для показателей без даты в бланке
        <input type="number" min="1900" max="2100" step="1" name="year" value="${esc(parent?.year)}" placeholder="Все периоды">
        <span class="sub">Система выберет годовой столбец. Если в бланке уже есть год, действует он. Значения без периода проверьте отдельно.</span></label>`:''}
      <label><input type="checkbox" name="qwen" checked> Найти ответы в тексте с помощью локальной Qwen4</label>
      <label><input type="checkbox" name="vision" checked> Разобрать таблицы, графики и изображения с помощью Qwen3-VL-4B</label>
      ${note('Обе модели работают локально. Для распознавания выберем до 48 страниц PDF и изображений из файлов Office. Ответы можно сверить с оригиналами.')}
      ${button('Подобрать данные')}</form>`;
    const box=el('[data-files]'),picker=el('input[type=file]'),send=el('button[type=submit]'),status=el('p[role=status]:not([data-progress])');
    el('[data-archive]').onclick=()=>archive(f.id);
    function refresh(){
      box.innerHTML=[...list.originals,...deal.files.filter(i=>!list.excluded.includes(i.id))].map(i=>`<div class="spread"><label><input type="checkbox" value="${i.id}" ${selected.has(i.id)?'checked':''}> ${esc(i.name)}<span class="sub">${stages[i.stage]||'Из анализа проекта'}, версия ${i.version}</span></label><a href="${link(i)}">Скачать</a></div>`).join('');
    }
    refresh();
    box.onchange=e=>{if(e.target.checked)selected.add(e.target.value);else selected.delete(e.target.value)};
    picker.onchange=async()=>{
      send.disabled=picker.disabled=true;status.textContent='Сохраняем материалы';
      const errors=[];
      for(const file of picker.files){
        try{
          if(selected.size>=6||file.size>25*1024**2)throw new Error('Проверьте количество и размер файлов.');
          const data=new FormData();data.append('file',file);
          const updated=await projectRequest('',prefix+'/files/'+deal.stage+'?revision='+deal.revision,'POST',data);
          selected.add(updated.files.find(item=>!deal.files.some(old=>old.id===item.id)).id);
          deal=updated;refresh();
        }catch(e){errors.push(e.message)}
      }
      status.textContent=errors.join(' ');picker.value='';send.disabled=picker.disabled=false;
    };
    submit(async form=>{
      if(!selected.size||selected.size>6)throw new Error('Выберите от одного до шести файлов.');
      const result=await request('/runs','POST',{form:f.id,year:form.elements.namedItem('year')?.valueAsNumber||null,vision:form.elements.namedItem('vision').checked,qwen:form.elements.namedItem('qwen').checked,name:form.elements.namedItem('name').value,files:[...selected],revision:deal.revision,token,parent:parent?.id,version:parent?.version});
      go('run-'+result.id);
    },'Сверяем поля с материалами сделки');
  }
  function review(r){
    const fields=r.fields.filter(f=>f.action!=='skip');
    const changed=new Set();
    const path='/runs/'+r.id;
    const ai=r.ai||{},busy=ai.status==='reading';
    const count=fields.filter(f=>f.options.some(o=>o.model==='qwen4')).length;
    const v=r.vision;
    const filled=fields.filter(f=>f.value).length;
    const modelName=o=>o.model==='qwen4'?'Qwen4':o.model;
    function visualResults(){
      if(!v)return '';
      const kinds={table:'Таблицы',chart:'Графики',diagram:'Схемы',image:'Изображения'};
      const groups=Object.entries(kinds).map(([kind,title])=>{
        const rows=v.rows.filter(o=>o.kind===kind);
        if(!rows.length)return '';
        return `<details data-kind="${kind}"><summary>${title} (${rows.length})</summary>
          ${rows.map(o=>{
            const file=r.files.find(i=>i.id===o.file_id);
            return `<p>${esc(o.quote)}<br><a class="sub" href="${projectBase+base+path}/evidence/${o.id}" target="_blank" rel="noopener">${esc(file?.name)} · ${esc(o.place)}</a></p>`;
          }).join('')}</details>`;
      }).join('');
      const total=v.pages.filter(p=>!['skipped','failed'].includes(p.route)).length;
      const comparison=v.finished&&v.before!==undefined?'В прошлом черновике заполнено '+v.before+' полей, сейчас '+filled+'. ':'';
      const skipped=v.pages.filter(p=>p.route==='skipped').length;
      const extra=(v.available||0)-v.total;
      return `${comparison?note(comparison):''}
        ${v.failed?note('Сбоев при чтении изображений — '+v.failed+'. Для повторной попытки обновите материалы.'):''}
        ${v.finished&&!v.total&&!v.failed?note('Подходящих изображений не найдено.'):''}
        ${groups||total?`<details data-visual><summary>Таблицы и изображения · ${v.rows.length} фрагментов</summary>
          ${note('Qwen3-VL-4B · обработано страниц и изображений — '+total+'. Из предыдущих проверок — '+v.cached+'. '+(skipped?'Пропущено — '+skipped+'. ':'')+(extra?'Сверх лимита — '+extra+'. ':'')+'Сверьте подписи и значения с оригиналом. Данные компании требуют проверки.')}
          <div class="sf-scroll">${groups||'Нет однозначных значений для формы.'}</div></details>`:''}`;
    }
    const citations=fields.flatMap(f=>f.options.filter(o=>o.model));
    const uniqueFiles=new Set(citations.map(o=>o.file_id)).size;
    const repeated=citations.length>new Set(citations.map(o=>o.file_id+'|'+o.place+'|'+o.quote)).size;
    const coverage=count?'Исходных файлов в ответах — '+uniqueFiles+'. '+(repeated?'В нескольких разделах использован один и тот же фрагмент. ':''):'';

    const progress=busy&&ai.stage==='vision'?'Qwen3-VL-4B проверяет таблицы и изображения. '+(v.total?'Обработано '+v.done+' из '+v.total+'. ':'')+'Можно закрыть страницу.':
      busy?'Qwen4 читает материалы и сверяет ответы с текстом. '+(ai.total?'Проверено '+ai.done+' из '+ai.total+'. ':'')+'Можно закрыть страницу.':
      ['failed','interrupted'].includes(ai.status)?'Проверка прервалась. Сохранённые ответы доступны. Повторите поиск или заполните поля вручную.':
      ai.status==='done'?(count?'Ответов по разделам от Qwen4 — '+count+'. '+coverage:'')+(ai.used<ai.available?'В последней подборке '+ai.used+' из '+ai.available+' фрагментов. ':'')+(r.output?'':'Перед выпуском проверьте ответы по источникам.'):'';
    const retry=!busy&&r.can_read&&!r.output;

    const groups=r.review_groups||[];
    const grouped=new Set(groups.flatMap(g=>g.fields));
    function inSheet(field){
      const parts=field.value.replace(/^-/, '').split('.');
      const places=String(field.scale).length-1;
      const left=parts[0].padStart(places+1,'0');
      const whole=left.slice(0,left.length-places).replace(/\B(?=(\d{3})+(?!\d))/g,' ');
      const fraction=(left.slice(left.length-places)+(parts[1]||'')).replace(/0+$/,'');
      return (field.value.startsWith('-')?'−':'')+whole+(fraction?','+fraction:'');
    }
    function reviewPanel(g,index){
      const file=r.files.find(i=>i.id===g.file_id);
      const rows=fields.filter(f=>g.fields.includes(f.id));
      return `<details class="fd-part" data-group="${index}">
        <summary>${g.annual?'Сверить суммы':'Сверить ответы'} по файлу «${esc(file.name)}» (${rows.length})</summary>
        <a href="${link(file)}">Скачать источник</a>
        ${rows.map(f=>{
          const o=f.options[0];
          const proof=o.page&&(o.visual||/\.pdf$/i.test(file.name))?
            `<a href="${projectBase+base+path}/evidence/${o.id}" target="_blank" rel="noopener">${esc(o.place)}</a>`:esc(o.place);
          if(g.annual)return `<div class="sf-checkpair">
            <p><strong>${esc(f.label)}</strong></p><p>В Excel · ${esc(places(f))} · ${esc(inSheet(f))}</p>
            <p class="muted">${proof} · ${esc(o.quote)}</p>
            <label class="sf-inline"><input type="checkbox" data-defer="${f.id}"> Проверить отдельно</label></div>`;
          return `<section class="sf-checkpair">
            <h3>${esc(f.label)}</h3><p>${esc(f.value)}</p>
            <p class="muted">${proof} · ${esc(modelName(o))}</p>
            <blockquote>${esc(o.quote)}</blockquote>
            <label class="sf-inline"><input type="checkbox" data-defer="${f.id}"> Проверить отдельно</label>
          </section>`;
        }).join('')}
        ${g.annual?`<label class="sf-inline"><input type="checkbox" data-table> Сверил проект «${esc(r.project)}», годы, единицы и суммы с исходной таблицей.</label>`:''}
        <div><button type="button" class="btn" data-agree ${g.annual?'disabled':''}>Подтвердить по источнику (${rows.length})</button></div>
        <p role="alert"></p>
      </details>`;
    }

    function row(f){
      const sources=f.options.map(o=>{
        const file=r.files.find(i=>i.id===o.file_id);
        const proof=o.page&&file&&(o.visual||/\.pdf$/i.test(file.name))?
          `<a href="${projectBase+base+path}/evidence/${o.id}" target="_blank" rel="noopener">${/\.pdf$/i.test(file.name)?'Открыть страницу':'Открыть изображение'} ${o.page}</a>`:'';
        return `<details ${o.model?'open':''}><summary>${o.model?'Источник '+esc(modelName(o))+' · ':''}${file?esc(file.name)+', ':''}${esc(o.place)}</summary><p>${esc(o.quote)}</p><div class="cluster">${proof}${file?`<a href="${link(file)}">Скачать источник</a>`:''}</div></details>`;
      }).join('');
      const options={'':'Нет данных',...Object.fromEntries(f.options.map(o=>[o.id,String(o.value).slice(0,90)+' ('+o.place+')'])),manual:'Ввести вручную',missing:'Пропустить с пояснением'};
      const fixed=f.key==='project'||r.output||busy;
      const model=f.options.find(o=>o.model);
      const single=f.options.length===1&&f.options[0].check;

      return `<details class="sf-item" data-id="${f.id}" ${r.issues.includes(f.id)&&!grouped.has(f.id)?'open':''}>
        <summary>${esc(f.label)}<span class="sub">${places(f)}${model?' · '+esc(modelName(model)):''}${r.issues.includes(f.id)?', требуется решение':''}</span><span class="sf-value">${esc(f.value||'Нет данных')}${f.value&&f.kind==='percent'?' %':f.value&&f.kind==='rub'?' ₽':''}</span></summary>
        <div class="sf-controls">
        ${f.previous!==undefined?note('Предыдущее значение. '+(f.previous||'Нет данных')):''}
        ${fixed?note(f.reason||f.value||'Поле оставлено пустым'):`<label>Вариант<select name="choice">${option(options,f.choice)}</select></label>
        <label data-manual ${f.choice!=='manual'?'hidden':''}>Значение, ${types[f.kind].toLowerCase()}${f.action==='repeat'?' (каждая строка отдельно)':''}<textarea name="value" maxlength="4000">${esc(f.value)}</textarea></label>
        <label>Основание выбора или исправления<input name="reason" maxlength="600" value="${esc(f.reason)}"></label>`}
        <div>${sources}</div>
        ${(model||single)&&!fixed&&f.choice&&f.options.some(o=>o.id===f.choice)&&!f.reason?'<button type="button" class="btn" data-confirm>Подтверждаю по источнику</button>':''}</div></details>`;
    }
    page.innerHTML=header(r.name,true)+`<form class="fd-form sf">
      ${note(office(r)+', версия формы '+r.edition+'. Заполнено '+fields.filter(f=>f.value).length+' из '+fields.length+'. Пустые поля останутся без значения.')}
      ${r.fmt==='xlsx'?note('Суммы вводите в рублях. При заполнении система учтёт масштаб годовой таблицы. Проверены только перечисленные поля. Остальные исходные значения и даты сохранены из бланка. Проверьте их перед расчётом.'):''}
      ${layoutNotes(r.layout_warnings)}
      ${r.warnings.map(note).join('')}
      ${progress?`<p role="status" data-progress>${esc(progress)}</p>`:''}
      ${visualResults()}
      ${r.year?note('Выбран год для показателей без даты в бланке · '+r.year):''}
      ${groups.length?`<section class="fd-group"><h2>Проверка по источникам</h2>
        <p>Сравните ответы с выдержками. Если ответ требует правки, отметьте «Проверить отдельно».</p>
        ${groups.map(reviewPanel).join('')}</section>`:''}
      ${retry?'<div><button type="button" class="btn" data-read>Найти ответы в пустых разделах</button></div>':''}
      <div class="cluster">${r.output?`<a class="btn primary" href="${link({id:r.output})}">Скачать ${office(r)}</a>`:`<a data-draft href="${projectBase+base+path}/draft?version=${r.version}">Скачать черновик</a>`}
      <a data-refresh href="${address}-refresh-${r.id}">Обновить материалы</a><a href="${address}-finance">Сверить показатели</a></div>
      <div class="cluster"><button type="button" class="btn" data-all>Все поля</button><button type="button" class="btn" data-check>Проверить (${r.issues.length})</button>
      <button type="button" class="btn" data-empty>Без данных (${fields.filter(f=>!f.value).length})</button></div>
      ${!r.output?`<div class="cluster"><button class="btn" type="submit" disabled>Сохранить правки</button><button class="btn primary" type="button" data-release ${r.issues.length?'disabled':''}>Сохранить в дата-рум</button></div>`:''}
      <p role="status">${r.issues.length?'Сверьте предложенные значения. Если есть расхождения, укажите основание выбора.':''}</p>
      <section>${fields.map(row).join('')}</section></form>`;
    const filter=keep=>fields.forEach(f=>{el('[data-id="'+f.id+'"]').hidden=!keep(f)});
    el('[data-all]').onclick=()=>filter(()=>true);
    el('[data-empty]').onclick=()=>filter(f=>!f.value);
    el('[data-check]').onclick=()=>filter(f=>r.issues.includes(f.id));
    if(r.output)return;
    const here=location.hash;
    if(busy){
      el('p[role=status]:not([data-progress])').textContent='';
      el('[data-release]').disabled=true;
      el('[data-refresh]').hidden=true;
      const poll=async()=>{
        if(location.hash!==here||!page.isConnected)return;
        try{
          const updated=await request(path);
          if(location.hash!==here)return;
          if(updated.version!==r.version||updated.ai?.status!=='reading')review(updated);
          else setTimeout(poll,2300);
        }catch(e){if(location.hash===here&&el('[data-progress]'))el('[data-progress]').textContent=e.message+' Обновите страницу.'}
      };
      setTimeout(poll,2300);return;
    }
    const send=el('[type=submit]'),release=el('[data-release]'),status=el('p[role=status]:not([data-progress])');
    const read=el('[data-read]');
    const panels=[...page.querySelectorAll('[data-group]')];
    const disableGroups=()=>panels.forEach(p=>{p.querySelector('[data-agree]').disabled=true;p.querySelectorAll('input').forEach(i=>i.disabled=true)});
    for(const panel of panels){
      const group=groups[Number(panel.dataset.group)];
      const confirm=panel.querySelector('[data-agree]');
      const chosen=()=>group.fields.filter(id=>!panel.querySelector('[data-defer="'+id+'"]').checked);
      const verified=panel.querySelector('[data-table]');
      panel.onchange=event=>{
        if(verified&&event.target!==verified)verified.checked=false;
        confirm.textContent='Подтвердить по источнику ('+chosen().length+')';
        confirm.disabled=!!changed.size||!chosen().length||!!(verified&&!verified.checked);
      };
      confirm.onclick=async()=>{
        if(changed.size||!chosen().length||confirm.disabled)return;
        const changes=Object.fromEntries(chosen().map(id=>[id,{choice:fields.find(f=>f.id===id).choice}]));
        const controls=[...page.querySelectorAll('form :is(input,textarea,select,button):enabled')];
        controls.forEach(c=>{c.disabled=true});
        try{
          const next=await request(path,'PUT',{version:r.version,reviewed_source:group.file_id,reviewed_table:!!verified?.checked,changes});
          if(location.hash===here&&page.isConnected)review(next);
        }catch(e){
          controls.forEach(c=>{c.disabled=false});
          panel.querySelector('[role=alert]').textContent=e.message;
        }
      };
    }
    if(read)read.onclick=async()=>{
      const unlocked=[...page.querySelectorAll('[data-group] :is(button,input):enabled')];
      disableGroups();
      read.disabled=release.disabled=true;
      status.textContent='Готовим материалы для Qwen4';
      try{
        const result=await request(path+'/read','POST',{version:r.version});
        if(location.hash===here)review(result);
      }catch(e){unlocked.forEach(c=>{c.disabled=false});status.textContent=e.message;read.disabled=false;release.disabled=!!r.issues.length}
    };
    for(const btn of page.querySelectorAll('[data-confirm]'))btn.onclick=()=>{
      const row=btn.closest('[data-id]'),reason=row.querySelector('[name=reason]');
      if(!reason.value.trim())reason.value='Аналитик сверил ответ с источником.';
      reason.dispatchEvent(new Event('input',{bubbles:true}));
      btn.hidden=true;
    };
    el('form').oninput=e=>{
      const row=e.target.closest('[data-id]');
      if(!row)return;
      row.querySelector('[data-manual]').hidden=row.querySelector('select').value!=='manual';
      const btn=row.querySelector('[data-confirm]');
      if(e.target.name==='choice'){
        if(btn)btn.hidden=true;
        const reason=row.querySelector('[name=reason]');
        if(reason.value.startsWith('Аналитик сверил '))reason.value='';
      }
      disableGroups();
      if(read)read.disabled=true;
      changed.add(row.dataset.id);
      send.disabled=false;release.disabled=true;
      el('[data-draft]').hidden=el('[data-refresh]').hidden=true;
      status.textContent='Есть несохранённые правки.';
    };
    submit(async()=>{
      const changes={};
      for(const id of changed){
        const field=el('[data-id="'+id+'"]'),get=k=>field.querySelector('[name="'+k+'"]').value;
        changes[id]={choice:get('choice'),reason:get('reason'),value:get('value')};
      }
      review(await request(path,'PUT',{version:r.version,changes}));
    },'Сохраняем правки');
    release.onclick=async()=>{
      release.disabled=true;status.textContent='Заполняем форму';
      try{review(await request(path+'/release','POST',{version:r.version}))}
      catch(e){status.textContent=e.message;release.disabled=false}
    };
  }
  if(target==='finance'||target.startsWith('finance-')){
    const {openReconciliation}=await import('./reconciliation.js');
    return openReconciliation({page,deal,request,link,header,esc,base,address,target,submit});
  }
  if(!target)return home();
  const action=target.split('-')[0],id=target.slice(action.length+1);
  if(action==='new')return upload(id?await request('/library/'+id):null);
  if(action==='run')return review(await request('/runs/'+id));
  if(action==='refresh'){
    const parent=await request('/runs/'+id);
    return choose(await request('/library/'+parent.template),parent);
  }
  const f=await request('/library/'+id);
  if(action==='check')return check(f);
  return choose(f);
}
