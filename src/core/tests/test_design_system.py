"""Rendered contracts for the owned UI components."""

from html.parser import HTMLParser
from http import HTTPStatus

import pytest
from django import forms
from django.template.loader import render_to_string
from django.urls import reverse

from core.widgets import ProgressSliderWidget, StarRatingWidget


class Elements(HTMLParser):
    """Collect attributes from rendered HTML, including boolean attributes."""

    def __init__(self, html: str) -> None:
        """Parse a rendered response or widget."""
        super().__init__()
        self.tags: list[tuple[str, dict[str, str | None]]] = []
        self.feed(html)

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        """Record an element."""
        self.tags.append((tag, dict(attrs)))

    def select(self, tag: str) -> list[dict[str, str | None]]:
        """Return attributes for one element type."""
        return [attrs for name, attrs in self.tags if name == tag]


@pytest.mark.parametrize(
    "route",
    ["index", "account_login", "account_signup"],
)
def test_public_pages_load_owned_styles(client, db, route):
    """Public entrances use the compiled stylesheet and allow zoom."""
    response = client.get(reverse(route))
    assert response.status_code == HTTPStatus.OK
    elements = Elements(response.content.decode())
    styles = [element.get("href", "") for element in elements.select("link")]
    assert any("src/output.css" in str(style) for style in styles)
    assert not any("global.css" in str(style) or "daisyui" in str(style) for style in styles)
    viewport = next(element["content"] for element in elements.select("meta") if element.get("name") == "viewport")
    assert "user-scalable=no" not in str(viewport)
    assert "maximum-scale=1" not in str(viewport)
    assert elements.select("main")
    assert len(elements.select("h1")) == 1


@pytest.mark.parametrize(
    "route",
    ["index", "user_ratings", "global_activity_list", "book_club_create", "account_profile", "feedback"],
)
def test_authenticated_pages_keep_navigation(client, user, route):
    """Shared navigation and main landmark survive every page layout."""
    client.force_login(user)
    response = client.get(reverse(route))
    assert response.status_code == HTTPStatus.OK
    elements = Elements(response.content.decode())
    assert len(elements.select("main")) == 1
    assert any(nav.get("aria-label") == "Main navigation" for nav in elements.select("nav"))
    hrefs = {element.get("href") for element in elements.select("a")}
    assert {reverse("index"), reverse("user_ratings"), reverse("global_activity_list")} <= hrefs
    assert reverse("account_logout") in {form.get("action") for form in elements.select("form")}
    if route == "index":
        assert any(
            anchor.get("href") == reverse("book_club_create") and "pg-btn" in str(anchor.get("class", "")).split()
            for anchor in elements.select("a")
        )
    legacy = {"btn", "card", "alert", "badge", "input", "label", "menu", "drawer", "dropdown", "toggle"}
    for _, element in elements.tags:
        assert not legacy.intersection(str(element.get("class", "")).split())


def test_club_tabs_preserve_names_and_panels(client, user, book_club, book):
    """Tab bindings and real book content survive the component migration."""
    book_club.current_book = book
    book_club.save(update_fields=["current_book"])
    client.force_login(user)
    response = client.get(reverse("book_club_detail", args=[book_club.id]))
    assert response.status_code == HTTPStatus.OK
    elements = Elements(response.content.decode())
    tabs = [element for element in elements.select("input") if "pg-tab" in str(element.get("class", "")).split()]
    assert [tab.get("aria-label") for tab in tabs] == [
        "This read",
        "Choose next",
        "Meet",
        "Shelf",
        "People",
        "Organize",
    ]
    assert all(tab.get("type") == "radio" and tab.get("name") == "book_club_tabs" for tab in tabs)
    assert all(tab.get("data-bind") == "activeTab" for tab in tabs)
    assert [tab.get("value") for tab in tabs] == ["overview", "choose", "meetings", "books", "members", "admin"]
    books_html = response.content.decode().split('aria-label="This read"', 1)[1].split('aria-label="Choose next"', 1)[0]
    assert book.title in books_html
    assert any(
        str(anchor.get("href", "")).startswith(reverse("book_detail", args=[book_club.id, book.id]))
        for anchor in Elements(books_html).select("a")
    )
    panels = [
        element for element in elements.select("div") if "pg-tab-content" in str(element.get("class", "")).split()
    ]
    assert len(panels) == len(tabs)


