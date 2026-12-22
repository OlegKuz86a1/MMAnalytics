import {projectRequest} from '../api/documents.js';

function button(text,handler){
  const b=document.createElement('button');
  b.type='button';
  b.className='btn';
  b.textContent=text;
  b.onclick=handler;
  return b;
}

export function attachControl(element,versionId,title){
  if(!element||!versionId)return;
  const choose=button('К проекту',async()=>{
    choose.disabled=true;
    const modal=document.createElement('dialog');
    modal.className='project-link-dialog';
    modal.innerHTML='<h2>Прикрепить исследование</h2><p></p><label>Проект<select></select></label><small>Материал появится в источниках отчёта. Он не изменит проверенные выводы отчёта.</small><div role="status"></div><footer class="cluster"></footer>';
    modal.querySelector('p').textContent=title;
    modal.onclose=()=>{modal.remove();choose.disabled=false};
    const select=modal.querySelector('select');
    const status=modal.querySelector('[role=status]');
    status.textContent='Загружаю проекты…';
    const submit=button('Прикрепить',async()=>{
      submit.disabled=true;
      try{
        const id=select.value;
        await projectRequest(id,'/research/'+encodeURIComponent(versionId),'PUT');
        const go=document.createElement('a');
        go.href='#project/'+id+'/research';
        go.textContent='Открыть в проекте →';
        element.replaceChildren(choose,go);
        modal.close();
      }catch(e){status.textContent=e.message;submit.disabled=false}
    });
    submit.disabled=true;
    modal.querySelector('footer').append(submit,button('Отмена',()=>modal.close()));
    document.body.append(modal);
    modal.showModal();
    try{
      const items=await projectRequest();
      for(const row of items.filter(r=>r.status==='done')){
        const name=row.company?row.company+' · '+row.filename:row.filename;
        select.add(new Option(name+' · '+row.id.slice(0,6),row.id));
      }
      submit.disabled=!select.value;
      status.textContent=submit.disabled?'Нет обработанных проектов. Создайте проект и дождитесь чтения документа.':'';
    }catch(e){status.textContent=e.message}
  });
  element.replaceChildren(choose);
}

export async function connectProjectLinks(element,id){
  if(!element)return;
  try{
    const rows=await projectRequest(id,'/research');
    if(!rows.length){element.replaceChildren();return;}
    element.innerHTML='<section><h3>Материалы аналитика</h3><p class="muted">Сохранённые исследования для сравнения. Проверяйте, совпадают ли продукт и границы рынка.</p></section>';
    for(const row of rows){
      const line=document.createElement('div');
      line.className='project-material';
      const link=document.createElement('a');
      link.href='#tools/market/'+row.version;
      link.textContent=row.title+' · '+row.version.slice(0,6)+' ↗';
      const remove=button('Открепить',async()=>{
        remove.disabled=true;
        try{
          await projectRequest(id,'/research/'+encodeURIComponent(row.version),'DELETE');
          await connectProjectLinks(element,id);
        }catch(e){remove.disabled=false;line.append(e.message)}
      });
      line.append(link,remove);
      element.firstElementChild.append(line);
    }
  }catch(e){element.textContent=e.message}
}
