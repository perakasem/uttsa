"""The member portal: profile, card, points, renewal (F-MEM-01..05).

The digital card is the interesting part. It encodes a signed token with a five-minute
life, never a raw membership id — a printed or screenshotted id is a permanent bearer
credential, and a photograph copies one perfectly. Verification then *consumes* the
token's jti, so even inside the five-minute window a captured QR is good for one scan by
one person, which is the scan the member was standing there for.

Renewal deliberately does not require an active membership. Expiry makes the portal
read-only; it does not delete the membership, and a lapsed member renewing is the flow
working, not an error.
"""

from __future__ import annotations

import datetime
import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from api.audit import write_audit
from api.auth.dependencies import (
    CurrentMember,
    CurrentUser,
    require_active_member,
    require_roles,
)
from api.config import Settings
from api.db.models import Member, MemberStatus, PointsTxnType, User, UserRole
from api.db.session import session_dependency
from api.domain.card_token import CardTokenError, mint, verify
from api.domain.membership import can_renew, effective_status, renewal_expiry

router = APIRouter(tags=["member portal"])

ActiveMember = Annotated[Member, Depends(require_active_member)]
# §10: scanning a member card is Exec, Finance and Admin — the same people who work a door.
Verifier = Annotated[
    User,
    Depends(require_roles(UserRole.EXEC, UserRole.FINANCE_OFFICER, UserRole.ADMIN)),
]


class MembershipBlock(BaseModel):
    membership_id: str
    status: MemberStatus
    join_date: datetime.date
    term_expiry: datetime.date
    days_until_expiry: int
    points_balance: int
    renewal_available: bool
    directory_opt_in: bool


class ProfileResponse(BaseModel):
    id: uuid.UUID
    email: str
    name_en: str
    name_th: str | None
    preferred_name: str | None
    phone: str | None
    university: str | None
    program: str | None
    year: int | None
    photo_ref: str | None
    locale: str
    # Absent for anyone who is not a member — an applicant has a profile and no membership.
    membership: MembershipBlock | None = None


class ProfileUpdate(BaseModel):
    """What a member may change about themselves.

    `extra="forbid"` and a deliberately short list. `email` is the credential and is kept
    in step with `auth.users` by a trigger; `roles` is granted, never claimed. A payload
    naming either is a 422, not a silently ignored field (F-AUTH-03).
    """

    model_config = ConfigDict(extra="forbid")

    name_th: str | None = Field(default=None, max_length=200)
    preferred_name: str | None = Field(default=None, max_length=100)
    phone: str | None = Field(default=None, max_length=40)
    university: str | None = Field(default=None, max_length=100)
    program: str | None = Field(default=None, max_length=200)
    year: int | None = Field(default=None, ge=1, le=12)
    locale: str | None = Field(default=None, max_length=10)
    # Optional and stays optional (F-PRV-03). Explicitly clearable.
    photo_ref: str | None = Field(default=None, max_length=500)


class CardResponse(BaseModel):
    token: str
    expires_at: datetime.datetime
    membership_id: str
    # Convenience for the UI's refresh timer; the token's own exp is authoritative.
    ttl_seconds: int


class CardVerifyRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    token: str


class CardVerifyResponse(BaseModel):
    valid: bool
    membership_id: str
    status: MemberStatus
    name: str
    # Optional (F-APP form table). A scanner UI that assumes a photo is wrong.
    photo_ref: str | None
    term_expiry: datetime.date


class PointsEntry(BaseModel):
    id: uuid.UUID
    type: PointsTxnType
    amount: int
    reason: str
    balance_after: int
    created_at: datetime.datetime
    event_id: uuid.UUID | None


class PointsResponse(BaseModel):
    balance: int
    entries: list[PointsEntry]


def _membership_block(member: Member, today: datetime.date, settings: Settings) -> MembershipBlock:
    return MembershipBlock(
        membership_id=member.membership_id,
        status=effective_status(member.status, member.term_expiry, today),
        join_date=member.join_date,
        term_expiry=member.term_expiry,
        days_until_expiry=(member.term_expiry - today).days,
        points_balance=member.points_balance,
        renewal_available=can_renew(member.term_expiry, today, settings.renewal_window_days),
        directory_opt_in=member.directory_opt_in,
    )


