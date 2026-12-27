import {selectedFund,managesFunds} from '../api/fundScope.js';
import {projectBase,projectRequest} from '../api/documents.js';
import {stages} from './deals.js';
import {attachSources,sourcePicker} from './sourceUpload.js';
import '../committee.css';

const esc=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const lines=s=>s.split('\n').map(x=>x.trim()).filter(Boolean);
const date=t=>t?t.slice(0,10).split('-').reverse().join('.')+' в '+t.slice(11,16):'Срок требует проверки';
const options=(items,selected)=>Object.entries(items).map(([v,n])=>
  `<option value="${esc(v)}" ${v===selected?'selected':''}>${esc(n)}</option>`).join('');
const text=(name,title,value='',required=true)=>`<label>${title}<input name="${name}" maxlength="180" value="${esc(value)}" ${required?'required':''}></label>`;
const box=(name,title,value='',attrs='')=>`<label>${title}<textarea name="${name}" ${attrs}>${esc(value)}</textarea></label>`;
const submit=title=>`<div><button class="btn primary" type="submit">${title}</button></div><p role="status"></p>`;
const hint=message=>`<p class="muted">${esc(message)}</p>`;
export function guessRole(name){
  const n=name.toLowerCase();
  return [/перенос|продлен/,/бюллет/,/протокол/,/уведомлен/,/рассыл|письм|уважаем/,/договор|гаранти/,/записк/]
    .map((r,i)=>r.test(n)?['shift','ballot','minutes','notice','mail','contract','memo'][i]:null).find(Boolean)||'other';
}

