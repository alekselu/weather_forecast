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

    def _find_model(self, target: str, city: str):
        models = self.models.get(target, {})
        if self.is_global.get(target):
            return models.get("global")
        key = normalize_city_key(city)
        model = models.get(key)
        if model is not None:
            return model
        # Older serialized ensembles use raw coordinate strings.
        for saved_key, candidate in models.items():
            if normalize_city_key(saved_key) == key:
                return candidate
        return None

    def has_model(self, target: str, city: str) -> bool:
        return self._find_model(target, city) is not None

    def has_city(self, city: str) -> bool:
        return any(self.has_model(target, city) for target in self.models)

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
        model = self._find_model(target, city)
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
