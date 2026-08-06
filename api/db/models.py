"""Typed mirror of supabase/migrations/20260709000000_init_schema.sql.

The migration is the source of truth; these models never create schema
(`metadata.create_all` is banned by a grep test, and every SQLEnum sets
`create_type=False`). A reflection test in tests/test_schema.py fails on drift.
"""

from __future__ import annotations

import datetime
import enum
from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
    ForeignKey,
    ForeignKeyConstraint,
    Integer,
    PrimaryKeyConstraint,
    SmallInteger,
    Text,
    UniqueConstraint,
)
from sqlalchemy import Enum as SQLEnum
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, NUMERIC, TIMESTAMP
from sqlalchemy.dialects.postgresql import UUID as PGUUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from api.domain.money import Currency, Money


def _pg_enum(py_enum: type[enum.Enum], name: str) -> SQLEnum:
    # The migration owns type creation; the model never emits CREATE TYPE.
    return SQLEnum(
        py_enum, name=name, create_type=False, values_callable=lambda e: [m.value for m in e]
    )


class UserRole(str, enum.Enum):
    PROSPECT = "prospect"
    APPLICANT = "applicant"
    MEMBER = "member"
    EXEC = "exec"
    FINANCE_OFFICER = "finance_officer"
    ADMIN = "admin"


class ApplicationStatus(str, enum.Enum):
    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"


class MemberStatus(str, enum.Enum):
    ACTIVE = "active"
    EXPIRED = "expired"
    SUSPENDED = "suspended"


class EventVisibility(str, enum.Enum):
    EXEC_ONLY = "exec_only"
    MEMBERS_ONLY = "members_only"
    PUBLIC = "public"


class EventStatus(str, enum.Enum):
    DRAFT = "draft"
    PUBLISHED = "published"
    CLOSED = "closed"
    CANCELLED = "cancelled"


class OrderKind(str, enum.Enum):
    EVENT = "event"
    MERCH = "merch"


class OrderStatus(str, enum.Enum):
    AWAITING_PAYMENT = "awaiting_payment"
    PENDING_VERIFICATION = "pending_verification"
    PAYMENT_CONFIRMED = "payment_confirmed"
    ISSUED = "issued"
    CHECKED_IN = "checked_in"
    CANCELLED = "cancelled"
    VOIDED = "voided"
    EXPIRED = "expired"
    REJECTED = "rejected"


class TicketStatus(str, enum.Enum):
    PENDING = "pending"
    ISSUED = "issued"
    CHECKED_IN = "checked_in"
    VOIDED = "voided"


class DiscountType(str, enum.Enum):
    PERCENT = "percent"
    FLAT = "flat"


class PaymentDecision(str, enum.Enum):
    CONFIRMED = "confirmed"
    REJECTED = "rejected"
    PROOF_REQUESTED = "proof_requested"


class AttendMethod(str, enum.Enum):
    SCAN = "scan"
    MANUAL = "manual"


class SyncStatus(str, enum.Enum):
    SYNCED = "synced"
    QUEUED = "queued"
    DUPLICATE_ADMIT = "duplicate_admit"


class PointsTxnType(str, enum.Enum):
    EARN = "earn"
    REDEEM = "redeem"
    ADJUST = "adjust"
    EXPIRE = "expire"
    REVERSAL = "reversal"


class IdempotencyState(str, enum.Enum):
    IN_FLIGHT = "in_flight"
    COMPLETE = "complete"


class RoleInviteStatus(str, enum.Enum):
    PENDING = "pending"
    CLAIMED = "claimed"
    REVOKED = "revoked"
    EXPIRED = "expired"


class money_property:  # noqa: N801 - descriptor, property-style naming
    """Read/write a (_minor, currency-attr) column pair as a Money value."""

    def __init__(self, minor_attr: str, currency_attr: str) -> None:
        self.minor_attr = minor_attr
        self.currency_attr = currency_attr

    def __get__(self, obj: Any, objtype: type | None = None) -> Money:
        if obj is None:
            raise AttributeError("money_property is instance-only")
        return Money(getattr(obj, self.minor_attr), getattr(obj, self.currency_attr))

    def __set__(self, obj: Any, value: Money) -> None:
        setattr(obj, self.minor_attr, value.minor)
        setattr(obj, self.currency_attr, value.currency)


class Base(DeclarativeBase):
    pass


