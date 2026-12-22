import test from 'node:test';
import assert from 'node:assert/strict';
import {fundIndex,template,quarterRows,fileName,portfolio} from '../src/render/fundDocs.js';

test('Пустой портфель отличается от сбоя загрузки',()=>{
  assert.match(portfolio([],''),/В портфеле пока нет компаний/);
  assert.doesNotMatch(portfolio([],''),/Не удалось/);
  assert.match(portfolio([],'',true),/Не удалось загрузить список/);
  assert.match(portfolio([],'',true),/Ввести показатель вручную/);
});

test('Восемь шаблонов в карточке одной сделки',()=>{
  const keys=['lp','summary','ic1','ic2','presentation','bulletin','ballot','minutes'];
  const markup=fundIndex(Object.fromEntries(keys.map(title=>[title,{title,description:'<неизвестно>'}])),{id:'one',name:'Компания',files:[{id:'x',name:'<test>.pdf',version:2,stage:'ic1'}]},[{sha:'abc',name:'Первый.pdf'}]);
  for(const key of keys)assert.ok(markup.includes('value="'+key+'"'));
  assert.match(markup,/name="originals" value="abc"/);
  assert.match(markup,/name="files" value="x"/);
  assert.doesNotMatch(markup,/<test>|checked|#materials/);
  assert.ok(!markup.includes('<неизвестно>'));
  assert.ok(!markup.includes('Инвестиционное заключение'));
});

test('Шаблон сохраняет только фонд и дополнительные заголовки',()=>{
  assert.deepEqual(template(JSON.stringify({fund:' Студия ',extra:['Цель','  ', 'Итоги '],content:'Частные данные'})),
    {fund:'Студия',extra:['Цель','Итоги']});
  assert.throws(()=>template(JSON.stringify({extra:['Цель','Цель ']})));
  assert.throws(()=>template(JSON.stringify({extra:Array.from({length:11},(_,i)=>'Тема '+i)})));
});

test('При выборе портфеля учитывается один точный квартал. Отсутствие данных отличается от нуля',()=>{
  const deal={
    id:'a',name:'А',stage:'monitoring',metrics:[
      {period:'2026-Q3',indicator:'Выручка',unit:'руб.',actual:'0',plan:'100',source:'Справка'},
      {period:'2026-Q2',indicator:'Выручка',actual:'30',source:'Другой период'}]};
  const rows=[deal,{...deal,id:'b',name:'Б',metrics:[]},{...deal,id:'c',name:'В',stage:'ic1'}];
  const result=quarterRows(rows,'2026-Q3','all');
  assert.equal(result.length,2);
  assert.equal(result[0].actual,'0');
  assert.equal(result[0].source,'Справка');
  assert.equal(result[1].actual,undefined);
  assert.equal(quarterRows(rows,'2026-Q2','c')[0].name,'В');
});

test('Имя выгрузки учитывает назначение, период и расширение и не содержит разделителей пути',()=>{
  const raw={kind:'presentation',subject:'А/Б',period:'2026-Q3'};
  assert.equal(fileName(raw),'MMA-presentation-АБ-2026-Q3.pptx');
  assert.equal(fileName({...raw,kind:'lp'}),'MMA-lp-АБ-2026-Q3.docx');
});
