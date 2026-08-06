"""JWKS verification (F-AUTH-03).

The forgery this file exists to prevent is algorithm confusion: a token signed with HS256
using the *public* key as the shared secret. It is only stopped by refusing symmetric
algorithms outright, so that refusal is tested from both directions.
"""

from __future__ import annotations

import base64
import datetime
import hashlib
import hmac
import json
import time
from typing import Any

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec

from api.auth.jwks import ALLOWED_ALGORITHMS, JWKSClient, TokenVerificationError

ISSUER = "http://issuer.test/auth/v1"
AUDIENCE = "authenticated"


def _keypair() -> tuple[ec.EllipticCurvePrivateKey, dict[str, Any]]:
    private_key = ec.generate_private_key(ec.SECP256R1())
    jwk = json.loads(jwt.algorithms.ECAlgorithm.to_jwk(private_key.public_key()))
    jwk.update({"kid": "test-key", "use": "sig", "alg": "ES256"})
    return private_key, jwk


def _token(
    private_key: ec.EllipticCurvePrivateKey,
    *,
    kid: str = "test-key",
    sub: str = "8f14e45f-ceea-467a-9d0e-3f4b2f4b0a11",
    exp_delta: int = 3600,
    issuer: str = ISSUER,
    audience: str = AUDIENCE,
) -> str:
    now = datetime.datetime.now(tz=datetime.UTC)
    return jwt.encode(
        {
            "sub": sub,
            "iss": issuer,
            "aud": audience,
            "iat": now,
            "exp": now + datetime.timedelta(seconds=exp_delta),
        },
        private_key,
        algorithm="ES256",
        headers={"kid": kid},
    )


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def _hs256_by_hand(header: dict[str, Any], payload: dict[str, Any], secret: bytes) -> str:
    signing_input = f"{_b64(json.dumps(header).encode())}.{_b64(json.dumps(payload).encode())}"
    signature = hmac.new(secret, signing_input.encode(), hashlib.sha256).digest()
    return f"{signing_input}.{_b64(signature)}"


def _client(jwks: dict[str, Any], **kwargs: Any) -> tuple[JWKSClient, list[int]]:
    """A JWKSClient wired to an in-memory JWKS endpoint, plus a fetch counter."""
    fetches = [0]

    def handler(request: httpx.Request) -> httpx.Response:
        fetches[0] += 1
        return httpx.Response(200, json=jwks)

    transport = httpx.MockTransport(handler)
    client = JWKSClient(
        jwks_url="http://issuer.test/auth/v1/.well-known/jwks.json",
        issuer=ISSUER,
        audience=AUDIENCE,
        client=httpx.AsyncClient(transport=transport),
        **kwargs,
    )
    return client, fetches


class TestVerification:
    async def test_valid_token_verifies(self) -> None:
        key, jwk = _keypair()
        client, _ = _client({"keys": [jwk]})
        claims = await client.verify(_token(key))
        assert claims["sub"] == "8f14e45f-ceea-467a-9d0e-3f4b2f4b0a11"
        await client.aclose()

    async def test_expired_token_rejected(self) -> None:
        key, jwk = _keypair()
        client, _ = _client({"keys": [jwk]})
        with pytest.raises(TokenVerificationError, match="expired"):
            await client.verify(_token(key, exp_delta=-3600))
        await client.aclose()

    async def test_wrong_issuer_rejected(self) -> None:
        key, jwk = _keypair()
        client, _ = _client({"keys": [jwk]})
        with pytest.raises(TokenVerificationError):
            await client.verify(_token(key, issuer="http://evil.test/auth/v1"))
        await client.aclose()

    async def test_wrong_audience_rejected(self) -> None:
        key, jwk = _keypair()
        client, _ = _client({"keys": [jwk]})
        with pytest.raises(TokenVerificationError):
            await client.verify(_token(key, audience="anon"))
        await client.aclose()

    async def test_token_signed_by_another_key_rejected(self) -> None:
        _, jwk = _keypair()
        attacker_key, _ = _keypair()
        client, _ = _client({"keys": [jwk]})
        with pytest.raises(TokenVerificationError):
            await client.verify(_token(attacker_key))
        await client.aclose()


