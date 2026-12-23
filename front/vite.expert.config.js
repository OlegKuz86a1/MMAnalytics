import {defineConfig} from 'vite';
import {readFileSync, renameSync, writeFileSync} from 'node:fs';
import {join} from 'node:path';

export default defineConfig({
  publicDir: false,
  build: {
    outDir: 'dist-expert',
    rollupOptions: {input: 'expert.html'}
  },
  plugins: [{
    name: 'mma-expert-assets',
    enforce: 'pre',
    transform(code, id) {
      if (id.endsWith('/prototype/tokens.css')) {
        return code.replace(/@(latin|cyrillic)@/g, './assets/manrope-var-$1.woff2');
      }
    },
    writeBundle({dir}) {
      renameSync(join(dir, 'expert.html'), join(dir, 'index.html'));
      const licenses = ['OFL.txt', 'Phosphor.txt'].map(file =>
        readFileSync(join('..', 'prototype', 'assets', file), 'utf8'));
      writeFileSync(join(dir, 'licenses.txt'), licenses.join('\n'));
    }
  }]
});
