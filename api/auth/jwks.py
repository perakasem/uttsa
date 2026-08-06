"""Supabase JWT verification against the project JWKS (F-AUTH-03, PRD §16).

Asymmetric only. A symmetric algorithm is rejected before a key is ever looked up: a token
with `alg: HS256` signed using the *public* key is the classic algorithm-confusion forgery,
and the only reliable defence is to never let a symmetric algorithm reach the verifier.
"""

from __future__ import annotations

import time
from typing import Any

import httpx
import jwt
from jwt import PyJWK

# Asymmetric families only. HS256 and friends are absent by design, not by oversight.
ALLOWED_ALGORITHMS = frozenset({"ES256", "ES384", "ES512", "RS256", "RS384", "RS512"})


class TokenVerificationError(Exception):
    """The token is absent, malformed, expired, mis-signed, or for someone else."""


class JWKSClient:
    """Fetches and caches the project's public keys, keyed by `kid`.

    An unknown `kid` triggers at most one refetch per cooldown window — key rotation must
    heal itself without letting a stream of garbage tokens drive a fetch storm.
    """

    def __init__(
        self,
        jwks_url: str,
        issuer: str,
        audience: str,
        cache_seconds: int = 600,
        refetch_cooldown_seconds: int = 30,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self._jwks_url = jwks_url
        self._issuer = issuer
        self._audience = audience
        self._cache_seconds = cache_seconds
        self._cooldown = refetch_cooldown_seconds
        self._client = client or httpx.AsyncClient(timeout=5.0)
        self._owns_client = client is None
        self._keys: dict[str, PyJWK] = {}
        self._fetched_at: float | None = None

    async def aclose(self) -> None:
        if self._owns_client:
            await self._client.aclose()

    @property
    def _is_stale(self) -> bool:
        return (
            self._fetched_at is None or (time.monotonic() - self._fetched_at) > self._cache_seconds
        )

    async def _fetch(self) -> None:
        try:
            response = await self._client.get(self._jwks_url)
            response.raise_for_status()
            payload = response.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise TokenVerificationError(f"could not fetch JWKS: {exc}") from exc

        keys: dict[str, PyJWK] = {}
        for entry in payload.get("keys", []):
            if entry.get("kty") == "oct":
                continue  # a symmetric key in a JWKS is never usable here
            try:
                key = PyJWK.from_dict(entry)
            except Exception:  # noqa: BLE001 - one unusable key must not poison the set
                continue
            if entry.get("kid"):
                keys[str(entry["kid"])] = key

        # An empty or unusable key set is treated as a failed fetch, not as "the project
        # has no keys". Overwriting a good cache with nothing would 401 every request until
        # the cooldown expired — a transient blip becoming a total outage.
        if not keys:
            raise TokenVerificationError("JWKS returned no usable keys")

        self._keys = keys
        self._fetched_at = time.monotonic()

    async def _key_for(self, kid: str) -> PyJWK:
        if self._is_stale:
            await self._fetch()
        if kid in self._keys:
            return self._keys[kid]

        # Unknown kid: rotation may have just happened. One refetch per cooldown window.
        assert self._fetched_at is not None
        if (time.monotonic() - self._fetched_at) >= self._cooldown:
            await self._fetch()
        if kid not in self._keys:
            raise TokenVerificationError(f"unknown signing key {kid!r}")
        return self._keys[kid]

    async def verify(self, token: str) -> dict[str, Any]:
        try:
            header = jwt.get_unverified_header(token)
        except jwt.PyJWTError as exc:
            raise TokenVerificationError(f"malformed token: {exc}") from exc

        alg = header.get("alg")
        if alg not in ALLOWED_ALGORITHMS:
            raise TokenVerificationError(f"algorithm {alg!r} is not permitted")
        kid = header.get("kid")
        if not kid:
            raise TokenVerificationError("token carries no kid")

        key = await self._key_for(str(kid))
        try:
            claims: dict[str, Any] = jwt.decode(
                token,
                key.key,
                # Never the header's own alg: the allowed set is the policy.
                algorithms=sorted(ALLOWED_ALGORITHMS),
                audience=self._audience,
                issuer=self._issuer,
                leeway=10,
                options={"require": ["exp", "iat", "sub", "aud", "iss"]},
            )
        except jwt.PyJWTError as exc:
            raise TokenVerificationError(str(exc)) from exc

        if not claims.get("sub"):
            raise TokenVerificationError("token carries no subject")
        return claims
