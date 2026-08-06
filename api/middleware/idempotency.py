"""Idempotency-Key handling for mutating requests (NFR-REL-01).

The door scanner retries from an offline queue and a member on hotel wifi double-taps
"submit". Both must be safe. A replayed key returns the first response byte for byte; a key
replayed with a *different* payload is a client bug and gets a 422 rather than a second
side effect under the same name.

Every completed response is recorded, **including one with no body at all**. A 204 or a
redirect is exactly as dangerous to re-execute as a 200, so "nothing to store" must never
be read as "nothing to protect". Only a server error or a crash releases the key, because
only those leave the outcome genuinely unknown.

Keys are scoped to the caller, so two clients choosing the same key never collide.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from typing import Any

from fastapi import Request, Response
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint

from api.auth.jwks import TokenVerificationError

MUTATING_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})
IDEMPOTENCY_HEADER = "Idempotency-Key"
REPLAY_HEADER = "Idempotency-Replayed"

# Paths that mutate nothing of consequence and predate a client key.
EXEMPT_PATHS = frozenset({"/health"})

# Headers worth reproducing on a replay. Content-Length is recomputed from the stored body,
# and hop-by-hop headers are the server's business, not the stored response's.
REPLAYED_HEADERS = frozenset({"content-type", "location", "etag"})

# A request whose response never arrived leaves its key in_flight. After this long the
# original is certainly dead (the request timed out long ago), so a retry may take the key
# over instead of being told "already in progress" forever.
IN_FLIGHT_TAKEOVER = "5 minutes"


class IdempotencyMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        if request.method not in MUTATING_METHODS or request.url.path in EXEMPT_PATHS:
            return await call_next(request)

        user_id = await self._subject_of(request)
        if user_id is None:
            # No identity means the route will 401 anyway; there is nothing to key on and
            # nothing worth recording. Authorization stays the route's job, not ours.
            return await call_next(request)

        key = request.headers.get(IDEMPOTENCY_HEADER)
        if not key:
            return JSONResponse(
                status_code=400,
                content={"detail": f"{IDEMPOTENCY_HEADER} header is required for {request.method}"},
            )

        body = await request.body()
        request_hash = hashlib.sha256(
            b"|".join([request.method.encode(), request.url.path.encode(), body])
        ).hexdigest()

        factory = request.app.state.session_factory
        claim = await self._claim(factory, user_id, key, request.url.path, request_hash)
        if isinstance(claim, Response):
            return claim

        try:
            response = await call_next(request)
        except Exception:
            # The outcome is unknown, so the caller must be free to retry.
            await self._release(factory, user_id, key)
            raise

        raw = await self._read_body(response)
        headers = {
            name: value
            for name, value in response.headers.items()
            if name.lower() in REPLAYED_HEADERS
        }

        if response.status_code >= 500:
            await self._release(factory, user_id, key)
        else:
            await self._complete(factory, user_id, key, response.status_code, raw, headers)

        return Response(content=raw, status_code=response.status_code, headers=headers)

    async def _subject_of(self, request: Request) -> uuid.UUID | None:
        """The token's subject, or None. Verification is real — keys must not be spoofable."""
        header = request.headers.get("Authorization", "")
        scheme, _, token = header.partition(" ")
        if scheme.lower() != "bearer" or not token:
            return None
        try:
            claims = await request.app.state.jwks_client.verify(token)
            return uuid.UUID(str(claims["sub"]))
        except (TokenVerificationError, KeyError, ValueError):
            return None

    async def _claim(
        self, factory: Any, user_id: uuid.UUID, key: str, endpoint: str, request_hash: str
    ) -> Response | None:
        async with factory() as session:
            try:
                await session.execute(
                    text(
                        "INSERT INTO idempotency_key (user_id, key, endpoint, request_hash, state)"
                        " VALUES (:user_id, :key, :endpoint, :request_hash, 'in_flight')"
                    ),
                    {
                        "user_id": user_id,
                        "key": key,
                        "endpoint": endpoint,
                        "request_hash": request_hash,
                    },
                )
                await session.commit()
                return None
            except IntegrityError:
                await session.rollback()

            # An abandoned in_flight row is taken over rather than left to 409 forever.
            taken_over = (
                await session.execute(
                    text(
                        "UPDATE idempotency_key"
                        "   SET created_at = now(), request_hash = :request_hash,"
                        "       endpoint = :endpoint"
                        " WHERE user_id = :user_id AND key = :key AND state = 'in_flight'"
                        f"   AND created_at < now() - interval '{IN_FLIGHT_TAKEOVER}'"
                        " RETURNING key"
                    ),
                    {
                        "user_id": user_id,
                        "key": key,
                        "endpoint": endpoint,
                        "request_hash": request_hash,
                    },
                )
            ).one_or_none()
            if taken_over is not None:
                await session.commit()
                return None

            existing = (
                await session.execute(
                    text(
                        "SELECT request_hash, state::text, status_code, response_body,"
                        "       response_headers"
                        " FROM idempotency_key WHERE user_id = :user_id AND key = :key"
                    ),
                    {"user_id": user_id, "key": key},
                )
            ).one_or_none()

        if existing is None:  # raced with a release; let the caller retry
            return JSONResponse(status_code=409, content={"detail": "request already in progress"})

        stored_hash, state, status_code, stored_body, stored_headers = existing
        if stored_hash != request_hash:
            return JSONResponse(
                status_code=422,
                content={
                    "detail": f"{IDEMPOTENCY_HEADER} was already used with a different payload"
                },
            )
        if state == "in_flight":
            return JSONResponse(status_code=409, content={"detail": "request already in progress"})

        headers = dict(stored_headers or {})
        headers[REPLAY_HEADER] = "true"
        return Response(
            content=(stored_body or "").encode(),
            status_code=status_code or 200,
            headers=headers,
        )

    async def _release(self, factory: Any, user_id: uuid.UUID, key: str) -> None:
        async with factory() as session:
            await session.execute(
                text("DELETE FROM idempotency_key WHERE user_id = :user_id AND key = :key"),
                {"user_id": user_id, "key": key},
            )
            await session.commit()

    async def _complete(
        self,
        factory: Any,
        user_id: uuid.UUID,
        key: str,
        status_code: int,
        body: bytes,
        headers: dict[str, str],
    ) -> None:
        async with factory() as session:
            await session.execute(
                text(
                    "UPDATE idempotency_key SET state = 'complete', status_code = :status_code,"
                    " response_body = :body, response_headers = cast(:headers AS jsonb)"
                    " WHERE user_id = :user_id AND key = :key"
                ),
                {
                    "user_id": user_id,
                    "key": key,
                    "status_code": status_code,
                    "body": body.decode("utf-8", errors="replace"),
                    "headers": json.dumps(headers),
                },
            )
            await session.commit()

    async def _read_body(self, response: Response) -> bytes:
        chunks = [chunk async for chunk in response.body_iterator]  # type: ignore[attr-defined]
        return b"".join(chunks)
