'use strict';
const $=s=>document.querySelector(s), root=document.documentElement;
const icons=/*icons*/{};
const esc=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
function i(n,size=20){return `<svg aria-hidden="true" focusable="false" width="${size}" height="${size}" viewBox="0 0 256 256" fill="currentColor">${icons[n]||icons.file}</svg>`}
const brand=`<svg width="33" height="32" viewBox="0 0 36 32" fill="currentColor" aria-hidden="true"><path d="M1 27V12L9 4v23zM13 27V12l8-8v23zM25 27V12l8-8v23z"/><path opacity=".6" d="M9 4l4 4v13l-4-4zm12 0 4 4v13l-4-4z"/></svg>`;
function btn(action,content,cl='btn',label='',attr=''){return `<button type="button" class="${cl}" data-action="${esc(action)}" ${label?`aria-label="${esc(label)}" title="${esc(label)}"`:''} ${attr}>${content}</button>`}
const icon=(act,name,title,extra='')=>btn(act,i(name),'icon '+extra,title);
function read(k,d){try{return JSON.parse(localStorage.getItem('mma.demo.1.'+k))??d}catch{return d}}
function save(k,d){try{localStorage.setItem('mma.demo.1.'+k,JSON.stringify(d))}catch{notify('В браузере нет места. Изменения действуют до закрытия страницы.')}}
const nav=[['home','house','Главная'],['tools','squares-four','Инструменты'],['deals','briefcase','Воронка сделок'],['room','folders','Дата-рум'],['library','books','База знаний'],['radar','broadcast','Радар сигналов'],['history','clock-counter-clockwise','История задач']];
const catalog=[
 ['report','Подготовка отчёта','file-text','teal','Собрать отчёт по документам сделки','Подготовьте отчёт по выбранным документам.'],
 ['pitch','Анализ питч-дека','file-magnifying-glass','red','Проверить продукт, команду и риски','Проверьте обещания в презентации и составьте вопросы основателям.'],
 ['market','Анализ рынка','chart-line-up','blue','Найти покупателей и конкурентов','Кто покупает этот продукт и какие есть альтернативы?'],
 ['radar','Поиск сигналов','broadcast','purple','Найти новые применения технологий','Какие изменения в отрасли стоит проверить?'],
 ['memo','Инвестмемо','notebook','orange','Подготовить записку для комитета','Составьте записку для инвестиционного комитета с рисками и выводами.'],
 ['slides','Презентация','presentation-chart','blue','Собрать слайды по образцу фонда','Соберите слайды к обсуждению проекта.'],
 ['bulletin','Бюллетень фонда','files','purple','Сверить планы и результаты','Какие цели достигнуты и что задерживается?'],
 ['patent','Патентный поиск','file-magnifying-glass','teal','Сравнить технологию с патентными аналогами','Найдите патентные аналоги по технологии сделки.'],
 ['minutes','Протокол встречи','clipboard-text','orange','Зафиксировать решения и поручения','Выпишите решения и поручения по итогам встречи.']
];
const tBy=id=>catalog.find(t=>t[0]===id)||catalog[0];
const projects=[
 {name:'ИонТех',tone:'blue',field:'Химия',product:'Мембраны для очистки лития',stage:'Экспертиза',buyer:'Производители аккумуляторных материалов',alt:'Ионный обмен и осаждение',claim:'Компания указала двух клиентов. Один из них только согласовал испытания мембраны.',proof:'Первый заказчик оплатил образцы. Со вторым согласовали только план испытаний.',ask:'Запросить договор на поставку и результаты испытаний второй линии.',signal:'Переработка аккумуляторов',trend:'Лаборатория проверяет селективные мембраны для извлечения лития из отработанных аккумуляторов.',limit:'срок службы мембраны',team:'Химик-технолог и инженер по разделению растворов'},
 {name:'МикроФлоу',tone:'purple',field:'Микрофлюидика',product:'Микрофлюидные чипы для диагностики',stage:'Скрининг',buyer:'Диагностические лаборатории',alt:'Планшетные тесты и анализаторы с картриджами',claim:'Партнёр запросил тестовые чипы. Объём закупки пока не согласован.',proof:'Лаборатория запросила тестовую партию. Обязательств по закупке нет.',ask:'Сравнить стоимость одного анализа и запросить протокол проверки точности.',signal:'Диагностика на чипе',trend:'Клиники тестируют одноразовые чипы для анализа малых объёмов крови.',limit:'точность на реальных образцах',team:'Инженер по микрофлюидике и специалист по диагностике'},
 {name:'Полимерика',tone:'orange',field:'Новые материалы',product:'Покрытия для бумажной упаковки',stage:'Портфель',buyer:'Производители пищевой упаковки',alt:'Ламинация плёнкой и восковые покрытия',claim:'Покрытие прошло испытание влагой. Испытания при нагреве продолжаются.',proof:'При комнатной температуре образец прошёл тест. Заключения о нагреве пока нет.',ask:'Уточнить сроки испытаний и получить заключение заказчика.',signal:'Барьерные покрытия',trend:'Фабрика ищет замену плёнке на упаковке горячих продуктов.',limit:'прочность после нагрева',team:'Специалист по полимерам и руководитель опытного производства'}
];
const initial=[
 {id:'a',t:'pitch',p:0,title:'Анализ питч-дека ИонТех',when:'Сегодня, 14:32',kind:'file-pdf',color:'red'},
 {id:'b',t:'market',p:1,title:'Рынок микрофлюидики в России',when:'Сегодня, 11:15',kind:'chart-bar',color:'blue'},
 {id:'c',t:'memo',p:2,title:'Меморандум для инвесткомитета',when:'Вчера, 18:40',kind:'file-text',color:'orange',wait:true},
 {id:'d',t:'radar',p:0,title:'Сигналы в переработке лития',when:'Вчера, 16:05',kind:'broadcast',color:'purple'},
 {id:'e',t:'slides',p:2,title:'Материалы к встрече с партнёрами',when:'11 декабря',kind:'presentation-chart',color:'teal'}];
