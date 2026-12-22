const link=(route,label,cl='btn')=>`<a class="${cl}" href="#${route}">${label}</a>`;
const header=(title,desc,actions='')=>`<div class="pagehead spread"><div><h1>${esc(title)}</h1>${desc?`<p class="muted">${esc(desc)}</p>`:''}</div>${actions?`<div class="cluster">${actions}</div>`:''}</div>`;
const empty=(title,label,act)=>`<div class="empty">${i('magnifying-glass',30)}<p>${esc(title)}</p>${btn(act,label)}</div>`;
const tabs=(base,arr,sel)=>`<div class="tabs">${arr.map(([k,label])=>link(base+k,esc(label),sel===k?'current':'')).join('')}</div>`;
const nextId=()=>Date.now().toString(36);
const folder=j=>`<span class="${projects[j].tone}">${i('folder-simple-duotone',24)}</span>`;
const demoText='Демонстрационные данные. Все проекты и документы вымышлены.';
function docs(j){
 const p=projects[j];
 return [
  ['Питч-дек «'+p.name+'»','Слайд 4','Продукт и команда',p.product+'. '+p.team+'.'],
  ['Протокол встречи','Страница 2','Статус проверки',p.proof],
  ['Обзор отрасли','Страница 6','Спрос и альтернативы',p.buyer+'. Среди альтернатив мы изучаем следующие решения. '+p.alt+'.'],
  ['Обзор исследований','Страница 3','Применение технологии',p.trend],
  ['Карточка проекта','Анкета','Вопрос для проверки','Ключевое ограничение, которое обсуждали с технологом, — '+p.limit+'. '+p.ask],
  ['Выписка из реестра','Страница 1','Регистрационные данные','ООО «'+p.name+'». В учебной выписке нет сведений о правах на технологию.']
 ]
}
const globalDocs=[
 ['Регламент проверки сделок','Пункт 3','Оценка спроса','Отмечайте оплату только при наличии подтверждения. Согласие на испытания подтверждает интерес заказчика.'],
 ['Шаблон инвестмемо','Разделы записки','Порядок разделов','Сначала опишите продукт и клиента. Укажите основания для выводов, главный риск и следующий шаг.'],
 ['Методика поиска сигналов','Пункт 2','Проверка гипотезы','Сопоставьте сведения об исследованиях с потребностями заказчиков. Проверьте интерес на интервью с покупателем.']
];
const docRow=(j,k)=>{const d=j==='g'?globalDocs[k]:docs(j)[k];return btn('source:'+j+'-'+k,`<span class="${k===0?'red':'blue'}">${i(k===0?'file-pdf-duotone':'file-text-duotone',28)}</span><span class="grow">${esc(d[0])}<small class="sub">${esc(d[2])}</small></span><span class="muted">${d[1]}</span>${i('caret-right',16)}`,'docrow')};
function library(){
 if(id!==''&&projects[Number(id)])return roomSummary(Number(id));
 return header('База знаний','Регламенты, методики и образцы для всей команды фонда.',link('room',i('folders',18)+'Дата-рум сделок'))+
 globalDocs.map((_,k)=>docRow('g',k)).join('')+
 `<div class="note">${i('info')}<p>Материалы отдельных компаний находятся в дата-руме. ${demoText}</p></div>`
}
function toolsPage(){
 return header('Инструменты','Выберите задачу или настройте модель и образец для каждого инструмента.',link('settings',i('sliders-horizontal')+'Настроить'))+toolgrid(catalog,true)+
 `<div class="note">${i('flask')}<p>Для обсуждения доступны примеры результатов. Макет не отправляет документы в модель.</p></div>`
}
function deals(){
 const stage=id||'all';
 const found=projects.map((p,j)=>[p,j]).filter(([p,j])=>stage==='all'||stage==='s'+j);
 return header('Воронка сделок','Откройте проект, чтобы посмотреть документы, риски и результаты проверки.',btn('tool:pitch',i('plus')+'Анализ питч-дека','btn primary'))+
 tabs('deals/',[['all','Все сделки'],...projects.map((p,j)=>['s'+j,p.stage])],stage)+
 (found.length?found.map(([p,j])=>`<div class="dealrow">${link('deal/'+j,folder(j)+`<span class="grow"><strong class="deal-label">${p.name}</strong><span class="sub">${p.product}</span></span><span class="muted">${p.stage}</span>`,'grow')}
 ${icon('pin:'+j,pins.includes(j)?'push-pin-fill':'push-pin',pins.includes(j)?'Открепить сделку':'Закрепить сделку',pins.includes(j)?'teal':'')}</div>`).join(''):empty('Подходящих сделок нет','Все сделки','reset'))
}
function deal(){
 if(!projects[id])return missing();
 const j=Number(id),p=projects[j],a=filter||'overview';
 let content=`<div class="dealSummary"><h2>${p.product}</h2><p>${p.claim} ${cite(j,1)}</p><h3>Кому продают</h3><p>${p.buyer}. ${cite(j,2)}</p>
 <h3>Что проверить</h3><p>${p.ask} ${cite(j,4)}</p>
 <div class="cluster">${btn('direct:market-'+j,i('chart-line-up')+'Исследовать рынок')+link('radar/'+j,i('broadcast')+'Найти применения')+btn('direct:memo-'+j,i('notebook')+'Собрать мемо')}</div></div>`;
 if(a==='docs')content=roomSummary(j);
 if(a==='review')content=`<div class="sectitle spread"><div><h2>Технология и интеллектуальная собственность</h2><p class="muted">Сравнение с опубликованными решениями и вопросы для ИК2.</p></div>${link('patent/'+j,i('file-magnifying-glass',18)+'Патентный поиск','btn primary')}</div>${roomSummary(j)}`;
 if(a==='tasks')content=tasklist(tasks.filter(t=>t.p===j));
 if(a==='risk')content=`<div class="dealSummary"><h2>Проверка технологии</h2><p>Требует проверки ${p.limit}. ${cite(j,4)}</p><h2>Подтверждение спроса</h2><p>${p.claim} ${cite(j,1)}</p><h3>Следующий шаг</h3><p>${p.ask}</p></div>`;
 return header(p.name,p.stage+' / '+p.field,link('room/'+j,i('folders',18)+'Дата-рум')+link('report/'+j,i('file-text',18)+'Подготовить отчёт')+btn('ask:'+j,i('chat-circle-dots')+'Задать вопрос','btn primary'))+tabs('deal/'+j+'/',[['overview','Сводка'],['docs','Документы / Дата-рум'],['review','Комплексная проверка'],['risk','Риски'],['tasks','Задачи']],a)+content
}
function radar(){
 const j=projects[id]?Number(id):null;
 const list=projects.map((p,k)=>[p,k]).filter(([p,k])=>j===null?(id!=='saved'||saved.includes(k)):j===k);
 return header('Радар сигналов',j===null?'Новые применения технологий и возможные покупатели.':projects[j].name+' / Поиск применений для продукта',btn('radarContext',i('funnel')+(j===null?'Выбрать сделку':projects[j].name)+i('caret-down',14)))+
 tabs('radar/',[['all','Все сигналы'],['saved','Сохранённые ('+saved.length+')'],...(j!==null?[[id,'По продукту']]:[])],id||'all')+
 (list.length?list.map(([p,k])=>`<section class="signal">
 <div class="spread"><h2>${p.signal}</h2>${icon('bookmark:'+k,saved.includes(k)?'bookmark-fill':'bookmark',saved.includes(k)?'Убрать из сохранённых':'Сохранить сигнал',saved.includes(k)?'teal':'')}</div>
 <p>${p.trend} ${cite(k,3)}</p>
 <p><b>Гипотеза для ${p.name}.</b> ${p.product} могут заинтересовать сегмент «${p.buyer.toLowerCase()}». ${cite(k,2)}</p>
 <div class="cluster">${btn('direct:radar-'+k,'Проверить гипотезу')+link('deal/'+k,folder(k)+p.name,'soft')}</div></section>`).join(''):empty('Вы пока не сохранили сигналы','Все сигналы','reset'))+
 `<div class="note">${i('flask')}<p>Учебная подборка. Поиск по научным публикациям и сайтам не подключён.</p></div>`
}
function historyPage(){
 const state=id||'all',list=tasks.filter(t=>state==='all'||(state==='review'?t.wait:!t.wait));
 return header('История задач','Откройте результат, чтобы проверить источники и внести правки.',btn('new',i('plus')+'Новая задача','btn primary'))+tabs('history/',[['all','Все'],['review','На проверке'],['done','Готово']],state)+tasklist(list)
}
function settings(){return header('Настройки','Параметры макета сохраняются в этом браузере.')+
 `<h2>Рабочее пространство</h2>
 <div class="pref spread"><span>Оформление</span>${btn('theme',i(getMode()==='light'?'moon':'sun')+modeWord())}</div>
 <div class="pref spread"><span>Модель по умолчанию</span>${btn('prefmodel:all',models[prefs.model]+i('caret-down',14))}</div>
 <div class="sectitle section"><h2>Модели и образцы</h2></div>
 ${catalog.filter(([t])=>t!=='patent').map(([t,l,n,c])=>`<div class="pref spread"><span class="row"><span class="${c}">${i(n+'-duotone',24)}</span>${l}</span><div class="cluster">${btn('prefmodel:'+t,models[prefs.perTool[t]??prefs.model]+i('caret-down',14),'soft')}
 ${btn('format:'+t,i('file-text',18)+esc(prefs.formats[t]?.name||'Образец фонда'),'btn format')}</div></div>`).join('')}
 <div class="note">${i('info')}<p>В макете можно запомнить название образца и порядок разделов. Содержимое файлов не загружается. Подключение моделей имитируется.</p></div>`
}
