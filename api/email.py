"""Outbound email port.

A port, not a provider: chunk 2 owns the `F-COM` catalogue and the real transactional
sender (PRD §14 — a real provider, never Supabase's built-in SMTP, because email is the
primary ticket delivery channel). Chunk 1 only needs invites to leave the building, so the
default adapter logs and the seam stays honest.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Protocol

logger = logging.getLogger("uttsa.email")


@dataclass(frozen=True)
class EmailMessage:
    to: str
    subject: str
    body: str


class EmailSender(Protocol):
    async def send(self, message: EmailMessage) -> None: ...


class LoggingEmailSender:
    """Development adapter. Records what would have been sent."""

    def __init__(self) -> None:
        self.sent: list[EmailMessage] = []

    async def send(self, message: EmailMessage) -> None:
        self.sent.append(message)
        logger.info("email to=%s subject=%s", message.to, message.subject)
