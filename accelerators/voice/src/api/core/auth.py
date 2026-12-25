"""Who is asking: people through Container Apps sign-in, and the voice agent through its Foundry project's identity.

People sign in at the ingress, which then adds their claims to every request. The platform removes any copy of that
header a client sends, but only while sign-in is configured. The infrastructure therefore sets AUTH_MODE and the sign-in
settings together, and the app refuses to start in Container Apps without them.

The voice agent calls /mcp with a Microsoft Entra token for this app. It is accepted only when it was issued by our
tenant, for this app, to an identity on the list. A valid token from anyone else in the tenant is turned away.
"""

from __future__ import annotations

import base64
import binascii
import json
from collections.abc import Mapping
from typing import Any

import jwt

from .desk import ASSOCIATE, SUPERVISOR, User

PRINCIPAL = "x-ms-client-principal"
LOCAL_USER = User("local", "Local user", frozenset({ASSOCIATE, SUPERVISOR}))
_KEYS = "https://login.microsoftonline.com/{tenant}/discovery/v2.0/keys"
_OBJECT_ID = ("oid", "http://schemas.microsoft.com/identity/claims/objectidentifier")
_ROLE = ("roles", "http://schemas.microsoft.com/ws/2008/06/identity/claims/role")


def signed_in(headers: Mapping[str, str]) -> User | None:
    """The person behind a request that came through Container Apps sign-in."""
    try:
        principal = json.loads(base64.b64decode(headers.get(PRINCIPAL, ""), validate=True))
        claims = [(claim["typ"], claim["val"]) for claim in principal["claims"]]
    except (binascii.Error, ValueError, KeyError, TypeError):
        return None
    person = next((value for kind, value in claims if kind in _OBJECT_ID), None)
    if not person:
        return None
    name = next((value for kind, value in claims if kind == "name"), "Unknown")
    role_kinds = {*_ROLE, principal.get("role_typ")}
    return User(person, name, frozenset(value for kind, value in claims if kind in role_kinds))


class NotAllowed(Exception):
    """`status` is 401 when the token is no good, and 403 when it is valid but belongs to someone else."""

    def __init__(self, status: int, why: str):
        super().__init__(why)
        self.status, self.why = status, why


class AgentGate:
    def __init__(self, tenant_id: str, audiences: tuple[str, ...], callers: frozenset[str], keys: Any = None):
        self._audiences, self._callers = audiences, callers
        self._issuers = (f"https://login.microsoftonline.com/{tenant_id}/v2.0", f"https://sts.windows.net/{tenant_id}/")
        self._tenant = tenant_id
        self._keys = keys or jwt.PyJWKClient(_KEYS.format(tenant=tenant_id), cache_keys=True, timeout=5)

    def check(self, authorization: str | None) -> str:
        """The caller's object id, or `NotAllowed`. Fetching signing keys blocks, so call this from a worker thread."""
        scheme, _, token = (authorization or "").partition(" ")
        if scheme.lower() != "bearer" or not token:
            raise NotAllowed(401, "A bearer token is required.")
        try:
            claims = jwt.decode(token, self._keys.get_signing_key_from_jwt(token).key, algorithms=["RS256"],
                                audience=list(self._audiences), issuer=self._issuers, leeway=60,
                                options={"require": ["exp", "iat", "iss", "aud", "oid", "tid"]})
        except jwt.PyJWKClientConnectionError as error:
            raise NotAllowed(503, "The signing keys can't be reached right now.") from error
        except jwt.PyJWTError as error:
            raise NotAllowed(401, f"The token isn't valid here: {type(error).__name__}.") from error
        if claims["tid"] != self._tenant or claims["oid"] not in self._callers:
            raise NotAllowed(403, "This identity may not call the tools.")
        return claims["oid"]
