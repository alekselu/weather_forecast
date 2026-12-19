FROM node:22.12-alpine AS build
WORKDIR /app
COPY package*.json ./
RUN npm ci
COPY . .
ARG VITE_API_URL=/forecast
ARG FRONTEND_BASE=/weather-forecast
ENV VITE_API_URL=$VITE_API_URL
ENV FRONTEND_BASE=$FRONTEND_BASE
RUN npm run build

FROM nginx:stable-alpine
COPY nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=build /app/dist /usr/share/nginx/html
EXPOSE 80
CMD ["nginx", "-g", "daemon off;"]