@pytest.mark.parametrize("rating", [None, 0.5, 3.5, 5])
def test_half_star_widget_renders_submittable_choices(rating):
    """Every half-star remains a labeled radio; only the saved value is checked."""
    widget = StarRatingWidget()
    elements = Elements(widget.render("rating", rating))
    inputs = elements.select("input")
    assert len(inputs) == 10
    assert [float(str(item["value"])) for item in inputs] == [0.5, 1, 1.5, 2, 2.5, 3, 3.5, 4, 4.5, 5]
    assert all(item.get("type") == "radio" and item.get("name") == "rating" for item in inputs)
    assert [item.get("aria-label") for item in inputs] == [
        "0.5 stars",
        "1.0 star",
        "1.5 stars",
        "2.0 stars",
        "2.5 stars",
        "3.0 stars",
        "3.5 stars",
        "4.0 stars",
        "4.5 stars",
        "5.0 stars",
    ]
    assert all("pg-mask" in str(item.get("class", "")).split() for item in inputs)
    assert all("pg-mask-half-1" in str(item["class"]).split() for item in inputs[::2])
    assert all("pg-mask-half-2" in str(item["class"]).split() for item in inputs[1::2])
    assert [item["value"] for item in inputs if "checked" in item] == ([] if rating is None else [str(float(rating))])
    assert widget.value_from_datadict({"rating": "3.5"}, {}, "rating") == "3.5"


def test_progress_widget_preserves_range_and_label():
    """The styled slider still submits progress on the existing scale."""
    elements = Elements(ProgressSliderWidget().render("reading_progress", 42))
    slider = next(item for item in elements.select("input") if item.get("type") == "range")
    assert slider["name"] == "reading_progress"
    assert slider["value"] == "42"
    assert slider["aria-label"] == "Reading progress"
    assert (slider["min"], slider["max"], slider["step"]) == ("0", "100", "1")
    assert "pg-range" in str(slider.get("class", "")).split()


def test_form_error_remains_visible_and_labeled():
    """Rendering a real invalid Django field preserves its label and error."""
    form = forms.Form(data={})
    form.fields["title"] = forms.CharField(label="Book title", required=True)
    assert not form.is_valid()
    html = render_to_string("forms/field.html", {"field": form["title"]})
    elements = Elements(html)
    assert "Book title" in html
    assert "This field is required." in html
    assert any(element.get("role") == "alert" for _, element in elements.tags)
    assert any(element.get("name") == "title" for element in elements.select("input"))


def test_availability_controls_keep_native_names_selection_and_finalize_labels(client, user, meeting_proposal):
    """The real proposal response names each slot and associates the native finalize controls."""
    client.force_login(user)
    response = client.get(reverse("meeting_proposal_detail", args=[meeting_proposal.book_club_id, meeting_proposal.id]))
    assert response.status_code == HTTPStatus.OK
    elements = Elements(response.content.decode())
    cells = [button for button in elements.select("button") if button.get("data-datetime")]
    assert cells
    assert all(button.get("aria-label") and "Available:" in str(button["aria-label"]) for button in cells)
    assert all(button.get("aria-pressed") == "false" for button in cells)
    assert all("evt.detail === 0" in str(button.get("data-on:click")) for button in cells)
    assert all("evt.repeat" in str(button.get("data-on:keydown")) for button in cells)
    controls = {element.get("name"): element for tag, element in elements.tags if tag in {"input", "select"}}
    labels = {element.get("for") for element in elements.select("label")}
    for name in ["book_id", "selected_datetime", "meeting_location"]:
        assert controls[name].get("id") in labels
        assert controls[name].get("id")


