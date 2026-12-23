# План защиты weather_forecast

Продолжительность основной части — 10–12 минут. Если на защите разрешён повторный in-place deployment, на него потребуется дополнительное время. Успешные логи уже сохранены в Jenkins, поэтому рассказ можно провести без ожидания нового запуска.

## 1. Общая часть (3–4 минуты)

### Сервис и задача проекта (1 минута)

**Рассказать.** Сервис получает исторические погодные данные Open-Meteo, обучает модели SARIMAX по городу и каждому целевому погодному показателю, публикует версию моделей и предоставляет дневные и почасовые прогнозы через API и React frontend. Распределённый путь также поддерживает XGBoost и настройку гиперпараметров; на текущем стенде проверен SARIMAX.

**Показать.** Открыть [frontend](http://192.168.24.34:30080/weather-forecast/), выбрать Санкт-Петербург, параметр температуры и ближайшую дату. Открыть [Swagger](http://192.168.24.34:30080/docs) и [readiness](http://192.168.24.34:30080/ready). В `/ready` видна загруженная версия модели.

### Архитектура и единая команда (1 минута)

**Рассказать.** Jenkins принимает параметры и управляет этапами. Terraform создаёт VM, security groups и Ansible inventory. Ansible устанавливает k0s, присоединяет worker, доставляет образы и применяет Kubernetes-манифесты. Kubernetes запускает FastAPI, frontend, PostgreSQL, MinIO, Job миграций, bootstrap и периодические CronJobs. PostgreSQL хранит историю погоды и состояние обучения, MinIO — версионированные артефакты моделей.

**Показать.** [Схема архитектуры](openstack-architecture.md), локальный Jenkins Dashboard http://127.0.0.1:18088/, затем файлы `Jenkinsfile`, `deploy.sh`, `infra/terraform/main.tf`, `infra/ansible/site.yml` и `k8s/`.

### Обучение и масштабирование (1–2 минуты)

**Рассказать.** Координатор создаёт Indexed Job. Единица работы — город, погодный параметр и гранулярность daily/hourly. Kubernetes автоматически запускает несколько вычислительных pods, пока не выполнен весь набор задач. Работники сохраняют артефакты в MinIO, а состояния и метрики — в PostgreSQL. После проверки координатор публикует новую версию; inference pods загружают её и переключаются атомарно.

В облачном стенде обновлён API-образ через Jenkins Job №3. При `TRAINING_TASKS_PER_WORKER=12` число параллельных слотов рассчитывается по реально сформированной очереди `p = min(Pmax, ceil(N/12))`, не менее 1. `TRAINING_PARALLELISM=2` задаёт верхнюю границу на данном стенде. Выбранное значение хранится в PostgreSQL вместе с training run. Реальные Indexed Jobs получили 10 задач и 1 слот (run 2), 23 задачи и 2 слота (run 3). При пределе 4 локально проверен также набор из 46 задач, получающий 4 слота.

Один trainer запрашивает 500m CPU и 384 MiB памяти, лимиты — 1 CPU и 768 MiB. Topology spread распределяет pods между доступными узлами при наличии ресурсов. Адаптивный предел рассчитывается на каждый новый run. Отдельный autoscaler, меняющий параллелизм внутри уже запущенного run, и Cluster Autoscaler для создания VM не реализованы. При необходимости число VM увеличивается Terraform через параметр `WORKERS`/команду `scale`.

Автоматическое горизонтальное масштабирование реализовано для inference API: HPA масштабирует Deployment между 2 и 4 репликами при целевом CPU utilization 70%. Проверка на стенде показала рабочий HPA с двумя репликами и нагрузкой 10%/70% (показание зависит от момента проверки).

**Показать.** Подключиться к control plane из PowerShell после OpenVPN:

```powershell
ssh.exe -i "C:\WORK\cloud-project\anemia-for-colleague\ssh\anemia-k8s" ubuntu@192.168.24.34
```

В SSH-сессии выполнить команды только для чтения:

```bash
sudo k0s kubectl get nodes
sudo k0s kubectl -n weather-forecast get hpa,cronjobs,jobs
sudo k0s kubectl -n kube-system get deployment metrics-server
sudo k0s kubectl -n weather-forecast get configmap weather-config -o jsonpath='{.data.TRAINING_PARALLELISM}'
echo
sudo k0s kubectl -n weather-forecast get configmap weather-config -o jsonpath='{.data.TRAINING_TASKS_PER_WORKER}'
echo
sudo k0s kubectl -n weather-forecast get jobs -l app=weather-train -o custom-columns=NAME:.metadata.name,TASKS:.spec.completions,PARALLELISM:.spec.parallelism,SUCCEEDED:.status.succeeded
sudo k0s kubectl -n weather-forecast exec postgres-0 -- psql -U weather -d weather -c 'select id,status,parallelism,model_type from training_runs order by id;'
sudo k0s kubectl -n weather-forecast exec postgres-0 -- psql -U weather -d weather -c 'select run_id,granularity,status,count(*) from training_tasks where run_id in (2,3) group by run_id,granularity,status order by run_id,granularity;'
```

**Результат.** Две Ready-ноды, HPA 2–4, run 2 — 10/10 hourly задач, parallelism 1, run 3 — 23/23 задач (13 daily, 10 hourly), parallelism 2. Оба run завершились `succeeded`, опубликована новая активная версия, прежние версии сохранены. Для агрегации в run 2 потребовалась штатная recovery Job после завершения процесса в API с кодом 137; run 3 полностью выполнен отдельным координатором. В историческом измерении идентичного набора задач время при параллелизме 1 составило 291 с, при 2 — 187 с (ускорение 1,56×, сокращение времени 35,7%). В отдельном bootstrap 23 pods завершили задачи на двух узлах (12 и 11). Адаптивную реализацию также можно показать локальным тестом:

```bash
pytest tests/ml/test_distributed_training.py -k 'adaptive_parallelism or k8s_job_spreads_across_hosts' -v
```

## 2. Сценарий A — Terraform plan и безопасная демонстрация (2–3 минуты)

**Цель.** Показать Jenkins, планируемую инфраструктуру, проверку Ansible и работающий сервис. Этот сценарий не меняет облачные ресурсы.

1. Открыть [weather-forecast-demo](http://127.0.0.1:18088/job/weather-forecast-demo/), нажать `Build with Parameters`, оставить `EXISTING_CONTROL_IP=192.168.24.34` и нажать Build. При необходимости использовать [успешный запуск №1](http://127.0.0.1:18088/job/weather-forecast-demo/1/console).
2. Открыть Stage View. Рассказать про preflight (VPN, Keystone, квоты, инструменты и кэш образов).
3. В Terraform plan показать строку `Plan: 14 to add, 0 to change, 0 to destroy`. Это проект двух новых VM и их сетевых ресурсов с отдельным префиксом `weather-defense-demo`. Apply в этой Job отсутствует.
4. Показать синтаксическую проверку Ansible и `PLAY RECAP` с `changed=0`, `failed=0` при read-only проверке существующего стенда. Видны ноды, pods, PVC, версия модели, проверка 1 дневного и 24 почасовых значений.
5. Показать SUCCESS и файл результата в Artifacts с адресами frontend и `/ready`.

**Фраза для заключения.** «Мы реально проверили доступ к инфраструктуре и построили Terraform-план из того же кода, который применяется в deployment. На защите план не применяем, поэтому существующие VM сохраняются».

## 3. Сценарий B — Фактический deployment на существующем кластере (3–4 минуты)

**Цель.** Показать полноценное обновление приложения через Jenkins с сохранением данных и существующих VM.

1. Открыть [weather-forecast-update](http://127.0.0.1:18088/job/weather-forecast-update/), выбрать параметр `CONTROL_IP=192.168.24.34` и `WORKER_IP=192.168.24.64`. Для короткой защиты показать [успешный запуск №3](http://127.0.0.1:18088/job/weather-forecast-update/3/console). Повторное нажатие Build реально обновит приложение; запускайте в согласованное окно, когда нет незавершённого обучения.
2. **Preflight and existing inventory.** Jenkins проверяет окружение и сопоставляет уже существующие Kubernetes-ноды с inventory. Terraform не создаёт и не изменяет VM в этой Job.
3. **Backup and snapshot original data.** Показать счётчики истории, идентификаторы PVC и активную модель в логе. PostgreSQL dump и архив MinIO сохранены на исходных VM в `/var/backups/weather-forecast/jenkins-weather-forecast-update-3`.
4. **Deploy application with Ansible.** Показать передачу/импорт образов, применение ConfigMap, RBAC, PostgreSQL, MinIO, Alembic migrations, frontend, API, CronJobs и bootstrap. Bootstrap обнаруживает уже загруженную дневную и почасовую модель и сохраняет её.
5. **Rolling restart application.** Показать `deployment.apps/api restarted`, `deployment.apps/frontend restarted`, затем статус rollout. Обновляются только application pods, данные находятся на постоянных томах.
6. **Verify readiness and preserved data.** Показать артефакты `before.json` и `after.json` в Jenkins. Успешная Job подтвердила неизменные UID двух Kubernetes-нод, UID/PV двух PVC, UID секрета, активную модель и количество данных. 1098 дневных и 2208 почасовых записей сохранились. Pods API и frontend заменились. После Job frontend и API вернули HTTP 200.

**Фраза для заключения.** «Это реальный deployment приложения на существующих вычислительных ресурсах. Мы не пересоздаём VM и хранилища. Jenkins управляет Ansible, миграциями, bootstrap, обновлением pods и проверкой сохранности данных».

## 4. Сценарий C — Полный single-click deployment с нуля (1–2 минуты)

**Цель.** Объяснить целевой цикл и честно показать его текущее ограничение.

Открыть [weather-forecast-deploy](http://127.0.0.1:18088/job/weather-forecast-deploy/) и [лог последнего полного запуска №9](http://127.0.0.1:18088/job/weather-forecast-deploy/9/console). Показать параметры:

| Параметр | Значение |
|---|---|
| `NAME_PREFIX` | `weather-jenkins` |
| `WORKERS` | `1` |
| `CONTROL_FLAVOR` | `m1.medium` |
| `WORKER_FLAVOR` | `m1.small` |
| `PREFLIGHT_ONLY` | `false` |
| `USE_PREBUILT_IMAGES` | `true` |

**Рассказать по стадиям.** Preflight → build/airgap artifacts → Terraform infrastructure → Ansible Kubernetes cluster → Application, migrations and training → Verify forecast and readiness.

Фактически Preflight и подготовка образов прошли; API и frontend удалось собрать с нуля в Job №5, но для повторных демонстраций использован предварительно проверенный SHA256 кэш. В Job №7, №8 и №9 Terraform дошёл до Nova, которая вернула `No valid host was found` при создании VM. Попытка с двумя `m1.small` также не удалась. Квота проекта на 39 из 50 VM и ресурсы CPU/RAM оставалась доступной, но подходящего физического размещения Nova не предоставила. Неудачные пустые ресурсы очищены по отдельному state, оригинальные VM сохранили свои ID.

**Фраза для заключения.** «Полный pipeline реализован; текущие ограничения OpenStack не позволили завершить новый deployment через Jenkins. Фактический успешный запуск приложения мы показали на существующем кластере, а отдельной Job — Terraform plan и состояние инфраструктуры».

## 5. Дополнительный сценарий — Живое переобучение (по времени)

Для безопасного короткого показа достаточно результатов SQL и графика исторического замера выше. Если требуется продемонстрировать новый run, согласуйте запуск, поскольку он потребляет ресурсы и публикует новую версию модели. Не запускайте одновременно in-place update.

На control plane:

```bash
curl -sS -X POST http://127.0.0.1:30080/retrain
sudo k0s kubectl -n weather-forecast get jobs,pods -l app=weather-train -o wide -w
```

В другом терминале можно проверить `/ready` и дневной/почасовой прогноз, пока обучается новая модель. После завершения сравнить `model_version` в `/ready` и запись `training_runs` в PostgreSQL. Не выдавайте ожидаемый результат за новый фактически проведённый замер. Автоматический CronJob для retrain запускается раз в неделю, для обновления погодных данных — ежедневно, для восстановления незавершённых runs — каждые 15 минут.

## 6. Итог и проверенные материалы

- Сервис доступен через VPN; OpenStack VM, Kubernetes, хранилища и API проверены.
- Single-click orchestrator через Jenkins, Terraform и Ansible реализован. In-place deployment завершён SUCCESS. Полное создание второго кластера требует ресурсов Nova.
- Масштабируемое обучение выполняется Indexed Jobs; в исходном коде добавлен адаптивный выбор параллелизма по размеру очереди. HPA относится к API, автоматического создания новых VM нет.

Источники проекта: [архитектура](openstack-architecture.md), [Jenkins deployment](jenkins-deployment.md), [сценарий исходного стенда](demo-run.md), [проверка полного deployment](../steps/10.md), [успешный in-place deployment](../steps/11.md), `app/ml/training/backends.py`, `k8s/configmap.yaml`, `k8s/api.yaml`, `k8s/cronjobs.yaml`.