class User(Base):
    __tablename__ = "users"

    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True)
    name_en: Mapped[str] = mapped_column(Text)
    name_th: Mapped[str | None] = mapped_column(Text)
    preferred_name: Mapped[str | None] = mapped_column(Text)
    email: Mapped[str] = mapped_column(Text, unique=True)
    phone: Mapped[str | None] = mapped_column(Text)
    university: Mapped[str | None] = mapped_column(Text)
    program: Mapped[str | None] = mapped_column(Text)
    year: Mapped[int | None] = mapped_column(SmallInteger)
    photo_ref: Mapped[str | None] = mapped_column(Text)
    roles: Mapped[list[UserRole]] = mapped_column(ARRAY(_pg_enum(UserRole, "user_role")))
    locale: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime.datetime] = mapped_column(TIMESTAMP(timezone=True))


class RoleInvite(Base):
    __tablename__ = "role_invite"

    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True)
    email: Mapped[str] = mapped_column(Text)
    target_role: Mapped[UserRole] = mapped_column(_pg_enum(UserRole, "user_role"))
    token_hash: Mapped[str] = mapped_column(Text)
    status: Mapped[RoleInviteStatus] = mapped_column(
        _pg_enum(RoleInviteStatus, "role_invite_status")
    )
    issued_by: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    expires_at: Mapped[datetime.datetime] = mapped_column(TIMESTAMP(timezone=True))
    claimed_at: Mapped[datetime.datetime | None] = mapped_column(TIMESTAMP(timezone=True))
    revoked_at: Mapped[datetime.datetime | None] = mapped_column(TIMESTAMP(timezone=True))


class MembershipApplication(Base):
    __tablename__ = "membership_application"
    __table_args__ = (
        UniqueConstraint("email", name="membership_application_email_key"),
        # One application per account. The email comes off the authenticated users row,
        # so this and the email key are the same invariant seen from two sides.
        UniqueConstraint("user_id", name="membership_application_user_id_key"),
    )

    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True)
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    name_en: Mapped[str] = mapped_column(Text)
    name_th: Mapped[str | None] = mapped_column(Text)
    preferred_name: Mapped[str | None] = mapped_column(Text)
    email: Mapped[str] = mapped_column(Text)
    phone: Mapped[str | None] = mapped_column(Text)
    university: Mapped[str | None] = mapped_column(Text)
    program: Mapped[str | None] = mapped_column(Text)
    year: Mapped[int | None] = mapped_column(SmallInteger)
    heard_about: Mapped[str | None] = mapped_column(Text)
    status: Mapped[ApplicationStatus] = mapped_column(
        _pg_enum(ApplicationStatus, "application_status")
    )
    reviewer_id: Mapped[UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    review_note: Mapped[str | None] = mapped_column(Text)
    consent_version: Mapped[str] = mapped_column(Text)
    consent_at: Mapped[datetime.datetime] = mapped_column(TIMESTAMP(timezone=True))
    # Separable from membership consent (F-PRV-02) and separately timestamped.
    marketing_opt_in: Mapped[bool] = mapped_column(Boolean)
    marketing_consent_at: Mapped[datetime.datetime | None] = mapped_column(TIMESTAMP(timezone=True))
    submitted_at: Mapped[datetime.datetime] = mapped_column(TIMESTAMP(timezone=True))
    decided_at: Mapped[datetime.datetime | None] = mapped_column(TIMESTAMP(timezone=True))


class ApplicationHistory(Base):
    """Tombstone. Survives account purge. No PII, no FK (F-APP-08, F-PRV-11)."""

    __tablename__ = "application_history"

    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True)
    email_hash: Mapped[str] = mapped_column(Text)
    decision: Mapped[ApplicationStatus] = mapped_column(
        _pg_enum(ApplicationStatus, "application_status")
    )
    reason: Mapped[str | None] = mapped_column(Text)
    decided_by: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True))
    decided_at: Mapped[datetime.datetime] = mapped_column(TIMESTAMP(timezone=True))