@pytest.mark.parametrize("status", ["closed", "cancelled", "scheduled"])
def test_noninteractive_availability_has_no_activation_handlers(client, user, meeting_proposal, status):
    """Closing a proposal must not expose a keyboard or pointer save path."""
    meeting_proposal.status = status
    meeting_proposal.save(update_fields=["status"])
    client.force_login(user)
    response = client.get(reverse("meeting_proposal_detail", args=[meeting_proposal.book_club_id, meeting_proposal.id]))
    assert response.status_code == HTTPStatus.OK
    assert not [
        button for button in Elements(response.content.decode()).select("button") if button.get("data-datetime")
    ]


def test_settings_indicators_use_html_safe_signal_casing(client, user, book_club):
    """HTML lowercases attribute names; kebab case must produce the existing camel-case signals."""
    client.force_login(user)
    response = client.get(reverse("book_club_config", args=[book_club.id]))
    assert response.status_code == HTTPStatus.OK
    elements = Elements(response.content.decode())
    metadata = next(form for form in elements.select("form") if form.get("id") == "metadata-form")
    picture = next(form for form in elements.select("form") if form.get("id") == "picture-form")
    assert "data-indicator:saving-metadata" in metadata
    assert "data-indicator:saving-picture" in picture
    assert "savingMetadata" in str(metadata.get("data-signals"))
    assert "savingPicture" in str(picture.get("data-signals"))


def test_poll_option_embed_keeps_toast_patch_outside_native_list(book_club, user, poll, poll_option):
    """Full-page lists contain only items; standalone patches still carry the existing toast ID."""
    context = {"option": poll_option, "poll": poll, "book_club": book_club, "user": user}
    embedded = render_to_string("core/partials/poll_option_item.html", {**context, "embedded": True})
    patch = render_to_string("core/partials/poll_option_item.html", context)
    assert not any(element.get("id") == "toast-container" for _, element in Elements(embedded).tags)
    assert any(element.get("id") == "toast-container" for _, element in Elements(patch).tags)
    assert any(element.get("id") == f"option-{poll_option.id}" for _, element in Elements(embedded).tags)
    assert any(element.get("id") == f"option-{poll_option.id}" for _, element in Elements(patch).tags)


def test_landing_restores_original_copy_and_brand(client, db):
    """The real public response retains the pre-PR description and account actions."""
    response = client.get(reverse("index"))
    assert response.status_code == HTTPStatus.OK
    html = response.content.decode()
    assert (
        "Rally your crew, hoard your favorite books, and scheme together on what to read next. "
        "Vote on picks, plan your meetups, and rate your literary loot!"
    ) in " ".join(html.split())
    elements = Elements(html)
    assert [link["href"] for link in elements.select("a") if "pg-btn" in str(link.get("class", ""))] == [
        reverse("account_signup"),
        reverse("account_login"),
    ]
    assert ">Sign Up</a>" in html
    assert ">Sign In</a>" in html
    assert any(
        meta.get("name") == "description" and meta.get("content") == "Manage your book club"
        for meta in elements.select("meta")
    )
    images = {str(image.get("src")) for image in elements.select("img")}
    assert any("images/wordmark.png" in image for image in images)
    assert any("images/wordmark-darkmode.png" in image for image in images)
    assert any("images/logo-icon.png" in image for image in images)
    assert "pg-landing-art" not in html
    assert "pg-landing-chapters" not in html
    assert "Good books." not in html
    assert "Better company." not in html


def test_dashboard_and_club_restore_headings_without_slogans(client, user, book_club):
    """Rendered dashboard and club panels use original headings, not decorative copy."""
    client.force_login(user)
    dashboard = client.get(reverse("index")).content.decode()
    club = client.get(reverse("book_club_detail", args=[book_club.id])).content.decode()
    for heading in ["Your Book Clubs", "Global Personal Ranking"]:
        assert heading in dashboard
    for heading in ["Action Items", "Personal Ranking", "Club Statistics", "Current Book", "Active Book Polls"]:
        assert heading in club
    for html in [dashboard, club]:
        for slogan in ["Your reading room", "Settle in.", "Your shelves", "The reading room", "On your agenda"]:
            assert slogan not in html
        assert "pg-eyebrow" not in html
    assert "Enter a 6-character code to join an existing club" in dashboard
    assert "Start your own club and invite friends" in dashboard
    assert "Your next chapter starts here" not in dashboard
