"""Transport-independent change proposals and transactional approvals."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import timedelta
from typing import TYPE_CHECKING, Literal

from django.conf import settings
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, models, transaction
from django.utils import timezone

from core import models as domain
from core.meeting_commands import MeetingCommand
from core.poll_commands import PollCommand

if TYPE_CHECKING:
    from core.models import ManagementAction

ActionKind = Literal["poll", "meeting"]
MAX_SUMMARY_LENGTH = 1600
MAX_PAYLOAD_BYTES = 16_384
MAX_REQUEST_KEY_LENGTH = 512


@dataclass(frozen=True)
class ChangeRequest:
    """Transport-neutral operation arguments."""

    kind: ActionKind
    payload: dict


def _preview(kind: str, payload: dict, user: domain.User, book_club: domain.BookClub) -> dict[str, str]:
    if kind == "poll":
        return domain.BookClubPoll.objects.preview_agent_change(book_club, user, PollCommand.model_validate(payload))
    if kind == "meeting":
        return domain.Meeting.objects.preview_agent_change(book_club, user, MeetingCommand.model_validate(payload))
    msg = "Unknown change type."
    raise ValidationError(msg)


def _execute(kind: str, payload: dict, user: domain.User, book_club: domain.BookClub) -> dict[str, object]:
    if kind == "poll":
        return domain.BookClubPoll.objects.execute_agent_change(book_club, user, PollCommand.model_validate(payload))
    if kind == "meeting":
        return domain.Meeting.objects.execute_agent_change(book_club, user, MeetingCommand.model_validate(payload))
    msg = "Unknown change type."
    raise ValidationError(msg)


class ManagementActionManager(models.Manager["ManagementAction"]):
    """Keep approvals, stale-state detection and retries below protocol adapters."""

    @staticmethod
    def _require_member(user: domain.User, book_club: domain.BookClub) -> None:
        if not settings.MCP_WRITES_ENABLED:
            msg = "Poll and meeting changes are disabled."
            raise ValidationError(msg)
        if not domain.User.objects.filter(
            pk=user.pk, is_active=True, is_demo=False
        ).exists() or not book_club.is_member(user):
            raise PermissionDenied

    def propose(
        self,
        user: domain.User,
        book_club: domain.BookClub,
        change: ChangeRequest,
        *,
        request_key: str,
    ) -> ManagementAction:
        """Freeze one validated change per authenticated interaction, without executing it."""
        self._require_member(user, book_club)
        if not request_key or len(request_key) > MAX_REQUEST_KEY_LENGTH:
            msg = "A bounded interaction key is required."
            raise ValidationError(msg)
        kind, payload = change.kind, change.payload
        if kind not in ("poll", "meeting"):
            msg = "Unknown change type."
            raise ValidationError(msg)
        command = PollCommand.model_validate(payload) if kind == "poll" else MeetingCommand.model_validate(payload)
        if len(command.model_dump_json().encode()) > MAX_PAYLOAD_BYTES:
            msg = "This change is too large. Split it into smaller requests."
            raise ValidationError(msg)
        normalized = command.model_dump(mode="json", exclude_none=True, exclude_unset=True)
        with transaction.atomic():
            book_club = domain.BookClub.objects.select_for_update().get(pk=book_club.pk)
            existing = self.filter(user=user, book_club=book_club, request_key=request_key).first()
            if existing:
                if existing.kind != kind or existing.payload != normalized:
                    msg = "This request key already identifies a different change. Use a fresh key."
                    raise ValidationError(msg)
                return existing
            preview = _preview(kind, normalized, user, book_club)
            if len(preview["summary"]) > MAX_SUMMARY_LENGTH:
                msg = "The preview is too long to confirm. Split this change into smaller requests."
                raise ValidationError(msg)
            return self.create(
                user=user,
                book_club=book_club,
                request_key=request_key,
                kind=kind,
                payload=normalized,
                summary=preview["summary"],
                version=preview["version"],
                expires_at=timezone.now() + timedelta(minutes=15),
            )

    def get_for_actor(self, user: domain.User, book_club: domain.BookClub, token: str) -> ManagementAction:
        """Look up an actor-scoped proposal without granting execution authority."""
        self._require_member(user, book_club)
        action = self.filter(user=user, book_club=book_club, token=token).first()
        if action is None:
            msg = "No matching change was found."
            raise ValidationError(msg)
        return action

    def resolve(
        self,
        user: domain.User,
        book_club: domain.BookClub,
        token: str,
        *,
        approve: bool,
    ) -> str:
        """Apply a trusted operator approval once, never an LLM-supplied boolean."""
        self._require_member(user, book_club)
        with transaction.atomic():
            action = self.select_for_update().filter(user=user, book_club=book_club, token=token).first()
            if action is None:
                return "No matching change was found. Ask for a new preview."
            return self._resolve_locked(action, user, book_club, approve=approve)

    def _resolve_locked(
        self,
        action: ManagementAction,
        user: domain.User,
        book_club: domain.BookClub,
        *,
        approve: bool,
    ) -> str:
        if action.status != "pending":
            return str(action.result.get("summary") or f"That change is already {action.status}.")
        if action.expires_at <= timezone.now():
            return self._finish(action, "expired", "That preview expired. Ask for a fresh one.")
        if not approve:
            return self._finish(action, "rejected", "Change rejected. Nothing was changed.")
        return self._apply(action, user, book_club)

    def _apply(self, action: ManagementAction, user: domain.User, book_club: domain.BookClub) -> str:
        try:
            with transaction.atomic():
                book_club = domain.BookClub.objects.select_for_update().get(pk=book_club.pk)
                preview = _preview(action.kind, action.payload, user, book_club)
                if preview["version"] != action.version:
                    return self._finish(action, "stale", "The underlying data changed. Ask for a new preview.")
                result = _execute(action.kind, action.payload, user, book_club)
                result["summary"] = "Completed: " + str(result.get("summary", "change applied."))
                action.result = result
                action.status = "completed"
                action.completed_at = timezone.now()
                action.save(update_fields=["result", "status", "completed_at"])
        except PermissionDenied:
            return self._finish(action, "failed", "Your permissions no longer allow this change. Nothing was changed.")
        except ValidationError as error:
            return self._finish(action, "failed", "Nothing was changed: " + "; ".join(error.messages))
        except ValueError, IntegrityError:
            return self._finish(action, "failed", "This change is no longer valid. Ask for a fresh preview.")
        return str(action.result.get("summary", "Change completed."))

    @staticmethod
    def _finish(action: ManagementAction, status: str, summary: str) -> str:
        action.status = status
        action.result = {"summary": summary}
        action.save(update_fields=["status", "result"])
        return summary
