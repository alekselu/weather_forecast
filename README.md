# Weather Forecast

Сервис прогноза погоды: FastAPI, PostgreSQL, SARIMAX, React. Локально запускается через Docker Compose. Для OpenStack есть single-click развёртывание в Kubernetes (k0s) через Terraform и Ansible.

Коллеге для проверки стенда и повторного запуска: [`docs/colleague-run.md`](docs/colleague-run.md). Приёмка уже развёрнутой системы: [`docs/acceptance-run.md`](docs/acceptance-run.md). Сценарий показа: [`docs/demo-run.md`](docs/demo-run.md).

## Запуск для проверки

Краткий порядок для коллеги:

1. Подключить OpenVPN и проверить Keystone.
2. Для уже поднятого стенда открыть `http://192.168.24.34:30080/weather-forecast/` и `/ready`. Если internal IP недоступен, использовать SSH jump.
3. Для локальной разработки: `docker compose up --build`.
4. Для нового OpenStack-развёртывания: `./deploy.sh deploy` или `.\deploy.ps1 -Command deploy`.

Полный текст: [`docs/colleague-run.md`](docs/colleague-run.md).

## Локальный запуск

```bash
cp .env.example .env
docker compose up --build
```

- UI: http://localhost/weather-forecast
- API: http://localhost:8000/forecast
- Health: http://localhost:8000/health
- Ready: http://localhost:8000/ready

Локальный Compose запускает отдельный bootstrap-job для первичного ввода данных и обучения после миграций. API загружает опубликованную модель из общего volume. Compose сохраняет bind-mount и Vite/uvicorn reload для разработки. Production-образы используются в Kubernetes.

## Архитектура в OpenStack

Кластер создаётся отдельно от существующих машин `anemia-k8s` и `automl-server`.

```mermaid
flowchart TB
  subgraph openstack [OpenStack student-net]
    cp[control plane + floating IP]
    w1[worker 1]
    w2[worker 2]
  end
  subgraph k0s [k0s / weather-forecast]
    fe[frontend NodePort 30080]
    api[FastAPI replicas]
    pg[(PostgreSQL)]
    minio[(MinIO)]
    coord[training coordinator]
    jobs[Indexed training Jobs]
  end
  cp --- w1
  cp --- w2
  fe --> api
  api --> pg
  api --> minio
  coord --> jobs
  jobs --> pg
  jobs --> minio
```

Обучение вынесено из процесса API. Coordinator режет задачи по паре город × параметр × гранулярность (daily/hourly) и запускает Indexed Job. Статусы run/task и указатель активной версии модели хранятся в PostgreSQL. Артефакты версий лежат в MinIO. Inference-реплики периодически читают активную версию и атомарно подменяют ансамбль в памяти. Пока идёт переобучение, прогноз использует предыдущую версию.

```mermaid
sequenceDiagram
  participant Trigger as API or CronJob
  participant Coord as Coordinator
  participant Jobs as Training Jobs
  participant Store as MinIO
  participant DB as PostgreSQL
  participant API as Inference replicas
  Trigger->>DB: create run if no duplicate
  Coord->>Jobs: Indexed Job city x target x granularity
  Jobs->>Store: save task artifacts
  Jobs->>DB: task status and metrics
  Coord->>Store: assemble and validate ensemble
  Coord->>DB: publish active version
  API->>DB: poll active version
  API->>Store: load ensemble
  API->>API: atomic in-memory swap
```

Обновление моделей одного города мержится в копию текущего ансамбля и не удаляет модели остальных городов. При ошибке обучения, публикации или загрузки активной остаётся предыдущая версия. Откат: `POST /models/rollback`.

## Подключение к OpenStack

Нужен OpenVPN-профиль стенда. В профиле должна быть строка:

```text
data-ciphers AES-256-GCM:AES-128-GCM:CHACHA20-POLY1305:AES-256-CBC
```

Клиент OpenVPN в Windows обычно стабильнее, чем в WSL. После туннеля должен открываться Keystone `https://cloud.crplab.ru:5000/v3`.

