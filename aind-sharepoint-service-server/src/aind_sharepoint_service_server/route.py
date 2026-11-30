"""Module to handle endpoint responses"""

from asyncio import to_thread
from collections import defaultdict
from threading import Lock
from time import monotonic
from typing import Any, Callable, Dict, List, Optional, Tuple

from azure.core.credentials import AccessToken
from azure.identity import ClientSecretCredential
from fastapi import APIRouter, Path, Request, Response, status
from fastapi_cache.decorator import cache
from fastapi_cache.key_builder import default_key_builder
from httpx import AsyncClient
from starlette.datastructures import State

from aind_sharepoint_service_server.configs import settings
from aind_sharepoint_service_server.handler import SessionHandler
from aind_sharepoint_service_server.models.core import HealthCheck
from aind_sharepoint_service_server.models.las_2020 import Las2020List
from aind_sharepoint_service_server.models.nsb_2019 import NSB2019List
from aind_sharepoint_service_server.models.nsb_2023 import NSB2023List

router = APIRouter()


# Held while getting a token, so when a new one is needed, one caller
# requests it and concurrent callers wait for it instead of each requesting
# their own
_token_lock = Lock()


def get_token(credential: ClientSecretCredential, scope: str) -> AccessToken:
    """
    Get an access token for a scope from the shared credential. This can
    make a blocking HTTP request, so call it from a worker thread.

    Parameters
    ----------
    credential : ClientSecretCredential
      The credential shared by all requests, created in the app lifespan.
    scope : str

    Returns
    -------
    AccessToken

    """
    with _token_lock:
        return credential.get_token(scope)


async def get_access_token(credential: ClientSecretCredential) -> str:
    """
    Get an access token for Microsoft Graph from the shared credential.

    Parameters
    ----------
    credential : ClientSecretCredential
      The credential shared by all requests, created in the app lifespan.

    Returns
    -------
    str

    """
    # get_token can make a blocking HTTP request, so keep it off the event
    # loop
    access_token = await to_thread(get_token, credential, settings.resource_id)
    return access_token.token


async def get_las_2020_list(
    credential: ClientSecretCredential,
) -> List[Dict[str, Any]]:
    """Get the LAS_2020 list items"""
    bearer_token = await get_access_token(credential)
    headers = {
        "Authorization": f"Bearer {bearer_token}",
        "Content-Type": "application/json",
    }
    # Only item fields are used, so skip the other item metadata. Large pages
    # avoid sequential round trips.
    params = {
        "expand": "fields",
        "$select": "id",
        "$top": "5000",
        "$filter": "fields/ReqPro1 eq 'Retro-Orbital Injection'",
    }
    async with AsyncClient(headers=headers, timeout=120) as client:
        session_handler = SessionHandler(client=client)
        list_items = await session_handler.get_list_items(
            list_items_url=settings.las_2020_url, params=params
        )
    return list_items


def build_las_2020_index(
    items: List[Dict[str, Any]],
) -> Dict[str, List[Dict[str, Any]]]:
    """
    Group list items by each word in their Title, which holds subject ids.
    Parameters
    ----------
    items : List[Dict[str, Any]]

    Returns
    -------
    Dict[str, List[Dict[str, Any]]]
      Maps each word in a Title to the matching items' fields.

    """
    index = defaultdict(list)
    for item in items:
        fields = item.get("fields", dict())
        for word in dict.fromkeys(fields.get("Title", "").split(" ")):
            index[word].append(fields)
    return dict(index)


def key_builder_without_credential(
    func: Callable[..., Any],
    namespace: str = "",
    *,
    request: Optional[Request] = None,
    response: Optional[Response] = None,
    args: Tuple[Any, ...],
    kwargs: Dict[str, Any],
) -> str:
    """
    Build the default cache key, leaving out the credential. Its repr holds
    its memory address, so it would give each process and each restart its
    own key. Without it, the key is the same as when the function took no
    credential, and all replicas share one cached value.

    Returns
    -------
    str

    """
    return default_key_builder(
        func,
        namespace,
        request=request,
        response=response,
        args=tuple(
            a for a in args if not isinstance(a, ClientSecretCredential)
        ),
        kwargs={k: v for k, v in kwargs.items() if k != "credential"},
    )


