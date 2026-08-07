"""Payment-proof objects in the private bucket (`F-PAY-11`, PRD §16).

**This is the one module that holds the service-role key at request time**, and the rule it
is not breaking is worth stating precisely. The prohibition is on a route reaching *data*
with service-role authority — a PostgREST or database client that bypasses RLS and every
authorization check FastAPI makes. This module reaches three named object operations on one
bucket, and it is called only after a route has checked that the caller is Finance or Admin.

The alternative is worse, not better. A storage RLS policy would move the access decision
into Postgres, where the caller is `anon` or `authenticated` holding a Supabase JWT — a
place that does not know about `finance_officer`, because roles live on the `users` row and
authorization is FastAPI's job (PRD §16). So the bucket carries *no* policy at all: it
denies everyone by default, and a signed URL minted here is the only way in.

**The bytes never pass through this process.** The browser PUTs straight to Storage against
a signed upload URL, and this module then asks Storage what actually landed. That is the
price of the direct-upload design and `describe_object` is how it is paid: without the
callback check a member could submit an `image_ref` for an object they never uploaded.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass

import httpx

from api.config import Settings

# What a member may upload as proof of a bank transfer. A screenshot or a bank's PDF
# receipt — nothing that renders as markup, which is why `image/svg+xml` is absent.
ALLOWED_EXTENSIONS: dict[str, str] = {
    "jpg": "image/jpeg",
    "jpeg": "image/jpeg",
    "png": "image/png",
    "webp": "image/webp",
    "pdf": "application/pdf",
}
ALLOWED_MIME_TYPES = frozenset(ALLOWED_EXTENSIONS.values())


class StorageError(Exception):
    """Supabase Storage refused, or is unreachable. Routes render this as 502."""


class ProofRejected(Exception):
    """The object a member named is not one this order may accept. Routes render as 400."""


@dataclass(frozen=True)
class UploadTarget:
    """What the browser needs to PUT one file, and what it hands back afterwards."""

    object_key: str
    upload_url: str
    expires_in: int


@dataclass(frozen=True)
class ObjectInfo:
    size: int
    content_type: str


def object_key_for(order_id: uuid.UUID, filename: str) -> str:
    """Mint the object key. **Server-side, always** — the client never names an object.

    Two properties follow from the `{order_id}/` prefix: a member cannot write outside
    their own order's folder, and `assert_proof_of` can check the claim later without
    trusting anything the client said.
    """
    extension = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    if extension not in ALLOWED_EXTENSIONS:
        raise ProofRejected(
            f"{extension or 'that file type'} is not an accepted proof; "
            f"use one of: {', '.join(sorted(ALLOWED_EXTENSIONS))}"
        )
    return f"{order_id}/{uuid.uuid4().hex}.{extension}"


def _endpoint(settings: Settings, path: str) -> str:
    return f"{settings.supabase_url.rstrip('/')}/storage/v1/{path.lstrip('/')}"


def _headers(settings: Settings) -> dict[str, str]:
    if not settings.supabase_service_role_key:
        raise StorageError("SUPABASE_SERVICE_ROLE_KEY is required to reach the proof bucket")
    return {
        "apikey": settings.supabase_service_role_key,
        "Authorization": f"Bearer {settings.supabase_service_role_key}",
    }


async def create_upload_url(settings: Settings, object_key: str) -> UploadTarget:
    """A short-lived URL the browser may PUT one file to, and nothing else.

    Scoped to the exact object key: it authorizes one write at one path, so it cannot be
    replayed against another order's folder.
    """
    async with httpx.AsyncClient(timeout=settings.storage_timeout_seconds) as client:
        response = await _send(
            client,
            "POST",
            _endpoint(settings, f"object/upload/sign/{settings.proof_bucket}/{object_key}"),
            settings,
        )
    relative = response.json().get("url")
    if not relative:
        raise StorageError("Storage returned no upload URL")
    return UploadTarget(
        object_key=object_key,
        upload_url=f"{settings.supabase_url.rstrip('/')}/storage/v1/{relative.lstrip('/')}",
        expires_in=settings.proof_url_ttl_seconds,
    )


async def create_signed_url(settings: Settings, object_key: str) -> str:
    """A read URL for the officer, expiring in `proof_url_ttl_seconds` (F-PAY-11: <= 60s).

    Minted per view, never cached and never stored. A queue of thirty rows must not mint
    thirty of these on load — the officer opens one proof at a time and the URL is dead
    within the minute.
    """
    async with httpx.AsyncClient(timeout=settings.storage_timeout_seconds) as client:
        response = await _send(
            client,
            "POST",
            _endpoint(settings, f"object/sign/{settings.proof_bucket}/{object_key}"),
            settings,
            json={"expiresIn": settings.proof_url_ttl_seconds},
        )
    relative = response.json().get("signedURL")
    if not relative:
        raise StorageError("Storage returned no signed URL")
    return f"{settings.supabase_url.rstrip('/')}/storage/v1/{relative.lstrip('/')}"


async def describe_object(settings: Settings, object_key: str) -> ObjectInfo | None:
    """What actually landed in the bucket, or None if nothing did.

    None is a real answer, not an error: a member who asked for an upload URL and then
    closed the tab leaves exactly this state, and it has to reach them as "the upload did
    not finish" rather than as a 502.

    **A missing object comes back as HTTP 400, not 404** — Supabase Storage puts the real
    status in the body (`{"statusCode": "404", "error": "not_found"}`) and the transport
    code says only "your request did not succeed". So the body is what is read here. A HEAD
    against the object itself is no help: it returns the same 400 with no body at all,
    which is why this uses the `info` endpoint even though HEAD looks like the cheaper call.
    """
    async with httpx.AsyncClient(timeout=settings.storage_timeout_seconds) as client:
        response = await client.get(
            _endpoint(settings, f"object/info/authenticated/{settings.proof_bucket}/{object_key}"),
            headers=_headers(settings),
        )

    if response.status_code >= 400:
        if _is_not_found(response):
            return None
        raise StorageError(
            f"Storage refused ({response.status_code}) describing an object: {response.text}"
        )

    try:
        body = response.json()
    except ValueError as exc:
        raise StorageError(f"Storage returned no object metadata: {exc}") from exc

    # Absent fields read as 0 / "", which fail the checks in assert_proof_of rather than
    # waving the object through — an object Storage cannot describe is not one to trust.
    return ObjectInfo(
        size=int(body.get("size") or 0),
        content_type=str(body.get("content_type") or "").split(";")[0].strip(),
    )


def _is_not_found(response: httpx.Response) -> bool:
    try:
        body = response.json()
    except ValueError:
        return False
    return str(body.get("statusCode")) == "404" or body.get("error") == "not_found"


async def assert_proof_of(settings: Settings, order_id: uuid.UUID, object_key: str) -> ObjectInfo:
    """Refuse an `image_ref` the order may not claim. Raises `ProofRejected`.

    Three separate refusals, and all three are needed:

      * the prefix, because the key arrives in a request body and a member could name
        another order's folder;
      * existence, because the browser PUTs directly and may simply never have;
      * size and type, because this process saw none of the bytes. The bucket's own limits
        are the enforcement — this is the check that turns a silently-oversized upload into
        an error the member can act on.
    """
    if not object_key.startswith(f"{order_id}/"):
        raise ProofRejected("that proof does not belong to this order")

    info = await describe_object(settings, object_key)
    if info is None:
        raise ProofRejected("no proof was uploaded — the upload did not finish")
    if info.size <= 0 or info.size > settings.proof_max_bytes:
        raise ProofRejected(
            f"a proof must be between 1 byte and {settings.proof_max_bytes // (1024 * 1024)} MB"
        )
    if info.content_type not in ALLOWED_MIME_TYPES:
        raise ProofRejected(f"{info.content_type or 'that file type'} is not an accepted proof")
    return info


async def delete_objects(settings: Settings, object_keys: list[str]) -> int:
    """Hard-delete proofs. The 90-day post-event purge (§13.2) is the only caller."""
    if not object_keys:
        return 0
    async with httpx.AsyncClient(timeout=settings.storage_timeout_seconds) as client:
        await _send(
            client,
            "DELETE",
            _endpoint(settings, f"object/{settings.proof_bucket}"),
            settings,
            json={"prefixes": object_keys},
        )
    return len(object_keys)


async def _send(
    client: httpx.AsyncClient,
    method: str,
    url: str,
    settings: Settings,
    json: dict[str, object] | None = None,
) -> httpx.Response:
    """One request, with the failure surfaced rather than returned as an empty result.

    A `StorageError` here becomes a 502. It must never be swallowed into a 200 carrying a
    null URL: an officer shown a blank proof panel will read it as "the member uploaded
    nothing" and reject an order that was paid.
    """
    try:
        response = await client.request(method, url, headers=_headers(settings), json=json)
    except httpx.HTTPError as exc:
        raise StorageError(f"Storage is unreachable: {exc}") from exc
    if response.status_code >= 400:
        raise StorageError(f"Storage refused ({response.status_code}): {response.text}")
    return response
