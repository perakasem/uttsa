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
from dataclasses import dataclass

from api.domain.money import Money, sum_by_currency
from api.email import EmailMessage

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


# --------------------------------------------------------------------------------------
# Chunk 5: the finance verification queue (F-PAY-05..09, F-TKT-01)
# --------------------------------------------------------------------------------------


def payment_confirmed_holder(
    to: str,
    name: str | None,
    event_title: str,
    starts_at: datetime.datetime,
    ticket_url: str,
    privacy_notice_url: str,
) -> EmailMessage:
    """F-TKT-01: one email per holder, carrying their own ticket — not the buyer's.

    **Email is the primary delivery channel**, because issuance is asynchronous and the
    holder is not on the site when it happens. They may not even have an account: an
    unlinked guest gets this message and nothing else, which is the single exception
    `F-GST-11` carves out of "unlinked guests are never a comms audience".

    `name` is optional for the same reason `event_cancelled` allows it — a guest the buyer
    named only by email has no name to greet.

    The QR lives behind `ticket_url` rather than in the body. A pasted token is a
    credential in a mail client's search index, and the link is what chunk 6 replaces with
    a PDF and a Wallet pass without rewriting this message.
    """
    greeting = f"Hi {name},\n\n" if name else "Hello,\n\n"
    return EmailMessage(
        to=to,
        subject=f"Your ticket for {event_title}",
        body=(
            f"{greeting}"
            f"You have a ticket for {event_title} on {starts_at.date().isoformat()}.\n\n"
            f"Your ticket and its QR code: {ticket_url}\n\n"
            "Show the QR code at the door. It is yours alone and works only at this "
            "event.\n\n"
            "If you cannot open the link on the night, bring photo ID — an exec can find "
            "you by name.\n" + _footer(privacy_notice_url)
        ),
    )


def payment_confirmed_buyer(
    to: str,
    name: str,
    event_title: str,
    reference_code: str,
    amount_paid: Money,
    ticket_count: int,
    points_deducted: int,
    privacy_notice_url: str,
) -> EmailMessage:
    """F-PAY-05: the officer matched the payment. The buyer's receipt, not a ticket.

    Says where the other tickets went without naming the guests. The buyer already knows
    who they invited, and repeating a guest's address back into a third mailbox spreads
    third-party PII for no benefit (`F-GST-11`).
    """
    others = ticket_count - 1
    distribution = (
        f"{ticket_count} tickets were issued. Each holder has been emailed their own.\n"
        if others > 0
        else "Your ticket has been emailed to you.\n"
    )
    spent = f"Points used: {points_deducted}\n" if points_deducted else ""
    return EmailMessage(
        to=to,
        subject=f"Payment confirmed: {event_title} — {reference_code}",
        body=(
            f"Hi {name},\n\n"
            f"We have matched your payment for {event_title} against our account. Your "
            "registration is confirmed.\n\n"
            f"Reference code: {reference_code}\n"
            f"Amount paid: {_money(amount_paid)}\n"
            f"{spent}"
            f"\n{distribution}"
            "\nIf a ticket has not arrived, check the spam folder first, then reply to "
            "this email.\n" + _footer(privacy_notice_url)
        ),
    )


def payment_rejected(
    to: str,
    name: str,
    event_title: str,
    reference_code: str,
    reason: str,
    privacy_notice_url: str,
) -> EmailMessage:
    """F-PAY-05: the officer could not find the payment. The seats are gone.

    The reason is the whole message. A member who is told only "rejected" cannot tell a
    typo in the reference code from a transfer that never left their bank, and the seats
    have already been released either way.

    Quotes no amount, for the same reason `hold_expired` does not: the order is over, and
    naming a figure invites them to send it again into the same gap.
    """
    return EmailMessage(
        to=to,
        subject=f"We could not confirm your payment for {event_title}",
        body=(
            f"Hi {name},\n\n"
            f"A finance officer reviewed your registration ({reference_code}) for "
            f"{event_title} and could not confirm the payment.\n\n"
            f"Reason: {reason}\n\n"
            "The seats have been released and nothing has been charged. Any points or "
            "discount code you used are back on your account.\n\n"
            "If you believe the payment did go through, reply to this email with the date "
            "and the last four digits of the account it came from, and we will look "
            "again.\n" + _footer(privacy_notice_url)
        ),
    )


def proof_requested(
    to: str,
    name: str,
    event_title: str,
    reference_code: str,
    reason: str,
    upload_url: str,
    privacy_notice_url: str,
) -> EmailMessage:
    """F-PAY-06: the officer needs a better screenshot. **The seats are still held.**

    Saying so is the point of the message. This is the one finance outcome that changes
    nothing about the order, and a member who reads it as a rejection will either register
    a second time or give up on a seat that is still theirs.
    """
    return EmailMessage(
        to=to,
        subject=f"We need another look at your payment for {event_title}",
        body=(
            f"Hi {name},\n\n"
            f"A finance officer looked at the payment proof for your registration "
            f"({reference_code}) and needs a clearer one.\n\n"
            f"What we need: {reason}\n\n"
            "**Your seats are still held** and your registration is unchanged. Nothing "
            "expires while we wait.\n\n"
            f"Upload another screenshot here: {upload_url}\n" + _footer(privacy_notice_url)
        ),
    )


