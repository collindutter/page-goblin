"""Signal handlers for automatic permission management.

This module connects Django signals to automatically assign and revoke
object-level permissions when book club memberships change.

Also handles automatic cleanup of uploaded image files when users or
book clubs are deleted or when images are replaced.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from django.contrib.auth.models import Group
from django.db.models.signals import post_delete, post_save, pre_delete, pre_save
from django.dispatch import receiver
from guardian.shortcuts import assign_perm

from core.models import BookClub, BookClubMembership, BookClubRole, User
from core.permissions import revoke_all_permissions

if TYPE_CHECKING:
    from typing import Any


@receiver(post_save, sender=BookClubMembership)
def handle_membership_saved(
    sender: type[BookClubMembership],  # noqa: ARG001
    instance: BookClubMembership,
    created: bool,  # noqa: FBT001
    **kwargs: Any,  # noqa: ANN401, ARG001
) -> None:
    """Add user to their role's group when membership is created or updated.

    Args:
        sender: The model class (BookClubMembership).
        instance: The membership instance that was saved.
        created: True if this is a new membership.
        **kwargs: Additional signal arguments.
    """
    if created:
        # New membership - add user to their role's group
        instance.role.group.user_set.add(instance.user)
    else:
        # Role might have changed - ensure user is in correct group
        # Remove from all other groups for this book club
        for role in instance.book_club.roles.exclude(id=instance.role.id):
            role.group.user_set.remove(instance.user)
        # Add to current role's group
        instance.role.group.user_set.add(instance.user)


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


@receiver(post_save, sender=BookClub)
def create_default_roles(
    sender: type[BookClub],  # noqa: ARG001
    instance: BookClub,
    created: bool,  # noqa: FBT001
    **kwargs: Any,  # noqa: ANN401, ARG001
) -> None:
    """Create default member and admin roles when book club is created.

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
        name=BookClubRole.MEMBER,
        is_default=True,
    )
    # Assign default member permissions
    assign_perm("core.view_book_club", member_group, instance)

    # Create admin role
    admin_group = Group.objects.create(name=f"BookClub-{instance.id}-admin")
    BookClubRole.objects.create(
        book_club=instance,
        group=admin_group,
        name=BookClubRole.ADMIN,
        is_default=False,
    )
    # Assign default admin permissions
    assign_perm("core.view_book_club", admin_group, instance)
    assign_perm("core.manage_book_club", admin_group, instance)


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
    if instance.group:
        instance.group.delete()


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
