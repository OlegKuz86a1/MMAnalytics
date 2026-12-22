/** Public searches never inherit a project, document, or text typed into the archive. */
const esc=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const stages={queue:'Запрос в очереди',search:'Идёт поиск источников',publications:'Источники получены. Идёт проверка публикаций',analysis:'Идёт сопоставление материалов'};
export function publicPanel(tool,options){
  const registry=tool==='patents'&&options?.rospatent;
  if(!options?.enabled&&!registry)return '<p class="muted">Внешний поиск отключён или временно недоступен. Архив работает без внешних запросов.</p>';
  const notes=[];
  if(['radar','technology'].includes(tool)&&!options.science)notes.push('OpenAlex не подключён.');
  if(!registry&&['radar','patents'].includes(tool)&&!options.ops)notes.push('Поиск по Google Patents доступен через поисковые системы. Прямой доступ к EPO OPS отключён.');
  return `<section class="sa-public printbar">
    <h2>Поиск в открытых источниках</h2>
    <p>Укажите общедоступное название продукта или метода. Исключите имена, контакты и закрытые сведения.</p>
    <form>
      <label>На русском<input name="ru" required minlength="2" maxlength="80" autocomplete="off" placeholder="Например, мембранные насосы"></label>
      <label>На английском<input name="en" required minlength="2" maxlength="80" autocomplete="off" lang="en" placeholder="Diaphragm pumps"></label>
      ${registry?`<label>Источники<select name="patent_only"><option value="true">Роспатент и Google Patents</option>${options.enabled?'<option value="false">Добавить поиск в интернете</option>':''}</select></label>`:''}
      <button class="btn primary" type="submit">Проверить запросы</button>
    </form>
    ${notes.length?`<small>${notes.join(' ')}</small>`:''}
    <div data-preview hidden></div>
    <p role="status" aria-live="polite"></p>
    <button class="btn" type="button" data-stop hidden>Остановить поиск</button>
  </section>`;
}
export function previewHTML(data){
  return `<p><b>Проверьте формулировки перед отправкой.</b> Сервисы поиска получат до ${data.queries.length} запросов.
    ${data.publications?`Google Patents может получить номера публикаций, до ${data.publications} документов.`:''}
    Поиск расходует квоту. Результаты сохранятся в архиве фонда.</p>
    <ol>${data.queries.map(q=>`<li><b>${esc(q.provider)}</b> ${esc(q.text)}${q.optional?' (при нехватке источников)':''}</li>`).join('')}</ol>
    <label class="sa-consent"><input type="checkbox">Запросы содержат только открытые сведения. Разрешаю отправку указанным сервисам.</label>
    <button type="button" class="btn primary" disabled>Начать поиск</button>`;
}

export function connectPublicPanel(main,tool,options,api){
  const section=main.querySelector('.sa-public');
  if(!section)return;
  const form=section.querySelector('form'), status=section.querySelector('[role=status]');
  const preview=section.querySelector('[data-preview]'), stop=section.querySelector('[data-stop]');
  let running;
  const busy=value=>{for(const element of form.elements)element.disabled=value};
  const reset=()=>{
    preview.replaceChildren();preview.hidden=true;status.textContent='';
  };
  const error=e=>{status.textContent=e.name==='TimeoutError'?'Сервер не ответил вовремя. Проверьте архив перед повторным запуском.':e.message||'Запрос не выполнен.'};
  const post=(route,body,id)=>api('/independent/'+route,{
    method:'POST',headers:{'Content-Type':'application/json',...(id?{'Idempotency-Key':id}:{})},
    body:JSON.stringify(body)
  });
  async function poll(id){
    running=id;
    busy(true);
    stop.hidden=false;
    try{
      while(main.isConnected){
        const info=await api('/'+id);
        if(!main.isConnected)return;
        if(info.report){
          location.hash='tools/'+tool+'/v-'+id;
          return;
        }
        if(info.state!=='running'){
          status.textContent=info.state==='cancelled'?'Поиск остановлен.':info.message||'Источники не ответили. Сохранённые материалы доступны в архиве.';
          return;
        }
        status.textContent=stages[info.stage]||'Поиск продолжается';
        await new Promise(resolve=>setTimeout(resolve,1500));
      }
    }catch(e){error(e)}
    finally{running=null;busy(false);stop.hidden=true}
  }
  stop.onclick=async()=>{
    if(!running)return;
    stop.disabled=true;
    try{await api('/'+running+'/cancel',{method:'POST'})}catch(e){error(e)}
    finally{stop.disabled=false}
  };
  form.oninput=reset;
  form.onsubmit=async ev=>{
    ev.preventDefault();
    const body={tool,...Object.fromEntries(new FormData(form))};
    if(tool==='patents'&&options.rospatent)body.patent_only=body.patent_only==='true';
    reset();
    busy(true);
    status.textContent='Готовим запросы внутри MMA…';
    try{
      const data=await post('preview',body);
      preview.innerHTML=previewHTML(data);
      preview.hidden=false;
      status.textContent='';
      const box=preview.querySelector('input'), start=preview.querySelector('button');
      const id=crypto.randomUUID();
      box.onchange=()=>{start.disabled=!box.checked};
      start.onclick=async()=>{
        if(!box.checked||start.disabled)return;
        busy(true);
        box.disabled=start.disabled=true;
        status.textContent='Отправляем запросы…';
        try{
          const reply=await post('start',{...body,preview:data.preview,consent:true},id);
          reset();
          await poll(reply.run_id);
        }catch(e){
          error(e);busy(false);box.disabled=start.disabled=false;
        }
      };
    }catch(e){error(e)}
    finally{busy(false)}
  };
  if(options.running?.[tool])void poll(options.running[tool]);
}
