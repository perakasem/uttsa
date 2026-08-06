"""Idempotency-Key middleware (NFR-REL-01).

The scenarios are the real ones: a retried offline scan, a double-tapped submit, and a
client that reuses a key for a different payload. Only the last is an error.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import uuid
from typing import Any

import httpx
import psycopg
import pytest
from fastapi import FastAPI, Response

from api.auth.dependencies import CurrentUser
from api.middleware.idempotency import IDEMPOTENCY_HEADER, REPLAY_HEADER


@pytest.fixture
def counting_app(app_client: httpx.AsyncClient) -> tuple[FastAPI, list[int]]:
    """A mutating route that records how many times it actually executed."""
    application: FastAPI = app_client.fastapi  # type: ignore[attr-defined]
    calls: list[int] = []

    @application.post("/probe/mutate")
    async def mutate(user: CurrentUser, payload: dict[str, Any]) -> dict[str, Any]:
        calls.append(1)
        return {"executions": len(calls), "echo": payload}

    @application.post("/probe/slow")
    async def slow(user: CurrentUser, payload: dict[str, Any]) -> dict[str, Any]:
        calls.append(1)
        await asyncio.sleep(0.4)
        return {"executions": len(calls)}

    @application.post("/probe/boom")
    async def boom(user: CurrentUser) -> dict[str, str]:
        calls.append(1)
        raise RuntimeError("route exploded")

    @application.post("/probe/no_content", status_code=204)
    async def no_content(user: CurrentUser) -> Response:
        calls.append(1)
        return Response(status_code=204)

    @application.post("/probe/plain_text")
    async def plain_text(user: CurrentUser) -> Response:
        calls.append(1)
        return Response(content=b"not json at all", media_type="text/plain")

    @application.post("/probe/server_error")
    async def server_error(user: CurrentUser) -> Response:
        calls.append(1)
        return Response(status_code=503)

    return application, calls


class TestKeyRequired:
    async def test_missing_key_is_400(
        self, app_client: httpx.AsyncClient, counting_app: Any, sign_up: Any
    ) -> None:
        user = sign_up()
        response = await app_client.post("/probe/mutate", headers=user.headers, json={"a": 1})
        assert response.status_code == 400
        assert IDEMPOTENCY_HEADER in response.json()["detail"]

    async def test_get_needs_no_key(self, app_client: httpx.AsyncClient, sign_up: Any) -> None:
        user = sign_up()
        assert (await app_client.get("/me", headers=user.headers)).status_code == 200

    async def test_health_is_exempt(self, app_client: httpx.AsyncClient) -> None:
        assert (await app_client.get("/health")).status_code == 200


class TestReplay:
    async def test_same_key_same_payload_executes_once(
        self, app_client: httpx.AsyncClient, counting_app: Any, sign_up: Any
    ) -> None:
        _, calls = counting_app
        user = sign_up()
        headers = {**user.headers, IDEMPOTENCY_HEADER: str(uuid.uuid4())}

        first = await app_client.post("/probe/mutate", headers=headers, json={"a": 1})
        second = await app_client.post("/probe/mutate", headers=headers, json={"a": 1})

        assert first.status_code == 200
        assert second.status_code == 200
        assert first.json() == second.json(), "the replay must return the first response verbatim"
        assert second.headers.get(REPLAY_HEADER) == "true"
        assert len(calls) == 1, "the route must not have run twice"

    async def test_different_keys_execute_separately(
        self, app_client: httpx.AsyncClient, counting_app: Any, sign_up: Any
    ) -> None:
        _, calls = counting_app
        user = sign_up()
        for _ in range(2):
            await app_client.post(
                "/probe/mutate",
                headers={**user.headers, IDEMPOTENCY_HEADER: str(uuid.uuid4())},
                json={"a": 1},
            )
        assert len(calls) == 2

    async def test_same_key_different_payload_is_422(
        self, app_client: httpx.AsyncClient, counting_app: Any, sign_up: Any
    ) -> None:
        _, calls = counting_app
        user = sign_up()
        headers = {**user.headers, IDEMPOTENCY_HEADER: str(uuid.uuid4())}

        await app_client.post("/probe/mutate", headers=headers, json={"a": 1})
        clash = await app_client.post("/probe/mutate", headers=headers, json={"a": 999})

        assert clash.status_code == 422
        assert len(calls) == 1, "a key clash must never produce a second side effect"

    async def test_keys_are_scoped_per_caller(
        self, app_client: httpx.AsyncClient, counting_app: Any, sign_up: Any
    ) -> None:
        # Two clients that happen to choose the same key must not collide.
        _, calls = counting_app
        shared_key = str(uuid.uuid4())
        first_user, second_user = sign_up(), sign_up()

        a = await app_client.post(
            "/probe/mutate",
            headers={**first_user.headers, IDEMPOTENCY_HEADER: shared_key},
            json={"a": 1},
        )
        b = await app_client.post(
            "/probe/mutate",
            headers={**second_user.headers, IDEMPOTENCY_HEADER: shared_key},
            json={"a": 2},
        )
        assert (a.status_code, b.status_code) == (200, 200)
        assert b.headers.get(REPLAY_HEADER) is None
        assert len(calls) == 2


class TestBodylessAndNonJsonResponses:
    """ "Nothing to store" must never mean "nothing to protect".

    A 204 is exactly as dangerous to re-execute as a 200 — and a 204 is what a DELETE
    returns, which is how this class of bug reaches a real endpoint.
    """

    async def test_204_is_replayed_and_runs_once(
        self, app_client: httpx.AsyncClient, counting_app: Any, sign_up: Any
    ) -> None:
        _, calls = counting_app
        user = sign_up()
        headers = {**user.headers, IDEMPOTENCY_HEADER: str(uuid.uuid4())}

        first = await app_client.post("/probe/no_content", headers=headers, json={"a": 1})
        second = await app_client.post("/probe/no_content", headers=headers, json={"a": 1})

        assert (first.status_code, second.status_code) == (204, 204)
        assert second.headers.get(REPLAY_HEADER) == "true"
        assert len(calls) == 1, "a bodyless response must still be recorded"

    async def test_non_json_body_is_replayed_verbatim(
        self, app_client: httpx.AsyncClient, counting_app: Any, sign_up: Any
    ) -> None:
        _, calls = counting_app
        user = sign_up()
        headers = {**user.headers, IDEMPOTENCY_HEADER: str(uuid.uuid4())}

        first = await app_client.post("/probe/plain_text", headers=headers, json={"a": 1})
        second = await app_client.post("/probe/plain_text", headers=headers, json={"a": 1})

        assert first.content == b"not json at all"
        assert second.content == first.content
        assert second.headers["content-type"].startswith("text/plain")
        assert len(calls) == 1

    async def test_a_real_delete_endpoint_is_idempotent(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        # The regression this class exists for: DELETE /admin/role-invites returns 204.
        admin, recipient = sign_up(["admin"]), sign_up()
        issued = (
            await app_client.post(
                "/admin/role-invites",
                headers={**admin.headers, IDEMPOTENCY_HEADER: str(uuid.uuid4())},
                json={"email": recipient.email, "target_role": "exec"},
            )
        ).json()

        key = str(uuid.uuid4())
        headers = {**admin.headers, IDEMPOTENCY_HEADER: key}
        first = await app_client.delete(f"/admin/role-invites/{issued['id']}", headers=headers)
        second = await app_client.delete(f"/admin/role-invites/{issued['id']}", headers=headers)

        assert first.status_code == 204
        # Without replay the second call re-executes and 404s, because the invite is no
        # longer pending — the caller would see a spurious failure for work that succeeded.
        assert second.status_code == 204
        assert second.headers.get(REPLAY_HEADER) == "true"


class TestConcurrencyAndFailure:
    async def test_concurrent_duplicate_is_409(
        self, app_client: httpx.AsyncClient, counting_app: Any, sign_up: Any
    ) -> None:
        _, calls = counting_app
        user = sign_up()
        headers = {**user.headers, IDEMPOTENCY_HEADER: str(uuid.uuid4())}

        first, second = await asyncio.gather(
            app_client.post("/probe/slow", headers=headers, json={"a": 1}),
            app_client.post("/probe/slow", headers=headers, json={"a": 1}),
        )
        statuses = sorted([first.status_code, second.status_code])
        assert statuses == [200, 409], f"expected one winner and one 409, got {statuses}"
        assert len(calls) == 1

    async def test_failed_request_releases_the_key(
        self, app_client: httpx.AsyncClient, counting_app: Any, sign_up: Any, db: psycopg.Connection
    ) -> None:
        # A crashed request must be retryable: a key that outlives a failure would strand
        # the caller with a 409 forever.
        _, calls = counting_app
        user = sign_up()
        key = str(uuid.uuid4())
        headers = {**user.headers, IDEMPOTENCY_HEADER: key}

        with pytest.raises(RuntimeError, match="route exploded"):
            await app_client.post("/probe/boom", headers=headers, json={})

        remaining = db.execute(
            "SELECT count(*) FROM idempotency_key WHERE user_id = %s AND key = %s",
            (user.user_id, key),
        ).fetchone()
        assert remaining == (0,)

    async def test_server_error_releases_the_key(
        self, app_client: httpx.AsyncClient, counting_app: Any, sign_up: Any, db: psycopg.Connection
    ) -> None:
        # A 5xx leaves the outcome genuinely unknown, so the caller must be free to retry.
        _, calls = counting_app
        user = sign_up()
        key = str(uuid.uuid4())
        headers = {**user.headers, IDEMPOTENCY_HEADER: key}

        assert (
            await app_client.post("/probe/server_error", headers=headers, json={})
        ).status_code == 503
        assert db.execute(
            "SELECT count(*) FROM idempotency_key WHERE user_id = %s AND key = %s",
            (user.user_id, key),
        ).fetchone() == (0,)

        # Retrying with the same key re-executes rather than replaying the failure.
        await app_client.post("/probe/server_error", headers=headers, json={})
        assert len(calls) == 2

    async def test_an_abandoned_in_flight_key_is_taken_over(
        self, app_client: httpx.AsyncClient, counting_app: Any, sign_up: Any, db: psycopg.Connection
    ) -> None:
        # A process killed between claiming the key and recording the response must not
        # 409 that caller forever.
        _, calls = counting_app
        user = sign_up()
        key = str(uuid.uuid4())
        db.execute(
            "INSERT INTO idempotency_key (user_id, key, endpoint, request_hash, state, created_at)"
            " VALUES (%s, %s, '/probe/mutate', 'stale', 'in_flight', now() - interval '10 min')",
            (user.user_id, key),
        )
        db.commit()

        response = await app_client.post(
            "/probe/mutate", headers={**user.headers, IDEMPOTENCY_HEADER: key}, json={"a": 1}
        )
        assert response.status_code == 200, "an abandoned key must be reclaimable"
        assert len(calls) == 1

    async def test_a_fresh_in_flight_key_still_conflicts(
        self, app_client: httpx.AsyncClient, counting_app: Any, sign_up: Any, db: psycopg.Connection
    ) -> None:
        user = sign_up()
        key = str(uuid.uuid4())
        body = json.dumps({"a": 1}).encode()
        # The *matching* hash: a mismatched one is a 422 (different payload, same key), and
        # seeding that instead would test the wrong branch.
        request_hash = hashlib.sha256(b"|".join([b"POST", b"/probe/mutate", body])).hexdigest()
        db.execute(
            "INSERT INTO idempotency_key (user_id, key, endpoint, request_hash, state)"
            " VALUES (%s, %s, '/probe/mutate', %s, 'in_flight')",
            (user.user_id, key, request_hash),
        )
        db.commit()

        response = await app_client.post(
            "/probe/mutate",
            headers={**user.headers, IDEMPOTENCY_HEADER: key, "Content-Type": "application/json"},
            content=body,
        )
        assert response.status_code == 409

    async def test_unauthenticated_mutation_is_not_recorded(
        self, app_client: httpx.AsyncClient, counting_app: Any, db: psycopg.Connection
    ) -> None:
        key = str(uuid.uuid4())
        response = await app_client.post(
            "/probe/mutate", headers={IDEMPOTENCY_HEADER: key}, json={"a": 1}
        )
        assert response.status_code == 401
        assert db.execute(
            "SELECT count(*) FROM idempotency_key WHERE key = %s", (key,)
        ).fetchone() == (0,)


class TestStoredState:
    async def test_completed_row_records_status_and_body(
        self, app_client: httpx.AsyncClient, counting_app: Any, sign_up: Any, db: psycopg.Connection
    ) -> None:
        user = sign_up()
        key = str(uuid.uuid4())
        await app_client.post(
            "/probe/mutate",
            headers={**user.headers, IDEMPOTENCY_HEADER: key},
            json={"a": 1},
        )
        row = db.execute(
            "SELECT endpoint, state::text, status_code, response_body"
            " FROM idempotency_key WHERE user_id = %s AND key = %s",
            (user.user_id, key),
        ).fetchone()
        assert row is not None
        endpoint, state, status_code, body = row
        assert (endpoint, state, status_code) == ("/probe/mutate", "complete", 200)
        # Stored as the raw body, so a replay can reproduce it byte for byte.
        assert json.loads(body)["echo"] == {"a": 1}
