"""Signal handlers for automatic permission management.

This module connects Django signals to automatically assign and revoke
object-level permissions when book club memberships change.

Also handles automatic cleanup of uploaded image files when users or
book clubs are deleted or when images are replaced.
"""

from __future__ import annotations

from collections import defaultdict
from typing import TYPE_CHECKING

from django.contrib.auth.models import Group
from django.db.models import Q
from django.db.models.signals import post_delete, post_save, pre_delete, pre_save
from django.dispatch import receiver
from guardian.shortcuts import assign_perm

from core.models import (
    BookClub,
    BookClubMembership,
    BookClubRating,
    BookClubRole,
    GlobalBookComparison,
    GlobalBookRanking,
    GlobalComparisonSession,
    User,
)
from core.permissions import (
    assign_role_to_membership,
    revoke_all_permissions,
)

if TYPE_CHECKING:
    from typing import Any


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
