import assert from 'node:assert/strict';
import test from 'node:test';
import {renderReport,researchLabel} from '../src/render/research.js';

test('one topic can have separate patent and signal results in the library',()=>{
 const item={ru:'Мембранные насосы'};
 assert.equal(researchLabel({...item,key:'tool-patents-abc'}),'Патентный поиск · Мембранные насосы');
 assert.equal(researchLabel({...item,key:'tool-radar-abc'}),'Радар слабых сигналов · Мембранные насосы');
 assert.equal(researchLabel({...item,key:'old',company:'Пример'}),'Пример · Мембранные насосы');
});

test('escape external content, show limitations and preserve separate groups',()=>{
 const row={title:'<script>bad()</script>',excerpt:'<img onerror=alert()>',url:'javascript:alert()',language:'ru'};
 const html=renderReport({summary:{},sections:{technology:[],market:[row],demand:[],competitors:[],patents:[]},
    review:{market:{text:'<iframe>',links:[{name:'bad',url:'data:text/html,test'}]}},budget:{},comparisons:[],attempts:[],leads:1,claims_read:0});
 assert.doesNotMatch(html,/<script|<iframe|<img|javascript:|data:text/);
 assert.match(html,/&lt;img/);
 assert.match(html,/Охват частичный/);
 assert.match(html,/Патентный поиск/);
});

import {renderReview} from '../src/render/research.js';
test('only show evidence for the selected version, never render a rejected claim',()=>{
 const record={snapshot:'id1',generated:true,sections:{
    market:{state:'rejected',hypothesis:'FAKE',question:'FAKE',evidence:{text:'FAKE'}},
    competitors:{state:'linked',limit:'Проверьте',hypothesis:'Гипотеза',question:'Вопрос?',
    evidence:{kind:'Заголовок',text:'<img onerror=alert()>',sources:[{url:'javascript:alert()',label:'Источник'}]}}
 }};
 assert.equal(renderReview(record,'id2'),'');
 const html=renderReview(record,'id1');
 assert.doesNotMatch(html,/FAKE|<img|javascript:|data-review="generate"/);
 assert.match(html,/Гипотеза · требует проверки/);
 assert.match(html,/Вывод скрыт/);
});

test('explain missing material separately from a model abstention',()=>{
 const html=renderReview({snapshot:'a',generated:true,sections:{
    competitors:{state:'insufficient',reason:'abstained'},
    patents:{state:'insufficient',reason:'missing_evidence'}
 }},'a');
 assert.match(html,/Модель не выбрала/);
 assert.match(html,/не исключает существования аналогов/);
 assert.doesNotMatch(html,/Гипотеза · требует проверки/);
});

test('company research separates unverified links, mentions and candidate products',()=>{
 const r={id:'a',budget:{used_search:7,used_reads:8},attempts:[],deep:{
   version:'deep-1', company:'<script>unsafe</script>',gaps:['market_ru'],closed:['profile'],
   sources:[
    {ref:'S1',status:'matched',kind:'competitor',role:'product',title:'Продукт',url:'https://test.example/p',quote:'Фрагмент страницы',host:'test.example'},
    {ref:'S2',status:'restricted',kind:'competitor',role:'product',url:'javascript:bad()',quote:'Не выдавать как факт',host:'other.example'},
    {ref:'S3',status:'matched',kind:'competitor',role:'context',quote:'Только обзор',url:'https://example.com/',host:'example.com'}]}};
 const html=renderReport(r);
 assert.equal(html.match(/class="rs-candidate"/g).length,1);
 assert.match(html,/нет оценок/i);
 assert.match(html,/Только обзор/);
 assert.doesNotMatch(html,/<script>|javascript:|Не выдавать как факт/);
 assert.match(html,/Две оценки рынка России/);
});

test('Открытая проверка юрлица разделяет продукт, чужие закупки и договоры поставщика',()=>{
 const html=renderReport({id:'ru',cutoff:'2026-12-16',budget:{},attempts:[],leads:2,deep:{
  version:'deep-1',company:'Компания',identity:{inn:'1111111111',registry:'https://example.org/',legal_name:'Компания'},
  products:[{ru:'Кабели',quote:'<b>фраза</b>',status:'snippet',url:'https://example.org/product'}],
  contracts:{checked:{44:0,223:null},items:[],recent:0},named:[{name:'Пример',url:'https://demo.example',quote:'Текст',ref:'S1'}],
  sources:[],gaps:['orders'],closed:[]}});
 assert.match(html,/1111111111/);
 assert.match(html,/223-ФЗ — источник недоступен/);
 assert.match(html,/Только фрагмент выдачи/);
 assert.match(html,/Один сайт/);
 assert.doesNotMatch(html,/<b>фраза|Продукт взят из задания/);
});

