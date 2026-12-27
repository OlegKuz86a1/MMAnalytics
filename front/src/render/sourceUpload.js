import {fileTypes,projectRequest} from '../api/documents.js';

export function sourcePicker(stage){
  return '<div class="cluster" data-source-upload>'+
    '<button type="button" class="btn" data-pick>Добавить документы</button>'+
    '<span class="muted">или перетащите их сюда</span>'+
    '<input type="file" hidden multiple accept="'+fileTypes+'"></div>'+
    '<span class="sub">Файлы сохранятся в дата-руме на этапе «'+stage+'». PDF, Word, PowerPoint или Excel. До 25 МБ каждый.</span>'+
    '<p role="status" data-upload-status></p>';
}

export function selectionError(files,selected=[]){
  if(files.length+selected.length>6)return 'Можно выбрать до шести документов. Снимите лишние отметки.';
  if(files.some(f=>!/\.(pdf|docx|pptx|xlsx)$/i.test(f.name)))return 'Выберите файлы PDF, DOCX, PPTX или XLSX.';
  if(files.some(f=>f.size>25*1024**2))return 'Один файл может занимать до 25 МБ.';
  if([...files,...selected].reduce((sum,f)=>sum+(Number(f.size)||0),0)>60*1024**2)return 'Уменьшите общий размер выбранных файлов до 60 МБ.';
  return '';
}

export function attachSources(scope,deal,selected,onAdded){
  const area=scope.querySelector('[data-source-upload]'),pick=area.querySelector('[data-pick]');
  const input=area.querySelector('input'),status=scope.querySelector('[data-upload-status]');
  let busy=false;
  async function add(files){
    if(!files.length||busy||scope.inert)return;
    const message=selectionError(files,selected());
    if(message){status.textContent=message;return}
    const controls=[...scope.querySelectorAll('button,input,select')].filter(el=>!el.disabled);
    controls.forEach(el=>el.disabled=true);
    busy=true;
    const errors=[];
    let added=0;
    try{
      for(const file of files){
        const body=new FormData();
        body.append('file',file,file.name);
        status.textContent='Загружаем '+file.name;
        try{
          const path='/deals/'+deal.id+'/files/'+deal.stage+'?revision='+deal.revision;
          const updated=await projectRequest('',path,'POST',body);
          const fresh=updated.files.find(f=>!deal.files.some(old=>old.id===f.id));
          Object.assign(deal,updated);
          if(!fresh)throw new Error('Обновите список документов сделки.');
          onAdded(fresh);
          added++;
        }catch(error){errors.push(file.name+'. '+error.message)}
      }
      status.textContent=[added?'Добавлено документов '+added+'.':'',...errors].filter(Boolean).join(' ');
    }finally{
      controls.forEach(el=>el.disabled=false);
      busy=false;
    }
  }
  pick.onclick=()=>input.click();
  input.onchange=()=>{const files=Array.from(input.files);input.value='';add(files)};
  for(const event of ['dragenter','dragover'])scope.addEventListener(event,e=>{
    if(!e.dataTransfer.types.includes('Files'))return;
    e.preventDefault();e.stopPropagation();e.dataTransfer.dropEffect='copy';
  });
  scope.addEventListener('drop',e=>{
    e.preventDefault();e.stopPropagation();
    add(Array.from(e.dataTransfer.files));
  });
  return ()=>busy;
}