export async function openCommittee(page,deal,tab){
  const prefix='/deals/'+deal.id, base=prefix+'/committee';
  const request=(path='',body)=>projectRequest('',base+path,body?'POST':'GET',body);
  const home='#room/'+deal.id+'/prepare-meetings';
  const tail=tab.slice('prepare-meetings-'.length);
  const {profile,meetings,roles,actions}=await request();
  const el=q=>page.querySelector(q);
  const link=(id,label)=>`<a href="${home}-${id}">${esc(label)}</a>`;
  const back=`<a class="fd-return" href="${home}">Все заседания</a>`;
  page.classList.add('cm');
  function bind(fn){
    const form=el('form'),status=el('[role=status]:not([data-upload-status])'),btn=el('[type=submit]');
    form.onsubmit=async e=>{
      e.preventDefault();
      if(btn.disabled)return;
      btn.disabled=true;status.textContent='Проверяю данные…';
      try{
        const id=await fn(Object.fromEntries(new FormData(form)));
        if(page.isConnected)location.hash=home+(id?'-'+id:'');
      }catch(err){
        status.textContent=err.message;
        btn.disabled=false;
      }
    };
  }
  function index(){
    function earlierWarning(m){
      const previous=meetings.find(o=>o.series===m.series&&o.edition<m.edition&&o.available&&o.conflicts);
      return previous?`<span class="sub">Редакция ${previous.edition}. Расхождений ${previous.conflicts}</span>`:'';
    }
    const latest=meetings.filter((m,i)=>meetings.findIndex(x=>x.series===m.series)===i);
    page.innerHTML=`<div class="spread"><a class="fd-return" href="#room/${deal.id}">← ${esc(deal.name)}</a>
      ${profile&&(!selectedFund||managesFunds())?link('profile','Профиль фонда'):''}</div>
      <h1>Заседания комитета</h1>
      ${profile?hint(profile.name+' / '+profile.committee):hint('Укажите фонд и участников. Эти сведения пригодятся для следующих заседаний.')}
      <div class="fd-group"><a class="btn primary" href="${home}-${profile?'new':'profile'}">${profile?'Подготовить заседание':'Настроить профиль фонда'}</a></div>
      <section class="fd-group">${latest.map(m=>m.available?
        `<a class="fd-item" href="${home}-${m.id}"><span><strong>№ ${m.number}. ${esc(m.purpose)}</strong>
        <span class="sub">${esc(actions[m.action])}. Редакция ${m.edition}. ${date(m.deadline)}</span>${earlierWarning(m)}</span>
        <span class="muted">${m.conflicts?'Расхождений '+m.conflicts:'Черновик'}</span></a>`:hint(m.purpose)).join('')}</section>
      ${hint('Здесь готовятся черновики для проверки. Письма остаются в MMA.')}`;
  }
  function settings(){
    if(selectedFund){
      location.replace(managesFunds()?'#settings/funds/'+selectedFund:home);
      return;
    }
    profileForm(page,{profile,back,save:async data=>{
      await request('/profile',data);
      if(page.isConnected)location.hash=home;
    }});
  }
  function edit(prev){
    const d=prev?.input||{},chosen=new Map((prev?.files||[]).map(f=>[f.id,{id:f.id,role:f.role,link:f.link}]));
    page.innerHTML=back+`<h1>${prev?'Новая редакция':'Подготовить заседание'}</h1>
      ${hint(profile.name+' / '+deal.name+'. Участников '+profile.members.length+'.')}
      <form class="fd-form">
      <div class="cm-pair"><label>Номер заседания<input required name="number" inputmode="numeric" pattern="[1-9][0-9]{0,7}" value="${esc(d.number)}" ${prev?'readonly':''}></label>
      <label>Тип письма<select name="action">${options(actions,prev?'update':'call')}</select></label></div>
      ${text('purpose','Вопрос для рассмотрения',d.purpose)}
      <label>Срок приёма голосов (${esc(profile.zone)})<input type="datetime-local" name="deadline" value="${esc(d.deadline)}"></label>
      ${box('reason','Основание или описание изменений','','maxlength="2000"')}
      <section class="fd-part" data-pool><h2>Материалы заседания</h2>
      ${sourcePicker(stages[deal.stage])}
      ${hint('Укажите роль каждого файла. Для сравнения редакций выберите по одному файлу каждой роли. Автосверка доступна для Word.')}
      <div data-files></div>
      <label>Ссылка на материалы для участников<input name="url" type="url" pattern="https://.+" value="${esc(d.url)}" placeholder="https://" maxlength="1200"></label>
      ${hint('В письмо войдут названия только тех материалов, для которых отмечено «По ссылке». Проверьте права на папку.')}</section>
      ${box('agenda','Повестка. Каждый вопрос с новой строки',(d.agenda||[]).join('\n'),'rows="4"')}
      ${hint('Оставьте срок и повестку пустыми, чтобы подобрать их из документов.')}
      <div data-motions></div>
      <label><input type="checkbox" name="opinion" ${d.opinion===false?'':'checked'}> Добавить бланк особого мнения</label>
      ${submit('Проверить и собрать черновик')}</form>`;
    const pool=el('[data-files]'),agenda=el('[name=agenda]'),motions=el('[data-motions]');
    function renderMotions(){
      const values=new Map([...motions.querySelectorAll('textarea')].map(t=>[t.dataset.key,t.value]));
      motions.innerHTML=lines(agenda.value).slice(0,20).map((q,i)=>{
        const j=d.agenda?.indexOf(q);
        return box('motion'+i,'Проект решения по вопросу '+(i+1),values.get(q)??d.motions?.[j]??'',
         `maxlength="12000" data-key="${esc(q)}"`);
      }).join('');
    }
    agenda.onchange=renderMotions; renderMotions();
    function list(){
      pool.innerHTML=deal.files.map(f=>{
        const opt=chosen.get(f.id);
        return `<div class="cm-file" data-id="${f.id}">
          <label><input type="checkbox" data-use ${opt?'checked':''}> ${esc(f.name)} <span class="muted">(версия ${f.version})</span></label>
          <div class="cluster" ${opt?'':'hidden'}><select data-role aria-label="Роль файла ${esc(f.name)}">${options(roles,opt?.role||guessRole(f.name))}</select>
          <label><input type="checkbox" data-link ${opt?.link?'checked':''}> По ссылке</label></div></div>`;
      }).join('');
    }
    list();
    pool.onchange=e=>{
      const row=e.target.closest('[data-id]'),id=row.dataset.id,on=row.querySelector('[data-use]').checked;
      row.querySelector('.cluster').hidden=!on;
      if(on)chosen.set(id,{id,role:row.querySelector('select').value,link:row.querySelector('[data-link]').checked});
      else chosen.delete(id);
    };
    attachSources(el('[data-pool]'),deal,()=>[],f=>{chosen.set(f.id,{id:f.id,role:guessRole(f.name),link:false});list()});
    bind(async fields=>{
      const {number,action,purpose,deadline,reason,url,opinion}=fields;
      const questions=lines(agenda.value);
      if(questions.length>20||questions.some(s=>s.length>1600))throw Error('Допустимо до 20 вопросов по 1 600 знаков.');
      if(chosen.size>60)throw Error('Выберите до 60 материалов.');
      const result=await request('',{number,action,purpose,deadline,reason,url,opinion:!!opinion,
        agenda:questions,motions:questions.map((q,i)=>fields['motion'+i]||''),previous:prev?.id||null,
        files:[...chosen.values()],revision:deal.revision,profile_version:profile.version});
      return result.id;
    });
  }
  if(!tail)return index();
  if(tail==='profile'||!profile)return settings();
  if(tail==='new')return edit();
  const update=tail.startsWith('edit-'),uid=update?tail.slice(5):tail;
  if(!/^[a-f0-9-]{36}$/.test(uid))throw Error('Проверьте ссылку на заседание.');
  const result=await request('/'+uid);
  if(update)return edit(result);
  draw(page,deal,result,{home,meetings,base,prefix,back,actions,roles,link});
}
function draw(page,deal,s,{home,meetings,base,prefix,back,actions,roles,link}){
  const d=s.input,p=s.profile,mail=s.letter;
  const versions=meetings.filter(m=>m.series===s.series);
  const files=new Map([...s.prior_files,...s.files].map(f=>[f.id,f]));
  const source=(id,n,label)=>{
    const f=files.get(id);
    return `<a href="${projectBase+prefix}/files/${id}" title="${esc(f.name)}">${esc(label||f.name)}${n?', абзац '+n:''}</a>`;
  };
  const notices=s.conflicts.map(msg=>{
    const f=s.files.find(t=>msg.startsWith(t.name));
    return `<li>${esc(msg)} ${f?source(f.id,null,'Открыть файл'):''}</li>`;
  }).join('');
  const deadlines=s.files.flatMap(f=>(s.evidence[f.id]?.deadlines||[]).map(t=>
    `<p>${date(t.value)}, ${source(f.id,t.at,roles[f.role])}</p>`)).join('');
  const rubles=values=>values.map(v=>BigInt(v).toLocaleString('ru-RU')+' ₽').join(', ');
  const revisions=new Map();
  for(const v of s.changes){
    for(const i of v.items||[]){
      if(i.removed.length!==1||i.added.length!==1)continue;
      const label=rubles(i.removed)+' → '+rubles(i.added);
      if(!revisions.has(label))revisions.set(label,new Set());
      revisions.get(label).add(v.role);
    }
  }
  const repeated=[...revisions].filter(([,roles])=>roles.size>1).map(([label,roles])=>
    `<p><b>${label}</b></p>${hint('Сумма изменилась в нескольких документах. '+[...roles].join(', ')+'.')}`).join('');
  const hasEvidence=Object.values(s.evidence).some(e=>e.numbers.length||e.deadlines.length||e.agenda.length);
  const change=v=>{
    if(v.single)return `<p>${esc(v.action)}. ${source(v.single)}</p>`;
    const important=v.items.filter(i=>i.tags.includes('Сумма')||i.tags.includes('Отрицание'));
    const excerpt=(id,n,t)=>t?`<div>${source(id,n,'Источник')}<p>${esc(t)}</p></div>`:hint('Фрагмента нет');
    return `<details class="cm-diff" ${important.length&&v.count<=3?'open':''}>
      <summary>${esc(v.role)}. Изменений ${v.count}${important.length?' (проверьте условия)':''}</summary>
      <p>${source(v.before)} → ${source(v.after)}</p>
      ${v.items.map(item=>`<section class="cm-delta"><strong>${esc(item.tags.join(', '))}</strong>
        ${item.removed.length&&item.added.length?`<p><b>${rubles(item.removed)} → ${rubles(item.added)}</b></p>`:''}
        <div class="cm-columns"><div><b>Было</b>${excerpt(v.before,item.old_at,item.old)}</div>
        <div><b>Стало</b>${excerpt(v.after,item.new_at,item.new)}</div></div>
        ${item.check.map(t=>`<p>Сверьте прежнюю сумму ${BigInt(t.value).toLocaleString('ru-RU')} ₽ в документе ${source(t.id,t.at)}.</p>`).join('')}</section>`).join('')}
      ${v.count>v.items.length?hint('Показаны первые '+v.items.length+' изменений с приоритетом сумм, отрицаний и дат.'):''}</details>`;
  };
  const latest=versions[0];
  const editLink=latest.id===s.id?`<a class="btn" href="${home}-edit-${s.id}">Новая редакция</a>`:link(latest.id,'Последняя редакция');
  page.innerHTML=`<div class="spread">${back}${editLink}</div>
    <h1>Заседание № ${d.number}</h1><p>${esc(d.purpose)}</p>
    ${hint(s.deal_name+'. '+actions[d.action]+'. Редакция '+s.edition+'.')}
    <div class="cm-revisions">${versions.length>1?versions.map(m=>m.id===s.id?
      `<b>Редакция ${m.edition}</b>`:m.available?link(m.id,'Редакция '+m.edition):hint('Редакция недоступна')).join(''):''}</div>
    <section class="fd-group cm-check"><h2>Проверка материалов</h2>
      ${notices?`<ul>${notices}</ul>`:hint(hasEvidence?'В распознанных реквизитах расхождений не найдено. Проверьте комплект перед использованием.':'Реквизитов для сверки пока нет. Проверьте материалы заседания.')}
      ${deadlines}
      ${s.notes.length?`<details><summary>Что уточнить (${s.notes.length})</summary><ul>${s.notes.map(m=>`<li>${esc(m)}</li>`).join('')}</ul></details>`:''}
    </section>
    ${s.changes.length?`<section class="fd-group"><h2>Сравнение редакций</h2>
      ${hint('Сравнили текст Word с предыдущей редакцией. Номера относятся к непустым абзацам, включая таблицы.')}
      ${repeated}${s.changes.map(change).join('')}</section>`:''}
    <section class="fd-group"><h2>Повестка</h2>
      <p>${date(s.deadline)}. ${esc(p.zone)}</p>
      ${s.agenda.length?`<ol>${s.agenda.map((t,i)=>`<li>${esc(t)}${d.motions[i]?hint(d.motions[i]):''}</li>`).join('')}</ol>`:hint('Вопросы не указаны.')}
      <details><summary>Материалы заседания (${s.files.length})</summary>${s.files.map(f=>`<p>${source(f.id)}. ${esc(roles[f.role])}. Версия ${f.version}${f.link?' по ссылке':''}</p>
         ${s.evidence[f.id]?.agenda?.map(t=>hint('Абзац '+t.at+'. '+t.value)).join('')||''}`).join('')}</details>
    </section>
    <section class="fd-group"><h2>Черновик письма</h2>
      ${hint('Письмо не отправляется. Выберите для каждого участника его бюллетень.')}
      <details><summary>Кому (${p.members.length}) и копия (${p.cc.length})</summary>
      ${p.members.map((m,i)=>`<p>Бюллетень ${i+1}. ${esc(m.name)}, ${esc(m.email||'адрес не указан')}</p>`).join('')}
      ${p.cc.length?`<p>Копия, ${esc(p.cc.join(', '))}</p>`:''}</details>
      <div class="cm-letter"><b>${esc(mail.subject)}</b><p>${esc(mail.text)}</p></div>
      <div class="cluster"><button type="button" class="btn" data-copy>Скопировать черновик</button>
      <a class="btn primary" href="${projectBase+base}/${s.id}/bundle">Скачать черновики</a></div>
      <p role="status"></p>
      ${hint('Архив для внутренней проверки содержит письмо, уведомление, проект протокола и все именные бланки. Исходные материалы в архив не входят.')}
      ${hint('Профиль «'+p.name+'», версия '+p.version+'. Документы созданы по общей форме MMA.')}
    </section>`;
  page.querySelector('[data-copy]').onclick=async()=>{
    const status=page.querySelector('[role=status]');
    try{
      await navigator.clipboard.writeText('Черновик для проверки\n'+mail.subject+'\n\n'+mail.text);
      status.textContent='Тема и текст скопированы.';
    }catch{status.textContent='Браузер ограничил копирование. Выделите текст письма вручную.'}
  };
}

