"""Signal handlers for automatic permission management.

This module connects Django signals to automatically assign and revoke
object-level permissions when book club memberships change.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from django.db.models.signals import post_delete, post_save
from django.dispatch import receiver

from core.models import BookClubMembership
from core.permissions import (
    assign_admin_permissions,
    assign_member_permissions,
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
        # New membership - assign appropriate permissions
        if instance.is_admin:
            assign_admin_permissions(instance)
        else:
            assign_member_permissions(instance)
    elif instance.is_admin:
        # Existing membership updated - sync permissions with is_admin status
        assign_admin_permissions(instance)
    else:
        # Still a member, but not admin anymore
        assign_member_permissions(instance)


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
