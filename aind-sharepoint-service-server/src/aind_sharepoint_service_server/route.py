"""Module to handle endpoint responses"""

from asyncio import to_thread
from collections import defaultdict
from functools import lru_cache
from threading import Lock
from typing import Any, Dict, List

from azure.core.credentials import AccessToken
from azure.identity import ClientSecretCredential
from fastapi import APIRouter, Path, Request, status
from fastapi_cache.decorator import cache
from httpx import AsyncClient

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


@lru_cache(maxsize=1)
def get_credential() -> ClientSecretCredential:
    """
    Credential shared by all requests. It keeps its access tokens in memory
    and only requests a new one shortly before the current one expires.

    Returns
    -------
    ClientSecretCredential

    """
    return ClientSecretCredential(
        tenant_id=settings.tenant_id,
        client_id=settings.client_id,
        client_secret=settings.client_secret.get_secret_value(),
    )


def get_token(scope: str) -> AccessToken:
    """
    Get an access token for a scope from the shared credential. This can
    make a blocking HTTP request, so call it from a worker thread.

    Parameters
    ----------
    scope : str

    Returns
    -------
    AccessToken

    """
    with _token_lock:
        return get_credential().get_token(scope)


async def get_access_token() -> str:
    """
    Get an access token for Microsoft Graph from the shared credential.

    Returns
    -------
    str

    """
    # get_token can make a blocking HTTP request, so keep it off the event
    # loop
    access_token = await to_thread(get_token, settings.resource_id)
    return access_token.token


async def get_las_2020_list() -> List[Dict[str, Any]]:
    """Get the LAS_2020 list items"""
    bearer_token = await get_access_token()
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


@cache(expire=21600)
async def get_las_2020_index() -> Dict[str, List[Dict[str, Any]]]:
    """Get the LAS_2020 list items grouped by subject id. The whole index is
    cached under one key, so it is evicted all at once and a subject can't
    be missing from a partly evicted index. The list changes rarely, so it
    is cached for 6 hours."""
    return await to_thread(build_las_2020_index, await get_las_2020_list())


# Not worthwhile to cache results for NSB lists
async def get_nsb_2019_list(
    subject_id: str, client: AsyncClient
) -> List[Dict[str, Any]]:
    """Get the NSB_2019 list items"""
    bearer_token = await get_access_token()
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
    subject_id: str, client: AsyncClient
) -> List[Dict[str, Any]]:
    """Get the NSB_2023 list items"""
    bearer_token = await get_access_token()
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
    subject_id: str, client: AsyncClient
) -> List[Dict[str, Any]]:
    """Get the NSB Present list items"""
    bearer_token = await get_access_token()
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
    # Only one request downloads the list on a cache miss. The others wait,
    # then read it from the cache.
    async with request.app.state.las_2020_lock:
        las_2020_index = await get_las_2020_index()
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
        subject_id=subject_id, client=request.app.state.graph_client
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
        subject_id=subject_id, client=request.app.state.graph_client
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
        subject_id=subject_id, client=request.app.state.graph_client
    )
    nsb_present_models = [
        NSB2023List.model_validate(item["fields"]) for item in nsb_present_list
    ]
    return nsb_present_models