class Member(Base):
    __tablename__ = "member"

    user_id: Mapped[UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    membership_id: Mapped[str] = mapped_column(Text, unique=True)
    join_date: Mapped[datetime.date] = mapped_column(Date)
    term_expiry: Mapped[datetime.date] = mapped_column(Date)
    status: Mapped[MemberStatus] = mapped_column(_pg_enum(MemberStatus, "member_status"))
    points_balance: Mapped[int] = mapped_column(Integer)
    directory_opt_in: Mapped[bool] = mapped_column(Boolean)
    # Stamped by the maintenance job so the 14-day notice goes out once (F-MEM-05).
    expiry_notice_sent_at: Mapped[datetime.datetime | None] = mapped_column(
        TIMESTAMP(timezone=True)
    )


class Event(Base):
    __tablename__ = "event"

    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True)
    title_en: Mapped[str] = mapped_column(Text)
    title_th: Mapped[str | None] = mapped_column(Text)
    description_en: Mapped[str | None] = mapped_column(Text)
    description_th: Mapped[str | None] = mapped_column(Text)
    starts_at: Mapped[datetime.datetime] = mapped_column(TIMESTAMP(timezone=True))
    ends_at: Mapped[datetime.datetime] = mapped_column(TIMESTAMP(timezone=True))
    venue: Mapped[str | None] = mapped_column(Text)
    capacity: Mapped[int] = mapped_column(Integer)
    waitlist_enabled: Mapped[bool] = mapped_column(Boolean)
    accepted_currencies: Mapped[list[Currency]] = mapped_column(
        ARRAY(_pg_enum(Currency, "currency"))
    )
    points_earn: Mapped[int] = mapped_column(Integer)
    max_points_redeem_pct: Mapped[Decimal] = mapped_column(NUMERIC(3, 2))  # ratio, not money
    allow_unlinked_guests: Mapped[bool] = mapped_column(Boolean)
    max_guests_per_order: Mapped[int] = mapped_column(Integer)
    visibility: Mapped[EventVisibility] = mapped_column(
        _pg_enum(EventVisibility, "event_visibility")
    )
    status: Mapped[EventStatus] = mapped_column(_pg_enum(EventStatus, "event_status"))


class TicketTier(Base):
    __tablename__ = "ticket_tier"

    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True)
    event_id: Mapped[UUID] = mapped_column(ForeignKey("event.id", ondelete="CASCADE"))
    name: Mapped[str] = mapped_column(Text)
    quantity: Mapped[int | None] = mapped_column(Integer)
    sort_order: Mapped[int] = mapped_column(Integer)


class TierPrice(Base):
    __tablename__ = "tier_price"
    __table_args__ = (PrimaryKeyConstraint("tier_id", "currency", name="tier_price_pkey"),)

    tier_id: Mapped[UUID] = mapped_column(ForeignKey("ticket_tier.id", ondelete="CASCADE"))
    currency: Mapped[Currency] = mapped_column(_pg_enum(Currency, "currency"))
    amount_minor: Mapped[int] = mapped_column(BigInteger)

    amount = money_property("amount_minor", "currency")


class DiscountCode(Base):
    __tablename__ = "discount_code"
    __table_args__ = (
        CheckConstraint("used_count <= usage_limit", name="discount_code_usage_within_limit"),
    )

    code_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True)
    code: Mapped[str] = mapped_column(Text, unique=True)
    type: Mapped[DiscountType] = mapped_column(_pg_enum(DiscountType, "discount_type"))
    percent_value: Mapped[int | None] = mapped_column(Integer)
    usage_limit: Mapped[int] = mapped_column(Integer)
    per_member_limit: Mapped[int] = mapped_column(Integer)
    used_count: Mapped[int] = mapped_column(Integer)
    valid_from: Mapped[datetime.datetime] = mapped_column(TIMESTAMP(timezone=True))
    valid_to: Mapped[datetime.datetime] = mapped_column(TIMESTAMP(timezone=True))
    applicable_event_ids: Mapped[list[UUID]] = mapped_column(ARRAY(PGUUID(as_uuid=True)))


class DiscountCodeAmount(Base):
    __tablename__ = "discount_code_amount"
    __table_args__ = (
        PrimaryKeyConstraint("code_id", "currency", name="discount_code_amount_pkey"),
    )

    code_id: Mapped[UUID] = mapped_column(ForeignKey("discount_code.code_id", ondelete="CASCADE"))
    currency: Mapped[Currency] = mapped_column(_pg_enum(Currency, "currency"))
    amount_minor: Mapped[int] = mapped_column(BigInteger)

    amount = money_property("amount_minor", "currency")


