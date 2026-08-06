"""Membership term maths (F-APP-05, F-MEM-05). Pure — no database, no clock."""

from __future__ import annotations

import datetime

import pytest

from api.db.models import MemberStatus
from api.domain.membership import (
    can_renew,
    effective_status,
    format_membership_id,
    renewal_expiry,
    term_expiry_for,
)

D = datetime.date


class TestTermExpiry:
    def test_twelve_months_from_join_date(self) -> None:
        assert term_expiry_for(D(2026, 8, 6), 12) == D(2027, 8, 6)

    def test_end_of_month_clamps_rather_than_overflowing(self) -> None:
        # 31 Jan + 1 month is 28 Feb. Not 3 March.
        assert term_expiry_for(D(2026, 1, 31), 1) == D(2026, 2, 28)

    def test_leap_day_clamps_to_the_28th(self) -> None:
        assert term_expiry_for(D(2028, 2, 29), 12) == D(2029, 2, 28)


class TestRenewal:
    def test_early_renewal_extends_from_the_current_expiry_not_today(self) -> None:
        # Renewing 20 days early must not cost those 20 days (F-MEM-05).
        assert renewal_expiry(D(2027, 8, 6), today=D(2027, 7, 17), months=12) == D(2028, 8, 6)

    def test_lapsed_renewal_extends_from_today(self) -> None:
        # Extending from a long-past expiry would issue a term that is already over.
        assert renewal_expiry(D(2025, 1, 1), today=D(2026, 8, 6), months=12) == D(2027, 8, 6)

    def test_window_opens_thirty_days_out_and_never_closes(self) -> None:
        expiry = D(2027, 8, 6)
        assert not can_renew(expiry, today=D(2027, 7, 6), window_days=30)  # 31 days out
        assert can_renew(expiry, today=D(2027, 7, 7), window_days=30)  # exactly 30
        assert can_renew(expiry, today=D(2028, 1, 1), window_days=30)  # long lapsed


class TestEffectiveStatus:
    def test_expired_the_day_after_the_term_ends_without_waiting_for_the_job(self) -> None:
        expiry = D(2026, 8, 6)
        assert effective_status(MemberStatus.ACTIVE, expiry, D(2026, 8, 6)) is MemberStatus.ACTIVE
        assert effective_status(MemberStatus.ACTIVE, expiry, D(2026, 8, 7)) is MemberStatus.EXPIRED

    def test_suspended_outranks_the_calendar(self) -> None:
        # A suspension is a deliberate act; a future expiry date must not undo it.
        assert (
            effective_status(MemberStatus.SUSPENDED, D(2099, 1, 1), D(2026, 8, 6))
            is MemberStatus.SUSPENDED
        )

    def test_a_stale_expired_row_reads_active_again_after_renewal(self) -> None:
        # Renewal writes term_expiry; status catches up on the next job run. The read path
        # must not keep saying "expired" in the meantime.
        assert (
            effective_status(MemberStatus.EXPIRED, D(2027, 8, 6), D(2026, 8, 6))
            is MemberStatus.ACTIVE
        )


class TestMembershipId:
    def test_format(self) -> None:
        assert format_membership_id(2026, 42) == "UT-2026-00042"

    @pytest.mark.parametrize("sequence", [1, 99999])
    def test_ids_sort_lexicographically_within_a_year(self, sequence: int) -> None:
        assert len(format_membership_id(2026, sequence)) == len(format_membership_id(2026, 1))
