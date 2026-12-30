"""Client for the n8n public API."""

import random
import time
from collections.abc import Callable, Iterator

import httpx

MAX_TRIES = 5


class ApiError(Exception):
    """The n8n API gave no usable answer."""

    def __init__(self, message: str, status: int | None = None) -> None:
        super().__init__(message)
        self.status = status


class N8nClient:
    def __init__(self, url: str, api_key: str, sleep: Callable[[float], None] = time.sleep) -> None:
        self._sleep = sleep
        self._http = httpx.Client(
            base_url=f"{url.rstrip('/')}/api/v1",
            headers={"X-N8N-API-KEY": api_key},
            timeout=120,
        )

    def __enter__(self) -> "N8nClient":
        return self

    def __exit__(self, *exc: object) -> None:
        self._http.close()

    def executions(self, params: dict[str, str], page_size: int) -> Iterator[dict]:
        """Yield executions page by page, newest first."""
        return self._pages("/executions", {**params, "limit": str(page_size)})

    def workflows(self) -> Iterator[dict]:
        return self._pages("/workflows", {"limit": "100", "excludePinnedData": "true"})

    def _pages(self, path: str, params: dict[str, str]) -> Iterator[dict]:
        cursor: dict[str, str] = {}
        while True:
            page = self._get(path, {**params, **cursor})
            yield from page["data"]
            if not page.get("nextCursor"):
                return
            cursor = {"cursor": page["nextCursor"]}

    def execution(self, execution_id: str, params: dict[str, str]) -> dict:
        return self._get(f"/executions/{execution_id}", params)

    def _get(self, path: str, params: dict[str, str]) -> dict:
        for attempt in range(MAX_TRIES):
            try:
                response = self._http.get(path, params=params)
            except httpx.HTTPError as error:
                raise ApiError(f"GET {path} failed: {error}") from error
            if response.status_code != 429:
                break
            if attempt < MAX_TRIES - 1:
                self._sleep(retry_wait(response, attempt))
        if not response.is_success:
            message = f"GET {path} answered {response.status_code}: {response.text[:300]}"
            raise ApiError(message, response.status_code)
        try:
            return response.json()
        except ValueError as error:
            raise ApiError(f"GET {path} did not answer with JSON. Check the URL.") from error


def retry_wait(response: httpx.Response, attempt: int) -> float:
    header = response.headers.get("Retry-After", "")
    if header.isdigit():
        return int(header)
    return 2**attempt + random.random()
