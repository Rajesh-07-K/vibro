"""API-key roles and pseudonymous farmer IDs."""
from __future__ import annotations

import hashlib
import hmac
import re
from collections.abc import Callable
from dataclasses import dataclass

from fastapi import Depends, HTTPException, Security
from fastapi.security import APIKeyHeader

from .config import get_settings

ROLES = ("viewer", "editor", "admin")  # increasing privilege
FARMER_ID = re.compile(r"^FRM-[0-9A-F]{12}$")
_header = APIKeyHeader(name="X-API-Key", auto_error=False)


@dataclass(frozen=True)
class Caller:
    role: str

    def at_least(self, role: str) -> bool:
        return ROLES.index(self.role) >= ROLES.index(role)


def hash_key(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()


def current_caller(key: str | None = Security(_header)) -> Caller:
    match = None
    if key:
        digest = hash_key(key)
        for role, stored in get_settings().api_key_hashes.items():
            if hmac.compare_digest(digest, stored.lower()) and role in ROLES:
                match = role
    if match is None:
        raise HTTPException(401, "missing or invalid X-API-Key")
    return Caller(match)


def require(role: str) -> Callable[[Caller], Caller]:
    def dep(caller: Caller = Depends(current_caller)) -> Caller:
        if not caller.at_least(role):
            raise HTTPException(403, f"{role} role required")
        return caller
    return dep


def farmer_pseudonym(identifier: str, secret: str) -> str:
    """Keyed hash of an offline identifier (e.g. the consent-form serial number).

    Deterministic, so the same farmer always maps to one ID, but not reversible without the secret.
    The identifier itself must never be stored or logged by the application.
    """
    if len(secret) < 32:
        raise ValueError("VIBRO_PSEUDONYM_SECRET must be at least 32 characters")
    norm = re.sub(r"[\s\-]+", "", identifier).casefold()
    if not norm:
        raise ValueError("identifier is empty")
    return "FRM-" + hmac.new(secret.encode(), norm.encode(), hashlib.sha256).hexdigest()[:12].upper()