@cache(expire=21600, key_builder=key_builder_without_credential)
async def get_las_2020_index(
    credential: ClientSecretCredential,
) -> Dict[str, List[Dict[str, Any]]]:
    """Get the LAS_2020 list items grouped by subject id. The whole index is
    cached under one key, so it is evicted all at once and a subject can't
    be missing from a partly evicted index. The list changes rarely, so it
    is cached for 6 hours."""
    return await to_thread(
        build_las_2020_index, await get_las_2020_list(credential)
    )


# How long each process keeps the parsed LAS_2020 index in memory before
# reading the shared copy in the cache again. Reading and parsing the whole
# index on every request made concurrent requests wait on each other.
LAS_2020_MEMORY_SECONDS = 600


async def get_las_2020_index_in_memory(
    state: State, credential: ClientSecretCredential
) -> Dict[str, List[Dict[str, Any]]]:
    """
    Get the LAS_2020 index from this process's memory. When it's missing or
    older than LAS_2020_MEMORY_SECONDS, read it from the cache, which
    downloads the list if the cache doesn't have it. Only one request
    reads it at a time; the others wait and then use the copy in memory.

    Parameters
    ----------
    state : State
      The app state, which holds the index, when it expires, and the lock.
    credential : ClientSecretCredential

    Returns
    -------
    Dict[str, List[Dict[str, Any]]]

    """
    if monotonic() < state.las_2020_expires_at:
        return state.las_2020_index
    async with state.las_2020_lock:
        # Another request may have read it while we waited
        if monotonic() >= state.las_2020_expires_at:
            state.las_2020_index = await get_las_2020_index(
                credential=credential
            )
            state.las_2020_expires_at = monotonic() + LAS_2020_MEMORY_SECONDS
    return state.las_2020_index


# Not worthwhile to cache results for NSB lists
async def get_nsb_2019_list(
    subject_id: str, client: AsyncClient, credential: ClientSecretCredential
) -> List[Dict[str, Any]]:
    """Get the NSB_2019 list items"""
    bearer_token = await get_access_token(credential)
    headers = {
        "Authorization": f"Bearer {bearer_token}",
        "Content-Type": "application/json",
    }
    params = {
        "expand": "fields",
        "$filter": f"fields/LabTracks_x0020_ID eq '{subject_id}'",
    }
    session_handler = SessionHandler(client=client, headers=headers)
    return await session_handler.get_list_items(
        list_items_url=settings.nsb_2019_url, params=params
    )


async def get_nsb_2023_list(
    subject_id: str, client: AsyncClient, credential: ClientSecretCredential
) -> List[Dict[str, Any]]:
    """Get the NSB_2023 list items"""
    bearer_token = await get_access_token(credential)
    headers = {
        "Authorization": f"Bearer {bearer_token}",
        "Content-Type": "application/json",
    }
    params = {
        "expand": "fields",
        "$filter": f"fields/LabTracks_x0020_ID1 eq '{subject_id}'",
    }
    session_handler = SessionHandler(client=client, headers=headers)
    return await session_handler.get_list_items(
        list_items_url=settings.nsb_2023_url, params=params
    )


async def get_nsb_present_list(
    subject_id: str, client: AsyncClient, credential: ClientSecretCredential
) -> List[Dict[str, Any]]:
    """Get the NSB Present list items"""
    bearer_token = await get_access_token(credential)
    headers = {
        "Authorization": f"Bearer {bearer_token}",
        "Content-Type": "application/json",
    }
    params = {
        "expand": "fields",
        "$filter": f"fields/LabTracks_x0020_ID1 eq '{subject_id}'",
    }
    session_handler = SessionHandler(client=client, headers=headers)
    return await session_handler.get_list_items(
        list_items_url=settings.nsb_present_url, params=params
    )


