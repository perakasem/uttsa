"""Membership application submit and status (F-APP-01, F-APP-02a, F-APP-03).

Two things worth reading before changing anything here:

**The email is not a request field.** It is read off the authenticated `users` row. That is
what makes `UNIQUE (email)` and `UNIQUE (user_id)` describe the same invariant, and it means
no payload can name someone else's address.

**Duplicate detection is the database's job.** There is no `SELECT ... WHERE email = ?`
before the insert. A pre-check reintroduces exactly the race the unique index exists to
close (F-APP-03 says "DB unique constraint, not app logic"), and two tabs submitting at once
is the ordinary case, not the exotic one.
"""

from __future__ import annotations

import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from api.applications import swap_role
from api.audit import write_audit
from api.auth.dependencies import CurrentUser
from api.config import Settings
from api.db.models import ApplicationStatus, UserRole
from api.db.session import session_dependency
from api.emails import templates

router = APIRouter(tags=["applications"])

# PRD §F-APP form table. Everything absent from this list is optional and must stay that
# way — adding a required field needs a documented purpose (F-PRV-03).
UNIVERSITIES = ("UofT", "TMU", "York", "OCAD", "Other")


class ApplicationRequest(BaseModel):
    """The form (PRD §F-APP).

    `extra="forbid"`: a payload carrying `email`, `status`, `roles`, or `reviewer_id` is a
    client trying to name something that is not theirs to name, and it gets a 422 rather
    than being quietly ignored.
    """

    model_config = ConfigDict(extra="forbid")

    name_en: str = Field(min_length=1, max_length=200)
    preferred_name: str = Field(min_length=1, max_length=100)
    university: str
    program: str = Field(min_length=1, max_length=200)
    year: int = Field(ge=1, le=12)

    name_th: str | None = Field(default=None, max_length=200)
    phone: str | None = Field(default=None, max_length=40)
    heard_about: str | None = Field(default=None, max_length=500)

    # Consent is version-stamped so that changing the notice does not retroactively
    # re-consent anyone (F-PRV-02). Marketing is a separate decision with its own stamp.
    consent_version: str
    marketing_opt_in: bool = False


class ApplicationResponse(BaseModel):
    status: ApplicationStatus
    submitted_at: datetime.datetime
    decided_at: datetime.datetime | None = None
    # The exec's reason, shown verbatim on /status (F-APP-06).
    reason: str | None = None


@router.post("/applications", response_model=ApplicationResponse, status_code=201)
async def submit_application(
    body: ApplicationRequest,
    request: Request,
    user: CurrentUser,
    session: Annotated[AsyncSession, Depends(session_dependency)],
) -> ApplicationResponse:
    """Submit the application. `prospect` → `applicant` (F-APP-01)."""
    settings: Settings = request.app.state.settings

    if body.university not in UNIVERSITIES:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"university must be one of {', '.join(UNIVERSITIES)}",
        )

    if body.consent_version != settings.consent_version:
        # The applicant agreed to a notice we are no longer offering. Re-show the current
        # one rather than recording consent to a document they did not read.
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                f"the privacy notice has changed (current version {settings.consent_version}); "
                "please review it and submit again"
            ),
        )

    now = datetime.datetime.now(tz=datetime.UTC)
    try:
        row = (
            await session.execute(
                text(
                    "INSERT INTO membership_application ("
                    "  user_id, name_en, name_th, preferred_name, email, phone, university,"
                    "  program, year, heard_about, consent_version, consent_at,"
                    "  marketing_opt_in, marketing_consent_at"
                    ") VALUES ("
                    "  :user_id, :name_en, :name_th, :preferred_name, :email, :phone,"
                    "  :university, :program, :year, :heard_about, :consent_version, :consent_at,"
                    "  :marketing_opt_in, :marketing_consent_at"
                    ") RETURNING id, status::text, submitted_at"
                ),
                {
                    "user_id": user.id,
                    "name_en": body.name_en,
                    "name_th": body.name_th,
                    "preferred_name": body.preferred_name,
                    # Not from the body. See the module docstring.
                    "email": user.email,
                    "phone": body.phone,
                    "university": body.university,
                    "program": body.program,
                    "year": body.year,
                    "heard_about": body.heard_about,
                    "consent_version": body.consent_version,
                    "consent_at": now,
                    "marketing_opt_in": body.marketing_opt_in,
                    "marketing_consent_at": now if body.marketing_opt_in else None,
                },
            )
        ).one()
    except IntegrityError as exc:
        # F-APP-03 enforced where it belongs. Both unique indexes land here.
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="an application already exists for this account",
        ) from exc

    application_id, application_status, submitted_at = row

    await swap_role(session, user.id, drop=UserRole.PROSPECT, add=UserRole.APPLICANT)

    await write_audit(
        session,
        user,
        action="application.submitted",
        entity_type="membership_application",
        entity_id=application_id,
        after={
            "status": application_status,
            "university": body.university,
            "consent_version": body.consent_version,
            "marketing_opt_in": body.marketing_opt_in,
        },
    )

    await request.app.state.email_sender.send(
        templates.application_received(
            to=user.email,
            name=body.preferred_name,
            privacy_notice_url=settings.privacy_notice_url,
        )
    )

    return ApplicationResponse(
        status=ApplicationStatus(application_status), submitted_at=submitted_at
    )


@router.get("/applications/me", response_model=ApplicationResponse)
async def read_my_application(
    user: CurrentUser,
    session: Annotated[AsyncSession, Depends(session_dependency)],
) -> ApplicationResponse:
    """The decision and its reason, for `/status` (F-APP-02a).

    `GET /me` still answers "where do I belong" and nothing else — the routing decision
    has one home (F-APP-09) and this is not it.
    """
    row = (
        await session.execute(
            text(
                "SELECT status::text, submitted_at, decided_at, review_note"
                " FROM membership_application WHERE user_id = :id"
            ),
            {"id": user.id},
        )
    ).one_or_none()
    if row is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="no application for this account"
        )

    application_status, submitted_at, decided_at, review_note = row
    return ApplicationResponse(
        status=ApplicationStatus(application_status),
        submitted_at=submitted_at,
        decided_at=decided_at,
        # An approval note is internal; only a rejection reason is shown to the applicant.
        reason=review_note if application_status == ApplicationStatus.REJECTED.value else None,
    )
