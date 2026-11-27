"""Module to cache a Sharepoint list as an index of subject id -> items"""

import json
import logging
from asyncio import Lock, sleep, to_thread
from collections import defaultdict
from typing import Any, Awaitable, Callable, Dict, List

from fastapi_cache import FastAPICache


def build_index(items: List[Dict[str, Any]]) -> Dict[str, str]:
    """
    Group list items by each word in their Title, which holds subject ids.
    Parameters
    ----------
    items : List[Dict[str, Any]]

    Returns
    -------
    Dict[str, str]
      Maps each word in a Title to a JSON list of the matching items' fields.

    """
    index = defaultdict(list)
    for item in items:
        fields = item.get("fields", dict())
        for word in dict.fromkeys(fields.get("Title", "").split(" ")):
            index[word].append(fields)
    return {word: json.dumps(rows) for word, rows in index.items()}


class ListIndexCache:
    """Caches a list's items under one key per subject id, so a request only
    reads its own subject's items. Only one download runs at a time in a
    process."""

    def __init__(
        self,
        name: str,
        fetch_items: Callable[[], Awaitable[List[Dict[str, Any]]]],
        expire: int = 600,
    ):
        """
        Class constructor
        Parameters
        ----------
        name : str
          Used in the cache keys.
        fetch_items : Callable[[], Awaitable[List[Dict[str, Any]]]]
          Downloads all the list items.
        expire : int
          Seconds until the cached list expires.
        """
        self.name = name
        self.fetch_items = fetch_items
        self.expire = expire
        self._lock = Lock()

    def _key(self, subject_id: str) -> str:
        """Cache key for a subject's items"""
        return f"{FastAPICache.get_prefix()}:{self.name}:{subject_id}"

    @property
    def _loaded_key(self) -> str:
        """Cache key that is set while the cached list is valid"""
        return f"{FastAPICache.get_prefix()}:{self.name}-loaded"

    async def _load(self) -> Dict[str, str]:
        """Download the list and cache it. Subject keys outlive the loaded
        key, so they are never missing while the loaded key is set."""
        index = await to_thread(build_index, await self.fetch_items())
        backend = FastAPICache.get_backend()
        for subject_id, rows in index.items():
            await backend.set(
                self._key(subject_id), rows, expire=self.expire + 60
            )
        await backend.set(self._loaded_key, "1", expire=self.expire)
        return index

    async def get(self, subject_id: str) -> List[Dict[str, Any]]:
        """
        Get a subject's items from the cache, downloading the list if it is
        not cached.
        Parameters
        ----------
        subject_id : str

        Returns
        -------
        List[Dict[str, Any]]
          The fields of each item with the subject id in its Title.

        """
        backend = FastAPICache.get_backend()
        if (cached := await backend.get(self._key(subject_id))) is not None:
            return json.loads(cached)
        if await backend.get(self._loaded_key) is None:
            async with self._lock:
                # Another request may have loaded the list while we waited
                if await backend.get(self._loaded_key) is None:
                    index = await self._load()
                    return json.loads(index.get(subject_id, "[]"))
            if (
                cached := await backend.get(self._key(subject_id))
            ) is not None:
                return json.loads(cached)
        return []

    async def refresh_periodically(self, interval: int) -> None:
        """
        Download the list now and then every interval seconds, so requests
        are served from the cache instead of waiting on a download. Failures
        are logged and retried on the next pass.
        Parameters
        ----------
        interval : int
          Seconds to wait between refreshes.
        """
        while True:
            try:
                async with self._lock:
                    await self._load()
            except Exception as e:
                logging.warning(f"Failed to refresh {self.name}: {e!r}")
            await sleep(interval)
