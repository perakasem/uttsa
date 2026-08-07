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
from api.domain.money import Money

SIGN_OFF = "— UTTSA"


def _money(amount: Money) -> str:
    """Render an amount **always** with its currency code (PRD §6.2).

    "Any view rendering a money figure without a currency label is a bug." An email saying
    "you owe 45000" is that bug in the one place a member acts on it, and the two currencies
    differ by two orders of magnitude, so the mistake is not a small one.
    """
    return f"{amount.minor / 100:.2f} {amount.currency.value}"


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


def waitlist_seat_offered(
    to: str,
    name: str,
    event_title: str,
    starts_at: datetime.datetime,
    claim_expires_at: datetime.datetime,
    claim_url: str,
    privacy_notice_url: str,
) -> EmailMessage:
    """F-EVT-05. A seat came free and this member is next in the queue.

    The deadline is stated plainly and in the subject line: the window is short, the offer
    passes to the next person when it lapses, and a member who missed it because the email
    was vague has a real complaint.

    No price. `F-EVT-05` recomputes price, points, and discount at claim time, so quoting
    anything here would be quoting a number that may not survive the claim.
    """
    return EmailMessage(
        to=to,
        subject=f"A seat is available for {event_title} — claim it by "
        f"{claim_expires_at:%-d %b, %H:%M UTC}",
        body=(
            f"Hi {name},\n\n"
            f"A seat has come free for {event_title} on {starts_at.date().isoformat()}, "
            "and you are next on the waitlist.\n\n"
            f"The seat is held for you until {claim_expires_at:%-d %B %Y, %H:%M UTC}. "
            "After that it passes to the next person in the queue.\n\n"
            f"Claim it here: {claim_url}\n" + _footer(privacy_notice_url)
        ),
    )


def hold_expired(
    to: str,
    name: str,
    event_title: str,
    reference_code: str,
    privacy_notice_url: str,
) -> EmailMessage:
    """F-EVT-04. An `awaiting_payment` order held its seats for 24h and paid nothing.

    Deliberately quotes no amount. The order is gone and its seats are back in the pool;
    naming a figure the member no longer owes invites them to pay it.
    """
    return EmailMessage(
        to=to,
        subject=f"Your registration for {event_title} has expired",
        body=(
            f"Hi {name},\n\n"
            f"Your registration ({reference_code}) for {event_title} was held for 24 hours "
            "awaiting payment. No payment was received, so the seats have been released.\n\n"
            "Nothing has been charged and no points have been used. If you still want to "
            "come, you are welcome to register again while seats remain.\n"
            + _footer(privacy_notice_url)
        ),
    )


def event_cancelled(
    to: str,
    name: str | None,
    event_title: str,
    starts_at: datetime.datetime,
    reason: str | None,
    privacy_notice_url: str,
) -> EmailMessage:
    """F-EVT-06. Sent to every **ticket holder**, not just the buyer.

    `name` is optional because a bearer ticket has no holder — the notice goes to the buyer,
    who may be greeted generically. Nothing in this message names a money figure: a refund
    is per currency (§6.2) and the finance officer owns that conversation (`F-PAY-10`).
    """
    greeting = f"Hi {name},\n\n" if name else "Hello,\n\n"
    because = f"Reason given: {reason}\n\n" if reason else ""
    return EmailMessage(
        to=to,
        subject=f"Cancelled: {event_title}",
        body=(
            f"{greeting}"
            f"{event_title}, scheduled for {starts_at.date().isoformat()}, has been "
            "cancelled and your ticket is no longer valid.\n\n"
            f"{because}"
            "If you paid for this ticket, the finance team will be in touch about a "
            "refund. You do not need to do anything.\n" + _footer(privacy_notice_url)
        ),
    )


def registration_received(
    to: str,
    name: str,
    event_title: str,
    reference_code: str,
    amount_due: Money,
    payment_instructions: str,
    hold_expires_at: datetime.datetime,
    privacy_notice_url: str,
    warning: str | None = None,
) -> EmailMessage:
    """F-PAY-04 step 5: the order exists, the seats are held, and the member owes money.

    The reference code is the join key the finance officer searches the bank by (`D2`), so
    it is stated twice — once to read and once to paste. The instructions are the ones for
    **this order's currency** and no other; the caller has already picked the single row.

    Deliberately quotes the hold deadline. A member who does not know the seats lapse in 24
    hours is a member who pays on day three and finds their order expired.
    """
    caution = f"\n{warning}\n" if warning else ""
    return EmailMessage(
        to=to,
        subject=f"Registration received: {event_title} — {reference_code}",
        body=(
            f"Hi {name},\n\n"
            f"Your registration for {event_title} is confirmed and your seats are held.\n\n"
            f"Amount due: {_money(amount_due)}\n"
            f"Reference code: {reference_code}\n\n"
            "How to pay:\n"
            f"{payment_instructions}\n\n"
            f"Put {reference_code} in the message or memo field of the transfer. It is how "
            "we match your payment to your registration.\n\n"
            f"Your seats are held until {hold_expires_at.strftime('%Y-%m-%d %H:%M UTC')}. "
            "If we have not received payment by then, the seats are released and you would "
            "need to register again.\n"
            f"{caution}\n"
            "Once a finance officer has confirmed the payment against our account, your "
            "tickets are emailed to each ticket holder. This can take up to 48 hours.\n"
            + _footer(privacy_notice_url)
        ),
    )
