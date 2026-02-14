"""Signal handlers for automatic permission management.

This module connects Django signals to automatically assign and revoke
object-level permissions when book club memberships change.

Also handles automatic cleanup of uploaded image files when users or
book clubs are deleted or when images are replaced.
"""

from __future__ import annotations

from collections import defaultdict
from typing import TYPE_CHECKING

from allauth.account.signals import user_logged_in, user_signed_up
from django.contrib.auth.models import Group
from django.db.models import Q
from django.db.models.signals import post_delete, post_save, pre_delete, pre_save
from django.dispatch import receiver
from guardian.shortcuts import assign_perm

from core.models import (
    BookClub,
    BookClubMembership,
    BookClubPoll,
    BookClubRating,
    BookClubRole,
    GlobalBookComparison,
    GlobalBookRanking,
    GlobalComparisonSession,
    Meeting,
    MeetingProposal,
    User,
)
from core.permissions import (
    assign_role_to_membership,
    revoke_all_permissions,
)

if TYPE_CHECKING:
    from typing import Any

    from django.http import HttpRequest


@receiver(post_save, sender=BookClub)
def create_default_roles(
    sender: type[BookClub],  # noqa: ARG001
    instance: BookClub,
    created: bool,  # noqa: FBT001
    **kwargs: Any,  # noqa: ANN401, ARG001
) -> None:
    """Create default member, manager, and admin roles when a book club is created.

    Args:
        sender: The model class (BookClub).
        instance: The book club instance that was saved.
        created: True if this is a new book club.
        **kwargs: Additional signal arguments.
    """
    if not created:
        return

    # Create member role
    member_group = Group.objects.create(name=f"BookClub-{instance.id}-member")
    BookClubRole.objects.create(
        book_club=instance,
        group=member_group,
        role_type=BookClubRole.RoleType.MEMBER,
    )
    # Assign member permissions to group
    assign_perm("core.view_book_club", member_group, instance)

    # Create manager role
    manager_group = Group.objects.create(name=f"BookClub-{instance.id}-manager")
    BookClubRole.objects.create(
        book_club=instance,
        group=manager_group,
        role_type=BookClubRole.RoleType.MANAGER,
    )
    # Assign manager permissions to group (polls, meetings, current book)
    assign_perm("core.view_book_club", manager_group, instance)
    assign_perm("core.manage_polls", manager_group, instance)
    assign_perm("core.manage_meetings", manager_group, instance)
    assign_perm("core.set_current_book", manager_group, instance)

    # Create admin role
    admin_group = Group.objects.create(name=f"BookClub-{instance.id}-admin")
    BookClubRole.objects.create(
        book_club=instance,
        group=admin_group,
        role_type=BookClubRole.RoleType.ADMIN,
    )
    # Assign all permissions to admin group (including legacy manage_book_club)
    assign_perm("core.view_book_club", admin_group, instance)
    assign_perm("core.manage_polls", admin_group, instance)
    assign_perm("core.manage_meetings", admin_group, instance)
    assign_perm("core.set_current_book", admin_group, instance)
    assign_perm("core.manage_members", admin_group, instance)
    assign_perm("core.manage_club_settings", admin_group, instance)
    assign_perm("core.manage_book_club", admin_group, instance)  # backward compat


@receiver(post_delete, sender=BookClubRole)
def cleanup_role_group(
    sender: type[BookClubRole],  # noqa: ARG001
    instance: BookClubRole,
    **kwargs: Any,  # noqa: ANN401, ARG001
) -> None:
    """Delete the associated Group when a BookClubRole is deleted.

    Args:
        sender: The model class (BookClubRole).
        instance: The role instance that was deleted.
        **kwargs: Additional signal arguments.
    """
    if instance.group_id:
        # Group may have already been deleted by cascade
        Group.objects.filter(id=instance.group_id).delete()


@receiver(post_save, sender=BookClubMembership)
def handle_membership_saved(
    sender: type[BookClubMembership],  # noqa: ARG001
    instance: BookClubMembership,
    created: bool,  # noqa: ARG001, FBT001
    **kwargs: Any,  # noqa: ANN401, ARG001
) -> None:
    """Assign permissions when a membership is created or updated.

    Uses role-based group assignment to add the user to the appropriate group.

    Args:
        sender: The model class (BookClubMembership).
        instance: The membership instance that was saved.
        created: True if this is a new membership.
        **kwargs: Additional signal arguments.
    """
    if instance.role:
        assign_role_to_membership(instance, instance.role)


@receiver(post_delete, sender=BookClubMembership)
def handle_membership_deleted(
    sender: type[BookClubMembership],  # noqa: ARG001
    instance: BookClubMembership,
    **kwargs: Any,  # noqa: ANN401, ARG001
) -> None:
    """Revoke all permissions when a membership is deleted.

    Args:
        sender: The model class (BookClubMembership).
        instance: The membership instance that was deleted.
        **kwargs: Additional signal arguments.
    """
    revoke_all_permissions(instance)