@router.get("/me/profile", response_model=ProfileResponse)
async def read_profile(
    user: CurrentUser,
    request: Request,
    session: Annotated[AsyncSession, Depends(session_dependency)],
) -> ProfileResponse:
    """Profile plus the membership block when there is one (F-MEM-01)."""
    settings: Settings = request.app.state.settings
    member = (
        await session.execute(select(Member).where(Member.user_id == user.id))
    ).scalar_one_or_none()

    block = None if member is None else _membership_block(member, datetime.date.today(), settings)

    return ProfileResponse(
        id=user.id,
        email=user.email,
        name_en=user.name_en,
        name_th=user.name_th,
        preferred_name=user.preferred_name,
        phone=user.phone,
        university=user.university,
        program=user.program,
        year=user.year,
        photo_ref=user.photo_ref,
        locale=user.locale,
        membership=block,
    )


@router.patch("/me/profile", response_model=ProfileResponse)
async def update_profile(
    body: ProfileUpdate,
    request: Request,
    user: CurrentUser,
    session: Annotated[AsyncSession, Depends(session_dependency)],
) -> ProfileResponse:
    """Update your own profile (F-MEM-01). Never roles, never email."""
    changes = body.model_dump(exclude_unset=True)
    if not changes:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="no fields to update"
        )

    # The column names are the model's own field names and nothing else can reach here —
    # `extra="forbid"` rejected anything unrecognised long before this line. Asserted
    # anyway, because the day someone widens the model is the day this becomes injection.
    assert set(changes) <= set(ProfileUpdate.model_fields)
    assignments = ", ".join(f"{column} = :{column}" for column in changes)
    before = {column: getattr(user, column) for column in changes}
    await session.execute(
        text(f"UPDATE users SET {assignments} WHERE id = :id"),
        {**changes, "id": user.id},
    )

    await write_audit(
        session,
        user,
        action="user.profile_updated",
        entity_type="users",
        entity_id=user.id,
        before=before,
        after=changes,
    )

    for column, value in changes.items():
        setattr(user, column, value)
    return await read_profile(user, request, session)


@router.get("/me/points", response_model=PointsResponse)
async def read_points(
    member: CurrentMember,
    session: Annotated[AsyncSession, Depends(session_dependency)],
) -> PointsResponse:
    """The full ledger behind the balance (F-MEM-01). Read-only — chunk 7 owns the writes."""
    rows = (
        await session.execute(
            text(
                "SELECT id, type::text, amount, reason, balance_after, created_at, event_id"
                "  FROM points_transaction WHERE member_id = :id ORDER BY created_at DESC"
            ),
            {"id": member.user_id},
        )
    ).all()
    return PointsResponse(
        balance=member.points_balance,
        entries=[
            PointsEntry(
                id=r[0],
                type=PointsTxnType(r[1]),
                amount=r[2],
                reason=r[3],
                balance_after=r[4],
                created_at=r[5],
                event_id=r[6],
            )
            for r in rows
        ],
    )


@router.get("/me/card", response_model=CardResponse)
async def read_card(member: ActiveMember, request: Request) -> CardResponse:
    """Mint a card token (F-MEM-02).

    A GET, deliberately: minting writes nothing (the jti is consumed at verification), so
    there is no state to protect and no reason to make the client mint an idempotency key
    every time it repaints a QR code.
    """
    settings: Settings = request.app.state.settings
    try:
        token, minted = mint(
            member.user_id,
            member.membership_id,
            settings.card_token_secret,
            settings.card_token_ttl_seconds,
        )
    except CardTokenError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)
        ) from exc

    return CardResponse(
        token=token,
        expires_at=minted.expires_at,
        membership_id=member.membership_id,
        ttl_seconds=settings.card_token_ttl_seconds,
    )


