"""The signed, short-lived member card QR (F-MEM-02, NFR-SEC-02).

The card encodes a token, never a raw membership id: a printed id is a permanent bearer
credential that a photograph copies perfectly. This one lives five minutes and is
regenerated every time the member opens the card.

**This verifier is deliberately separate from `api/auth/jwks.py` and must stay that way.**
That one is asymmetric-only, because an `alg: HS256` token signed with the public key is
the standard forgery. This one is symmetric by necessity — there is no public key to
distribute to a door scanner that is already talking to our own API. Keeping them apart,
with different secrets and a mandatory `typ` claim, is what stops a card token from ever
being presented as an access token or the reverse.

Single-use is not enforced here. Minting and verifying are pure; consuming the `jti` is a
database write, and it lives in the route (`card_token_use`).
"""

from __future__ import annotations

import datetime
import uuid
from dataclasses import dataclass

import jwt

ALGORITHM = "HS256"
TOKEN_TYPE = "member_card"
MAX_TTL_SECONDS = 300  # F-MEM-02: TTL <= 5 minutes. Not a default — a ceiling.


class CardTokenError(Exception):
    """The card token is malformed, expired, mis-signed, or not a card token at all."""


@dataclass(frozen=True)
class CardToken:
    user_id: uuid.UUID
    membership_id: str
    jti: uuid.UUID
    expires_at: datetime.datetime


def mint(
    user_id: uuid.UUID,
    membership_id: str,
    secret: str,
    ttl_seconds: int,
    now: datetime.datetime | None = None,
) -> tuple[str, CardToken]:
    """Sign a card token. Raises rather than silently clamping an over-long TTL."""
    if not secret:
        raise CardTokenError("no card signing secret configured")
    if not 0 < ttl_seconds <= MAX_TTL_SECONDS:
        raise CardTokenError(f"card token TTL must be 1..{MAX_TTL_SECONDS}s, got {ttl_seconds}")

    issued = now or datetime.datetime.now(tz=datetime.UTC)
    expires = issued + datetime.timedelta(seconds=ttl_seconds)
    jti = uuid.uuid4()
    encoded = jwt.encode(
        {
            "typ": TOKEN_TYPE,
            "sub": str(user_id),
            "mid": membership_id,
            "jti": str(jti),
            "iat": int(issued.timestamp()),
            "exp": int(expires.timestamp()),
        },
        secret,
        algorithm=ALGORITHM,
    )
    return encoded, CardToken(user_id, membership_id, jti, expires)


def verify(token: str, secret: str) -> CardToken:
    """Verify signature, expiry, and type. Every failure is the same exception."""
    if not secret:
        raise CardTokenError("no card signing secret configured")
    try:
        claims = jwt.decode(
            token,
            secret,
            # The literal list, never the token header's own `alg` — that is the caller
            # choosing how their signature gets checked.
            algorithms=[ALGORITHM],
            options={"require": ["exp", "sub", "jti"]},
        )
    except jwt.PyJWTError as exc:
        raise CardTokenError(str(exc)) from exc

    if claims.get("typ") != TOKEN_TYPE:
        # A Supabase access token verifies against nothing here (different secret,
        # different algorithm family), but say the quiet part anyway: type confusion
        # between two token systems is a class of bug worth closing explicitly.
        raise CardTokenError("not a member card token")

    try:
        return CardToken(
            user_id=uuid.UUID(str(claims["sub"])),
            membership_id=str(claims["mid"]),
            jti=uuid.UUID(str(claims["jti"])),
            expires_at=datetime.datetime.fromtimestamp(int(claims["exp"]), tz=datetime.UTC),
        )
    except (KeyError, ValueError) as exc:
        raise CardTokenError(f"malformed card token claims: {exc}") from exc