@dataclass(frozen=True)
class PendingVerification:
    """One row of the finance queue, as the digest and the escalation render it.

    Carries `amount_due` as a `Money` rather than a number so the templates below cannot
    accidentally add two currencies together — the type refuses.
    """

    reference_code: str
    buyer_name: str
    event_title: str
    starts_at: datetime.datetime
    amount_due: Money
    waiting_hours: int
    urgent: bool


def _queue_lines(pending: list[PendingVerification]) -> str:
    return "\n".join(
        f"  {'[URGENT] ' if row.urgent else ''}{row.reference_code}  "
        f"{row.event_title} ({row.starts_at.date().isoformat()})  "
        f"{row.buyer_name}  {_money(row.amount_due)}  waiting {row.waiting_hours}h"
        for row in pending
    )


def _totals_per_currency(pending: list[PendingVerification]) -> str:
    """Per-currency subtotals, and **never** a combined figure (§6.2, `F-ANL-05`).

    There is no rate between CAD and THB anywhere in this system, so a single "total
    outstanding" could only be produced by inventing one. Each currency is its own line and
    they are not added together — `sum_by_currency` is what makes that structural rather
    than a habit.
    """
    totals = sum_by_currency(row.amount_due for row in pending)
    return "\n".join(f"  {_money(total)}" for total in totals.values())


def finance_digest(
    to: str,
    name: str,
    pending: list[PendingVerification],
    queue_url: str,
    privacy_notice_url: str,
) -> EmailMessage:
    """F-PAY-08: the recurring nudge. Finance is nudged, not trusted to poll.

    Ordered by **event start**, ascending, the same as the queue itself — the event
    tomorrow outranks the order submitted first, and a digest sorted differently from the
    screen it links to teaches the officer to distrust one of them.
    """
    urgent_count = sum(1 for row in pending if row.urgent)
    headline = f"{len(pending)} registration(s) awaiting verification"
    if urgent_count:
        headline += f", {urgent_count} of them urgent"
    return EmailMessage(
        to=to,
        subject=f"UTTSA finance queue: {headline}",
        body=(
            f"Hi {name},\n\n"
            f"{headline}. Soonest event first:\n\n"
            f"{_queue_lines(pending)}\n\n"
            "Outstanding, per currency:\n"
            f"{_totals_per_currency(pending)}\n\n"
            f"Work the queue here: {queue_url}\n\n"
            "An order marked URGENT is for an event starting within 48 hours. Those "
            "members may reach the door before their ticket does.\n" + _footer(privacy_notice_url)
        ),
    )


def urgent_verification(
    to: str,
    name: str,
    pending: PendingVerification,
    queue_url: str,
    privacy_notice_url: str,
) -> EmailMessage:
    """F-PAY-08: an immediate, separate message — not a line in the next digest.

    The digest runs on a cadence; an event 40 hours out does not. This is sent once per
    order, which is what `order.urgent_notified_at` is for.
    """
    return EmailMessage(
        to=to,
        subject=f"Urgent verification: {pending.event_title} — {pending.reference_code}",
        body=(
            f"Hi {name},\n\n"
            f"A registration is waiting on verification for {pending.event_title}, which "
            f"starts on {pending.starts_at.date().isoformat()} — within 48 hours.\n\n"
            f"Reference code: {pending.reference_code}\n"
            f"Buyer: {pending.buyer_name}\n"
            f"Amount due: {_money(pending.amount_due)}\n\n"
            f"Verify it here: {queue_url}\n\n"
            "If this is not confirmed before doors, the member arrives without a ticket "
            "and has to be found by name at check-in.\n" + _footer(privacy_notice_url)
        ),
    )


def verification_escalated(
    to: str,
    name: str,
    pending: list[PendingVerification],
    queue_url: str,
    privacy_notice_url: str,
) -> EmailMessage:
    """F-PAY-08: the daily escalation to Admin for anything older than 36 hours.

    Addressed to Admin rather than to finance because the thing being reported is that
    finance has not acted. §14 names a single finance officer as a pipeline risk; this is
    the message that makes the stall visible to somebody who can add a second one.
    """
    return EmailMessage(
        to=to,
        subject=f"Escalation: {len(pending)} registration(s) unverified for over 36 hours",
        body=(
            f"Hi {name},\n\n"
            f"{len(pending)} registration(s) have been waiting on finance verification for "
            "more than 36 hours:\n\n"
            f"{_queue_lines(pending)}\n\n"
            "Outstanding, per currency:\n"
            f"{_totals_per_currency(pending)}\n\n"
            f"The queue is here: {queue_url}\n\n"
            "Members in this list have paid and are holding seats without tickets. If the "
            "finance officers are unavailable, an admin can verify these directly.\n"
            + _footer(privacy_notice_url)
        ),
    )
