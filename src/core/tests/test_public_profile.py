"""Public profiles: every username links to one, and the page shows what two members share (issue #489)."""

from datetime import timedelta

import pytest
from django.urls import reverse
from django.utils import timezone

from core.models import (
    Book,
    BookClub,
    BookClubConfiguration,
    BookClubMembership,
    BookClubPoll,
    BookClubPollOption,
    BookClubPollVote,
    BookClubRating,
    Meeting,
    User,
)


def _rate(book_club, book, user, value: float | None = 4.0) -> BookClubRating:
    """Rate `book`; a value of None records "didn't read"."""
    if value is None:
        return BookClubRating.objects.create(book_club=book_club, book=book, rated_by_user=user, rating=None)
    rating, _, _ = BookClubRating.objects.create_or_update_rating(
        book=book,
        book_club=book_club,
        user=user,
        rating_value=value,
        rating_scale=BookClubRating.RatingScale.FIVE_STAR,
    )
    return rating


def _profile_url(user: User, query: str = "") -> str:
    """Profile URL for `user`, with an optional query string."""
    return reverse("public_profile", args=[user.username]) + query


@pytest.fixture
def third_user(db):
    """A user in no club with `user`."""
    return User.objects.create_user(username="thirduser", email="third@example.com", password="testpass123")


@pytest.fixture
def closed_book(book_club, user, book, second_book) -> Book:
    """`book` was read and closed: the club has moved on two books since (the previous book stays open)."""
    book_club.set_current_book(book=book, set_by_user=user)
    book_club.set_current_book(book=second_book, set_by_user=user)
    book_club.set_current_book(book=Book.objects.create(title="Third Read"), set_by_user=user)
    return book


@pytest.mark.django_db
class TestSharedBy:
    """BookClub.objects.shared_by."""

    def test_lists_only_clubs_both_users_belong_to(self, user, other_user, third_user, book_club, other_membership):
        """A club with just one of the two users is left out."""
        only_mine = BookClub.objects.create_with_admin(name="Only Mine", admin_user=user)
        also_shared = BookClub.objects.create_with_admin(name="Also Shared", admin_user=other_user)
        also_shared.add_member(user=user, added_by_user=other_user)
        not_mine = BookClub.objects.create_with_admin(name="Not Mine", admin_user=other_user)
        not_mine.add_member(user=third_user, added_by_user=other_user)

        shared = list(BookClub.objects.shared_by(user, other_user))

        assert shared == [also_shared, book_club]
        assert only_mine not in shared
        assert not_mine not in shared

    def test_is_symmetric(self, user, other_user, book_club, other_membership):
        """Is symmetric."""
        assert list(BookClub.objects.shared_by(other_user, user)) == list(BookClub.objects.shared_by(user, other_user))


