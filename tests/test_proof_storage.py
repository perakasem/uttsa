"""Payment proofs in the private bucket (F-PAY-11).

Most of this file talks to the real local Storage service rather than to a mock, and that
is deliberate: the API's actual shape contradicted two reasonable assumptions during
development — a missing object answers **HTTP 400**, not 404, and a HEAD against the object
returns that 400 with an empty body. A mock would have agreed with the assumption and the
bug would have surfaced the first time a member closed the upload tab.

The mocked tests below cover only what cannot be produced live: an unreachable service and
a malformed response.
"""

from __future__ import annotations

import uuid
from typing import Any

import httpx
import pytest

from api import storage
from api.config import Settings

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 60


@pytest.fixture
def storage_settings(settings: Settings) -> Settings:
    if not settings.supabase_service_role_key:
        pytest.skip("SUPABASE_SERVICE_ROLE_KEY is not set")
    return settings


@pytest.fixture
async def uploaded(storage_settings: Settings) -> Any:
    """One real object in the real bucket, removed afterwards."""
    order_id = uuid.uuid4()
    key = storage.object_key_for(order_id, "receipt.png")
    target = await storage.create_upload_url(storage_settings, key)
    async with httpx.AsyncClient(timeout=15.0) as client:
        response = await client.put(
            target.upload_url, content=PNG, headers={"content-type": "image/png"}
        )
        assert response.status_code == 200, response.text
    try:
        yield order_id, key
    finally:
        await storage.delete_objects(storage_settings, [key])


class TestObjectKeys:
    """The key is server-minted. A client never names an object (F-PAY-11)."""

    def test_the_key_is_scoped_to_the_order(self) -> None:
        order_id = uuid.uuid4()
        assert storage.object_key_for(order_id, "receipt.png").startswith(f"{order_id}/")

    def test_the_client_filename_does_not_survive(self) -> None:
        # Only the extension is carried over. A member's filename is theirs to choose and
        # is not a thing to put in a path — traversal, collisions and PII all live there.
        key = storage.object_key_for(uuid.uuid4(), "../../etc/passwd.png")
        assert "passwd" not in key
        assert ".." not in key

    def test_two_uploads_never_collide(self) -> None:
        order_id = uuid.uuid4()
        first = storage.object_key_for(order_id, "receipt.png")
        second = storage.object_key_for(order_id, "receipt.png")
        assert first != second

    @pytest.mark.parametrize("filename", ["receipt.PNG", "RECEIPT.JpEg", "statement.PDF"])
    def test_the_extension_is_normalized(self, filename: str) -> None:
        assert storage.object_key_for(uuid.uuid4(), filename).rsplit(".", 1)[-1].islower()

    @pytest.mark.parametrize(
        "filename", ["payload.svg", "script.html", "receipt", "receipt.png.exe", "x.zip"]
    )
    def test_anything_that_could_render_as_markup_is_refused(self, filename: str) -> None:
        with pytest.raises(storage.ProofRejected):
            storage.object_key_for(uuid.uuid4(), filename)


