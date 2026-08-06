"""The exec review queue (F-APP-04..08).

**This queue is the only membership gate.** Not a formality — review it as a security
control (PRD §15). Everything a member card later attests rests on someone here clicking
approve.

Two mechanics carry the weight:

*Decisions are conditional UPDATEs.* `WHERE id = :id AND status = 'pending'` is the
concurrency control. Two execs batch-approving the same queue is the ordinary case: the
second one matches no row and is told the decision was already made, rather than
overwriting it and minting a second membership.

*The tombstone is written here, at rejection, not by the purge job.* It needs
`APPLICATION_HISTORY_SALT`, which lives in the process environment and deliberately not in
database configuration; and a tombstone that only exists once a nightly job has run is
missing on exactly the night the job is broken. `purge_expired_accounts()` deletes; this
writes (F-APP-08).
"""

from __future__ import annotations

import datetime
import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from api.applications import email_hash, swap_role
from api.audit import write_audit
from api.auth.dependencies import require_roles
from api.config import Settings
from api.db.models import ApplicationStatus, MemberStatus, User, UserRole
from api.db.session import session_dependency
from api.domain.membership import format_membership_id, term_expiry_for
from api.emails import templates

router = APIRouter(tags=["application review"])

# §10: reviewing applications is Exec and Admin. A finance officer confirms money, not
# membership — the separation of duties is the point.
Reviewer = Annotated[User, Depends(require_roles(UserRole.EXEC, UserRole.ADMIN))]

MAX_BATCH = 100


class PriorRejection(BaseModel):
    """A warning, never a block (F-APP-08). The exec may approve anyway."""

    decided_at: datetime.datetime
    reason: str | None


class ApplicationView(BaseModel):
    """One queue row. Server → client only.

    Named with a `View` suffix on purpose: `tests/test_rbac.py` treats any model that is
    not suffixed `Response`/`Out`/`View` as a request body and fails it for declaring
    `user_id`. Reporting who an application belongs to is exactly what a review queue is
    for; accepting that field from a caller would be escalation.
    """

    id: uuid.UUID
    user_id: uuid.UUID
    name_en: str
    name_th: str | None
    preferred_name: str | None
    email: str
    phone: str | None
    university: str | None
    program: str | None
    year: int | None
    heard_about: str | None
    status: ApplicationStatus
    submitted_at: datetime.datetime
    decided_at: datetime.datetime | None
    reviewer_id: uuid.UUID | None
    review_note: str | None
    consent_version: str
    marketing_opt_in: bool
    prior_rejection: PriorRejection | None = None


class DecisionResponse(BaseModel):
    application_id: uuid.UUID
    status: ApplicationStatus
    membership_id: str | None = None
    term_expiry: datetime.date | None = None


class RejectRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # Required: the rejection email carries it and the portal shows it (F-APP-06). A
    # rejection with no reason is the thing this field exists to prevent.
    reason: str = Field(min_length=1, max_length=1000)


class BatchApproveRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    application_ids: list[uuid.UUID] = Field(min_length=1, max_length=MAX_BATCH)


class BatchResult(BaseModel):
    application_id: uuid.UUID
    ok: bool
    membership_id: str | None = None
    error: str | None = None


class BatchApproveResponse(BaseModel):
    results: list[BatchResult]


@router.get("/exec/applications", response_model=list[ApplicationView])
async def list_applications(
    reviewer: Reviewer,
    session: Annotated[AsyncSession, Depends(session_dependency)],
    request: Request,
    application_status: Annotated[ApplicationStatus | None, Query(alias="status")] = None,
    order: Annotated[str, Query(pattern="^(asc|desc)$")] = "asc",
) -> list[ApplicationView]:
    """Filterable by status, sortable by submission date (F-APP-04)."""
    settings: Settings = request.app.state.settings

    rows = (
        await session.execute(
            text(
                "SELECT id, user_id, name_en, name_th, preferred_name, email, phone,"
                "       university, program, year, heard_about, status::text, submitted_at,"
                "       decided_at, reviewer_id, review_note, consent_version, marketing_opt_in"
                "  FROM membership_application"
                # cast(... AS text) on both sides: asyncpg infers a bind's type from its
                # use, and a bare `:status IS NULL` gives it nothing to infer from —
                # AmbiguousParameterError, not a wrong answer, but only at runtime.
                " WHERE (cast(:status AS text) IS NULL"
                "        OR status = cast(:status AS application_status))"
                f" ORDER BY submitted_at {'ASC' if order == 'asc' else 'DESC'}"
            ),
            {"status": application_status.value if application_status else None},
        )
    ).all()

    queue = [
        ApplicationView(
            id=r[0],
            user_id=r[1],
            name_en=r[2],
            name_th=r[3],
            preferred_name=r[4],
            email=r[5],
            phone=r[6],
            university=r[7],
            program=r[8],
            year=r[9],
            heard_about=r[10],
            status=ApplicationStatus(r[11]),
            submitted_at=r[12],
            decided_at=r[13],
            reviewer_id=r[14],
            review_note=r[15],
            consent_version=r[16],
            marketing_opt_in=r[17],
        )
        for r in rows
    ]

    await _attach_prior_rejections(session, queue, settings.application_history_salt)
    return queue