@router.post("/verify/member-card", response_model=CardVerifyResponse)
async def verify_card(
    body: CardVerifyRequest,
    request: Request,
    verifier: Verifier,
    session: Annotated[AsyncSession, Depends(session_dependency)],
) -> CardVerifyResponse:
    """Scan a member card (F-MEM-03). Single-use: the jti is consumed here."""
    settings: Settings = request.app.state.settings

    try:
        card = verify(body.token, settings.card_token_secret)
    except CardTokenError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=f"invalid card: {exc}"
        ) from exc

    # ON CONFLICT DO NOTHING returns no row when the jti is already spent. One statement,
    # so two scanners racing the same QR cannot both win.
    consumed = (
        await session.execute(
            text(
                "INSERT INTO card_token_use (jti, member_id, verified_by)"
                " VALUES (:jti, :member_id, :verified_by)"
                " ON CONFLICT (jti) DO NOTHING RETURNING jti"
            ),
            {"jti": card.jti, "member_id": card.user_id, "verified_by": verifier.id},
        )
    ).scalar_one_or_none()
    if consumed is None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="this card code has already been scanned; ask them to refresh their card",
        )

    row = (
        await session.execute(
            text(
                "SELECT m.membership_id, m.status::text, m.term_expiry,"
                "       coalesce(u.preferred_name, u.name_en), u.photo_ref"
                "  FROM member m JOIN users u ON u.id = m.user_id"
                " WHERE m.user_id = :id"
            ),
            {"id": card.user_id},
        )
    ).one_or_none()
    if row is None:
        # Signed, unexpired, and the membership is gone — a purge or an erasure landed
        # between minting and scanning.
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="no such membership")

    membership_id, stored_status, term_expiry, name, photo_ref = row
    status_now = effective_status(MemberStatus(stored_status), term_expiry, datetime.date.today())

    return CardVerifyResponse(
        # The scanner shows expired and suspended distinctly, in words (NFR-A11Y-01).
        valid=status_now is MemberStatus.ACTIVE,
        membership_id=membership_id,
        status=status_now,
        name=name,
        photo_ref=photo_ref,
        term_expiry=term_expiry,
    )


class RenewResponse(BaseModel):
    membership_id: str
    term_expiry: datetime.date
    status: MemberStatus


@router.post("/me/membership/renew", response_model=RenewResponse)
async def renew_membership(
    member: CurrentMember,
    session: Annotated[AsyncSession, Depends(session_dependency)],
    request: Request,
    user: CurrentUser,
) -> RenewResponse:
    """Extend the term without re-applying and without changing `membership_id` (F-MEM-05).

    No `require_active_member`: an expired member renewing is the point of the flow.
    """
    settings: Settings = request.app.state.settings
    today = datetime.date.today()

    if not can_renew(member.term_expiry, today, settings.renewal_window_days):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                f"renewal opens {settings.renewal_window_days} days before expiry "
                f"({member.term_expiry.isoformat()})"
            ),
        )

    new_expiry = renewal_expiry(member.term_expiry, today, settings.membership_term_months)

    # Conditional on the expiry we read: a concurrent renewal changes it, this matches no
    # row, and the term is extended once rather than twice.
    updated = (
        await session.execute(
            text(
                "UPDATE member SET term_expiry = :new_expiry, status = 'active',"
                "       expiry_notice_sent_at = NULL"
                " WHERE user_id = :id AND term_expiry = :old_expiry"
                " RETURNING membership_id, term_expiry, status::text"
            ),
            {"new_expiry": new_expiry, "id": member.user_id, "old_expiry": member.term_expiry},
        )
    ).one_or_none()
    if updated is None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail="membership was renewed concurrently"
        )

    membership_id, term_expiry, member_status = updated

    await write_audit(
        session,
        user,
        action="membership.renewed",
        entity_type="member",
        entity_id=member.user_id,
        before={"term_expiry": member.term_expiry.isoformat()},
        # membership_id is unchanged on purpose (F-MEM-05); recorded so that stays visible.
        after={"term_expiry": term_expiry.isoformat(), "membership_id": membership_id},
    )

    return RenewResponse(
        membership_id=membership_id,
        term_expiry=term_expiry,
        status=MemberStatus(member_status),
    )
