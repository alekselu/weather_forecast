import asyncio
import logging
from app.ml.training.training_registry import TrainingRegistry
from app.ml.registry import ModelRegistry
from app.ml.training.historical_fetcher import HistoricalDataFetcher
from app.ml.trainer import Trainer
from app.utils.structures import Coordinates

logger = logging.getLogger(__name__)


class CityTrainer:
    def __init__(
        self,
        training_registry: TrainingRegistry,
        model_registry: ModelRegistry,
        fetcher: HistoricalDataFetcher,
        trainer: Trainer,  # существующий класс
    ) -> None:
        self._tr_reg = training_registry
        self._ml_reg = model_registry
        self._fetcher = fetcher
        self._trainer = trainer

    async def train_city(
        self, city_key: str, city_name: str, coords: Coordinates
    ) -> None:
        """
        Запускается как asyncio.create_task() — не блокирует event loop.
        Шаги:
          1. Скачать исторические данные → БД
          2. Обучить модели для города (в executor, не блокируя loop)
          3. Атомарно зарегистрировать в ModelRegistry
          4. Убрать из TrainingRegistry
        """
        try:
            await self._tr_reg.set_running(city_key)

            # 1. Сбор данных (I/O-bound, уже async)
            logger.info("Fetching historical data for %s (%s)", city_name, city_key)
            await self._fetcher.fetch_and_store(coords, city_name)

            # 2. Обучение (CPU-bound → executor)
            logger.info("Training models for %s", city_key)
            loop = asyncio.get_running_loop()
            new_models = await loop.run_in_executor(
                None,
                self._trainer.train_city_blocking,  # см. ниже
                city_key,
                city_name,
            )

            # 3. Атомарная подмена: регистрируем каждую (target, city) пару
            for target, model in new_models.items():
                self._ml_reg.register_model(target=target, model=model, city=city_key)
            logger.info("Models for %s promoted to registry", city_key)

        except Exception:
            logger.exception("Failed to train city %s", city_key)
            await self._tr_reg.fail(city_key)
            return

        await self._tr_reg.complete(city_key)