const models=['Nanbeige 4.3','Qwen 27B','Облачная модель'];
let tasks=read('tasks',initial),prefs=read('prefs',{model:0,perTool:{},formats:{},read:false}),pins=read('pins',[0,1,2]),saved=read('saved',[]);
let route='home',id='',filter='',draft={text:'',p:null,tool:'',files:[],model:prefs.model},active='',popupAnchor,toastTimer,prevFocus,fileHandler;
const taskBy=x=>tasks.find(t=>t.id===x);
const selectedTask=()=>taskBy(id);
const getMode=()=>root.dataset.mode;
root.dataset.mode=read('mode','light');
root.classList.toggle('fold',read('fold',false));
const mobile=()=>matchMedia('(max-width:60rem)').matches;
const modeWord=()=>getMode()==='light'?'Тёмная тема':'Светлая тема';
function sidebar(){
 $('#side').innerHTML=`<div class="brand spread"><a aria-label="MacroMind, главная" href="#home" class="logo">${brand}MacroMind</a>${icon('fold','sidebar-simple','Свернуть или раскрыть меню')}</div>
 ${btn('new',i('plus',19)+'<span>Новая задача</span>','btn primary new','Новая задача')}
 <nav aria-label="Основное меню">${nav.map(([r,n,l])=>`<a href="#${r}" title="${l}" aria-label="${l}" class="navitem ${r===route?'active':''}" ${r===route?'aria-current="page"':''}>${i(n,21)}<span>${l}</span>${r==='radar'?'<span class="count">3</span>':''}</a>`).join('')}</nav>
 <div class="pinned"><div class="rule"></div><div class="sidehead spread"><span>Закреплённые сделки</span>${icon('pins','plus','Настроить закреплённые сделки')}</div>
 ${pins.map(j=>`<a href="#deal/${j}" class="navitem ${route==='deal'&&Number(id)===j?'active':''}" title="${projects[j].name}" aria-label="${projects[j].name}"><span class="folder ${projects[j].tone}">${i('folder-simple-duotone',21)}</span><span>${projects[j].name}</span></a>`).join('')}</div>
 <div class="sidefoot">
 ${btn('theme',i('moon',21)+'<span>Тёмная тема</span><span class="toggle"></span>','navitem',modeWord(),`role="switch" aria-checked="${getMode()==='dark'}"`)}
 <a href="#settings" title="Настройки" aria-label="Настройки" class="navitem ${route==='settings'?'active':''}">${i('gear-six',21)}<span>Настройки</span></a>
 <div class="rule"></div>
 ${btn('profile','<span class="avatar">АВ</span><span class="grow">Анна Волкова<span class="sub">Аналитик</span></span>'+i('dots-three',20),'user','Профиль аналитика')}
 </div>`
}
function bar(){
 const title=nav.find(n=>n[0]===route)?.[2]||({patent:'Патентный поиск',report:'Подготовка отчёта',settings:'Настройки',deal:projects[id]?.name,task:'Результат задачи'})[route]||'Главная';
 document.title=title+' — MacroMind';
 $('#bar').innerHTML=`<div class="cluster">${btn('fold',i('list',22),'icon','Открыть меню','id="drawer"')}
 ${btn('fund',i('buildings')+'Фонд «Горизонт»'+i('caret-down',14),'soft fund','О фонде')}
 <span class="breadcrumb">${i('caret-right',13)}</span><span class="topname">${esc(title)}</span></div>
 <div class="cluster">${btn('search',i('magnifying-glass',20)+'<span class="searchtext">Поиск</span> <kbd>Ctrl K</kbd>','soft','Поиск по рабочему пространству')}<span class="vline"></span>
 ${icon('alerts','bell','Уведомления',prefs.read?'':'unread')}</div>`
}
function field(){
 const canvas=$('#field');if(!canvas)return;
 const W=canvas.clientWidth,H=canvas.clientHeight,k=Math.min(3,Math.max(2,devicePixelRatio));
 canvas.width=W*k;canvas.height=H*k;
 const g=canvas.getContext('2d');g.scale(k,k);
 g.fillStyle=getComputedStyle(root).getPropertyValue('--wave').trim();
 const small=matchMedia('(max-width:46rem)').matches;
 const f=(t,m,s)=>Math.exp(-((t-m)**2)/s);
 for(let row=0;row<64;row++){
  let b=row/63;
  for(let col=0;col<183;col++){
   let a=col/182,x=a+.044*Math.sin(6*b+5*a)*Math.sin(Math.PI*a);
   let y=.69+.39*b-.20*f(a,.35+b*.12,.028)-.52*f(a,.715+.15*b,.017+.009*b)
     +.081*Math.sin(12*a+4*b)+.098*Math.cos(8*a-4*b)+.031*Math.sin(20*a+4*b);
   let edge=Math.min(1,a*3.6,(1-a)*6)*Math.pow(Math.sin(Math.PI*b),.37);
   g.globalAlpha=edge*(.26+.54*f(b,.2,.04))*(small?.66:1);
   let r=(.8+.45*f(b,.19,.04))*(small?.61:.84);
   g.beginPath();g.arc(x*W,y*H,r,0,Math.PI*2);g.fill();
  }
 }
}
function compose(){
 let p=draft.p;
 return `<div class="compose" id="compose">
 <div>${draft.tool?btn('clearTool',i(tBy(draft.tool)[2],17)+tBy(draft.tool)[1]+i('x',14),'chip','Убрать инструмент'):''}
 ${draft.files.map((file,j)=>btn('removeFile:'+j,i('file',16)+esc(file)+i('x',14),'chip','Убрать вложение')).join('')}</div>
 <textarea name="prompt" id="question" autocomplete="off" rows="2" placeholder="${draft.tool?tBy(draft.tool)[5]:'Задайте вопрос, опишите задачу или прикрепите файл…'}" aria-label="Задача аналитика">${esc(draft.text)}</textarea>
 <div class="spread">
 <div class="cluster">${btn('attach',i('paperclip',20),'btn attach','Прикрепить файл')}
 ${btn('context',i(p===null?'stack':'folder-simple',18)+'<span class="contexttext">'+(p===null?'Контекст':projects[p].name)+'</span>'+i('caret-down',13),'btn','Выбрать контекст задачи')}
 </div><div class="cluster">${btn('model',i(draft.model===2?'cloud':'cpu',18)+models[draft.model]+i('caret-down',13),'soft model','Выбрать модель')}
 ${btn('send',i('paper-plane-tilt',21),'btn primary send','Выполнить задачу')}</div></div></div>`
}
function refreshComposer(focus=false){if(!$('#compose'))return;$('#compose').outerHTML=compose();sizePrompt();if(focus)$('#question').focus()}
function sizePrompt(){const q=$('#question');if(q){q.style.height='auto';q.style.height=q.scrollHeight+'px'}}
const more=(label,to)=>`<a class="more" href="#${to}">${label}${i('caret-right',15)}</a>`;
function toolgrid(ts,all=false){return `<div class="toolgrid">${ts.map(([t,l,n,c,info])=>`<div class="tool"><span class="${c}">${i(n+'-duotone',32)}</span>${btn('tool:'+t,l,'')}${all?`<span class="sub">${info}</span>`:''}</div>`).join('')}</div>`}
function tasklist(arr){
 if(!arr.length)return empty('Нет подходящих задач','Сбросить фильтр','reset');
 return arr.map(obj=>{
 const t=tBy(obj.t);
 return `<div class="taskrow"><a href="#task/${obj.id}">
 <span class="row"><span class="filemark ${obj.color||t[3]}">${i((obj.kind||t[2])+'-duotone',28)}</span><span class="ellipsis">${esc(obj.title)}</span></span>
 <span class="project ellipsis">${projects[obj.p]?.name||'Фонд'}</span>
 ${obj.wait?`<span class="status wait">${i('clock',15)}На проверке</span>`:`<span class="status">${i('check-circle',15)}Готово</span>`}
 <span class="date muted">${esc(obj.when)}</span></a>
 ${icon('options:'+obj.id,'dots-three','Действия с задачей «'+obj.title+'»','more')}</div>`
 }).join('')
}
function home(){return `<div class="titlearea"><canvas id="field" aria-hidden="true"></canvas><h1>Что исследуем сегодня?</h1></div>
 ${compose()}
 <section class="section"><div class="spread sectitle"><h2>Инструменты</h2>${more('Все инструменты','tools')}</div>${toolgrid(catalog.slice(0,5))}</section>
 <section class="section history"><div class="spread sectitle"><h2>Последние задачи</h2>${more('Вся история','history')}</div>${tasklist(tasks.slice(0,4))}</section>`}