@pytest.mark.django_db
class TestReadTogether:
    """BookClubRating.objects.read_together."""

    def test_pairs_each_users_rating_for_books_both_rated(self, book_club, user, other_user, other_membership, book):
        """Pairs each user's rating for books both rated."""
        mine = _rate(book_club, book, user, 4.5)
        theirs = _rate(book_club, book, other_user, 3.0)

        [read] = BookClubRating.objects.read_together(user, other_user)

        assert (read.book_club, read.book) == (book_club, book)
        assert (read.viewer_rating, read.other_rating) == (mine, theirs)

    def test_leaves_out_books_only_one_of_them_rated(self, book_club, user, other_user, other_membership, book):
        """Leaves out books only one of them rated."""
        second = Book.objects.create(title="Only Theirs")
        _rate(book_club, book, user)
        _rate(book_club, second, other_user)

        assert BookClubRating.objects.read_together(user, other_user) == []

    def test_leaves_out_ratings_from_clubs_they_do_not_share(self, user, other_user, third_user, book):
        """Ratings of the same book in two different clubs are not a shared read."""
        mine = BookClub.objects.create_with_admin(name="Mine", admin_user=user)
        theirs = BookClub.objects.create_with_admin(name="Theirs", admin_user=other_user)
        _rate(mine, book, user)
        _rate(theirs, book, other_user)

        assert BookClubRating.objects.read_together(user, other_user) == []

    def test_leaves_out_books_neither_read(self, book_club, user, other_user, other_membership, book, second_book):
        """Both marked didn't read: nothing was read together. One of them reading it still counts."""
        _rate(book_club, book, user, None)
        _rate(book_club, book, other_user, None)
        _rate(book_club, second_book, user, None)
        _rate(book_club, second_book, other_user, 4.0)

        assert [r.book for r in BookClubRating.objects.read_together(user, other_user)] == [second_book]

    def test_newest_first(self, book_club, user, other_user, other_membership, book, second_book):
        """Newest first."""
        old = [_rate(book_club, book, user), _rate(book_club, book, other_user)]
        BookClubRating.objects.filter(pk__in=[r.pk for r in old]).update(created_at=timezone.now() - timedelta(days=30))
        _rate(book_club, second_book, user)
        _rate(book_club, second_book, other_user)

        assert [r.book for r in BookClubRating.objects.read_together(user, other_user)] == [second_book, book]

    def test_hides_their_rating_while_the_book_is_open(self, book_club, user, other_user, other_membership, book):
        """Default config: ratings stay hidden until the book closes or its meeting happens."""
        book_club.set_current_book(book=book, set_by_user=user)
        _rate(book_club, book, user)
        _rate(book_club, book, other_user)

        [read] = BookClubRating.objects.read_together(user, other_user)

        assert read.other_rating_visible is False

    def test_shows_their_rating_once_the_book_closed(self, book_club, user, other_user, other_membership, closed_book):
        """Shows their rating once the book closed."""
        _rate(book_club, closed_book, user)
        _rate(book_club, closed_book, other_user)

        [read] = BookClubRating.objects.read_together(user, other_user)

        assert read.other_rating_visible is True

    def test_shows_their_rating_after_the_meeting(self, book_club, user, other_user, other_membership, book):
        """Shows their rating after the meeting."""
        book_club.set_current_book(book=book, set_by_user=user)
        Meeting.objects.create(
            book_club=book_club, book=book, in_charge_user=user, meeting_at=timezone.now() - timedelta(days=1)
        )
        _rate(book_club, book, user)
        _rate(book_club, book, other_user)

        [read] = BookClubRating.objects.read_together(user, other_user)

        assert read.other_rating_visible is True

    def test_upcoming_meeting_does_not_reveal(self, book_club, user, other_user, other_membership, book):
        """Upcoming meeting does not reveal."""
        book_club.set_current_book(book=book, set_by_user=user)
        Meeting.objects.create(
            book_club=book_club, book=book, in_charge_user=user, meeting_at=timezone.now() + timedelta(days=1)
        )
        _rate(book_club, book, user)
        _rate(book_club, book, other_user)

        [read] = BookClubRating.objects.read_together(user, other_user)

        assert read.other_rating_visible is False

    def test_shows_their_rating_when_club_shows_ratings_before_closed(
        self, book_club, user, other_user, other_membership, book
    ):
        """Shows their rating when club shows ratings before closed."""
        config = book_club.get_configuration()
        config.show_ratings_before_closed = True
        config.save(update_fields=["show_ratings_before_closed"])
        book_club.set_current_book(book=book, set_by_user=user)
        _rate(book_club, book, user)
        _rate(book_club, book, other_user)

        [read] = BookClubRating.objects.read_together(user, other_user)

        assert read.other_rating_visible is True


@pytest.mark.django_db
class TestPublicProfileContent:
    """What the profile page shows beyond the goblin."""

    def test_member_sees_clubs_in_common_and_books_read_together(
        self, client, book_club, user, other_user, other_membership, closed_book
    ):
        """Member sees clubs in common and books read together."""
        _rate(book_club, closed_book, user, 4.5)
        _rate(book_club, closed_book, other_user, 2.5)
        client.force_login(user)

        response = client.get(_profile_url(other_user))

        content = response.content.decode()
        assert response.status_code == 200
        assert "Clubs in common" in content
        assert reverse("book_club_detail", args=[book_club.id]) in content
        assert "Books you've read together" in content
        assert reverse("book_detail", args=[book_club.id, closed_book.id]) in content
        assert "4.5/5" in content
        assert "2.5/5" in content

    def test_open_book_rating_is_not_leaked(self, client, book_club, user, other_user, other_membership, book):
        """Open book rating is not leaked."""
        book_club.set_current_book(book=book, set_by_user=user)
        _rate(book_club, book, user, 4.0)
        _rate(book_club, book, other_user, 1.5)
        client.force_login(user)

        content = client.get(_profile_url(other_user)).content.decode()

        assert book.title in content
        assert "1.5/5" not in content
        assert "Hidden" in content

    def test_clubs_the_viewer_is_not_in_stay_off_the_page(self, client, user, other_user, book_club, other_membership):
        """Clubs the viewer is not in stay off the page."""
        private = BookClub.objects.create_with_admin(name="Their Secret Club", admin_user=other_user)
        client.force_login(user)

        content = client.get(_profile_url(other_user)).content.decode()

        assert book_club.name in content
        assert private.name not in content

    def test_no_clubs_in_common(self, client, user, third_user, book_club):
        """No clubs in common."""
        client.force_login(user)

        content = client.get(_profile_url(third_user)).content.decode()

        assert "You aren't in any clubs together yet." in content
        assert "Books you've read together" not in content

    def test_logged_out_visitors_see_no_club_details(self, client, other_user, book_club, other_membership):
        """Logged out visitors see no club details."""
        response = client.get(_profile_url(other_user))

        assert response.status_code == 200
        assert "Clubs in common" not in response.content.decode()
        assert book_club.name not in response.content.decode()

    def test_own_profile_has_no_shared_sections(self, client, user, book_club):
        """Own profile has no shared sections."""
        client.force_login(user)

        content = client.get(_profile_url(user)).content.decode()

        assert "Clubs in common" not in content
        assert "Edit Profile" in content


