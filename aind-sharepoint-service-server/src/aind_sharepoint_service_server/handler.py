"""Module to handle requesting info from Sharepoint"""

from asyncio import sleep
from typing import Any, Dict, List, Optional

from httpx import AsyncClient, Response

RETRY_STATUS_CODES = {429, 500, 502, 503, 504}
MAX_ATTEMPTS = 3


class SessionHandler:
    """Handle pulling data from Sharepoint lists"""

    def __init__(
        self, client: AsyncClient, headers: Optional[Dict[str, str]] = None
    ):
        """
        Class constructor.
        Parameters
        ----------
        client : AsyncClient
        headers : Optional[Dict[str, str]]
          Sent with each request, e.g., the auth header when the client is
          shared between requests.
        """
        self.client = client
        self.headers = headers

    async def _get(
        self, url: str, params: Optional[Dict[str, str]] = None
    ) -> Response:
        """
        Send a GET request. Rate limit and server errors are retried with
        exponential backoff.
        Parameters
        ----------
        url : str
        params : Optional[Dict[str, str]]

        Returns
        -------
        Response

        """
        for attempt in range(MAX_ATTEMPTS):
            response = await self.client.get(
                url, params=params, headers=self.headers
            )
            if (
                response.status_code not in RETRY_STATUS_CODES
                or attempt == MAX_ATTEMPTS - 1
            ):
                break
            await sleep(2**attempt)
        response.raise_for_status()
        return response

    async def get_list_items(
        self, list_items_url: str, params: Dict[str, str]
    ) -> List[Dict[str, Any]]:
        """
        Paginate through a list to return all items filtered by params.
        Parameters
        ----------
        list_items_url : str
        params : Dict[str, str]

        Returns
        -------
        List[Dict[str, Any]]

        """
        all_items = []
        body = (await self._get(list_items_url, params=params)).json()
        all_items.extend(body.get("value", []))
        next_link = body.get("@odata.nextLink")
        while next_link:
            body = (await self._get(next_link)).json()
            all_items.extend(body.get("value", []))
            next_link = body.get("@odata.nextLink")
        return all_items
