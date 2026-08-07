"""The finance nudges (`F-PAY-08`).

"Finance must be nudged, not trusted to poll" (PRD §7). Three messages, and what separates
them is memory: the digest is stateless and lists whatever is pending each time it runs,
while the urgent notice and the 36h escalation fire **once per order** — which is what
`order.urgent_notified_at` and `order.escalated_at` exist to make checkable.

These drive `run_finance_notifications` directly against the real database rather than
through a route, because there is no route: it is a scheduled job, and the thing under test
is what one pass does to the rows.

**The test database is never reset**, so every assertion here is scoped to the addresses and
reference codes this test created. The queue is global and grows; "the officer received a
digest naming my order" is stable, "the job sent exactly one digest" is not.
"""

from __future__ import annotations

import datetime
from typing import Any

import httpx
import psycopg
import pytest

from api import jobs
from api.email import EmailMessage
from api.jobs import run_finance_notifications
from tests.test_event_jobs import Recorder, recorder
from tests.test_events import ADMIN_DSN
from tests.test_finance_queue import pending_order

# F-PAY-09: an event this close makes the order `urgent` at checkout. Comfortably inside the
# 48h window, so a clock skew of hours could not flip it.
URGENT_DAYS = 1
CALM_DAYS = 30


async def run_pass(app_client: httpx.AsyncClient, sender: Recorder) -> Any:
    """One notification pass on the app's own engine, committed."""
    application = app_client.fastapi  # type: ignore[attr-defined]
    factory = application.state.session_factory
    async with factory() as session:
        report = await run_finance_notifications(session, sender, application.state.settings)
        await session.commit()
    return report


def reference_of(order_id: str) -> str:
    with psycopg.connect(ADMIN_DSN) as admin:
        row = admin.execute(
            'SELECT reference_code FROM "order" WHERE id = %s', (order_id,)
        ).fetchone()
    assert row is not None
    return str(row[0])


def stamps_of(order_id: str) -> tuple[datetime.datetime | None, datetime.datetime | None]:
    with psycopg.connect(ADMIN_DSN) as admin:
        row = admin.execute(
            'SELECT urgent_notified_at, escalated_at FROM "order" WHERE id = %s', (order_id,)
        ).fetchone()
    assert row is not None
    return row[0], row[1]


def backdate(order_id: str, hours: float) -> None:
    """Age an order by moving both clocks the job reads.

    `coalesce(payment_proof.uploaded_at, order.created_at)` is the waiting clock the queue
    displays and the escalation measures, so moving only one of the two would leave the job
    reading a value the queue disagrees with.
    """
    with psycopg.connect(ADMIN_DSN) as admin:
        admin.execute(
            'UPDATE "order" SET created_at = now() - make_interval(hours => %s) WHERE id = %s',
            (hours, order_id),
        )
        admin.execute(
            "UPDATE payment_proof SET uploaded_at = now() - make_interval(hours => %s)"
            " WHERE order_id = %s",
            (hours, order_id),
        )
        admin.commit()


def ensure_point_value(currency: str, minor_per_point: int = 1) -> None:
    """`F-EVT-11` blocks publishing a currency with no `point_value` row.

    The migration seeds CAD only and other files rewrite this table and commit, so a test
    that needs THB must establish it rather than assume the run order that happened to
    provide it — see `test_points_config.py::cad_only`.
    """
    with psycopg.connect(ADMIN_DSN) as admin:
        admin.execute(
            "INSERT INTO point_value (currency, minor_per_point, updated_at)"
            " VALUES (%s::currency, %s, now()) ON CONFLICT (currency) DO NOTHING",
            (currency, minor_per_point),
        )
        admin.commit()


def to_(sender: Recorder, address: str) -> list[EmailMessage]:
    return [message for message in sender.sent if message.to == address]


def audit_of(order_id: str, action: str) -> Any:
    with psycopg.connect(ADMIN_DSN) as admin:
        return admin.execute(
            "SELECT source, after FROM audit_log WHERE entity_id = %s AND action = %s",
            (order_id, action),
        ).fetchall()


