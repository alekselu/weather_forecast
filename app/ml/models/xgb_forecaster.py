import joblib
import pandas as pd

from xgboost import XGBRegressor

from app.ml.preprocessing.xgb_preprocessor import XGBPreprocessor
from app.ml.core.forecast_model import ForecastModel


class XGBForecaster(ForecastModel):
    def __init__(
        self,
        params=None,
        model=None,
    ):
        self.preprocessor = XGBPreprocessor()
        self.params = params or {}
        self.model = XGBRegressor(**self.params) if model is None else model

    def fit(self, X, y):
        self.input_columns = list(X.columns)
        self.city_id = None
        if "city_id" in X and X["city_id"].nunique() == 1:
            self.city_id = X["city_id"].iloc[0]
        X, y = self.preprocessor.transform(X, y)
        if X.empty:
            raise ValueError("Not enough complete lag observations for XGBoost")
        self.model.fit(X, y)
        return self

    def predict(self, X_future, X_history, y_history):
        X_history = X_history.copy().reset_index(drop=True)
        X_future = X_future.copy().reset_index(drop=True)
        y_history = y_history.reset_index(drop=True)
        requested = len(X_future)
        if not requested:
            return pd.Series(dtype=float)
        city_id = getattr(self, "city_id", None)
        if city_id is not None:
            X_history["city_id"] = city_id
            X_future["city_id"] = city_id

        time_field = "datetime" if "datetime" in X_future.columns else "date"
        frequency = "h" if time_field == "datetime" else "D"
        step = pd.Timedelta(hours=1 if frequency == "h" else 24)
        if city_id is not None:
            first = pd.Timestamp(X_future[time_field].iloc[0])
            history = X_history.assign(_target=y_history)
            history = history.loc[history[time_field] < first].drop_duplicates(
                time_field, keep="last"
            )
            if history.empty:
                raise ValueError("No previous observations for XGBoost forecast")
            history = (
                history.sort_values(time_field)
                .set_index(time_field)
                .asfreq(frequency)
                .reset_index()
            )
            history["_target"] = history["_target"].interpolate().ffill().bfill()
            history = history.ffill().bfill()
            y_history = history.pop("_target")
            X_history = history
            last = pd.Timestamp(X_history[time_field].iloc[-1])
            gap = pd.date_range(last + step, first - step, freq=frequency)
            if len(gap):
                bridge = pd.DataFrame([X_future.iloc[0].to_dict()] * len(gap))
                bridge[time_field] = gap
                X_future = pd.concat([bridge, X_future], ignore_index=True)

        input_columns = getattr(self, "input_columns", None)
        if input_columns is not None:
            X_history = X_history.reindex(columns=input_columns)
            X_future = X_future.reindex(columns=input_columns)
            # Future weather observations may omit a known exogenous input.
            # Carry its last known value forward within the same city.
            for column in input_columns:
                if column in (time_field, "city_id"):
                    continue
                if "city_id" in X_history:
                    previous = X_history.groupby("city_id")[column].last()
                    provided = X_future.groupby("city_id")[column].ffill()
                    X_future[column] = provided.fillna(
                        X_future["city_id"].map(previous)
                    )
                else:
                    X_future[column] = (
                        X_future[column].ffill().fillna(X_history[column].iloc[-1])
                    )
        history_size = (
            max(*self.preprocessor.lags, *self.preprocessor.rolling_windows) + 2
        )
        if city_id is not None:
            X_history = X_history.tail(history_size).reset_index(drop=True)
            y_history = y_history.tail(history_size).reset_index(drop=True)
        predictions = []
        for i in range(len(X_future)):
            next_row = X_future.iloc[i : i + 1]
            combined = pd.concat([X_history, next_row], ignore_index=True)
            X_processed, _ = self.preprocessor.transform(
                combined, pd.concat([y_history, y_history.iloc[-1:]], ignore_index=True)
            )
            if X_processed.empty or X_processed.index[-1] != len(combined) - 1:
                raise ValueError(
                    "Not enough recent observations for XGBoost prediction"
                )
            pred = float(self.model.predict(X_processed.iloc[-1:])[0])
            predictions.append(pred)
            X_history = combined
            y_history = pd.concat([y_history, pd.Series([pred])], ignore_index=True)
            if city_id is not None:
                X_history = X_history.tail(history_size).reset_index(drop=True)
                y_history = y_history.tail(history_size).reset_index(drop=True)
        return pd.Series(predictions[-requested:])

    def update(self, X_new, y_new, refit=False):
        return self.fit(X_new, y_new)

    def save(self, path):
        joblib.dump(
            {
                "model": self.model,
                "params": self.params,
                "input_columns": getattr(self, "input_columns", None),
                "city_id": getattr(self, "city_id", None),
            },
            path,
        )

    @classmethod
    def load(cls, path):
        data = joblib.load(path)
        obj = cls(
            params=data["params"],
        )
        obj.model = data["model"]
        obj.input_columns = data.get("input_columns")
        obj.city_id = data.get("city_id")
        return obj
