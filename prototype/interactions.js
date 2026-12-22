const dialog=$('#modal');
function modal(title,body,wide=false){
 if(!dialog.open){prevFocus=document.activeElement;dialog.showModal()}
 document.body.append($('#popup'));
 dialog.className=wide?'wide':'';
 dialog.innerHTML=`<div class="spread modalhead"><h2 id="modalName">${esc(title)}</h2>${icon('close','x','Закрыть')}</div><div class="modalbody">${body}</div>`;
 dialog.scrollTop=0; (dialog.querySelector('[autofocus]')||dialog.querySelector('button'))?.focus()
}
function menu(el,items){
 const m=$('#popup');const parent=el.closest('dialog')||document.body;parent.append(m);
 popupAnchor=el;m.hidden=false;
 m.innerHTML=items.map(([a,l,n,current])=>btn(a,(n?i(n,19):'')+'<span class="grow">'+esc(l)+'</span>'+(current?i('check',16):''),'menuitem'+(current?' selected':''))).join('');
 const r=el.getBoundingClientRect(),width=m.offsetWidth,h=m.offsetHeight;
 const x=Math.max(8,Math.min(innerWidth-width-8,r.left+((r.left>innerWidth*.58)?r.width-width:0)));
 const y=r.bottom+h+12<innerHeight?r.bottom+6:Math.max(8,r.top-h-6);
 m.style.left=x+'px';m.style.top=y+'px';m.querySelector('button')?.focus({preventScroll:true})
}
dialog.addEventListener('close',()=>{if(!dialog.open){hidePopup();document.body.append($('#popup'));if(prevFocus?.isConnected)prevFocus.focus({preventScroll:true});dialog.innerHTML=''}});
dialog.addEventListener('click',e=>{if(e.target===dialog){const r=dialog.getBoundingClientRect();if(e.clientX<r.left||e.clientX>r.right||e.clientY<r.top||e.clientY>r.bottom)dialog.close()}});
function results(term=''){
 const query=term.toLowerCase().trim(), rows=[
  ...projects.map((p,j)=>['deal/'+j,p.name,'folder-simple',p.product]),
  ...catalog.map(([t,l,n,,s])=>['!tool:'+t,l,n,s]),
  ...tasks.map(t=>['task/'+t.id,t.title,'clock-counter-clockwise',projects[t.p].name]),
  ...globalDocs.map((d,k)=>['!source:g-'+k,d[0],'book-open',d[2]]),
  ...projects.flatMap((p,j)=>getRoom(j).items.filter(lastDoc).map(d=>['!roomSearch:'+j+'-'+d.key,d.name,'file-text',p.name+' / '+roomCode(getRoom(j),d.stage)+' / '+lastDoc(d).file]))
 ].filter(r=>(r[1]+' '+r[3]).toLowerCase().includes(query));
 return rows.slice(0,30).map(([v,l,n,s])=>{const inner=i(n)+`<span class="grow">${esc(l)}<span class="sub">${esc(s)}</span></span>`;return v.startsWith('!')?btn(v.slice(1),inner,'docrow'):link(v,inner,'docrow')}).join('')||empty('Совпадений нет','Очистить поиск','search')
}
function search(){modal('Поиск',`<input type="search" name="search" id="searchBox" aria-label="Поиск" placeholder="Сделки, инструменты, документы и задачи" autocomplete="off" autofocus><div id="results">${results()}</div>`,true)}
function showSource(key){
 const [j,k]=key.split('-'),d=(j==='g'?globalDocs:docs(j))[k];
 modal(d[0],`<p class="muted">${j==='g'?'Общие документы':projects[j].name} / ${d[1]}</p><div class="extract"><h3>${d[2]}</h3><p>${d[3]}</p></div><p class="muted">Учебный фрагмент документа</p><div class="modalfoot">${btn('close','Закрыть','btn primary')}</div>`)
}
function attach(handler){
 fileHandler=handler;const u=$('#upload');u.value='';u.accept='.pdf,.pptx,.docx,.xlsx,.txt,.csv';u.click()
}
function fileNames(files){
 const list=Array.from(files).filter(f=>/\.(pdf|pptx|docx|xlsx|txt|csv)$/i.test(f.name));
 if(list.length!==files.length)notify('Выберите PDF, PPTX, DOCX, XLSX, TXT или CSV.');
 return list.map(f=>f.name)
}
function filesAdded(names){draft.files=[...new Set([...draft.files,...names])];refreshComposer();if(names.length)notify('В примере видно только имя файла. Данные не отправляются.')}
$('#upload').onchange=e=>{const names=fileNames(e.target.files);if(names.length)fileHandler?.(names)};
function infer(){
 const q=draft.text;
 if(draft.tool)return draft.tool;
 return [[/патент/i,'patent'],[/отч[её]т/i,'report'],[/мемо|записк|комитет/i,'memo'],[/сигнал|тренд|применени/i,'radar'],[/рын|рыно|конкур|клиент|спрос|покупат/i,'market'],[/протокол/i,'minutes'],[/бюллет|портфел/i,'bulletin'],[/слайд|презентаци[юя]/i,'slides']].find(v=>v[0].test(q))?.[1]||'pitch'
}
let setup={};
function setupTask(t,p,fromPrompt=false){
 if(t==='patent'){go('patent/'+(p??0));return}
 if(t==='report'){
  reportPrompt=fromPrompt?{text:draft.text,model:draft.model}:null;
  go('report'+(p==null?'':'/'+p));return
 }
 const tool=tBy(t);
 setup={t,p:p??0,question:fromPrompt?draft.text:'',files:fromPrompt?[...draft.files]:[],model:fromPrompt?draft.model:prefs.perTool[t]??prefs.model};
 modal(tool[1],`<p class="muted">${tool[5]}</p>
 <div class="choices">${projects.map((p,k)=>btn('pick:'+k,folder(k)+'<span class="grow">'+p.name+'<small class="sub">'+p.product+'</small></span>'+i('check',18),'choice'+(k===setup.p?' chosen':''),'','aria-pressed="'+(k===setup.p)+'"')).join('')}</div>
 ${t==='pitch'||setup.files.length?`<div class="droparea" id="taskdrop">${btn('taskfile',i('paperclip')+'Прикрепить файл','soft')}<div id="filename" class="muted">${esc(setup.files.join(', ')||'Или перетащите PDF, PPTX, DOCX сюда')}</div></div>`:''}
 <p class="small demo">Учебный режим. Покажем готовый пример по выбранной сделке. Модель не читает ваши файлы и запросы.</p>
 <div class="modalfoot spread">${btn('taskmodel',i('cpu',17)+models[setup.model]+i('caret-down',13),'soft')+btn('run','Показать пример','btn primary')}</div>`)
}
function send(){
 const q=draft.text.trim();
 if(!q&&!draft.files.length&&!draft.tool){modal('Выберите задачу',`<div class="choices">${catalog.slice(0,5).map(([t,l,n])=>btn('tool:'+t,i(n)+l,'docrow')).join('')}</div>`);return}
 const p=draft.p??projects.findIndex(v=>q.toLowerCase().includes(v.name.toLowerCase()));
 setupTask(infer(),p<0?null:p,true)
}
function pinsModal(){
 modal('Закреплённые сделки',`<p class="muted">Выберите проекты для быстрого доступа в меню.</p><div class="choices">${projects.map((p,k)=>btn('pin:'+k,folder(k)+'<span class="grow">'+p.name+'</span>'+i('check',18),'choice'+(pins.includes(k)?' chosen':''),'','aria-pressed="'+pins.includes(k)+'"')).join('')}</div><div class="modalfoot">${btn('close','Готово','btn primary')}</div>`)
}
function formatModal(t){
 const previous=prefs.formats[t]||{};
 modal('Образец / '+tBy(t)[1],`<label>Название образца<input name="format" id="format" autocomplete="off" maxlength="60" value="${esc(previous.name||'Образец фонда')}"></label>${btn('example',i('upload-simple',17)+'Выбрать файл образца','soft')}
 <p class="small">Макет запоминает только название файла. Выберите порядок разделов вручную.</p>
 <label>Структура<select name="order" id="order">${[['normal','Стандартная'],['risk','Сначала риски и вопросы'],['market','Сначала рынок и покупатели'],['short','Краткая версия из трёх разделов']].map(([key,l])=>`<option value="${key}" ${key===previous.order?'selected':''}>${l}</option>`).join('')}</select></label>
 <div class="modalfoot">${btn('close','Отмена')+btn('saveformat:'+t,'Сохранить','btn primary')}</div>`)
}
const modelItems=(action,m)=>models.map((s,k)=>[action+k,s,k===2?'cloud':'cpu',k===m]);
function savePrefs(){save('prefs',prefs)}
function extraAction(a,b,el){
 const j=Number(b),t=selectedTask();
 switch(a){
 case 'close':dialog.close();break;
 case 'home':go('home');break;
 case 'reset':go(route==='deal'?'deal/'+id:route);break;
 case 'fund':modal('Фонд «Горизонт»',`<p>Демонстрационное пространство инвестиционной команды. ${demoText}</p><div class="choices">${link('deals',i('briefcase')+'Воронка сделок','docrow')+link('library',i('books')+'База знаний','docrow')+link('settings',i('gear-six')+'Настройки инструментов','docrow')}</div>`);break;
 case 'profile':modal('Анна Волкова',`<p>Аналитик фонда «Горизонт»</p><p class="small demo">Макет сохраняет примеры задач, их правки и настройки в браузере. Для проверки используйте только учебные данные.</p><div class="choices">${link('settings',i('gear-six')+'Настройки','docrow')+btn('resetdemo',i('arrows-clockwise')+'Восстановить исходные примеры','docrow')}</div>`);break;
 case 'resetdemo':modal('Восстановить примеры?',`<p>Из этого браузера исчезнут добавленные задачи, правки и настройки макета.</p><div class="modalfoot">${btn('close','Отмена')+btn('resetyes','Восстановить','btn primary')}</div>`);break;
 case 'resetyes':for(const k of ['prefs','tasks','mode','pins','fold','saved','rooms']){try{localStorage.removeItem('mma.demo.1.'+k)}catch{}}location.hash='home';location.reload();break;
 case 'alerts':prefs.read=true;savePrefs();bar();modal('Уведомления',`<div>${tasks.filter(v=>v.wait).map(v=>link('task/'+v.id,i('clock')+'<span>'+esc(v.title)+'<small class="sub">Ожидает проверки</small></span>','docrow')).join('')||'<p>Все задачи проверены.</p>'}${link('radar',i('broadcast')+'Обновилась подборка сигналов','docrow')}</div>`);break;
 case 'search':search();break;
 case 'pins':pinsModal();break;
 case 'pin':pins=pins.includes(j)?pins.filter(k=>j!==k):[...pins,j];save('pins',pins);sidebar();if(dialog.open)pinsModal();else render();break;
 case 'bookmark':saved=saved.includes(j)?saved.filter(k=>j!==k):[...saved,j];save('saved',saved);render();break;
 case 'radarContext':menu(el,[['radarPick:all','Все направления','broadcast',!projects[id]],...projects.map((p,k)=>['radarPick:'+k,p.name,'folder-simple',String(k)===id])]);break;
 case 'radarPick':go('radar/'+b);break;
 case 'ask':draft={p:j,files:[],tool:'',text:'',model:prefs.model};start();break;
 case 'context':menu(el,[['contextSet:all','База знаний фонда','books',draft.p===null],...projects.map((p,k)=>['contextSet:'+k,p.name,'folder-simple',k===draft.p])]);break;
 case 'contextSet':draft.p=b==='all'?null:j;refreshComposer(true);break;
 case 'model':menu(el,modelItems('modelSet:',draft.model));break;
 case 'modelSet':draft.model=j;refreshComposer(true);break;
 case 'prefmodel':menu(el,modelItems('prefset:'+b+'-',prefs.perTool[b]??prefs.model));break;
 case 'prefset':{const [key,x]=b.split('-');if(key==='all'){prefs.model=Number(x);draft.model=prefs.model}else prefs.perTool[key]=Number(x);savePrefs();const y=scrollY;render();scrollTo(0,y);break}
 case 'format':formatModal(b);break;
 case 'example':attach(names=>$('#format').value=names[0].slice(0,60));break;
 case 'createReport':createReport();break;
 case 'saveformat':prefs.formats[b]={name:$('#format').value.trim()||'Образец фонда',order:$('#order').value};savePrefs();if(route==='report'&&b==='report'){dialog.close();updateReportTemplate()}else render();notify('Образец сохранён для новых задач');break;
 case 'attach':attach(filesAdded);break;
 case 'removeFile':draft.files.splice(j,1);refreshComposer();break;
 case 'clearTool':draft.tool='';refreshComposer();break;
 case 'tool':if(b==='radar'){dialog.close();go('radar')}else setupTask(b,draft.p);break;
 case 'pick':setup.p=j;dialog.querySelectorAll('.choice').forEach((choice,k)=>{choice.classList.toggle('chosen',k===j);choice.setAttribute('aria-pressed',String(k===j))});break;
 case 'taskfile':attach(setTaskFile);break;
 case 'taskmodel':menu(el,modelItems('taskset:',setup.model));break;
 case 'taskset':setup.model=j;dialog.querySelector('[data-action="taskmodel"]').innerHTML=i(j===2?'cloud':'cpu',17)+models[j]+i('caret-down',13);break;
 case 'send':send();break;
 case 'run':run(setup.t,setup.p,setup.question,setup.model,setup.files);break;
 case 'direct':{const [kind,k]=b.split('-');setupTask(kind,Number(k));break}
 case 'options':menu(el,[['open:'+b,'Открыть отчёт','file-text'],['download:'+b,'Скачать HTML','download-simple'],['again:'+b,'Повторить задачу','arrows-clockwise']]);break;
 case 'again':setupTask(taskBy(b).t,taskBy(b).p);break;
 case 'open':go('task/'+b);break;
 case 'source':showSource(b);break;
 case 'roomSearch':{const [deal,doc]=b.split('-').map(Number);go(roomLink(deal,getRoom(deal).items[doc].stage));setTimeout(()=>{if(route==='room'&&roomNumber()===deal)roomDocument(deal,doc)},50);break}
 case 'roomSource':showRoomSource(t,j);break;
 case 'download':download(taskBy(b));break;
 case 'chat':go('task/'+id+'/chat');break;
 case 'suggest':follow(el.textContent);break;
 case 'reply':$('#follow').requestSubmit();break;
 case 'edit':modal('Вывод аналитика',`<label>Текст для отчёта<textarea name="conclusion" rows="6" autofocus id="edited" maxlength="2500">${esc(conclusion(t))}</textarea></label><div class="modalfoot">${btn('close','Отмена')+btn('saveEdit','Сохранить','btn primary')}</div>`);break;
 case 'saveEdit':if(!$('#edited').value.trim()){$('#edited').focus();$('#edited').setCustomValidity('Добавьте вывод');$('#edited').reportValidity();break}
 t.edit=$('#edited').value.trim();t.wait=true;save('tasks',tasks);go('task/'+t.id);notify('Правки сохранены. Вывод ожидает проверки.');break;
 case 'approve':t.wait=false;save('tasks',tasks);render();notify('Отчёт согласован');break;
 }
}
function setTaskFile(names){setup.files=names;if($('#filename'))$('#filename').textContent=names.join(', ')}
document.addEventListener('submit',e=>{e.preventDefault();if(e.target.id==='follow')follow(e.target.elements.question.value)});
document.addEventListener('input',e=>{const input=e.target;if(input.id==='question'){draft.text=input.value;sizePrompt()}if(input.id==='searchBox')$('#results').innerHTML=results(input.value);if(input.id==='edited')input.setCustomValidity('')});
document.addEventListener('keydown',e=>{
 if(e.key==='Escape'){
  if(!$('#popup').hidden){e.preventDefault();hidePopup();popupAnchor?.focus()}
  else if(!dialog.open)closeDrawer()
 }
 if((e.ctrlKey||e.metaKey)&&e.key.toLowerCase()==='k'){e.preventDefault();hidePopup();search()}
 if(e.key==='Enter'&&!e.isComposing&&!e.shiftKey){
  if(e.target.id==='question'){e.preventDefault();send()}
  if(e.target.id==='searchBox'){e.preventDefault();$('#results .docrow')?.click()}
 }
});
document.addEventListener('dragover',e=>{e.preventDefault();e.target.closest('.compose,.droparea')?.classList.add('drop')});
document.addEventListener('dragleave',e=>e.target.closest('.compose,.droparea')?.classList.remove('drop'));
document.addEventListener('drop',e=>{
 e.preventDefault();const node=e.target.closest('.compose,.droparea');if(!node)return;
 node.classList.remove('drop');const names=fileNames(e.dataTransfer.files);if(names.length)(node.id==='compose'?filesAdded:setTaskFile)(names)
});
document.addEventListener('click',e=>{const a=e.target.closest('a[href^="#"]');if(a){if(dialog.open)dialog.close();closeDrawer();if(a.hash===location.hash)render()}});
window.addEventListener('scroll',hidePopup,{passive:true});