class TestAlgorithmConfusion:
    def test_symmetric_algorithms_are_not_allowed(self) -> None:
        assert not any(alg.startswith("HS") for alg in ALLOWED_ALGORITHMS)
        assert "none" not in ALLOWED_ALGORITHMS

    async def test_hs256_token_signed_with_the_public_key_is_rejected(self) -> None:
        # The classic forgery: take the published public key, use it as an HMAC secret.
        key, jwk = _keypair()
        public_pem = key.public_key().public_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PublicFormat.SubjectPublicKeyInfo,
        )
        # Assembled by hand: PyJWT refuses to *sign* with a PEM as an HMAC secret, so an
        # attacker would not use PyJWT either. The defence has to hold on the verify side.
        forged = _hs256_by_hand(
            {"kid": "test-key", "alg": "HS256", "typ": "JWT"},
            {
                "sub": "attacker",
                "iss": ISSUER,
                "aud": AUDIENCE,
                "iat": int(time.time()),
                "exp": int(time.time()) + 3600,
            },
            secret=public_pem,
        )
        client, _ = _client({"keys": [jwk]})
        with pytest.raises(TokenVerificationError, match="not permitted"):
            await client.verify(forged)
        await client.aclose()

    async def test_alg_none_is_rejected(self) -> None:
        _, jwk = _keypair()
        unsigned = jwt.encode(
            {"sub": "attacker", "iss": ISSUER, "aud": AUDIENCE, "exp": int(time.time()) + 60},
            key=None,  # type: ignore[arg-type]
            algorithm=None,
            headers={"kid": "test-key"},
        )
        client, _ = _client({"keys": [jwk]})
        with pytest.raises(TokenVerificationError, match="not permitted"):
            await client.verify(unsigned)
        await client.aclose()


class TestKeyRotation:
    async def test_unknown_kid_triggers_one_refetch(self) -> None:
        key, jwk = _keypair()
        client, fetches = _client({"keys": [jwk]}, refetch_cooldown_seconds=0)
        await client.verify(_token(key))
        assert fetches[0] == 1

        with pytest.raises(TokenVerificationError, match="unknown signing key"):
            await client.verify(_token(key, kid="rotated"))
        assert fetches[0] == 2, "an unknown kid must trigger exactly one refetch"
        await client.aclose()

    async def test_cooldown_prevents_a_fetch_storm(self) -> None:
        key, jwk = _keypair()
        client, fetches = _client({"keys": [jwk]}, refetch_cooldown_seconds=300)
        await client.verify(_token(key))
        for _ in range(5):
            with pytest.raises(TokenVerificationError):
                await client.verify(_token(key, kid="garbage"))
        assert fetches[0] == 1, "garbage tokens must not drive repeated JWKS fetches"
        await client.aclose()

    async def test_symmetric_jwks_entries_are_ignored(self) -> None:
        key, jwk = _keypair()
        client, _ = _client({"keys": [{"kty": "oct", "kid": "shared", "k": "c2VjcmV0"}, jwk]})
        await client.verify(_token(key))
        with pytest.raises(TokenVerificationError, match="unknown signing key"):
            await client.verify(_token(key, kid="shared"))
        await client.aclose()


class TestAgainstTheLocalStack:
    """The end-to-end path: a token minted by GoTrue, verified against the live JWKS."""

    async def test_real_token_verifies(self, app_client: httpx.AsyncClient, sign_up: Any) -> None:
        user = sign_up()
        jwks_client: JWKSClient = app_client.fastapi.state.jwks_client  # type: ignore[attr-defined]
        claims = await jwks_client.verify(user.access_token)
        assert claims["sub"] == str(user.user_id)
        assert claims["aud"] == "authenticated"

    async def test_tampered_real_token_rejected(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        user = sign_up()
        header, payload, signature = user.access_token.split(".")
        jwks_client: JWKSClient = app_client.fastapi.state.jwks_client  # type: ignore[attr-defined]
        with pytest.raises(TokenVerificationError):
            await jwks_client.verify(f"{header}.{payload}.{signature[:-2]}xx")
