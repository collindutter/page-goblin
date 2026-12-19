"""Poll-manager business rules for confirmed changes and side-effect-free inspection."""

from __future__ import annotations

import hashlib
import json
import uuid
from dataclasses import dataclass
from importlib import import_module
from typing import TYPE_CHECKING, Any

from django.core.exceptions import PermissionDenied, ValidationError
from django.core.serializers.json import DjangoJSONEncoder
from django.db import transaction
from django.utils import timezone

from core import models as domain
from core.notifications import NotificationType, notify_user

if TYPE_CHECKING:
    from types import ModuleType

    from django.forms import Form

    from core.forms import VoteForm
    from core.poll_commands import PollBook, PollCommand

MAX_OFFSET = 10000


@dataclass
class _Context:
    club: domain.BookClub
    actor: domain.User
    membership: domain.BookClubMembership
    poll: domain.BookClubPoll | None


class PollManagementMixin:
    """Reusable manager operations; callers supply identity, never arbitrary nomination users."""

    def _forms(self) -> ModuleType:
        # forms imports models, so resolve it only after model class construction.
        return import_module("core.forms")

    def _can_manage(self, context: _Context) -> bool:
        membership = context.membership
        return (
            membership.role is not None
            and membership.role.book_club_id == context.club.pk
            and (membership.is_admin or membership.is_manager)
            and membership.can_manage_polls
        )

    def _notes_allowed(self, club: domain.BookClub) -> bool:
        config = club.get_configuration()
        return bool(config and config.allow_suggestion_notes)

    def _context(
        self, book_club: domain.BookClub, actor: domain.User, poll_id: uuid.UUID | None, *, lock: bool = False
    ) -> _Context:
        if poll_id is not None and not isinstance(poll_id, uuid.UUID):
            msg = "Poll ID must be a UUID."
            raise ValidationError(msg)
        clubs = domain.BookClub.objects.filter(pk=book_club.pk)
        if lock:
            clubs = clubs.select_for_update()
        club = clubs.first()
        fresh_actor = domain.User.objects.filter(pk=actor.pk, is_active=True).first()
        if club is None or fresh_actor is None:
            msg = "An active club member is required."
            raise PermissionDenied(msg)
        actor = fresh_actor
        memberships = club.memberships.select_related("role").filter(user=actor)
        if lock:
            memberships = memberships.select_for_update(of=("self",))
        membership = memberships.first()
        if membership is None:
            msg = "Club membership is required."
            raise PermissionDenied(msg)
        polls = domain.BookClubPoll.objects.filter(book_club=club)
        if lock:
            polls = polls.select_for_update()
        poll = polls.filter(pk=poll_id).first() if poll_id else None
        if poll_id and poll is None:
            msg = "Poll not found in your club."
            raise ValidationError(msg)
        context = _Context(club, actor, membership, poll)
        if (
            poll
            and poll.status == domain.BookClubPoll.Status.DRAFT
            and not (self._can_manage(context) or poll.is_poll_suggester(actor))
        ):
            msg = "This draft poll is not visible to you."
            raise PermissionDenied(msg)
        return context

    def _valid(self, form: Form) -> Form:
        if not form.is_valid():
            raise ValidationError({name: list(errors) for name, errors in form.errors.items()})
        return form

    def _draft(self, poll: domain.BookClubPoll) -> None:
        if poll.status != domain.BookClubPoll.Status.DRAFT or not poll.is_accepting_suggestions():
            msg = "This operation requires a draft still accepting suggestions."
            raise ValidationError(msg)
        if poll.votes.exists():
            msg = "Draft settings and nominations cannot change after votes exist."
            raise ValidationError(msg)

    def _eligible(self, club: domain.BookClub) -> list[domain.User]:
        """Match production selection eligibility without selecting or notifying anyone."""
        rotation = club.get_active_rotation() if club.is_rotation_enabled() else None
        users = (
            [item.membership.user for item in rotation.get_in_rotation_members()]
            if rotation
            else list(club.members.all())
        )
        return sorted((user for user in users if club.can_user_suggest(user)[0]), key=lambda user: user.pk)

    def _settings_form(self, context: _Context, command: PollCommand) -> Form:
        voting_type = (
            context.poll.voting_type if command.operation == "duplicate" and context.poll else command.voting_type
        )
        return self._valid(
            self._forms().PollCreateForm(
                {
                    "title": command.title,
                    "voting_type": voting_type,
                    "poll_opens_at": command.poll_opens_at,
                    "poll_closes_at": command.poll_closes_at,
                }
            )
        )

    def _option(self, context: _Context, command: PollCommand) -> domain.BookClubPollOption:
        option = (
            domain.BookClubPollOption.objects.filter(poll=context.poll, pk=command.option_id)
            .select_related("book")
            .first()
        )
        if option is None:
            msg = "Option not found in this poll."
            raise ValidationError(msg)
        if option.has_votes():
            msg = "An option with votes cannot be changed or removed."
            raise ValidationError(msg)
        if not self._can_manage(context) and option.added_by_user_id != context.actor.pk:
            msg = "You can only change your own nomination."
            raise PermissionDenied(msg)
        return option

    def _validate_nominations(self, context: _Context, command: PollCommand, poll: domain.BookClubPoll) -> None:
        self._draft(poll)
        if command.operation == "add_option" and not poll.can_user_add_option(context.actor):
            msg = "You are not eligible to add another nomination."
            raise PermissionDenied(msg)
        if command.operation in {"edit_option", "remove_option"}:
            self._option(context, command)
        if command.book:
            forms = self._forms()
            form_type = forms.PollOptionEditForm if command.operation == "edit_option" else forms.PollOptionForm
            self._valid(form_type(command.book.model_dump()))
            if command.book.note and not self._notes_allowed(context.club):
                msg = "This club doesn't allow suggestion notes."
                raise ValidationError(msg)

    def _validate_selection(self, context: _Context, command: PollCommand, poll: domain.BookClubPoll) -> None:
        self._draft(poll)
        config = context.club.get_configuration()
        if not config or config.poll_suggestor_type != domain.BookClubConfiguration.PollSuggesterType.PICK_X:
            msg = "This club does not use selected suggesters."
            raise ValidationError(msg)
        eligible = {user.pk for user in self._eligible(context.club)}
        limit = min(len(eligible), config.poll_suggestor_x or 0)
        if limit < 1:
            msg = "No eligible suggesters or no configured selection count."
            raise ValidationError(msg)
        if command.operation == "select_suggesters" and (
            not set(command.member_ids).issubset(eligible) or len(command.member_ids) > limit
        ):
            msg = "Choose eligible members, no more than the configured selection count."
            raise ValidationError(msg)
        if poll.options.exists():
            msg = "Remove existing nominations before replacing suggesters."
            raise ValidationError(msg)

    def _vote_form(self, context: _Context, command: PollCommand, poll: domain.BookClubPoll) -> VoteForm:
        if poll.status != domain.BookClubPoll.Status.ACTIVE or timezone.now() >= poll.poll_closes_at:
            msg = "Voting is not open."
            raise ValidationError(msg)
        allowed, reason = context.club.can_user_vote(context.actor)
        if not allowed:
            # A member held back only by "rate the current book" can vote by promising to finish it
            if not context.club.can_user_vote_with_promise(context.actor):
                raise PermissionDenied(reason)
            if not command.promise_to_finish:
                title = context.club.current_book.title if context.club.current_book else "the current book"
                msg = f"{reason} To vote now, promise to finish '{title}' by setting promise_to_finish to true."
                raise PermissionDenied(msg)
        if poll.voting_type == domain.BookClubPoll.VotingType.STANDARD:
            if len(command.ballot) != 1:
                msg = "Standard ballots require exactly one option."
                raise ValidationError(msg)
            data = {"option": str(command.ballot[0])}
        else:
            data = {
                "ranked_options": json.dumps(
                    [{"option_id": str(option_id), "rank": rank} for rank, option_id in enumerate(command.ballot, 1)]
                )
            }
        form = self._forms().VoteForm(data, poll=poll, user=context.actor)
        self._valid(form)
        return form

    def _needs_promise(self, context: _Context, command: PollCommand) -> bool:
        """Whether this vote makes a promise to finish the current book: asked for, and needed to vote."""
        return command.promise_to_finish and context.club.can_user_vote_with_promise(context.actor)

    def _validate_lifecycle(self, context: _Context, command: PollCommand, poll: domain.BookClubPoll) -> None:
        if command.operation == "open":
            self._draft(poll)
            if not poll.options.exists() or timezone.now() >= poll.poll_closes_at:
                msg = "Opening requires book options and a future closing time."
                raise ValidationError(msg)
        if command.operation == "close" and (
            poll.status != domain.BookClubPoll.Status.ACTIVE
            or not poll.votes.exists()
            or timezone.now() >= poll.poll_closes_at
        ):
            msg = "Closing early requires an active, unexpired poll with votes."
            raise ValidationError(msg)
        if command.operation == "cancel" and (poll.is_closed() or timezone.now() >= poll.poll_closes_at):
            msg = "Only a draft or active, unexpired poll can be canceled."
            raise ValidationError(msg)
        if command.operation == "finalize":
            if poll.status != domain.BookClubPoll.Status.CLOSED or not poll.options.exists() or not poll.votes.exists():
                msg = "Finalizing requires a closed (not canceled) poll with options and votes."
                raise ValidationError(msg)
            if context.club.current_book_history.filter(set_from_poll=poll).exists():
                msg = "This poll has already been finalized."
                raise ValidationError(msg)

    def _validate_initial(self, context: _Context, command: PollCommand) -> None:
        hypothetical = domain.BookClubPoll(book_club=context.club, poll_opens_at=command.poll_opens_at)
        for book in command.books:
            if not hypothetical.can_user_add_option(context.actor):
                msg = "You are not eligible to add initial nominations."
                raise PermissionDenied(msg)
            self._valid(self._forms().PollOptionForm(book.model_dump()))

    def _validate_settings_phase(self, context: _Context, command: PollCommand, poll: domain.BookClubPoll) -> None:
        if command.operation == "update":
            self._draft(poll)
        if command.operation != "duplicate":
            return
        selected = set(poll.selected_suggestors.values_list("pk", flat=True))
        if not selected:
            return
        config = context.club.get_configuration()
        eligible = {user.pk for user in self._eligible(context.club)}
        if (
            not config
            or config.poll_suggestor_type != domain.BookClubConfiguration.PollSuggesterType.PICK_X
            or not config.poll_suggestor_x
            or len(selected) > config.poll_suggestor_x
            or not selected.issubset(eligible)
        ):
            msg = "Copied suggesters no longer meet club eligibility/settings; create a fresh poll instead."
            raise ValidationError(msg)

    def _validate(self, context: _Context, command: PollCommand) -> None:
        if command.operation not in {"vote", "add_option", "edit_option", "remove_option"} and not self._can_manage(
            context
        ):
            msg = "An admin or manager with poll-management permission is required."
            raise PermissionDenied(msg)
        if command.operation in {"create", "update", "duplicate"}:
            self._settings_form(context, command)
        if command.operation == "create":
            self._validate_initial(context, command)
            return
        poll = context.poll
        if poll is None:
            msg = "A poll is required."
            raise ValidationError(msg)
        self._validate_settings_phase(context, command, poll)
        if command.operation in {"add_option", "edit_option", "remove_option"}:
            self._validate_nominations(context, command, poll)
        if command.operation in {"select_suggesters", "random_suggesters"}:
            self._validate_selection(context, command, poll)
        if command.operation == "vote":
            self._vote_form(context, command, poll)
        self._validate_lifecycle(context, command, poll)

    def _json(self, value: object) -> str:
        return json.dumps(value, cls=DjangoJSONEncoder, sort_keys=True, separators=(",", ":"))

    def _fingerprint(self, context: _Context, command: PollCommand) -> str:
        club = context.club
        poll = context.poll
        state = {
            "request": command.model_dump(mode="json"),
            "club": domain.BookClub.objects.filter(pk=club.pk).values().get(),
            "configuration": list(domain.BookClubConfiguration.objects.filter(book_club=club).values()),
            "members": list(club.memberships.order_by("pk").values()),
            "roles": list(club.memberships.order_by("pk").values("role__role_type", "user__is_active")),
            "history": list(club.current_book_history.order_by("pk").values()),
            "current_book": list(domain.Book.objects.filter(pk=club.current_book_id).values()),
            "history_titles": list(club.current_book_history.order_by("pk").values("book__title")),
            "ratings": list(club.ratings.order_by("pk").values()),
            "meetings": list(club.meetings.order_by("pk").values()),
            "rotations": list(club.rotations.order_by("pk").values()),
            "rotation_members": list(
                club.memberships.order_by("pk", "rotation_memberships__pk").values(
                    "id",
                    "rotation_memberships__is_in_rotation",
                    "rotation_memberships__rotation_id",
                )
            ),
            "poll": domain.BookClubPoll.objects.filter(pk=poll.pk).values().get() if poll else None,
            "options": list(
                poll.options.order_by("pk").values(
                    "id",
                    "book_id",
                    "option_index",
                    "added_by_user_id",
                    "book__title",
                    "book__author",
                    "book__url",
                    "book__open_library_key",
                    "book__cover_id",
                    "book__page_count",
                    "book__first_publish_year",
                    "note",
                )
            )
            if poll
            else [],
            "votes": list(
                poll.votes.order_by("pk", "vote_options__rank").values(
                    "id", "user_id", "vote_options__option_id", "vote_options__rank"
                )
            )
            if poll
            else [],
            "selected": list(poll.selected_suggestors.order_by("pk").values_list("pk", flat=True)) if poll else [],
            "eligible": [user.pk for user in self._eligible(club)],
        }
        return hashlib.sha256(self._json(state).encode()).hexdigest()

    def _describe_fields(self, context: _Context, command: PollCommand) -> str:
        fields = command.model_dump(
            mode="json", exclude_unset=True, exclude={"operation", "poll_id", "option_id", "promise_to_finish"}
        )
        labels = {
            "title": "Title",
            "voting_type": "Voting",
            "poll_opens_at": "Suggestions close",
            "poll_closes_at": "Voting closes",
            "timezone": "Timezone",
        }
        lines = []
        for key, value in fields.items():
            if key == "books":
                lines.append(
                    "Books: " + "; ".join(f"{book.title} by {book.author} ({book.url})" for book in command.books)
                )
            elif key == "book" and command.book:
                lines.append(f"Book: {command.book.title} by {command.book.author} ({command.book.url})")
            elif key == "member_ids":
                members = context.club.members.filter(pk__in=command.member_ids).order_by("pk")
                lines.append("Suggesters: " + ", ".join(user.get_full_name() or user.username for user in members))
            elif key == "ballot" and context.poll:
                options = {option.pk: option.book.title for option in context.poll.options.select_related("book")}
                lines.append("Your ranked ballot: " + " > ".join(options[pk] for pk in command.ballot))
            else:
                lines.append(f"{labels.get(key, key)}: {value}")
        return "\n".join(lines)

    def _summary(self, context: _Context, command: PollCommand) -> str:
        fields = self._describe_fields(context, command)
        target = context.poll.title if context.poll else "new poll"
        summary = f"{command.operation.replace('_', ' ').capitalize()} '{target}' in {context.club.name}.\n{fields}"
        if command.operation in {"edit_option", "remove_option"}:
            option = self._option(context, command)
            summary += f" Affects '{option.book.title}' by {option.book.author}; shared book metadata is preserved."
        if command.operation == "vote":
            summary += " Cast or replace only your own ballot, in the displayed rank order."
            if self._needs_promise(context, command) and context.club.current_book:
                summary += (
                    f" You promise to finish '{context.club.current_book.title}'; the club sees that your vote"
                    " rests on this promise."
                )
        if command.operation == "create":
            summary += " Eligible members may be notified of the suggestion window after commit."
        if command.operation == "duplicate":
            poll = context.poll
            if poll:
                selected = list(poll.selected_suggestors.order_by("pk").values_list("pk", flat=True))
                summary += (
                    f" Copy {poll.options.count()} source options, {poll.voting_type} voting and suggesters {selected};"
                    " do not cancel the source."
                )
        if command.operation == "random_suggesters":
            config = context.club.get_configuration()
            count = config.poll_suggestor_x if config else 0
            summary += f" Randomly select up to {count} eligible members at execution; notify selected members."
        if command.operation == "finalize":
            club = context.club
            closing = list(
                club.current_book_history.filter(closed_at__isnull=True)
                .exclude(book_id=club.current_book_id)
                .order_by("pk")
                .values_list("book__title", flat=True)
            )
            current = club.current_book.title if club.current_book else "none"
            summary += (
                " Use canonical election rules: standard highest first-choice total (ties follow model selection);"
                " RCV elimination, Borda tie-breaks,"
                " then random final ties. Winner is determined only at execution."
                f" Replace current book '{current}' ({club.current_book_id});"
                f" close older rating windows {closing}; notify club."
            )
        if command.operation in {"open", "close", "select_suggesters"}:
            summary += " Notify affected members after commit."
        return summary

    def preview_agent_change(
        self, book_club: domain.BookClub, actor: domain.User, command: PollCommand
    ) -> dict[str, str]:
        """Validate and describe a request without writes, transitions, notifications or random draws."""
        context = self._context(book_club, actor, command.poll_id)
        self._validate(context, command)
        return {"summary": self._summary(context, command), "version": self._fingerprint(context, command)}

    def _club_book(
        self,
        poll: domain.BookClubPoll,
        data: dict[str, Any],
        keep: domain.BookClubPollOption | None = None,
    ) -> domain.Book:
        """Return the club's Book for this suggestion, refusing a book the poll already has.

        Args:
            poll: The poll the suggestion is for.
            data: The cleaned book fields.
            keep: The option being edited, which may keep its own book.

        Returns:
            The club's existing Book for this title and author, or a new one.

        Raises:
            ValidationError: If another option in the poll already suggests this book.
        """
        book, _ = domain.Book.objects.find_or_create_in_club(poll.book_club, data)
        others = poll.options.exclude(pk=keep.pk) if keep else poll.options.all()
        if others.filter(book=book).exists():
            msg = f"'{book.title}' is already in this book poll."
            raise ValidationError(msg)
        return book

    def _add_book(self, poll: domain.BookClubPoll, book: PollBook, user: domain.User) -> domain.BookClubPollOption:
        data = self._valid(self._forms().PollOptionForm(book.model_dump())).cleaned_data
        club_book = self._club_book(poll, data)
        last = poll.options.order_by("-option_index").first()
        return domain.BookClubPollOption.objects.create(
            poll=poll,
            book=club_book,
            added_by_user=user,
            option_index=last.option_index + 1 if last else 1,
            note=(data["note"] or "").strip() if self._notes_allowed(poll.book_club) else "",
        )

    def _execute_settings(self, context: _Context, command: PollCommand) -> domain.BookClubPoll:
        data = self._settings_form(context, command).cleaned_data
        if command.operation == "duplicate" and context.poll:
            return domain.BookClubPoll.objects.duplicate_poll(
                source_poll=context.poll,
                owned_by_user=context.actor,
                poll_opens_at=data["poll_opens_at"],
                poll_closes_at=data["poll_closes_at"],
                title=data["title"],
            )
        if command.operation == "update" and context.poll:
            for name, value in data.items():
                setattr(context.poll, name, value)
            context.poll.save(update_fields=list(data))
            return context.poll
        poll = domain.BookClubPoll.objects.create_poll(
            book_club=context.club,
            owned_by_user=context.actor,
            **data,
        )
        for book in command.books:
            if not poll.can_user_add_option(context.actor):
                msg = "You cannot add another initial nomination."
                raise PermissionDenied(msg)
            self._add_book(poll, book, context.actor)
        config = context.club.get_configuration()
        if config and config.poll_suggestor_type == domain.BookClubConfiguration.PollSuggesterType.ONE_PER_MEMBER:
            for user in context.club.members.exclude(pk=context.actor.pk):
                if poll.can_user_add_option(user):
                    self._notify_selected(poll, user)
        return poll

    def _notify_selected(self, poll: domain.BookClubPoll, user: domain.User) -> None:
        transaction.on_commit(
            lambda: notify_user(
                user,
                NotificationType.POLL_SUGGESTOR_SELECTED,
                {"poll": poll, "book_club": poll.book_club},
            ),
            robust=True,
        )

    def _execute_option(self, context: _Context, command: PollCommand, poll: domain.BookClubPoll) -> dict[str, object]:
        if command.operation == "add_option" and command.book:
            option = self._add_book(poll, command.book, context.actor)
            return {"option_id": str(option.pk), "book_id": str(option.book_id)}
        option = self._option(context, command)
        if command.operation == "remove_option":
            option.delete()
            return {"removed_option_id": str(command.option_id)}
        if command.book:
            data = self._valid(self._forms().PollOptionEditForm(command.book.model_dump())).cleaned_data
            book = self._club_book(poll, data, keep=option)
            if book.pk == option.book_id:
                # Still the same book, so this corrects its details (same as the web form)
                book.title, book.author, book.url = data["title"], data["author"], data["url"]
                book.save(update_fields=["title", "author", "url"])
            option.book = book
            update_fields = ["book"]
            # Leaving the note out keeps it; notes only change while the club allows them (same as the web form)
            if command.book.note is not None and self._notes_allowed(context.club):
                option.note = (data["note"] or "").strip()
                update_fields.append("note")
            option.save(update_fields=update_fields)
        return {"option_id": str(option.pk), "book_id": str(option.book_id)}

    def _execute_existing(
        self, context: _Context, command: PollCommand, poll: domain.BookClubPoll
    ) -> dict[str, object]:
        user = context.actor
        if command.operation in {"add_option", "edit_option", "remove_option"}:
            return self._execute_option(context, command, poll)
        if command.operation == "vote":
            form = self._vote_form(context, command, poll)
            # Save the promise first so the vote is marked as resting on it
            promised = self._needs_promise(context, command)
            if promised:
                context.club.promise_to_finish_current_book(user)
            vote = domain.BookClubPollVote.objects.create_vote(poll, user, form.get_option_ranks())
            return {"vote_id": str(vote.pk), "promised_to_finish": promised}
        if command.operation == "select_suggesters":
            selected = [member for member in self._eligible(context.club) if member.pk in command.member_ids]
            poll.selected_suggestors.set(selected)
            for member in selected:
                self._notify_selected(poll, member)
            return {"selected_member_ids": [member.pk for member in selected]}
        if command.operation == "random_suggesters":
            return {"selected_member_ids": [member.pk for member in poll.select_random_suggesters(user)]}
        if command.operation == "finalize":
            winner, _ = poll.set_winner_as_current_book(user)
            return {"winner_option_id": str(winner.pk), "book_id": str(winner.book_id)} if winner else {}
        methods = {"open": poll.open_poll_early, "close": poll.close_poll_early, "cancel": poll.cancel_poll}
        methods[command.operation](user)
        return {"status": poll.status}

    @transaction.atomic
    def execute_agent_change(
        self, book_club: domain.BookClub, actor: domain.User, command: PollCommand
    ) -> dict[str, object]:
        """Revalidate and execute atomically; callers may add idempotency or interaction policy."""
        context = self._context(book_club, actor, command.poll_id, lock=True)
        self._validate(context, command)
        summary = self._summary(context, command)
        try:
            if command.operation in {"create", "update", "duplicate"}:
                poll = self._execute_settings(context, command)
                result: dict[str, object] = {}
            else:
                poll = context.poll
                if poll is None:
                    msg = "Poll is required."
                    raise ValidationError(msg)
                result = self._execute_existing(context, command, poll)
        except PermissionError as exc:
            raise PermissionDenied(str(exc)) from exc
        except ValueError as exc:
            raise ValidationError(str(exc)) from exc
        if command.operation == "finalize":
            winner = poll.options.select_related("book").get(pk=result["winner_option_id"])
            summary = f"Current book set to {winner.book.title} by {winner.book.author}, from '{poll.display_title}'."
        elif command.operation in {"random_suggesters", "select_suggesters"}:
            names = [user.get_full_name() or user.username for user in poll.selected_suggestors.order_by("pk")]
            summary = f"Selected suggesters for '{poll.display_title}': {', '.join(names)}."
        return {"summary": summary, "poll_id": str(poll.pk), **result}

    def _poll_detail(self, context: _Context, poll: domain.BookClubPoll) -> dict[str, object]:
        notes_allowed = self._notes_allowed(context.club)
        options = [
            {
                "id": str(option.pk),
                "index": option.option_index,
                "book_id": str(option.book_id),
                "title": option.book.title,
                "author": option.book.author,
                "url": option.book.url,
                # Hidden notes stay hidden, as on the ballot when the club turns notes off
                "note": option.note if notes_allowed else "",
                "added_by_user_id": option.added_by_user_id,
                "total_votes": option.get_total_votes(),
                "first_choice_votes": option.vote_options.filter(rank=1).count(),
            }
            for option in poll.options.select_related("book")
        ]
        own_vote = poll.get_user_vote(context.actor)
        finalized = context.club.current_book_history.filter(set_from_poll=poll).first()
        if finalized:
            winner = poll.options.filter(book_id=finalized.book_id).first()
        else:
            winner = (
                poll.calculate_winner()
                if poll.status == domain.BookClubPoll.Status.CLOSED and poll.votes.exists()
                else None
            )
        return {
            "id": str(poll.pk),
            "title": poll.title,
            "status": poll.status,
            "voting_type": poll.voting_type,
            "opens_at": poll.poll_opens_at.isoformat(),
            "closes_at": poll.poll_closes_at.isoformat(),
            "timezone": "UTC",
            "options": options,
            "vote_total": poll.votes.count(),
            "your_ballot": [str(option.pk) for option in own_vote.get_ranked_options()] if own_vote else [],
            "selected_member_ids": list(poll.selected_suggestors.order_by("pk").values_list("pk", flat=True)),
            "suggestions_per_member": poll.get_suggestions_per_member(),
            "suggestion_notes_allowed": notes_allowed,
            "winner_option_id": str(winner.pk) if winner else None,
            "finalized": finalized is not None,
            "result_note": "Recorded winner" if finalized else "Provisional canonical result; RCV ties may vary.",
        }

    def inspect_for_agent(
        self, book_club: domain.BookClub, actor: domain.User, poll_id: uuid.UUID | None = None, offset: int = 0
    ) -> dict[str, object]:
        """Read visible polls/history in pages of ten and expose scoped IDs, settings and results."""
        if isinstance(offset, bool) or not isinstance(offset, int) or not 0 <= offset <= MAX_OFFSET:
            msg = "Offset must be an integer between 0 and 10000."
            raise ValidationError(msg)
        context = self._context(book_club, actor, poll_id)
        club = context.club
        polls = domain.BookClubPoll.objects.filter(book_club=club).order_by("-poll_closes_at", "pk")
        if context.poll:
            visible = [context.poll]
        else:
            visible = [
                poll
                for poll in polls
                if poll.status != domain.BookClubPoll.Status.DRAFT
                or self._can_manage(context)
                or poll.is_poll_suggester(context.actor)
            ]
        page = visible[offset : offset + 10]
        config = club.get_configuration()
        return {
            "polls": [self._poll_detail(context, poll) for poll in page],
            "next_offset": offset + 10 if len(visible) > offset + 10 else None,
            "settings": (
                json.loads(self._json(domain.BookClubConfiguration.objects.filter(pk=config.pk).values().get()))
                if config
                else {}
            ),
            "eligible_suggesters": [
                {"id": user.pk, "name": user.get_full_name() or user.username} for user in self._eligible(club)
            ]
            if self._can_manage(context)
            else [],
            "can_manage_polls": self._can_manage(context),
            "can_vote_by_promising": club.can_user_vote_with_promise(context.actor),
        }
