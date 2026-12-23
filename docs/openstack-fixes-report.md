# Краткий отчёт об исправлениях OpenStack deployment

## Выполнено

- Восстановлен отсутствовавший ORM-модуль, исправлен .gitignore. Интегрированы актуальные изменения w_moscow_daily.
- Исправлены дневное и почасовое обучение, прогнозирование, согласованный статус переобучения, публикация и откат моделей.
- Добавлен выбор SARIMAX/XGBoost и настройка Optuna в параллельных Kubernetes Jobs.
- Исправлены резервирование, повторы задач, восстановление координатора и распределение Pod по hostname.
- Исправлены Terraform, Ansible, Windows/WSL deployment, bootstrap и документация. Terraform и Ansible установлены в Ubuntu WSL; подключение через VPN проверено.
- Для новых кластеров предусмотрен Calico VXLAN с действующей Neutron port security; облегчены CPU-образы.

## Проверено

- 175 локальных тестов пройдено, 7 внешних тестов исключено из прогона.
- На отдельном PostgreSQL проверены миграции до c8c2f0b1a941, параллельное обучение, HTTP-прогноз (2 дневных и 48 почасовых значений), смена модели и откат. SQL последней миграции d9e4c310b852 сформирован.
- Terraform validate, Ansible syntax-check, Docker Compose config, k0s config validate и VPN check прошли.

## Осталось

Пункты ниже закрыты 20.12.2026 после подтягивания этих исправлений.

1. Docker Desktop был доступен. Production API-образ собран: около 239 MiB tar вместо прежних 683 MiB.
2. Миграции на отдельном PostgreSQL дошли до `d9e4c310b852`, колонки `model_type` и `tuning_trials` появились. Живой стенд обновлён через Ansible без `terraform apply` и без смены CNI.
3. Bootstrap Job `weather-train-15-2611f4da` разместил 12 pods на `weather-forecast-cp` и 11 на `weather-forecast-worker-2`. Повторный замер daily+hourly: 291 с при parallelism 1 и 187 с при parallelism 2.

Ограничения прежние: нет FIP, две VM, на существующем кластере сохранены kube-router и ранее выключенный Neutron port security.

История этапов находится в каталоге steps/00.md–08.md.
