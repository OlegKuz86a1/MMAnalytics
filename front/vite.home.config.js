import {defineConfig} from 'vite';
import fs from 'node:fs';
import path from 'node:path';

export default defineConfig({
  build:{outDir:'dist-home',rollupOptions:{input:['workbench.html']}},
  plugins:[{
    name:'mma-home-origin',
    enforce:'pre',
    transform(code,id){
      if(id.endsWith('/prototype/tokens.css'))return code.replace(/@(latin|cyrillic)@/g,'./assets/manrope-var-$1.woff2');
      if(!id.includes('/front/src/') || !id.endsWith('.js'))return;
      return code.replace(/(['"])http:\/\/localhost:8000\1/g,'window.location.origin');
    },
    generateBundle(_,bundle){
      for (const asset of Object.values(bundle)){
        if(asset.type==='chunk' && asset.code.includes('localhost:8000/api/v1/pitchdeck')){
          this.error('В домашней сборке остался локальный адрес обработки документов');
        }
      }
    },
    writeBundle(options){
      const out=name=>path.join(options.dir,name);
      fs.writeFileSync(out('classic.html'), '<!doctype html><meta charset="utf-8"><meta http-equiv="refresh" content="0;url=/#pitch"><a href="/#pitch">Входящие документы</a>');
      fs.copyFileSync(out('workbench.html'),out('index.html'));
      fs.writeFileSync(out('licenses.txt'),['OFL','Phosphor'].map(f=>fs.readFileSync('../prototype/assets/'+f+'.txt','utf8')).join('\n'));
    }
  }]
});
