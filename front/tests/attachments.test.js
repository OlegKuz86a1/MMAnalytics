import assert from 'node:assert/strict';
import test from 'node:test';
import {addFiles,draft,ordered,pendingHTML,removeFile,savedHTML} from '../src/render/attachments.js';
import {conversation} from '../src/render/documents.js';
import {renderPitchDeckTab} from '../src/render/pitchDeck.js';

const file=(name,mb=1)=>({name,size:mb*1024**2,parts:1,sha:name});

test('each selection extends the list, preserves primary and allows removing any queued document',()=>{
 const q=draft(),a=file('проект.pdf'),b=file('план.xlsx'),c=file('итоги.docx');
 assert.equal(addFiles(q,[a,b]),'');
 q.primary=b;
 assert.equal(addFiles(q,[c]),'');
 assert.deepEqual(ordered(q),[b,a,c]);
 removeFile(q,a);
 assert.deepEqual(ordered(q),[b,c]);
 removeFile(q,b);
 assert.deepEqual(ordered(q),[c]);
 removeFile(q,c);
 assert.deepEqual(ordered(q),[]);
 assert.equal(addFiles(q,[b]),'');
 assert.equal(q.primary,b);
});

test('limits include saved files, invalid selections leave earlier files in place',()=>{
 const q=draft(),saved=[file('входящие.pdf',24)];
 assert.match(addFiles(q,[file('ВХОДЯЩИЕ.pdf'),file('x.exe'),file('huge.pdf',26)],saved),/уже в списке/);
 assert.equal(q.files.length,0);
 assert.match(addFiles(q,[file('A.pdf',25),file('B.pdf',12)],saved),/60 МБ/);
 assert.deepEqual(q.files.map(f=>f.name),['A.pdf']);
 assert.match(addFiles(q,['C','D','E','F','G'].map(n=>file(n+'.pdf')),saved),/6 файлов/);
 assert.equal(q.files.length,5);
});

test('each file can be viewed, only extra files can be detached after analysis',()=>{
 const q=draft();
 addFiles(q,[file('<script>.pdf'),file('уложение.xlsx')]);
 const html=pendingHTML(q);
 assert.doesNotMatch(html,/<script>/);
 assert.equal((html.match(/data-preview/g)||[]).length,2);
 assert.equal((html.match(/file-remove/g)||[]).length,2);
 assert.equal((html.match(/type="radio"/g)||[]).length,2);
 const saved=savedHTML('abc',q.files);
 assert.match(saved,/files\/2\?sha=/);
 assert.equal((saved.match(/data-preview/g)||[]).length,2);
 assert.equal((saved.match(/file-remove/g)||[]).length,1);
 assert.doesNotMatch(saved,/<script>/);
 const chat=conversation('abc',{files:q.files,messages:[]});
 assert.match(chat,/Добавить в чат/);
 assert.match(chat,/Материалы проекта · 2 из 6/);
 assert.match(renderPitchDeckTab(),/data-queue/);
});
