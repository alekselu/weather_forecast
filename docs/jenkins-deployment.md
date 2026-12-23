# Single-click deployment через Jenkins

Pipeline Job запускает существующие Terraform- и Ansible-конфигурации из корневого `Jenkinsfile`. Кнопка **Build with Parameters → Build** запускает полный цикл.

## 1. Подготовка Jenkins и агента

1. Установите Jenkins LTS с плагинами Pipeline, Git, Credentials Binding, Timestamper и Pipeline: Stage View.
2. Создайте постоянный Linux-агент с меткой `weather-openstack` и одним executor. Для Windows можно использовать агент в Ubuntu WSL под пользователем, который уже запускает деплой из терминала.
3. На агенте должны работать Bash, SSH, Git, Python 3 с venv, curl, Docker и VPN-доступ к Keystone и внутренним адресам OpenStack. Terraform и Ansible устанавливает существующий `deploy.sh setup` в пользовательский каталог во время Preflight. Если Docker недоступен, допускаются заранее подготовленные архивы в `.deploy/images/` рабочего каталога Job.
4. Подключите OpenVPN на Windows или Linux до запуска Job. Проверяйте доступность Keystone **с агента**, на котором выполняется Pipeline. При необходимости укажите параметр `SSH_JUMP_HOST`.

Jenkins controller может находиться на другом компьютере. Агенту нужен доступ к OpenStack, Docker и внешним источникам пакетов и образов. Для демонстрации на локальном Jenkins допустимо назначить метку `weather-openstack` его встроенной ноде, если сам Jenkins работает в Linux/WSL под доверенным пользователем.

Если Jenkins работает на `127.0.0.1:18088` внутри WSL, а Windows не перенаправляет localhost автоматически, используйте локальный TCP relay. Для него нужны Python 3 в Windows и `nc` в Ubuntu.

```powershell
python scripts/jenkins-wsl-relay.py --distribution Ubuntu
```

Откройте http://127.0.0.1:18088/. Relay принимает подключения только с Windows loopback и передаёт их на WSL loopback.

### Локальная установка на компьютере для демонстрации

Jenkins LTS установлен в Ubuntu WSL в `~/.local/share/weather-jenkins/`. Job `weather-forecast-deploy` настроена на локальный Git-репозиторий и ветку `codex/jenkins-openstack-deploy`. Учётные данные внесены в Jenkins Credentials Store с согласия владельца.

