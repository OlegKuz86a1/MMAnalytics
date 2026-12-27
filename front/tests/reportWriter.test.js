import test from 'node:test';
import assert from 'node:assert/strict';
import {uploadDocuments} from '../src/api/documents.js';
import {progressHTML} from '../src/render/venture.js';

test('Передаём выбор модели и согласие только при создании проекта',async t=>{
  const sent=[];
  t.mock.method(globalThis,'fetch',async (_url,{body})=>{
    sent.push([body.get('analysis_model'),body.get('cloud_consent')]);
    return {ok:true,json:async()=>({id:'new'})};
  });
  await uploadDocuments(['test']);
  await uploadDocuments(['test'],'','gigachat-708b',true);
  await uploadDocuments(['extra'],'new','gigachat-708b',true);
  assert.deepEqual(sent,[[null,null],['gigachat-708b','yes'],[null,null]]);
});

test('Отделяем проверенные выводы GigaChat от локального отчёта',()=>{
  const record={id:'test',status:'done',analysis_model:'gigachat-708b',workflow:{stage:'done'}};
  const memo={cloud_review:{sections:4,summary:true}};
  const s={report:{investment:{memo}}};
  assert.match(progressHTML(record,s),/4 из 9/);
  memo.cloud_review={error:'busy'};
  assert.match(progressHTML(record,s),/Показан локальный анализ/);
  assert.doesNotMatch(progressHTML({...record,analysis_model:'qwen4'},s),/GigaChat/);
});

import {searchChoice} from '../src/render/searchChoice.js';

test('Варианты поиска и восстановление выбора',()=>{
  const info={providers:{YANDEX:false,EXA:true,TAVILY:true},search_default:'auto'};
  const r=searchChoice(info,'tavily');
  assert.equal(r.selected,'tavily');
  assert.match(r.options,/value="yandex" disabled/);
  assert.equal(searchChoice(info,'yandex').selected,'exa');
  assert.equal(searchChoice({...info,providers:{}},'exa').selected,'');
  assert.equal(searchChoice({...info,providers:{YANDEX:true}}).selected,'yandex');
});

test('Поиск закрепляется за новым проектом при загрузке документов',async t=>{
  const sent=[];
  t.mock.method(globalThis,'fetch',async (_url,{body})=>{
    sent.push(body.get('search_provider'));
    return {ok:true,json:async()=>({id:'new'})};
  });
  for(const name of ['exa','tavily','yandex']){
    await uploadDocuments(['test'],'','qwen4',false,name);
  }
  await uploadDocuments(['extra'],'new','qwen4',false,'exa');
  assert.deepEqual(sent,['exa','tavily','yandex',null]);
  assert.match(progressHTML({id:'test',status:'done',search_provider:'yandex'},{}),/Яндекс/);
});
