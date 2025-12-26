"""Signal handlers for automatic permission management.

This module connects Django signals to automatically assign and revoke
object-level permissions when book club memberships change.

Also handles automatic cleanup of uploaded image files when users or
book clubs are deleted or when images are replaced.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from django.db.models.signals import post_delete, post_save, pre_delete, pre_save
from django.dispatch import receiver

from core.models import BookClub, BookClubMembership, User
from core.permissions import (
    assign_admin_permissions,
    assign_member_permissions,
    revoke_admin_permissions,
    revoke_all_permissions,
)

if TYPE_CHECKING:
    from typing import Any


@receiver(post_save, sender=BookClubMembership)
def handle_membership_saved(
    sender: type[BookClubMembership],  # noqa: ARG001
    instance: BookClubMembership,
    created: bool,  # noqa: FBT001
    **kwargs: Any,  # noqa: ANN401, ARG001
) -> None:
    """Assign permissions when a membership is created or updated.

    Args:
        sender: The model class (BookClubMembership).
        instance: The membership instance that was saved.
        created: True if this is a new membership.
        **kwargs: Additional signal arguments.
    """
    if created:
        # New membership - assign permissions based on role
        if instance.role == BookClubMembership.Role.ADMIN:
            assign_admin_permissions(instance)
        else:
            assign_member_permissions(instance)
    elif instance.role == BookClubMembership.Role.ADMIN:
        # Existing membership updated - sync permissions with role
        assign_admin_permissions(instance)
    else:
        # Demote from admin to member - only need to revoke manage permission
        # (view permission is already present from when they were admin)
        revoke_admin_permissions(instance)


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
