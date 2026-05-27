from enum import StrEnum
import asyncio
from typing import Dict


class TrainingStatus(StrEnum):
    PENDING = "pending"  # job поставлен в очередь
    RUNNING = "running"  # данные качаются / модель учится
    FAILED = "failed"  # завершилось с ошибкой


class TrainingRegistry:
    """
    Потокобезопасный реестр статусов фонового обучения.
    ModelRegistry хранит готовые модели; TrainingRegistry — только "в процессе".
    """

    def __init__(self) -> None:
        self._lock = asyncio.Lock()
        self._statuses: Dict[str, TrainingStatus] = {}

    async def try_start(self, city_key: str) -> bool:
        """
        Атомарно пытается зарезервировать город для обучения.
        Возвращает True, если удалось (статуса не было или был FAILED).
        Возвращает False, если уже PENDING/RUNNING.
        """
        async with self._lock:
            status = self._statuses.get(city_key)
            if status in (TrainingStatus.PENDING, TrainingStatus.RUNNING):
                return False
            self._statuses[city_key] = TrainingStatus.PENDING
            return True

    async def set_running(self, city_key: str) -> None:
        async with self._lock:
            self._statuses[city_key] = TrainingStatus.RUNNING

    async def complete(self, city_key: str) -> None:
        """Удаляем запись — модель теперь живёт в ModelRegistry."""
        async with self._lock:
            self._statuses.pop(city_key, None)

    async def fail(self, city_key: str) -> None:
        async with self._lock:
            self._statuses[city_key] = TrainingStatus.FAILED

    def status(self, city_key: str) -> TrainingStatus | None:
        return self._statuses.get(city_key)
