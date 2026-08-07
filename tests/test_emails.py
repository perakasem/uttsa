"""The transactional email catalogue (F-COM-03, F-PRV-12).

Every template in scope for this chunk has a test asserting it fires from its trigger —
the trigger tests live next to the flows (test_applications, test_application_review,
test_membership). What this file asserts is the shape every one of them shares: the
privacy notice is linked, and none of them offers an unsubscribe.
"""

from __future__ import annotations

import datetime

import pytest

from api.domain.money import Currency, Money
from api.emails import templates

NOTICE = "https://uttsa.example/privacy"

MESSAGES = [
    templates.application_received("a@example.com", "Som", NOTICE),
    templates.application_approved(
        "a@example.com", "Som", "UT-2026-00042", datetime.date(2027, 8, 6), NOTICE
    ),
    templates.application_rejected("a@example.com", "Som", "Not eligible", NOTICE),
    templates.term_expiring(
        "a@example.com",
        "Som",
        datetime.date(2026, 8, 20),
        14,
        "https://uttsa.example/portal",
        NOTICE,
    ),
]


@pytest.mark.parametrize("message", MESSAGES, ids=lambda m: m.subject)
class TestEveryTemplate:
    def test_links_the_privacy_notice(self, message: object) -> None:
        assert NOTICE in message.body  # type: ignore[attr-defined]

    def test_is_addressed_and_subjected(self, message: object) -> None:
        assert message.to  # type: ignore[attr-defined]
        assert message.subject.strip()  # type: ignore[attr-defined]

    def test_offers_no_unsubscribe(self, message: object) -> None:
        """F-COM-03: transactional email is exempt from unsubscribe.

        Offering one here would either be a lie (we will still send it) or a way for
        someone to opt out of being told their own membership expired.
        """
        body = message.body.lower()  # type: ignore[attr-defined]
        assert "unsubscribe" not in body or "no unsubscribe link" in body


class TestContent:
    def test_approval_carries_the_id_and_the_expiry(self) -> None:
        message = templates.application_approved(
            "a@example.com", "Som", "UT-2026-00042", datetime.date(2027, 8, 6), NOTICE
        )
        assert "UT-2026-00042" in message.body
        assert "2027-08-06" in message.body

    def test_rejection_carries_the_reason_verbatim(self) -> None:
        message = templates.application_rejected(
            "a@example.com", "Som", "Not a student at a partner university", NOTICE
        )
        assert "Not a student at a partner university" in message.body

    def test_expiry_notice_carries_the_renewal_link_and_the_day_count(self) -> None:
        message = templates.term_expiring(
            "a@example.com",
            "Som",
            datetime.date(2026, 8, 20),
            14,
            "https://uttsa.example/portal",
            NOTICE,
        )
        assert "14 days" in message.subject
        assert "https://uttsa.example/portal" in message.body

    def test_no_template_mentions_a_membership_fee(self) -> None:
        # F-APP-05: immediate activation, no membership fee. A template that says
        # otherwise is the kind of thing nobody notices until a member asks where to pay.
        for message in MESSAGES:
            assert "pay" not in message.body.lower() or "nothing to pay" in message.body.lower()


# --------------------------------------------------------------------------------------
# Chunk 5: the finance verification queue (F-PAY-05..09, F-TKT-01)
# --------------------------------------------------------------------------------------

STARTS_AT = datetime.datetime(2026, 9, 1, 19, 0, tzinfo=datetime.UTC)


def _pending(
    reference: str = "UT-A1B2C3D4",
    minor: int = 4500,
    currency: Currency = Currency.CAD,
    *,
    waiting_hours: int = 5,
    urgent: bool = False,
) -> templates.PendingVerification:
    return templates.PendingVerification(
        reference_code=reference,
        buyer_name="Som Chai",
        event_title="Loy Krathong",
        starts_at=STARTS_AT,
        amount_due=Money(minor, currency),
        waiting_hours=waiting_hours,
        urgent=urgent,
    )


