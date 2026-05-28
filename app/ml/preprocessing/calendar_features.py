import pandas as pd

from app.ml.preprocessing.cyclic_features import (
    CyclicFeatureEncoder,
)


class CalendarFeatureBuilder:
    def transform(
        self,
        df: pd.DataFrame,
    ) -> pd.DataFrame:

        df = df.copy()

        if "date" not in df.columns:
            date_source = "datetime"
        else:
            date_source = "date"

        df["month"] = df[date_source].dt.month
        df["weekday"] = df[date_source].dt.weekday
        df["day_of_year"] = df[date_source].dt.dayofyear

        df = CyclicFeatureEncoder.encode(
            df,
            "month",
            12,
        )

        df = CyclicFeatureEncoder.encode(
            df,
            "weekday",
            7,
        )

        df = CyclicFeatureEncoder.encode(
            df,
            "day_of_year",
            365,
        )

        return df