export function profileForm(page,{profile,back,accounts,save}){
  const p=profile||{};
  const named=Array.isArray(accounts);
  const title=named&&!profile?'Добавить фонд':'Профиль фонда';
  page.classList.add('cm','fund-docs');
  page.innerHTML=back+`<h1>${title}</h1>
    ${hint(named?'Состав комитета и текст письма действуют только в этом фонде. Прежние редакции сохранятся.':'Настройки общие для сделок без привязки. Сохранённые редакции останутся без изменений.')}
    <form class="fd-form">
      <div class="fd-pair">${text('name','Название фонда',p.name)}${text('committee','Название комитета',p.committee||'Инвестиционный комитет')}</div>
      <div class="fd-pair">${text('mode','Форма заседания',p.mode||'Заочное голосование')}
      <label>Часовой пояс<input name="zone" list="cm-zones" required value="${esc(p.zone||'Europe/Moscow')}"></label></div>
      <datalist id="cm-zones">${['Europe/Moscow','Europe/Kaliningrad','Europe/Samara','Asia/Yekaterinburg','Asia/Novosibirsk','Asia/Vladivostok','UTC'].map(x=>`<option value="${x}"></option>`).join('')}</datalist>
      <section class="fd-part"><h2>Состав комитета</h2>
      ${box('members','По одному участнику в строке. Почту можно указать через точку с запятой.',
        (p.members||[]).map(m=>m.name+(m.email?'; '+m.email:'')).join('\n'),'required rows="5"')}
      ${box('cc','Копия письма. Адреса через запятую',(p.cc||[]).join(', '))}</section>
      <section class="fd-part"><h2>Текст письма</h2>
      ${text('greeting','Обращение',p.greeting||'Уважаемые члены комитета!')}
      ${text('reply','Как вернуть бюллетень',p.reply)}
      ${text('signature','Подпись',p.signature)}
      ${box('footer','Условия конфиденциальности',p.footer,'maxlength="800"')}</section>
      ${named?`<details><summary>Доступ сотрудников (${accounts.length})</summary>
        ${hint('Введите имена учётных записей закрытого стенда. Членство в комитете само по себе доступа не даёт.')}
        ${box('accounts','По одному логину в строке',accounts.join('\n'),'rows="3"')}
        ${hint('Оставьте поле пустым, если доступ нужен только управляющему.')}</details>`:''}
      ${submit(profile||!named?'Сохранить профиль':'Создать фонд')}</form>`;
  const form=page.querySelector('form'),status=form.querySelector('[role=status]'),button=form.querySelector('[type=submit]');
  form.onsubmit=async e=>{
    e.preventDefault();
    if(button.disabled)return;
    const data=Object.fromEntries(new FormData(form));
    button.disabled=true;
    status.textContent='Сохраняю профиль…';
    try{
      const addresses=new Set(),names=new Set();
      const email=value=>{
        const s=value.trim().toLowerCase();
        if(!/^[^\s@,;<>]+@[^\s@,;<>]+\.[^\s@,;<>]+$/.test(s)||addresses.has(s))throw Error('Проверьте адреса и уберите повторы.');
        addresses.add(s);return s;
      };
      data.members=lines(data.members).map(row=>{
        const [name,mail,...extra]=row.split(';').map(x=>x.trim());
        if(!name||extra.length||names.has(name.toLowerCase()))throw Error('Проверьте имена и повторы участников.');
        names.add(name.toLowerCase());return {name,email:mail?email(mail):''};
      });
      if(!data.members.length||data.members.length>60)throw Error('Укажите от 1 до 60 участников.');
      data.cc=data.cc.split(/[,;\n]/).filter(x=>x.trim()).map(email);
      try{new Intl.DateTimeFormat('ru',{timeZone:data.zone})}catch{throw Error('Выберите часовой пояс из списка.')}
      const users=lines(data.accounts||'').map(v=>v.toLowerCase());
      if(users.some(v=>!(/^[a-z][a-z0-9._-]{0,62}$/).test(v)||v==='owner')||new Set(users).size!==users.length)
        throw Error('Проверьте логины. Используйте латинские буквы и уберите повторы.');
      delete data.accounts;
      await save({...data,version:p.version||0},users);
    }catch(error){
      status.textContent=error.message;
      button.disabled=false;
    }
  };
}