@pytest.mark.django_db
class TestShorterProfile:
    """Another member's profile stays short: no Pet Goblin card, clubs on one line, reads together fold only past 8."""

    def test_pet_goblin_card_only_on_your_own_profile(self, client, user, other_user, book_club, other_membership):
        """The Pet Goblin card shows on your own profile, not on someone else's."""
        client.force_login(user)

        own = client.get(_profile_url(user)).content.decode()
        theirs = client.get(_profile_url(other_user)).content.decode()

        assert "devoured" in own
        assert reverse("pet_goblin") in own
        assert "devoured" not in theirs

    def test_logged_out_visitors_see_no_pet_goblin_card(self, client, other_user):
        """Logged-out visitors don't see the Pet Goblin card either."""
        assert "devoured" not in client.get(_profile_url(other_user)).content.decode()

    def test_clubs_in_common_is_one_line_of_links(self, client, user, other_user, book_club, other_membership):
        """Each shared club is a link inside one line, not a list row."""
        second = BookClub.objects.create_with_admin(name="Second Shared Club", admin_user=user)
        second.add_member(user=other_user, added_by_user=user)
        client.force_login(user)

        content = client.get(_profile_url(other_user)).content.decode()

        line = content.split("data-clubs-in-common", 1)[1].split("</p>", 1)[0]
        assert reverse("book_club_detail", args=[book_club.id]) in line
        assert reverse("book_club_detail", args=[second.id]) in line

    def test_more_than_eight_shared_reads_show_five_then_show_all(
        self, client, user, other_user, book_club, other_membership
    ):
        """Past 8 books read together, only the first 5 show; the rest wait behind Show all."""
        for i in range(9):
            book = Book.objects.create(title=f"Shared Book {i}")
            _rate(book_club, book, user, 4.0)
            _rate(book_club, book, other_user, 3.0)
        client.force_login(user)

        content = client.get(_profile_url(other_user)).content.decode()

        assert content.count("data-read-together-more") == 4
        assert "Show all 9" in content
        assert "data-read-together-show-all" in content

    def test_no_show_all_with_eight_or_fewer(self, client, user, other_user, book_club, other_membership):
        """Eight shared reads or fewer show in full with no Show all button."""
        for i in range(8):
            book = Book.objects.create(title=f"Shared Book {i}")
            _rate(book_club, book, user, 4.0)
            _rate(book_club, book, other_user, 3.0)
        client.force_login(user)

        content = client.get(_profile_url(other_user)).content.decode()

        assert "data-read-together-more" not in content
        assert "data-read-together-show-all" not in content
        assert content.count("Shared Book ") == 8


@pytest.mark.django_db
class TestPublicProfileBackNavigation:
    """The ?from=&club_id= back link keeps working and covers the new link sources."""

    @pytest.mark.parametrize(
        ("from_page", "expected_url_name", "fragment"),
        [
            ("members", "book_club_detail", "#members"),
            ("stats", "book_club_stats", ""),
            ("overview", "book_club_detail", "#overview"),
            ("books", "book_club_detail", "#books"),
            ("meetings", "book_club_detail", "#meetings"),
            ("activity", "activity_list", ""),
        ],
    )
    def test_back_link_returns_to_source(
        self, client, user, other_user, book_club, other_membership, from_page, expected_url_name, fragment
    ):
        """Back link returns to source."""
        client.force_login(user)

        response = client.get(_profile_url(other_user, f"?from={from_page}&club_id={book_club.id}"))

        expected = reverse(expected_url_name, kwargs={"book_club_id": book_club.id}) + fragment
        assert response.context["back_url"] == expected

    def test_unknown_source_falls_back_to_dashboard(self, client, user, other_user, book_club):
        """Unknown source falls back to dashboard."""
        client.force_login(user)

        response = client.get(_profile_url(other_user, f"?from=nowhere&club_id={book_club.id}"))

        assert response.context["back_url"] == reverse("index")


