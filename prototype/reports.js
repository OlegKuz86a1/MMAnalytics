function sections(t) {
 if(t.t==='report')return reportSections(t);
 const p=projects[t.p], q=t.question?.toLowerCase()||'';
 const product=['Продукт и команда',p.product+'. '+p.team+'.',0];
 const demand=['Что известно о спросе',p.claim,1];
 const risk=['Главный риск','Пока не подтверждён параметр «'+p.limit+'». Без проверки сложно оценить затраты на внедрение.',4];
 const buyer=['Возможные покупатели',p.buyer+'. Для оценки спроса нужны объёмы закупок и результаты испытаний.',2];
 const signal=['Что изменилось',p.trend,3];
 const alt=['С чем конкурирует продукт',p.alt+'. В обзоре нет сопоставимых цен. Имена прямых конкурентов требуют проверки.',2];
 const ask=['Что запросить',p.ask,4];
 const uses=['Где проверить спрос','Возможное направление для «'+p.name+'» — '+p.signal.toLowerCase()+'. Сведения об отрасли ещё не подтверждают заказ.',3];
 const base={
 pitch:[product,demand,risk,ask],market:[buyer,alt,signal,demand,['Границы оценки','В отраслевом обзоре нет объёма продаж по нужному сегменту. Оценку рынка оставляем открытой.',2],ask],
 radar:[signal,uses,buyer,demand,ask],memo:[demand,product,buyer,alt,risk,ask],slides:[product,buyer,alt,demand,ask],
 check:[['Юридическое лицо','ООО «'+p.name+'». Название совпадает с анкетой. Для однозначной проверки нужен ИНН.',5],['Права на продукт','Выписка не подтверждает права на разработку. Запросите документы о передаче прав.',5],ask],
 bulletin:[['Проект',p.product+'.',0],['Статус проверки',p.proof,1],risk,['План до следующей встречи',p.ask,4]],
 minutes:[['Тема встречи',p.product+'.',0],['Что обсудили',p.proof,1],['Открытый вопрос',p.ask+' Ответственный и срок в материалах не указаны.',4]]
 }[t.t]||[product,demand,ask];
 if(t.order==='risk')base.sort((a,b)=>Number(b[2]===4)-Number(a[2]===4));
 if(t.order==='market')base.sort((a,b)=>Number(b[2]===2)-Number(a[2]===2));
 if(t.order==='short')base.splice(3);
 return base
}
function cite(j,k){return btn('source:'+j+'-'+k,i('file-text',15)+docs(j)[k][1],'citation','Открыть источник. '+docs(j)[k][0])}
const missing=()=>empty('Такая страница в макете не найдена','На главную','home');
const verdict=[
 'Команда подтвердила интерес двух заказчиков, но пока только один оплатил образцы. Для оценки повторных продаж нужен договор на поставку.',
 'Лаборатория готова проверить образец. До первой закупки важно подтвердить точность теста и сравнить стоимость анализа с альтернативами.',
 'Команда показала, что покрытие выдерживает влагу при комнатной температуре. Для выхода на рынок горячей упаковки нужно завершить испытания при нагреве.'
];
const conclusion=t=>t.edit||(t.t==='report'?reportConclusion(t):t.t==='check'?'Проверку нельзя завершить по одному названию. Сверьте ИНН и запросите документы на технологию.':verdict[t.p]);
const conclusionKeys=t=>t.t==='report'?reportKeys(t):t.t==='check'?[5]:[1,4];
function showRoomSource(t,k){
 const d=t.roomDocs[k];
 modal(d[0],`<p class="muted">${esc(projects[t.p].name)} / ${esc(d[1])}</p><div class="extract"><h3>${esc(d[2])}</h3><p class="document-note">${esc(d[3])}</p></div><div class="modalfoot">${btn('close','Закрыть','btn primary')}</div>`)
}
function taskPage(){
 const t=selectedTask();if(!t)return missing();
 const source=k=>t.roomDocs?'roomSource:'+k:'source:'+t.p+'-'+k;
 const citation=k=>t.roomDocs?btn(source(k),i('file-text',15)+esc(t.roomDocs[k][1]),'citation','Открыть источник. '+t.roomDocs[k][0]):cite(t.p,k);
 const p=projects[t.p], s=sections(t),model=models[t.model??0],a=filter||'report';
 const choices=[['report',t.t==='slides'?'Слайды':'Отчёт'],['sources','Источники'],['chat','Обсуждение']];
 let body='';
 if(a==='sources')body=[...new Set([...conclusionKeys(t),...s.map(v=>v[2])])].map(k=>t.roomDocs?btn(source(k),i('file-text')+esc(t.roomDocs[k][0])+' / '+esc(t.roomDocs[k][1]),'docrow'):docRow(t.p,k)).join('');
 else if(a==='chat')body=`<div id="chatlog">
 ${t.question?`<div class="bubble">${esc(t.question)}</div>`:''}<p class="muted">${esc(model)} / Демо</p>
 <p class="reply">${esc(conclusion(t))} ${t.edit?'<small>Правка аналитика</small>':conclusionKeys(t).map(k=>citation(k)).join(' ')}</p>
 ${(t.chat||[]).map(([q,ans,k])=>`<div class="bubble">${esc(q)}</div><p class="reply">${esc(ans)} ${k!==null?citation(k):''}</p>`).join('')}</div>
 <div class="cluster">${['Кто покупатели?','Что с продажами?','Какие риски?'].map((l,k)=>btn('suggest:'+k,l,'btn')).join('')}</div>
 <form id="follow" class="flex"><input type="text" name="question" autocomplete="off" placeholder="Уточните по материалам примера…" maxlength="480" aria-label="Уточнить по материалам" required>${btn('reply',i('paper-plane-tilt'),'btn primary','Отправить')}</form>`;
 else body=`<div class="reportgrid"><article>
 ${t.question?`<p class="request">${esc(t.question)}</p>`:''}
 <div class="conclusion"><div class="spread"><h2>Вывод аналитика</h2>${icon('edit','pencil-simple','Изменить вывод')}</div>
 <p>${esc(conclusion(t))}</p><div class="cluster">${t.edit?'<small>Правка аналитика</small>':conclusionKeys(t).map(k=>citation(k)).join(' ')}</div></div>
 ${s.map(([label,txt,k],v)=>`<div class="finding"><h2>${t.t==='slides'?(v+1)+'. ':''}${esc(label)}</h2><p class="document-note">${esc(txt)} ${citation(k)}</p></div>`).join('')}
 </article><aside class="details"><h3>Материалы сделки</h3>
 ${link('deal/'+t.p,folder(t.p)+p.name,'dealname')}
 ${link(roomLink(t.p,t.roomStage||'all'),i('folders',17)+'Дата-рум','source')}
 ${[...new Set([...conclusionKeys(t),...s.map(v=>v[2])])].map(k=>btn(source(k),i('file-text',18)+esc((t.roomDocs||docs(t.p))[k][0]),'source')).join('')}
 <div class="rule"></div><small>Модель</small><p>${esc(model)}</p><small>Образец</small><p>${esc(t.format||'Образец фонда')}</p>
 ${btn('chat',i('chat-text',17)+'Задать вопрос','btn')}${roomData.viewer?'':btn('drTask',i('archive',17)+'Сохранить в дата-рум','btn start-report')}${t.t!=='report'?link('report/'+t.p,i('file-text',17)+'Подготовить отчёт','btn start-report'):''}</aside></div>`;
 return header(t.title,p.name+' / '+(t.wait?'На проверке':'Готово')+' / Демо',
 btn('download:'+t.id,i('download-simple',18)+'Скачать')+(t.wait?btn('approve',i('check',18)+'Согласовать','btn primary'):btn('edit',i('pencil-simple',18)+'Изменить вывод')))+
 tabs('task/'+id+'/',choices,a)+body+
 `<div class="note">${i('flask')}<p>${demoText} Пример показывает формат работы. Модель и внешние источники не подключены.</p></div>`
}
function follow(question){
 const t=selectedTask(), p=projects[t.p],q=question.trim();if(!q)return;
 const [answer,k]=[
 [/риск|провери|огранич|срок|запрос/i,p.ask,4],
 [/спрос|продаж|оплат|пилот|постав|контракт|статус/i,p.proof,1],
 [/покупат|клиент|сегмент|кому/i,p.buyer+'.',2],
 [/конкур|альтернатив/i,p.alt+'. Список компаний требует подтверждения.',2],
 [/тренд|сигнал/i,p.trend,3],
 [/продукт|команд|дела[ею]т/i,p.product+'. '+p.team+'.',0]
 ].find(row=>row[0].test(q))?.slice(1)||['В учебных материалах нет ответа. Можно уточнить риски, результаты испытаний или сегмент покупателей.',null];
 if(t.roomDocs){
  const doc=t.docs.find(key=>k!==null&&key===k)??t.docs.find(key=>q.toLowerCase().split(/\s+/).some(word=>word.length>4&&t.roomDocs[key][0].toLowerCase().includes(word.slice(0,5))));
  (t.chat??=[]).push(doc!==undefined?[q,t.roomDocs[doc][3],doc]:[q,'В выбранных документах нет готового ответа. Проверьте раздел «Источники».',null]);
  save('tasks',tasks);render();$('#follow input').focus();return
 }
 const omitted=t.t==='report'&&k!==null&&!t.docs.includes(k);
 (t.chat??=[]).push(omitted?[q,'В выбранных документах нет данных для ответа. Откройте материалы сделки и проверьте остальные источники.',null]:[q,answer,k]);save('tasks',tasks);render();
 $('#follow input').focus();$('#follow').scrollIntoView({block:'center'})
}
function download(t){
 const s=sections(t),p=projects[t.p],d=t.roomDocs||docs(t.p);
 const html=`<!doctype html><html lang="ru"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>${esc(t.title)}</title><style>:root{--space-md:16px;--space-u32:32px;--text:#161619;--rule:#d3d3d7;--summary:#f7f7f8;--secondary:#5e6066;color-scheme:light}body{color:var(--text);max-width:760px;margin:6% auto;padding:var(--space-md);font:17px/1.6 system-ui}section{margin:var(--space-u32) 0}article{padding:var(--space-md);background:var(--summary);border:1px solid var(--rule)}p{white-space:pre-line}body>p{color:var(--secondary);font-size:.875rem}a,a:visited{color:var(--text);text-underline-offset:.18em;font-size:.875rem}a:hover{color:var(--secondary)}h1,h2{line-height:1.2} @media print{section{break-inside:avoid} .slide{break-before:page}}</style><body><p>MacroMind / ${p.name} / Демонстрационный пример</p><h1>${esc(t.title)}</h1>
 <p>${demoText} ${t.wait?'На проверке':'Готово'}. ${esc(t.format||'Образец фонда')}.</p>
 <article><b>Вывод аналитика</b><p>${esc(conclusion(t))}</p>${t.edit?'Правка аналитика':conclusionKeys(t).map(k=>'<a href="#src'+k+'">'+esc(d[k][0])+'</a>').join(', ')}</article>
 ${s.map(([label,txt,k])=>`<section class="${t.t==='slides'?'slide':''}"><h2>${esc(label)}</h2><p>${esc(txt)}</p><a href="#src${k}">${esc(d[k][0])}, ${esc(d[k][1])}</a></section>`).join('')}
 <h2>Источники</h2>${[...new Set([...conclusionKeys(t),...s.map(v=>v[2])])].map(k=>`<section id="src${k}"><b>${esc(d[k][0])}, ${esc(d[k][1])}</b><p>${esc(d[k][3])}</p></section>`).join('')}</body></html>`;
 const a=document.createElement('a');a.href=URL.createObjectURL(new Blob([html],{type:'text/html;charset=utf-8'}));a.download='MacroMind_'+p.name+'_'+t.t+'.html';a.click();setTimeout(()=>URL.revokeObjectURL(a.href),2000)
}
function run(t,j,question='',model,files=[]){
 const tool=tBy(t),format=prefs.formats[t];
 const item={id:nextId(),t,p:j,title:tool[1]+' / '+projects[j].name,when:'Только что',wait:true,question,model:model??prefs.perTool[t]??prefs.model,order:format?.order,format:format?.name};
 const dialog=$('#modal');modal('Подготовка примера',`<p class="muted">${tool[1]} / ${projects[j].name}</p><div class="skeleton"></div><div class="skeleton"></div><div class="skeleton"></div>`);
 const guard=dialog.firstElementChild;
 setTimeout(()=>{
  if(!dialog.open||guard!==dialog.firstElementChild)return;
  tasks.unshift(item);save('tasks',tasks);
  draft={text:'',p:null,tool:'',files:[],model:prefs.model};
  go('task/'+item.id);notify(files.length?'Показан пример. Прикреплённый файл не анализировался.':'Создан учебный отчёт. Проверьте источники.')
 },530)
}