FINANCE_MESSAGES = [
    templates.payment_confirmed_holder(
        "h@example.com", "Guest", "Loy Krathong", STARTS_AT, "https://uttsa.example/t/abc", NOTICE
    ),
    templates.payment_confirmed_buyer(
        "b@example.com",
        "Som",
        "Loy Krathong",
        "UT-A1B2C3D4",
        Money(4500, Currency.CAD),
        3,
        0,
        NOTICE,
    ),
    templates.payment_rejected(
        "b@example.com", "Som", "Loy Krathong", "UT-A1B2C3D4", "No transfer found", NOTICE
    ),
    templates.proof_requested(
        "b@example.com",
        "Som",
        "Loy Krathong",
        "UT-A1B2C3D4",
        "The amount is cut off",
        "https://uttsa.example/orders/1",
        NOTICE,
    ),
    templates.finance_digest(
        "f@example.com", "Officer", [_pending()], "https://uttsa.example/finance", NOTICE
    ),
    templates.urgent_verification(
        "f@example.com", "Officer", _pending(urgent=True), "https://uttsa.example/finance", NOTICE
    ),
    templates.verification_escalated(
        "admin@example.com",
        "Admin",
        [_pending(waiting_hours=40)],
        "https://uttsa.example/finance",
        NOTICE,
    ),
]


@pytest.mark.parametrize("message", FINANCE_MESSAGES, ids=lambda m: m.subject)
class TestEveryFinanceTemplate:
    def test_links_the_privacy_notice(self, message: object) -> None:
        assert NOTICE in message.body  # type: ignore[attr-defined]

    def test_is_addressed_and_subjected(self, message: object) -> None:
        assert message.to  # type: ignore[attr-defined]
        assert message.subject.strip()  # type: ignore[attr-defined]

    def test_offers_no_unsubscribe(self, message: object) -> None:
        body = message.body.lower()  # type: ignore[attr-defined]
        assert "unsubscribe" not in body or "no unsubscribe link" in body

    def test_every_money_figure_carries_its_currency(self, message: object) -> None:
        """§6.2: a money figure without a currency label is a bug.

        CAD and THB differ by two orders of magnitude, so "45.00" alone is not merely
        ambiguous — it is off by a factor of thirty in the direction that matters.
        """
        body: str = message.body  # type: ignore[attr-defined]
        for line in body.splitlines():
            if "45.00" in line or "4500" in line:
                assert "CAD" in line or "THB" in line, line


class TestTheHolderEmail:
    def test_it_carries_a_link_rather_than_a_raw_token(self) -> None:
        # A pasted token is a bearer credential sitting in a mail client's search index.
        message = templates.payment_confirmed_holder(
            "h@example.com",
            "Guest",
            "Loy Krathong",
            STARTS_AT,
            "https://uttsa.example/t/abc",
            NOTICE,
        )
        assert "https://uttsa.example/t/abc" in message.body
        assert "eyJ" not in message.body, "a JWT must not be pasted into the body"

    def test_it_greets_a_guest_with_no_name(self) -> None:
        # An unlinked guest may be known only by the address the buyer typed.
        message = templates.payment_confirmed_holder(
            "h@example.com", None, "Loy Krathong", STARTS_AT, "https://uttsa.example/t/a", NOTICE
        )
        assert message.body.startswith("Hello,")
        assert "None" not in message.body

    def test_it_names_the_door_fallback(self) -> None:
        # F-CHK-05: issuance is asynchronous, so the door must not depend on the ticket.
        message = templates.payment_confirmed_holder(
            "h@example.com", "Guest", "Loy Krathong", STARTS_AT, "https://x/t/a", NOTICE
        )
        assert "ID" in message.body


class TestTheBuyerEmail:
    def test_it_does_not_repeat_a_guests_address_back(self) -> None:
        # F-GST-11: an unlinked guest is third-party PII. The buyer knows who they invited;
        # spreading the address into a third mailbox buys nothing.
        message = templates.payment_confirmed_buyer(
            "b@example.com",
            "Som",
            "Loy Krathong",
            "UT-A1B2C3D4",
            Money(4500, Currency.CAD),
            3,
            0,
            NOTICE,
        )
        assert "3 tickets were issued" in message.body
        # No address of any kind appears in the message the buyer reads.
        assert "@" not in message.body.split("How we handle")[0]

    def test_points_are_named_only_when_some_were_spent(self) -> None:
        spent = templates.payment_confirmed_buyer(
            "b@example.com", "Som", "E", "REF", Money(100, Currency.CAD), 1, 250, NOTICE
        )
        none_spent = templates.payment_confirmed_buyer(
            "b@example.com", "Som", "E", "REF", Money(100, Currency.CAD), 1, 0, NOTICE
        )
        assert "Points used: 250" in spent.body
        assert "Points used" not in none_spent.body