class TestTheBucketIsPrivate:
    """The gate line: an officer reads a proof only through a signed URL."""

    async def test_a_signed_url_reads_the_object(
        self, storage_settings: Settings, uploaded: tuple[uuid.UUID, str]
    ) -> None:
        _, key = uploaded
        signed = await storage.create_signed_url(storage_settings, key)
        async with httpx.AsyncClient(timeout=15.0) as client:
            response = await client.get(signed)
        assert response.status_code == 200
        assert response.content == PNG

    async def test_the_same_url_without_its_token_reads_nothing(
        self, storage_settings: Settings, uploaded: tuple[uuid.UUID, str]
    ) -> None:
        _, key = uploaded
        signed = await storage.create_signed_url(storage_settings, key)
        async with httpx.AsyncClient(timeout=15.0) as client:
            response = await client.get(signed.split("?")[0])
        assert response.status_code >= 400

    async def test_a_leaked_anon_key_reads_nothing(
        self, storage_settings: Settings, uploaded: tuple[uuid.UUID, str], anon_key: str
    ) -> None:
        # The bucket carries no storage policy at all, so there is nothing for an anon or
        # authenticated token to satisfy. That absence IS the control — see the migration.
        _, key = uploaded
        url = (
            f"{storage_settings.supabase_url.rstrip('/')}/storage/v1"
            f"/object/authenticated/{storage_settings.proof_bucket}/{key}"
        )
        async with httpx.AsyncClient(timeout=15.0) as client:
            response = await client.get(
                url, headers={"apikey": anon_key, "Authorization": f"Bearer {anon_key}"}
            )
        assert response.status_code >= 400

    def test_the_read_url_ttl_cannot_exceed_a_minute(self) -> None:
        # F-PAY-11 says <= 60s, and the ceiling is in the type rather than in a comment.
        with pytest.raises(ValueError, match="proof_url_ttl_seconds"):
            Settings(
                database_url="postgresql+asyncpg://app_login:pw@h:5432/postgres",
                supabase_url="http://127.0.0.1:54321",
                proof_url_ttl_seconds=61,
            )


class TestDescribeObject:
    async def test_it_reports_what_actually_landed(
        self, storage_settings: Settings, uploaded: tuple[uuid.UUID, str]
    ) -> None:
        _, key = uploaded
        info = await storage.describe_object(storage_settings, key)
        assert info is not None
        assert info.size == len(PNG)
        assert info.content_type == "image/png"

    async def test_a_missing_object_is_none_not_an_error(self, storage_settings: Settings) -> None:
        """Storage answers 400 for a missing object, with the real 404 in the body.

        This is the assumption that was wrong the first time. Raising here would turn "the
        member closed the tab mid-upload" into a 502 they can do nothing about.
        """
        missing = f"{uuid.uuid4()}/never-existed.png"
        assert await storage.describe_object(storage_settings, missing) is None

    async def test_a_deleted_object_stops_being_described(self, storage_settings: Settings) -> None:
        # The 90-day post-event purge (§13.2) depends on delete actually deleting.
        order_id = uuid.uuid4()
        key = storage.object_key_for(order_id, "receipt.png")
        target = await storage.create_upload_url(storage_settings, key)
        async with httpx.AsyncClient(timeout=15.0) as client:
            await client.put(target.upload_url, content=PNG, headers={"content-type": "image/png"})

        assert await storage.describe_object(storage_settings, key) is not None
        assert await storage.delete_objects(storage_settings, [key]) == 1
        assert await storage.describe_object(storage_settings, key) is None

    async def test_deleting_nothing_touches_nothing(self, storage_settings: Settings) -> None:
        assert await storage.delete_objects(storage_settings, []) == 0


class TestAssertProofOf:
    """Three refusals, and the reason all three are needed is that the bytes never
    passed through this process."""

    async def test_an_honest_upload_is_accepted(
        self, storage_settings: Settings, uploaded: tuple[uuid.UUID, str]
    ) -> None:
        order_id, key = uploaded
        info = await storage.assert_proof_of(storage_settings, order_id, key)
        assert info.content_type == "image/png"

    async def test_another_orders_object_is_refused(
        self, storage_settings: Settings, uploaded: tuple[uuid.UUID, str]
    ) -> None:
        # The key arrives in a request body. Without the prefix check, a member could name
        # somebody else's proof and have it attached to their own order.
        _, key = uploaded
        with pytest.raises(storage.ProofRejected, match="does not belong"):
            await storage.assert_proof_of(storage_settings, uuid.uuid4(), key)

    async def test_a_proof_that_was_never_uploaded_is_refused(
        self, storage_settings: Settings
    ) -> None:
        order_id = uuid.uuid4()
        with pytest.raises(storage.ProofRejected, match="did not finish"):
            await storage.assert_proof_of(
                storage_settings, order_id, f"{order_id}/claimed-but-absent.png"
            )

    async def test_an_oversized_object_is_refused(
        self, storage_settings: Settings, uploaded: tuple[uuid.UUID, str], monkeypatch: Any
    ) -> None:
        order_id, key = uploaded
        monkeypatch.setattr(storage_settings, "proof_max_bytes", 8)
        with pytest.raises(storage.ProofRejected, match="between 1 byte"):
            await storage.assert_proof_of(storage_settings, order_id, key)

    async def test_an_object_of_the_wrong_type_is_refused(
        self, storage_settings: Settings, monkeypatch: Any
    ) -> None:
        # The bucket's own mime allowlist is the enforcement; this is the check that turns
        # a rejected upload into an error the member can act on.
        order_id = uuid.uuid4()

        async def _pretend(*_: Any, **__: Any) -> storage.ObjectInfo:
            return storage.ObjectInfo(size=100, content_type="text/html")

        monkeypatch.setattr(storage, "describe_object", _pretend)
        with pytest.raises(storage.ProofRejected, match="not an accepted proof"):
            await storage.assert_proof_of(storage_settings, order_id, f"{order_id}/x.png")


