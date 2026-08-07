"""Ticket QR signing and verification (F-TKT-01, NFR-SEC-02).

The event-scoping half is the point of the file: chunk 6's gate is "scanning a ticket at a
different event fails", and that has to be a property of the token rather than of whatever
query the scanner happens to write.

Single-use is not here. Consuming a ticket is an `attendance` row and belongs to check-in
(chunk 7), the same split as the member card's jti.
"""

from __future__ import annotations

import datetime
import uuid

import jwt
import pytest

from api.auth.jwks import ALLOWED_ALGORITHMS
from api.domain.card_token import mint as mint_card
from api.domain.ticket_token import (
    GRACE_HOURS,
    TicketTokenError,
    WrongEvent,
    mint,
    verify,
)

SECRET = "test-ticket-secret-not-a-real-one-and-comfortably-over-32-bytes"
CARD_SECRET = "test-card-secret-not-a-real-one-and-comfortably-over-32-bytes"


def _ends_at(hours_from_now: float = 3) -> datetime.datetime:
    return datetime.datetime.now(tz=datetime.UTC) + datetime.timedelta(hours=hours_from_now)


class TestMint:
    def test_round_trips(self) -> None:
        ticket_id, event_id = uuid.uuid4(), uuid.uuid4()
        token, minted = mint(ticket_id, event_id, _ends_at(), SECRET)
        verified = verify(token, SECRET, event_id=event_id)
        assert verified.ticket_id == ticket_id
        assert verified.event_id == event_id
        assert verified.jti == minted.jti

    def test_expiry_is_the_events_end_plus_a_grace_window(self) -> None:
        # Not a TTL. A door that stops accepting tickets mid-event is a worse failure than
        # a token that outlives the party.
        ends = _ends_at(6)
        _, minted = mint(uuid.uuid4(), uuid.uuid4(), ends, SECRET)
        assert minted.expires_at == ends + datetime.timedelta(hours=GRACE_HOURS)

    def test_every_mint_gets_a_fresh_jti(self) -> None:
        # `ticket.qr_token` is UNIQUE. Two seats at one event, minted in the same
        # transaction against the same `ends_at`, would otherwise sign identical strings.
        event_id, ends = uuid.uuid4(), _ends_at()
        first_token, first = mint(uuid.uuid4(), event_id, ends, SECRET)
        second_token, second = mint(uuid.uuid4(), event_id, ends, SECRET)
        assert first.jti != second.jti
        assert first_token != second_token

    def test_refuses_to_sign_with_an_empty_secret(self) -> None:
        with pytest.raises(TicketTokenError, match="secret"):
            mint(uuid.uuid4(), uuid.uuid4(), _ends_at(), "")

    def test_refuses_a_naive_event_end(self) -> None:
        # A naive datetime would mint an expiry in whatever offset the server runs in,
        # which is a door that opens or closes hours early.
        naive = datetime.datetime.now() + datetime.timedelta(hours=3)  # noqa: DTZ005
        with pytest.raises(TicketTokenError, match="timezone-aware"):
            mint(uuid.uuid4(), uuid.uuid4(), naive, SECRET)


class TestEventScoping:
    def test_the_same_ticket_at_another_event_is_refused(self) -> None:
        """The gate line. A ticket cannot be walked across the hall to a different door."""
        token, _ = mint(uuid.uuid4(), uuid.uuid4(), _ends_at(), SECRET)
        with pytest.raises(WrongEvent):
            verify(token, SECRET, event_id=uuid.uuid4())

    def test_the_wrong_event_is_a_distinct_answer_from_a_forgery(self) -> None:
        # Both are refusals, but they send the operator to different places: one is a fake
        # ticket, the other is a real ticket-holder standing at the wrong door.
        assert issubclass(WrongEvent, TicketTokenError)
        event_id = uuid.uuid4()
        token, _ = mint(uuid.uuid4(), event_id, _ends_at(), SECRET)
        with pytest.raises(WrongEvent, match=str(event_id)):
            verify(token, SECRET, event_id=uuid.uuid4())

    def test_omitting_the_event_verifies_the_signature_only(self) -> None:
        # The portal renders a ticket without knowing which door it will be shown at.
        # Every scanner call must still pass event_id — see the docstring on verify().
        event_id = uuid.uuid4()
        token, _ = mint(uuid.uuid4(), event_id, _ends_at(), SECRET)
        assert verify(token, SECRET).event_id == event_id


