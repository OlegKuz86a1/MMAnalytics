export const searchNames = Object.freeze({exa:'Exa', tavily:'Tavily', yandex:'Яндекс'});
export function searchChoice(info, saved){
  const names=Object.keys(searchNames);
  const ready=name=>names.includes(name)&&info?.providers?.[name.toUpperCase()]===true;
  const selected=[saved,info?.search_default,...names].find(ready)||'';
  const options=names.map(name=>{
    const hint=!ready(name)?' — нет настроек':'';
    return `<option value="${name}"${ready(name)?'':' disabled'}${name===selected?' selected':''}>${searchNames[name]}${hint}</option>`;
  }).join('');
  return {selected,options};
}

export function setupSearch(el,info,saved,remember){
  const field=el.querySelector('[data-search-service]');
  const note=el.querySelector('[data-search-note]');
  if(!info?.search_default){
    note.textContent='Не удалось загрузить список. Действуют настройки сервера.';
    return;
  }
  const {selected,options}=searchChoice(info,saved);
  field.innerHTML=options;
  field.disabled=!selected;
  field.value=selected;
  if(!selected){
    note.textContent='Поиск в интернете не настроен. Можно загрузить документы для локального анализа.';
    return;
  }
  field.onchange=()=>remember(field.value);
  note.textContent='Выбор сохранится для новых проектов в этом браузере. В уже созданных проектах поиск останется прежним.';
}