@pytest.mark.django_db
class TestUsernamesLinkToProfiles:
    """Usernames that used to be plain text now link to the profile."""

    def _profile_link(self, user: User, from_page: str, book_club: BookClub) -> str:
        """The profile href a username should carry from `from_page` in `book_club`."""
        return f'href="{_profile_url(user)}?from={from_page}&club_id={book_club.id}"'

    def test_club_activity_feed(self, client, user, other_user, book_club, other_membership, book):
        """Club activity feed."""
        book_club.set_current_book(book=book, set_by_user=user)
        client.force_login(other_user)

        content = client.get(reverse("book_club_detail", args=[book_club.id])).content.decode()

        assert self._profile_link(user, "overview", book_club) in content

    def test_club_activity_page(self, client, user, other_user, book_club, other_membership, book):
        """Club activity page."""
        book_club.set_current_book(book=book, set_by_user=user)
        client.force_login(other_user)

        content = client.get(reverse("activity_list", args=[book_club.id])).content.decode()

        assert self._profile_link(user, "activity", book_club) in content

    def test_meeting_led_by(self, client, user, other_user, book_club, other_membership, book):
        """Meeting led by."""
        meeting = Meeting.objects.create(
            book_club=book_club, book=book, in_charge_user=other_user, meeting_at=timezone.now() + timedelta(days=3)
        )
        client.force_login(user)

        tab = client.get(reverse("book_club_detail", args=[book_club.id])).content.decode()
        detail = client.get(reverse("meeting_detail", args=[book_club.id, meeting.id])).content.decode()

        assert self._profile_link(other_user, "meetings", book_club) in tab
        assert self._profile_link(other_user, "meetings", book_club) in detail

    def test_book_ratings_list(self, client, user, other_user, book_club, other_membership, closed_book):
        """Book ratings list."""
        _rate(book_club, closed_book, user)
        _rate(book_club, closed_book, other_user)
        client.force_login(user)

        content = client.get(reverse("book_detail", args=[book_club.id, closed_book.id])).content.decode()

        assert self._profile_link(other_user, "books", book_club) in content

    def test_poll_results_suggester(self, client, user, other_user, book_club, other_membership, active_poll, book):
        """Closed poll results link the suggester; an option whose suggester is gone shows a dash, not a link."""
        theirs = BookClubPollOption.objects.create(
            poll=active_poll, book=book, option_index=1, added_by_user=other_user
        )
        orphan = BookClubPollOption.objects.create(
            poll=active_poll, book=Book.objects.create(title="Orphan"), option_index=2, added_by_user=None
        )
        active_poll.status = BookClubPoll.Status.ACTIVE
        active_poll.save(update_fields=["status"])
        BookClubPollVote.objects.create_vote(active_poll, user, {theirs.id: 1, orphan.id: 2})
        active_poll.status = BookClubPoll.Status.CLOSED
        active_poll.poll_closes_at = timezone.now() - timedelta(minutes=1)
        active_poll.save(update_fields=["status", "poll_closes_at"])
        client.force_login(user)

        response = client.get(reverse("poll_detail", args=[book_club.id, active_poll.id]))

        content = response.content.decode()
        assert response.status_code == 200
        assert self._profile_link(other_user, "books", book_club) in content
        assert '<span class="opacity-50">-</span>' in content
        assert 'href="/u/None/' not in content


