"""Member card token signing and verification (F-MEM-02, NFR-SEC-02).

The single-use half lives in tests/test_card.py — consuming a jti is a database write.
"""

from __future__ import annotations

import datetime
import uuid

import jwt
import pytest

from api.auth.jwks import ALLOWED_ALGORITHMS
from api.domain.card_token import (
    MAX_TTL_SECONDS,
    CardTokenError,
    mint,
    verify,
)

SECRET = "test-card-secret-not-a-real-one-and-comfortably-over-32-bytes"


class TestMint:
    def test_round_trips(self) -> None:
        user_id = uuid.uuid4()
        token, minted = mint(user_id, "UT-2026-00042", SECRET, 300)
        verified = verify(token, SECRET)
        assert verified.user_id == user_id
        assert verified.membership_id == "UT-2026-00042"
        assert verified.jti == minted.jti

    def test_ttl_ceiling_is_five_minutes(self) -> None:
        # F-MEM-02 caps the TTL. An over-long request raises rather than being clamped:
        # silently issuing a shorter token than asked for hides the caller's bug.
        assert MAX_TTL_SECONDS == 300
        with pytest.raises(CardTokenError, match="TTL"):
            mint(uuid.uuid4(), "UT-2026-00042", SECRET, 301)

    def test_every_mint_gets_a_fresh_jti(self) -> None:
        # Reusing a jti would make the second card unusable the moment the first is scanned.
        first = mint(uuid.uuid4(), "UT-2026-00042", SECRET, 300)[1]
        second = mint(uuid.uuid4(), "UT-2026-00042", SECRET, 300)[1]
        assert first.jti != second.jti

    def test_refuses_to_sign_with_an_empty_secret(self) -> None:
        with pytest.raises(CardTokenError, match="secret"):
            mint(uuid.uuid4(), "UT-2026-00042", "", 300)


class TestVerify:
    def test_expired_token_rejected(self) -> None:
        past = datetime.datetime.now(tz=datetime.UTC) - datetime.timedelta(minutes=10)
        token, _ = mint(uuid.uuid4(), "UT-2026-00042", SECRET, 300, now=past)
        with pytest.raises(CardTokenError):
            verify(token, SECRET)

    def test_token_signed_with_another_secret_rejected(self) -> None:
        token, _ = mint(
            uuid.uuid4(), "UT-2026-00042", "someone-elses-secret-also-over-32-bytes-long", 300
        )
        with pytest.raises(CardTokenError):
            verify(token, SECRET)

    def test_tampered_payload_rejected(self) -> None:
        token, _ = mint(uuid.uuid4(), "UT-2026-00042", SECRET, 300)
        header, payload, signature = token.split(".")
        forged = f"{header}.{payload[:-2]}AA.{signature}"
        with pytest.raises(CardTokenError):
            verify(forged, SECRET)

    def test_unsigned_alg_none_token_rejected(self) -> None:
        forged = jwt.encode(
            {
                "typ": "member_card",
                "sub": str(uuid.uuid4()),
                "mid": "UT-2026-00042",
                "jti": str(uuid.uuid4()),
                "exp": int(
                    (
                        datetime.datetime.now(tz=datetime.UTC) + datetime.timedelta(minutes=5)
                    ).timestamp()
                ),
            },
            key="",
            algorithm="none",
        )
        with pytest.raises(CardTokenError):
            verify(forged, SECRET)

    def test_a_token_of_another_type_is_not_a_card(self) -> None:
        # Type confusion between two token systems, closed explicitly.
        not_a_card = jwt.encode(
            {
                "typ": "access",
                "sub": str(uuid.uuid4()),
                "mid": "UT-2026-00042",
                "jti": str(uuid.uuid4()),
                "exp": int(
                    (
                        datetime.datetime.now(tz=datetime.UTC) + datetime.timedelta(minutes=5)
                    ).timestamp()
                ),
            },
            SECRET,
            algorithm="HS256",
        )
        with pytest.raises(CardTokenError, match="not a member card"):
            verify(not_a_card, SECRET)


class TestTheTwoTokenSystemsStayApart:
    def test_the_card_algorithm_is_not_accepted_by_the_auth_verifier(self) -> None:
        """The card is symmetric; the auth path refuses every symmetric algorithm.

        That is what stops a card token — which any member can mint on demand — from
        being presented as an access token.
        """
        from api.domain.card_token import ALGORITHM

        assert ALGORITHM not in ALLOWED_ALGORITHMS
        assert not any(alg.startswith("HS") for alg in ALLOWED_ALGORITHMS)