@router.get(
    "/healthcheck",
    tags=["healthcheck"],
    summary="Perform a Health Check",
    response_description="Return HTTP Status Code 200 (OK)",
    status_code=status.HTTP_200_OK,
    response_model=HealthCheck,
    operation_id="get_health",
)
async def get_health() -> HealthCheck:
    """
    ## Endpoint to perform a healthcheck on.

    Returns:
        HealthCheck: JSON response with the health status
    """
    return HealthCheck()


@router.get(
    "/las_2020/{subject_id}",
    response_model=List[Las2020List],
    operation_id="get_las_2020",
)
async def get_las_2020(
    request: Request,
    subject_id: str = Path(
        ...,
        openapi_examples={
            "default": {
                "summary": "A sample subject ID",
                "description": "Example subject ID for LAS 2020",
                "value": "805811",
            }
        },
    ),
):
    """
    # LAS 2020 Endpoint
    Retrieve information from the LAS 2020 list for a given subject ID.
    """
    las_2020_index = await get_las_2020_index_in_memory(
        request.app.state, request.app.state.credential
    )
    las_2020_items = las_2020_index.get(subject_id, [])
    las_2020_models = [
        Las2020List.model_validate(fields) for fields in las_2020_items
    ]
    return las_2020_models


@router.get(
    "/nsb_2019/{subject_id}",
    response_model=List[NSB2019List],
    operation_id="get_nsb_2019",
)
async def get_nsb_2019(
    request: Request,
    subject_id: str = Path(
        ...,
        openapi_examples={
            "default": {
                "summary": "A sample subject ID",
                "description": "Example subject ID for NSB 2019",
                "value": "656374",
            }
        },
    ),
):
    """
    # NSB 2019 Endpoint
    Retrieve information from the NSB 2019 list for a given subject ID.
    """

    nsb_2019_list = await get_nsb_2019_list(
        subject_id=subject_id,
        client=request.app.state.graph_client,
        credential=request.app.state.credential,
    )
    nsb_2019_models = [
        NSB2019List.model_validate(item["fields"]) for item in nsb_2019_list
    ]
    return nsb_2019_models


@router.get(
    "/nsb_2023/{subject_id}",
    response_model=List[NSB2023List],
    operation_id="get_nsb_2023",
)
async def get_nsb_2023(
    request: Request,
    subject_id: str = Path(
        ...,
        openapi_examples={
            "default": {
                "summary": "A sample subject ID",
                "description": "Example subject ID for NSB 2023",
                "value": "657849",
            }
        },
    ),
):
    """
    # NSB 2023 Endpoint
    Retrieve information from the NSB 2023-Archive list for a given subject ID.
    """

    nsb_2023_list = await get_nsb_2023_list(
        subject_id=subject_id,
        client=request.app.state.graph_client,
        credential=request.app.state.credential,
    )
    nsb_2023_models = [
        NSB2023List.model_validate(item["fields"]) for item in nsb_2023_list
    ]
    return nsb_2023_models


@router.get(
    "/nsb_present/{subject_id}",
    response_model=List[NSB2023List],
    operation_id="get_nsb_present",
)
async def get_nsb_present(
    request: Request,
    subject_id: str = Path(
        ...,
        openapi_examples={
            "default": {
                "summary": "A sample subject ID",
                "description": "Example subject ID for NSB Present",
                "value": "790025",
            }
        },
    ),
):
    """
    # NSB Present Endpoint
    Retrieve information from the NSB 2023-Present list for a given subject ID.
    """

    nsb_present_list = await get_nsb_present_list(
        subject_id=subject_id,
        client=request.app.state.graph_client,
        credential=request.app.state.credential,
    )
    nsb_present_models = [
        NSB2023List.model_validate(item["fields"]) for item in nsb_present_list
    ]
    return nsb_present_models
