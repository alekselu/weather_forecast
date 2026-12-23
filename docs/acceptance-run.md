# Приёмка уже развёрнутого OpenStack-стенда

Эта проверка смотрит готовую систему. VM не пересоздаются, `deploy`/`update`/`scale` не запускаются, образы повторно не копируются.

Скрипты печатают `[CHECK]`, `[OK]`, `[FAIL]` и пишут лог в `.deploy/acceptance/`. Код выхода `0` означает, что шаг пройден.

Секреты, ключи и `.ovpn` в Git не кладутся.

## Текущий стенд

На 21.12.2026:

- control plane: `weather-forecast-cp` / `192.168.24.34` / `m1.medium`
- worker: `weather-forecast-worker-1` / `192.168.24.64` / `m1.small`
- UI: http://192.168.24.34:30080/weather-forecast/
- API: http://192.168.24.34:30080/ready
- CNI: Calico VXLAN
- Neutron port security: включён
- модель: `20261221T092342-c5648c295f29`

Floating IP нет. Internal IP с этой среды открывались напрямую при поднятом VPN. Если SSH не проходит, используйте jump `anemia-k8s` (`185.216.204.167`).

## Перед запуском

1. Подключите OpenVPN.
2. Проверьте прямой SSH:

```bash
ssh -i /home/eager_beaver/universcity/cloud_project/secrets/anemia-k8s -o IdentitiesOnly=yes ubuntu@192.168.24.34
```

## Порядок проверки готовой системы

```bash
cd ~/universcity/weather_forecast
bash scripts/acceptance/00-verify-artifacts.sh
bash scripts/acceptance/01-finish-cluster.sh
bash scripts/acceptance/02-verify-stand.sh
```

Шаги 03 и 04 (`update` и `scale`) в эту приёмку не входят: система уже развёрнута.

### 00. Образы на VM

Скрипт ничего не копирует. На каждой ноде сверяет размер и SHA256 с локальными файлами и проверяет, что tar читается:

- `/var/lib/k0s/images/weather-forecast-core.tar`
- `/usr/local/bin/k0s`
- `/opt/weather-forecast/images/*.tar`

Успех: `STEP 00-verify-artifacts PASSED`.

### 01. Кластер, bootstrap, `/ready`

Скрипт только проверяет уже установленный k0s, Ready-ноды, Job `bootstrap` и `/ready`. Ansible не запускается.

Успех: `STEP 01-finish-cluster PASSED`.

### 02. OpenStack, Kubernetes и прогноз

Проверяются Ready-ноды, Calico, отсутствие kube-router, `port_security_enabled=true`, PVC `Bound`, frontend, `/ready` и `/forecast` с daily и hourly параметрами.

Успех: `STEP 02-verify-stand PASSED`.

Подробный сценарий показа: [`docs/demo-run.md`](demo-run.md). Проверка готовности single-click без запуска: `bash scripts/demo-single-click-verify.sh`.

## Если шаг упал

- `SSH ... failed`: нет VPN или VM недоступна.
- `sha256` / `size` / `missing`: файл на VM неполный или повреждён. VM не пересоздавайте.
- `bootstrap Job failed`: смотрите `.deploy/acceptance/01-finish-cluster.log`.
- `/ready` `502` или `503`: модель не загружена в API.
- `hourly payload missing`: в запросе `/forecast` нет hourly-параметров вроде `temperature_2m`.
