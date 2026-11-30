"""Test routes"""

import asyncio
import time
from typing import Any, Dict, List
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from azure.core.credentials import AccessToken
from azure.identity import ClientSecretCredential
from fastapi.testclient import TestClient
from fastapi_cache.key_builder import default_key_builder
from starlette.datastructures import State

from aind_sharepoint_service_server.route import (
    build_las_2020_index,
    get_access_token,
    get_las_2020_index,
    get_las_2020_index_in_memory,
    get_las_2020_list,
    get_nsb_2019_list,
    get_nsb_2023_list,
    get_nsb_present_list,
    key_builder_without_credential,
)


def test_build_las_2020_index(
    mock_get_las_2020_list_items: List[Dict[str, Any]],
):
    """Tests each subject id in a Title maps to the item's fields once."""
    duplicate = {"fields": {"Title": "797823 797823", "id": "dup"}}
    index = build_las_2020_index(mock_get_las_2020_list_items + [duplicate])
    assert {
        "797822",
        "797823",
        "797824",
        "794240",
        "794241",
        "794353",
        "794354",
        "796053",
        "796054",
    } == set(index.keys())
    assert [
        mock_get_las_2020_list_items[0]["fields"],
        duplicate["fields"],
    ] == index["797823"]


class TestKeyBuilderWithoutCredential:
    """Tests key_builder_without_credential"""

    @staticmethod
    def key(func, *args, **kwargs) -> str:
        """Key for a call of func"""
        return key_builder_without_credential(
            func, "fastapi-cache:", args=args, kwargs=kwargs
        )

    def test_ignores_credential(self):
        """Tests different credentials, positional or keyword, give the same
        key as calling with no arguments, which was the key before the
        function took a credential"""
        first = ClientSecretCredential("tenant-id", "client-id", "secret")
        second = ClientSecretCredential("tenant-id", "client-id", "secret")
        no_args_key = default_key_builder(
            get_las_2020_index, "fastapi-cache:", args=(), kwargs={}
        )
        assert no_args_key == self.key(get_las_2020_index, first)
        assert no_args_key == self.key(get_las_2020_index, second)
        assert no_args_key == self.key(get_las_2020_index, credential=first)

    def test_keeps_other_arguments(self):
        """Tests arguments other than the credential still change the key"""
        credential = ClientSecretCredential("tenant-id", "client-id", "secret")
        assert self.key(get_las_2020_index, credential, "a") != self.key(
            get_las_2020_index, credential, "b"
        )
        assert self.key(
            get_las_2020_index, credential=credential, list_id="a"
        ) != self.key(get_las_2020_index, credential=credential, list_id="b")