class TestTheRejectionAndTheProofRequest:
    def test_rejection_carries_the_reason_verbatim(self) -> None:
        message = templates.payment_rejected(
            "b@example.com", "Som", "E", "REF", "The reference code did not match", NOTICE
        )
        assert "The reference code did not match" in message.body

    def test_rejection_says_the_points_and_code_came_back(self) -> None:
        message = templates.payment_rejected("b@example.com", "Som", "E", "REF", "x", NOTICE)
        assert "back on your account" in message.body

    def test_a_proof_request_says_the_seats_are_still_held(self) -> None:
        """The one finance outcome that changes nothing about the order.

        A member who reads this as a rejection either registers a second time — and hits
        index 9a — or gives up a seat that is still theirs.
        """
        message = templates.proof_requested(
            "b@example.com", "Som", "E", "REF", "too blurry", "https://x/up", NOTICE
        )
        assert "still held" in message.body
        assert "https://x/up" in message.body

    def test_a_proof_request_does_not_read_as_a_rejection(self) -> None:
        message = templates.proof_requested(
            "b@example.com", "Som", "E", "REF", "too blurry", "https://x/up", NOTICE
        )
        assert "released" not in message.body.lower()
        assert "expired" not in message.body.lower()


@pytest.mark.currency
class TestTheDigestNeverCombinesCurrencies:
    """The gate line, in the one place a total is tempting.

    There is no rate between CAD and THB anywhere in this system, so a single "total
    outstanding" could only be produced by inventing one.
    """

    def _mixed(self) -> list[templates.PendingVerification]:
        return [
            _pending("UT-CAD00001", 4500, Currency.CAD),
            _pending("UT-CAD00002", 2000, Currency.CAD),
            _pending("UT-THB00001", 150000, Currency.THB, urgent=True),
        ]

    def test_each_currency_gets_its_own_line(self) -> None:
        message = templates.finance_digest(
            "f@example.com", "Officer", self._mixed(), "https://x/finance", NOTICE
        )
        # 45.00 + 20.00 CAD, and 1500.00 THB standing alone.
        assert "65.00 CAD" in message.body
        assert "1500.00 THB" in message.body

    def test_no_line_carries_a_combined_figure(self) -> None:
        message = templates.finance_digest(
            "f@example.com", "Officer", self._mixed(), "https://x/finance", NOTICE
        )
        # 6500 + 150000 minor = 1565.00, the number a naive sum would print.
        assert "1565.00" not in message.body

    def test_a_single_currency_queue_still_labels_it(self) -> None:
        message = templates.finance_digest(
            "f@example.com", "Officer", [_pending()], "https://x/finance", NOTICE
        )
        assert "45.00 CAD" in message.body


class TestTheNudges:
    def test_the_digest_counts_the_urgent_ones_in_the_subject(self) -> None:
        rows = [_pending("A"), _pending("B", urgent=True), _pending("C", urgent=True)]
        message = templates.finance_digest(
            "f@example.com", "Officer", rows, "https://x/finance", NOTICE
        )
        assert "3 registration(s)" in message.subject
        assert "2 of them urgent" in message.subject

    def test_the_digest_marks_urgent_rows_in_the_body(self) -> None:
        rows = [_pending("CALM"), _pending("SOON", urgent=True)]
        message = templates.finance_digest(
            "f@example.com", "Officer", rows, "https://x/finance", NOTICE
        )
        soon = next(line for line in message.body.splitlines() if "SOON" in line)
        calm = next(line for line in message.body.splitlines() if "CALM" in line)
        assert "[URGENT]" in soon
        assert "[URGENT]" not in calm

    def test_the_urgent_notice_is_about_one_order(self) -> None:
        # F-PAY-08: an immediate, separate message — not a line in the next digest.
        message = templates.urgent_verification(
            "f@example.com", "Officer", _pending("UT-SOON1", urgent=True), "https://x", NOTICE
        )
        assert "UT-SOON1" in message.subject
        assert "48 hours" in message.body

    def test_the_escalation_says_how_long_and_to_whom(self) -> None:
        rows = [_pending("UT-STALE1", waiting_hours=40), _pending("UT-STALE2", waiting_hours=52)]
        message = templates.verification_escalated(
            "admin@example.com", "Admin", rows, "https://x/finance", NOTICE
        )
        assert "36 hours" in message.body
        assert "2 registration(s)" in message.subject
        assert "waiting 40h" in message.body
        assert "an admin can verify these directly" in message.body

    def test_the_queue_lines_lead_with_the_reference_code(self) -> None:
        # It is the join key the officer searches the bank by (D2).
        message = templates.finance_digest(
            "f@example.com", "Officer", [_pending("UT-FINDME")], "https://x", NOTICE
        )
        line = next(line for line in message.body.splitlines() if "UT-FINDME" in line)
        assert line.strip().startswith("UT-FINDME")
