# --- Сборка Angular-приложения ---
FROM node:22-alpine AS builder
WORKDIR /app

COPY app/package.json app/package-lock.json ./
RUN npm ci

COPY app/ ./
RUN npm run build

# --- Отдача статики через nginx ---
FROM nginx:alpine
COPY --from=builder /app/dist/app/browser /usr/share/nginx/html
COPY nginx/default.conf /etc/nginx/conf.d/default.conf

EXPOSE 80
CMD ["nginx", "-g", "daemon off;"]