async def _attach_prior_rejections(
    session: AsyncSession, queue: list[ApplicationView], salt: str
) -> None:
    """Resolve the tombstone warning for each row (F-APP-08).

    One query for the whole page rather than one per row: the queue is the screen an exec
    stares at, and N+1 on a governance surface is how the warning ends up being turned off
    for being slow.
    """
    if not queue:
        return
    by_hash = {email_hash(row.email, salt): row for row in queue}
    tombstones = (
        await session.execute(
            text(
                "SELECT DISTINCT ON (email_hash) email_hash, decided_at, reason"
                "  FROM application_history"
                " WHERE email_hash = ANY(:hashes) AND decision = 'rejected'"
                " ORDER BY email_hash, decided_at DESC"
            ),
            {"hashes": list(by_hash)},
        )
    ).all()
    for digest, decided_at, reason in tombstones:
        by_hash[digest].prior_rejection = PriorRejection(decided_at=decided_at, reason=reason)


@router.post("/exec/applications/{application_id}/approve", response_model=DecisionResponse)
async def approve_application(
    application_id: uuid.UUID,
    request: Request,
    reviewer: Reviewer,
    session: Annotated[AsyncSession, Depends(session_dependency)],
) -> DecisionResponse:
    """Approve → Member row, membership id, term, role, welcome email — one transaction."""
    return await _approve(session, request, reviewer, application_id)


@router.post("/exec/applications/approve", response_model=BatchApproveResponse)
async def batch_approve(
    body: BatchApproveRequest,
    request: Request,
    reviewer: Reviewer,
    session: Annotated[AsyncSession, Depends(session_dependency)],
) -> BatchApproveResponse:
    """Batch approve (F-APP-04).

    Each application gets its own savepoint. One already-decided row in a batch of twenty
    must not roll back the other nineteen — the exec would have no way to tell which of
    their clicks took effect.
    """
    results: list[BatchResult] = []
    for application_id in body.application_ids:
        savepoint = await session.begin_nested()
        try:
            decision = await _approve(session, request, reviewer, application_id)
        except HTTPException as exc:
            await savepoint.rollback()
            results.append(
                BatchResult(application_id=application_id, ok=False, error=str(exc.detail))
            )
        else:
            await savepoint.commit()
            results.append(
                BatchResult(
                    application_id=application_id, ok=True, membership_id=decision.membership_id
                )
            )
    return BatchApproveResponse(results=results)


