FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends cron procps libgomp1 \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN sed 's/^xgboost$/xgboost-cpu/' requirements.txt > /tmp/requirements-container.txt \
    && pip install --no-cache-dir -r /tmp/requirements-container.txt \
    && rm /tmp/requirements-container.txt

COPY app ./app
COPY docker/cron/weather-cron /etc/cron.d/weather-cron

RUN sed -i 's/\r$//' /etc/cron.d/weather-cron \
    && echo "" >> /etc/cron.d/weather-cron \
    && chmod 0644 /etc/cron.d/weather-cron

CMD ["cron", "-f"]