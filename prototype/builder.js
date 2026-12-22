let reportPrompt=null;
const presets={
 deal:{name:'Отчёт по сделке',docs:[0,5,1,2,3,4]},
 market:{name:'Обзор рынка',docs:[2,3,1,0]},
 monitor:{name:'Мониторинг проекта',docs:[1,4,0]}
};
function reportPreset(key){
 if(key==='custom'&&prefs.formats.report){
  const {name,order}=prefs.formats.report;
  const docs={risk:[4,1,0,2,3,5],market:[2,3,0,1,4,5],short:[0,1,4]}[order]||presets.deal.docs;
  return {name,docs}
 }
 return presets[key]||presets.deal
}
function reportSections(t){
 if(t.roomDocs)return t.docs.map(k=>[t.roomDocs[k][0],t.roomDocs[k][3],k]);
 const p=projects[t.p];
 const rows=[
  ['Продукт и команда',p.product+'. '+p.team+'.'],
  ['Статус работы с заказчиками',p.proof],
  ['Покупатели и альтернативы','Целевая группа — '+p.buyer.toLowerCase()+'. Альтернативы продукту — '+p.alt.toLowerCase()+'.'],
  ['Сигналы рынка',p.trend+' Это повод проверить спрос. Заказ на продукцию компании пока не подтверждён этим источником.'],
  ['Риски и следующие шаги','Ключевой вопрос — '+p.limit+'. '+p.ask],
  ['Юридическое лицо','В выписке указано ООО «'+p.name+'». Данных о правах на технологию в выписке нет.']
 ];
 return t.docs.map(k=>[...rows[k],k])
}
function reportKeys(t){
 if(t.roomDocs)return t.docs.slice(0,2);
 if(t.preset==='market'&&t.docs.includes(2))return [2];
 if(t.docs.includes(1)&&t.docs.includes(4))return [1,4];
 return [t.docs[0]]
}
function reportConclusion(t){
 if(t.roomDocs){
  const n=t.docs.filter(k=>t.roomDocs[k][1].includes('На проверке')).length;
  return 'В отчёт по проекту «'+projects[t.p].name+'» включено документов: '+t.docs.length+'. '+(n?'Ещё на проверке: '+n+'. Перед утверждением сверьте эти версии.':'Все выбранные версии согласованы.')+' '+t.roomDocs[t.docs[0]][3]
 }
 const keys=reportKeys(t);
 if(keys.length===2)return verdict[t.p];
 const p=projects[t.p];
 return [
  'Описание продукта и состав команды есть в презентации. Для оценки спроса нужны сведения от покупателей.',
  p.claim,
  'Для проверки спроса стоит начать с сегмента «'+p.buyer.toLowerCase()+'». В обзоре нет данных о продажах по этому сегменту.',
  'Найдено направление для проверки — '+p.signal.toLowerCase()+'. Обзор исследований не подтверждает продажи компании.',
  'До обсуждения сделки стоит проверить такой параметр, как '+p.limit+'.',
  'Выписка подтверждает название юрлица. Принадлежность технологии нужно проверять отдельно.'
 ][keys[0]]
}
function optionsFor(rows,current){
 return rows.map(([value,name])=>`<option value="${value}" ${String(value)===String(current)?'selected':''}>${esc(name)}</option>`).join('')
}
function presetOptions(){
 return optionsFor([...Object.entries(presets).map(([k,p])=>[k,p.name]),...(prefs.formats.report?[['custom',prefs.formats.report.name]]:[])],prefs.formats.report?'custom':'deal')
}
function reportStageChoices(p){
  return optionsFor([['','Основные материалы'],['all','Весь дата-рум'],...roomFolders(getRoom(p))],filter)
}
function reportStageData(p,key){
 if(key&&(key==='all'||roomFolder(getRoom(p),key)))return stageSnapshot(p,key);
 if(presets.deal.docs.some(k=>lastDoc(getRoom(p).items[k])?.added)){
  const current=stageSnapshot(p,'all');
  return Object.fromEntries(presets.deal.docs.filter(k=>current[k]).map(k=>[k,current[k]]))
 }
 return null
}
function orderedRoomKeys(state,scope){
 const keys=reportPreset(state.preset).docs;
 return [...new Set([...keys,...(scope?Object.keys(state.roomDocs).map(Number):[])])].filter(k=>state.roomDocs[k])
}
function reportBuilderDocs(state){return state.roomDocs||docs(state.p)}
function builderPage(){
 const p=projects[Number(id)]?Number(id):0;
 const model=reportPrompt?.model??prefs.perTool.report??prefs.model;
 const state={p,preset:prefs.formats.report?'custom':'deal'};
 state.roomDocs=reportStageData(p,filter);
 state.docs=state.roomDocs?orderedRoomKeys(state,filter):reportPreset(state.preset).docs;
 const body=header('Подготовка отчёта','Выберите сделку и отметьте документы, которые войдут в отчёт.',link('tools',i('squares-four',17)+'Все инструменты'))+
 `<div class="builder">
 <section class="builder-fields">
 <label>Сделка<select name="reportDeal" id="reportDeal">${optionsFor(projects.map((v,k)=>[k,v.name+' / '+v.field]),p)}</select></label>
 <div class="template-field"><label>Шаблон<select name="reportPreset" id="reportPreset">${presetOptions()}</select></label>
 ${btn('format:report',i('upload-simple',16)+(prefs.formats.report?'Изменить образец':'Свой образец'),'textlink')}</div>
 <label class="dr-scope">Материалы<select id="reportScope" name="reportScope">${reportStageChoices(p)}</select></label>
 <div class="spread"><h2>Документы сделки</h2><button class="textlink" type="button" id="allDocs">${state.docs.length===Object.keys(reportBuilderDocs(state)).length&&state.docs.length?'Снять все':'Выбрать все'}</button></div>
 <div id="reportDocs">${reportDocuments(state)}</div>
 </section>
 <aside class="report-outline">
 <h2>Состав отчёта</h2>
 <div aria-live="polite" id="reportParts">${reportParts(state)}</div>
 <label>Модель<select name="reportModel" id="reportModel">${optionsFor(models.map((v,k)=>[k,v]),model)}</select></label>
 ${btn('createReport',i('file-text',19)+'Сформировать отчёт','btn primary','',state.docs.length?'':'disabled')}
 <p class="muted">Учебные данные. После проверки можно изменить вывод и скачать отчёт в формате HTML.</p>
 </aside></div>`;
 return body
}
function reportDocuments(state){
 const rows=Object.entries(reportBuilderDocs(state));
 if(!rows.length)return '<p class="muted">В папке пока нет исходных документов. Выберите другую папку.</p>';
 return rows.map(([idx,[title,version,about]])=>{const k=Number(idx);return `<div class="docpick"><label><input type="checkbox" name="source" value="${k}" ${state.docs.includes(k)?'checked':''}><span>${esc(title)}<small class="sub">${esc(state.roomDocs?version:about)}</small></span></label>${icon(state.roomDocs?'drDoc:'+k:'source:'+state.p+'-'+k,'eye','Посмотреть документ «'+title+'»')}</div>`}).join('')
}
function reportState(){
 const p=Number($('#reportDeal').value),preset=$('#reportPreset').value;
 const ids=Array.from(document.querySelectorAll('#reportDocs input:checked'),el=>Number(el.value));
 const roomStage=$('#reportScope').value,roomDocs=reportStageData(p,roomStage);
 if(roomDocs){
  const order=[...new Set([...reportPreset(preset).docs,...Object.keys(roomDocs).map(Number)])];
  return {p,preset,roomStage,roomDocs,docs:order.filter(k=>ids.includes(k)&&roomDocs[k])}
 }
 const ordering=[...new Set([...reportPreset(preset).docs,...presets.deal.docs])];
 return {p,preset,docs:ordering.filter(k=>ids.includes(k))}
}
function reportParts(state){
 if(!state.docs.length)return '<p class="muted">Чтобы собрать отчёт, выберите хотя бы один документ.</p>';
 return `<ol><li>Вывод аналитика</li>${reportSections(state).map(([label])=>'<li>'+esc(label)+'</li>').join('')}<li>Источники</li></ol>`
}
function refreshReport(reset=false){
 const state=reportState();
 if(reset){
  state.docs=state.roomDocs?orderedRoomKeys(state,state.roomStage):reportPreset(state.preset).docs;
  $('#reportDocs').innerHTML=reportDocuments(state)
 }
 $('#reportParts').innerHTML=reportParts(state);
 $('#allDocs').textContent=state.docs.length===Object.keys(reportBuilderDocs(state)).length&&state.docs.length?'Снять все':'Выбрать все';
 $('[data-action="createReport"]').disabled=!state.docs.length
}
function updateReportTemplate(){
 $('#reportPreset').innerHTML=presetOptions();
 refreshReport(true)
}
document.addEventListener('change',e=>{
 if(e.target.id==='reportScope'){filter=e.target.value;history.replaceState(null,'','#report/'+Number(id)+(filter?'/'+filter:''));refreshReport(true)}
 else if(e.target.id==='reportDeal'||e.target.id==='reportPreset'){
  if(e.target.id==='reportDeal'){
   const p=$('#reportDeal').value;
   if(p!==id)reportPrompt=null;
   id=p;filter='';$('#reportScope').innerHTML=reportStageChoices(Number(p));history.replaceState(null,'','#report/'+p)
  }
  refreshReport(true)
 }else if(e.target.closest('#reportDocs'))refreshReport()
});
document.addEventListener('click',e=>{
 if(e.target.id!=='allDocs')return;
 const all=document.querySelectorAll('#reportDocs input');
 const checked=reportState().docs.length!==all.length;
 for(const el of all)el.checked=checked;
 refreshReport()
});
function createReport(){
 const state=reportState();
 if(!state.docs.length)return;
 if(state.roomDocs)state.roomDocs=Object.fromEntries(state.docs.map(k=>[k,state.roomDocs[k]]));
 const format=reportPreset(state.preset).name+(state.roomStage?' / '+roomCode(getRoom(state.p),state.roomStage):'');
 const item={...state,id:nextId(),t:'report',title:format+' / '+projects[state.p].name,
  when:'Только что',wait:true,model:Number($('#reportModel').value),format,question:reportPrompt?.text||''};
 if(reportPrompt)draft={text:'',p:null,tool:'',files:[],model:prefs.model};
 reportPrompt=null;
 tasks.unshift(item);save('tasks',tasks);go('task/'+item.id)
}
