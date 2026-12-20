FROM node:22-alpine AS frontend-build

ARG NPM_REGISTRY=https://registry.npmjs.org

WORKDIR /build
COPY frontend/package*.json ./frontend/
RUN cd frontend && npm ci --registry="${NPM_REGISTRY}"
COPY frontend ./frontend
RUN cd frontend && npm run build

FROM nginx:1.27-alpine

COPY docker/nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=frontend-build /build/frontend/dist /usr/share/nginx/html/admin
