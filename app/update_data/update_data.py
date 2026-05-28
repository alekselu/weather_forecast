import asyncio
import logging
from datetime import datetime, timedelta

from app.router.messages.messages import (
    Request,
    TimeRequestParams,
    RequiredRequestParams,
    PlacedResponseData,
)
from app.router.router import AsyncRouter
from app.db.utils import ApiDbProxy
from app.core.logging import setup_logging
from app.utils.structures import TimePeriod, Place, City, Coordinates
from app.core.logging import LoggerAdapter

setup_logging()
default_logger = logging.getLogger(__name__)
logger = LoggerAdapter("CRON", default_logger)

INTERNAL_DB_FIELDS = {"id", "city_id", "date", "datetime"}


def _verify_request(
    request: Request, db_proxy: ApiDbProxy, time_period: TimePeriod
) -> None:
    request_fields = request.requested_params()
    params = request_fields.get(time_period, ())
    db_fields = set(db_proxy.get_period_table_params(time_period))
    db_fields -= INTERNAL_DB_FIELDS
    params_set = set(params)
    if params_set == db_fields:
        return
    diff = db_fields - params_set
    if diff:
        logger.warning(
            f"Request processes fewer fields than DB provides for {time_period}: {diff}"
        )
    diff = params_set - db_fields
    if diff:
        logger.error(
            f"Request processes extra fields not in DB for {time_period}: {diff}"
        )
        raise ValueError("Incorrect request structure")


async def _process_request(
    router: AsyncRouter,
    necessary_params: RequiredRequestParams,
    time_params: TimeRequestParams,
    db_proxy: ApiDbProxy,
    time_periods: list[TimePeriod],
) -> PlacedResponseData:
    request = Request(necessary_params, time_params, time_periods)
    for period in time_periods:
        _verify_request(request, db_proxy, period)
    response: PlacedResponseData = await router.send_request(request)
    logger.debug(response.data)
    return response


def _get_time_period_for_update() -> TimeRequestParams:
    today = datetime.today()
    yesterday = today - timedelta(days=1)
    return TimeRequestParams(start_date=yesterday.date(), end_date=today.date())


async def main():
    logger.info("script started")
    router = AsyncRouter()
    db_proxy = ApiDbProxy()

    cities: list[Place] = db_proxy.get_all_cities()

    if len(cities) == 0:
        logger.warning(
            "No cities found in DB. "
            "Add cities via POST /cities before running the update script."
        )
        await router.aclose()
        return

    time_periods = [TimePeriod.DAILY, TimePeriod.HOURLY]

    for city in cities:
        necessary_params = RequiredRequestParams(coords=city.coords)
        time_params = _get_time_period_for_update()
        try:
            response = await _process_request(
                router, necessary_params, time_params, db_proxy, time_periods
            )
            db_proxy.insert_into_table(city.city, response)
        except Exception as e:
            logger.error(f"Failed to update city {city.city.name}: {e}")

    logger.info("script finished")
    await router.aclose()


asyncio.run(main())

