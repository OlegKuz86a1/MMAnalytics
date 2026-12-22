import { defineConfig } from 'vite';

export default defineConfig({
  // The legacy entry also loads shared pitch and research styles. It uses its own fonts.
  plugins: [{
    name: 'mma-legacy-tokens',
    enforce: 'pre',
    transform(code, id) {
      if (id.endsWith('/prototype/tokens.css')) return code.split('@font-face')[0];
    },
  }],
  root: '.',
  publicDir: 'public',
  server: { port: 5174 },
});