@pytest.mark.django_db
class TestLateRatingMarkOnProfile:
    """Late ratings (#506) carry the same * and footnote on the profile's shared-books list."""

    footnote = "* Rated after the club finished the book"

    def test_marks_their_late_rating(self, client, book_club, user, other_user, other_membership, closed_book):
        """A visible late rating gets a * and the list gets the footnote."""
        _rate(book_club, closed_book, user, 4.5)
        theirs = _rate(book_club, closed_book, other_user, 2.5)
        theirs.is_historical = True
        theirs.save(update_fields=["is_historical"])
        client.force_login(user)

        content = client.get(_profile_url(other_user)).content.decode()

        assert '2.5/5<span title="Rated after the club finished the book">*</span>' in content
        assert '4.5/5<span title="Rated after the club finished the book">*</span>' not in content
        assert self.footnote in content

    def test_marks_your_own_late_rating(self, client, book_club, user, other_user, other_membership, closed_book):
        """The viewer's own late rating is marked too."""
        mine = _rate(book_club, closed_book, user, 4.5)
        mine.is_historical = True
        mine.save(update_fields=["is_historical"])
        _rate(book_club, closed_book, other_user, 2.5)
        client.force_login(user)

        content = client.get(_profile_url(other_user)).content.decode()

        assert '4.5/5<span title="Rated after the club finished the book">*</span>' in content
        assert self.footnote in content

    def test_no_footnote_without_late_ratings(self, client, book_club, user, other_user, other_membership, closed_book):
        """Regular ratings get no * and no footnote."""
        _rate(book_club, closed_book, user, 4.5)
        _rate(book_club, closed_book, other_user, 2.5)
        client.force_login(user)

        content = client.get(_profile_url(other_user)).content.decode()

        assert self.footnote not in content

    def test_hidden_late_rating_adds_no_footnote(self, client, book_club, user, other_user, other_membership, book):
        """A hidden rating stays hidden, so it neither shows a * nor adds the footnote."""
        book_club.set_current_book(book=book, set_by_user=user)
        _rate(book_club, book, user, 4.0)
        theirs = _rate(book_club, book, other_user, 1.5)
        theirs.is_historical = True
        theirs.save(update_fields=["is_historical"])
        client.force_login(user)

        content = client.get(_profile_url(other_user)).content.decode()

        assert "1.5/5" not in content
        assert self.footnote not in content


@pytest.mark.django_db
class TestSuggesterSelectionNamesLink:
    """Names on the PICK_X suggester selection screen link to profiles."""

    @pytest.fixture
    def pick_x_poll(self, book_club, user, book_club_config, other_membership, third_user):
        """A PICK_X poll where 'other_user' is eligible and 'third_user' is excluded for bad standing."""
        book_club_config.poll_suggestor_type = BookClubConfiguration.PollSuggesterType.PICK_X
        book_club_config.poll_suggestor_x = 1
        book_club_config.restrict_suggesting_bad_standing = True
        book_club_config.save()
        membership, _ = book_club.add_member(user=third_user, added_by_user=user)
        membership.status = BookClubMembership.Status.BAD
        membership.save(update_fields=["status"])
        return BookClubPoll.objects.create_poll(
            book_club=book_club,
            owned_by_user=user,
            voting_type=BookClubPoll.VotingType.RANKED_CHOICE,
            poll_opens_at=timezone.now() + timedelta(hours=1),
            poll_closes_at=timezone.now() + timedelta(days=1),
            title="Pick Poll",
        )

    def test_eligible_and_excluded_members_link(self, client, user, other_user, third_user, book_club, pick_x_poll):
        """The excluded badges link, with a back link to the Books tab.

        The random-mode eligible list is a tick list since issue #440, so its names stay plain
        like the manual list's: tapping a name ticks the box instead of leaving the page.
        """
        client.force_login(user)

        content = client.get(
            reverse("poll_select_suggesters", kwargs={"book_club_id": book_club.id, "poll_id": pick_x_poll.id})
        ).content.decode()

        back = f"?from=books&club_id={book_club.id}"
        random_list = content[content.index('id="random-interface"') : content.index('id="manual-interface"')]
        assert _profile_url(other_user) not in random_list
        assert f'href="{_profile_url(third_user)}{back}" class="pg-user-link pg-badge pg-badge-error' in content

    def test_manual_checkbox_rows_stay_plain(self, client, user, other_user, book_club, pick_x_poll):
        """Rows inside a checkbox label stay plain text, so tapping a name ticks the box instead of leaving."""
        client.force_login(user)
        session = client.session
        session[f"poll_{pick_x_poll.id}_selection_mode"] = "manual"
        session.save()

        content = client.get(
            reverse("poll_select_suggesters", kwargs={"book_club_id": book_club.id, "poll_id": pick_x_poll.id})
        ).content.decode()

        manual = content[content.index('id="manual-member-list"') : content.index("</fieldset>")]
        assert other_user.display_name in manual
        assert "/u/" not in manual
