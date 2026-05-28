```mermaid
flowchart TB

    api["Forecast API Controller
    FastAPI endpoint /forecast"]

    predictor["Predictor
    Builds prediction date ranges
    and feature datasets"]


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

    openmeteo["Open-Meteo Client"]


    %% Historical data
    predictor -->|"Reads historical data"| dbaccess

    dbaccess -->|"Queries"| db[(PostgreSQL)]

    %% Unknown city flow
    api -->|"Unknown city request"| cityservice

    cityservice -->|"Downloads weather history"| openmeteo

    openmeteo -->|"Calls API"| ext["Open-Meteo API"]

    cityservice -->|"Stores city and weather data"| dbaccess

    cityservice -->|"Triggers background training"| trainer

    trainer -->|"Stores trained models"| registry

    trainer -->|"Writes .pkl weights"| files["PKL Model Files"]

    %% Startup loading
    loader -->|"Loads models at startup"| files

    loader -->|"Populates"| registry

```