Учётные данные можно переиспользовать из соседнего `cloud-project`:

- OpenStack `.env` (`OS_AUTH_URL`, `OS_USERNAME`, `OS_PASSWORD`, `OS_PROJECT_NAME`, ...)
- VPN-профиль `.ovpn`
- SSH-ключ
- при необходимости kubeconfig

`deploy.sh` ищет `../cloud-project/.env` (поддерживается и прежнее имя `cloud_project`). Для отдельного worktree задайте `CLOUD_PROJECT_ENV` или параметр `-CloudProjectEnv` в PowerShell. Локальный `.env` имеет приоритет. Значения секретов не печатаются и не коммитятся.

Новый кластер использует Calico VXLAN с сохранением Neutron port security. Системные образы k0s загружаются в airgap bundle до создания VM. [Сеть k0s](https://docs.k0sproject.io/head/networking/), [поставка системных образов](https://docs.k0sproject.io/v1.34.7%2Bk0s.0/airgap-install/). Для существующего кластера с другой CNI требуется отдельная миграция, update её не переключает.

`deploy.sh` перед созданием VM собирает `.deploy/k0s-images.tar`. На новой ноде без этого архива Ansible останавливается: при закрытых публичных реестрах k0s иначе не получит системные образы. На уже установленном кластере отсутствие локального bundle не блокирует update. Flavor задаётся переменными `CONTROL_FLAVOR` и `WORKER_FLAVOR` (по умолчанию `m1.medium`). Если Nova отвечает `No valid host was found`, можно повторить запуск с `m1.small`.

Перед первым `apply` проверьте квоты, floating IP, flavor и сеть `student-net`. Чужие VM, security groups и FIP не изменяются.

## Single-click deployment

Можно также запускать развёртывание из Jenkins через Pipeline Job с параметрами, отдельными этапами Terraform и Ansible, проверкой прогноза и журналом запуска. Инструкция: [Jenkins deployment](docs/jenkins-deployment.md).

Требования: Ubuntu WSL или Linux, Python 3 с venv, SSH, curl и Docker. Команда setup устанавливает Terraform и Ansible в пользовательский каталог `~/.local/share/weather-forecast-tools`; deploy автоматически использует эти инструменты. При отключённом Docker положите полный набор tar-архивов в `.deploy/images/`.

Windows:

```powershell
# Один раз установить инструменты
.\deploy.ps1 -Command setup -Distribution Ubuntu
# Подключить OpenVPN и проверить доступность уже работающего стенда
$env:WEATHER_ENDPOINT = "http://192.168.24.34:30080"
.\deploy.ps1 -Command check -CloudProjectEnv "C:\WORK\cloud-project\.env"
# Для новой инфраструктуры после проверки
.\deploy.ps1 -Command deploy -CloudProjectEnv "C:\WORK\cloud-project\.env"
```

Linux / WSL при уже поднятом VPN:

```bash
bash deploy.sh setup
export CLOUD_PROJECT_ENV=/path/to/cloud-project/.env
bash deploy.sh check
bash deploy.sh deploy
# или
make deploy
```

Другие команды:

```bash
./deploy.sh status
./deploy.sh update
WORKERS=3 ./deploy.sh scale
./deploy.sh destroy
CONTROL_FLAVOR=m1.small WORKER_FLAVOR=m1.small WORKERS=1 ./deploy.sh deploy
```

Повторный `deploy`/`update` обновляет образы и манифесты и сохраняет PVC PostgreSQL и MinIO. `destroy` работает с ресурсами текущего Terraform state. Уменьшение числа worker VM требует переноса node-local PVC и drain нод.

После деплоя:

- Если есть floating IP: `http://<floating-ip>:30080/weather-forecast/`
- Если floating IP нет: `http://<internal-ip-control-plane>:30080/weather-forecast/` через VPN
- API: тот же хост, путь `/forecast`

Если internal IP недоступен напрямую, задайте `SSH_JUMP_HOST` (например существующий bastion/FIP) — `deploy.sh` пропишет ProxyCommand в inventory. Worker-ноды доступны через control plane или jump host.

## Переменные окружения приложения

| Переменная | Назначение |
|---|---|
| `DATABASE_URL` | SQLAlchemy / Alembic |
| `MODEL_PATH` | локальный каталог артефактов |
| `TRAINING_BACKEND` | `local` или `k8s` |
| `ARTIFACT_BACKEND` | `local` или `minio` |
| `TRAINING_PARALLELISM` | верхний предел одновременно выполняемых training tasks |
| `TRAINING_TASKS_PER_WORKER` | целевое число задач на один параллельный слот; `0` оставляет фиксированный параллелизм |
| `TRAINING_ALGORITHM` | sarimax (по умолчанию) или xgboost |
| `TRAINING_TUNING_TRIALS` | число Optuna trials на задачу; 0 отключает подбор |
| `TRAINING_HOURLY_HISTORY_DAYS` | часовая история, по умолчанию 90 дней |
| `TRAINING_SPREAD_POLICY` | ScheduleAnyway или DoNotSchedule |
| `TRAINING_CPU_REQUEST/LIMIT`, `TRAINING_MEMORY_REQUEST/LIMIT` | ресурсы training pod |
| `MINIO_*` | доступ к хранилищу артефактов |
| `AUTO_TRAIN_ON_START` | локальный bootstrap обучения |

## Масштабирование worker nodes

```bash
WORKERS=3 ./deploy.sh scale
```

Terraform увеличивает `worker_count` без пересоздания control plane. Ansible присоединяет новые ноды к k0s. Параллелизм задаётся `TRAINING_PARALLELISM` в `k8s/configmap.yaml`. Topology spread распределяет training pods по hostname при наличии ресурсов. Для строгого распределения можно задать `TRAINING_SPREAD_POLICY=DoNotSchedule` и обеспечить свободные CPU и память на обеих нодах.

При `TRAINING_TASKS_PER_WORKER=12` координатор определяет параллелизм по числу реально сформированных задач: `min(TRAINING_PARALLELISM, ceil(tasks / 12))` (не менее одного). Выбранное значение сохраняется в `training_runs.parallelism` при создании задач и переиспользуется при восстановлении run. Например, при пределе 4 наборы из 10, 23 и 46 задач получают соответственно 1, 2 и 4 параллельных слота. Для текущего двухнодового стенда предел оставлен 2. Kubernetes планирует pods в рамках requests/limits; новые VM автоматически не создаются.

## Проверка масштабируемости

После обновления стенда 20.12.2026 набор daily+hourly SARIMAX-задач занял 291 с при `TRAINING_PARALLELISM=1` и 187 с при `TRAINING_PARALLELISM=2`. Bootstrap Job распределил training pods по обеим нодам. Подробности: [`docs/verification-report.md`](docs/verification-report.md).

## Диагностика

- `GET /health` — диагностический статус, HTTP 200 даже без модели
- `GET /ready` — 200 только если модель загружена
- `GET /live` — процесс API жив
- `POST /retrain` — `started` или `already_running`
- На control plane: `sudo k0s kubectl -n weather-forecast get pods,jobs,cronjobs`
- Если `kubectl` с ноутбука отвергает сертификат, проверьте chrony: на прошлом стенде часы VM уезжали
- Образы на стенд передаются через `docker save` и `k0s ctr images import`, потому что у VM слабый выход в интернет

## Тесты

```bash
pytest -m "not integration"
```

Новые сценарии распределённого обучения: `tests/ml/test_distributed_training.py`.

Выбор алгоритма и число trials фиксируются в PostgreSQL при создании run. Для XGBoost требуется как минимум 32 наблюдения на временной ряд (при подборе гиперпараметров минимум 128). Для SARIMAX с подбором требуется не менее 30. Каждая задача обучает указанную модель независимо; после изменения конфигурации запустите переобучение. Образы Linux используют CPU-вариант XGBoost. [Руководство XGBoost](https://xgboost.readthedocs.io/en/stable/install.html).
