"""Tests for list_cache module"""

import json
from asyncio import CancelledError, Event, gather
from typing import Any, Dict, List
from unittest.mock import AsyncMock, patch

import pytest
from fastapi_cache.backends.inmemory import InMemoryBackend

from aind_sharepoint_service_server.list_cache import (
    ListIndexCache,
    build_index,
)


def test_build_index(mock_get_las_2020_list_items: List[Dict[str, Any]]):
    """Tests each subject id in a Title maps to the item's fields once."""
    duplicate = {"fields": {"Title": "797823 797823", "id": "dup"}}
    index = build_index(mock_get_las_2020_list_items + [duplicate])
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
    ] == json.loads(index["797823"])


@pytest.mark.asyncio
class TestListIndexCache:
    """Tests methods in ListIndexCache class"""

    async def test_get_downloads_once(
        self,
        in_memory_cache: InMemoryBackend,
        mock_get_las_2020_list_items: List[Dict[str, Any]],
    ):
        """Tests the list is downloaded on the first request and later
        requests, including for unknown subjects, are served from the
        cache."""
        fetch_items = AsyncMock(return_value=mock_get_las_2020_list_items)
        cache = ListIndexCache(name="las", fetch_items=fetch_items)
        expected = [mock_get_las_2020_list_items[0]["fields"]]
        assert expected == await cache.get("797823")
        assert expected == await cache.get("797823")
        assert [] == await cache.get("000000")
        fetch_items.assert_awaited_once()
        assert "1" == await in_memory_cache.get("test:las-loaded")
        assert json.dumps(expected) == await in_memory_cache.get(
            "test:las:797823"
        )

    async def test_get_unknown_subject_downloads(
        self,
        in_memory_cache: InMemoryBackend,
        mock_get_las_2020_list_items: List[Dict[str, Any]],
    ):
        """Tests an unknown subject returns an empty list when the list is
        not cached yet."""
        fetch_items = AsyncMock(return_value=mock_get_las_2020_list_items)
        cache = ListIndexCache(name="las", fetch_items=fetch_items)
        assert [] == await cache.get("000000")
        fetch_items.assert_awaited_once()

    async def test_get_expired(
        self,
        in_memory_cache: InMemoryBackend,
        mock_get_las_2020_list_items: List[Dict[str, Any]],
    ):
        """Tests the list is downloaded again once the loaded key expires."""
        fetch_items = AsyncMock(return_value=mock_get_las_2020_list_items)
        cache = ListIndexCache(name="las", fetch_items=fetch_items)
        await cache.get("000000")
        await in_memory_cache.clear(key="test:las-loaded")
        await cache.get("000000")
        assert 2 == fetch_items.await_count

    async def test_concurrent_misses_share_download(
        self,
        in_memory_cache: InMemoryBackend,
        mock_get_las_2020_list_items: List[Dict[str, Any]],
    ):
        """Tests concurrent requests on a cold cache trigger one download."""
        release = Event()

        async def fetch_items():
            """Block until all requests are waiting on the download"""
            await release.wait()
            return mock_get_las_2020_list_items

        fetch_mock = AsyncMock(side_effect=fetch_items)
        cache = ListIndexCache(name="las", fetch_items=fetch_mock)

        async def release_soon():
            """Let the requests queue up before finishing the download"""
            release.set()

        results = await gather(
            cache.get("797823"),
            cache.get("794240"),
            cache.get("000000"),
            release_soon(),
        )
        fetch_mock.assert_awaited_once()
        assert [1, 1, 0] == [len(r) for r in results[:3]]

    @patch("aind_sharepoint_service_server.list_cache.sleep")
    async def test_refresh_periodically(
        self,
        mock_sleep: AsyncMock,
        in_memory_cache: InMemoryBackend,
        mock_get_las_2020_list_items: List[Dict[str, Any]],
        caplog: pytest.LogCaptureFixture,
    ):
        """Tests the list is downloaded each pass and failures are logged
        without stopping the loop"""
        fetch_items = AsyncMock(
            side_effect=[
                mock_get_las_2020_list_items,
                RuntimeError("Graph down"),
            ]
        )
        cache = ListIndexCache(name="las", fetch_items=fetch_items)
        # Stop the loop after the second pass
        mock_sleep.side_effect = [None, CancelledError()]
        with pytest.raises(CancelledError):
            await cache.refresh_periodically(interval=300)
        assert 2 == fetch_items.await_count
        assert mock_sleep.await_args_list == [((300,),), ((300,),)]
        assert "Failed to refresh las" in caplog.text
        assert "1" == await in_memory_cache.get("test:las-loaded")


if __name__ == "__main__":
    pytest.main([__file__])
