```mermaid
flowchart TB

    api["Forecast API Controller
    FastAPI endpoint /forecast"]

    predictor["Predictor
    Builds prediction date ranges
    and feature datasets"]

    forecaster["Forecaster
    Performs ML inference
    for weather parameters"]

    registry["Model Registry
    In-memory loaded models"]

    loader["Model Loader
    Loads models from .pkl files"]

    trainer["Model Trainer
    Trains models for cities
    and weather parameters"]

    cityservice["City Initialization Service
    Handles unknown cities"]

    dbaccess["Database Access Layer
    PostgreSQL access"]

    response["Prediction Response"]

    %% Main prediction flow
    api -->|"Creates PredictRequest"| predictor

    predictor -->|"Gets target models"| registry

    predictor -->|"Builds X_future"| forecaster

    forecaster -->|"Uses trained models"| registry

    forecaster -->|"Returns predictions"| response

    %% Historical data
    predictor -->|"Reads historical data"| dbaccess


    cityservice -->|"Triggers background training"| trainer

    trainer -->|"Stores trained models"| registry

    trainer -->|"Writes .pkl weights"| files["PKL Model Files"]


    loader -->|"Populates"| registry

    %% Cron retraining
    cron["Cron Service"] -->|"Triggers retraining"| trainer
```