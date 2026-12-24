import './access.css';

const root=document.documentElement;
const nativeFetch=window.fetch.bind(window);
const entry=()=>{history.replaceState(null,'','/');location.reload()};

async function access(action,body){
  const res=await nativeFetch('/access/'+action,body?{
    method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)
  }:{cache:'no-store'});
  if(!res.ok){
    const reason=await res.json().catch(()=>({}));
    throw new Error(reason.detail||'Нет связи с сервером. Повторите попытку.');
  }
  return res.status===204?null:res.json();
}

function loginPage(brand,icon,failed){
  document.title='Вход — MacroMind';
  document.querySelector('#layout').hidden=true;
  const section=document.createElement('main');
  section.className='portal';
  section.innerHTML=`<header class="spread">
    <span class="logo">${brand}MacroMind</span>
    <button class="soft" type="button" role="switch" aria-label="Тёмная тема">${icon('moon',20)}Тёмная тема<span class="toggle"></span></button>
  </header>
  <div class="portal-content">
    <form method="post" action="/access/login">
      <h1>Вход в кабинет</h1>
      <label>Логин<input name="name" autocomplete="username" maxlength="96" required></label>
      <label>Пароль<input name="password" type="password" autocomplete="current-password" maxlength="256" required></label>
      <button class="btn primary" type="submit">Войти</button>
    </form>
    <section class="portal-tour">
      <h2>Попробуйте без регистрации</h2>
      <p>Откройте три учебных отчёта или загрузите свою презентацию.</p>
      <ul><li>${icon('flask',19)}Мембрана М7<span>Химия</span></li>
      <li>${icon('calendar-blank',19)}Смена 24<span>Логистика</span></li>
      <li>${icon('broadcast',19)}Пульс опоры<span>Диагностика</span></li></ul>
      <button class="btn" type="button" id="demo">Посмотреть демо</button>
      <p class="muted">У вас будет 24 часа на два своих проекта. Затем мы удалим материалы демо.</p>
    </section>
  </div>
  <p role="alert"></p>`;
  document.body.append(section);
  const theme=section.querySelector('[role=switch]');
  const drawTheme=()=>theme.setAttribute('aria-checked',String(root.dataset.mode==='dark'));
  drawTheme();
  theme.onclick=()=>{
    root.dataset.mode=root.dataset.mode==='dark'?'light':'dark';
    localStorage.setItem('mma.workspace.mode',root.dataset.mode);
    drawTheme();
  };
  const form=section.querySelector('form'),demo=section.querySelector('#demo');
  const alert=section.querySelector('[role=alert]');
  if(failed)alert.textContent='Не удалось проверить вход. Обновите страницу или повторите попытку.';
  let busy=false;
  async function connect(button,action,body){
    if(busy)return;
    const label=button.textContent;
    busy=true;
    alert.textContent='';
    form.querySelector('button').disabled=demo.disabled=true;
    button.textContent=action==='demo'?'Открываем демо…':'Проверяем данные…';
    try{
      await access(action,body);
      form.reset();
      entry();
    }catch(error){
      alert.textContent=error instanceof TypeError?'Нет связи с сервером. Повторите попытку.':error.message;
      if(action==='login'){
        form.elements.password.value='';
        form.elements.password.focus();
      }
      button.textContent=label;
      form.querySelector('button').disabled=demo.disabled=busy=false;
    }
  }
  form.onsubmit=e=>{
    e.preventDefault();
    connect(form.querySelector('button'),'login',Object.fromEntries(new FormData(form)));
  };
  demo.onclick=()=>connect(demo,'demo',{});
}

export function ends(session){
  return new Date(session.expires*1000).toLocaleString('ru-RU',{day:'numeric',month:'short',hour:'2-digit',minute:'2-digit'});
}

export async function logout(){
  try{
    await access('logout',{});
    localStorage.setItem('mma.workspace.logout',String(Date.now()));
    entry();
  }catch{
    window.alert('Сервер не подтвердил выход. Проверьте соединение и повторите.');
  }
}

export async function openPortal(brand,icon){
  let session;
  try{session=await access('session')}catch{loginPage(brand,icon,true);return}
  if(session.mode==='anonymous'){loginPage(brand,icon,false);return}
  const refresh=async()=>{
    try{
      const latest=await access('session');
      if(latest.tag!==session.tag)entry();
      else session.remaining=latest.remaining;
    }catch{/* A transient disconnect must not discard an upload. */}
  };
  window.addEventListener('pageshow',e=>{if(e.persisted)refresh()});
  window.addEventListener('storage',e=>{if(e.key==='mma.workspace.logout')entry()});
  document.addEventListener('visibilitychange',()=>{if(!document.hidden)refresh()});
  setTimeout(entry,Math.max(1000,session.ttl*1000+500));
  window.fetch=async (input,opts={})=>{
    const url=new URL(input instanceof Request?input.url:input,location.href);
    if(url.origin!==location.origin||!url.pathname.startsWith('/api/'))return nativeFetch(input,opts);
    const headers=new Headers(opts.headers||input.headers);
    headers.set('X-MMA-Session',session.tag);
    const res=await nativeFetch(input,{...opts,headers});
    if(res.status===401)entry();
    if(res.status===409)refresh();
    if(res.ok&&session.mode==='demo'&&opts.method==='POST'&&url.pathname==='/api/v1/pitchdeck/projects'){
      session.remaining=Math.max(0,session.remaining-1);
    }
    return res;
  };
  return session;
}
