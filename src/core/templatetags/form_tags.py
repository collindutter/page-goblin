"""Template filters for form rendering."""

from typing import TYPE_CHECKING

from django import template

if TYPE_CHECKING:
    from django.forms import BoundField

register = template.Library()


@register.filter
def widget_type(field: BoundField) -> str:
    """Get the widget type name for a form field.

    Args:
        field: A BoundField instance from a Django form.

    Returns:
        The widget class name as a string (e.g., "Textarea", "Select", "TextInput").
    """
    return field.field.widget.__class__.__name__
