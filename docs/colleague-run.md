# Рекомендация по запуску для коллеги

Этот гайд нужен, чтобы проверить уже поднятый стенд или повторить развёртывание. Секреты, VPN-профиль, SSH-ключи и Terraform state в Git не кладутся.

Репозиторий: ветка `feat/openstack-k8s-deploy`, PR https://github.com/alekselu/weather_forecast/pull/67.

## Что взять с собой

Рядом с клоном удобно держать соседний `cloud-project`:

- OpenStack `.env` (`OS_AUTH_URL`, `OS_USERNAME`, `OS_PASSWORD`, `OS_PROJECT_NAME`)
- VPN-профиль `.ovpn`
- SSH-ключ для VM

`deploy.sh` ищет `../cloud-project/.env` (поддерживается и прежнее имя `cloud_project`). Для отдельного worktree задайте `CLOUD_PROJECT_ENV` или параметр `-CloudProjectEnv` в PowerShell. Локальный `.env` имеет приоритет. Значения секретов не печатайте и не коммитьте.

Нужны: OpenVPN, Terraform, Ansible, SSH, curl, Python 3, Docker для сборки образов. Если Docker недоступен, заранее положите tar-архивы в `.deploy/images/`.

Клиент OpenVPN в Windows обычно стабильнее, чем в WSL. После туннеля должен открываться Keystone `https://cloud.crplab.ru:5000/v3`. В профиле должна быть строка:

```text
data-ciphers AES-256-GCM:AES-128-GCM:CHACHA20-POLY1305:AES-256-CBC
```

Не изменяйте существующие VM `anemia-k8s` и `automl-server`. `anemia-k8s` можно использовать только как SSH jump, если internal IP стенда с VPN не открывается.

## Быстрая проверка уже поднятого стенда

На 20.12.2026 стенд был живой:

- frontend: NodePort `30080`, путь `/weather-forecast/`
- API: `/forecast`, `/health`, `/ready`, `/live`
- control plane k0s: `weather-forecast-worker-2` / `192.168.24.155`
- worker: `weather-forecast-cp` / `192.168.24.49`

Floating IP нет. На Windows сначала импортируйте профиль `C:\WORK\cloud-project\anemia-for-colleague\vpn\student.ovpn` и подключитесь. Для проверки Keystone и уже работающего API из выбранной Ubuntu WSL:

```powershell
$env:WEATHER_ENDPOINT = "http://192.168.24.155:30080"
.\deploy.ps1 -Command check -Distribution Ubuntu -CloudProjectEnv "C:\WORK\cloud-project\.env"
```

Эта команда не создаёт облачных ресурсов. Для прямого доступа к UI откройте http://192.168.24.155:30080/weather-forecast/. Дальше можно проверить internal IP control plane:

```bash
curl -sS -m 10 http://192.168.24.155:30080/ready
curl -sS -m 10 -o /dev/null -w "%{http_code}\n" http://192.168.24.155:30080/weather-forecast/
curl -sS -m 20 "http://192.168.24.155:30080/forecast?city=Saint%20Petersburg&params=temperature_2m_mean&start_date=2026-12-21&end_date=2026-12-21"
```

Ожидается `/ready` = 200 и `"model_loaded": true`. Для `/forecast` обязательны `start_date` и `end_date` либо устаревший параметр `time`.

Если internal IP с вашей машины не открывается, зайдите через jump и проверьте уже на control plane:

```bash
# подставьте свой jump host и ключ; ключ в Git не хранится
ssh -J ubuntu@<jump-host> ubuntu@192.168.24.155
curl -sS http://127.0.0.1:30080/ready
sudo k0s kubectl -n weather-forecast get pods,jobs,cronjobs
```

На живом стенде не запускайте `terraform apply` без необходимости: в локальном state может остаться удалённый `weather-forecast-worker-1`, и apply попытается создать его снова.

## Локальный запуск без OpenStack

```bash
cp .env.example .env
docker compose up --build
```

- UI: http://localhost/weather-forecast
- API: http://localhost:8000/forecast
- Ready: http://localhost:8000/ready

## Повторное развёртывание в OpenStack

Перед `apply` проверьте квоты, flavor и свободные floating IP. Сеть: `student-net`. Чужие VM, security groups и FIP не трогайте.

Linux / WSL при уже поднятом VPN:

```bash
chmod +x deploy.sh
export SSH_KEY_PATH=/path/to/private-key
export CLOUD_PROJECT_ENV=/path/to/cloud-project/.env
# SSH_JUMP_HOST задаётся только при необходимости
./deploy.sh deploy
```

Windows: сначала OpenVPN, затем:

```powershell
.\deploy.ps1 -Command setup -Distribution Ubuntu
.\deploy.ps1 -Command deploy -Distribution Ubuntu -CloudProjectEnv "C:\WORK\cloud-project\.env"
```

Полезные команды:

```bash
./deploy.sh status
./deploy.sh update
WORKERS=2 ./deploy.sh scale
./deploy.sh destroy
```

`update` пересобирает образы и накатывает Ansible, PVC PostgreSQL и MinIO сохраняются. `destroy` работает с ресурсами текущего Terraform state. Уменьшение числа worker VM требует переноса node-local PVC и drain нод.

После деплоя `deploy.sh` печатает адреса frontend и API. Если FIP нет, используйте internal IP control plane через VPN или jump.

## Если что-то не поднялось

- Keystone недоступен: VPN не подключён или профиль без AES-256-GCM.
- Ansible не достучался до `192.168.24.0/24`: задайте `SSH_JUMP_HOST`.
- PVC `Pending`: на ноды не импортированы `busybox` / `local-path-provisioner`.
- `/ready` = 503: модель ещё не опубликована, смотрите Job `bootstrap` и `weather-train-*`.
- Training Job падает на `uv_index_max`: archive Open-Meteo часто отдаёт пустой UV, нужен backfill из forecast API.
- Новый кластер использует Calico VXLAN с действующей Neutron port security. Существующий кластер с другой CNI нельзя переключать на новую CNI обычным update. [Документация k0s](https://docs.k0sproject.io/head/networking/).

Подробные результаты проверки: [`docs/verification-report.md`](verification-report.md).


### Поведение после исправлений

Setup устанавливает Terraform 1.10.5 и Ansible Core 2.19.4 в отдельный пользовательский каталог Ubuntu. Windows-обёртка явно выбирает дистрибутив и преобразует пути через WSL. Проверка check не требует установки этих инструментов. Для первичной сборки образов необходим запущенный Docker Desktop либо полный набор готовых архивов.

Для уже существующего стенда с переставленными ролями VM сначала подготовьте inventory с фактическим распределением ролей. Update сохраняет существующие Kubernetes Secrets и PVC и инициирует rollout только при смене вычисленного digest образа.
