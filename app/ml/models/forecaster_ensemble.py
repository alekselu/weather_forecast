from collections import defaultdict
import pandas as pd
import joblib, os
from app.ml.core.forecast_model import ForecastModel
from app.ml.training.keys import format_city_key, parse_city_key


def normalize_city_key(city: str | None) -> str | None:
    if city is None:
        return None
    if city == "global":
        return city
    try:
        lat, lon = parse_city_key(city)
        return format_city_key(lat, lon)
    except Exception:
        return city


class ForecasterGate:
    def __init__(self):
        self.models = defaultdict(dict)
        self.is_global = {}

    def register_model(self, target: str, model: ForecastModel, city: str = None):
        city_key = normalize_city_key(city)
        if city_key is None:
            self.models[target]["global"] = model
            self.is_global[target] = True
        else:
            self.models[target][city_key] = model
            self.is_global[target] = False

    def has_city(self, city: str) -> bool:
        city_key = normalize_city_key(city)
        for city_models in self.models.values():
            if city_key in city_models:
                return True
        return False

    def clone(self) -> "ForecasterGate":
        cloned = ForecasterGate()
        cloned.models = defaultdict(dict)
        for target, city_models in self.models.items():
            cloned.models[target] = dict(city_models)
        cloned.is_global = dict(self.is_global)
        return cloned

    def predict(
        self,
        city: str,
        target: str,
        X_future: pd.DataFrame,
        X_history: pd.DataFrame,
        y_history: pd.Series,
    ):
        city_key = normalize_city_key(city)
        if self.is_global.get(target):
            model = self.models[target]["global"]
        else:
            model = self.models[target].get(city_key)
            if model is None:
                # Backward compatible lookup for legacy un-normalized keys.
                model = self.models[target].get(city)
        if model is None:
            raise ValueError(f"No model found for {target} in {city}")
        print("Chose model")
        return model.predict(X_future, X_history, y_history)

    def save(self, path: str) -> None:
        os.makedirs(path, exist_ok=True)
        joblib.dump(self, os.path.join(path, "ensemble.pkl"))

    @classmethod
    def load(cls, path: str) -> "ForecasterGate":
        return joblib.load(os.path.join(path, "ensemble.pkl"))