async def _approve(
    session: AsyncSession,
    request: Request,
    reviewer: User,
    application_id: uuid.UUID,
) -> DecisionResponse:
    settings: Settings = request.app.state.settings

    # The WHERE clause is the concurrency control: a second approver matches no row.
    decided = (
        await session.execute(
            text(
                "UPDATE membership_application"
                "   SET status = 'approved', reviewer_id = :reviewer, decided_at = now()"
                " WHERE id = :id AND status = 'pending'"
                " RETURNING user_id, email, preferred_name, name_en"
            ),
            {"id": application_id, "reviewer": reviewer.id},
        )
    ).one_or_none()
    if decided is None:
        raise _already_decided(await _peek(session, application_id))

    user_id, email, preferred_name, name_en = decided
    join_date = datetime.date.today()
    term_expiry = term_expiry_for(join_date, settings.membership_term_months)

    sequence = (await session.execute(text("SELECT nextval('membership_id_seq')"))).scalar_one()
    membership_id = format_membership_id(join_date.year, int(sequence))

    try:
        await session.execute(
            text(
                "INSERT INTO member (user_id, membership_id, join_date, term_expiry, status)"
                " VALUES (:user_id, :membership_id, :join_date, :term_expiry,"
                "         cast(:status AS member_status))"
            ),
            {
                "user_id": user_id,
                "membership_id": membership_id,
                "join_date": join_date,
                "term_expiry": term_expiry,
                "status": MemberStatus.ACTIVE.value,
            },
        )
    except IntegrityError as exc:
        # A member row already exists for this account — the application and the membership
        # have got out of step. Refuse rather than papering over it.
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="this account already holds a membership",
        ) from exc

    await swap_role(session, user_id, drop=UserRole.APPLICANT, add=UserRole.MEMBER)

    await write_audit(
        session,
        reviewer,
        action="application.approved",
        entity_type="membership_application",
        entity_id=application_id,
        before={"status": ApplicationStatus.PENDING.value},
        after={
            "status": ApplicationStatus.APPROVED.value,
            "membership_id": membership_id,
            "term_expiry": term_expiry.isoformat(),
        },
    )

    await request.app.state.email_sender.send(
        templates.application_approved(
            to=email,
            name=preferred_name or name_en,
            membership_id=membership_id,
            term_expiry=term_expiry,
            privacy_notice_url=settings.privacy_notice_url,
        )
    )

    return DecisionResponse(
        application_id=application_id,
        status=ApplicationStatus.APPROVED,
        membership_id=membership_id,
        term_expiry=term_expiry,
    )


@router.post("/exec/applications/{application_id}/reject", response_model=DecisionResponse)
async def reject_application(
    application_id: uuid.UUID,
    body: RejectRequest,
    request: Request,
    reviewer: Reviewer,
    session: Annotated[AsyncSession, Depends(session_dependency)],
) -> DecisionResponse:
    """Reject → reason recorded, tombstone written, email sent. Role stays `applicant`."""
    settings: Settings = request.app.state.settings

    decided = (
        await session.execute(
            text(
                "UPDATE membership_application"
                "   SET status = 'rejected', reviewer_id = :reviewer, review_note = :reason,"
                "       decided_at = now()"
                " WHERE id = :id AND status = 'pending'"
                " RETURNING user_id, email, preferred_name, name_en, decided_at"
            ),
            {"id": application_id, "reviewer": reviewer.id, "reason": body.reason},
        )
    ).one_or_none()
    if decided is None:
        raise _already_decided(await _peek(session, application_id))

    _user_id, email, preferred_name, name_en, decided_at = decided

    # The tombstone. Written now, in the same transaction as the decision, because the
    # account it describes is deleted 14 days from now by a job that holds no salt.
    await session.execute(
        text(
            "INSERT INTO application_history (email_hash, decision, reason, decided_by, decided_at)"
            " VALUES (:email_hash, 'rejected', :reason, :decided_by, :decided_at)"
        ),
        {
            "email_hash": email_hash(email, settings.application_history_salt),
            "reason": body.reason,
            "decided_by": reviewer.id,
            "decided_at": decided_at,
        },
    )

    await write_audit(
        session,
        reviewer,
        action="application.rejected",
        entity_type="membership_application",
        entity_id=application_id,
        before={"status": ApplicationStatus.PENDING.value},
        # No email, no name: this row is immutable and outlives the account (§13.3).
        after={"status": ApplicationStatus.REJECTED.value, "reason": body.reason},
    )

    await request.app.state.email_sender.send(
        templates.application_rejected(
            to=email,
            name=preferred_name or name_en,
            reason=body.reason,
            privacy_notice_url=settings.privacy_notice_url,
        )
    )

    return DecisionResponse(application_id=application_id, status=ApplicationStatus.REJECTED)


async def _peek(session: AsyncSession, application_id: uuid.UUID) -> str | None:
    return (
        await session.execute(
            text("SELECT status::text FROM membership_application WHERE id = :id"),
            {"id": application_id},
        )
    ).scalar_one_or_none()


def _already_decided(current: str | None) -> HTTPException:
    """Word the failure. The decision itself was already made by the UPDATE."""
    if current is None:
        return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="no such application")
    return HTTPException(
        status_code=status.HTTP_409_CONFLICT,
        detail=f"application was already {current}",
    )
