FROM node:22-bookworm-slim
WORKDIR /work/front
COPY front/package.json front/package-lock.json ./
RUN npm ci --no-fund --no-audit && chown -R node:node /work/front
USER node
CMD ["npm","run","dev","--","--config","vite.mac.config.js"]