class TestVerify:
    def test_a_token_for_a_finished_event_is_rejected(self) -> None:
        long_over = datetime.datetime.now(tz=datetime.UTC) - datetime.timedelta(days=3)
        token, _ = mint(uuid.uuid4(), uuid.uuid4(), long_over, SECRET)
        with pytest.raises(TicketTokenError):
            verify(token, SECRET)

    def test_token_signed_with_another_secret_rejected(self) -> None:
        token, _ = mint(
            uuid.uuid4(),
            uuid.uuid4(),
            _ends_at(),
            "someone-elses-secret-also-over-32-bytes-long",
        )
        with pytest.raises(TicketTokenError):
            verify(token, SECRET)

    def test_tampered_payload_rejected(self) -> None:
        token, _ = mint(uuid.uuid4(), uuid.uuid4(), _ends_at(), SECRET)
        header, payload, signature = token.split(".")
        forged = f"{header}.{payload[:-2]}AA.{signature}"
        with pytest.raises(TicketTokenError):
            verify(forged, SECRET)

    def test_unsigned_alg_none_token_rejected(self) -> None:
        forged = jwt.encode(
            {
                "typ": "ticket",
                "sub": str(uuid.uuid4()),
                "evt": str(uuid.uuid4()),
                "jti": str(uuid.uuid4()),
                "exp": int(_ends_at().timestamp()),
            },
            key="",
            algorithm="none",
        )
        with pytest.raises(TicketTokenError):
            verify(forged, SECRET)

    def test_a_token_with_no_event_claim_is_malformed(self) -> None:
        # `evt` is not optional. A ticket token without one is a bearer credential.
        no_event = jwt.encode(
            {
                "typ": "ticket",
                "sub": str(uuid.uuid4()),
                "jti": str(uuid.uuid4()),
                "exp": int(_ends_at().timestamp()),
            },
            SECRET,
            algorithm="HS256",
        )
        with pytest.raises(TicketTokenError, match="malformed"):
            verify(no_event, SECRET)


class TestTheThreeTokenSystemsStayApart:
    def test_a_member_card_is_not_a_ticket(self) -> None:
        """Type confusion between token systems, closed explicitly.

        A card is something any member mints on demand. If the door accepted one, every
        member would hold a ticket to every event.
        """
        card, _ = mint_card(uuid.uuid4(), "UT-2026-00042", CARD_SECRET, 300)
        with pytest.raises(TicketTokenError):
            verify(card, CARD_SECRET)

    def test_a_ticket_is_not_a_member_card(self) -> None:
        from api.domain.card_token import CardTokenError
        from api.domain.card_token import verify as verify_card

        token, _ = mint(uuid.uuid4(), uuid.uuid4(), _ends_at(), SECRET)
        with pytest.raises(CardTokenError):
            verify_card(token, SECRET)

    def test_the_ticket_algorithm_is_not_accepted_by_the_auth_verifier(self) -> None:
        # The auth path refuses every symmetric algorithm, because an alg:HS256 token
        # signed with the *public* key is the standard forgery.
        from api.domain.ticket_token import ALGORITHM

        assert ALGORITHM not in ALLOWED_ALGORITHMS
        assert not any(alg.startswith("HS") for alg in ALLOWED_ALGORITHMS)

    def test_the_three_secrets_are_configured_separately(self) -> None:
        from api.config import Settings

        fields = set(Settings.model_fields)
        assert {"card_token_secret", "ticket_token_secret"} <= fields
        assert "application_history_salt" in fields
