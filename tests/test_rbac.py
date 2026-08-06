"""RBAC (F-AUTH-03, F-AUTH-04, F-AUTH-08) and the impossibility of self-promotion.

Authorization is resolved from the `users` row on every request. The token says who; the
row says what. These tests hold that line from both ends: a member cannot reach an exec
resource, and no request body anywhere can hand itself a role.
"""

from __future__ import annotations

import ast
import uuid
from pathlib import Path
from typing import Any

import httpx
import psycopg
import pytest
from fastapi import FastAPI

from api.auth.roles import ROLE_PRECEDENCE, has_any, primary_role
from api.db.models import UserRole

REPO_ROOT = Path(__file__).resolve().parent.parent

# Field names that would let a client name its own privileges or act as someone else.
FORBIDDEN_REQUEST_FIELDS = {"role", "roles", "user_id", "actor_id", "is_admin", "member_id"}


class TestRolePrecedence:
    def test_precedence_is_total_and_covers_every_role(self) -> None:
        assert set(ROLE_PRECEDENCE) == set(UserRole)
        assert len(ROLE_PRECEDENCE) == len(set(ROLE_PRECEDENCE))

    def test_primary_role_picks_the_highest(self) -> None:
        assert primary_role([UserRole.MEMBER, UserRole.EXEC]) == UserRole.EXEC
        assert primary_role(["member", "admin", "exec"]) == UserRole.ADMIN
        assert primary_role([]) == UserRole.PROSPECT

    def test_exec_does_not_subsume_finance(self) -> None:
        # F-AUTH-08: an exec without the finance role cannot confirm a payment. Precedence
        # answers "what does the UI route on", never "what may this user do".
        assert not has_any([UserRole.EXEC], [UserRole.FINANCE_OFFICER])
        assert has_any([UserRole.EXEC, UserRole.FINANCE_OFFICER], [UserRole.FINANCE_OFFICER])

    def test_admin_does_not_silently_inherit_finance(self) -> None:
        assert not has_any([UserRole.ADMIN], [UserRole.FINANCE_OFFICER])


class TestUnauthenticated:
    @pytest.mark.parametrize("path", ["/exec/probe", "/admin/probe", "/finance/probe"])
    async def test_no_token_is_401(
        self, app_client: httpx.AsyncClient, protected_app: FastAPI, path: str
    ) -> None:
        response = await app_client.get(path)
        assert response.status_code == 401
        assert response.headers.get("WWW-Authenticate") == "Bearer"

    @pytest.mark.parametrize("path", ["/exec/probe", "/admin/probe"])
    async def test_garbage_token_is_401(
        self, app_client: httpx.AsyncClient, protected_app: FastAPI, path: str
    ) -> None:
        response = await app_client.get(path, headers={"Authorization": "Bearer not.a.token"})
        assert response.status_code == 401


class TestRoleEnforcement:
    async def test_member_on_exec_route_is_403(
        self, app_client: httpx.AsyncClient, protected_app: FastAPI, sign_up: Any
    ) -> None:
        member = sign_up(["member"])
        response = await app_client.get("/exec/probe", headers=member.headers)
        assert response.status_code == 403

    async def test_exec_on_exec_route_is_200(
        self, app_client: httpx.AsyncClient, protected_app: FastAPI, sign_up: Any
    ) -> None:
        exec_user = sign_up(["member", "exec"])
        response = await app_client.get("/exec/probe", headers=exec_user.headers)
        assert response.status_code == 200

    async def test_exec_cannot_reach_a_finance_route(
        self, app_client: httpx.AsyncClient, protected_app: FastAPI, sign_up: Any
    ) -> None:
        # F-AUTH-08, the chunk 5 gate in miniature.
        exec_user = sign_up(["exec"])
        assert (
            await app_client.get("/finance/probe", headers=exec_user.headers)
        ).status_code == 403

    async def test_exec_with_finance_hat_can(
        self, app_client: httpx.AsyncClient, protected_app: FastAPI, sign_up: Any
    ) -> None:
        officer = sign_up(["exec", "finance_officer"])
        assert (await app_client.get("/finance/probe", headers=officer.headers)).status_code == 200

    async def test_fresh_signup_is_prospect_only(
        self, app_client: httpx.AsyncClient, protected_app: FastAPI, sign_up: Any
    ) -> None:
        user = sign_up()
        assert (await app_client.get("/exec/probe", headers=user.headers)).status_code == 403
        whoami = await app_client.get("/probe/whoami", headers=user.headers)
        assert whoami.json()["roles"] == ["prospect"]


