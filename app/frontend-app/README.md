# Фронтенд сервиса прогноза погоды

Веб-интерфейс для сервиса прогноза погоды. Приложение запрашивает `/forecast`, показывает состояние загрузки/ошибки, а структурированный `payload.daily` и `payload.hourly` отображает как панель прогноза: сводные карточки, графики и погодные карточки.

## Выбранная концепция

Основной интерфейс проекта - веб-сайт на React + Vite. CLI остается вспомогательным инструментом для разработчиков и автоматизации, но пользовательский сценарий строится вокруг визуального анализа прогноза: вкладки "по дням" и "по часам", графики температуры и осадков, карточки по дням и часам.

Подробное описание решения: [docs/frontend_concept.md](../../docs/frontend_concept.md).

## Стек

- React
- Vite
- TanStack Query
- Recharts
- lucide-react
- CSS-переменные для светлой и темной темы

## Локальный запуск

```bash
npm install
npm run dev
```

По умолчанию фронтенд ожидает бэкенд на:

```text
http://localhost:8000
```

Адрес можно переопределить:

```bash
VITE_API_URL=http://localhost:8000 npm run dev
```

На Windows PowerShell:

```powershell
$env:VITE_API_URL='http://localhost:8000'
npm.cmd run dev
```

## Проверки

```bash
npm run lint
npm run build
```

На Windows, если PowerShell блокирует `npm.ps1`, используйте:

```powershell
npm.cmd run lint
npm.cmd run build
```
