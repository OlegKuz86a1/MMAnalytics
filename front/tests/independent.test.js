import assert from 'node:assert/strict';
import test from 'node:test';
import {archiveHTML,filterArchive,findings,card} from '../src/render/standalone.js';
import {publicPanel,previewHTML} from '../src/render/independent.js';

test('live requests require preview and confirmation, with a separate local filter',()=>{
  const html=publicPanel('patents',{enabled:true,ops:false});
  assert.match(html,/Проверить запросы/);
  assert.match(html,/EPO OPS/);
  assert.doesNotMatch(html,/Начать поиск/);
  const preview=previewHTML({queries:[{text:'<bad>',provider:'<other>'}],publications:8});
  assert.match(preview,/type="checkbox"/);
  assert.match(preview,/disabled>Начать поиск/);
  assert.doesNotMatch(preview,/<bad>|<other>/);
  assert.doesNotMatch(publicPanel('market',null),/<form/);
});

test('each standalone view exposes scope, history and status',()=>{
  const version='a'.repeat(32);
  for(const tool of ['patents','radar']){
    const html=archiveHTML(tool,{history:[{version,topic:'<name>',failed:1,attempts:4}]},{enabled:true},version);
    assert.ok(html.includes('Версия исследования'));
    assert.match(html,/Неполная выдача/);
    assert.ok(html.includes('Поиск по архиву'));
    assert.doesNotMatch(html,/<name>/);
  }
});

test('shortlist, market and technology signals are different filters',()=>{
  const rows=[
    {label:'Показатель для сверки'}, {label:'Заявляет о производстве',host:'vendor.example'},
    {label:'Упоминание испытаний',level:'Аннотация',quote:'Опыт на насосе'}
  ];
  for(const mode of ['metric','maker','test','abstract']) assert.equal(filterArchive(rows,'',mode).length,1);
  assert.equal(filterArchive(rows,'опыт насос','test').length,1);
  assert.equal(filterArchive(rows,'опыт насос','maker').length,0);
  assert.match(findings('technology',rows),/Научных аннотаций 1/);
  const html=card({...rows[2],title:'<script>',url:'https://example.org/study'});
  assert.doesNotMatch(html,/undefined|<script>|Новый источник/);
  assert.match(html,/Аннотация/);
});
