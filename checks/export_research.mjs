import fs from 'node:fs';
import path from 'node:path';
import {execFileSync} from 'node:child_process';
import {createHash} from 'node:crypto';
import {fileURLToPath} from 'node:url';
import {renderReport} from '../front/src/render/research.js';
const css=fs.readFileSync(new URL('../front/src/research.css',import.meta.url),'utf8');
const [file,to,mode]=process.argv.slice(2);
if(!file||!to) throw Error('Укажите путь к сохранённому отчёту и имя HTML');
const raw=fs.readFileSync(file);
let data=JSON.parse(raw);
let check=null;
if(mode==='--review'){
  const cwd=fileURLToPath(new URL('../backend/osint-agent/',import.meta.url));
  // Use the same offline validator as the API. Never trigger a model call on export.
  const command=`import sys,json,hashlib
from pathlib import Path
from osint_agent.research.review import view
from osint_agent.research.deep import present
raw=Path(sys.argv[1]).read_bytes()
if hashlib.sha256(raw).hexdigest()!=sys.argv[2]:
    raise ValueError("Исследование изменилось во время экспорта")
from osint_agent.research.industry import include\nsource=present(include(json.loads(raw)))
print(json.dumps([source,view(source)]))`;
  [data,check]=JSON.parse(execFileSync('.venv/bin/python',['-c',command,path.resolve(file),
    createHash('sha256').update(raw).digest('hex')
  ],{cwd,env:{...process.env,PYTHONPATH:'src'},timeout:15000,maxBuffer:16000000,encoding:'utf8'}));
  if(check.snapshot!==data.id) throw Error('Проверка относится к другой версии отчёта.');
} else if(mode) throw Error('Допустимый параметр — --review');
const page=`<!DOCTYPE html><html lang="ru"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'"><title>MacroMind Analytics · Исследование</title>
<style>body{margin:0 auto;padding:16px;background:#f6f7f8;color:#20242a;font:16px system-ui,sans-serif}.rs section,.rs header{background:white}${css}</style>
<body><main>${renderReport(data,check)}</main></body></html>`;
fs.writeFileSync(path.resolve(to),page);