class TestRolesComeFromTheRow:
    async def test_revocation_takes_effect_on_the_next_request(
        self,
        app_client: httpx.AsyncClient,
        protected_app: FastAPI,
        sign_up: Any,
        db: psycopg.Connection,
    ) -> None:
        # F-AUTH-04: the token is unchanged and still valid; the row is what decides.
        exec_user = sign_up(["exec"])
        assert (await app_client.get("/exec/probe", headers=exec_user.headers)).status_code == 200

        db.execute(
            "UPDATE users SET roles = '{member}'::user_role[] WHERE id = %s", (exec_user.user_id,)
        )
        db.commit()

        assert (await app_client.get("/exec/probe", headers=exec_user.headers)).status_code == 403

    async def test_purged_account_with_a_live_token_is_401(
        self,
        app_client: httpx.AsyncClient,
        protected_app: FastAPI,
        sign_up: Any,
        db: psycopg.Connection,
    ) -> None:
        user = sign_up(["member"])
        db.execute("DELETE FROM users WHERE id = %s", (user.user_id,))
        db.commit()
        assert (await app_client.get("/probe/whoami", headers=user.headers)).status_code == 401

    async def test_a_token_for_an_unknown_subject_is_401(
        self,
        app_client: httpx.AsyncClient,
        protected_app: FastAPI,
        sign_up: Any,
        db: psycopg.Connection,
    ) -> None:
        user = sign_up()
        db.execute("DELETE FROM users WHERE id = %s", (user.user_id,))
        db.commit()
        response = await app_client.get("/exec/probe", headers=user.headers)
        assert response.status_code == 401


class TestNoEscalationViaRequestBody:
    """Two checks: what the wired routes actually accept, and what the source declares.

    The first is precise but only sees mounted routes; the second catches a model added
    before it is wired up. A response model may of course report a role — naming it
    `*Response` is what keeps the source-level check honest.
    """

    def _mounted_body_fields(self) -> list[tuple[str, str]]:
        """(route path, field) for every body field the real app accepts."""
        from fastapi.routing import APIRoute

        from api.config import Settings
        from api.main import create_app

        app = create_app(
            Settings(
                database_url="postgresql+asyncpg://x:y@127.0.0.1:5432/postgres",
                supabase_url="http://127.0.0.1:54321",
            )
        )
        found: list[tuple[str, str]] = []
        for route in app.routes:
            if not isinstance(route, APIRoute):
                continue
            for param in route.dependant.body_params:
                model = getattr(param, "type_", None)
                for field in getattr(model, "model_fields", {}):
                    found.append((route.path, field))
        return found

    def _declared_request_model_fields(self) -> list[tuple[str, str, str]]:
        """(file, class, field) for every non-response pydantic model under api/."""
        found: list[tuple[str, str, str]] = []
        for path in (REPO_ROOT / "api").rglob("*.py"):
            tree = ast.parse(path.read_text())
            for node in ast.walk(tree):
                if not isinstance(node, ast.ClassDef):
                    continue
                bases = {ast.unparse(b).split(".")[-1] for b in node.bases}
                if not bases & {"BaseModel", "Schema"}:
                    continue
                if node.name.endswith(("Response", "Out", "View")):
                    continue  # server → client: reporting a role is the whole point
                for stmt in node.body:
                    if isinstance(stmt, ast.AnnAssign) and isinstance(stmt.target, ast.Name):
                        found.append((str(path.relative_to(REPO_ROOT)), node.name, stmt.target.id))
        return found

    def test_no_mounted_route_accepts_a_role_or_identity_field(self) -> None:
        offenders = [
            entry for entry in self._mounted_body_fields() if entry[1] in FORBIDDEN_REQUEST_FIELDS
        ]
        assert offenders == [], f"routes accepting caller-supplied identity or role: {offenders}"

    def test_no_request_model_declares_a_role_or_identity_field(self) -> None:
        # "Role escalation via request body is impossible" is only true while nobody adds
        # the field. This is the test that notices.
        offenders = [
            entry
            for entry in self._declared_request_model_fields()
            if entry[2] in FORBIDDEN_REQUEST_FIELDS
        ]
        assert offenders == [], (
            "request models must never accept caller-supplied identity or role: "
            f"{offenders}. Identity comes from the token; roles come from the users row."
        )

    async def test_posting_roles_does_not_change_them(
        self,
        app_client: httpx.AsyncClient,
        protected_app: FastAPI,
        sign_up: Any,
        db: psycopg.Connection,
    ) -> None:
        user = sign_up()
        await app_client.get(
            "/probe/whoami",
            headers=user.headers,
            params={"roles": "admin", "role": "admin", "user_id": str(uuid.uuid4())},
        )
        roles = db.execute(
            "SELECT roles::text[] FROM users WHERE id = %s", (user.user_id,)
        ).fetchone()
        assert roles == (["prospect"],)