class TestFailuresSurface:
    """A failure must never be returned as a 200 carrying a null URL.

    An officer shown a blank proof panel reads it as "the member uploaded nothing" and
    rejects an order that was paid.
    """

    def _settings(self) -> Settings:
        return Settings(
            database_url="postgresql+asyncpg://app_login:pw@h:5432/postgres",
            supabase_url="http://127.0.0.1:54321",
            supabase_service_role_key="a-service-role-key",
        )

    def _with_transport(self, monkeypatch: Any, handler: Any) -> None:
        real = httpx.AsyncClient

        def _factory(**kwargs: Any) -> httpx.AsyncClient:
            kwargs.pop("transport", None)
            return real(transport=httpx.MockTransport(handler), **kwargs)

        monkeypatch.setattr(storage.httpx, "AsyncClient", _factory)

    async def test_an_unreachable_service_raises(self, monkeypatch: Any) -> None:
        def _boom(request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError("connection refused", request=request)

        self._with_transport(monkeypatch, _boom)
        with pytest.raises(storage.StorageError, match="unreachable"):
            await storage.create_signed_url(self._settings(), "an/object.png")

    async def test_a_refusal_raises_rather_than_returning_an_empty_url(
        self, monkeypatch: Any
    ) -> None:
        self._with_transport(monkeypatch, lambda r: httpx.Response(500, text="upstream is down"))
        with pytest.raises(storage.StorageError, match="500"):
            await storage.create_signed_url(self._settings(), "an/object.png")

    async def test_a_success_with_no_url_in_it_still_raises(self, monkeypatch: Any) -> None:
        # The shape most likely to slip through: a 200 whose body is missing the one field
        # that matters. Returning None here is how a paid order gets rejected.
        self._with_transport(monkeypatch, lambda r: httpx.Response(200, json={}))
        with pytest.raises(storage.StorageError, match="no signed URL"):
            await storage.create_signed_url(self._settings(), "an/object.png")

    async def test_an_upload_target_with_no_url_still_raises(self, monkeypatch: Any) -> None:
        self._with_transport(monkeypatch, lambda r: httpx.Response(200, json={}))
        with pytest.raises(storage.StorageError, match="no upload URL"):
            await storage.create_upload_url(self._settings(), "an/object.png")

    async def test_a_non_json_error_body_is_not_read_as_not_found(self, monkeypatch: Any) -> None:
        # A proxy returning an HTML error page must surface as a failure, not as "the
        # member never uploaded anything".
        self._with_transport(monkeypatch, lambda r: httpx.Response(400, text="<html>502</html>"))
        with pytest.raises(storage.StorageError):
            await storage.describe_object(self._settings(), "an/object.png")

    async def test_a_missing_service_role_key_refuses_before_any_request(self) -> None:
        blind = Settings(
            database_url="postgresql+asyncpg://app_login:pw@h:5432/postgres",
            supabase_url="http://127.0.0.1:54321",
            supabase_service_role_key="",
        )
        with pytest.raises(storage.StorageError, match="SERVICE_ROLE_KEY"):
            await storage.create_signed_url(blind, "an/object.png")
