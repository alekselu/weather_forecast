# Отчёт о проверке OpenStack/k0s стенда

Дата первичной проверки: 20 декабря 2026. Ниже сначала сохранены результаты первого живого стенда. Повторная проверка после исправлений коллеги записана в конце файла.

Стенд поднимался отдельно от `anemia-k8s` и `automl-server`. Существующие VM не изменялись; `anemia-k8s` использовался только как SSH jump.

## Стенд

| Параметр | Факт |
|---|---|
| Сеть | `student-net` |
| Ноды | 2 Ready: `weather-forecast-worker-2` (`192.168.24.155`, k0s control-plane, `m1.medium`), `weather-forecast-cp` (`192.168.24.49`, worker, `m1.small`) |
| Floating IP | нет свободных FIP |
| Доступ | VPN + SSH jump через `anemia-k8s` |
| Хранилище | local-path PVC для PostgreSQL и MinIO, оба Bound |
| Образы | `docker save` + `k0s ctr images import` |
| MinIO | `bitnamilegacy/minio`, tag `minio/minio:latest` |

`weather-forecast-worker-1` не создался: Nova `No valid host was found`. Инстанс в ERROR удалён. Полный `terraform apply` после этого не запускался, чтобы не пересоздавать живые VM.

На этом OpenStack pod-трафик между нодами заработал только после отключения Neutron port security. `allowed_address_pairs` API принимал, dataplane их не применял.

Роли VM и k0s разошлись: из-за capacity control plane оказался на `weather-forecast-worker-2`. Inventory для живого стенда указывает эту VM как control.

## Что проверялось

Команды выполнялись на control plane через jump:

```bash
curl http://127.0.0.1:30080/live
curl http://127.0.0.1:30080/health
curl http://127.0.0.1:30080/ready
curl "http://127.0.0.1:30080/forecast?city=Saint%20Petersburg&params=temperature_2m_mean&params=rain_sum&start_date=2026-12-21&end_date=2026-12-21"
curl -X POST http://127.0.0.1:30080/retrain
```

Локально: `pytest tests/ml/test_distributed_training.py tests/ml/test_trainer.py tests/integration/test_ml_endpoints.py tests/integration/test_forecast_endpoint.py` — 73 passed.

## Результаты

| Сценарий ТЗ §10 | Результат |
|---|---|
| Frontend, API, PostgreSQL | `/live`, `/health`, `/ready`, frontend `/weather-forecast/` отвечают; Postgres Running |
| Прогноз | HTTP 200, `temperature_2m_mean=[1.09]`, `rain_sum=[3.07]` для Saint Petersburg |
| Параллельное обучение | Indexed Job, `TRAINING_PARALLELISM=2`, 13/13 tasks succeeded |
| Распределение pods по нодам | API replicas есть на обеих нодах. Training pods в успешных run садились на `weather-forecast-worker-2`: на `m1.small` уже были Postgres, MinIO и API, лимиты памяти были близки к потолку |
| Повторный `/retrain` | первый `started`, второй `already_running` |
| Прогноз во время retrain | HTTP 200, модель предыдущей версии |
| Новая версия на всех API replicas | 4/4 реплики отдали одну и ту же `model_version` после публикации |
| Restart API pod | после rollout `/ready` 200, прогноз 200 |
| Неуспешный run | Job удалён во время run 12; active version осталась `20261220T085748`, run 12 `failed` |
| Повторный apply манифестов | PVC names/volumes не изменились, в `weather_daily` осталось 30 строк |
| Duplicate city run | unit-тест `test_duplicate_city_run_rejected` |

Bootstrap на стенде сначала падал: ingest писал только 3 температурных поля, archive Open-Meteo не отдаёт `uv_index_max`. После расширения daily ingest, upsert и backfill UV обучение прошло.

## Масштабируемость

Один и тот же набор Saint Petersburg × 13 daily targets, реальное SARIMAX-обучение:

| TRAINING_PARALLELISM | Время coordinator Job |
|---|---|
| 1 | 146 с |
| 2 | 91 с |

Ускорение около 1.6×. Третьей VM нет, оба trainer pod в измерении работали на одной ноде `m1.medium`. Это проверка параллелизма pods, не scale-out на несколько worker nodes.

## Ограничения

- Нет floating IP и прямого VPN-доступа к internal IP.
- Только 2 живые VM, роли control-plane/worker переставлены относительно Terraform names.
- Neutron port security на портах кластера выключен.
- Distributed path обучает daily SARIMAX. Hourly и XGBoost/Optuna в Indexed Job не входят.
- Полный `./deploy.sh deploy` с нуля после частичного стенда не повторялся: `terraform apply` мог попытаться создать worker-1 заново.
- `tests/integration/test_async_router.py` не собирается: импорт `app.router.async_router` отсутствует в текущем дереве. Это старый тест, не новый distributed path.

## Повторная проверка после исправлений

20.12.2026 стенд обновлён Ansible без `terraform apply` и без смены CNI. Миграции дошли до `d9e4c310b852`. PVC сохранились. `/ready` вернул новую версию модели. `/forecast` для Saint Petersburg вернул 1 daily и 24 hourly значения.

Повторный `/retrain`: `started`, затем `already_running`. Прогноз во время retrain: HTTP 200. `POST /models/rollback` вернул предыдущую версию. После публикации все API-реплики сошлись на одной `model_version`.

Bootstrap Job `weather-train-15-2611f4da` завершил 23/23 tasks: 12 pods на `weather-forecast-cp`, 11 на `weather-forecast-worker-2`. Более поздний bench-p2 снова упаковал pods на `m1.medium`, когда на меньшей ноде не хватило свободных ресурсов.

| TRAINING_PARALLELISM | Время coordinator Job, daily+hourly |
|---|---|
| 1 | 291 с |
| 2 | 187 с |

Локально после pull: `pytest -m "not integration"` — 175 passed, 7 deselected.
