import {fileTypes, projectBase, projectRequest} from '../api/documents.js';

const MB = 1024 * 1024;
const esc = value => String(value ?? '').replace(/[&<>"']/g, c =>
  ({'&':'&amp;', '<':'&lt;', '>':'&gt;', '"':'&quot;', "'":'&#39;'}[c]));
const size = n => n >= MB ? (n / MB).toFixed(1).replace('.', ',')+' МБ' : Math.max(1,Math.ceil(n/1024))+' КБ';
const kind = file => file.name.split('.').pop().toUpperCase();
const title = file => esc(file.name);

// Keep the user's choice across consecutive file pickers and progress updates.
export function draft() { return {files:[], primary:null}; }

export function addFiles(queue, selection, saved=[]) {
  const issues=[];
  for(const file of selection) {
    const all=[...saved,...queue.files];
    if(all.length>=6){issues.push('Можно добавить до 6 файлов в один чат.');break;}
    if(!/\.(pdf|docx|xlsx|pptx)$/i.test(file.name)) issues.push(file.name+' — выберите PDF, DOCX, XLSX или PPTX.');
    else if(!file.size || file.size>25*MB) issues.push(file.name+' — нужен непустой файл до 25 МБ.');
    else if(all.some(f=>f.name.toLowerCase()===file.name.toLowerCase())) issues.push(file.name+' уже в списке.');
    else if(all.reduce((sum,f)=>sum+f.size,file.size)>60*MB) issues.push(file.name+' — общий размер превысит 60 МБ.');
    else queue.files.push(file);
  }
  queue.primary ??= queue.files[0] ?? null;
  return issues.join(' ');
}

export function removeFile(queue, file) {
  queue.files=queue.files.filter(f=>f!==file);
  if(queue.primary===file)queue.primary=queue.files[0]??null;
}

export function ordered(queue) {
  return queue.primary?[queue.primary,...queue.files.filter(f=>f!==queue.primary)]:[];
}

export function pickerHTML(id, label='Добавить документы') {
  return `<div class="file-picker" data-picker>
    <input id="${id}" type="file" accept="${fileTypes}" multiple hidden>
    <button class="btn" type="button" data-pick>＋ ${label}</button>
    <span class="muted drop-hint">или перетащите файлы сюда</span>
    <div data-queue></div>
    <div class="file-error" role="alert"></div>
  </div>`;
}

function card(file, actions, info) {
  return `<div class="file-card">
    <span class="file-format" aria-hidden="true">${esc(kind(file))}</span>
    <div class="file-detail"><button type="button" class="file-name" data-preview title="Просмотреть">${title(file)}</button>
    <small>${file.size?size(file.size)+' · ':''}${info}</small></div>
    <div class="file-actions">${actions}</div>
  </div>`;
}

export function pendingHTML(queue,saved=[],main=true) {
  if(!queue.files.length)return '';
  const count=queue.files.length+saved.length;
  const total=[...saved,...queue.files].reduce((n,f)=>n+f.size,0);
  return `<div class="file-count">Выбрано файлов для загрузки ${queue.files.length}. Всего в проекте ${count} из 6. Общий размер ${size(total)} из 60 МБ.</div>
    <div class="file-grid">${queue.files.map(f=>card(f,
      (main && queue.files.length>1?`<label class="file-primary"><input type="radio" name="main-document" aria-label="Основной документ — ${title(f)}" ${f===queue.primary?'checked':''}> Основной</label>`:'')+
      `<button type="button" class="file-remove" aria-label="Убрать ${title(f)}" title="Убрать из списка">×</button>`,
      main && queue.primary===f?'Основной документ':'Вложение')).join('')}</div>
    <small>Нажмите на имя для просмотра. Для просмотра файлов Office сервер MMA временно читает файл без сохранения.</small>`;
}

export function fileURL(id, index, file) {
  return projectBase+'/'+encodeURIComponent(id)+'/files/'+(index+1)+(file.sha?'?sha='+encodeURIComponent(file.sha):'');
}

export function savedHTML(id,files) {
  return `<div class="file-grid">${files.map((file,i)=>card(file,
    `<a href="${esc(fileURL(id,i,file))}" download aria-label="Скачать ${title(file)}">Скачать</a>`+
    (i?`<button type="button" class="file-remove" title="Удалить вложение" aria-label="Удалить ${title(file)}">×</button>`:''),
    (i?'Вложение':'Основной документ')+' · '+file.parts+' фр.'+
    (file.empty?.length?' · Нет текста в блоках '+esc(file.empty.join(', ')):'')+
    (file.ocr?.length?' · Распознано со скана '+esc(file.ocr.join(', ')):'')
  )).join('')}</div>`;
}

export async function previewFile(file,id='',index=0) {
  const dialog=document.createElement('dialog');
  dialog.className='file-viewer';
  dialog.setAttribute('aria-label','Просмотр документа');
  dialog.innerHTML=`<header><strong>${title(file)}</strong><button class="btn" type="button">Закрыть</button></header><div class="file-content">Открываю документ…</div>`;
  const content=dialog.querySelector('.file-content');
  const controller=new AbortController();
  let blobUrl;
  dialog.querySelector('button').onclick=()=>dialog.close();
  dialog.addEventListener('close',()=>{
    controller.abort();
    if(blobUrl)URL.revokeObjectURL(blobUrl);
    dialog.remove();
  },{once:true});
  document.body.append(dialog);
  dialog.showModal();
  try{
    if(kind(file)==='PDF'){
      let pdf=file;
      if(id){
        const res=await fetch(fileURL(id,index,file),{signal:controller.signal});
        if(!res.ok)throw Error('Файл недоступен. Откройте чат заново.');
        pdf=await res.blob();
      }
      if(await pdf.slice(0,5).text()!=='%PDF-')throw Error('Не удалось прочитать PDF.');
      if(!dialog.open)return;
      blobUrl=URL.createObjectURL(pdf.slice(0,pdf.size,'application/pdf'));
      const viewer=document.createElement('iframe');
      viewer.title=file.name;
      viewer.src=blobUrl;
      const link=document.createElement('a');
      link.textContent='Скачать PDF';
      link.href=blobUrl;
      link.download=file.name;
      content.replaceChildren(link,viewer);
    }else{
      const data=new FormData();
      if(!id)data.append('files',file);
      const result=id?await projectRequest(id,'/files/'+(index+1)+'/preview?sha='+encodeURIComponent(file.sha)):
        await projectRequest('','/preview','POST',data);
      if(!dialog.open)return;
      content.textContent='Текст документа без исходного оформления';
      for(const page of result.pages){
        const text=document.createElement('pre');
        text.textContent=(page.text.startsWith(page.label)?'':page.label+'\n')+page.text;
        content.append(text);
      }
    }
  }catch(err){content.textContent=err.message;}
}

export function wirePicker(container,queue,{saved=[], main=true, drop=container, onChange=()=>{}, disabled=false}={}) {
  const input=container.querySelector('input[type=file]');
  const list=container.querySelector('[data-queue]');
  const error=container.querySelector('.file-error');
  const pick=container.querySelector('[data-pick]');
  const draw=()=>{
    list.innerHTML=pendingHTML(queue,saved,main);
    pick.disabled=disabled || queue.files.length+saved.length>=6;
    input.disabled=pick.disabled;
    list.querySelectorAll('.file-card').forEach((el,i)=>{
      const file=queue.files[i];
      el.querySelector('[data-preview]').onclick=()=>previewFile(file);
      const remove=el.querySelector('.file-remove');
      remove.disabled=disabled;
      remove.onclick=()=>{removeFile(queue,file);error.textContent='';draw();};
      const radio=el.querySelector('input');
      if(radio){
        radio.disabled=disabled;
        radio.onchange=()=>{queue.primary=file;draw();list.querySelectorAll('input')[i].focus();};
      }
    });
    onChange(queue);
  };
  const append=files=>{
    if(disabled)return;
    error.textContent=addFiles(queue,files,saved);
    draw();
  };
  pick.onclick=()=>input.click();
  input.onchange=()=>{append(input.files);input.value='';};
  drop.ondragover=e=>{e.preventDefault();drop.classList.add('file-drag');};
  drop.ondragleave=()=>drop.classList.remove('file-drag');
  drop.ondrop=e=>{e.preventDefault();drop.classList.remove('file-drag');append(e.dataTransfer.files);};
  draw();
  return append;
}
