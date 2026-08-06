"""The transactional email catalogue (F-COM-03, F-PRV-12).

Every template in scope for this chunk has a test asserting it fires from its trigger —
the trigger tests live next to the flows (test_applications, test_application_review,
test_membership). What this file asserts is the shape every one of them shares: the
privacy notice is linked, and none of them offers an unsubscribe.
"""

from __future__ import annotations

import datetime

import pytest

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
