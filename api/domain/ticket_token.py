"""The signed, event-scoped ticket QR (F-TKT-01, NFR-SEC-02).

A ticket QR is not a member card, and the two differ in every way that matters to the
design:

  * A card token lives five minutes and is regenerated on every view. A ticket token is
    minted once, at finance confirmation, and stored in `ticket.qr_token` — because
    issuance is asynchronous and email is the delivery channel. Nobody is on the site when
    it happens, so there is nothing to regenerate against.
  * A card identifies a *person*. A ticket identifies a *seat at one event*, which is why
    `evt` is a mandatory claim rather than something the scanner infers: "scanning it at a
    different event fails" is a property of the token, not of the query the scanner writes.

**Three token systems, three secrets, and no verifier reads another's.** `api/auth/jwks.py`
is asymmetric-only, because an `alg: HS256` token signed with the *public* key is the
standard forgery. `card_token.py` and this module are symmetric by necessity — there is no
public key to hand a door scanner already talking to our own API. Keeping them apart, each
with its own secret and a mandatory `typ`, is what stops any one of the three from ever
being presented as another.

Single-use is **not** enforced here, exactly as in `card_token.py`. Minting and verifying
are pure; consuming a ticket is an `attendance` row, and that is check-in's job (chunk 7).
Offline double-admits are detected there, never prevented.
"""

from __future__ import annotations

import datetime
import uuid
from dataclasses import dataclass

import jwt

ALGORITHM = "HS256"
TOKEN_TYPE = "ticket"

# A ticket stays valid past the last dance. The ceiling is the event's own end, not a TTL:
# a door that stops accepting tickets while the event is running is a worse failure than a
# token that outlives it by a day.
GRACE_HOURS = 24


class TicketTokenError(Exception):
    """The ticket token is malformed, expired, mis-signed, or not a ticket token at all."""


class WrongEvent(TicketTokenError):
    """A valid ticket, presented at an event it was not issued for (F-TKT-01)."""


@dataclass(frozen=True)
class TicketToken:
    ticket_id: uuid.UUID
    event_id: uuid.UUID
    jti: uuid.UUID
    expires_at: datetime.datetime


def mint(
    ticket_id: uuid.UUID,
    event_id: uuid.UUID,
    event_ends_at: datetime.datetime,
    secret: str,
    now: datetime.datetime | None = None,
) -> tuple[str, TicketToken]:
    """Sign one ticket's QR. Called once per ticket, inside the confirmation transaction."""
    if not secret:
        raise TicketTokenError("no ticket signing secret configured")
    if event_ends_at.tzinfo is None:
        # A naive datetime here would silently mint an expiry in whatever the server's
        # local offset happens to be, which is a door that opens or closes hours early.
        raise TicketTokenError("event_ends_at must be timezone-aware")

    issued = now or datetime.datetime.now(tz=datetime.UTC)
    expires = event_ends_at + datetime.timedelta(hours=GRACE_HOURS)
    jti = uuid.uuid4()
    encoded = jwt.encode(
        {
            "typ": TOKEN_TYPE,
            "sub": str(ticket_id),
            # The whole point. A scanner compares this against the event it is working,
            # so a ticket cannot be walked across the hall to a different door.
            "evt": str(event_id),
            # `ticket.qr_token` is UNIQUE. Two tickets to the same event, ending at the
            # same instant, would otherwise sign byte-identical tokens and collide.
            "jti": str(jti),
            "iat": int(issued.timestamp()),
            "exp": int(expires.timestamp()),
        },
        secret,
        algorithm=ALGORITHM,
    )
    return encoded, TicketToken(ticket_id, event_id, jti, expires)


def verify(token: str, secret: str, *, event_id: uuid.UUID | None = None) -> TicketToken:
    """Verify signature, expiry, type, and — when given one — the event.

    `event_id` is optional because the portal renders a ticket without knowing which door
    it will be shown at. **Every scanner call must pass it.** Leaving it off there turns
    an event-scoped credential back into a bearer one.
    """
    if not secret:
        raise TicketTokenError("no ticket signing secret configured")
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
        raise TicketTokenError(str(exc)) from exc

    if claims.get("typ") != TOKEN_TYPE:
        raise TicketTokenError("not a ticket token")

    try:
        parsed = TicketToken(
            ticket_id=uuid.UUID(str(claims["sub"])),
            event_id=uuid.UUID(str(claims["evt"])),
            jti=uuid.UUID(str(claims["jti"])),
            expires_at=datetime.datetime.fromtimestamp(int(claims["exp"]), tz=datetime.UTC),
        )
    except (KeyError, ValueError) as exc:
        raise TicketTokenError(f"malformed ticket token claims: {exc}") from exc

    # A distinct exception, because the two answers send the scanner operator to different
    # places: a bad signature is a forgery, a wrong event is someone at the wrong door.
    if event_id is not None and parsed.event_id != event_id:
        raise WrongEvent(f"ticket was issued for event {parsed.event_id}, not {event_id}")

    return parsed