class Order(Base):
    __tablename__ = "order"
    __table_args__ = (
        CheckConstraint(
            "discount_code_id IS NULL OR points_applied = 0", name="order_one_discount"
        ),
        UniqueConstraint("id", "currency", name="order_id_currency_key"),
    )

    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True)
    member_id: Mapped[UUID] = mapped_column(ForeignKey("member.user_id"))
    kind: Mapped[OrderKind] = mapped_column(_pg_enum(OrderKind, "order_kind"))
    currency: Mapped[Currency] = mapped_column(_pg_enum(Currency, "currency"))
    ticket_count: Mapped[int] = mapped_column(Integer)
    gross_minor: Mapped[int] = mapped_column(BigInteger)
    discount_code_id: Mapped[UUID | None] = mapped_column(ForeignKey("discount_code.code_id"))
    points_applied: Mapped[int] = mapped_column(Integer)
    discount_minor: Mapped[int] = mapped_column(BigInteger)
    amount_due_minor: Mapped[int] = mapped_column(BigInteger)
    status: Mapped[OrderStatus] = mapped_column(_pg_enum(OrderStatus, "order_status"))
    reference_code: Mapped[str] = mapped_column(Text, unique=True)
    hold_expires_at: Mapped[datetime.datetime | None] = mapped_column(TIMESTAMP(timezone=True))
    urgent: Mapped[bool] = mapped_column(Boolean)
    created_at: Mapped[datetime.datetime] = mapped_column(TIMESTAMP(timezone=True))

    gross = money_property("gross_minor", "currency")
    discount = money_property("discount_minor", "currency")
    amount_due = money_property("amount_due_minor", "currency")


class Ticket(Base):
    __tablename__ = "ticket"
    __table_args__ = (
        CheckConstraint(
            "holder_user_id IS NULL OR holder_email IS NOT NULL",
            name="ticket_linked_holder_has_email",
        ),
        # Constraint 8: the composite FKs that make currency mismatch unrepresentable.
        ForeignKeyConstraint(
            ["order_id", "currency"],
            ["order.id", "order.currency"],
            name="ticket_order_currency_fk",
        ),
        ForeignKeyConstraint(
            ["tier_id", "currency"],
            ["tier_price.tier_id", "tier_price.currency"],
            name="ticket_tier_currency_fk",
        ),
    )

    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True)
    order_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True))
    event_id: Mapped[UUID] = mapped_column(ForeignKey("event.id"))
    tier_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True))
    holder_user_id: Mapped[UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    holder_email: Mapped[str | None] = mapped_column(Text)
    holder_name: Mapped[str | None] = mapped_column(Text)
    currency: Mapped[Currency] = mapped_column(_pg_enum(Currency, "currency"))
    qr_token: Mapped[str | None] = mapped_column(Text, unique=True)
    wallet_pass_ref: Mapped[str | None] = mapped_column(Text)
    gifted_by: Mapped[UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    status: Mapped[TicketStatus] = mapped_column(_pg_enum(TicketStatus, "ticket_status"))
    issued_at: Mapped[datetime.datetime | None] = mapped_column(TIMESTAMP(timezone=True))


class PaymentProof(Base):
    __tablename__ = "payment_proof"

    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True)
    order_id: Mapped[UUID] = mapped_column(ForeignKey("order.id", ondelete="CASCADE"))
    image_ref: Mapped[str] = mapped_column(Text)
    uploaded_at: Mapped[datetime.datetime] = mapped_column(TIMESTAMP(timezone=True))


class PaymentVerification(Base):
    __tablename__ = "payment_verification"

    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True)
    order_id: Mapped[UUID] = mapped_column(ForeignKey("order.id"))
    officer_id: Mapped[UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    decision: Mapped[PaymentDecision] = mapped_column(_pg_enum(PaymentDecision, "payment_decision"))
    reason: Mapped[str | None] = mapped_column(Text)
    bank_reference: Mapped[str | None] = mapped_column(Text)
    decided_at: Mapped[datetime.datetime] = mapped_column(TIMESTAMP(timezone=True))


class Attendance(Base):
    __tablename__ = "attendance"

    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True)
    ticket_id: Mapped[UUID] = mapped_column(ForeignKey("ticket.id"))
    holder_user_id: Mapped[UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    event_id: Mapped[UUID] = mapped_column(ForeignKey("event.id"))
    checked_in_at: Mapped[datetime.datetime] = mapped_column(TIMESTAMP(timezone=True))
    method: Mapped[AttendMethod] = mapped_column(_pg_enum(AttendMethod, "attend_method"))
    scanned_by: Mapped[UUID | None] = mapped_column(PGUUID(as_uuid=True))
    device_id: Mapped[str | None] = mapped_column(Text)
    sync_status: Mapped[SyncStatus] = mapped_column(_pg_enum(SyncStatus, "sync_status"))


class WaitlistEntry(Base):
    __tablename__ = "waitlist_entry"

    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True)
    event_id: Mapped[UUID] = mapped_column(ForeignKey("event.id", ondelete="CASCADE"))
    member_id: Mapped[UUID] = mapped_column(ForeignKey("member.user_id"))
    position: Mapped[int] = mapped_column(Integer)
    claimed_at: Mapped[datetime.datetime | None] = mapped_column(TIMESTAMP(timezone=True))
    claim_expires_at: Mapped[datetime.datetime | None] = mapped_column(TIMESTAMP(timezone=True))