@receiver(pre_delete, sender=User)
def delete_user_profile_picture(
    sender: type[User],  # noqa: ARG001
    instance: User,
    **kwargs: Any,  # noqa: ANN401, ARG001
) -> None:
    """Delete profile picture file when user is deleted.

    Args:
        sender: The model class (User).
        instance: The user instance being deleted.
        **kwargs: Additional signal arguments.
    """
    if instance.profile_picture:
        instance.profile_picture.delete(save=False)


@receiver(pre_save, sender=User)
def delete_old_profile_picture_on_update(
    sender: type[User],  # noqa: ARG001
    instance: User,
    **kwargs: Any,  # noqa: ANN401, ARG001
) -> None:
    """Delete old profile picture when user uploads a new one.

    Args:
        sender: The model class (User).
        instance: The user instance being saved.
        **kwargs: Additional signal arguments.
    """
    if not instance.pk:
        return  # New instance

    try:
        old_instance = User.objects.get(pk=instance.pk)
    except User.DoesNotExist:
        return

    # If profile picture changed and old one exists, delete it
    if old_instance.profile_picture and old_instance.profile_picture != instance.profile_picture:
        old_instance.profile_picture.delete(save=False)


@receiver(user_signed_up)
def track_user_signup(
    sender: type,  # noqa: ARG001
    request: HttpRequest,  # noqa: ARG001
    user: User,
    **kwargs: Any,  # noqa: ANN401, ARG001
) -> None:
    """Track user signup in PostHog.

    Args:
        sender: The sender class.
        request: The HTTP request.
        user: The newly created user.
        **kwargs: Additional signal arguments.
    """
    import posthog  # noqa: PLC0415

    if posthog.disabled:
        return

    with posthog.new_context():
        posthog.identify_context(str(user.id))
        posthog.capture(
            "user_signed_up",
            properties={
                "signup_method": "email",
                "$set": {"email": user.email, "name": user.get_full_name()},
            },
        )


@receiver(user_logged_in)
def track_user_login(
    sender: type,  # noqa: ARG001
    request: HttpRequest,  # noqa: ARG001
    user: User,
    **kwargs: Any,  # noqa: ANN401, ARG001
) -> None:
    """Track user login in PostHog and update person properties.

    Args:
        sender: The sender class.
        request: The HTTP request.
        user: The user who logged in.
        **kwargs: Additional signal arguments.
    """
    import posthog  # noqa: PLC0415

    if posthog.disabled:
        return

    with posthog.new_context():
        posthog.identify_context(str(user.id))
        posthog.capture(
            "user_logged_in",
            properties={
                "$set": {"email": user.email, "name": user.get_full_name()},
            },
        )


@receiver(pre_delete, sender=BookClub)
def delete_club_picture(
    sender: type[BookClub],  # noqa: ARG001
    instance: BookClub,
    **kwargs: Any,  # noqa: ANN401, ARG001
) -> None:
    """Delete club picture file when book club is deleted.

    Args:
        sender: The model class (BookClub).
        instance: The book club instance being deleted.
        **kwargs: Additional signal arguments.
    """
    if instance.club_picture:
        instance.club_picture.delete(save=False)


@receiver(pre_save, sender=BookClub)
def delete_old_club_picture_on_update(
    sender: type[BookClub],  # noqa: ARG001
    instance: BookClub,
    **kwargs: Any,  # noqa: ANN401, ARG001
) -> None:
    """Delete old club picture when club uploads a new one.

    Args:
        sender: The model class (BookClub).
        instance: The book club instance being saved.
        **kwargs: Additional signal arguments.
    """
    if not instance.pk:
        return  # New instance

    try:
        old_instance = BookClub.objects.get(pk=instance.pk)
    except BookClub.DoesNotExist:
        return

    # If club picture changed and old one exists, delete it
    if old_instance.club_picture and old_instance.club_picture != instance.club_picture:
        old_instance.club_picture.delete(save=False)


