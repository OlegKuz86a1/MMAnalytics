import path from 'node:path';
import {defineConfig, mergeConfig} from 'vite';
import home from './vite.home.config.js';

// Share the actual workspace assets, transforms and same-origin API with the home build.
const native = process.env.MMA_DEV_NATIVE === '1';
const api = native ? 'http://127.0.0.1:18080' : 'http://api:8000';
export default mergeConfig(home, defineConfig({
  plugins: [{
    name: 'mma-development-entry',
    transform(code, id) {
      if (id.endsWith('/front/src/workspace.js')) {
        return code.replace('Домашний сервер', 'Среда разработки');
      }
    },
    configureServer(server) {
      server.middlewares.use((request, _response, next) => {
        if (request.url?.split('?')[0] === '/') {
          request.url = '/workbench.html' + request.url.slice(1);
        }
        next();
      });
    },
  }],
  server: {
    host: native ? '127.0.0.1' : '0.0.0.0',
    port: native ? 15178 : 5173,
    strictPort: true,
    watch: {usePolling: true, interval: 450},
    fs: {allow: [process.cwd(), path.resolve('../prototype')]},
    proxy: {'/api/': api, '/health': api},
  },
}));