class TestTheDigest:
    async def test_it_reaches_every_finance_officer_and_no_exec(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        _, order_id, _ = await pending_order(app_client, sign_up, starts_in_days=CALM_DAYS)
        first = sign_up(["finance_officer"])
        second = sign_up(["finance_officer"])
        organizer = sign_up(["exec"])

        sender = recorder()
        await run_pass(app_client, sender)

        reference = reference_of(order_id)
        for officer in (first, second):
            digests = [m for m in to_(sender, officer.email) if "finance queue" in m.subject]
            assert len(digests) == 1, f"{officer.email} got {len(digests)} digests"
            assert reference in digests[0].body
        # An exec who approves memberships has no business in the money pipeline (§10).
        assert to_(sender, organizer.email) == []

    async def test_it_lists_the_soonest_event_first(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        """The same order as the queue itself. A digest sorted differently from the screen
        it links to teaches the officer to distrust one of them."""
        _, far, _ = await pending_order(app_client, sign_up, starts_in_days=CALM_DAYS)
        _, near, _ = await pending_order(app_client, sign_up, starts_in_days=2)
        officer = sign_up(["finance_officer"])

        sender = recorder()
        await run_pass(app_client, sender)

        body = next(m for m in to_(sender, officer.email) if "finance queue" in m.subject).body
        assert body.index(reference_of(near)) < body.index(reference_of(far)), (
            "submitted second, but for the sooner event"
        )

    async def test_an_empty_queue_sends_nothing(
        self, app_client: httpx.AsyncClient, sign_up: Any, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """No pending orders, no mail.

        The queue is global and never empty in a shared test database, so the empty state is
        established at the seam rather than in the data. The property is "no rows, no mail" —
        an officer taught that the four-hourly digest usually says "0 pending" stops opening
        the one that does not.
        """
        officer = sign_up(["finance_officer"])

        async def nothing_pending(*_args: Any, **_kwargs: Any) -> list[Any]:
            return []

        monkeypatch.setattr(jobs, "_pending_rows", nothing_pending)
        sender = recorder()
        report = await run_pass(app_client, sender)

        assert report == jobs.FinanceNotificationReport(
            digests_sent=0, urgent_sent=0, escalations_sent=0
        )
        assert to_(sender, officer.email) == []

    async def test_it_totals_each_currency_separately(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        """Two currencies in one queue produce two lines and never a combined figure.

        There is no rate between them anywhere in this system, so a single "outstanding"
        number could only be produced by inventing one. `templates` totals through
        `sum_by_currency`, and `_pending_rows` hands it `Money` rather than an int precisely
        so the type refuses.
        """
        ensure_point_value("THB")
        _, cad_order, _ = await pending_order(app_client, sign_up, starts_in_days=CALM_DAYS)
        _, thb_order, _ = await pending_order(
            app_client,
            sign_up,
            starts_in_days=CALM_DAYS,
            currencies=["CAD", "THB"],
            currency="THB",
            price=45000,
        )
        officer = sign_up(["finance_officer"])

        sender = recorder()
        await run_pass(app_client, sender)

        body = next(m for m in to_(sender, officer.email) if "finance queue" in m.subject).body
        assert reference_of(cad_order) in body
        assert reference_of(thb_order) in body
        totals = body.split("Outstanding, per currency:")[1]
        assert " CAD" in totals and " THB" in totals


class TestTheUrgentNotice:
    async def test_an_order_for_a_soon_event_is_notified_once(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        _, order_id, _ = await pending_order(app_client, sign_up, starts_in_days=URGENT_DAYS)
        officer = sign_up(["finance_officer"])
        reference = reference_of(order_id)

        sender = recorder()
        await run_pass(app_client, sender)
        notices = [m for m in to_(sender, officer.email) if m.subject.startswith("Urgent")]
        assert len(notices) == 1
        assert reference in notices[0].body

        urgent_at, _ = stamps_of(order_id)
        assert urgent_at is not None, "the stamp is what makes it once"

        # The second pass is the whole point of the column: nothing changed, so nothing
        # is sent. A nudge that repeats every tick is a nudge that stops being read.
        again = recorder()
        await run_pass(app_client, again)
        assert [m for m in to_(again, officer.email) if m.subject.startswith("Urgent")] == []
        assert stamps_of(order_id)[0] == urgent_at

    async def test_a_calm_order_gets_no_notice(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        _, order_id, _ = await pending_order(app_client, sign_up, starts_in_days=CALM_DAYS)
        officer = sign_up(["finance_officer"])

        sender = recorder()
        await run_pass(app_client, sender)

        reference = reference_of(order_id)
        urgent = [m for m in to_(sender, officer.email) if m.subject.startswith("Urgent")]
        assert all(reference not in m.body for m in urgent)
        assert stamps_of(order_id)[0] is None

    async def test_the_stamp_records_who_heard_about_it(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        # F-AUD-02: actor, action, entity, after, and a `source` from the closed vocabulary.
        # A job that writes 'api' or 'pg_cron' fails the migration's CHECK.
        _, order_id, _ = await pending_order(app_client, sign_up, starts_in_days=URGENT_DAYS)
        sign_up(["finance_officer"])

        await run_pass(app_client, recorder())

        rows = audit_of(order_id, "order.urgent_notified")
        assert len(rows) == 1
        source, after = rows[0]
        assert source == "system"
        assert after["officers"] >= 1


class TestTheEscalation:
    async def test_an_order_waiting_over_36h_reaches_admin(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        _, order_id, _ = await pending_order(app_client, sign_up, starts_in_days=CALM_DAYS)
        backdate(order_id, hours=jobs.ESCALATION_HOURS + 2)
        admin = sign_up(["admin"])
        officer = sign_up(["finance_officer"])
        reference = reference_of(order_id)

        sender = recorder()
        await run_pass(app_client, sender)

        escalations = [m for m in to_(sender, admin.email) if m.subject.startswith("Escalation")]
        assert len(escalations) == 1
        assert reference in escalations[0].body
        assert stamps_of(order_id)[1] is not None

        # Addressed to Admin because the thing being reported is that finance has not acted.
        # A finance officer still gets their digest; they do not get the escalation.
        assert [m for m in to_(sender, officer.email) if m.subject.startswith("Escalation")] == []

    async def test_it_fires_once(self, app_client: httpx.AsyncClient, sign_up: Any) -> None:
        _, order_id, _ = await pending_order(app_client, sign_up, starts_in_days=CALM_DAYS)
        backdate(order_id, hours=jobs.ESCALATION_HOURS + 2)
        admin = sign_up(["admin"])
        reference = reference_of(order_id)

        await run_pass(app_client, recorder())
        escalated_at = stamps_of(order_id)[1]

        again = recorder()
        await run_pass(app_client, again)
        repeats = [
            m
            for m in to_(again, admin.email)
            if m.subject.startswith("Escalation") and reference in m.body
        ]
        assert repeats == []
        assert stamps_of(order_id)[1] == escalated_at

    async def test_a_fresh_order_is_not_escalated(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        _, order_id, _ = await pending_order(app_client, sign_up, starts_in_days=CALM_DAYS)
        admin = sign_up(["admin"])
        reference = reference_of(order_id)

        sender = recorder()
        await run_pass(app_client, sender)

        assert stamps_of(order_id)[1] is None
        named = [m for m in to_(sender, admin.email) if reference in m.body]
        assert named == [], "36 hours have not passed"

    async def test_the_escalation_is_audited_as_system(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        _, order_id, _ = await pending_order(app_client, sign_up, starts_in_days=CALM_DAYS)
        backdate(order_id, hours=jobs.ESCALATION_HOURS + 2)
        sign_up(["admin"])

        await run_pass(app_client, recorder())

        rows = audit_of(order_id, "order.escalated")
        assert len(rows) == 1
        source, after = rows[0]
        assert source == "system"
        assert after["waiting_hours"] >= jobs.ESCALATION_HOURS
