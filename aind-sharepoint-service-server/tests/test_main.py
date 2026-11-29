"""Module to test main app"""

from unittest.mock import AsyncMock, patch

import pytest
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient
from redis.asyncio.retry import Retry
from redis.exceptions import ConnectionError, TimeoutError

from aind_sharepoint_service_server.configs import settings
from aind_sharepoint_service_server.route import router


class TestMain:
    """Tests app endpoints"""

    def test_app_with_in_memory_cache(self, client: TestClient):
        """Tests client is instantiated correctly when redis_url None."""
        response = client.get("/healthcheck")
        assert 200 == response.status_code

    def test_app_with_redis(self, client_with_redis: TestClient):
        """Tests client is instantiated correctly when redis_url set."""
        from aind_sharepoint_service_server import main

        response = client_with_redis.get("/healthcheck")
        assert 200 == response.status_code
        kwargs = main.from_url.call_args.kwargs
        assert kwargs["socket_timeout"] == 5
        assert kwargs["socket_connect_timeout"] == 5
        assert kwargs["health_check_interval"] == 30
        assert isinstance(kwargs["retry"], Retry)
        assert kwargs["retry_on_error"] == [ConnectionError, TimeoutError]

    def test_operation_ids_are_set(self, client: TestClient):
        """Test that operation_id is set to route name for all APIRoutes."""
        api_routes = [r for r in router.routes if isinstance(r, APIRoute)]
        assert len(api_routes) > 0
        assert all(r.operation_id == r.name for r in api_routes)

    @patch(
        "aind_sharepoint_service_server.list_cache.ListIndexCache"
        ".refresh_periodically",
        new_callable=AsyncMock,
    )
    def test_app_starts_cache_refresh(self, mock_refresh: AsyncMock):
        """Tests the LAS 2020 list is refreshed in the background when
        cache_refresh_interval is set."""
        from aind_sharepoint_service_server.main import app

        with patch.object(settings, "cache_refresh_interval", 300):
            with TestClient(app) as c:
                response = c.get("/healthcheck")
        assert 200 == response.status_code
        mock_refresh.assert_awaited_once_with(interval=300)


if __name__ == "__main__":
    pytest.main([__file__])
