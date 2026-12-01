# syntax=docker/dockerfile:1
# Production image for the web app: a static build served by nginx, which also proxies /api
# to the API so the app and API share one origin (the refresh cookie stays SameSite=Strict).

FROM node:22.23.5-bookworm-slim AS build
WORKDIR /app
RUN corepack enable
COPY package.json pnpm-lock.yaml .npmrc ./
RUN pnpm install --frozen-lockfile
COPY . .
RUN pnpm build

FROM nginx:1.27.5-alpine AS runtime
COPY nginx.conf /etc/nginx/nginx.conf
COPY --from=build /app/dist /usr/share/nginx/html
# Runs as the unprivileged nginx user on port 8080; pid and temp files live in /tmp.
USER nginx
EXPOSE 8080
HEALTHCHECK --interval=15s --timeout=3s --retries=5 CMD wget -qO- http://127.0.0.1:8080/healthz || exit 1
