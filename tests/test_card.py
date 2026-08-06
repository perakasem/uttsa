"""The digital member card, end to end (F-MEM-02, F-MEM-03, NFR-SEC-02).

The chunk gate: the QR token expires in <= 5 minutes and cannot be replayed. Signing and
expiry are unit-tested in test_card_token_domain.py; what is tested here is the half that
needs a database — consuming the jti so a photographed QR is good for one scan.
"""

from __future__ import annotations

import datetime
import uuid
from typing import Any

import httpx
import psycopg
import pytest

from api.config import Settings
from api.domain.card_token import mint
from api.middleware.idempotency import IDEMPOTENCY_HEADER
from tests.test_membership import make_member


def _idem(user: Any) -> dict[str, str]:
    return {**user.headers, IDEMPOTENCY_HEADER: str(uuid.uuid4())}


async def get_card(app_client: httpx.AsyncClient, user: Any) -> dict[str, Any]:
    response = await app_client.get("/me/card", headers=user.headers)
    assert response.status_code == 200, response.text
    return response.json()


async def scan(app_client: httpx.AsyncClient, verifier: Any, token: str) -> httpx.Response:
    return await app_client.post(
        "/verify/member-card", headers=_idem(verifier), json={"token": token}
    )


class TestMinting:
    async def test_the_card_never_carries_a_raw_id_alone(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        user = sign_up()
        membership_id = make_member(user)
        card = await get_card(app_client, user)
        # The membership_id is returned for the UI to print under the QR; what the QR
        # encodes is the token, and the token is signed.
        assert card["membership_id"] == membership_id
        assert card["token"].count(".") == 2

    async def test_ttl_is_at_most_five_minutes(
        self, app_client: httpx.AsyncClient, sign_up: Any, settings: Settings
    ) -> None:
        user = sign_up()
        make_member(user)
        card = await get_card(app_client, user)

        expires = datetime.datetime.fromisoformat(card["expires_at"])
        remaining = (expires - datetime.datetime.now(tz=datetime.UTC)).total_seconds()
        assert 0 < remaining <= 300
        assert card["ttl_seconds"] <= 300
        assert settings.card_token_ttl_seconds <= 300

    async def test_each_view_mints_a_new_token(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        # F-MEM-02: regenerated on view. That is what makes a screenshot go stale.
        user = sign_up()
        make_member(user)
        first, second = await get_card(app_client, user), await get_card(app_client, user)
        assert first["token"] != second["token"]

    async def test_minting_writes_nothing(
        self, app_client: httpx.AsyncClient, sign_up: Any, db: psycopg.Connection
    ) -> None:
        # Which is why it is a GET and needs no idempotency key: the jti is spent at
        # verification, not at view.
        user = sign_up()
        make_member(user)
        before = db.execute("SELECT count(*) FROM card_token_use").fetchone()[0]
        await get_card(app_client, user)
        assert db.execute("SELECT count(*) FROM card_token_use").fetchone()[0] == before

    async def test_a_non_member_has_no_card(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        user = sign_up()
        assert (await app_client.get("/me/card", headers=user.headers)).status_code == 403

    async def test_an_expired_member_has_no_card(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        user = sign_up()
        make_member(user, term_expiry=datetime.date.today() - datetime.timedelta(days=1))
        assert (await app_client.get("/me/card", headers=user.headers)).status_code == 403


class TestScanning:
    async def test_an_exec_scans_a_valid_card(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        member, scanner = sign_up(), sign_up(["exec"])
        membership_id = make_member(member)
        card = await get_card(app_client, member)

        response = await scan(app_client, scanner, card["token"])
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["valid"] is True
        assert body["membership_id"] == membership_id
        assert body["status"] == "active"

    @pytest.mark.parametrize("roles", [None, ["member"], ["applicant"]])
    async def test_a_member_cannot_scan_cards(
        self, app_client: httpx.AsyncClient, sign_up: Any, roles: list[str] | None
    ) -> None:
        member, other = sign_up(), sign_up(roles)
        make_member(member)
        card = await get_card(app_client, member)
        assert (await scan(app_client, other, card["token"])).status_code == 403

    @pytest.mark.parametrize("role", ["exec", "finance_officer", "admin"])
    async def test_everyone_who_works_a_door_may_scan(
        self, app_client: httpx.AsyncClient, sign_up: Any, role: str
    ) -> None:
        member, scanner = sign_up(), sign_up([role])
        make_member(member)
        card = await get_card(app_client, member)
        assert (await scan(app_client, scanner, card["token"])).status_code == 200

    async def test_the_scanner_renders_a_member_with_no_photo(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        # Photos are optional (F-APP form table). A scanner that assumes one is wrong.
        member, scanner = sign_up(), sign_up(["exec"])
        make_member(member)
        with psycopg.connect("postgresql://postgres:postgres@127.0.0.1:54322/postgres") as admin:
            admin.execute("UPDATE users SET photo_ref = NULL WHERE id = %s", (member.user_id,))
            admin.commit()

        card = await get_card(app_client, member)
        body = (await scan(app_client, scanner, card["token"])).json()
        assert body["photo_ref"] is None
        assert body["valid"] is True
        assert body["name"]

    async def test_expired_and_suspended_are_distinct_states_in_words(
        self, app_client: httpx.AsyncClient, sign_up: Any, settings: Settings
    ) -> None:
        """NFR-A11Y-01: status is never conveyed by colour alone.

        The card is only minted for an active member, so these tokens are minted directly
        — the case being tested is a membership that changed *after* the QR was shown.
        """
        scanner = sign_up(["exec"])
        for state, expected in (("expired", "expired"), ("suspended", "suspended")):
            member = sign_up()
            membership_id = make_member(
                member,
                status=state,
                term_expiry=datetime.date.today() - datetime.timedelta(days=1)
                if state == "expired"
                else datetime.date.today() + datetime.timedelta(days=100),
            )
            token, _ = mint(
                member.user_id,
                membership_id,
                settings.card_token_secret,
                settings.card_token_ttl_seconds,
            )
            body = (await scan(app_client, scanner, token)).json()
            assert body["valid"] is False
            assert body["status"] == expected


class TestSingleUse:
    async def test_a_second_scan_of_the_same_token_is_refused(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        member, scanner = sign_up(), sign_up(["exec"])
        make_member(member)
        card = await get_card(app_client, member)

        assert (await scan(app_client, scanner, card["token"])).status_code == 200
        replay = await scan(app_client, scanner, card["token"])
        assert replay.status_code == 409
        assert "already been scanned" in replay.json()["detail"]

    async def test_a_replay_by_a_different_scanner_is_also_refused(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        # The photographed-QR case: someone else's device, inside the 5-minute window.
        member, first, second = sign_up(), sign_up(["exec"]), sign_up(["admin"])
        make_member(member)
        card = await get_card(app_client, member)

        assert (await scan(app_client, first, card["token"])).status_code == 200
        assert (await scan(app_client, second, card["token"])).status_code == 409

    async def test_the_consumption_is_recorded_with_who_scanned(
        self, app_client: httpx.AsyncClient, sign_up: Any, db: psycopg.Connection
    ) -> None:
        member, scanner = sign_up(), sign_up(["exec"])
        make_member(member)
        card = await get_card(app_client, member)
        await scan(app_client, scanner, card["token"])

        row = db.execute(
            "SELECT member_id, verified_by FROM card_token_use WHERE member_id = %s",
            (member.user_id,),
        ).fetchone()
        assert row == (member.user_id, scanner.user_id)

    async def test_a_freshly_minted_token_works_after_the_previous_one_was_spent(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        # The member refreshes their card; the new QR is a new jti.
        member, scanner = sign_up(), sign_up(["exec"])
        make_member(member)
        spent = await get_card(app_client, member)
        await scan(app_client, scanner, spent["token"])

        fresh = await get_card(app_client, member)
        assert (await scan(app_client, scanner, fresh["token"])).status_code == 200

    async def test_the_app_role_cannot_erase_a_consumption(
        self, as_app: psycopg.Connection
    ) -> None:
        # Deleting a row here would turn a spent token back into a working one.
        try:
            with pytest.raises(psycopg.errors.Error):
                as_app.execute("DELETE FROM card_token_use")
        finally:
            as_app.rollback()


class TestForgery:
    async def test_a_token_signed_with_the_wrong_secret_is_refused(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        member, scanner = sign_up(), sign_up(["exec"])
        membership_id = make_member(member)
        forged, _ = mint(
            member.user_id, membership_id, "an-attackers-secret-of-sufficient-length!!", 300
        )
        response = await scan(app_client, scanner, forged)
        assert response.status_code == 400
        assert "invalid card" in response.json()["detail"]

    async def test_an_expired_token_is_refused(
        self, app_client: httpx.AsyncClient, sign_up: Any, settings: Settings
    ) -> None:
        member, scanner = sign_up(), sign_up(["exec"])
        membership_id = make_member(member)
        stale, _ = mint(
            member.user_id,
            membership_id,
            settings.card_token_secret,
            300,
            now=datetime.datetime.now(tz=datetime.UTC) - datetime.timedelta(minutes=6),
        )
        assert (await scan(app_client, scanner, stale)).status_code == 400

    async def test_an_access_token_is_not_a_card(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        # The two token systems must not be interchangeable in either direction.
        member, scanner = sign_up(), sign_up(["exec"])
        make_member(member)
        assert (await scan(app_client, scanner, member.access_token)).status_code == 400

    async def test_a_card_for_a_purged_membership_verifies_to_nothing(
        self, app_client: httpx.AsyncClient, sign_up: Any, settings: Settings
    ) -> None:
        member, scanner = sign_up(), sign_up(["exec"])
        membership_id = make_member(member)
        token, _ = mint(
            member.user_id,
            membership_id,
            settings.card_token_secret,
            settings.card_token_ttl_seconds,
        )
        with psycopg.connect("postgresql://postgres:postgres@127.0.0.1:54322/postgres") as admin:
            admin.execute("DELETE FROM auth.users WHERE id = %s", (member.user_id,))
            admin.execute("DELETE FROM public.users WHERE id = %s", (member.user_id,))
            admin.commit()

        assert (await scan(app_client, scanner, token)).status_code == 404
