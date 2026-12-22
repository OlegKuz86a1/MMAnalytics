import test from 'node:test';
import assert from 'node:assert/strict';
import {projectRoute} from '../src/render/catalogue.js';
import {selectDeals,parseMetric,filesHTML,metricsHTML} from '../src/render/deals.js';

test('workspace keeps a route for each activity and accepts project links',()=>{
  for(const [section,key,tab] of [['room','project','42'],['portfolio','abc',''],['room','abc','prepare'],['room','abc','ic2']])
    assert.deepEqual(projectRoute('#'+[section,key,tab].join('/')),[section,key,tab]);
  assert.deepEqual(projectRoute('#new'),['new','','']);
});

test('screening projects do not inflate the portfolio',()=>{
  const data=[{name:'Пример',stage:'monitoring'},{name:'Ёлка',stage:'ic1'},{name:'Станок',stage:'exit'}];
  assert.deepEqual(selectDeals(data,'portfolio','',''),[data[0]]);
  assert.deepEqual(selectDeals(data,'room','ic1','елка'),[data[1]]);
  assert.deepEqual(selectDeals(data,'portfolio','exit',''),[data[2]]);
});

test('stage isolation and filename escaping',()=>{
  const deal={id:'a',files:[{id:'one',stage:'ic1',name:'<test>'},{id:'two',stage:'ic2',name:'signed.pdf'}]};
  const html=filesHTML(deal,'ic1');
  assert.match(html,/&lt;test&gt;/);
  assert.doesNotMatch(html,/signed\.pdf|<test>/);
});

test('no ratios without a denominator, metric sources are plain text',()=>{
  const fields={year:'2026',quarter:'Q1',source:'<source>',indicator:'Заказы',plan:'0',actual:'1 234,56',unit:'руб.'};
  const metric=parseMetric(fields);
  assert.equal(metric.period,'2026-Q1');
  assert.equal(metric.actual,'1234.56');
  assert.equal(parseMetric({...fields,plan:''}).plan,null);
  assert.throws(()=>parseMetric({...fields,actual:'???'}));
  const html=metricsHTML({metrics:[{...metric,change:'1234.56'}]});
  assert.match(html,/&lt;source&gt;/);
  assert.doesNotMatch(html,/%|<source>/);
});