function render(){
 hidePopup();closeDrawer();if($('#modal').open)$('#modal').close();
 [route,id='',filter='']=(location.hash.slice(1)||'home').split('/');
 let view={home,room:roomPage,patent:patentPage,tools:toolsPage,report:builderPage,history:historyPage,radar,deal,deals,settings,library,task:taskPage};
 if(!Object.hasOwn(view,route)){route='home';id=''}
 if(route!=='report')reportPrompt=null;
 sidebar();bar();const main=$('#main');main.className=route;
 main.innerHTML=view[route]();field();sizePrompt();window.scrollTo(0,0);
}
function closeDrawer(){root.classList.remove('drawer');$('#shade').hidden=true;$('#work').inert=false}
function hidePopup(){const node=$('#popup');node.hidden=true;node.innerHTML=''}
function notify(message){clearTimeout(toastTimer);$('#toast').textContent=message;toastTimer=setTimeout(()=>$('#toast').textContent='',3500)}
function go(to){if(location.hash==='#'+to)render();else location.hash=to}
function action(a,b,el){
 if(/^dr[A-Z]/.test(a)){roomAction(a,b);return}
 switch(a){
 case 'patentSave':patentSave();break;
 case 'fold':
  if(mobile()){if(root.classList.contains('drawer'))closeDrawer();else{root.classList.add('drawer');$('#shade').hidden=false;$('#work').inert=true;$('#side .brand button').focus()}}
  else {root.classList.toggle('fold');save('fold',root.classList.contains('fold'));field()}break;
 case 'theme':root.dataset.mode=getMode()==='light'?'dark':'light';save('mode',getMode());sidebar();field();if(route==='settings')render();break;
 case 'new':draft={text:'',p:null,tool:'',files:[],model:prefs.model};start();break;
 default:extraAction(a,b,el);
 }
}
function start(){go('home');setTimeout(()=>{refreshComposer(true);window.scrollTo(0,0)},32)}
document.addEventListener('click',e=>{
 const el=e.target.closest('[data-action]');if(e.target.id==='shade')closeDrawer();
 if(!e.target.closest('#popup')||el)hidePopup();
 if(!el)return;
 const [a,b]=el.dataset.action.split(':');action(a,b,el)
})
window.addEventListener('resize',()=>{field();hidePopup();if(!mobile())closeDrawer()});
window.addEventListener('hashchange',render);
/*extra*/
render();
