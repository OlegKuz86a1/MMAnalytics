import test from 'node:test';
import assert from 'node:assert/strict';
import {fundId, fundURL} from '../src/api/fundScope.js';

const one = '4481c919-b75e-44b9-b250-ed8d116a3087';
const two = '3baf472d-3d55-4766-86f5-04b4abf5c338';

test('Адрес однозначно задаёт фонд и сохраняет старые ссылки без него',()=>{
  assert.equal(fundId(''),'');
  assert.equal(fundURL('','projects'),'/#projects');
  assert.equal(fundId('?fund=bad'),null);
  assert.equal(fundId('?fund='),null);
  assert.equal(fundId('?fund='+one+'&fund='+two),null);
  assert.equal(fundId('?fund='+one+'/../'),null);
  assert.equal(fundURL(one),'/?fund='+one+'#room');
  assert.equal(fundId(new URL(fundURL(two),'http://localhost').search),two);
});

test('Запросы к разным фондам не зависят от выбора в соседней вкладке',async()=>{
  const saved=globalThis.location;
  try {
    globalThis.location={search:'?fund='+one};
    const a=await import('../src/api/fundScope.js?first');
    globalThis.location={search:'?fund='+two};
    const b=await import('../src/api/fundScope.js?second');
    assert.equal(a.fundPrefix,'/funds/'+one);
    assert.equal(b.fundPrefix,'/funds/'+two);
  }finally{
    if(saved)globalThis.location=saved;
    else delete globalThis.location;
  }
});

test('Для переноса доступны другие фонды и возврат в «Без привязки»',async()=>{
  const {destinations}=await import('../src/render/transfer.js');
  const funds=[{id:one,title:'Первый'},{id:two,title:'Второй'}];
  assert.deepEqual(destinations(funds,''),funds);
  assert.deepEqual(destinations(funds,one),[funds[1],{id:'archive',title:'Без привязки'}]);
  assert.deepEqual(destinations([],''),[]);
  assert.equal(funds.length,2);
});
