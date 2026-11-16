"""Authoritative workflow failure classification and retry policy."""

import asyncio
from collections.abc import Mapping
from typing import Any

from psycopg2 import IntegrityError, InterfaceError, OperationalError
from psycopg2.pool import PoolError


RETRYABLE_FAILURE_CATEGORIES = frozenset(
    {
        "DATABASE_CONNECTION",
        "TIMEOUT",
        "TRANSIENT_INFRASTRUCTURE",
    }
)


class BusinessRuleFailure(Exception):
    """A deterministic business decision that must not trigger a retry."""


class ClassifiedWorkflowFailure(RuntimeError):
    def __init__(self, message: str, category: str):
        super().__init__(message)
        self.failure_category = category
        self.retryable = category in RETRYABLE_FAILURE_CATEGORIES


def classify_failure(error: BaseException) -> tuple[str, bool]:
    chain: list[BaseException] = []
    seen: set[int] = set()
    current: BaseException | None = error
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        chain.append(current)
        current = current.__cause__ or current.__context__

    for cause in chain:
        if isinstance(cause, PermissionError):
            return "PERMISSION_DENIED", False
        if isinstance(cause, FileNotFoundError):
            return "MISSING_FILE", False
        if isinstance(cause, IntegrityError):
            return "INTEGRITY_ERROR", False
    for cause in chain:
        if isinstance(cause, (InterfaceError, OperationalError, PoolError)):
            return "DATABASE_CONNECTION", True
    for cause in chain:
        if isinstance(cause, (asyncio.TimeoutError, TimeoutError)):
            return "TIMEOUT", True
    for cause in chain:
        if isinstance(cause, BusinessRuleFailure):
            return "BUSINESS_RULE", False
        category = getattr(cause, "failure_category", None)
        if isinstance(category, str):
            return category, category in RETRYABLE_FAILURE_CATEGORIES
    for cause in chain:
        if isinstance(cause, (ConnectionError, OSError)):
            return "TRANSIENT_INFRASTRUCTURE", True
    for cause in chain:
        if isinstance(cause, (ValueError, TypeError)):
            return "INVALID_INPUT", False
    return "PERMANENT_PROCESSING", False


def is_retryable_failure(error: Any) -> bool:
    if isinstance(error, BaseException):
        return classify_failure(error)[1]
    if not isinstance(error, Mapping):
        return False
    return error.get("failure_category") in RETRYABLE_FAILURE_CATEGORIES
