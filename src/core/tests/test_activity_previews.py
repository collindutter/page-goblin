"""Home's activity preview merges one member's runs, and the all-clubs feed uses one link color (#660)."""

import re

import pytest
from actstream import action
from actstream.models import Action
from django.urls import reverse


@pytest.mark.django_db
class TestActivityPreviews:
    """Short previews on Home; the full feed keeps every row."""

    def test_home_merges_one_members_run(self, client, user, book_club, book, second_book):
        """Setting two books in a row is one line on Home, "and 1 more"."""
        Action.objects.all().delete()
        action.send(user, verb="set current book", target=book, action_object=book_club)
        action.send(user, verb="set current book", target=second_book, action_object=book_club)
        client.force_login(user)
        html = client.get(reverse("index")).content.decode()
        feed = html.split('id="activity-heading"', 1)[1]
        assert "and 1 more" in feed
        assert second_book.title in feed

    def test_all_clubs_feed_keeps_every_row(self, client, user, book_club, book, second_book):
        """The full activity page still lists each moment on its own row."""
        Action.objects.all().delete()
        action.send(user, verb="set current book", target=book, action_object=book_club)
        action.send(user, verb="set current book", target=second_book, action_object=book_club)
        client.force_login(user)
        html = client.get(reverse("global_activity_list")).content.decode()
        assert book.title in html
        assert second_book.title in html
        assert "and 1 more" not in html

    def test_all_clubs_feed_links_club_in_primary_color(self, client, user, book_club, book):
        """The club link uses the same green as the page's other links, not coral."""
        action.send(user, verb="set current book", target=book, action_object=book_club)
        client.force_login(user)
        html = client.get(reverse("global_activity_list")).content.decode()
        club_url = reverse("book_club_detail", args=[book_club.id])
        assert re.search(rf'href="{club_url}"\s+class="pg-link pg-link-primary"', html)
