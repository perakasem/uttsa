"""Event publishing rules (F-EVT-03, F-EVT-07, F-EVT-11). Pure — no session, no I/O.

Publishing is the gate. After it, members can see the event and buy into it, so every way
the price matrix can be incomplete has to be caught here rather than at checkout, where the
symptom is a member selecting a tier and hitting a null price.

`publish_blockers` returns *reasons*, not a bool. "Cannot publish" sends an exec to Slack;
"tier 'Guest' has no THB price" sends them to the cell they need to fill in.
"""

from __future__ import annotations

import uuid
from collections.abc import Collection, Sequence
from dataclasses import dataclass

from api.db.models import EventStatus, EventVisibility, UserRole
from api.domain.money import Currency

# Who may see an `exec_only` event at all (F-EVT-09).
PRIVILEGED_ROLES: tuple[UserRole, ...] = (
    UserRole.EXEC,
    UserRole.FINANCE_OFFICER,
    UserRole.ADMIN,
)


def may_see(
    roles: Collection[UserRole | str],
    visibility: EventVisibility,
    event_status: EventStatus,
) -> bool:
    """Whether this event exists *as far as this caller is concerned* (F-EVT-01, F-EVT-09).

    Lives in the domain rather than in a route because checkout has to ask the same
    question the event detail route does, and two copies of this answer is one copy too
    many: the whole point of `F-EVT-09` is that a member gets a 404 on an `exec_only`
    event, and a second implementation is exactly how one path starts returning 403.
    """
    held = {UserRole(r) for r in roles}
    if held & set(PRIVILEGED_ROLES):
        return True
    if event_status is EventStatus.DRAFT:
        return False  # F-EVT-01: drafts are invisible to members
    return visibility is not EventVisibility.EXEC_ONLY


@dataclass(frozen=True)
class TierSpec:
    """One row of the price matrix, as read from `ticket_tier` + `tier_price`."""

    tier_id: uuid.UUID
    name: str
    sort_order: int
    # Currencies this tier deliberately does not accept (F-EVT-03). PRD §6.2's worked
    # example is exactly this: a Guest tier priced in CAD only.
    excluded_currencies: frozenset[Currency] = frozenset()
    # Currencies that actually have a `tier_price` row.
    priced_currencies: frozenset[Currency] = frozenset()


def publish_blockers(
    *,
    accepted_currencies: Collection[Currency],
    tiers: Sequence[TierSpec],
    configured_point_currencies: Collection[Currency],
) -> list[str]:
    """Every reason this event may not be published. Empty means publish.

    `configured_point_currencies` is which currencies have a `point_value` row. F-EVT-11:
    a currency cannot be enabled on an event without one, because a member could otherwise
    pick that currency, apply points, and hit a null rate at the worst possible moment.

    **`payment_instruction` is deliberately NOT checked here**, though chunk 4 planning
    proposed it by analogy with F-EVT-11. The analogy does not hold. A missing `point_value`
    is an unhandled state — `pricing.quote` raises `PointsNotConfigured` rather than treat a
    null rate as zero — whereas a missing payment instruction is handled: checkout still
    prices the order, still holds the seats, and tells the member an exec will be in touch.
    Blocking publish on a gracefully-degrading condition buys nothing and costs every event
    a second piece of global config it must wait on.
    """
    accepted = sorted(set(accepted_currencies), key=lambda c: c.value)
    configured = set(configured_point_currencies)
    blockers: list[str] = []

    if not accepted:
        blockers.append("the event accepts no currency — enable at least one (CAD is the default)")
    if not tiers:
        # F-EVT-07: tiers exist in the schema always. One tier just hides the selector.
        blockers.append("the event has no ticket tier — add at least one")

    for currency in accepted:
        if currency not in configured:
            blockers.append(
                f"point_value[{currency.value}] is not configured — set it in the points "
                f"economy settings before enabling {currency.value} on an event"
            )

    for tier in sorted(tiers, key=lambda t: (t.sort_order, t.name)):
        usable = [c for c in accepted if c not in tier.excluded_currencies]
        for currency in accepted:
            if currency in tier.excluded_currencies:
                if currency in tier.priced_currencies:
                    # Contradictory, and silently resolving it either way is worse than
                    # saying so: the exec knows which of the two they meant.
                    blockers.append(
                        f"tier {tier.name!r} excludes {currency.value} but also defines a "
                        f"{currency.value} price — remove one of the two"
                    )
                continue
            if currency not in tier.priced_currencies:
                blockers.append(
                    f"tier {tier.name!r} has no {currency.value} price — enter one, or "
                    f"exclude {currency.value} from this tier"
                )
        if accepted and not usable:
            blockers.append(
                f"tier {tier.name!r} excludes every accepted currency — nobody could buy it"
            )

    return blockers