class PointsTransaction(Base):
    """Append-only ledger. Constraint 11: bare uuids, no FK to users, no relationship()."""

    __tablename__ = "points_transaction"

    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True)
    member_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True))
    type: Mapped[PointsTxnType] = mapped_column(_pg_enum(PointsTxnType, "points_txn_type"))
    amount: Mapped[int] = mapped_column(Integer)
    reason: Mapped[str] = mapped_column(Text)
    event_id: Mapped[UUID | None] = mapped_column(PGUUID(as_uuid=True))
    order_id: Mapped[UUID | None] = mapped_column(PGUUID(as_uuid=True))
    ticket_id: Mapped[UUID | None] = mapped_column(PGUUID(as_uuid=True))
    actor_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True))
    balance_after: Mapped[int] = mapped_column(Integer)
    created_at: Mapped[datetime.datetime] = mapped_column(TIMESTAMP(timezone=True))


class AuditLog(Base):
    """Append-only. Constraint 11: bare actor_id uuid, no FK, no names (§13.3)."""

    __tablename__ = "audit_log"

    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True)
    actor_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True))
    action: Mapped[str] = mapped_column(Text)
    entity_type: Mapped[str] = mapped_column(Text)
    entity_id: Mapped[UUID | None] = mapped_column(PGUUID(as_uuid=True))
    before: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    after: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    source: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime.datetime] = mapped_column(TIMESTAMP(timezone=True))


class IdempotencyKey(Base):
    """One row per (caller, Idempotency-Key). Replay returns the stored response (NFR-REL-01)."""

    __tablename__ = "idempotency_key"
    __table_args__ = (PrimaryKeyConstraint("user_id", "key", name="idempotency_key_pkey"),)

    user_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True))
    key: Mapped[str] = mapped_column(Text)
    endpoint: Mapped[str] = mapped_column(Text)
    request_hash: Mapped[str] = mapped_column(Text)
    state: Mapped[IdempotencyState] = mapped_column(_pg_enum(IdempotencyState, "idempotency_state"))
    status_code: Mapped[int | None] = mapped_column(Integer)
    # The raw body, so a replay reproduces the first response exactly — including a 204's
    # empty one, which must still be replayable.
    response_body: Mapped[str | None] = mapped_column(Text)
    response_headers: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    created_at: Mapped[datetime.datetime] = mapped_column(TIMESTAMP(timezone=True))


class CardTokenUse(Base):
    """One row per consumed member-card QR (F-MEM-02).

    The signed token's 5-minute TTL bounds a replay; this table is what prevents one.
    Insert-only to `app` — a consumed token must not be un-consumed. Swept hourly.
    """

    __tablename__ = "card_token_use"

    jti: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True)
    member_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True))
    verified_by: Mapped[UUID | None] = mapped_column(PGUUID(as_uuid=True))
    used_at: Mapped[datetime.datetime] = mapped_column(TIMESTAMP(timezone=True))


class AuditActor(Base):
    """Mutable, deletable — the only place an actor's identity lives (§13.3)."""

    __tablename__ = "audit_actor"

    actor_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True)
    name: Mapped[str] = mapped_column(Text)
    email: Mapped[str] = mapped_column(Text)
    role_at_time: Mapped[str] = mapped_column(Text)
    snapshot_at: Mapped[datetime.datetime] = mapped_column(TIMESTAMP(timezone=True))
