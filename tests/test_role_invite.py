"""RoleInvite issue → claim → revoke (F-AUTH-05).

The gate item is "a claimed RoleInvite cannot be reused". Everything else here exists so
that the single-use property cannot be worked around from a different angle: a second
claim, a concurrent claim, someone else's token, or a token read out of the database.
"""

from __future__ import annotations

import asyncio
import hashlib
import uuid
from typing import Any

import httpx
import psycopg
import pytest

from api.middleware.idempotency import IDEMPOTENCY_HEADER


def _idem(user: Any) -> dict[str, str]:
    return {**user.headers, IDEMPOTENCY_HEADER: str(uuid.uuid4())}


async def _issue(
    app_client: httpx.AsyncClient, admin: Any, email: str, role: str = "exec"
) -> httpx.Response:
    return await app_client.post(
        "/admin/role-invites",
        headers=_idem(admin),
        json={"email": email, "target_role": role},
    )


class TestIssuing:
    async def test_admin_issues_an_invite(
        self, app_client: httpx.AsyncClient, sign_up: Any, db: psycopg.Connection
    ) -> None:
        admin, recipient = sign_up(["admin"]), sign_up()
        response = await _issue(app_client, admin, recipient.email)
        assert response.status_code == 201

        body = response.json()
        assert body["target_role"] == "exec"
        assert body["claim_url"].startswith("http")

        # Only the hash is stored: a database read cannot mint a working link.
        token = body["claim_url"].split("token=")[1]
        stored = db.execute(
            "SELECT token_hash, status::text FROM role_invite WHERE id = %s", (body["id"],)
        ).fetchone()
        assert stored == (hashlib.sha256(token.encode()).hexdigest(), "pending")
        assert token not in str(stored)

    async def test_non_admin_cannot_issue(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        exec_user, recipient = sign_up(["exec"]), sign_up()
        assert (await _issue(app_client, exec_user, recipient.email)).status_code == 403

    async def test_unauthenticated_cannot_issue(self, app_client: httpx.AsyncClient) -> None:
        response = await app_client.post(
            "/admin/role-invites",
            headers={IDEMPOTENCY_HEADER: str(uuid.uuid4())},
            json={"email": "x@example.com", "target_role": "exec"},
        )
        assert response.status_code == 401

    @pytest.mark.parametrize("role", ["member", "prospect", "applicant"])
    async def test_membership_is_not_invitable(
        self, app_client: httpx.AsyncClient, sign_up: Any, role: str
    ) -> None:
        # Membership comes from the exec approval queue, which is the only gate (F-APP-04).
        admin = sign_up(["admin"])
        response = await _issue(app_client, admin, "someone@example.com", role)
        assert response.status_code == 400

    async def test_issuing_emails_the_recipient(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        admin = sign_up(["admin"])
        await _issue(app_client, admin, "invitee@example.com")
        sent = app_client.fastapi.state.email_sender.sent  # type: ignore[attr-defined]
        assert sent[-1].to == "invitee@example.com"
        assert "claim" in sent[-1].body.lower()

    async def test_issuing_is_audited(
        self, app_client: httpx.AsyncClient, sign_up: Any, db: psycopg.Connection
    ) -> None:
        admin, recipient = sign_up(["admin"]), sign_up()
        body = (await _issue(app_client, admin, recipient.email)).json()
        entry = db.execute(
            "SELECT action, entity_id, actor_id FROM audit_log"
            " WHERE entity_id = %s AND action = 'role_invite.issued'",
            (body["id"],),
        ).fetchone()
        assert entry is not None
        assert entry[2] == admin.user_id


class TestClaiming:
    async def _issue_for(self, app_client: httpx.AsyncClient, admin: Any, user: Any) -> str:
        body = (await _issue(app_client, admin, user.email)).json()
        return str(body["claim_url"].split("token=")[1])

    async def test_claim_grants_the_role(
        self, app_client: httpx.AsyncClient, sign_up: Any, db: psycopg.Connection
    ) -> None:
        admin, recipient = sign_up(["admin"]), sign_up()
        token = await self._issue_for(app_client, admin, recipient)

        response = await app_client.post(
            "/invites/claim", headers=_idem(recipient), json={"token": token}
        )
        assert response.status_code == 200
        assert response.json()["granted_role"] == "exec"

        roles = db.execute(
            "SELECT roles::text[] FROM users WHERE id = %s", (recipient.user_id,)
        ).fetchone()
        assert set(roles[0]) == {"prospect", "exec"}

    async def test_claim_is_single_use(
        self, app_client: httpx.AsyncClient, sign_up: Any, db: psycopg.Connection
    ) -> None:
        # The chunk 1 gate item.
        admin, recipient = sign_up(["admin"]), sign_up()
        token = await self._issue_for(app_client, admin, recipient)

        first = await app_client.post(
            "/invites/claim", headers=_idem(recipient), json={"token": token}
        )
        second = await app_client.post(
            "/invites/claim", headers=_idem(recipient), json={"token": token}
        )

        assert first.status_code == 200
        assert second.status_code == 410
        assert "claimed" in second.json()["detail"]
        assert db.execute(
            "SELECT count(*) FROM role_invite WHERE status = 'claimed' AND lower(email) = %s",
            (recipient.email.lower(),),
        ).fetchone() == (1,)

    async def test_concurrent_claims_grant_once(
        self, app_client: httpx.AsyncClient, sign_up: Any, db: psycopg.Connection
    ) -> None:
        admin, recipient = sign_up(["admin"]), sign_up()
        token = await self._issue_for(app_client, admin, recipient)

        first, second = await asyncio.gather(
            app_client.post("/invites/claim", headers=_idem(recipient), json={"token": token}),
            app_client.post("/invites/claim", headers=_idem(recipient), json={"token": token}),
        )
        statuses = sorted([first.status_code, second.status_code])
        assert statuses == [200, 410], f"exactly one claim may win, got {statuses}"

    async def test_someone_elses_invite_is_403_and_stays_pending(
        self, app_client: httpx.AsyncClient, sign_up: Any, db: psycopg.Connection
    ) -> None:
        admin, recipient, bystander = sign_up(["admin"]), sign_up(), sign_up()
        token = await self._issue_for(app_client, admin, recipient)

        response = await app_client.post(
            "/invites/claim", headers=_idem(bystander), json={"token": token}
        )
        assert response.status_code == 403
        # A failed claim must not burn the invite for its rightful recipient.
        status_row = db.execute(
            "SELECT status::text FROM role_invite WHERE token_hash = %s",
            (hashlib.sha256(token.encode()).hexdigest(),),
        ).fetchone()
        assert status_row == ("pending",)

        assert (
            await app_client.post("/invites/claim", headers=_idem(recipient), json={"token": token})
        ).status_code == 200

    async def test_unknown_token_is_404(self, app_client: httpx.AsyncClient, sign_up: Any) -> None:
        user = sign_up()
        response = await app_client.post(
            "/invites/claim", headers=_idem(user), json={"token": "not-a-real-token"}
        )
        assert response.status_code == 404

    async def test_expired_invite_cannot_be_claimed(
        self, app_client: httpx.AsyncClient, sign_up: Any, db: psycopg.Connection
    ) -> None:
        admin, recipient = sign_up(["admin"]), sign_up()
        token = await self._issue_for(app_client, admin, recipient)
        db.execute(
            "UPDATE role_invite SET expires_at = now() - interval '1 day' WHERE token_hash = %s",
            (hashlib.sha256(token.encode()).hexdigest(),),
        )
        db.commit()

        response = await app_client.post(
            "/invites/claim", headers=_idem(recipient), json={"token": token}
        )
        assert response.status_code == 410
        assert "expired" in response.json()["detail"]

    async def test_claim_is_audited(
        self, app_client: httpx.AsyncClient, sign_up: Any, db: psycopg.Connection
    ) -> None:
        admin, recipient = sign_up(["admin"]), sign_up()
        token = await self._issue_for(app_client, admin, recipient)
        await app_client.post("/invites/claim", headers=_idem(recipient), json={"token": token})

        entry = db.execute(
            "SELECT after FROM audit_log WHERE actor_id = %s AND action = 'role_invite.claimed'",
            (recipient.user_id,),
        ).fetchone()
        assert entry is not None
        assert entry[0]["granted_role"] == "exec"

    async def test_claimed_role_is_effective_immediately(
        self, app_client: httpx.AsyncClient, sign_up: Any, protected_app: Any
    ) -> None:
        admin, recipient = sign_up(["admin"]), sign_up()
        token = await self._issue_for(app_client, admin, recipient)

        assert (await app_client.get("/exec/probe", headers=recipient.headers)).status_code == 403
        await app_client.post("/invites/claim", headers=_idem(recipient), json={"token": token})
        # Same token, no re-login: roles are read from the row on every request.
        assert (await app_client.get("/exec/probe", headers=recipient.headers)).status_code == 200


class TestPromotionInPlace:
    """F-AUTH-05: "An existing Member may instead be promoted in place." """

    async def test_admin_promotes_a_member_directly(
        self, app_client: httpx.AsyncClient, sign_up: Any, db: psycopg.Connection
    ) -> None:
        admin, member = sign_up(["admin"]), sign_up(["member"])
        response = await app_client.post(
            f"/admin/users/{member.user_id}/roles",
            headers=_idem(admin),
            json={"target_role": "exec"},
        )
        assert response.status_code == 200
        assert set(response.json()["roles"]) == {"member", "exec"}

    async def test_promotion_is_effective_without_a_new_token(
        self, app_client: httpx.AsyncClient, sign_up: Any, protected_app: Any
    ) -> None:
        admin, member = sign_up(["admin"]), sign_up(["member"])
        assert (await app_client.get("/exec/probe", headers=member.headers)).status_code == 403
        await app_client.post(
            f"/admin/users/{member.user_id}/roles",
            headers=_idem(admin),
            json={"target_role": "exec"},
        )
        assert (await app_client.get("/exec/probe", headers=member.headers)).status_code == 200

    async def test_revoking_a_role_takes_effect_next_request(
        self, app_client: httpx.AsyncClient, sign_up: Any, protected_app: Any
    ) -> None:
        admin, officer = sign_up(["admin"]), sign_up(["exec", "finance_officer"])
        assert (await app_client.get("/finance/probe", headers=officer.headers)).status_code == 200

        response = await app_client.delete(
            f"/admin/users/{officer.user_id}/roles/finance_officer", headers=_idem(admin)
        )
        assert response.status_code == 200
        assert response.json()["roles"] == ["exec"]
        assert (await app_client.get("/finance/probe", headers=officer.headers)).status_code == 403

    async def test_membership_cannot_be_granted_this_way(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        admin, prospect = sign_up(["admin"]), sign_up()
        response = await app_client.post(
            f"/admin/users/{prospect.user_id}/roles",
            headers=_idem(admin),
            json={"target_role": "member"},
        )
        assert response.status_code == 400

    async def test_non_admin_cannot_promote(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        exec_user, member = sign_up(["exec"]), sign_up(["member"])
        response = await app_client.post(
            f"/admin/users/{member.user_id}/roles",
            headers=_idem(exec_user),
            json={"target_role": "admin"},
        )
        assert response.status_code == 403

    async def test_an_admin_cannot_demote_themselves(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        # Otherwise the last admin can lock everyone out of role management.
        admin = sign_up(["admin"])
        response = await app_client.delete(
            f"/admin/users/{admin.user_id}/roles/admin", headers=_idem(admin)
        )
        assert response.status_code == 400

    async def test_promotion_and_revocation_are_audited(
        self, app_client: httpx.AsyncClient, sign_up: Any, db: psycopg.Connection
    ) -> None:
        admin, member = sign_up(["admin"]), sign_up(["member"])
        await app_client.post(
            f"/admin/users/{member.user_id}/roles",
            headers=_idem(admin),
            json={"target_role": "exec"},
        )
        await app_client.delete(f"/admin/users/{member.user_id}/roles/exec", headers=_idem(admin))
        actions = db.execute(
            "SELECT action FROM audit_log WHERE entity_id = %s ORDER BY created_at",
            (member.user_id,),
        ).fetchall()
        assert [a[0] for a in actions] == ["user.role_granted", "user.role_revoked"]

    async def test_unknown_user_is_404(self, app_client: httpx.AsyncClient, sign_up: Any) -> None:
        admin = sign_up(["admin"])
        response = await app_client.post(
            f"/admin/users/{uuid.uuid4()}/roles",
            headers=_idem(admin),
            json={"target_role": "exec"},
        )
        assert response.status_code == 404


class TestRevoking:
    async def test_revoked_invite_cannot_be_claimed(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        admin, recipient = sign_up(["admin"]), sign_up()
        issued = (await _issue(app_client, admin, recipient.email)).json()
        token = issued["claim_url"].split("token=")[1]

        revoke = await app_client.delete(
            f"/admin/role-invites/{issued['id']}", headers=_idem(admin)
        )
        assert revoke.status_code == 204

        response = await app_client.post(
            "/invites/claim", headers=_idem(recipient), json={"token": token}
        )
        assert response.status_code == 410
        assert "revoked" in response.json()["detail"]

    async def test_revoking_twice_is_404(self, app_client: httpx.AsyncClient, sign_up: Any) -> None:
        admin, recipient = sign_up(["admin"]), sign_up()
        issued = (await _issue(app_client, admin, recipient.email)).json()
        await app_client.delete(f"/admin/role-invites/{issued['id']}", headers=_idem(admin))
        second = await app_client.delete(
            f"/admin/role-invites/{issued['id']}", headers=_idem(admin)
        )
        assert second.status_code == 404

    async def test_non_admin_cannot_revoke_or_list(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        admin, exec_user = sign_up(["admin"]), sign_up(["exec"])
        issued = (await _issue(app_client, admin, "x@example.com")).json()
        assert (
            await app_client.delete(f"/admin/role-invites/{issued['id']}", headers=_idem(exec_user))
        ).status_code == 403
        assert (
            await app_client.get("/admin/role-invites", headers=exec_user.headers)
        ).status_code == 403

    async def test_admin_lists_pending_only(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        admin, recipient = sign_up(["admin"]), sign_up()
        issued = (await _issue(app_client, admin, recipient.email)).json()
        await app_client.delete(f"/admin/role-invites/{issued['id']}", headers=_idem(admin))

        listed = (await app_client.get("/admin/role-invites", headers=admin.headers)).json()
        assert issued["id"] not in [entry["id"] for entry in listed]
