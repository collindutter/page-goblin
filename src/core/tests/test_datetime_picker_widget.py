"""Deadline fields use the app's date picker while keeping the datetime-local value format."""

from datetime import datetime

import pytest

from core.forms import MeetingProposalForm, PollCreateForm, PollUpdateTimesForm
from core.widgets import DateTimePickerWidget


@pytest.mark.parametrize(
    ("form_class", "field_name"),
    [
        (MeetingProposalForm, "closes_at"),
        (PollCreateForm, "poll_opens_at"),
        (PollCreateForm, "poll_closes_at"),
        (PollUpdateTimesForm, "poll_opens_at"),
        (PollUpdateTimesForm, "poll_closes_at"),
    ],
)
def test_deadline_fields_use_the_picker(form_class, field_name):
    """Each deadline field is marked for the picker and stays a datetime-local input."""
    html = str(form_class()[field_name])

    assert isinstance(form_class.base_fields[field_name].widget, DateTimePickerWidget)
    assert "data-datetime-picker" in html
    assert 'type="datetime-local"' in html


def test_picker_renders_values_in_datetime_local_format():
    """A datetime renders as YYYY-MM-DDTHH:MM, the format the picker and the server both read."""
    html = DateTimePickerWidget().render("closes_at", datetime(2027, 1, 7, 19, 0))  # noqa: DTZ001

    assert 'value="2027-01-07T19:00"' in html
