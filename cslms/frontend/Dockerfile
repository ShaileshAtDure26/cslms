# syntax=docker/dockerfile:1
FROM node:22-alpine AS build
WORKDIR /src
COPY package.json package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY . .
RUN npm run build

FROM nginxinc/nginx-unprivileged:1.27-alpine
# Rendered by the image entrypoint (envsubst of defined env vars only; nginx $vars are untouched).
COPY nginx.conf /etc/nginx/templates/default.conf.template
ENV CSLMS_API_UPSTREAM=api:8000 CSLMS_DNS_RESOLVER=127.0.0.11
COPY --from=build /src/dist /usr/share/nginx/html
EXPOSE 8080
