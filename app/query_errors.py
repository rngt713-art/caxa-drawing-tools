"""Shared exceptions for the CAXA read-only query service."""

from __future__ import annotations


class QueryServiceError(Exception):
    pass


class QueryCancelledError(QueryServiceError):
    pass
