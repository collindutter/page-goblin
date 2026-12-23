"""Club activity: the moments members care about, kept apart from the admin record.

The club feed (django-activity-stream ``Action`` rows) records everything that happens in a
club, including housekeeping like role changes, canceled polls and rotation resets. Members
see only the member moments (ratings, stickers, recommendations, new books, polls, meetings,
people joining, bylaws), with repeats of the same thing merged into one line, such as
"Ana and 3 others rated Dune". The full, unmerged log stays on the activity page for admins.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from actstream.models import Action
from django.db.models import Q

if TYPE_CHECKING:
    from datetime import datetime

    from django.db.models import QuerySet

    from core.models import BookClub

# Verbs members care about. Anything else (role changes, removals, canceled or reopened
# polls, rotation housekeeping, rating edits, renames) is admin record and only shows in
# the full log.
MEMBER_VERBS = frozenset(
    {
        "rated",
        "recommended",
        "set current book",
        "created book poll",
        "scheduled a meeting for",
        "joined via link",
        "added member",
        "added club bylaws",
        "updated the club bylaws",
    }
)
# Sticker verbs carry the sticker's name ("earned the First to Rate sticker for").
MEMBER_VERB_PREFIXES = ("earned the ",)

# How many recent member moments to look through when merging repeats for the Overview.
MERGE_WINDOW = 60


def member_verb_filter() -> Q:
    """Return a filter that keeps only the member moments of a club feed."""
    query = Q(verb__in=MEMBER_VERBS)
    for prefix in MEMBER_VERB_PREFIXES:
        query |= Q(verb__startswith=prefix)
    return query


def club_actions(book_club: BookClub, *, members_only: bool) -> QuerySet[Action]:
    """Return a club's feed, newest first.

    Args:
        book_club: The club whose feed to read.
        members_only: Keep only member moments (True) or the full admin log (False).

    Returns:
        Actions with their actor, target and club prefetched.
    """
    actions = Action.objects.filter(action_object_object_id=str(book_club.id))
    if members_only:
        actions = actions.filter(member_verb_filter())
    return (
        actions.select_related("actor_content_type", "target_content_type", "action_object_content_type")
        .prefetch_related("actor", "target", "action_object")
        .order_by("-timestamp")
    )


@dataclass
class ActivityGroup:
    """One line of the member feed: the same thing done by one or more members.

    Shaped like an ``Action`` (actor, verb, target, timestamp, action_object) so the
    activity feed component renders it the same way, plus the other members who did it.
    """

    actor: Any
    verb: str
    target: Any
    timestamp: datetime
    action_object: Any
    other_actors: list[Any] = field(default_factory=list)
    # How many more books or people the same member did this to, in a row ("and 3 more")
    more_targets: int = 0

    @property
    def others_count(self) -> int:
        """Return how many other members did the same thing."""
        return len(self.other_actors)

    @classmethod
    def from_action(cls, action: Action) -> ActivityGroup:
        """Return a one-action line for an unmerged action."""
        return cls(
            actor=action.actor,
            verb=action.verb,
            target=action.target,
            timestamp=action.timestamp,
            action_object=action.action_object,
        )


def _merge_key(activity: Action) -> tuple[str, int | None, str | None]:
    return (activity.verb, activity.target_content_type_id, activity.target_object_id)


def merge_repeats(actions: list[Action], limit: int) -> list[ActivityGroup]:
    """Merge actions that are the same thing (same verb, same book or person) into lines.

    Each line takes the time of its newest action, and its members are listed newest first,
    each once. Lines come out newest first.

    Args:
        actions: Actions, newest first.
        limit: Most lines to return.

    Returns:
        Up to ``limit`` merged lines.
    """
    groups: dict[tuple[str, int | None, str | None], ActivityGroup] = {}
    for activity in actions:
        key = _merge_key(activity)
        group = groups.get(key)
        if group is None:
            if len(groups) >= limit:
                continue
            groups[key] = ActivityGroup(
                actor=activity.actor,
                verb=activity.verb,
                target=activity.target,
                timestamp=activity.timestamp,
                action_object=activity.action_object,
            )
            continue
        actor = activity.actor
        if actor is not None and actor != group.actor and actor not in group.other_actors:
            group.other_actors.append(actor)
    return list(groups.values())


def merge_runs(lines: list[ActivityGroup]) -> list[ActivityGroup]:
    """Merge back-to-back lines where one member did the same thing to different books or people.

    "demo set current book A", "demo set current book B" and "demo set current book C" in a row
    become one line, "demo set current book A and 2 more", keeping the newest one's book and time.
    Lines that already name several members, or come from different clubs, stay apart.

    Args:
        lines: Feed lines, newest first.

    Returns:
        The lines with runs merged, newest first.
    """
    merged: list[ActivityGroup] = []
    for line in lines:
        previous = merged[-1] if merged else None
        if (
            previous is not None
            and line.actor is not None
            and line.actor == previous.actor
            and line.verb == previous.verb
            and line.action_object == previous.action_object
            and not line.other_actors
            and not previous.other_actors
        ):
            previous.more_targets += 1 + line.more_targets
            continue
        merged.append(line)
    return merged


def recent_member_activity(book_club: BookClub, limit: int) -> list[ActivityGroup]:
    """Return the club's latest member moments for the Overview, with repeats and runs merged.

    Args:
        book_club: The club whose feed to read.
        limit: Most lines to return.

    Returns:
        Up to ``limit`` merged lines, newest first.
    """
    actions = list(club_actions(book_club, members_only=True)[:MERGE_WINDOW])
    return merge_runs(merge_repeats(actions, MERGE_WINDOW))[:limit]
