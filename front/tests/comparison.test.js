import test from 'node:test';
import assert from 'node:assert/strict';
import {intelligenceHTML} from '../src/render/intelligence.js';

test('model snapshot has an independent peer, safe citations and the original slide',()=>{
  const sources=[{file:'deck.pdf',part:5,place:'Слайд 5'},{url:'javascript:alert(1)',place:'Bad'}];
  const comparison={label:'Astra',peerId:'other',peerLabel:'Qwen4',metrics:[],audit:[],
    visuals:[{part:5,panels:[],tables:[[['Продукт','<script>'],['Цена','250']]],sources}],
    memo:[{topic:'Рынок',text:'Источник',sources}],rivals:[]};
  const text=intelligenceHTML({comparison,name:'deck.pdf',page_images:[5]},'first');
  assert.match(text,/#project\/other\/report/);
  assert.match(text,/first\/slides\/5\/image/);
  assert.match(text,/&lt;script&gt;/);
  assert.doesNotMatch(text,/javascript:|<script>/);
});
