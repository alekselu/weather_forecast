# Отчёт о проверке OpenStack/k0s стенда

Дата текущей проверки: 21 декабря 2026. Ниже сначала сохранены результаты первого живого стенда. Актуальная приёмка уже развёрнутой системы записана в конце файла.

Стенд поднимался отдельно от `anemia-k8s` и `automl-server`. Существующие VM не изменялись.

## Первый стенд 20.12.2026

| Параметр | Факт |
|---|---|
| Сеть | `student-net` |
| Ноды | 2 Ready: `weather-forecast-worker-2` (`192.168.24.155`, k0s control-plane, `m1.medium`), `weather-forecast-cp` (`192.168.24.49`, worker, `m1.small`) |
| Floating IP | нет свободных FIP |
| Доступ | VPN + SSH jump через `anemia-k8s` |
| CNI | kube-router, Neutron port security выключен |

`weather-forecast-worker-1` тогда не создался: Nova `No valid host was found`. Этот стенд 21.12.2026 удалён перед чистой пересборкой.

## Текущий стенд 21.12.2026

Старые weather-VM удалены. Новый кластер создан Terraform + Ansible.

| Параметр | Факт |
|---|---|
| Control plane | `weather-forecast-cp` / `192.168.24.34` / `m1.medium` |
| Worker | `weather-forecast-worker-1` / `192.168.24.64` / `m1.small` |
| Worker `m1.medium` | Nova `No valid host was found`, взят `m1.small` |
| CNI | Calico VXLAN |
| Neutron port security | `true` на портах обеих VM |
| Доступ | VPN, прямой SSH на internal IP |
| UI | http://192.168.24.34:30080/weather-forecast/ |
| Модель | `20261221T092342-c5648c295f29`, `is_active=true` |

Образы заранее залиты на обе ноды: airgap bundle, k0s `v1.37.4+k0s.0`, tar приложения. Проверка `scripts/acceptance/00-verify-artifacts.sh` прошла: размер, SHA256 и целостность tar совпали.

Первый bootstrap обучил 23/23 tasks, но застрял на публикации: run остался `aggregating`, `model_versions` был пуст. CronJob `recover-training` падал с `OOMKilled` при лимите `384Mi`. Ручной recover Job с лимитом `1536Mi` опубликовал версию `20261221T092342-c5648c295f29`. После этого `/ready` вернул HTTP 200 и `"model_loaded": true`, API pods стали `1/1`.

Приёмка готового стенда:

| Шаг | Результат |
|---|---|
| `00-verify-artifacts` | PASSED |
| `01-finish-cluster` | PASSED |
| `02-verify-stand` | PASSED: Calico, port security on, PVC Bound, frontend 200, `/forecast` daily+hourly |

Повторные `deploy`/`update`/`scale` в этой приёмке не запускались: показывалась уже готовая система.

## Что смотреть на защите

Сценарий команд: [`docs/demo-run.md`](demo-run.md). Порядок скриптов: [`docs/acceptance-run.md`](acceptance-run.md).

## Ограничения

- Нет floating IP.
- В кластере 2 VM, третья для scale не добавлялась.
- На живом CronJob `recover-training` ещё может оставаться старый лимит `384Mi`, пока манифест не применят повторно. В Git лимит поднят до `1536Mi`.
- `anemia-k8s` и `automl-server` не изменялись.
