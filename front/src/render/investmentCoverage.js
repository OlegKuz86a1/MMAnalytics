// The form records answers, not investment ratings. Each ID below is a real
// question in pitchdeck/methodology/form.json. One answer can count only once.
// The six weights are those of the approved report layout.
const criteria = new Map([
  ['problem',['Потери заказчика','С какой проблемой сталкивается покупатель?',{
    buyers:'Целевые клиенты', pain:'Задачи покупателей'
  }]],
  ['solution',['Польза для клиента','Как изменится работа покупателя?',{
    description:'Принцип работы', benefit:'Преимущества', effect:'Измеримый эффект'
  }]],
  ['product',['Готовность продукта','Что уже работает и где это проверили?',{
    product:'Характеристики', stage:'Стадия проекта', prototype:'Опытный образец',
    near:'Условия испытаний', acts:'Акты и протоколы'
  },10]],
  ['traction',['Испытания и оплаты','Какие заказы перешли в оплату?',{
    pipeline:'Переговоры', demand:'Договоры', tests:'Итоги испытаний', share:'Доли клиентов'
  },10]],
  ['market',['Рынок и конкуренты','За какой бюджет конкурируют поставщики?',{
    market:'Сегменты', ru:'Рынок России', world:'Мировой рынок', growth:'Динамика рынка',
    rivals:'Конкуренты', comparison:'Сравнение с аналогами'
  },25]],
  ['business',['Экономика поставки','За что платит клиент и от чего зависит доход?',{
    offer:'Предмет продажи', business:'Способ продажи', cost:'Себестоимость'
  }]],
  ['finance',['Выручка и расходы','Что известно о выручке и расходах проекта?',{
    actual:'Факт продаж', plan:'Прогноз выручки', assumptions:'Допущения',
    money:'Финансовые риски', debt:'Займы и залоги'
  },15]],
  ['team',['Люди и опыт','Кто отвечает за результат и какой у команды опыт?',{
    members:'Ключевые участники', duties:'Ответственность', experience:'Опыт',
    staff:'Численность команды', hiring:'Планы найма'
  },30]],
  ['deal',['Права и доля фонда','Что получит фонд за свои деньги?',{
    legal:'Юридические лица', capital:'Доли участников', deal:'Сумма вложения',
    uses:'Цели финансирования', ip:'Права на разработки'
  },10]]
]);
const order = [...criteria.keys()];
const rank = id => criteria.has(id) ? order.indexOf(id) : order.length;
const nonEmpty = text => typeof text === 'string' && text.trim().length > 0;
const valid = (items) => Array.isArray(items) ? items.filter(x=>x && typeof x==='object') : [];
const round = value => Math.round(value*10)/10;

function citedFile(a,files){
  if(a.public || a.url || !nonEmpty(a.quote) || !nonEmpty(a.file))return false;
  const matches=files.filter(f=>f.name===a.file);
  if(matches.length!==1 || !Number.isSafeInteger(a.part) || a.part<1)return false;
  const file=matches[0];
  return Number.isSafeInteger(file.parts) && a.part<=file.parts && !file.empty?.includes(a.part);
}

function answerStatus(field, files) {
  if(nonEmpty(field.note))return ['Уточнение аналитика'];
  const answers=valid(field.answers);
  const source=answers.find(a=>nonEmpty(a.text) && citedFile(a,files));
  if(source)return ['Есть цитата',source];
  if(valid(field.review).length)return ['Сверить с оригиналом'];
  if(answers.some(a=>a.public || a.url))return ['Внешние сведения'];
  return [answers.length?'Нет цитаты':'Нет ответа'];
}

export function evidenceCoverage(report) {
  const fields=new Map(valid(report.sections).flatMap(s=>valid(s.fields)).map(f=>[f.id,f]));
  const files=valid(report.files);
  const entries=valid(report.investment?.analysis?.sections).sort((a,b)=>rank(a.id)-rank(b.id)).map(row=>{
    const [label,question,items,weight]=criteria.get(row.id)||[row.title,row.title,{}];
    const keys=Object.keys(items);
    const checks=keys.filter(key=>fields.has(key)).map(key=>{
      const field=fields.get(key);
      const [status,source]=answerStatus(field,files);
      // The link leads to the full, verbatim question in the editable form.
      return {id:key,question:items[key],title:field.question,status,source};
    });
    const covered=checks.filter(check=>check.source).length;
    // Do not inflate scores when opening older snapshots with an incomplete
    // question set. Missing data and unsupported sections have no numeric score.
    const eligible=['ready','limited'].includes(row.status) && nonEmpty(row.evidence)
      && valid(row.sources).some(a=>citedFile(a,files)) && covered>0 && checks.length===keys.length;
    return {row,label,question,weight,checks,covered,score:eligible?round(covered*10/checks.length):null};
  });
  const factors=entries.filter(item=>item.weight);
  const required=[...criteria.values()].filter(([, , , weight])=>weight).length;
  const complete=factors.length===required && new Set(factors.map(f=>f.row.id)).size===required &&
    factors.every(f=>f.score!==null);
  const total=complete?round(factors.reduce((sum,f)=>sum+f.score*f.weight,0)/100):null;
  return {entries, factors, total, required};
}
