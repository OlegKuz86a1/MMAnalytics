// All room contents are fictional. Only names, notes and state stay in this browser.
const roomStages=[
 ['screen','Первичный скрининг','Заявка и знакомство с проектом'],
 ['ic1','ИК1','Первый инвесткомитет'],
 ['review','Комплексная проверка','Проверка технологии, финансов и прав'],
 ['ic2','ИК2','Второй инвесткомитет'],
 ['close','Закрытие сделки','Условия и подписание документов'],
 ['monitor','Мониторинг','Отчётность портфельной компании'],
 ['exit','Выход из инвестиции','Оценка и продажа доли']
];
const roomData=read('rooms',{});
const roomRole=()=>roomData.viewer?'Наблюдатель':'Аналитик';
const roomToday=()=>new Date().toLocaleDateString('ru-RU');
const roomNumber=()=>[0,1,2].includes(Number(id))?Number(id):0;
const roomLink=(j,stage)=>'room/'+j+'/'+stage;
const lastDoc=d=>d.versions.at(-1);
function seedRoom(j){
 const p=projects[j], originals=docs(j);
 const all=[
  ['screen',0,'ppt'],['screen',1,'doc'],['ic1',2,'pdf'],['review',3,'pdf'],['ic1',4,'doc'],['screen',5,'pdf'],
  ['screen','Анкета заявителя','doc',p.product+'. Заявитель указал предполагаемых заказчиков. '+p.buyer+'.'],
  ['ic1','Резюме проекта','doc',p.product+'. '+p.team+'. '+p.claim],
  ['ic1','Презентация для ИК1','ppt','На рассмотрение вынесены продукт, целевой сегмент и план проверки. '+p.ask],
  ['ic1','Протокол ИК1','pdf','Продолжить проверку проекта. До второго заседания поручено выполнить следующий шаг. '+p.ask],
  ['review','Финансовая экспертиза','xls','Выручку от тестовых образцов и регулярные заказы учитываем отдельно. '+p.proof],
  ['review','Юридическое заключение','pdf','Нужно сверить права на разработку с договорами авторов и компании «'+p.name+'».'],
  ['review','Техническая экспертиза','pdf','Критерий для проверки на стороне заказчика — '+p.limit+'.'],
  ['ic2','Исполнение поручений ИК1','doc',p.ask+' '+p.proof],
  ['ic2','Инвестиционный меморандум','doc',p.product+'. '+p.claim+' Ключевой вопрос — '+p.limit+'.'],
  ['ic2','Финансовая модель','xls','Модель разделяет тестовые партии и серийные заказы. Итог зависит от срока перехода к закупкам.'],
  ['ic2','Условия инвестирования','pdf','В учебном примере выдача следующего транша зависит от подтверждения результата испытаний.'],
  ['ic2','Презентация для ИК2','ppt','Материалы для обсуждения условий сделки и рисков. '+p.ask],
  ['ic2','Протокол ИК2','pdf','Согласовано продолжение сделки при соблюдении условий, указанных в меморандуме.'],
  ['close','Инвестиционный договор','pdf','Учебный договор «'+p.name+'». Стороны согласовали порядок предоставления отчётности.'],
  ['close','Корпоративное соглашение','pdf','Учебное соглашение. Перечень вопросов для согласования с фондом.'],
  ['close','Подтверждение платежа','pdf','Подтверждение первого перечисления в рамках учебной сделки.'],
  ['monitor','Квартальный отчёт','doc',p.proof],
  ['monitor','План и факт расходов','xls','Сверка расходов на испытания с планом компании.'],
  ['monitor','Протокол встречи с фондом','doc',p.ask],
  ['exit','Оценка компании','xls',''],['exit','Предложения покупателей','pdf',''],['exit','Договор продажи доли','pdf','']
 ];
 const complete=[[0,1,2,3,4,5,6,7,8,9,10,11,12,13,14],[0,1,2,5,6,7],Array.from({length:24},(_,n)=>n)][j];
 const pending=[[15],[4],[24]][j];
 const items=all.map(([stage,label,type,text],key)=>{
  const src=originals[label],name=src?src[0]:label;
  const item={key,stage,name,type,required:![9,18].includes(key),versions:[]};
  const time=['02.09.2026','17.09.2026','06.10.2026','29.10.2026','10.11.2026','01.12.2026','14.12.2026'][roomStages.findIndex(s=>s[0]===stage)];
  if(complete.includes(key)||pending.includes(key)){
   if([7,14].includes(key))item.versions.push({file:name+' v1',date:key===7?'14.09.2026':'25.10.2026',note:p.product+'. Предварительная редакция до обсуждения с командой.',ok:false});
   item.versions.push({file:name,date:time,note:src?src[3]:text,ok:complete.includes(key),page:src?.[1]||'Фрагмент'})
  }
  return item
 });
 const room={items,events:[],packets:[],names:{},extra:[]};
 if(j!==1)freezeRoom(room,'ic1','17.09.2026');
 if(j===2)freezeRoom(room,'ic2','29.10.2026');
 return room
}
function getRoom(j){
 if(!roomData[j])roomData[j]=seedRoom(j);
 return roomData[j]
}
function roomFolders(r){
 return [...roomStages,...r.extra].map(([key,title,desc])=>[key,r.names[key]||title,desc])
}
function roomFolder(r,key){return roomFolders(r).find(v=>v[0]===key)}
function roomCode(r,key){return roomFolder(r,key)?.[1]||'Все документы'}
function belongsToStage(documentRecord,stage){
 return documentRecord.stage===stage || (stage==='ic2' && documentRecord.patentSummary===true)
}
function stageItems(r,key){return r.items.filter(d=>belongsToStage(d,key))}
function roomStats(r,key){
 const required=stageItems(r,key).filter(d=>d.required);
 const missing=required.filter(d=>!lastDoc(d)).length;
 const done=required.filter(d=>lastDoc(d)?.ok).length;
 return {total:required.length,done,missing,left:required.length-missing-done}
}
function roomStage(j){
 const r=getRoom(j);
 if(roomFolder(r,filter)||['all','log'].includes(filter))return filter;
 return ['ic2','ic1','monitor'][j]
}
function recordRoom(j,stage,action,detail){
 const room=getRoom(j);
 room.events.unshift({stage,date:roomToday(),action,detail});
 save('rooms',roomData)
}
function packetDocs(r,stage){
 return stageItems(r,stage).filter(d=>lastDoc(d)?.ok).map(d=>({key:d.key,version:d.versions.length}))
}
function freezeRoom(r,stage,date=roomToday()){
 const num=r.packets.filter(v=>v.stage===stage).length+1;
 r.packets.unshift({num,stage,name:roomCode(r,stage),date,docs:packetDocs(r,stage)});
 r.events.unshift({stage,date,action:'Утверждён комплект №'+num,detail:roomCode(r,stage)})
}
function stageSnapshot(j,key){
 const r=getRoom(j);
 return Object.fromEntries(r.items.filter(d=>lastDoc(d)&&!d.report&&(key==='all'||belongsToStage(d,key))).map(d=>{
  const v=lastDoc(d);
  return [d.key,[d.name,roomCode(r,d.stage)+' / v'+d.versions.length+(v.ok?'':' / На проверке'),v.file,v.note||'Прикреплено только имя файла. В учебной версии содержимое недоступно.']]
 }))
}
function roomPicker(j){
 return `<label class="dr-picker"><span class="visually-hidden">Сделка</span>${i('briefcase',20)}<select id="roomDeal" name="roomDeal" aria-label="Сделка">${optionsFor(projects.map((p,k)=>[k,p.name]),j)}</select></label>`
}
function roomSummary(j){
 const r=getRoom(j);
 return `<div class="spread sectitle"><h2>Дата-рум сделки</h2>${link('room/'+j,'Открыть дата-рум','textlink')}</div>
 ${roomFolders(r).map(([k,name,desc])=>{
  const s=roomStats(r,k);
  return link(roomLink(j,k),i('folder-simple-duotone',24)+`<span class="grow">${esc(name)}<small class="sub">${esc(desc)}</small></span><span class="muted">${s.done} из ${s.total} готово</span>${i('caret-right',16)}`,'docrow')
 }).join('')}`
}
function roomNav(j,stage){
 const r=getRoom(j);
 const row=(k,name,side,ic)=>link(roomLink(j,k),i(ic,19)+`<span class="grow">${esc(name)}</span><small>${side}</small>`,'dr-navitem'+(stage===k?' chosen':''));
 return `<div class="dr-mobile">
 ${['ic1','ic2'].map(key=>link(roomLink(j,key),key==='ic1'?'ИК1':'ИК2','btn'+(key===stage?' primary':''))).join('')}
 ${btn('drMenu',i('folders',18)+'Все папки'+i('caret-down',13),'btn','','aria-expanded="false" aria-controls="folderNav"')}
 </div><nav id="folderNav" class="dr-nav" aria-label="Папки сделки">
 ${row('all','Все документы',r.items.filter(lastDoc).length,'folders')}
 <div class="dr-divider"></div>
 ${roomFolders(r).map(([key,name])=>{
   const s=roomStats(r,key);
   return row(key,name,s.total?s.done+' / '+s.total:'',key===stage?'folder-open-duotone':'folder-simple')
 }).join('')}
 <div class="dr-divider"></div>
 ${row('log','История','','clock-counter-clockwise')}
 ${roomData.viewer?'':btn('drFolders',i('sliders-horizontal',18)+'Настроить папки','dr-navitem')}
 </nav>`
}
function roomHeader(j,stage){
 const p=projects[j],r=getRoom(j),name=roomCode(r,stage), f=roomFolder(r,stage);
 const mainHead=`<div class="dr-head"><div class="cluster"><h1>Дата-рум</h1>${roomPicker(j)}</div>
 <div class="cluster">${btn('drAccess',i('lock-simple',17)+(roomData.viewer?'Просмотр':'Доступ'))}
 ${roomData.viewer?'':btn('drAdd',i('plus',18)+'Добавить документ','btn primary')}</div></div>
 <div class="dr-meta">${link('deal/'+j,esc(p.name),'textlink')}<span>/</span><span>${p.product}</span></div>`;
 const title=stage==='log'?'История изменений':esc(name);
 const sub=f?f[2]:'';
 const s=roomStats(r,stage);
 const pct=s.total?Math.round(s.done/s.total*100):0;
 const approved=r.packets.filter(x=>x.stage===stage);
 const same=approved.length&&JSON.stringify(approved[0].docs)===JSON.stringify(packetDocs(r,stage));
 const ready=s.done===s.total&&packetDocs(r,stage).length>0;
 const actions=stage==='log'?'':`<div class="cluster">
 ${stage==='review'?link('patent/'+j,i('file-magnifying-glass',17)+'Патентный поиск','btn primary'):''}
 ${Object.keys(stageSnapshot(j,stage)).length?link('report/'+j+'/'+stage,i('file-text',17)+'Подготовить отчёт'):''}
 ${f&&['ic1','ic2'].includes(stage)&&!roomData.viewer&&ready&&!same?btn('drFreeze',i('seal-check-duotone',18)+'Утвердить комплект','btn primary'):''}</div>`;
 return mainHead+`<div class="dr-layout">${roomNav(j,stage)}<section class="dr-content">
 <div class="spread dr-title"><div><h2>${title}</h2>${sub?`<p class="muted">${esc(sub)}</p>`:''}</div>${actions}</div>
 ${s.total?`<div class="dr-progress"><div class="spread"><b>Согласовано ${s.done} из ${s.total} обязательных</b><span>${[s.missing?'Нет файла ('+s.missing+')':'',s.left?'На проверке ('+s.left+')':''].filter(Boolean).join(' / ')||'Все обязательные документы готовы'}</span></div><progress max="100" value="${pct}" aria-label="Готовность комплекта">${pct}%</progress></div>`:''}
 ${approved.length?`<div class="dr-packets">${approved.map(x=>btn('drPacket:'+r.packets.indexOf(x),i('seal-check-duotone',19)+'Утверждённый комплект №'+x.num+' от '+x.date,'textlink')).join('')}</div>`:''}
 ${stage==='review'&&patentDoc(j)?`<p class="dr-hint">Патентный обзор связан с ИК2. ${link('report/'+j+'/ic2','Подготовить отчёт ИК2','textlink')}</p>`:''}
 ${['ic1','ic2'].includes(stage)&&!ready&&!roomData.viewer?'<p class="dr-hint">Утвердить комплект можно после согласования всех обязательных документов.</p>':''}`
}
function roomPage(){
 const j=roomNumber(),stage=roomStage(j),r=getRoom(j);
 return roomHeader(j,stage)+(stage==='log'?roomHistory(r):
 `<div class="dr-filters"><label class="dr-search">${i('magnifying-glass',18)}<input type="search" autocomplete="off" name="roomQuery" id="roomQuery" placeholder="Найти в документах" aria-label="Поиск по названию и содержанию"></label>
 <label><span class="visually-hidden">Статус</span><select id="roomStatus" name="roomStatus" aria-label="Статус">
 <option value="all">Все статусы</option><option value="ready">Согласовано</option><option value="check">На проверке</option><option value="missing">Нет файла</option></select></label></div>
 <div id="roomRows">${roomRows(j,stage)}</div>`)+
 `</section></div><p class="dr-hint">Демонстрационные данные. Имена файлов, заметки и версии сохраняются только в этом браузере.</p>`
}
function roomRows(j,stage,query='',status='all'){
 const r=getRoom(j),q=query.trim().toLowerCase();
 const found=r.items.filter(d=>{
  if(stage!=='all'&&!belongsToStage(d,stage))return false;
  const v=lastDoc(d);
  if(stage==='all'&&!v&&status!=='missing')return false;
  const state=!v?'missing':v.ok?'ready':'check';
  return (status==='all'||state===status)&&[d.name,v?.file,v?.note,roomCode(r,d.stage)].join(' ').toLowerCase().includes(q)
 });
 if(!found.length)return query||status!=='all'?empty('Подходящих документов нет','Сбросить фильтры','drReset'):
  roomData.viewer?'<p class="muted">В папке пока нет документов.</p>':empty('В папке пока нет документов','Добавить документ','drAdd');
 if(stage==='all')found.sort((a,b)=>roomFolders(r).findIndex(f=>f[0]===a.stage)-roomFolders(r).findIndex(f=>f[0]===b.stage));
 return found.map(d=>{
  const v=lastDoc(d),n=d.versions.length;
  const descriptive=[stage==='all'||d.stage!==stage?roomCode(r,d.stage):'',v?'v'+n+' / '+v.date:'',d.required?'':'Дополнительно'].filter(Boolean).join(' / ');
  const action=v?'drDoc:'+d.key:'drFill:'+d.key;
  const title=`<span class="dr-file">${i(v?fileIcon(d.type):'file',26)}</span><span class="grow">${esc(d.name)}<span class="sub">${esc(descriptive||'Обязательный документ')}</span></span>`;
  return `<div class="dr-row">
  ${v||!roomData.viewer?btn(action,title,'dr-doc'):`<span class="dr-doc">${title}</span>`}
  ${!v?`<span class="dr-state missing">${i('circle-dashed',16)}Нет файла</span>`:
    v.ok?`<span class="dr-state">${i('check-circle',16)}Согласовано</span>`:`<span class="dr-state pending">${i('clock',16)}На проверке</span>`}
  ${v?icon('drDoc:'+d.key,'eye','Открыть документ «'+d.name+'»'):roomData.viewer?'':icon(action,'plus','Добавить «'+d.name+'»')}</div>`
 }).join('')
}
function fileIcon(type){return ['pdf','ppt','xls','doc'].includes(type)?'file-'+type+'-duotone':'file-text-duotone'}
function roomHistory(r){
 const rows=[...r.events,...r.items.filter(d=>!d.custom&&d.versions.length).map(d=>({stage:d.stage,action:'Добавлено в папку',date:d.versions[0].date,detail:d.name}))];
 const sortDate=dt=>dt.split('.').reverse().join('');
 return rows.sort((a,b)=>sortDate(b.date).localeCompare(sortDate(a.date))).map(e=>`<div class="dr-event"><small>${e.date} / ${esc(roomCode(r,e.stage))}</small><b>${esc(e.action)}</b><p>${esc(e.detail)}</p></div>`).join('')
}
function roomDocument(j,k,n){
 const r=getRoom(j),d=r.items[k],v=d.versions[(n||d.versions.length)-1];
 const current=v===lastDoc(d);
 const ops=route==='room'&&!roomData.viewer&&current&&!d.report?
  (d.patentSummary?link('patent/'+j,i('file-magnifying-glass',17)+'Открыть поиск'):btn('drFill:'+k,i('upload-simple',17)+'Новая версия'))+(!v.ok?btn('drOk:'+k,i('check',17)+'Согласовать','btn primary'):''):'';
 modal(d.name,`<div class="dr-docinfo"><p class="muted">${projects[j].name} / ${esc(roomCode(r,d.stage))}</p>
 <div class="extract"><h3>${esc(v.file)}</h3><p class="document-note">${esc(v.note||'Имя файла добавлено. Содержимое макет не читает.')}</p></div>
 ${d.report?link('task/'+d.report,'Открыть отчёт в задачах','textlink'):''}
 <h3>История версий</h3>
 ${d.versions.map((x,idx)=>btn('drVersion:'+k+'-'+(idx+1),`<span class="grow">Версия ${idx+1}<small class="sub">${x.date} / ${x.ok?'Согласовано':'На проверке'}</small></span>${x===v?i('eye',18):i('caret-right',16)}`,'docrow'+(x===v?' dr-selected':''))).reverse().join('')}
 <div class="modalfoot">${ops||btn('close','Закрыть')}</div></div>`)
}
function roomAdd(j,k){
 const r=getRoom(j),doc=r.items[k],stage=doc?.stage||roomStage(j);
 const folders=roomFolders(r);
 const current=roomFolder(r,stage)?stage:'screen';
 const title=doc?(doc.versions.length?'Новая версия':'Добавить документ'):'Добавить документ';
 modal(title,`<form id="roomAddForm" class="dr-form" data-doc="${doc?k:''}">
 ${doc?`<h3>${esc(doc.name)}</h3><small>${esc(roomCode(r,stage))}</small>`:
 `<label>Папка<select name="folder">${optionsFor(folders,current)}</select></label>
 <label>Документ<select name="slot" id="roomSlot">${emptySlots(r,current)}</select></label>`}
 <label>Имя файла<input required name="display" maxlength="120" type="text" autocomplete="off" placeholder="Например, Презентация.pdf"></label>
 <div class="cluster">${btn('drChoose',i('paperclip',18)+'Выбрать файл')+btn('drExample','Заполнить пример','textlink')}</div>
 <label>Заметка для отчёта<textarea maxlength="1800" rows="3" name="note" placeholder="Какие факты стоит учесть в отчёте?"></textarea></label>
 <p class="muted">Макет хранит только имя файла и заметку. Используйте учебные данные.</p>
 <div class="modalfoot">${btn('close','Отмена')}<button type="submit" class="btn primary">${doc?.versions.length?'Сохранить версию':'Добавить'}</button></div></form>`)
}
function emptySlots(r,key){
 return optionsFor([['new','Дополнительный материал'],...stageItems(r,key).filter(d=>!lastDoc(d)).map(d=>[d.key,d.name])],'new')
}
function addTarget(form,j){
 return getRoom(j).items[form.dataset.doc||form.elements.slot?.value]
}
function roomExample(j){
 const f=$('#roomAddForm'),d=addTarget(f,j);
 const what=d?.name||'Рабочая записка';
 const example={
  4:projects[j].ask,9:'Направить проект на экспертизу. '+projects[j].ask,
  16:'В проекте условий второй транш зависит от подтверждения результата испытаний.',
  17:'Презентация содержит обзор условий, выводы экспертизы и перечень открытых вопросов.',
  18:'Комитет запросил уточнение условий сделки.',24:'Фонд запрашивает независимую оценку для проверки стоимости доли.'
 };
 f.elements.display.value=what+' v'+((d?.versions.length||0)+1)+'.'+({ppt:'pptx',doc:'docx',xls:'xlsx'}[d?.type]||'pdf');
 f.elements.note.value=(example[d?.key]||('Материалы по проекту «'+projects[j].name+'». '+projects[j].ask))
}
function commitRoomDoc(j,form){
 const r=getRoom(j),file=form.elements.display.value.trim(),note=form.elements.note.value.trim();
 if(!file){form.elements.display.focus();return}
 let d=addTarget(form,j);
 if(!d){
  d={key:r.items.length,stage:form.elements.folder.value,name:file,type:file.split('.').at(-1).slice(0,3).toLowerCase(),versions:[],required:false,custom:true};
  r.items.push(d)
 }
 d.versions.push({file,note,ok:false,date:roomToday(),added:true});
 recordRoom(j,d.stage,d.versions.length===1?'Добавлен документ':'Загружена новая версия',d.name+' / v'+d.versions.length);
 dialog.close();go(roomLink(j,d.stage));notify('Версия добавлена и ожидает проверки')
}
function roomPacket(j,n){
 const r=getRoom(j),pack=r.packets[n],name=pack.name||roomCode(r,pack.stage);
 modal(name+' / Комплект №'+pack.num,`<p class="muted">${projects[j].name} / ${pack.date}. Утверждённые версии сохраняются при дальнейших изменениях.</p>
 <div class="choices">${pack.docs.map(({key,version})=>{
  const d=r.items[key],v=d.versions[version-1];
  return `<details class="dr-archive"><summary>${esc(d.name)} / v${version}</summary><small>${esc(v.file)} / ${v.date}</small><p>${esc(v.note||'Только имя файла')}</p></details>`
 }).join('')}</div>
 <div class="modalfoot">${btn('drExport:'+n,i('download-simple',18)+'Скачать состав и заметки','btn primary')}</div>`,true)
}
function exportPacket(j,n){
 const r=getRoom(j),pack=r.packets[n],name=pack.name||roomCode(r,pack.stage);
 const text=['MacroMind / Учебный комплект. Оригиналы файлов отсутствуют.',projects[j].name+' / '+name+' / №'+pack.num+' / '+pack.date,...pack.docs.map(({key,version})=>{
  const d=r.items[key],v=d.versions[version-1];
  return d.name+' / v'+version+' / '+v.date+'\n'+v.file+'\n'+(v.note||'Только имя файла')
 })].join('\n\n');
 const a=document.createElement('a');a.href=URL.createObjectURL(new Blob([text],{type:'text/plain;charset=utf-8'}));a.download='MacroMind_'+projects[j].name+'_'+pack.stage+'_'+pack.num+'.txt';a.click();setTimeout(()=>URL.revokeObjectURL(a.href),1000)
}
function roomConfig(j){
 const r=getRoom(j);
 modal('Папки сделки',`<form id="roomFolders" class="dr-form"><p class="muted">Названия применяются только к проекту «${projects[j].name}». Рабочие материалы останутся в папках.</p>
 ${roomFolders(r).map(([key,title])=>`<label class="dr-rename">${esc(roomStages.find(v=>v[0]===key)?.[1]||'Своя папка')}<input type="text" maxlength="38" name="${key}" value="${esc(title)}" required></label>`).join('')}
 <label>Новая папка<input type="text" name="additional" maxlength="38" placeholder="Например, Патенты"></label>
 <p class="muted" id="drError" role="alert"></p>
 <div class="modalfoot">${btn('close','Отмена')}<button type="submit" class="btn primary">Сохранить папки</button></div></form>`,true)
}
function roomSaveConfig(j,f){
 const r=getRoom(j),names=Object.fromEntries(roomFolders(r).map(([key])=>[key,f.elements.namedItem(key).value.trim()]));
 const extra=f.elements.additional.value.trim(),key='extra'+r.extra.length;
 const list=[...Object.values(names),...(extra?[extra]:[])].map(s=>s.toLowerCase());
 if(list.includes('')||new Set(list).size!==list.length){$('#drError').textContent='У каждой папки должно быть своё непустое название.';return}
 r.names=names;
 if(extra)r.extra.push([key,extra,'Дополнительные материалы']);
 recordRoom(j,extra?key:roomStage(j),'Изменена структура папок',extra||'Переименованы этапы');
 go(roomLink(j,extra?key:roomStage(j)))
}
function roomSaveTask(t){
 const j=t.p,r=getRoom(j),stage=t.roomStage&&roomFolder(r,t.roomStage)?t.roomStage:'ic1';
 modal('Сохранить в дата-рум',`<p class="muted">${esc(t.title)}</p><label>Папка проекта «${projects[j].name}»<select id="taskStage" name="taskStage">${optionsFor(roomFolders(r),stage)}</select></label>
 <p class="small demo">В папке сохранится текущая версия вывода со ссылкой на полный отчёт. Повторное сохранение создаст новую версию.</p>
 <div class="modalfoot">${btn('close','Отмена')+btn('drSaveTask','Сохранить','btn primary')}</div>`)
}
function roomStoreTask(t){
 const j=t.p,r=getRoom(j),stage=$('#taskStage').value;
 let d=r.items.find(doc=>doc.report===t.id&&doc.stage===stage);
 if(!d){
  d={key:r.items.length,stage,name:t.title,type:'doc',versions:[],required:false,custom:true,report:t.id};
  r.items.push(d)
 }
 d.versions.push({file:t.title,date:roomToday(),note:conclusion(t),ok:!t.wait});
 recordRoom(j,stage,'Сохранён отчёт',d.name+' / v'+d.versions.length);go(roomLink(j,stage))
}
function roomAction(a,b){
 const j=roomNumber(),r=getRoom(j),stage=roomStage(j),k=Number(b);
 if(a==='drMenu'){
  const opened=$('#folderNav').classList.toggle('dr-open');
  $('[data-action="drMenu"]').setAttribute('aria-expanded',String(opened));return
 }
 if(a==='drAccess'){
  modal('Режим доступа',`<p class="muted">Выберите роль для демонстрации дата-рума. Это настройка интерфейса в вашем браузере.</p>
  <div class="choices">${['Аналитик','Наблюдатель'].map((l,n)=>btn('drRole:'+n,`<span class="grow">${l}<span class="sub">${n?'Просмотр материалов и утверждённых комплектов':'Изменение документов и утверждение комплектов'}</span></span>${l===roomRole()?i('check',18):''}`,'docrow')).join('')}</div>`);return
 }
 if(a==='drRole'){roomData.viewer=!!k;save('rooms',roomData);render();return}
 if(a==='drDoc'){roomDocument(j,k);return}
 if(a==='drVersion'){const [d,n]=b.split('-').map(Number);roomDocument(j,d,n);return}
 if(a==='drPacket'){roomPacket(j,k);return}
 if(a==='drExport'){exportPacket(j,k);return}
 if(a==='drReset'){render();return}
 if(roomData.viewer)return;
 switch(a){
  case 'drAdd':roomAdd(j);break;
  case 'drFill':roomAdd(j,k);break;
  case 'drChoose':attach(names=>{if($('#roomAddForm'))$('#roomAddForm').elements.display.value=names[0].slice(0,120)});break;
  case 'drExample':roomExample(j);break;
  case 'drOk':{const d=r.items[k];lastDoc(d).ok=true;recordRoom(j,d.stage,'Согласован документ',d.name+' / v'+d.versions.length);render();notify('Версия согласована');break}
  case 'drFreeze':modal('Утвердить комплект?',`<p>${projects[j].name} / ${esc(roomCode(r,stage))}. В комплект войдут только согласованные версии.</p>
   <div class="choices">${packetDocs(r,stage).map(({key,version})=>`<div class="small">${esc(r.items[key].name)} / v${version}</div>`).join('')}</div>
   <div class="modalfoot">${btn('close','Отмена')+btn('drConfirm','Утвердить','btn primary')}</div>`);break;
  case 'drConfirm':if(roomStats(r,stage).done===roomStats(r,stage).total){freezeRoom(r,stage);save('rooms',roomData);render();notify('Комплект утверждён. Состав и версии зафиксированы.')};break;
  case 'drFolders':roomConfig(j);break;
  case 'drTask':roomSaveTask(selectedTask());break;
  case 'drSaveTask':roomStoreTask(selectedTask());break
 }
}
document.addEventListener('submit',e=>{
 if(roomData.viewer)return;
 if(e.target.id==='roomAddForm')commitRoomDoc(roomNumber(),e.target);
 if(e.target.id==='roomFolders')roomSaveConfig(roomNumber(),e.target)
});
document.addEventListener('change',e=>{
 if(e.target.id==='roomDeal'){
  const dest=Number(e.target.value);
  const target=roomStage(roomNumber());
  go(roomLink(dest,roomFolder(getRoom(dest),target)||['all','log'].includes(target)?target:'ic1'))
 }
 if(e.target.matches('#roomAddForm [name=folder]'))$('#roomSlot').innerHTML=emptySlots(getRoom(roomNumber()),e.target.value)
});
document.addEventListener('input',e=>{
 if(e.target.matches('#roomQuery,#roomStatus')){
  const j=roomNumber();$('#roomRows').innerHTML=roomRows(j,roomStage(j),$('#roomQuery').value,$('#roomStatus').value)
 }
});
