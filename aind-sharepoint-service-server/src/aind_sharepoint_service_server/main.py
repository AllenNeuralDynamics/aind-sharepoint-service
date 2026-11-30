"""Starts and runs a FastAPI Server"""

import logging
import os
from asyncio import Lock
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from azure.identity import ClientSecretCredential
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi_cache import FastAPICache
from fastapi_cache.backends.inmemory import InMemoryBackend
from fastapi_cache.backends.redis import RedisBackend
from httpx import AsyncClient, Timeout

# from redis import asyncio as aioredis  # noqa
from redis.asyncio import from_url  # noqa
from redis.asyncio.retry import Retry
from redis.backoff import ExponentialBackoff
from redis.exceptions import ConnectionError as RedisConnectionError
from redis.exceptions import TimeoutError as RedisTimeoutError

from aind_sharepoint_service_server import __version__ as service_version
from aind_sharepoint_service_server.configs import settings
from aind_sharepoint_service_server.route import router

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
    app.state.las_2020_lock = Lock()
    # The parsed LAS 2020 index this process serves requests from, and when
    # it should be read from the cache again
    app.state.las_2020_index = {}
    app.state.las_2020_expires_at = float("-inf")
    # Shared by the NSB list requests so they reuse connections to Graph
    # instead of opening new ones for every request. The metadata service
    # waits up to 20 seconds for these, so give up before then.
    app.state.graph_client = AsyncClient(timeout=Timeout(15, connect=10))
    # Shared by all requests. It keeps its access tokens in memory and only
    # requests a new one shortly before the current one expires.
    app.state.credential = ClientSecretCredential(
        tenant_id=settings.tenant_id,
        client_id=settings.client_id,
        client_secret=settings.client_secret.get_secret_value(),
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
    yield
    await app.state.graph_client.aclose()
    app.state.credential.close()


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
