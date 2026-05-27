HOURLY_PARAMS = {
    "temperature_2m",
    "relative_humidity_2m",
    "precipitation",
    "wind_speed_10m",
}

DAILY_PARAMS = {
    "temperature_2m_mean",
    "temperature_2m_min",
    "temperature_2m_max",
    "precipitation_sum",
}

def classify_params(params: list[str]):
    hourly = []
    daily = []
    unknown = []

    for p in params:
        if p in HOURLY_PARAMS:
            hourly.append(p)
        elif p in DAILY_PARAMS:
            daily.append(p)
        else:
            unknown.append(p)

    return hourly, daily, unknown
