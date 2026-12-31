from __future__ import annotations

import random
import time
from collections.abc import Callable
from typing import TypeVar

T = TypeVar("T")
TRANSIENT = ("429", "too many", "timed out", "timeout", "deadline", "internal error", "unavailable", "500", "502",
             "503", "connection", "try again")


def is_transient(e: Exception) -> bool:
    import ee
    import requests

    if isinstance(e, requests.HTTPError):
        return e.response is not None and (e.response.status_code == 429 or e.response.status_code >= 500)
    if isinstance(e, ee.EEException):
        return any(t in str(e).lower() for t in TRANSIENT)
    return isinstance(e, OSError)  # network errors, including requests' and socket timeouts


def with_retry(fn: Callable[[], T], attempts: int = 4, base: float = 2.0) -> T:
    for i in range(attempts):
        try:
            return fn()
        except Exception as e:
            if i == attempts - 1 or not is_transient(e):
                raise
            time.sleep(base * 2**i + random.random())
    raise AssertionError("unreachable")
