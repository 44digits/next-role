import http.client
from typing import Protocol
from urllib.error import HTTPError, URLError

from .config import SiteConfig
from .models import PostingPage


class SiteScrapeError(Exception):
    """A site-specific request or parsing failure that can be isolated."""

    def __init__(
        self, message: str, *, phase: str = "fetch", retryable: bool | None = None
    ) -> None:
        super().__init__(message)
        self.phase = phase
        # True or False says whether a later run could succeed; None leaves it
        # to is_retryable, which inspects the error's cause.
        self.retryable = retryable


class UnknownAdapterError(SiteScrapeError):
    def __init__(self, message: str) -> None:
        super().__init__(message, phase="adapter_resolution")


class PaginationError(SiteScrapeError):
    def __init__(self, message: str) -> None:
        super().__init__(message, phase="pagination")


def is_retryable(error: SiteScrapeError) -> bool:
    """Whether a later run could succeed: rate limits, server and network errors.

    An adapter can decide by passing retryable=. Otherwise the cause chain is
    checked for HTTP 408, 429 or 5xx responses, connection failures, timeouts
    and truncated responses. Parse and configuration errors are not retryable.
    """
    if error.retryable is not None:
        return error.retryable
    seen: set[int] = set()
    cause: BaseException | None = error.__cause__ or error.__context__
    while cause is not None and id(cause) not in seen:
        seen.add(id(cause))
        if isinstance(cause, HTTPError):
            return cause.code in {408, 429} or cause.code >= 500
        if isinstance(cause, (URLError, http.client.HTTPException, OSError)):
            return True
        cause = cause.__cause__ or cause.__context__
    return False


class SiteAdapter(Protocol):
    def fetch_page(self, site: SiteConfig, cursor: str | None) -> PostingPage:
        """Return one page and its next cursor, if any."""


class AdapterRegistry:
    def __init__(self) -> None:
        self._adapters: dict[str, SiteAdapter] = {}

    def register(self, name: str, adapter: SiteAdapter) -> None:
        if not name.strip():
            raise ValueError("Adapter name must not be empty.")
        if name in self._adapters:
            raise ValueError(f"Adapter {name!r} is already registered.")
        self._adapters[name] = adapter

    def resolve(self, name: str) -> SiteAdapter:
        try:
            return self._adapters[name]
        except KeyError as error:
            raise UnknownAdapterError(
                f"No adapter is registered for {name!r}."
            ) from error
