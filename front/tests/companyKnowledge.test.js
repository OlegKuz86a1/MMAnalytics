import test from 'node:test';
import assert from 'node:assert/strict';
import {privateRows,evidenceHTML,findingsHTML} from '../src/render/companyKnowledge.js';
test('The company archive filters project names, company and INN without linking unindexed projects',()=>{
 const rows=[{has_knowledge:true,company:'ООО «Маяк»',knowledge_title:'SENSOR',inn:'1234567890'},{company:'Маяк'}];
 for(const q of ['123456','маяк','Sensor'])assert.deepEqual(privateRows(rows,q),[rows[0]]);
 assert.deepEqual(privateRows(rows,'другой'),[]);
});
test('Evidence links go to the right slide or a public source, evidence text stays inert',()=>{
 const data={name:'1.pdf',page_images:[3],evidence:[
  {id:1,kind:'deck',text:'<img> Датчик',sources:[{file:'1.pdf',part:3}]},
  {id:2,kind:'claim',status:'insufficient',text:'Замер',sources:[{url:'javascript:xxx'},{url:'https://demo.example/proof'}]}]};
 const html=evidenceHTML(data,'abc','датчик');
 assert.match(html,/abc\/slides\/3\/image/);
 assert.doesNotMatch(html,/<img>|Замер/);
 const claim=evidenceHTML(data,'abc','','claim');
 assert.match(claim,/Недостаточно данных/);
 assert.match(claim,/demo\.example/);
 assert.doesNotMatch(claim,/javascript:/);
 assert.doesNotMatch(findingsHTML({...data,findings:[{title:'<div>',text:'<script>',lines:[]}]},'abc'),/<script>|<div>/);
});
