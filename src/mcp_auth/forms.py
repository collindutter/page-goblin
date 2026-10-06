"""Consent choices are validated against this user's current memberships."""

from allauth.idp.oidc.forms import AuthorizationForm
from django import forms
from django.core.exceptions import ValidationError

from core.models import BookClub
from mcp_auth.config import READ_SCOPE


class ConsentForm(AuthorizationForm):
    """Always read by default; writes and clubs require explicit selection."""

    def __init__(self, *args: object, **kwargs: object) -> None:
        """Limit choices to the current member and read-only defaults."""
        user = kwargs["user"]
        super().__init__(*args, **kwargs)
        self.fields["scopes"].initial = [READ_SCOPE]
        self.fields["clubs"] = forms.ModelMultipleChoiceField(
            queryset=BookClub.objects.filter(memberships__user=user),
            widget=forms.CheckboxSelectMultiple,
            label="Clubs this app may access",
        )

    def clean_scopes(self) -> list[str]:
        """A usable grant always requires read access."""
        scopes = self.cleaned_data["scopes"]
        if READ_SCOPE not in scopes:
            message = "Read access is required."
            raise ValidationError(message)
        return scopes


class DisconnectForm(forms.Form):
    """Validate the grant identifier before an ownership-scoped lookup."""

    grant_id = forms.UUIDField()
