"""Custom template tags for meeting functionality."""

from __future__ import annotations

from typing import TYPE_CHECKING

from django import template

if TYPE_CHECKING:
    from collections.abc import Hashable
    from typing import Any

register = template.Library()


@register.filter
def get_item(dictionary: dict[Hashable, Any] | None, key: Hashable) -> Any:  # noqa: ANN401
    """Get an item from a dictionary using bracket notation in templates.

    Usage: {{ my_dict|get_item:key }}

    Args:
        dictionary: The dictionary to access.
        key: The key to look up.

    Returns:
        The value at the key, or None if not found.
    """
    if dictionary is None:
        return None
    return dictionary.get(key)
