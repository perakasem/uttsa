"""Membership terms, renewal, and the id format (F-APP-05, F-MEM-01, F-MEM-05).

Pure functions over dates. No I/O, no session, no clock of their own — `today` is always a
parameter, because a rule that reads the clock cannot be tested at the boundary it exists
to defend.

The term is a rolling 12 months from approval (configurable). There is no academic-year
special case: the club approves year-round, and a July approval that expires in six weeks
is a support ticket, not a policy.
"""

from __future__ import annotations

import datetime

from api.db.models import MemberStatus

MEMBERSHIP_ID_PREFIX = "UT"


def _add_months(start: datetime.date, months: int) -> datetime.date:
    """Calendar-month arithmetic, clamped to the end of the target month.

    31 Jan + 1 month is 28 Feb, not 3 March. `timedelta(days=365)` would be simpler and
    would quietly drift a day every leap year.
    """
    total = start.month - 1 + months
    year = start.year + total // 12
    month = total % 12 + 1
    last_day = (
        datetime.date(year + (month // 12), month % 12 + 1, 1) - datetime.timedelta(days=1)
    ).day
    return datetime.date(year, month, min(start.day, last_day))


def term_expiry_for(join_date: datetime.date, months: int) -> datetime.date:
    """The expiry of a term starting on `join_date` (F-APP-05)."""
    return _add_months(join_date, months)


def renewal_expiry(
    current_expiry: datetime.date, today: datetime.date, months: int
) -> datetime.date:
    """The new expiry after a renewal (F-MEM-05).

    Extends from the *current expiry* so renewing early costs nothing — a member who
    renews 30 days out keeps those 30 days. A lapsed term extends from today instead;
    back-dating into the past would produce a renewal that expires immediately.
    """
    anchor = max(current_expiry, today)
    return _add_months(anchor, months)


def can_renew(term_expiry: datetime.date, today: datetime.date, window_days: int) -> bool:
    """Renewal opens `window_days` before expiry and never closes (F-MEM-05).

    An expired member may still renew: expiry makes the portal read-only, it does not
    delete the membership.
    """
    return today >= term_expiry - datetime.timedelta(days=window_days)


def effective_status(
    stored: MemberStatus, term_expiry: datetime.date, today: datetime.date
) -> MemberStatus:
    """What the member's status actually is, right now.

    `member.status` is flipped to `expired` by a nightly job. This is the belt to that
    job's braces: a term that ended at midnight is over whether or not the job has run,
    and no authorization decision should wait for a cron tick. `suspended` is never
    softened — it is a deliberate act by an exec and outranks the calendar.
    """
    if stored is MemberStatus.SUSPENDED:
        return MemberStatus.SUSPENDED
    if term_expiry < today:
        return MemberStatus.EXPIRED
    return MemberStatus.ACTIVE


def format_membership_id(year: int, sequence: int) -> str:
    """`UT-2026-00042`. The sequence comes from Postgres, never from `max() + 1`."""
    return f"{MEMBERSHIP_ID_PREFIX}-{year:04d}-{sequence:05d}"