- [Открыть Job](http://127.0.0.1:18088/job/weather-forecast-deploy/)
- Пользователь Jenkins — `admin`. Пароль хранится локально вне Git.
- Для запуска controller после перезагрузки выполните в WSL `~/.local/share/weather-jenkins/start.sh`. При необходимости запустите relay из Windows приведённой выше командой.

Первый реальный запуск Job с `PREFLIGHT_ONLY=true` получил квоты OpenStack через VPN. Проверка образов завершилась ошибкой, поскольку Docker daemon недоступен и архивы приложения отсутствуют в workspace. Облачные VM в этом запуске не создавались.

## 2. Credentials

В Jenkins откройте **Manage Jenkins → Credentials** и добавьте:

| ID | Тип | Значение |
|---|---|---|
| `weather-openstack-env` | Secret file | Файл с OpenStack-переменными из соседнего `cloud-project/.env`: `OS_AUTH_URL`, `OS_USERNAME`, `OS_PASSWORD`, `OS_PROJECT_NAME`, параметры домена и при необходимости сети/ключа. |
| `weather-openstack-ssh-key` | SSH Username with private key | Приватный SSH-ключ OpenStack, пользователь `ubuntu`. Ключ должен поддерживать неинтерактивный запуск. |

Pipeline передаёт путь к OpenStack env через Secret file `CLOUD_PROJECT_ENV` и путь к SSH-ключу через `sshUserPrivateKey` / `SSH_KEY_PATH`. Используйте доверенный исходный код Job и credentials только для него. Не добавляйте секреты в Git или параметры Job.

Если нужен доступ к приватному Git-репозиторию, добавьте отдельные SCM credentials при настройке Job.

## 3. Создание Pipeline Job

1. В Jenkins выберите **New Item → Pipeline**, имя `weather-forecast-deploy`.
2. В разделе **Pipeline** выберите **Pipeline script from SCM**.
3. SCM — Git, URL — `https://github.com/alekselu/weather_forecast.git`.
4. Branch Specifier — `*/codex/jenkins-openstack-deploy` до merge, после объединения `*/feat/openstack-k8s-deploy`.
5. Script Path — `Jenkinsfile`. Нажмите **Save**.

Первый запуск делайте через **Build with Parameters** с `PREFLIGHT_ONLY=true`. Стандартные значения больше не создают VM. Полный single-click deploy включайте отдельно: `PREFLIGHT_ONLY=false`, prefix `weather-jenkins`. Prefix `weather-forecast` Job отклоняет, живой стенд не трогает.

| Параметр | По умолчанию | Назначение |
|---|---|---|
| `NAME_PREFIX` | `weather-jenkins` | Отдельный OpenStack-кластер и Terraform state. |
| `WORKERS` | `1` | Количество worker VM. |
| `CONTROL_FLAVOR` | `m1.medium` | Flavor control plane. |
| `WORKER_FLAVOR` | `m1.small` | Flavor worker. |
| `SSH_JUMP_HOST` | пусто | Jump host, если прямой SSH через VPN недоступен. |
| `PREFLIGHT_ONLY` | true | Проверка окружения и квот без создания VM. Для полного deploy выключите параметр. |
| `USE_PREBUILT_IMAGES` | true | Использовать готовые tar-архивы даже при доступном Docker; требуется полный набор образов для соответствующей версии приложения. |

Для повторных демонстраций разместите архивы в постоянном каталоге `~/.local/share/weather-forecast/prebuilt/images/`, а бинарник `k0s` и `k0s-images.tar` в его корне. Jenkins подключает этот кэш к новой workspace при `USE_PREBUILT_IMAGES=true`. Другой абсолютный каталог задаётся через `WEATHER_PREBUILT_DIR`. Без Docker и без этого кэша preflight остановится до Terraform.

При ограниченных квотах начинайте с Preflight. Полный запуск создаёт отдельный кластер с префиксом `weather-jenkins` и не изменяет живой `weather-forecast-*`. Для повторного запуска используйте тот же префикс, ключ и flavor. Уменьшение количества worker VM блокируется при наличии сохранённого состояния.

## 4. Terraform state и перезапуски

Состояние хранится на постоянном агенте вне checkout, по умолчанию:

```text
~/.local/state/weather-forecast/terraform/weather-jenkins.tfstate
```

Для другого расположения определите на агенте абсолютную переменную `WEATHER_TF_STATE_DIR`. Каталог должен сохраняться после очистки workspace, обновления Jenkins и повторных запусков Job. Сделайте закрытую резервную копию state; в архивы Jenkins state не включается. Для `NAME_PREFIX=weather-forecast` override не применяется: CLI живого стенда продолжает использовать `infra/terraform/terraform.tfstate`.

Обычные команды `deploy.sh deploy` и `deploy.sh update` сохраняют прежние пути состояния. Для управления кластером Jenkins из CLI указывайте те же `NAME_PREFIX`, `WEATHER_TF_STATE_DIR`, SSH-ключ и OpenStack credentials. Если в OpenStack уже есть ресурсы выбранного префикса, восстановите соответствующий state до первого запуска Job. Preflight обнаруживает существующие VM или security group при отсутствии файла state и останавливает запуск.

Одна Job выполняется последовательно, даже если нажать Build несколько раз. Используйте один экземпляр Job и постоянный агент для управления конкретным префиксом.

## 5. Результат и логи

В Pipeline Stage View отображаются этапы и их статусы:

1. **Preflight** — инструменты, SSH-ключ, VPN, квоты OpenStack и доступность Docker или готовых образов.
2. **Build and airgap artifacts** — сборка/проверка образов и системного k0s bundle.
3. **Terraform infrastructure** — terraform init/apply и inventory.
4. **Ansible Kubernetes cluster** — подготовка VM, k0s и регистрация worker nodes.
5. **Application, migrations and training** — PostgreSQL, MinIO, frontend, API, миграции и первичное обучение.
6. **Verify forecast and readiness** — список нод и ресурсов Kubernetes, активная модель, daily/hourly прогноз и доступность frontend.

В **Console Output** доступны stdout/stderr Terraform, Ansible, Docker и проверок с временными отметками. При ошибке этап и Job завершаются со статусом FAILURE; при прерывании — ABORTED. Последующие этапы автоматически пропускаются. Состояние Terraform сохраняется для исправления и повторного запуска.

После успешного полного запуска в **Artifacts** появляется файл с адресами frontend, forecast и readiness. Он содержит только адреса сервисов. Логи остаются в Console Output с историей последних 20 запусков.

При успешном `PREFLIGHT_ONLY` дальнейшие этапы помечены skipped. Для настоящего деплоя запустите Job с выключенной опцией.

## Демонстрация без выделения новых ресурсов OpenStack

Если Nova возвращает `No valid host was found`, создайте отдельную Pipeline Job `weather-forecast-demo` из той же ветки, указав Script Path `Jenkinsfile.demo`. Используйте прежний агент `weather-openstack` и Credentials. Для запуска нужен VPN, локальный кэш проверенных образов и доступ по SSH к уже работающему стенду.

Нажмите Build с параметром `EXISTING_CONTROL_IP=192.168.24.34` (укажите актуальный адрес control plane, если он изменился). Job выполняет Preflight, Terraform plan для отдельного префикса `weather-defense-demo` с локальным временным state, проверку синтаксиса Ansible и read-only проверку Kubernetes, frontend, readiness и прогноза существующего стенда. Проверяемый город — Saint Petersburg, модель которого уже загружена на стенде.

Демонстрационная Job не вызывает Terraform apply/destroy и Ansible playbook установки. В Stage View видны реальные результаты проверок, в Console Output — план инфраструктуры и логи приложения. Успешный запуск подтверждает работоспособность Jenkins, конфигураций и текущего стенда. Создание новой VM при этом остаётся ограничено доступностью ресурсов Nova; для подтверждения фактического полного deployment используется основная Job `weather-forecast-deploy`.

## In-place deployment в уже существующий weather-forecast

Когда OpenStack не может выделить новые VM, Pipeline Job `weather-forecast-update` (Script Path `Jenkinsfile.update`) выполняет фактическое развёртывание приложения на существующих нодах. Перед запуском укажите `CONTROL_IP=192.168.24.34` и `WORKER_IP=192.168.24.64`. Job использует постоянный кэш образов, проверяет имена и адреса обеих Kubernetes-нод и наличие активной модели. При активном обучении обновление останавливается.

Выполняются защищённые резервные копии PostgreSQL и MinIO на исходных VM в `/var/backups/weather-forecast/<BUILD_TAG>`, затем Ansible применяет Kubernetes-манифесты, миграции и идемпотентный bootstrap. Подсистема Terraform не вызывается, существующие VM и их state не меняются. API и frontend проходят rolling restart, после чего сравниваются идентификаторы Kubernetes-нод, PVC и секрета, число строк в БД, активная версия модели и новые application pod. Снимки состояния доступны в артефактах Job; резервные копии остаются на сервере.

Этот сценарий предназначен именно для двух текущих `weather-forecast` нод и не управляет их созданием или масштабированием. Нажатие Build реально обновляет приложение, поэтому запускайте его в согласованное окно. Если требуется демонстрация без каких-либо изменений стенда, используйте `weather-forecast-demo`.

## 6. Проверки без OpenStack

```bash
bash -n deploy.sh
bash tests/deploy/test_jenkins_stages.sh
```

Для Jenkinsfile используйте Declarative Pipeline Linter вашего Jenkins. Синтаксис Ansible и состав этапов можно проверять командами `ansible-playbook --syntax-check` и `--list-tasks --tags cluster` / `--tags application`.

Подробнее: [Jenkins Pipeline](https://www.jenkins.io/doc/book/pipeline/syntax/), [Jenkins Agents](https://www.jenkins.io/doc/book/using/using-agents/), [Jenkins Credentials](https://www.jenkins.io/doc/book/using/using-credentials/).