@receiver(pre_delete, sender=BookClub)
def cleanup_global_rankings_on_club_delete(
    sender: type[BookClub],  # noqa: ARG001
    instance: BookClub,
    **kwargs: Any,  # noqa: ANN401, ARG001
) -> None:
    """Clean up orphaned global ranking data when a book club is deleted.

    For each user who had ratings in this club, find books they rated ONLY
    in this club (not in any other club) and remove them from global rankings.

    Args:
        sender: The model class (BookClub).
        instance: The book club instance being deleted.
        **kwargs: Additional signal arguments.
    """
    # Get all ratings in this club, grouped by user
    ratings = BookClubRating.objects.filter(
        book_club=instance,
        rating__isnull=False,
    ).values("rated_by_user_id", "book_id")

    users_books_in_club: dict = defaultdict(set)
    for rating in ratings:
        users_books_in_club[rating["rated_by_user_id"]].add(rating["book_id"])

    if not users_books_in_club:
        return  # No ratings to clean up

    users_to_rebuild = []

    for user_id, club_books in users_books_in_club.items():
        # Find books rated in OTHER clubs
        other_club_books = set(
            BookClubRating.objects.filter(
                rated_by_user_id=user_id,
                rating__isnull=False,
            )
            .exclude(book_club=instance)
            .values_list("book_id", flat=True)
        )

        # Orphaned = books only rated in this club
        orphaned_books = club_books - other_club_books

        if orphaned_books:
            # Delete comparisons where orphaned book is winner or loser
            GlobalBookComparison.objects.filter(user_id=user_id).filter(
                Q(winner_id__in=orphaned_books) | Q(loser_id__in=orphaned_books)
            ).delete()

            # Delete rankings for orphaned books
            GlobalBookRanking.objects.filter(user_id=user_id, book_id__in=orphaned_books).delete()

            # Delete active sessions for orphaned books
            GlobalComparisonSession.objects.filter(user_id=user_id, book_to_rank_id__in=orphaned_books).delete()

            users_to_rebuild.append(user_id)

    # Rebuild rankings for affected users
    for user in User.objects.filter(id__in=users_to_rebuild):
        GlobalBookRanking.objects.rebuild_from_comparisons(user)


# =============================================================================
# Time Change Signal Handlers for Immediate Notifications
# =============================================================================
# These handlers trigger immediate reminder notifications when event times
# are changed to be within the notification window (less than 1 hour away).
# This handles the edge case where times are shortened and the periodic
# scheduler might miss the notification window.


def _send_immediate_suggestion_reminder(poll: BookClubPoll) -> None:
    """Send immediate suggestion closing reminder to eligible suggesters.

    Args:
        poll: The poll to send reminders for.
    """
    from core.models import BookClubConfiguration  # noqa: PLC0415
    from core.notifications import NotificationType, notify_user  # noqa: PLC0415
    from core.notifications.models import SentReminderRecord  # noqa: PLC0415

    config = poll.book_club.get_configuration()

    # Skip ADMIN_CONTROLLED polls - no reminders for regular members
    if not config or config.poll_suggestor_type == BookClubConfiguration.PollSuggesterType.ADMIN_CONTROLLED:
        return

    # Determine who should be reminded based on suggester type
    if config.poll_suggestor_type == BookClubConfiguration.PollSuggesterType.PICK_X:
        potential_suggesters = poll.selected_suggestors.all()
    else:
        # ONE_PER_MEMBER
        potential_suggesters = poll.book_club.members.all()

    for member in potential_suggesters:
        if not poll.can_user_add_option(member):
            continue  # Already suggested or not eligible

        if not SentReminderRecord.objects.has_been_sent(poll, "suggestion_closing_soon", member):
            context = {"poll": poll, "book_club": poll.book_club}
            if notify_user(member, NotificationType.POLL_SUGGESTION_CLOSING_SOON, context):
                SentReminderRecord.objects.record_sent(poll, "suggestion_closing_soon", member)


def _send_immediate_poll_reminder(poll: BookClubPoll) -> None:
    """Send immediate poll closing reminder to eligible users.

    Args:
        poll: The poll to send reminders for.
    """
    from core.notifications import NotificationType, notify_user  # noqa: PLC0415
    from core.notifications.models import SentReminderRecord  # noqa: PLC0415

    # Get non-voters who haven't been notified
    voters = poll.votes.values_list("user_id", flat=True)
    non_voters = poll.book_club.members.exclude(id__in=voters)

    for member in non_voters:
        if not SentReminderRecord.objects.has_been_sent(poll, "poll_closing_soon", member):
            context = {"poll": poll, "book_club": poll.book_club}
            if notify_user(member, NotificationType.POLL_CLOSING_SOON, context):
                SentReminderRecord.objects.record_sent(poll, "poll_closing_soon", member)


def _send_immediate_proposal_reminder(proposal: MeetingProposal) -> None:
    """Send immediate proposal closing reminder to eligible users.

    Args:
        proposal: The proposal to send reminders for.
    """
    from core.notifications import NotificationType, notify_user  # noqa: PLC0415
    from core.notifications.models import SentReminderRecord  # noqa: PLC0415

    # Get non-responders who haven't been notified
    responders = proposal.availabilities.values_list("user_id", flat=True).distinct()
    non_responders = proposal.book_club.members.exclude(id__in=responders)

    for member in non_responders:
        if not SentReminderRecord.objects.has_been_sent(proposal, "proposal_closing_soon", member):
            context = {"proposal": proposal, "book_club": proposal.book_club}
            if notify_user(member, NotificationType.MEETING_PROPOSAL_CLOSING_SOON, context):
                SentReminderRecord.objects.record_sent(proposal, "proposal_closing_soon", member)


