"""Small interface for an authorized host. Never store or echo a transcript."""
from dataclasses import dataclass
import json
from pathlib import Path
from typing import Protocol
from uuid import UUID

from .events import digest


@dataclass(frozen=True)
class Permit:
    """Caller-supplied authority for one session. Never derive this from job data."""

    platform: str
    session_id: str
    workspace: Path
    expires_at: int  # UTC epoch seconds
    exclusive: bool = False
    allow_one_review: bool = False


@dataclass(frozen=True)
class Readiness:
    """Host-owned, non-generating check. Only an explicit idle result permits sending."""

    state: str  # idle, busy, blocked, unavailable, stopped
    check_after: int | None = None


@dataclass(frozen=True)
class Receipt:
    """An admission is weaker than an observed final reply."""

    status: str  # completed, unconfirmed, accepted, rejected, uncertain
    action: str | None = None


def review_action(event):
    """Use the same classification for a new notice and a saved reply."""
    if event["result"] in ("failed", "interrupted"):
        return "DIAGNOSE"
    if event["result"] != "passed" or event["review_required"]:
        return "INSPECT"
    return "REPORT"


@dataclass(frozen=True)
class Notice:
    request_id: str
    text: str
    marker: str
    action: str

    @classmethod
    def create(cls, event, destination):
        key = digest("wake-v1", event["id"], destination)
        request_id = str(UUID(hex=key[:32], version=5))
        marker = "AEDT-" + key[:16]
        action = review_action(event)
        text = (
            "AEDT Bridge issued a read-only review request for an existing job. "
            "Use only the following summary. Do not use tools, modify anything or start a solve. "
            "Choose DIAGNOSE for a failed or interrupted run, INSPECT for any other review "
            "flag or unchecked result, otherwise REPORT. Reply on the first line with "
            + marker + " followed by one space and the chosen uppercase word. "
            "On the second line give one short engineering check. "
            "A numerical pass alone cannot establish physical adequacy.\n"
            + json.dumps(event, separators=(",", ":"), sort_keys=True)
        )
        return cls(request_id, text, marker, action)

    def read_reply(self, text):
        if isinstance(text, str) and text.strip():
            lines = text.strip().splitlines()
            if lines[0].strip() == f"{self.marker} {self.action}" and any(s.strip() for s in lines[1:]):
                return Receipt("completed", self.action)
        return Receipt("unconfirmed")


class Connector(Protocol):
    platform: str

    def probe(self, permit: Permit) -> Readiness:
        """Confirm session ownership, availability and budget without prompting."""
        ...

    def deliver(self, permit: Permit, notice: Notice) -> Receipt:
        """Make at most one submission. Do not retry an ambiguous response."""
        ...
