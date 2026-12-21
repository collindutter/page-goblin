"""Transport-independent direct changes and atomic idempotency receipts."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from django.conf import settings
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import models, transaction
from django.utils import timezone

from core import models as domain
from core.club_settings_commands import ClubSettingsCommand
from core.meeting_commands import MeetingCommand
from core.poll_commands import PollCommand
from core.recommendation_commands import RecommendationCommand

ActionKind = Literal["poll", "meeting", "recommendation", "settings"]
COMMANDS: dict[str, type[PollCommand | MeetingCommand | RecommendationCommand | ClubSettingsCommand]] = {
    "poll": PollCommand,
    "meeting": MeetingCommand,
    "recommendation": RecommendationCommand,
    "settings": ClubSettingsCommand,
}
MAX_PAYLOAD_BYTES = 16_384
MAX_REQUEST_KEY_LENGTH = 512


@dataclass(frozen=True)
class ChangeRequest:
    """Transport-neutral operation arguments."""

    kind: ActionKind
    payload: dict


def _execute(kind: str, payload: dict, user: domain.User, book_club: domain.BookClub) -> dict[str, object]:
    if kind == "poll":
        return domain.BookClubPoll.objects.execute_agent_change(book_club, user, PollCommand.model_validate(payload))
    if kind == "meeting":
        return domain.Meeting.objects.execute_agent_change(book_club, user, MeetingCommand.model_validate(payload))
    if kind == "recommendation":
        return domain.BookRecommendation.objects.execute_agent_change(
            book_club, user, RecommendationCommand.model_validate(payload)
        )
    if kind == "settings":
        return domain.BookClubConfiguration.objects.execute_agent_change(
            book_club, user, ClubSettingsCommand.model_validate(payload)
        )
    msg = "Unknown change type."
    raise ValidationError(msg)


class ManagementActionManager(models.Manager["domain.ManagementAction"]):
    """Commit direct domain mutations and their retry receipts together."""

    @staticmethod
    def _require_member(user: domain.User, book_club: domain.BookClub) -> None:
        if not settings.MCP_WRITES_ENABLED:
            msg = "Changes through MCP are disabled."
            raise ValidationError(msg)
        if not domain.User.objects.filter(
            pk=user.pk, is_active=True, is_demo=False
        ).exists() or not book_club.is_member(user):
            raise PermissionDenied

    def execute(
        self,
        user: domain.User,
        book_club: domain.BookClub,
        change: ChangeRequest,
        *,
        request_key: str,
    ) -> dict[str, object]:
        """Execute once per actor, club and key; failures never reserve the key."""
        if not isinstance(request_key, str) or not request_key.strip() or len(request_key) > MAX_REQUEST_KEY_LENGTH:
            msg = "A bounded request key is required."
            raise ValidationError(msg)
        kind, payload = change.kind, change.payload
        if kind not in COMMANDS:
            msg = "Unknown change type."
            raise ValidationError(msg)
        command = COMMANDS[kind].model_validate(payload)
        if len(command.model_dump_json().encode()) > MAX_PAYLOAD_BYTES:
            msg = "This change is too large. Split it into smaller requests."
            raise ValidationError(msg)
        normalized = command.model_dump(mode="json", exclude_none=True, exclude_unset=True)
        with transaction.atomic():
            book_club = domain.BookClub.objects.select_for_update().get(pk=book_club.pk)
            self._require_member(user, book_club)
            existing = self.filter(user=user, book_club=book_club, request_key=request_key).first()
            if existing:
                if existing.kind != kind or existing.payload != normalized:
                    msg = "This request key already identifies a different change. Use a fresh key."
                    raise ValidationError(msg)
                if existing.completed_at is None:
                    msg = "This legacy request was not completed. Use a fresh key to execute a change."
                    raise ValidationError(msg)
                return existing.result
            result = _execute(kind, normalized, user, book_club)
            result["request_key"] = request_key
            result["summary"] = "Completed: " + str(result.get("summary", "change applied."))
            self.create(
                user=user,
                book_club=book_club,
                request_key=request_key,
                kind=kind,
                payload=normalized,
                result=result,
                completed_at=timezone.now(),
            )
            return result
