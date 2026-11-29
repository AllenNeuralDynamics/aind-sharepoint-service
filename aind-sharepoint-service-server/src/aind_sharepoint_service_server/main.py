"""Starts and runs a FastAPI Server"""

import logging
import os
from asyncio import create_task
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.routing import APIRoute
from fastapi_cache import FastAPICache
from fastapi_cache.backends.inmemory import InMemoryBackend
from fastapi_cache.backends.redis import RedisBackend

# from redis import asyncio as aioredis  # noqa
from redis.asyncio import from_url  # noqa
from redis.asyncio.retry import Retry
from redis.backoff import ExponentialBackoff
from redis.exceptions import ConnectionError as RedisConnectionError
from redis.exceptions import TimeoutError as RedisTimeoutError

from aind_sharepoint_service_server import __version__ as service_version
from aind_sharepoint_service_server.configs import settings
from aind_sharepoint_service_server.list_cache import ListIndexCache
from aind_sharepoint_service_server.route import get_las_2020_list, router

# The log level can be set by adding an environment variable before launch.
log_level = os.getenv("LOG_LEVEL", "INFO")
logging.basicConfig(level=log_level)

description = """
## aind-sharepoint-service

Service to pull data from Sharepoint.

"""


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    """Init cache and add to lifespan of app"""
    # noinspection PyUnresolvedReferences
    app.state.las_2020_cache = ListIndexCache(
        name="las_2020", fetch_items=get_las_2020_list
    )
    if settings.redis_url is not None:
        # Time out instead of hanging if Redis is unreachable, and replace
        # dead connections (e.g., after a Redis restart) instead of failing
        redis = from_url(
            settings.redis_url.unicode_string(),
            socket_timeout=5,
            socket_connect_timeout=5,
            health_check_interval=30,
            retry=Retry(ExponentialBackoff(), 3),
            retry_on_error=[RedisConnectionError, RedisTimeoutError],
        )
        FastAPICache.init(RedisBackend(redis), prefix="fastapi-cache")
    else:
        FastAPICache.init(InMemoryBackend(), prefix="fastapi-cache")
    refresh_task = None
    if settings.cache_refresh_interval > 0:
        refresh_task = create_task(
            app.state.las_2020_cache.refresh_periodically(
                interval=settings.cache_refresh_interval
            )
        )
    yield
    if refresh_task is not None:
        refresh_task.cancel()


# noinspection PyTypeChecker
app = FastAPI(
    title="aind-sharepoint-service",
    description=description,
    summary="Serves data from Sharepoint.",
    version=service_version,
    lifespan=lifespan,
)

# noinspection PyTypeChecker
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["GET"],
    allow_headers=["*"],
)
app.include_router(router)

# Clean up the methods names that is generated in the client code
for route in router.routes:
    if isinstance(route, APIRoute):
        route.operation_id = route.name
