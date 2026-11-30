"""Module to test main app"""

from unittest.mock import MagicMock, patch

import pytest
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient
from httpx import Timeout
from redis.asyncio.retry import Retry
from redis.exceptions import ConnectionError, TimeoutError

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

    def test_app_shares_graph_client(self):
        """Tests the shared Graph client is created with explicit timeouts
        and closed on shutdown."""
        from aind_sharepoint_service_server.main import app

        with TestClient(app):
            graph_client = app.state.graph_client
            assert {} == app.state.las_2020_index
            assert float("-inf") == app.state.las_2020_expires_at
            assert Timeout(15, connect=10) == graph_client.timeout
            assert not graph_client.is_closed
        assert graph_client.is_closed

    @patch("aind_sharepoint_service_server.main.ClientSecretCredential")
    def test_app_shares_credential(self, mock_credential: MagicMock):
        """Tests the shared Azure credential is created from the settings at
        startup and closed on shutdown."""
        from aind_sharepoint_service_server.main import app

        with TestClient(app):
            assert mock_credential.return_value is app.state.credential
            mock_credential.assert_called_once_with(
                tenant_id="tenant-id",
                client_id="client_id",
                client_secret="client_secret",
            )
            mock_credential.return_value.close.assert_not_called()
        mock_credential.return_value.close.assert_called_once()

    def test_operation_ids_are_set(self, client: TestClient):
        """Test that operation_id is set to route name for all APIRoutes."""
        api_routes = [r for r in router.routes if isinstance(r, APIRoute)]
        assert len(api_routes) > 0
        assert all(r.operation_id == r.name for r in api_routes)


if __name__ == "__main__":
    pytest.main([__file__])
