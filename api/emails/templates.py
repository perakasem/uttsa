"""Transactional email templates (`F-COM` catalogue).

Chunk 2 owns four of them: application received, approved, rejected, and term expiring.
Each is a pure function returning an `EmailMessage`, so a test can assert what a trigger
produces without a provider in the loop.

**These are transactional and therefore exempt from unsubscribe** (`F-COM-03`). Nothing in
this module may be sent to an audience — an audience is a comms blast (`F-COM-01`), it has
different consent, and unlinked guests are excluded from every one of them.

Every message links the versioned privacy notice (`F-PRV-12`).
"""

from __future__ import annotations

import datetime

from api.email import EmailMessage

SIGN_OFF = "— UTTSA"


def _footer(privacy_notice_url: str) -> str:
    return (
        f"\n{SIGN_OFF}\n\n"
        f"How we handle your information: {privacy_notice_url}\n"
        "You are receiving this because it concerns your own account or order. "
        "Messages of this kind are not marketing and have no unsubscribe link.\n"
    )


def application_received(to: str, name: str, privacy_notice_url: str) -> EmailMessage:
    """F-APP-01."""
    return EmailMessage(
        to=to,
        subject="We received your UTTSA membership application",
        body=(
            f"Hi {name},\n\n"
            "Thanks for applying for UTTSA membership. Your application is with the exec "
            "team; you will hear from us once it has been reviewed.\n\n"
            "You can check its status any time by signing in to the portal.\n"
            + _footer(privacy_notice_url)
        ),
    )


def application_approved(
    to: str,
    name: str,
    membership_id: str,
    term_expiry: datetime.date,
    privacy_notice_url: str,
) -> EmailMessage:
    """F-APP-05. There is no membership fee — activation is immediate."""
    return EmailMessage(
        to=to,
        subject="Welcome to UTTSA — your membership is active",
        body=(
            f"Hi {name},\n\n"
            "Your membership application has been approved and your membership is active now.\n\n"
            f"Membership ID: {membership_id}\n"
            f"Valid until:   {term_expiry.isoformat()}\n\n"
            "Sign in to the portal for your digital member card. The card shows a QR code "
            "that refreshes every few minutes, so screenshots of it stop working — open "
            "the portal when you need to show it.\n" + _footer(privacy_notice_url)
        ),
    )


def application_rejected(to: str, name: str, reason: str, privacy_notice_url: str) -> EmailMessage:
    """F-APP-06. The reason travels with the decision; the portal shows the same text."""
    return EmailMessage(
        to=to,
        subject="Your UTTSA membership application",
        body=(
            f"Hi {name},\n\n"
            "Your membership application was not approved.\n\n"
            f"Reason: {reason}\n\n"
            "If you think this was a mistake, reply to this email and an exec will take "
            "another look.\n" + _footer(privacy_notice_url)
        ),
    )


def term_expiring(
    to: str,
    name: str,
    term_expiry: datetime.date,
    days_remaining: int,
    renew_url: str,
    privacy_notice_url: str,
) -> EmailMessage:
    """F-MEM-05. Renewal extends the term without re-applying and without a payment."""
    return EmailMessage(
        to=to,
        subject=f"Your UTTSA membership expires in {days_remaining} days",
        body=(
            f"Hi {name},\n\n"
            f"Your membership expires on {term_expiry.isoformat()}.\n\n"
            "Renewing takes one click, keeps your membership ID, and costs nothing: you "
            "do not need to apply again:\n"
            f"{renew_url}\n\n"
            "If your membership lapses you keep your account and your points; the portal "
            "becomes read-only until you renew.\n" + _footer(privacy_notice_url)
        ),
    )
