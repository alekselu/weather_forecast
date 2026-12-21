# Демонстрация готового стенда weather_forecast

Сценарий для показа уже развёрнутой системы. Команды копируются сверху вниз. Секреты, пароли и ключи не печатайте.

Адреса на 21.12.2026:

- control plane: `192.168.24.34`
- worker: `192.168.24.64`
- UI: http://192.168.24.34:30080/weather-forecast/
- Horizon: https://cloud.crplab.ru
- Keystone: https://cloud.crplab.ru:5000/v3

SSH-ключ: `/home/eager_beaver/universcity/cloud_project/secrets/anemia-k8s`, пользователь `ubuntu`.

## 1. Доступ

Где выполнять: ноутбук / WSL после OpenVPN.

```bash
curl -sS -m 10 -o /dev/null -w "%{http_code}\n" https://cloud.crplab.ru:5000/v3
ssh -i /home/eager_beaver/universcity/cloud_project/secrets/anemia-k8s -o IdentitiesOnly=yes ubuntu@192.168.24.34
```

Ожидается: Keystone HTTP 200/300 и приглашение `ubuntu@weather-forecast-cp`.

Если SSH timeout: нет VPN или VM недоступна. Jump нужен только если internal IP не открывается:

```bash
ssh -i /home/eager_beaver/universcity/cloud_project/secrets/anemia-k8s -o IdentitiesOnly=yes -J ubuntu@185.216.204.167 ubuntu@192.168.24.34
```

Дальше команды Kubernetes выполняются уже на control plane, если не сказано иное.

## 2. OpenStack

Где выполнять: WSL, каталог репозитория. Terraform state уже есть локально.

```bash
terraform -chdir=infra/terraform output
```

Ожидается: `control_internal_ip = 192.168.24.34`, worker `192.168.24.64`.

Проверка VM и port security без печати секретов:

```bash
python3 - <<'PY'
import json, ssl, urllib.request
from pathlib import Path

def load_env(path):
    vals = {}
    for line in Path(path).read_text().splitlines():
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        vals[k.strip()] = v.strip().strip('"').strip("'")
    return vals

env = load_env("/home/eager_beaver/universcity/cloud_project/.env")
auth_url = env["OS_AUTH_URL"].rstrip("/")
token_url = auth_url + ("/auth/tokens" if auth_url.endswith("/v3") else "/v3/auth/tokens")
body = {"auth": {"identity": {"methods": ["password"], "password": {"user": {
    "name": env["OS_USERNAME"], "domain": {"name": env.get("OS_USER_DOMAIN_NAME", "Default")},
    "password": env["OS_PASSWORD"]}}},
    "scope": {"project": {"name": env.get("OS_PROJECT_NAME", "student"),
                          "domain": {"name": env.get("OS_USER_DOMAIN_NAME", "Default")}}}}}
ctx = ssl.create_default_context()
req = urllib.request.Request(token_url, data=json.dumps(body).encode(), headers={"Content-Type": "application/json"})
with urllib.request.urlopen(req, timeout=20, context=ctx) as resp:
    token = resp.headers.get("X-Subject-Token")
    catalog = json.loads(resp.read().decode())
compute = network = None
for svc in catalog["token"]["catalog"]:
    for ep in svc.get("endpoints", []):
        if ep.get("interface") != "public":
            continue
        if svc.get("type") == "compute":
            compute = ep["url"].rstrip("/")
        if svc.get("type") == "network":
            network = ep["url"].rstrip("/")
headers = {"X-Auth-Token": token}

def get(url):
    r = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(r, timeout=20, context=ctx) as resp:
        return json.loads(resp.read().decode())

servers = [s for s in get(compute + "/servers/detail")["servers"] if str(s.get("name","")).startswith("weather-forecast")]
ids = {s["id"]: s for s in servers}
for s in servers:
    flavor = (s.get("flavor") or {}).get("original_name") or (s.get("flavor") or {}).get("id")
    print(s["name"], s["status"], flavor)
for port in get(network + "/v2.0/ports")["ports"]:
    server = ids.get(port.get("device_id"))
    if server:
        print(server["name"], "port_security_enabled=", port.get("port_security_enabled"))
PY
```

Ожидается: обе VM `ACTIVE`, у портов `port_security_enabled=True`.

Автоматическая проверка готового стенда:

```bash
bash scripts/acceptance/00-verify-artifacts.sh
bash scripts/acceptance/01-finish-cluster.sh
bash scripts/acceptance/02-verify-stand.sh
```