@pytest.mark.asyncio
class TestRoute:
    """Test Routes."""

    async def test_get_health(self, client: TestClient):
        """Tests a good response"""
        response = client.get("/healthcheck")
        assert 200 == response.status_code
        assert "OK" == response.json()["status"]

    async def test_get_access_token_concurrent_calls(self):
        """Tests concurrent calls get tokens from the credential one at a
        time, so a new token is only requested once"""
        in_flight = []
        overlapped = []

        def get_token(*args):
            """Record whether another get_token call was running"""
            overlapped.append(bool(in_flight))
            in_flight.append(1)
            time.sleep(0.001)
            in_flight.pop()
            return AccessToken(token="abc", expires_on=100)

        credential = MagicMock()
        credential.get_token.side_effect = get_token
        tokens = await asyncio.gather(
            *[get_access_token(credential) for _ in range(32)]
        )
        assert ["abc"] * 32 == tokens
        assert 32 == credential.get_token.call_count
        assert not any(overlapped)

    async def test_get_access_token_runs_off_event_loop(self):
        """Tests the blocking token request runs in a worker thread, not
        on the event loop"""
        running_loops = []

        def get_token(*args):
            """Record the event loop running in this thread, if any"""
            try:
                running_loops.append(asyncio.get_running_loop())
            except RuntimeError:
                running_loops.append(None)
            return AccessToken(token="abc", expires_on=100)

        credential = MagicMock()
        credential.get_token.side_effect = get_token
        assert "abc" == await get_access_token(credential)
        assert [None] == running_loops

    async def test_get_access_token(self):
        """Tests get_access_token requests the Graph scope from the
        credential"""
        credential = MagicMock()
        credential.get_token.return_value = AccessToken(
            token="abc", expires_on=100
        )
        token = await get_access_token(credential)
        credential.get_token.assert_called_once_with(
            "https://graph.microsoft.com/.default"
        )
        assert "abc" == token

    @patch("aind_sharepoint_service_server.route.get_access_token")
    @patch(
        "aind_sharepoint_service_server.handler.SessionHandler.get_list_items"
    )
    @patch("aind_sharepoint_service_server.route.AsyncClient")
    async def test_get_las_2020_list(
        self,
        mock_client: MagicMock,
        mock_get_list_items: MagicMock,
        mock_get_access_token: MagicMock,
        mock_get_las_2020_list_items: List[Dict[str, Any]],
    ):
        """Tests get_las_2020_list method"""
        mock_get_access_token.return_value = "abc"
        mock_get_list_items.return_value = mock_get_las_2020_list_items
        credential = MagicMock()
        list_items = await get_las_2020_list(credential)
        mock_get_access_token.assert_awaited_once_with(credential)
        mock_client.assert_called_once()
        assert 4 == len(list_items)

    @patch("aind_sharepoint_service_server.route.get_las_2020_list")
    async def test_get_las_2020_index(
        self,
        mock_get_las_2020_list: AsyncMock,
        mock_get_las_2020_list_items: List[Dict[str, Any]],
    ):
        """Tests get_las_2020_index groups the list items by subject id"""
        mock_get_las_2020_list.return_value = mock_get_las_2020_list_items
        credential = MagicMock()
        index = await get_las_2020_index(credential=credential)
        assert [mock_get_las_2020_list_items[0]["fields"]] == index["797823"]
        mock_get_las_2020_list.assert_awaited_once_with(credential)

    async def test_get_las_2020(
        self,
        client: TestClient,
        mock_get_las_2020_list_items: List[Dict[str, Any]],
    ):
        """Tests get_las_2020 route returns the subject's items, or an empty
        list for an unknown subject, reading the index once with the shared
        credential and then serving from memory"""
        fields = [mock_get_las_2020_list_items[0]["fields"]]
        client.app.state.las_2020_expires_at = float("-inf")
        with patch(
            "aind_sharepoint_service_server.route.get_las_2020_index",
            return_value={"797823": fields},
        ) as mock_get_index:
            response = client.get("/las_2020/797823")
            unknown_response = client.get("/las_2020/000000")
        assert 200 == response.status_code
        assert 1 == len(response.json())
        assert 200 == unknown_response.status_code
        assert [] == unknown_response.json()
        mock_get_index.assert_awaited_once_with(
            credential=client.app.state.credential
        )
        client.app.state.las_2020_expires_at = float("-inf")

    @patch("aind_sharepoint_service_server.route.get_las_2020_index")
    async def test_get_las_2020_index_in_memory(
        self, mock_get_index: AsyncMock
    ):
        """Tests concurrent requests on an empty memory read the index from
        the cache once, while holding the lock, and later requests use the
        copy in memory until it expires"""
        state = State()
        state.las_2020_lock = asyncio.Lock()
        state.las_2020_index = {}
        state.las_2020_expires_at = float("-inf")
        credential = MagicMock()

        async def get_index(credential):
            """A slow read of the cache that requires the lock"""
            assert state.las_2020_lock.locked()
            await asyncio.sleep(0.01)
            return {"797823": [{"Title": "797823"}]}

        mock_get_index.side_effect = get_index
        results = await asyncio.gather(
            *[
                get_las_2020_index_in_memory(state, credential)
                for _ in range(32)
            ]
        )
        assert all(r == {"797823": [{"Title": "797823"}]} for r in results)
        mock_get_index.assert_awaited_once_with(credential=credential)

        await get_las_2020_index_in_memory(state, credential)
        assert 1 == mock_get_index.await_count

        state.las_2020_expires_at = float("-inf")
        await get_las_2020_index_in_memory(state, credential)
        assert 2 == mock_get_index.await_count

    @patch("aind_sharepoint_service_server.route.get_access_token")
    @patch(
        "aind_sharepoint_service_server.handler.SessionHandler.get_list_items"
    )
    async def test_get_nsb_2023_list(
        self,
        mock_get_list_items: MagicMock,
        mock_get_access_token: MagicMock,
        mock_get_nsb_2023_list_items: List[Dict[str, Any]],
    ):
        """Tests get_nsb_2023_list method"""
        mock_get_access_token.return_value = "abc"
        mock_get_list_items.return_value = mock_get_nsb_2023_list_items
        credential = MagicMock()
        list_items = await get_nsb_2023_list(
            subject_id="657849", client=MagicMock(), credential=credential
        )
        mock_get_access_token.assert_awaited_once_with(credential)
        assert 1 == len(list_items)

    @patch("aind_sharepoint_service_server.route.get_nsb_2023_list")
    async def test_get_nsb_2023(
        self,
        mock_get_nsb_2023_list: MagicMock,
        client: TestClient,
        mock_get_nsb_2023_list_items: List[Dict[str, Any]],
    ):
        """Tests get_nsb_2023 route"""
        mock_get_nsb_2023_list.return_value = mock_get_nsb_2023_list_items
        response = client.get("/nsb_2023/657849")
        assert 200 == response.status_code
        mock_get_nsb_2023_list.assert_awaited_once_with(
            subject_id="657849",
            client=client.app.state.graph_client,
            credential=client.app.state.credential,
        )
        assert 1 == len(response.json())

    @patch("aind_sharepoint_service_server.route.get_access_token")
    @patch(
        "aind_sharepoint_service_server.handler.SessionHandler.get_list_items"
    )
    async def test_get_nsb_2019_list(
        self,
        mock_get_list_items: MagicMock,
        mock_get_access_token: MagicMock,
        mock_get_nsb_2019_list_items: List[Dict[str, Any]],
    ):
        """Tests get_nsb_2019_list method"""
        mock_get_access_token.return_value = "abc"
        mock_get_list_items.return_value = mock_get_nsb_2019_list_items
        credential = MagicMock()
        list_items = await get_nsb_2019_list(
            subject_id="656374", client=MagicMock(), credential=credential
        )
        mock_get_access_token.assert_awaited_once_with(credential)
        assert 1 == len(list_items)

    @patch("aind_sharepoint_service_server.route.get_nsb_2019_list")
    async def test_get_nsb_2019(
        self,
        mock_get_nsb_2019_list: MagicMock,
        client: TestClient,
        mock_get_nsb_2019_list_items: List[Dict[str, Any]],
    ):
        """Tests get_nsb_2023 route"""
        mock_get_nsb_2019_list.return_value = mock_get_nsb_2019_list_items
        response = client.get("/nsb_2019/656374")
        assert 200 == response.status_code
        mock_get_nsb_2019_list.assert_awaited_once_with(
            subject_id="656374",
            client=client.app.state.graph_client,
            credential=client.app.state.credential,
        )
        assert 1 == len(response.json())

    @patch("aind_sharepoint_service_server.route.get_access_token")
    @patch(
        "aind_sharepoint_service_server.handler.SessionHandler.get_list_items"
    )
    async def test_get_nsb_present_list(
        self,
        mock_get_list_items: MagicMock,
        mock_get_access_token: MagicMock,
        mock_get_nsb_present_list_items: List[Dict[str, Any]],
    ):
        """Tests get_nsb_present_list method"""
        mock_get_access_token.return_value = "abc"
        mock_get_list_items.return_value = mock_get_nsb_present_list_items
        credential = MagicMock()
        list_items = await get_nsb_present_list(
            subject_id="790025", client=MagicMock(), credential=credential
        )
        mock_get_access_token.assert_awaited_once_with(credential)
        assert 1 == len(list_items)

    @patch("aind_sharepoint_service_server.route.get_nsb_present_list")
    async def test_get_nsb_present(
        self,
        mock_get_nsb_present_list: MagicMock,
        client: TestClient,
        mock_get_nsb_present_list_items: List[Dict[str, Any]],
    ):
        """Tests get_nsb_present route"""
        mock_get_nsb_present_list.return_value = (
            mock_get_nsb_present_list_items
        )
        response = client.get("/nsb_present/790025")
        assert 200 == response.status_code
        mock_get_nsb_present_list.assert_awaited_once_with(
            subject_id="790025",
            client=client.app.state.graph_client,
            credential=client.app.state.credential,
        )
        assert 1 == len(response.json())


if __name__ == "__main__":
    pytest.main([__file__])
