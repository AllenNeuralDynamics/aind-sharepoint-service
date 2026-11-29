"""Tests for handler module"""

from unittest.mock import AsyncMock, MagicMock, call, patch

import pytest
from httpx import HTTPStatusError, Request, Response

from aind_sharepoint_service_server.handler import SessionHandler


@pytest.mark.asyncio
class TestSessionHandler:
    """Tests methods in SessionHandler class"""

    async def test_get_list_items(self, mock_get_las_2020_responses):
        """Tests get_list_items method."""
        session_handler = SessionHandler(client=mock_get_las_2020_responses)
        result = await session_handler.get_list_items(
            list_items_url="", params=dict()
        )
        assert len(result) == 4
        mock_get_las_2020_responses.get.assert_has_calls(
            [
                call("", params=dict(), headers=None),
                call(
                    "https://graph.microsoft.com/v1.0/sites/las_site_id/lists"
                    "/las_2020_list_id/items?expand=fields&$filter=fields%2f"
                    "ReqPro1+eq+%27Retro-Orbital+Injection%27&$skiptoken="
                    "some_skip_token",
                    params=None,
                    headers=None,
                ),
            ]
        )

    async def test_get_list_items_sends_headers(self):
        """Tests the headers are sent with each request, so a shared client
        can be used."""
        request = Request("GET", "https://example.com")
        mock_client = MagicMock()
        mock_client.get = AsyncMock(
            return_value=Response(200, json={"value": []}, request=request)
        )
        headers = {"Authorization": "Bearer abc"}
        session_handler = SessionHandler(client=mock_client, headers=headers)
        await session_handler.get_list_items(
            list_items_url="https://example.com", params=dict()
        )
        mock_client.get.assert_awaited_once_with(
            "https://example.com", params=dict(), headers=headers
        )

    @patch("aind_sharepoint_service_server.handler.sleep")
    async def test_get_list_items_retry(self, mock_sleep: AsyncMock):
        """Tests rate limit errors are retried with backoff."""
        request = Request("GET", "https://example.com")
        mock_client = MagicMock()
        mock_client.get = AsyncMock(
            side_effect=[
                Response(429, request=request),
                Response(503, request=request),
                Response(200, json={"value": [{"id": "1"}]}, request=request),
            ]
        )
        session_handler = SessionHandler(client=mock_client)
        result = await session_handler.get_list_items(
            list_items_url="https://example.com", params=dict()
        )
        assert [{"id": "1"}] == result
        assert 3 == mock_client.get.call_count
        mock_sleep.assert_has_awaits([call(1), call(2)])

    @patch("aind_sharepoint_service_server.handler.sleep")
    async def test_get_list_items_retry_exhausted(self, mock_sleep: AsyncMock):
        """Tests an error is raised once all attempts fail."""
        request = Request("GET", "https://example.com")
        mock_client = MagicMock()
        mock_client.get = AsyncMock(
            return_value=Response(429, request=request)
        )
        session_handler = SessionHandler(client=mock_client)
        with pytest.raises(HTTPStatusError):
            await session_handler.get_list_items(
                list_items_url="https://example.com", params=dict()
            )
        assert 3 == mock_client.get.call_count
        assert 2 == mock_sleep.await_count

    @patch("aind_sharepoint_service_server.handler.sleep")
    async def test_get_list_items_no_retry(self, mock_sleep: AsyncMock):
        """Tests client errors are not retried."""
        request = Request("GET", "https://example.com")
        mock_client = MagicMock()
        mock_client.get = AsyncMock(
            return_value=Response(404, request=request)
        )
        session_handler = SessionHandler(client=mock_client)
        with pytest.raises(HTTPStatusError):
            await session_handler.get_list_items(
                list_items_url="https://example.com", params=dict()
            )
        assert 1 == mock_client.get.call_count
        mock_sleep.assert_not_awaited()


if __name__ == "__main__":
    pytest.main([__file__])
