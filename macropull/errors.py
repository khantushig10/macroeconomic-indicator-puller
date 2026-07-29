"""Exception types raised by macropull."""

from __future__ import annotations


class MacroPullError(Exception):
    """Base class for every error this package raises on purpose."""


class HttpError(MacroPullError):
    """A request failed after exhausting retries, or returned a bad status."""

    def __init__(self, message: str, status: "int | None" = None, url: str = "") -> None:
        super().__init__(message)
        self.status = status
        self.url = url


class SourceError(MacroPullError):
    """A data source could not satisfy the request."""

    def __init__(self, source: str, message: str) -> None:
        super().__init__("[{0}] {1}".format(source, message))
        self.source = source


class DatasetNotFound(SourceError):
    """The requested table/indicator does not exist at the source."""


class ResponseShapeError(SourceError):
    """The response parsed as JSON but did not contain recognisable records."""
