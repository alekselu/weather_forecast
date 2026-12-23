# Архитектура развёртывания weather_forecast в OpenStack

## Компоненты

- Terraform создаёт отдельные VM `weather-forecast-cp` и `weather-forecast-worker-N` в существующей сети `student-net`.
- Ansible ставит k0s, синхронизирует часы через chrony, настраивает local-path storage и выкладывает приложение.
- Kubernetes namespace `weather-forecast` содержит frontend, FastAPI, PostgreSQL, MinIO, CronJob переобучения и CronJob обновления погоды.
- Coordinator создаёт Indexed Job. Каждый pod обучает одну пару `(city, target, daily/hourly)`.

## Жизненный цикл модели

1. Trigger создаёт `training_runs`, если нет активного run в любом scope.
2. Workers пишут артефакты задач в MinIO и статусы в PostgreSQL.
3. Coordinator собирает ансамбль, проверяет checksum и полноту, публикует новую active version.
4. Реплики API обнаруживают новую версию и атомарно меняют модель в памяти.
5. Неуспешный run не снимает предыдущую active version.
6. `POST /models/rollback` возвращает указатель на предыдущую успешную версию.

## Ограничения стенда

- Magnum в каталоге OpenStack нет, поэтому кластер собирается на k0s.
- Свободных floating IP нет; доступ к стенду через VPN и SSH jump.
- Текущий стенд 21.12.2026 использует Calico VXLAN и включённую Neutron port security. Старый стенд с kube-router требовал отдельный сетевой workaround.
- Существующие машины `anemia-k8s` и `automl-server` не изменяются; jump использует `anemia-k8s`.
- Учётные данные OpenStack/VPN/SSH переиспользуются с диска и не хранятся в Git.
- Живой стенд: 2 ноды, `weather-forecast-cp` (`192.168.24.34`) и `weather-forecast-worker-1` (`192.168.24.64`).

## Проверка масштабируемости

После обновления стенда 20.12.2026 набор daily+hourly задач обучался 291 с при parallelism 1 и 187 с при parallelism 2. Bootstrap Job разместил pods на обеих нодах. Подробности: [`docs/verification-report.md`](verification-report.md).


Новые Jobs используют topology spread по hostname; состояние run и указатель активной версии публикуются согласованно в PostgreSQL. [Конфигурация сети k0s](https://docs.k0sproject.io/stable/configuration/).
