"""Markdown in club bylaws (issue #584)."""

import pytest
from django.urls import reverse

from core.utils import render_markdown


class TestRenderMarkdown:
    """What admins can and can't do with Markdown."""

    def test_bold_italics_and_links(self):
        """Inline Markdown turns into the matching tags."""
        html = render_markdown("**Bold**, *italic* and [a link](https://example.com).")
        assert "<strong>Bold</strong>" in html
        assert "<em>italic</em>" in html
        assert '<a href="https://example.com" rel="noopener noreferrer nofollow">a link</a>' in html

    def test_lists(self):
        """Bulleted and numbered lists work."""
        html = render_markdown("- one\n- two\n\n1. first\n2. second")
        assert "<ul>\n<li>one</li>\n<li>two</li>\n</ul>" in html
        assert "<ol>\n<li>first</li>\n<li>second</li>\n</ol>" in html

    def test_plain_text_looks_as_before(self):
        """Bylaws written before Markdown keep their paragraphs and single line breaks."""
        html = render_markdown("No spoilers.\n\nBring snacks.\nAnd drinks.")
        assert html == "<p>No spoilers.</p>\n<p>Bring snacks.<br>\nAnd drinks.</p>"

    def test_typed_html_shows_as_text(self):
        """Typed HTML is shown, never run, as it was before Markdown."""
        html = render_markdown('<script>alert(1)</script> <img src=x onerror="alert(2)"> I <3 books')
        assert "<script" not in html
        assert "<img" not in html
        assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html
        assert "I &lt;3 books" in html

    def test_unsafe_link_schemes_removed(self):
        """A javascript: link loses its target."""
        html = render_markdown("[click](javascript:alert(1))")
        assert "javascript:" not in html

    def test_markdown_image_removed(self):
        """Images aren't allowed, so outside pictures can't be pulled into the page."""
        assert "<img" not in render_markdown("![cat](https://example.com/cat.png)")


def _bylaws(book_club, text: str) -> None:
    book_club.bylaws = text
    book_club.save()


@pytest.mark.django_db
class TestBylawsPages:
    """Both places members read the bylaws render the Markdown."""

    def test_overview_renders_markdown(self, client, other_user, book_club, other_membership):
        """The collapsed bylaws card on Overview shows formatted text."""
        _bylaws(book_club, "**No spoilers.**\n\n- Bring snacks")
        client.force_login(other_user)
        html = client.get(reverse("book_club_detail", kwargs={"book_club_id": book_club.id})).content.decode()
        assert "<strong>No spoilers.</strong>" in html
        assert "<li>Bring snacks</li>" in html

    def test_read_only_settings_render_markdown(self, client, user, other_user, book_club, other_membership):
        """Managers' read-only Settings page shows formatted text too."""
        _bylaws(book_club, "**No spoilers.**")
        other_membership.make_manager(changed_by_user=user)
        client.force_login(other_user)
        html = client.get(reverse("book_club_config", kwargs={"book_club_id": book_club.id})).content.decode()
        assert "<strong>No spoilers.</strong>" in html

    def test_overview_strips_script(self, client, other_user, book_club, other_membership):
        """A script typed into the bylaws never runs on the page."""
        _bylaws(book_club, "<script>alert('bylaws')</script>Hello")
        client.force_login(other_user)
        html = client.get(reverse("book_club_detail", kwargs={"book_club_id": book_club.id})).content.decode()
        assert "<script>alert('bylaws')" not in html

    def test_admin_form_mentions_markdown(self, client, user, book_club):
        """Admins are told what they can use."""
        client.force_login(user)
        html = client.get(reverse("book_club_config", kwargs={"book_club_id": book_club.id})).content.decode()
        assert "You can use Markdown" in html
