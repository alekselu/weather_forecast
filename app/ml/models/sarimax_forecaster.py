import joblib
import pandas as pd
from statsmodels.tsa.statespace.sarimax import (
    SARIMAX,
)

from app.ml.preprocessing.sarimax_preprocessor import (
    SARIMAXPreprocessor,
)
from app.ml.core.forecast_model import ForecastModel


class SARIMAXForecaster(ForecastModel):
    def __init__(
        self,
        order=(1, 1, 1),
        seasonal_order=None,
    ):
        self.order = order
        self.seasonal_order = seasonal_order
        self.preprocessor = SARIMAXPreprocessor()
        self.model = None
        self.results = None
        self.exog_cols = [
            "day_of_year_sin",
            "day_of_year_cos",
            "weekday_sin",
            "weekday_cos",
            "month_sin",
            "month_cos",
        ]

    def _prepare(self, X: pd.DataFrame, y: pd.Series | None = None):
        # print("In prepare")
        df, y_out = self.preprocessor.transform(X, y)
        X_out = df[self.exog_cols].copy()
        return X_out, y_out

    def fit(self, X, y):
        self.time_field = "datetime" if "datetime" in X.columns else "date"
        self.last_timestamp = pd.Timestamp(X[self.time_field].iloc[-1])
        X, y = self._prepare(X, y)
        self.model = SARIMAX(
            endog=y,
            exog=X,
            order=self.order,
            seasonal_order=self.seasonal_order,
            enforce_stationarity=False,
            enforce_invertibility=False,
        )
        self.results = self.model.fit(disp=False)
        return self

    def predict(self, X_future, X_history=None, y_history=None):
        size = len(X_future)
        time_field = getattr(self, "time_field", None)
        last_timestamp = getattr(self, "last_timestamp", None)
        if size and time_field in X_future.columns and last_timestamp is not None:
            frequency = "h" if time_field == "datetime" else "D"
            step = pd.Timedelta(hours=1 if frequency == "h" else 24)
            first = pd.Timestamp(X_future[time_field].iloc[0])
            if first > last_timestamp + step:
                gap = pd.date_range(last_timestamp + step, first - step, freq=frequency)
                bridge = pd.DataFrame([X_future.iloc[0].to_dict()] * len(gap))
                bridge[time_field] = gap
                X_future = pd.concat([bridge, X_future], ignore_index=True)
        X_future, _ = self._prepare(X_future)
        forecast = self.results.forecast(
            steps=len(X_future),
            exog=X_future,
        )
        return pd.Series(forecast.tolist()[-size:])

    def update(self, X_new, y_new, refit=False):
        self.time_field = "datetime" if "datetime" in X_new.columns else "date"
        self.last_timestamp = pd.Timestamp(X_new[self.time_field].iloc[-1])
        X_new, y_new = self._prepare(X_new, y_new)
        self.results = self.results.append(endog=y_new, exog=X_new, refit=refit)
        return self

    def save(self, path):
        joblib.dump(
            {
                "results": self.results,
                "order": self.order,
                "seasonal_order": self.seasonal_order,
            }
        )
        self.results.save(path)

    @classmethod
    def load(cls, path):
        data = joblib.load(path)
        obj = cls(order=data["order"], seasonal_order=data["seasonal_order"])
        obj.results = data["results"]
        return obj