def _send_immediate_meeting_reminder(meeting: Meeting) -> None:
    """Send immediate meeting reminder to all members.

    Args:
        meeting: The meeting to send reminders for.
    """
    from core.notifications import NotificationType, notify_user  # noqa: PLC0415
    from core.notifications.models import SentReminderRecord  # noqa: PLC0415

    for member in meeting.book_club.members.all():
        if not SentReminderRecord.objects.has_been_sent(meeting, "meeting_reminder", member):
            context = {"meeting": meeting, "book_club": meeting.book_club}
            if notify_user(member, NotificationType.MEETING_REMINDER, context):
                SentReminderRecord.objects.record_sent(meeting, "meeting_reminder", member)


@receiver(pre_save, sender=BookClubPoll)
def handle_poll_time_change(
    sender: type[BookClubPoll],  # noqa: ARG001
    instance: BookClubPoll,
    **kwargs: Any,  # noqa: ANN401, ARG001
) -> None:
    """Send immediate notification if poll times changed to within threshold.

    Handles two cases:
    - DRAFT polls: poll_opens_at (suggestion window end) changed to within 1 hour
    - ACTIVE polls: poll_closes_at (voting end) changed to within 1 hour

    Args:
        sender: The model class (BookClubPoll).
        instance: The poll instance being saved.
        **kwargs: Additional signal arguments.
    """
    from datetime import timedelta  # noqa: PLC0415

    from django.utils import timezone  # noqa: PLC0415

    if not instance.pk:
        return  # New instance

    try:
        old = BookClubPoll.objects.get(pk=instance.pk)
    except BookClubPoll.DoesNotExist:
        return

    now = timezone.now()

    # Check for suggestion window changes (DRAFT polls)
    if instance.status == BookClubPoll.Status.DRAFT and old.poll_opens_at != instance.poll_opens_at:
        time_until_open = instance.poll_opens_at - now
        if timedelta(0) < time_until_open <= timedelta(hours=1):
            _send_immediate_suggestion_reminder(instance)

    # Check for voting window changes (ACTIVE polls)
    if instance.status == BookClubPoll.Status.ACTIVE and old.poll_closes_at != instance.poll_closes_at:
        time_until_close = instance.poll_closes_at - now
        if timedelta(0) < time_until_close <= timedelta(hours=1):
            _send_immediate_poll_reminder(instance)


@receiver(pre_save, sender=MeetingProposal)
def handle_proposal_time_change(
    sender: type[MeetingProposal],  # noqa: ARG001
    instance: MeetingProposal,
    **kwargs: Any,  # noqa: ANN401, ARG001
) -> None:
    """Send immediate notification if proposal close time changed to within 1 hour.

    Args:
        sender: The model class (MeetingProposal).
        instance: The proposal instance being saved.
        **kwargs: Additional signal arguments.
    """
    from datetime import timedelta  # noqa: PLC0415

    from django.utils import timezone  # noqa: PLC0415

    if not instance.pk:
        return  # New instance

    try:
        old = MeetingProposal.objects.get(pk=instance.pk)
    except MeetingProposal.DoesNotExist:
        return

    # Check if closes_at changed
    if old.closes_at == instance.closes_at:
        return

    if instance.status != MeetingProposal.Status.OPEN:
        return

    time_until_close = instance.closes_at - timezone.now()
    if timedelta(0) < time_until_close <= timedelta(hours=1):
        _send_immediate_proposal_reminder(instance)


@receiver(pre_save, sender=Meeting)
def handle_meeting_time_change(
    sender: type[Meeting],  # noqa: ARG001
    instance: Meeting,
    **kwargs: Any,  # noqa: ANN401, ARG001
) -> None:
    """Send immediate notification if meeting time changed to within 2 hours.

    Args:
        sender: The model class (Meeting).
        instance: The meeting instance being saved.
        **kwargs: Additional signal arguments.
    """
    from datetime import timedelta  # noqa: PLC0415

    from django.utils import timezone  # noqa: PLC0415

    if not instance.pk:
        return  # New instance

    try:
        old = Meeting.objects.get(pk=instance.pk)
    except Meeting.DoesNotExist:
        return

    # Check if meeting_at changed
    if old.meeting_at == instance.meeting_at:
        return

    time_until_meeting = instance.meeting_at - timezone.now()
    if timedelta(0) < time_until_meeting <= timedelta(hours=2):
        _send_immediate_meeting_reminder(instance)
