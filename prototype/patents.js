const patentLibrary = [
 {
  scope: 'Извлечение лития из растворов с помощью селективных мембран',
  queries: 'селективная мембрана, разделение лития и магния, lithium recovery, ion-selective membrane',
  findings: [
   ['RU','A1','Мембрана для отделения лития от магния','ИоноСеп, учебный заявитель','2021-04-12','Действует в примере','Близкий аналог','Селективный полимерный слой на пористой подложке','У ИонТех потребуется проверить состав слоя и порог селективности.','П. 1. Мембрана включает пористую подложку и слой с группами, связывающими ионы лития.'],
   ['EP','B2','Каскадная очистка литиевого раствора','Membrane Lab, учебный заявитель','2020-09-17','Статус требует сверки','Смежное решение','Несколько ступеней фильтрации одного раствора','Совпадает назначение. В публикации описан каскад вместо конкретного состава мембраны.','П. 3. Поток последовательно подаётся на две ступени мембранного разделения.'],
   ['WO','C3','Сорбционное извлечение лития','Ion Recovery Lab, учебный заявитель','2022-03-08','Опубликованная заявка','Альтернативный подход','Извлечение лития из того же типа сырья','Заявлен сорбент в колонне. Совпадает задача, отличается принцип работы.','П. 1. Раствор контактирует с гранулированным сорбентом в колонне.']
  ]
 },
 {
  scope: 'Одноразовые микрофлюидные чипы для диагностики',
  queries: 'микроканалы, реагент в картридже, diagnostic cartridge, microfluidic chip',
  findings: [
   ['RU','A1','Картридж для анализа малых проб','МикроДиаг, учебный заявитель','2022-02-11','Действует в примере','Близкий аналог','Разводка микроканалов с реакционной камерой','Сверить конфигурацию каналов и метод смешивания.','П. 1. Вход для образца соединён с реакционной камерой через два микроканала.'],
   ['EP','B2','Система дозирования реагентов','Flow Lab, учебный заявитель','2021-06-24','Статус требует сверки','Смежное решение','Дозирование малого объёма жидкости','Совпадает подача реагента. В публикации предусмотрен отдельный блок управления.','П. 2. Объём жидкости дозируется движением мембраны.'],
   ['WO','C3','Капиллярная диагностическая полоска','LabStrip, учебный заявитель','2023-02-08','Опубликованная заявка','Альтернативный подход','Исследование небольшого образца','Вместо чипа применяется капиллярная полоска.','П. 1. Образец перемещается вдоль пористого материала.']
  ]
 },
 {
  scope: 'Водостойкие барьерные покрытия для бумажной упаковки',
  queries: 'покрытие для бумаги, водостойкий слой, paper barrier, coating composition',
  findings: [
   ['RU','A1','Барьерный состав для бумаги','Бумага Материалы, учебный заявитель','2021-11-18','Действует в примере','Близкий аналог','Тонкий водостойкий слой на бумаге','Сверить компоненты смеси и способ нанесения.','П. 1. Водная дисперсия наносится на бумажную основу и сушится.'],
   ['EP','B2','Термостойкая упаковка с двумя слоями','Paper Layer Lab, учебный заявитель','2020-02-03','Статус требует сверки','Смежное решение','Защита бумаги при нагреве','В публикации два слоя с разными функциями. Нужны данные о составе покрытия проекта.','П. 2. Первый слой закрывает поры, второй обеспечивает барьер при нагреве.'],
   ['WO','C3','Восковая обработка упаковочной бумаги','Fiber Surface, учебный заявитель','2023-01-21','Опубликованная заявка','Альтернативный подход','Влагозащита упаковки','Решение использует пропитку вместо покрытия.','П. 1. Восковой состав впитывается в наружные слои бумаги.']
  ]
 }
];
const patentLabel = 'Патентный обзор для ИК2';
const patentDoc = j => getRoom(j).items.find(d => d.patentSummary);
const patentRows = j => patentLibrary[j].findings.map(([area,code,title,holder,priority,status,relation,feature,difference,claim])=>({
 area,number:'DEMO-'+area+'-'+code,title,holder,priority,status,relation,feature,difference,claim
}));
function patentNote(selected) {
 const overview = 'Учебная подборка. Аналогов на проверку: '+selected.length+'. Перед ИК2 сверить формулы и статус в целевых странах.';
 const entries = selected.map(row => [
  row.number+' · '+row.title,
  row.holder+' · '+row.area+' · Приоритет '+row.priority,
  row.status+' · '+row.relation,
  'Совпадение: '+row.feature+'.',
  'Формула (учебный фрагмент): '+row.claim,
  'Что проверить: '+row.difference
 ].join('\n'));
 return [overview,...entries].join('\n\n')
}
function patentPage(){
 const j=roomNumber(),p=projects[j],saved=patentDoc(j),latest=saved&&lastDoc(saved);
 const tools=patentLibrary[j],rows=patentRows(j);
 const selected=new Set(latest?.patentIds||rows.filter(row=>row.relation!=='Альтернативный подход').map(row=>row.number));
 return header('Патентный поиск',p.name+' / Комплексная проверка',link(roomLink(j,'review'),i('folders',18)+'Дата-рум сделки'))+
 `<div class="patent-overview">
 <label>Сделка<select name="patentDeal" id="patentDeal">${optionsFor(projects.map((v,k)=>[k,v.name]),j)}</select></label>
 <div><h2>Что сравниваем</h2><p>${esc(tools.scope)}</p><p class="muted">Поисковые признаки: ${esc(tools.queries)}</p></div>
 </div>
 <div class="spread patent-toolbar"><div><h2>Найденные аналоги</h2><p class="muted">Учебная выдача. Номера, заявители и статусы вымышлены.</p></div>
 <label><span class="visually-hidden">Тип совпадения</span><select name="patentFilter" id="patentFilter"><option value="">Все совпадения</option>${optionsFor(rows.map(row=>[row.number,row.relation]),'')}</select></label>
 </div>
 <div class="patent-results">
 ${rows.map((row,k)=>`<article class="patent-result" data-patent="${row.number}">
 <div class="patent-title">
 ${roomData.viewer?'':`<input type="checkbox" name="patent" value="${k}" aria-label="Включить в обзор: ${esc(row.title)}" ${selected.has(row.number)?'checked':''}>`}
 <div><small>${row.number} · ${row.relation}</small><h3>${row.title}</h3></div>
 <span class="patent-status">${i('file-text',15)}${row.status}</span></div>
 <p class="patent-meta">${row.holder} · Приоритет ${row.priority} · ${row.area}</p>
 <dl class="patent-comparison"><div><dt>Что совпадает</dt><dd>${row.feature}</dd></div><div><dt>Что проверить</dt><dd>${row.difference}</dd></div></dl>
 <details><summary>Посмотреть фрагмент формулы</summary><blockquote>${row.claim}</blockquote></details>
 </article>`).join('')}
 </div>
 <div class="patent-save spread">
 <div><strong>${latest?'В дата-руме сохранена версия '+saved.versions.length:'Патентный обзор для ИК2'}</strong>
 ${roomData.viewer?'':`<p id="patentCount" class="muted" aria-live="polite">В обзор выбрано: ${selected.size}</p>`}
 </div>
 <div class="cluster">
 ${latest?link('room/'+j+'/ic2',i('folders',18)+'Материалы ИК2'):''}
 ${roomData.viewer?'':btn('patentSave',i('archive',18)+'Сохранить для ИК2','btn primary','',selected.size?'':'disabled')}
 </div></div>`
}
function patentSave(){
 if(roomData.viewer)return;
 const j=roomNumber(),room=getRoom(j),rows=patentRows(j);
 const selected=Array.from(document.querySelectorAll('input[name=patent]:checked'),el=>rows[Number(el.value)]);
 if(!selected.length)return;
 let documentRecord=patentDoc(j);
 if(!documentRecord){
  documentRecord={key:room.items.length,stage:'review',name:patentLabel,type:'doc',versions:[],required:false,custom:true,patentSummary:true};
  room.items.push(documentRecord)
 }
 const patentIds=selected.map(row=>row.number);
 const note=patentNote(selected);
 if(lastDoc(documentRecord)?.note!==note){
  documentRecord.versions.push({file:patentLabel,date:roomToday(),note,ok:false,patentIds});
  recordRoom(j,'review','Сохранён патентный обзор для ИК2',patentLabel+' / v'+documentRecord.versions.length)
 }
 go(roomLink(j,'review'));
 notify('Обзор доступен в комплексной проверке и материалах ИК2.')
}
document.addEventListener('change',event=>{
 if(event.target.id==='patentDeal')go('patent/'+event.target.value);
 if(event.target.id==='patentFilter'){
  for(const row of document.querySelectorAll('.patent-result')){
   row.hidden=!!event.target.value&&row.dataset.patent!==event.target.value
  }
 }
 if(event.target.matches('input[name=patent]')){
  const count=document.querySelectorAll('input[name=patent]:checked').length;
  $('#patentCount').textContent='В обзор выбрано: '+count;
  $('[data-action=patentSave]').disabled=!count
 }
});
