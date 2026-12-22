import {test} from 'node:test';
import assert from 'node:assert/strict';
import {projectRoute, projectRows} from '../src/render/catalogue.js';

test('workspace opens projects by default, keeps saved links and separates tools',()=>{
  assert.deepEqual(projectRoute(''),['projects']);
  assert.deepEqual(projectRoute('#pitch'),['new']);
  assert.deepEqual(projectRoute('#pitch/42'),['project','42','overview']);
  assert.deepEqual(projectRoute('#report/42'),['project','42','report']);
  assert.deepEqual(projectRoute('#market/example'),['tools','market','example']);
  assert.deepEqual(projectRoute('#project/42/research'),['project','42','research']);
  assert.deepEqual(projectRoute('#%AF'),['projects']);
});

test('filter on product, INN, name or filename and status independently',()=>{
  const data=['reading','report','checking','failed','review','done','idle'].map((stage,i)=>({
    id:i,filename:'Финмодель_'+i+'.xlsx',company:'ООО «Ёлка '+i+'»',inn:'001234567'+i,
    product:i===4?'Счётчики воды':'',workflow:{stage},created_at:'2026-10-0'+(i+1),
  }));
  const find=(q='',f)=>projectRows(data,q,f).map(x=>x.id);
  assert.deepEqual(find('елка 5','ready'),[5]);
  assert.deepEqual(find('0012345671'),[1]);
  assert.deepEqual(find('Финмодель 0'),[0]);
  assert.deepEqual(find('счетчики','review'),[4]);
  assert.deepEqual(find('','running'),[2,1,0]);
  assert.deepEqual(find('','review'),[6,4,3]);
  assert.deepEqual(find(''),[6,5,4,3,2,1,0]);
  assert.equal(data[0].id,0);
});

test('a report can be available even when some websites were unreachable',()=>{
  const item={workflow:{stage:'review'},brief_version:2};
  assert.deepEqual(projectRows([item],'','ready'),[item]);
  assert.deepEqual(projectRows([item],'','review'),[item]);
  assert.deepEqual(projectRows([{...item,brief_version:null}],'','ready'),[]);
});
