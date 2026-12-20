FROM python:3.11-slim AS runtime

WORKDIR /app

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    OMP_NUM_THREADS=1 \
    OPENBLAS_NUM_THREADS=1 \
    MKL_NUM_THREADS=1 \
    NUMEXPR_NUM_THREADS=1

RUN apt-get update && apt-get install -y --no-install-recommends curl libgomp1 \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
# OpenStack flavors use CPUs. Keep the CPU-only XGBoost wheel in images.
RUN sed 's/^xgboost$/xgboost-cpu/' requirements.txt > /tmp/requirements-container.txt \
    && pip install --no-cache-dir -r /tmp/requirements-container.txt \
    && rm /tmp/requirements-container.txt

COPY alembic.ini .
COPY alembic ./alembic
COPY app ./app

FROM runtime AS cron
RUN apt-get update && apt-get install -y --no-install-recommends cron procps \
    && rm -rf /var/lib/apt/lists/*
COPY docker/cron/weather-cron /etc/cron.d/weather-cron
RUN sed -i 's/\r$//' /etc/cron.d/weather-cron \
    && chmod 0644 /etc/cron.d/weather-cron
CMD ["cron", "-f"]

FROM runtime AS api
EXPOSE 8000

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
