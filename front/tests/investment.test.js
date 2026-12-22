import test from 'node:test';
import assert from 'node:assert/strict';
import {reportHTML} from '../src/render/documents.js';

const file={name:'Тест.pdf',parts:2,ocr:[],empty:[],sha:'123'};
const source={file:file.name,part:2,place:'Стр. 2'};
const item={title:'Проверка',text:'Заявление <img>',sources:[source,{url:'javascript:alert()'}]};
const investment={title:'Тест',decision:'Запросить данные',thesis:'Тезис теста',sources:[source],
  metrics:[{label:'Рынок',value:'10',context:'Оценка',sources:[source]}],
  strengths:[item],weaknesses:[item],risks:[{...item,level:'high',action:'Сверить акт'}],
  questions:[item],topics:[item],method:'По документам'};
const example={files:[file],report:{files:[file],date:'2026-12-19',version:1,investment,
  name:file.name,page_images:[2],sections:[{title:'Проверка',fields:[]}],appendix:[]}};
test('summary before form with scoped links and printable section',()=>{
  const html=reportHTML('real',example,true);
  for(const name of ['Инвестиционный тезис','Сильные стороны','Слабые стороны','Вопросы основателям',
    'Сверить акт','/analyses/real/slides/2/image','Сохранить в PDF']){
    assert.ok(html.includes(name),name);
  }
  assert.doesNotMatch(html,/<img>|javascript:/);
  assert.doesNotMatch(html,/form-sec-|Проверка фактов и источники|Форма фонда|data-memo-field/);
});
test('stale summary is hidden',()=>{
  assert.doesNotMatch(reportHTML('real',{...example,stale:true}),/Тезис теста|Скачать Word/);
});
