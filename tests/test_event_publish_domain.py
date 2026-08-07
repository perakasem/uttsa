"""Publish gating, pure layer (F-EVT-03, F-EVT-07, F-EVT-11).

The chunk 3 gate lives here: publishing an event with a tier missing a THB price fails, and
fails with an error that names the cell.
"""

from __future__ import annotations

import uuid

from api.domain.events import TierSpec, publish_blockers
from api.domain.money import Currency

CAD = Currency.CAD
THB = Currency.THB
BOTH = frozenset({CAD, THB})


def tier(
    name: str = "General",
    *,
    priced: frozenset[Currency] = frozenset({CAD}),
    excluded: frozenset[Currency] = frozenset(),
    sort_order: int = 0,
) -> TierSpec:
    return TierSpec(
        tier_id=uuid.uuid4(),
        name=name,
        sort_order=sort_order,
        excluded_currencies=excluded,
        priced_currencies=priced,
    )


def blockers(
    accepted: frozenset[Currency] = frozenset({CAD}),
    tiers: list[TierSpec] | None = None,
    configured: frozenset[Currency] = BOTH,
) -> list[str]:
    return publish_blockers(
        accepted_currencies=accepted,
        tiers=[tier()] if tiers is None else tiers,
        configured_point_currencies=configured,
    )


class TestTheMatrixMustBeComplete:
    def test_a_complete_cad_only_event_publishes(self) -> None:
        assert blockers() == []

    def test_a_tier_missing_its_thb_price_blocks_publish(self) -> None:
        # The gate. CAD-only tier on an event that accepts THB.
        result = blockers(accepted=BOTH, tiers=[tier("Early bird", priced=frozenset({CAD}))])
        assert result == [
            "tier 'Early bird' has no THB price — enter one, or exclude THB from this tier"
        ]

    def test_the_error_names_the_tier_and_the_currency(self) -> None:
        result = blockers(accepted=BOTH, tiers=[tier("Guest", priced=frozenset({CAD}))])
        assert "Guest" in result[0]
        assert "THB" in result[0]

    def test_a_tier_that_excludes_thb_publishes_without_a_thb_price(self) -> None:
        # PRD §6.2's worked example: a Guest tier priced in CAD only is a valid event, not
        # an incomplete one. This is the distinction excluded_currencies exists to make.
        assert (
            blockers(
                accepted=BOTH,
                tiers=[tier("Guest", priced=frozenset({CAD}), excluded=frozenset({THB}))],
            )
            == []
        )

    def test_a_fully_priced_matrix_publishes(self) -> None:
        assert blockers(accepted=BOTH, tiers=[tier("Member", priced=BOTH)]) == []

    def test_every_missing_cell_is_reported_not_just_the_first(self) -> None:
        result = blockers(
            accepted=BOTH,
            tiers=[
                tier("Early bird", priced=frozenset({CAD}), sort_order=0),
                tier("Member", priced=frozenset({THB}), sort_order=1),
            ],
        )
        assert len(result) == 2
        assert "Early bird" in result[0] and "THB" in result[0]
        assert "Member" in result[1] and "CAD" in result[1]

    def test_excluding_a_currency_that_also_has_a_price_is_contradictory(self) -> None:
        result = blockers(
            accepted=BOTH, tiers=[tier("Odd", priced=BOTH, excluded=frozenset({THB}))]
        )
        assert "excludes THB but also defines a THB price" in result[0]

    def test_a_tier_excluding_every_accepted_currency_blocks_publish(self) -> None:
        # Nobody could buy it, so publishing it is publishing a dead row.
        result = blockers(
            accepted=frozenset({CAD}),
            tiers=[tier("Ghost", priced=frozenset(), excluded=frozenset({CAD}))],
        )
        assert result == ["tier 'Ghost' excludes every accepted currency — nobody could buy it"]


class TestPointValueGatesCurrency:
    def test_thb_without_a_configured_point_value_blocks_publish(self) -> None:
        # F-EVT-11: otherwise a member picks THB, applies points, and hits a null rate.
        result = blockers(accepted=BOTH, tiers=[tier(priced=BOTH)], configured=frozenset({CAD}))
        assert len(result) == 1
        assert "point_value[THB] is not configured" in result[0]

    def test_the_error_points_at_the_settings_page(self) -> None:
        result = blockers(accepted=BOTH, tiers=[tier(priced=BOTH)], configured=frozenset({CAD}))
        assert "points economy settings" in result[0]

    def test_cad_only_event_is_unaffected_by_a_missing_thb_point_value(self) -> None:
        assert blockers(accepted=frozenset({CAD}), configured=frozenset({CAD})) == []

    def test_both_a_missing_price_and_a_missing_point_value_are_reported(self) -> None:
        result = blockers(
            accepted=BOTH,
            tiers=[tier("Early bird", priced=frozenset({CAD}))],
            configured=frozenset({CAD}),
        )
        assert len(result) == 2


class TestStructuralBlockers:
    def test_an_event_with_no_tier_blocks_publish(self) -> None:
        # F-EVT-07: tiers exist in the schema always; one tier just hides the selector.
        result = blockers(tiers=[])
        assert result == ["the event has no ticket tier — add at least one"]

    def test_an_event_accepting_no_currency_blocks_publish(self) -> None:
        result = blockers(accepted=frozenset())
        assert "accepts no currency" in result[0]

    def test_no_currency_and_no_tier_reports_both(self) -> None:
        assert len(blockers(accepted=frozenset(), tiers=[])) == 2
