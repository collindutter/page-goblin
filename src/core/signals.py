"""Signal handlers for automatic permission management.

This module connects Django signals to automatically assign and revoke
object-level permissions when book club memberships change.

Also handles automatic cleanup of uploaded image files when users or
book clubs are deleted or when images are replaced.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from django.db.models.signals import post_delete, pre_delete, pre_save
from django.dispatch import receiver

from core.models import BookClub, BookClubMembership, User
from core.permissions import revoke_all_permissions

if TYPE_CHECKING:
    from typing import Any


# Note: Permission assignment is now handled explicitly by model methods:
# - BookClub.add_member() assigns permissions on membership creation
# - BookClubMembership.grant_admin() and remove_admin() manage admin permissions
# This signal is kept only for documentation and potential future use.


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
