"""Scheduled membership maintenance (F-MEM-05, PRD §13.2).

Two transitions, one owner. Expiring a term is pure SQL and could have been a pg_cron
function; sending the 14-day notice cannot, because pg_cron has no email. Splitting them
across two schedulers would give the same fact two writers that can disagree — one having
run and the other not — so both live here and run in one pass.

This runs as `app`: expiring a membership and sending a notice are both things the
application is allowed to do. Nothing here needs `DATABASE_ADMIN_URL`; the account purge
(which deletes `auth.users` rows) is the job that does, and it is deliberately separate.

Correctness does not depend on this having run. `effective_status()` derives expiry from
`term_expiry` on every read, so a missed night costs a stale flag and a late email, never
an authorization decision (F-MEM-05).
"""

from __future__ import annotations

import datetime
from dataclasses import dataclass

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from api.audit import Actor, write_audit
from api.config import Settings
from api.email import EmailSender
from api.emails import templates


@dataclass(frozen=True)
class MaintenanceReport:
    expired: int
    notices_sent: int


async def run_membership_maintenance(
    session: AsyncSession,
    sender: EmailSender,
    settings: Settings,
    today: datetime.date | None = None,
) -> MaintenanceReport:
    today = today or datetime.date.today()
    system = Actor.system("membership-maintenance")

    # 1. Terms that have ended. `status = 'active'` keeps this off suspended members: a
    #    suspension is an exec's decision and expiry must not quietly overwrite it.
    expired = (
        await session.execute(
            text(
                "UPDATE member SET status = 'expired'"
                " WHERE term_expiry < :today AND status = 'active'"
                " RETURNING user_id, membership_id, term_expiry"
            ),
            {"today": today},
        )
    ).all()

    for user_id, membership_id, term_expiry in expired:
        await write_audit(
            session,
            system,
            action="membership.expired",
            entity_type="member",
            entity_id=user_id,
            before={"status": "active"},
            after={
                "status": "expired",
                "membership_id": membership_id,
                "term_expiry": term_expiry.isoformat(),
            },
            source="system",
        )

    # 2. The 14-day notice. `expiry_notice_sent_at IS NULL` is what makes it fire once;
    #    renewal clears the stamp so next year's notice is sent again.
    horizon = today + datetime.timedelta(days=settings.expiry_notice_days)
    due = (
        await session.execute(
            text(
                "SELECT m.user_id, m.term_expiry, u.email,"
                "       coalesce(u.preferred_name, u.name_en)"
                "  FROM member m JOIN users u ON u.id = m.user_id"
                " WHERE m.expiry_notice_sent_at IS NULL"
                "   AND m.term_expiry >= :today AND m.term_expiry <= :horizon"
                "   AND m.status = 'active'"
            ),
            {"today": today, "horizon": horizon},
        )
    ).all()

    renew_url = f"{settings.web_base_url.rstrip('/')}/portal"
    for user_id, term_expiry, email, name in due:
        await sender.send(
            templates.term_expiring(
                to=email,
                name=name,
                term_expiry=term_expiry,
                days_remaining=(term_expiry - today).days,
                renew_url=renew_url,
                privacy_notice_url=settings.privacy_notice_url,
            )
        )
        # Stamped after the send, so a provider outage means a retry tomorrow rather than
        # a member who silently never hears that their membership is about to lapse.
        await session.execute(
            text("UPDATE member SET expiry_notice_sent_at = now() WHERE user_id = :id"),
            {"id": user_id},
        )

    return MaintenanceReport(expired=len(expired), notices_sent=len(due))
