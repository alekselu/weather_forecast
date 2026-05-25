import { useEffect, useMemo, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import {
  AlertTriangle,
  CalendarDays,
  CheckCircle2,
  Cloud,
  CloudRain,
  CloudSun,
  Droplets,
  LoaderCircle,
  MapPin,
  Moon,
  RefreshCw,
  Search,
  Snowflake,
  Sun,
  Thermometer,
} from 'lucide-react'
import {
  Area,
  AreaChart,
  CartesianGrid,
  Legend,
  Line,
  LineChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts'
import './App.css'

const API_BASE_URL = (
  import.meta.env.VITE_API_URL || 'http://localhost:8000'
).replace(/\/$/, '')
const API_URL = `${API_BASE_URL}/forecast`

const PERIODS = {
  daily: {
    label: 'По дням',
    title: 'Дневной прогноз',
    shortLabel: 'дней',
  },
  hourly: {
    label: 'По часам',
    title: 'Почасовой прогноз',
    shortLabel: 'часов',
  },
}

const FORECAST_FIELDS = {
  daily: [
    { name: 'temperature_2m_mean', label: 'Средняя температура' },
    { name: 'temperature_2m_max', label: 'Максимум' },
    { name: 'temperature_2m_min', label: 'Минимум' },
    { name: 'precipitation_sum', label: 'Осадки' },
    { name: 'weather_code', label: 'Код погоды' },
  ],
  hourly: [
    { name: 'temperature_2m', label: 'Температура' },
    { name: 'apparent_temperature', label: 'Ощущается' },
    { name: 'precipitation', label: 'Осадки' },
    { name: 'relative_humidity_2m', label: 'Влажность' },
    { name: 'wind_speed_10m', label: 'Ветер' },
  ],
}

const DEFAULT_PARAMS = [
  ...new Set(Object.values(FORECAST_FIELDS).flatMap((fields) => fields.map(({ name }) => name))),
]

const DAILY_FIELD_NAMES = new Set([
  'temperature_2m_mean',
  'temperature_2m_max',
  'temperature_2m_min',
  'precipitation_sum',
  'rain_sum',
  'snowfall_sum',
  'weather_code',
])

const HOURLY_FIELD_NAMES = new Set([
  'temperature_2m',
  'apparent_temperature',
  'precipitation',
  'rain',
  'snowfall',
  'relative_humidity_2m',
  'wind_speed_10m',
  'weather_code',
])

const TEMPERATURE_SERIES = {
  daily: [
    { key: 'temperature_2m_mean', name: 'Средняя', color: '#0f766e' },
    { key: 'temperature_2m_max', name: 'Максимум', color: '#b45309' },
    { key: 'temperature_2m_min', name: 'Минимум', color: '#2563eb' },
    { key: 'avg_temperature_c', name: 'ML прогноз', color: '#0f766e' },
  ],
  hourly: [
    { key: 'temperature_2m', name: 'Температура', color: '#0f766e' },
    { key: 'apparent_temperature', name: 'Ощущается', color: '#b45309' },
  ],
}

const PRECIPITATION_SERIES = {
  daily: ['precipitation_sum', 'rain_sum', 'snowfall_sum'],
  hourly: ['precipitation', 'rain', 'snowfall'],
}

const numberFormatter = new Intl.NumberFormat('ru-RU', {
  maximumFractionDigits: 1,
})

function App() {
  const [time, setTime] = useState(() => new Date().toISOString().slice(0, 10))
  const [city, setCity] = useState('Moscow')
  const [countryCode, setCountryCode] = useState('ru')
  const [params, setParams] = useState(DEFAULT_PARAMS)
  const [submittedQuery, setSubmittedQuery] = useState(null)
  const [validationError, setValidationError] = useState('')
  const [activeTab, setActiveTab] = useState('daily')
  const [theme, setTheme] = useState(() => getInitialTheme())

  const forecastQuery = useQuery({
    queryKey: ['forecast', submittedQuery],
    queryFn: ({ signal }) => fetchForecast(submittedQuery, signal),
    enabled: Boolean(submittedQuery),
    retry: 2,
    retryDelay: (attempt) => Math.min(1000 * 2 ** attempt, 6000),
    staleTime: 5 * 60 * 1000,
  })

  const forecastView = useMemo(
    () => normalizeForecast(forecastQuery.data),
    [forecastQuery.data],
  )
  const resolvedActiveTab = useMemo(
    () => getAvailableTab(forecastView, activeTab),
    [activeTab, forecastView],
  )

  useEffect(() => {
    document.documentElement.dataset.theme = theme
    localStorage.setItem('weather-theme', theme)
  }, [theme])

  const handleParamChange = (paramName) => {
    setParams((currentParams) =>
      currentParams.includes(paramName)
        ? currentParams.filter((param) => param !== paramName)
        : [...currentParams, paramName],
    )
  }

  const handleSubmit = (event) => {
    event.preventDefault()

    const nextCity = city.trim()
    const nextCountryCode = countryCode.trim().toLowerCase()

    setValidationError('')

    if (!nextCity) {
      setValidationError('Введите город.')
      return
    }

    if (!nextCountryCode) {
      setValidationError('Введите код страны.')
      return
    }

    if (!time) {
      setValidationError('Выберите дату прогноза.')
      return
    }

    if (params.length === 0) {
      setValidationError('Выберите хотя бы один параметр прогноза.')
      return
    }

    setSubmittedQuery({
      city: nextCity,
      countryCode: nextCountryCode,
      params: [...params],
      time,
    })
  }

  return (
    <main className="app-shell">
      <header className="topbar">
        <div className="brand" aria-label="Прогноз погоды">
          <span className="brand-mark">
            <CloudSun size={24} strokeWidth={2.2} />
          </span>
          <div>
            <p className="eyebrow">Прогноз погоды</p>
            <h1>Прогноз погоды</h1>
          </div>
        </div>

        <button
          className="icon-button"
          type="button"
          onClick={() => setTheme((currentTheme) => (currentTheme === 'dark' ? 'light' : 'dark'))}
          aria-label="Переключить тему"
          title="Переключить тему"
        >
          {theme === 'dark' ? <Sun size={20} /> : <Moon size={20} />}
        </button>
      </header>

      <section className="workspace" aria-label="Рабочая область прогноза">
        <aside className="control-panel">
          <form className="forecast-form" onSubmit={handleSubmit}>
            <div className="form-heading">
              <div>
                <p className="eyebrow">Запрос</p>
                <h2>Параметры</h2>
              </div>
              <span className="api-chip">{API_BASE_URL}</span>
            </div>

            <div className="form-grid">
              <label className="input-field" htmlFor="city">
                <span>Город</span>
                <input
                  id="city"
                  type="text"
                  value={city}
                  onChange={(event) => setCity(event.target.value)}
                  placeholder="Moscow"
                  autoComplete="address-level2"
                />
              </label>

              <label className="input-field short-field" htmlFor="country-code">
                <span>Страна</span>
                <input
                  id="country-code"
                  type="text"
                  value={countryCode}
                  onChange={(event) => setCountryCode(event.target.value)}
                  placeholder="ru"
                  maxLength={2}
                  autoComplete="country"
                />
              </label>
            </div>

            <label className="input-field" htmlFor="forecast-date">
              <span>Дата</span>
              <input
                id="forecast-date"
                type="date"
                value={time}
                onChange={(event) => setTime(event.target.value)}
              />
            </label>

            <div className="parameter-groups">
              {Object.entries(FORECAST_FIELDS).map(([period, fields]) => (
                <fieldset className="parameter-group" key={period}>
                  <legend>{PERIODS[period].label}</legend>
                  {fields.map((field) => (
                    <label className="checkbox-row" key={field.name}>
                      <input
                        type="checkbox"
                        checked={params.includes(field.name)}
                        onChange={() => handleParamChange(field.name)}
                      />
                      <span>{field.label}</span>
                      <code>{field.name}</code>
                    </label>
                  ))}
                </fieldset>
              ))}
            </div>

            {validationError && (
              <p className="inline-error" role="alert">
                <AlertTriangle size={16} />
                {validationError}
              </p>
            )}

            <button
              className="submit-button"
              type="submit"
              disabled={forecastQuery.isFetching}
            >
              {forecastQuery.isFetching ? (
                <LoaderCircle size={18} className="spin" />
              ) : (
                <Search size={18} />
              )}
              {forecastQuery.isFetching ? 'Загружаю' : 'Получить прогноз'}
            </button>
          </form>
        </aside>

        <ForecastPanel
          activeTab={resolvedActiveTab}
          data={forecastQuery.data}
          error={forecastQuery.error}
          forecastView={forecastView}
          isFetching={forecastQuery.isFetching}
          isLoading={forecastQuery.isLoading}
          onRetry={() => forecastQuery.refetch()}
          query={submittedQuery}
          setActiveTab={setActiveTab}
        />
      </section>
    </main>
  )
}

function ForecastPanel({
  activeTab,
  data,
  error,
  forecastView,
  isFetching,
  isLoading,
  onRetry,
  query,
  setActiveTab,
}) {
  if (!query) {
    return (
      <section className="dashboard-panel empty-panel">
        <div className="empty-visual">
          <CloudSun size={56} />
        </div>
        <h2>Готово к запросу</h2>
        <p>Выберите город, дату и параметры, чтобы увидеть карточки и графики прогноза.</p>
      </section>
    )
  }

  if (isLoading) {
    return (
      <section className="dashboard-panel">
        <PanelStatus icon={<LoaderCircle className="spin" size={20} />}>
          Загружаю прогноз для {query.city}
        </PanelStatus>
        <LoadingLayout />
      </section>
    )
  }

  if (error) {
    return (
      <section className="dashboard-panel error-panel">
        <div className="empty-visual error-visual">
          <AlertTriangle size={48} />
        </div>
        <h2>Не удалось получить прогноз</h2>
        <p>{error.message || 'Бэкенд вернул ошибку.'}</p>
        <button className="secondary-button" type="button" onClick={onRetry}>
          <RefreshCw size={17} />
          Повторить
        </button>
      </section>
    )
  }

  if (!forecastView || !data) {
    return null
  }

  const rows = forecastView[activeTab]
  const totalRows = forecastView.daily.length + forecastView.hourly.length

  return (
    <section className="dashboard-panel">
      <div className="dashboard-header">
        <div>
          <p className="eyebrow">Прогноз</p>
          <h2>
            {data.city}
            {data.country_code ? `, ${data.country_code.toUpperCase()}` : ''}
          </h2>
        </div>
        <PanelStatus icon={<CheckCircle2 size={18} />}>
          {isFetching ? 'Обновляю' : 'Ответ получен'}
        </PanelStatus>
      </div>

      <SummaryCards forecast={data} view={forecastView} />

      <div className="tabs" role="tablist" aria-label="Период прогноза">
        {Object.keys(PERIODS).map((period) => (
          <button
            aria-controls={`forecast-${period}`}
            aria-selected={activeTab === period}
            className="tab-button"
            disabled={forecastView[period].length === 0}
            id={`tab-${period}`}
            key={period}
            onClick={() => setActiveTab(period)}
            role="tab"
            type="button"
          >
            <span>{PERIODS[period].label}</span>
            <strong>{forecastView[period].length}</strong>
          </button>
        ))}
      </div>

      {totalRows === 0 ? (
        <NoStructuredData forecast={data} />
      ) : (
        <div
          id={`forecast-${activeTab}`}
          role="tabpanel"
          aria-labelledby={`tab-${activeTab}`}
        >
          <ChartGrid period={activeTab} rows={rows} />
          <ForecastCards period={activeTab} rows={rows} />
        </div>
      )}
    </section>
  )
}

function SummaryCards({ forecast, view }) {
  const allRows = [...view.daily, ...view.hourly]
  const primaryRow = view.daily[0] || view.hourly[0] || {}
  const temperature = firstNumber(primaryRow, [
    'temperature_2m_mean',
    'temperature_2m',
    'avg_temperature_c',
  ])
  const minTemperature = firstNumber(primaryRow, ['temperature_2m_min'])
  const maxTemperature = firstNumber(primaryRow, ['temperature_2m_max'])
  const precipitation = sumValues(allRows, [
    'precipitation_sum',
    'precipitation',
    'rain_sum',
    'rain',
    'snowfall_sum',
    'snowfall',
  ])

  return (
    <div className="summary-grid">
      <MetricCard
        icon={weatherIconFor(primaryRow, 24)}
        label="Температура"
        value={formatTemperature(temperature)}
        detail={temperatureRange(minTemperature, maxTemperature)}
      />
      <MetricCard
        icon={<Droplets size={24} />}
        label="Осадки"
        value={formatMillimeters(precipitation)}
        detail="сумма по загруженным точкам"
      />
      <MetricCard
        icon={<CalendarDays size={24} />}
        label="Покрытие"
        value={`${view.daily.length} / ${view.hourly.length}`}
        detail="дни / часы"
      />
      <MetricCard
        icon={<MapPin size={24} />}
        label="Локация"
        value={formatCoords(forecast.coords || forecast.payload?.coords)}
        detail={forecast.payload?.model_version || 'данные бэкенда'}
      />
    </div>
  )
}

function MetricCard({ detail, icon, label, value }) {
  return (
    <article className="metric-card">
      <div className="metric-icon">{icon}</div>
      <span>{label}</span>
      <strong>{value}</strong>
      <p>{detail}</p>
    </article>
  )
}

function ChartGrid({ period, rows }) {
  return (
    <div className="chart-grid">
      <TemperatureChart period={period} rows={rows} />
      <PrecipitationChart period={period} rows={rows} />
    </div>
  )
}

function TemperatureChart({ period, rows }) {
  const chartData = toChartRows(rows, period)
  const lines = TEMPERATURE_SERIES[period].filter(({ key }) =>
    rows.some((row) => isNumeric(row[key])),
  )

  return (
    <section className="chart-panel">
      <SectionHeading icon={<Thermometer size={19} />} title="Температура" />
      {lines.length === 0 ? (
        <ChartEmptyState />
      ) : (
        <div className="chart-frame">
          <ResponsiveContainer width="100%" height={260}>
            <LineChart data={chartData} margin={{ top: 8, right: 18, bottom: 4, left: 0 }}>
              <CartesianGrid stroke="var(--chart-grid)" strokeDasharray="4 4" />
              <XAxis dataKey="label" minTickGap={18} tickLine={false} />
              <YAxis tickFormatter={(value) => `${value}°`} tickLine={false} width={42} />
              <Tooltip content={<ChartTooltip unit="°C" />} />
              <Legend />
              {lines.map((line) => (
                <Line
                  activeDot={{ r: 5 }}
                  dataKey={line.key}
                  dot={false}
                  key={line.key}
                  name={line.name}
                  stroke={line.color}
                  strokeWidth={2.5}
                  type="monotone"
                />
              ))}
            </LineChart>
          </ResponsiveContainer>
        </div>
      )}
    </section>
  )
}

function PrecipitationChart({ period, rows }) {
  const chartData = toChartRows(rows, period)
  const keys = PRECIPITATION_SERIES[period].filter((key) =>
    rows.some((row) => isNumeric(row[key])),
  )

  return (
    <section className="chart-panel">
      <SectionHeading icon={<Droplets size={19} />} title="Осадки" />
      {keys.length === 0 ? (
        <ChartEmptyState />
      ) : (
        <div className="chart-frame">
          <ResponsiveContainer width="100%" height={260}>
            <AreaChart data={chartData} margin={{ top: 8, right: 18, bottom: 4, left: 0 }}>
              <defs>
                <linearGradient id="precipitation-fill" x1="0" x2="0" y1="0" y2="1">
                  <stop offset="5%" stopColor="#1d7a8c" stopOpacity={0.45} />
                  <stop offset="95%" stopColor="#1d7a8c" stopOpacity={0.05} />
                </linearGradient>
              </defs>
              <CartesianGrid stroke="var(--chart-grid)" strokeDasharray="4 4" />
              <XAxis dataKey="label" minTickGap={18} tickLine={false} />
              <YAxis tickFormatter={(value) => `${value}`} tickLine={false} width={42} />
              <Tooltip content={<ChartTooltip unit="мм" />} />
              <Legend />
              {keys.map((key) => (
                <Area
                  dataKey={key}
                  fill="url(#precipitation-fill)"
                  key={key}
                  name={metricLabel(key)}
                  stroke="#1d7a8c"
                  strokeWidth={2.5}
                  type="monotone"
                />
              ))}
            </AreaChart>
          </ResponsiveContainer>
        </div>
      )}
    </section>
  )
}

function ForecastCards({ period, rows }) {
  const visibleRows = rows.slice(0, period === 'hourly' ? 12 : 10)

  return (
    <section className="forecast-list">
      <SectionHeading icon={<CloudSun size={19} />} title={PERIODS[period].title} />
      <div className="forecast-card-grid">
        {visibleRows.map((row, index) => (
          <article className="weather-card" key={`${row.time || period}-${index}`}>
            <div className="weather-card-top">
              <div className="weather-icon">{weatherIconFor(row, 28)}</div>
              <strong>{formatDateTimeLabel(row.time, period)}</strong>
            </div>
            <dl>
              <div>
                <dt>Температура</dt>
                <dd>
                  {formatTemperature(
                    firstNumber(row, [
                      'temperature_2m_mean',
                      'temperature_2m',
                      'avg_temperature_c',
                    ]),
                  )}
                </dd>
              </div>
              <div>
                <dt>Осадки</dt>
                <dd>
                  {formatMillimeters(
                    firstNumber(row, [
                      'precipitation_sum',
                      'precipitation',
                      'rain_sum',
                      'rain',
                      'snowfall_sum',
                      'snowfall',
                    ]),
                  )}
                </dd>
              </div>
              <div>
                <dt>Ветер</dt>
                <dd>{formatSpeed(firstNumber(row, ['wind_speed_10m']))}</dd>
              </div>
              <div>
                <dt>Влажность</dt>
                <dd>{formatPercent(firstNumber(row, ['relative_humidity_2m']))}</dd>
              </div>
            </dl>
          </article>
        ))}
      </div>
    </section>
  )
}

function NoStructuredData({ forecast }) {
  return (
    <section className="no-data-panel">
      <div className="empty-visual">
        <Cloud size={44} />
      </div>
      <h3>Структурированный ответ пока пуст</h3>
      <p>
        Бэкенд ответил для {forecast.city}, но в payload нет массивов hourly или daily,
        из которых можно построить карточки и графики.
      </p>
      <div className="mini-facts">
        <span>{formatDateLabel(forecast.time)}</span>
        <span>{formatCoords(forecast.coords)}</span>
      </div>
    </section>
  )
}

function LoadingLayout() {
  return (
    <>
      <div className="summary-grid" aria-hidden="true">
        {Array.from({ length: 4 }).map((_, index) => (
          <div className="metric-card skeleton" key={index} />
        ))}
      </div>
      <div className="chart-grid" aria-hidden="true">
        <div className="chart-panel skeleton tall" />
        <div className="chart-panel skeleton tall" />
      </div>
    </>
  )
}

function PanelStatus({ children, icon }) {
  return (
    <span className="panel-status">
      {icon}
      {children}
    </span>
  )
}

function SectionHeading({ icon, title }) {
  return (
    <div className="section-heading">
      {icon}
      <h3>{title}</h3>
    </div>
  )
}

function ChartEmptyState() {
  return (
    <div className="chart-empty">
      <Cloud size={32} />
      <p>Нет числовых значений для этого графика.</p>
    </div>
  )
}

function ChartTooltip({ active, label, payload, unit }) {
  if (!active || !payload?.length) {
    return null
  }

  return (
    <div className="chart-tooltip">
      <strong>{label}</strong>
      {payload.map((item) => (
        <span key={item.dataKey}>
          {item.name}: {formatNumber(item.value)} {unit}
        </span>
      ))}
    </div>
  )
}

async function fetchForecast(query, signal) {
  if (!query) {
    return null
  }

  const searchParams = new URLSearchParams()
  searchParams.append('city', query.city)
  searchParams.append('country_code', query.countryCode)
  searchParams.append('time', query.time)
  query.params.forEach((param) => searchParams.append('params', param))

  const response = await fetch(`${API_URL}?${searchParams.toString()}`, { signal })
  const contentType = response.headers.get('content-type') || ''
  const body = contentType.includes('application/json')
    ? await response.json()
    : await response.text()

  if (!response.ok) {
    const detail = body?.detail || body?.error || body
    throw new Error(detail || `Ошибка бэкенда: ${response.status}`)
  }

  return body
}

function normalizeForecast(response) {
  if (!response) {
    return null
  }

  const payload = isPlainObject(response.payload) ? response.payload : {}
  const nestedRows = extractNestedResponseRows(payload)
  const legacyRow = isNumeric(payload.avg_temperature_c)
    ? [{ time: response.time, avg_temperature_c: payload.avg_temperature_c }]
    : []

  return {
    daily: sortRows([
      ...normalizePeriodRows(payload.daily || response.daily, 'daily'),
      ...nestedRows.daily,
      ...legacyRow,
    ]),
    hourly: sortRows([
      ...normalizePeriodRows(payload.hourly || response.hourly, 'hourly'),
      ...nestedRows.hourly,
    ]),
  }
}

function getAvailableTab(forecastView, activeTab) {
  if (!forecastView || forecastView[activeTab]?.length > 0) {
    return activeTab
  }

  if (forecastView.daily.length > 0) {
    return 'daily'
  }

  if (forecastView.hourly.length > 0) {
    return 'hourly'
  }

  return activeTab
}

function extractNestedResponseRows(payload) {
  const groupedRows = {
    daily: [],
    hourly: [],
  }
  const rawRows = Array.isArray(payload?.data?.data)
    ? payload.data.data
    : Array.isArray(payload?.data)
      ? payload.data
      : []

  rawRows.forEach((item) => {
    if (!isPlainObject(item)) {
      return
    }

    const row = {
      ...(isPlainObject(item.params) ? item.params : {}),
      ...(isPlainObject(item.data_params) ? item.data_params : {}),
      ...(isPlainObject(item.dataParams) ? item.dataParams : {}),
    }

    if (Object.keys(row).length > 0) {
      groupedRows[inferPeriod(row)].push(row)
    }
  })

  return groupedRows
}

function normalizePeriodRows(value, period) {
  if (!value) {
    return []
  }

  if (Array.isArray(value)) {
    return value
      .map((item) => {
        if (isPlainObject(item?.[period])) {
          return item[period]
        }

        if (isPlainObject(item?.params) || isPlainObject(item?.data_params)) {
          return {
            ...(isPlainObject(item.params) ? item.params : {}),
            ...(isPlainObject(item.data_params) ? item.data_params : {}),
          }
        }

        return item
      })
      .filter(isPlainObject)
  }

  if (!isPlainObject(value)) {
    return []
  }

  const entries = Object.entries(value)
  const listEntries = entries.filter(([, itemValue]) => Array.isArray(itemValue))

  if (listEntries.length === 0) {
    return [value]
  }

  const rowCount = Math.max(...listEntries.map(([, itemValue]) => itemValue.length))

  return Array.from({ length: rowCount }, (_, index) =>
    Object.fromEntries(
      entries.map(([key, itemValue]) => [
        key,
        Array.isArray(itemValue) ? itemValue[index] : itemValue,
      ]),
    ),
  )
}

function inferPeriod(row) {
  const keys = Object.keys(row)

  if (keys.some((key) => HOURLY_FIELD_NAMES.has(key))) {
    return 'hourly'
  }

  if (keys.some((key) => DAILY_FIELD_NAMES.has(key))) {
    return 'daily'
  }

  return String(row.time || '').includes('T') ? 'hourly' : 'daily'
}

function sortRows(rows) {
  return rows
    .filter(isPlainObject)
    .sort((first, second) => timestamp(first.time) - timestamp(second.time))
}

function toChartRows(rows, period) {
  return rows.map((row) => ({
    ...row,
    label: formatDateTimeLabel(row.time, period),
  }))
}

function timestamp(value) {
  const parsed = parseDateValue(value)
  return parsed ? parsed.getTime() : 0
}

function firstNumber(row, keys) {
  for (const key of keys) {
    if (isNumeric(row?.[key])) {
      return Number(row[key])
    }
  }

  return null
}

function sumValues(rows, keys) {
  let total = 0
  let found = false

  rows.forEach((row) => {
    keys.forEach((key) => {
      if (isNumeric(row?.[key])) {
        total += Number(row[key])
        found = true
      }
    })
  })

  return found ? total : null
}

function isNumeric(value) {
  return value !== null && value !== '' && Number.isFinite(Number(value))
}

function isPlainObject(value) {
  return value !== null && typeof value === 'object' && !Array.isArray(value)
}

function parseDateValue(value) {
  if (!value) {
    return null
  }

  const text = String(value)
  const normalized = /^\d{4}-\d{2}-\d{2}$/.test(text) ? `${text}T00:00:00` : text
  const parsed = new Date(normalized)
  return Number.isNaN(parsed.getTime()) ? null : parsed
}

function formatTemperature(value) {
  return isNumeric(value) ? `${formatNumber(value)} °C` : '—'
}

function formatMillimeters(value) {
  return isNumeric(value) ? `${formatNumber(value)} мм` : '—'
}

function formatSpeed(value) {
  return isNumeric(value) ? `${formatNumber(value)} м/с` : '—'
}

function formatPercent(value) {
  return isNumeric(value) ? `${formatNumber(value)}%` : '—'
}

function formatNumber(value) {
  return numberFormatter.format(Number(value))
}

function temperatureRange(minTemperature, maxTemperature) {
  if (!isNumeric(minTemperature) && !isNumeric(maxTemperature)) {
    return 'нет min/max'
  }

  return `${formatTemperature(minTemperature)} / ${formatTemperature(maxTemperature)}`
}

function formatCoords(coords) {
  if (!coords) {
    return '—'
  }

  if (typeof coords === 'string') {
    return coords.length > 28 ? `${coords.slice(0, 28)}...` : coords
  }

  if (isNumeric(coords.latitude) && isNumeric(coords.longitude)) {
    return `${formatNumber(coords.latitude)}, ${formatNumber(coords.longitude)}`
  }

  return '—'
}

function formatDateLabel(value) {
  const parsed = parseDateValue(value)
  if (!parsed) {
    return value ? String(value) : '—'
  }

  return new Intl.DateTimeFormat('ru-RU', {
    day: '2-digit',
    month: 'short',
    year: 'numeric',
  }).format(parsed)
}

function formatDateTimeLabel(value, period) {
  const parsed = parseDateValue(value)
  if (!parsed) {
    return value ? String(value) : '—'
  }

  return new Intl.DateTimeFormat('ru-RU', {
    day: '2-digit',
    hour: period === 'hourly' ? '2-digit' : undefined,
    minute: period === 'hourly' ? '2-digit' : undefined,
    month: 'short',
  }).format(parsed)
}

function metricLabel(key) {
  const labels = {
    precipitation: 'Осадки',
    precipitation_sum: 'Осадки',
    rain: 'Дождь',
    rain_sum: 'Дождь',
    snowfall: 'Снег',
    snowfall_sum: 'Снег',
  }

  return labels[key] || key
}

function weatherIconFor(row, size) {
  const code = firstNumber(row, ['weather_code', 'weathercode'])
  const precipitation = firstNumber(row, [
    'precipitation',
    'precipitation_sum',
    'rain',
    'rain_sum',
    'snowfall',
    'snowfall_sum',
  ])
  const temperature = firstNumber(row, [
    'temperature_2m_mean',
    'temperature_2m',
    'avg_temperature_c',
  ])

  if (isNumeric(code)) {
    const weatherCode = Number(code)

    if ([71, 73, 75, 77, 85, 86].includes(weatherCode)) {
      return <Snowflake size={size} />
    }

    if ([51, 53, 55, 56, 57, 61, 63, 65, 66, 67, 80, 81, 82, 95, 96, 99].includes(weatherCode)) {
      return <CloudRain size={size} />
    }

    if ([45, 48].includes(weatherCode)) {
      return <Cloud size={size} />
    }

    if (weatherCode === 0) {
      return <Sun size={size} />
    }
  }

  if (isNumeric(row?.snowfall_sum) && Number(row.snowfall_sum) > 0) {
    return <Snowflake size={size} />
  }

  if (isNumeric(precipitation) && Number(precipitation) > 0) {
    return <CloudRain size={size} />
  }

  if (isNumeric(temperature) && Number(temperature) > 18) {
    return <Sun size={size} />
  }

  return <CloudSun size={size} />
}

function getInitialTheme() {
  const savedTheme = localStorage.getItem('weather-theme')
  if (savedTheme === 'light' || savedTheme === 'dark') {
    return savedTheme
  }

  return window.matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light'
}

export default App
