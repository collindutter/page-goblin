"""Club settings changes for agents, checked by the same forms as the club's settings page."""

from __future__ import annotations

from importlib import import_module
from typing import TYPE_CHECKING

from django.core.exceptions import PermissionDenied, ValidationError

from core import models as domain

if TYPE_CHECKING:
    from types import ModuleType

    from django import forms

    from core.club_settings_commands import ClubSettingsCommand


def _form_errors(form: forms.Form) -> dict[str, list[str]]:
    return {
        ("settings" if name == "__all__" else name): [str(error) for error in errors]
        for name, errors in form.errors.items()
    }


class ClubSettingsManagementMixin:
    """Manager operations; callers supply identity, and only club admins may change settings."""

    def _forms(self) -> ModuleType:
        # forms imports models, so resolve it only after model class construction.
        return import_module("core.forms")

    def settings_for_agent(self, book_club: domain.BookClub) -> dict[str, object]:
        """The club's name, bylaws and settings as an agent reads and writes them."""
        config = book_club.get_configuration() or domain.BookClubConfiguration(book_club=book_club)
        values = {
            name: str(value) if isinstance(value, str) else value for name, value in config.settings_values().items()
        }
        return {"name": book_club.name, "bylaws": book_club.bylaws, **values}

    def execute_agent_change(
        self, book_club: domain.BookClub, actor: domain.User, command: ClubSettingsCommand
    ) -> dict[str, object]:
        """Change the given settings, as a club admin would on the settings page.

        Every part is checked before anything is saved, so a refused change saves nothing.
        """
        membership = book_club.get_membership(actor)
        if membership is None or not membership.is_admin:
            message = "Only club admins can change club settings."
            raise PermissionDenied(message)
        config = book_club.get_configuration() or domain.BookClubConfiguration.objects.create(book_club=book_club)
        given = command.model_dump(exclude_unset=True, exclude_none=True)
        checked = self._check_all(given, config)
        changed = self._apply_all(checked, book_club, config, actor)
        summary = f"Changed {', '.join(changed)}." if changed else "No settings changed; they already had those values."
        return {"summary": summary, "changed": changed, "settings": self.settings_for_agent(book_club)}

    def _check_all(self, given: dict, config: domain.BookClubConfiguration) -> list[tuple[str, dict]]:
        """Check each part the change touches with the settings page's own form, before anything is saved."""
        forms_module = self._forms()
        current = config.settings_values()
        checked: list[tuple[str, dict]] = []
        if "name" in given:
            checked.append(("name", self._check(forms_module.BookClubMetadataForm({"name": given["name"]}))))
        if "bylaws" in given:
            checked.append(("bylaws", self._check(forms_module.BookClubBylawsForm({"bylaws": given["bylaws"]}))))
        for part, fields, form_class in (
            ("voting_polls", config.VOTING_POLLS_FIELDS, forms_module.VotingPollsConfigForm),
            ("preferences", config.PREFERENCES_FIELDS, forms_module.PreferencesConfigForm),
        ):
            if given.keys() & set(fields):
                data = {name: given.get(name, current[name]) for name in fields}
                # The page posts nothing for an empty number or an unticked box, so leave those out too.
                data = {name: value for name, value in data.items() if value is not None and value is not False}
                checked.append((part, self._check(form_class(data))))
        return checked

    @staticmethod
    def _apply_all(
        checked: list[tuple[str, dict]],
        book_club: domain.BookClub,
        config: domain.BookClubConfiguration,
        actor: domain.User,
    ) -> list[str]:
        """Save the checked parts and return the names of the settings that changed."""
        changed: list[str] = []
        for part, cleaned in checked:
            if part == "name":
                changed.extend(["name"] if book_club.rename(cleaned["name"], actor) else [])
            elif part == "bylaws":
                changed.extend(["bylaws"] if book_club.set_bylaws(cleaned["bylaws"], actor) else [])
            else:
                before = config.settings_values()
                if part == "voting_polls":
                    config.apply_voting_polls(cleaned)
                else:
                    config.apply_preferences(cleaned, actor)
                config.refresh_from_db()
                after = config.settings_values()
                changed.extend(name for name in after if after[name] != before[name])
        return changed

    @staticmethod
    def _check(form: forms.Form) -> dict:
        if not form.is_valid():
            raise ValidationError(_form_errors(form))
        return form.cleaned_data