## 3. Kubernetes / k0s

Где выполнять: SSH на `ubuntu@192.168.24.34`.

```bash
sudo k0s kubectl get nodes -o wide
sudo k0s kubectl -n kube-system get pods
sudo k0s kubectl -n weather-forecast get pods,svc,pvc,jobs,cronjobs
```

Ожидается:

- `weather-forecast-cp` и `weather-forecast-worker-1` в `Ready`
- `calico-node` и `calico-kube-controllers` в `Running`
- PVC `postgres-data` и `minio-data` в `Bound`
- frontend, api, postgres, minio в `Running`
- Job `bootstrap` в `Complete`

Если нода `NotReady`, смотрите `sudo k0s kubectl describe node <name>`. Если PVC `Pending`, на ноде нет импортированных `busybox` / `local-path-provisioner`.

## 4. Приложение прогноза

Где выполнять: браузер или WSL/control plane.

Откройте http://192.168.24.34:30080/weather-forecast/

```bash
curl -sS http://192.168.24.34:30080/live; echo
curl -sS http://192.168.24.34:30080/health; echo
curl -sS http://192.168.24.34:30080/ready; echo
DAY=$(date -d tomorrow +%F)
curl -sS "http://192.168.24.34:30080/forecast?city=Saint%20Petersburg&params=temperature_2m_mean&params=rain_sum&params=temperature_2m&params=rain&start_date=${DAY}&end_date=${DAY}"
echo
```

Ожидается:

- `/live` → `{"status":"ok"}`
- `/ready` → HTTP 200 и `"model_loaded": true`
- `/forecast` → HTTP 200, в `payload.daily` есть `temperature_2m_mean` и `rain_sum`, в `payload.hourly` есть 24 значения `temperature_2m` и `rain`

Если `/ready` = 502, API pod не Ready. Если 503 и `"model_loaded": false`, модель не опубликована: смотрите `training_runs` и `model_versions` в PostgreSQL.

Дополнительно на защите, по желанию:

```bash
curl -sS -X POST http://192.168.24.34:30080/retrain; echo
curl -sS -X POST http://192.168.24.34:30080/retrain; echo
curl -sS "http://192.168.24.34:30080/forecast?city=Saint%20Petersburg&params=temperature_2m_mean&start_date=${DAY}&end_date=${DAY}"; echo
curl -sS -X POST http://192.168.24.34:30080/models/rollback; echo
```

Ожидается: первый `/retrain` → `started`, второй → `already_running`, прогноз во время обучения остаётся HTTP 200, rollback возвращает предыдущую версию.

## 5. Что на этой приёмке не запускать

Не выполняйте `./deploy.sh deploy`, `update`, `scale` и `destroy` на текущем prefix `weather-forecast`: система уже развёрнута, показ идёт по живому стенду.

## 6. Single-click на втором кластере

Текущий стенд `weather-forecast-*` оставляем живым. Single-click показывается отдельно на prefix `weather-sc` с собственным Terraform state `infra/terraform/states/weather-sc.tfstate`.

Сначала проверка без запуска:

```bash
bash scripts/demo-single-click-verify.sh
```

Ожидается `STEP single-click-verify PASSED`. Этот скрипт не создаёт VM.

Сам показ, когда его отдельно запустят:

```bash
bash scripts/demo-single-click.sh
```

Обёртка вызывает `./deploy.sh deploy` с `NAME_PREFIX=weather-sc`, `WORKERS=1`, `WORKER_FLAVOR=m1.small` и прямым SSH. В логе печатаются команды и ответы: Terraform, `kubectl get nodes/pods/pvc/jobs`, SQL модели, `curl /ready` и `/forecast`.

Перед созданием VM скрипт проверяет leftover только prefix `weather-sc`: VM `weather-sc-*`, security group `weather-sc-sg` и state `infra/terraform/states/weather-sc.tfstate`. Если они есть, запуск без флага печатает предупреждение и останавливается.

Повторный чистый показ:

```bash
bash scripts/demo-single-click.sh --force
```

`--force` удаляет только ресурсы `weather-sc` через isolated state, проверяет что их больше нет, затем заново деплоит. Живой стенд `weather-forecast-*` не удаляется.

Не используйте обычный `./deploy.sh destroy` для этой демонстрации: default destroy работает с state текущего стенда `weather-forecast`. Если в OpenStack есть `weather-sc-*`, а isolated state отсутствует, скрипт останавливается даже с `--force`.
