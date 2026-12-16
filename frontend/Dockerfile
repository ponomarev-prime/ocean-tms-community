FROM node@sha256:d6aa754f16b3197301076f047b5def2f02ea1dbbc2ca920407d46d7ec7f87b20 AS build
WORKDIR /app/frontend
RUN chown node:node /app/frontend
USER node
COPY --chown=node:node frontend/package*.json ./
RUN npm ci --ignore-scripts --no-audit --no-fund
COPY --chown=node:node frontend ./
COPY --chown=node:node tools/build_ui.mjs tools/test_scenario.mjs tools/test_recovery.mjs tools/test_i18n.mjs /app/tools/
RUN node /app/tools/test_i18n.mjs && node /app/tools/test_scenario.mjs && node /app/tools/test_recovery.mjs && npm run build
FROM nginx@sha256:db35bfc6b2951e7f8a72db5db120288c127ffaeeb4a6d4b95a26fead017d5913
COPY deploy/nginx.conf /etc/nginx/nginx.conf
COPY --from=build /app/frontend/dist /usr/share/nginx/html
USER 101:101
ENTRYPOINT ["nginx"]
CMD ["-g", "daemon off;"]
