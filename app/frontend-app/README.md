# Weather Forecast Frontend

Веб-интерфейс для сервиса прогноза погоды. Приложение запрашивает `/forecast`, показывает состояние загрузки/ошибки, а структурированный `payload.daily` и `payload.hourly` отображает как dashboard: summary cards, графики и погодные карточки.

## Выбранная концепция

Основной UI проекта - WebSite на React + Vite. CLI остается вспомогательным инструментом для разработчиков и автоматизации, но пользовательский сценарий строится вокруг визуального анализа прогноза: вкладки daily/hourly, графики температуры и осадков, карточки по дням и часам.

Подробное описание решения: [docs/frontend_concept.md](../../docs/frontend_concept.md).

## Стек

- React
- Vite
- TanStack Query
- Recharts
- lucide-react
- CSS variables для light/dark mode

## Локальный запуск

```bash
npm install
npm run dev
```

По умолчанию frontend ожидает backend на:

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
