"""Management command to seed the database with realistic test data."""

from __future__ import annotations

import random
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone
from faker import Faker

from core.models import (
    Book,
    BookClub,
    BookClubConfiguration,
    BookClubCurrentBookHistory,
    BookClubMembership,
    BookClubPoll,
    BookClubPollOption,
    BookClubPollVote,
    BookClubPollVoteOption,
    BookClubRating,
    BookClubRole,
    BookClubRotation,
    BookClubRotationHistory,
    BookClubRotationMembership,
    CustomRatingScaleVersion,
    Meeting,
    MeetingAvailability,
    MeetingProposal,
    User,
    UserSticker,
)

# Constants for seeding probabilities and ranges
SECOND_ADMIN_PROBABILITY = 0.5
ACTIVE_POLL_PROBABILITY = 0.5
RATING_PROBABILITY = 0.80  # 80% chance other users rate a book
EXTENSIVE_HISTORY_BOOK_COUNT = 12
BAD_STANDING_PROBABILITY = 0.3
HISTORY_MONTHS = 6

# Seeded meetings and availability polls happen in the evening in this timezone, so they read as
# real meeting times for a member viewing them locally instead of odd hours carried over from UTC.
SEED_TIMEZONE_NAME = "America/Los_Angeles"
SEED_TIMEZONE = ZoneInfo(SEED_TIMEZONE_NAME)
SEED_MEETING_HOUR = 19

# Valid half-star rating values
VALID_RATINGS = [0.5, 1.0, 1.5, 2.0, 2.5, 3.0, 3.5, 4.0, 4.5, 5.0]

# Time rounding constants
MINUTES_PER_HOUR = 60
MINUTE_INCREMENT = 15

# Probability that a user votes in a poll (90%)
POLL_PARTICIPATION_PROBABILITY = 0.9


def _evening_in_seed_timezone(dt: datetime) -> datetime:
    """Move a datetime to the seed meeting hour on the same day in the seed timezone.

    Args:
        dt: An aware datetime.

    Returns:
        An aware datetime at SEED_MEETING_HOUR:00 in SEED_TIMEZONE on the day dt falls on there.
    """
    return dt.astimezone(SEED_TIMEZONE).replace(hour=SEED_MEETING_HOUR, minute=0, second=0, microsecond=0)


def _round_to_15_minutes(dt: datetime) -> datetime:
    """Round a datetime to the nearest 15-minute increment.

    Args:
        dt: The datetime to round.

    Returns:
        The datetime rounded to the nearest 15 minutes.
    """
    minute = dt.minute
    # Round to nearest 15: 0-7 -> 0, 8-22 -> 15, 23-37 -> 30, 38-52 -> 45, 53-59 -> 0 (next hour)
    rounded_minute = round(minute / MINUTE_INCREMENT) * MINUTE_INCREMENT
    if rounded_minute == MINUTES_PER_HOUR:
        return dt.replace(minute=0, second=0, microsecond=0) + timedelta(hours=1)
    return dt.replace(minute=rounded_minute, second=0, microsecond=0)


def _round_rating_to_half_star(value: float) -> float:
    """Round a rating value to the nearest half-star increment.

    Args:
        value: The rating value to round.

    Returns:
        The rating rounded to 0.5, 1.0, 1.5, ..., 5.0.
    """
    # Round to nearest 0.5
    rounded = round(value * 2) / 2
    # Clamp to valid range
    return max(0.5, min(5.0, rounded))


def give_member_own_words(book_club: BookClub, superuser: User | None) -> User | None:
    """Switch one member (not the superuser) to their own rating words.

    Their words are "like it, love it, gotta have it". Their older ratings in the club are on an
    earlier version with just "like it, love it", so pages show both versions side by side.
    Each seeded star value maps to the nearest word.

    Args:
        book_club: The club whose ratings to convert.
        superuser: The superuser, who keeps the club's scale.

    Returns:
        The member now rating in words, or None if the club has no other rater.
    """
    ratings = BookClubRating.objects.filter(book_club=book_club, rating__isnull=False)
    if superuser:
        ratings = ratings.exclude(rated_by_user=superuser)
    first = ratings.order_by("rated_by_user__username").first()
    if first is None:
        return None
    member = first.rated_by_user
    first_words = ["like it", "love it"]
    second_words = [*first_words, "gotta have it"]
    first_version, _ = CustomRatingScaleVersion.objects.save_words(member, first_words)
    second_version, _ = CustomRatingScaleVersion.objects.save_words(member, second_words)

    closed_order = list(
        book_club.current_book_history.filter(closed_at__isnull=False)
        .order_by("closed_at")
        .values_list("book_id", flat=True)
    )
    midpoint = len(closed_order) // 2
    newer_books = set(closed_order[midpoint:])
    for rating in BookClubRating.objects.filter(book_club=book_club, rated_by_user=member, rating__isnull=False):
        version = second_version if rating.book_id in newer_books else first_version
        count = len(version.words)
        rating.rating = max(1, min(count, round(float(rating.rating or 0) / 5 * count)))
        rating.rating_scale = BookClubRating.RatingScale.CUSTOM
        rating.custom_scale_version = version
        rating.save(update_fields=["rating", "rating_scale", "custom_scale_version"])

    member.rating_scale_preference = User.RatingScalePreference.CUSTOM
    member.save(update_fields=["rating_scale_preference"])
    return member


class Command(BaseCommand):
    """Seed database with realistic test data spanning 6 months."""

    help = "Seed the database with realistic test data (users, book clubs, polls, meetings, ratings)"

    def add_arguments(self, parser) -> None:  # noqa: ANN001
        """Add command line arguments."""
        parser.add_argument(
            "--clear",
            action="store_true",
            help="Clear existing data before seeding",
        )
        parser.add_argument(
            "--users",
            type=int,
            default=5,
            help="Number of users to create (default: 5)",
        )
        parser.add_argument(
            "--no-superuser",
            action="store_true",
            help="Skip superuser creation",
        )

    def handle(self, *args, **options) -> None:  # noqa: ANN002, ANN003, ARG002, C901, PLR0912, PLR0915
        """Execute the command."""
        self.fake = Faker()
        self.superuser: User | None = None  # Track superuser for availability
        Faker.seed(42)  # For reproducible data
        random.seed(42)

        # Prompt for superuser credentials before clearing
        superuser = None
        username = ""
        if not options["no_superuser"]:
            self.stdout.write(self.style.SUCCESS("\nCreate a superuser account:"))
            username = input("Username: ")
            password = None
            while not password:
                password = input("Password: ")
                if not password:
                    self.stdout.write(self.style.ERROR("Password cannot be empty"))
        else:
            password = ""

        if options["clear"]:
            self.stdout.write(self.style.WARNING("\nClearing existing data..."))
            self._clear_data()

        # Create superuser after clearing
        if not options["no_superuser"]:
            superuser = User.objects.create_superuser(
                username=username,
                email="",
                password=password,
            )
            self.superuser = superuser  # Store for availability tracking
            self.stdout.write(self.style.SUCCESS(f"Created superuser '{username}'"))

        num_users = options["users"]

        self.stdout.write(self.style.SUCCESS(f"\nSeeding database with {num_users} users..."))

        with transaction.atomic():
            # Create users
            users = self._create_users(num_users)
            self.stdout.write(self.style.SUCCESS(f"Created {len(users)} users"))

            # Add superuser to the users list so they participate in book clubs
            if superuser:
                users.insert(0, superuser)  # Add at the beginning so they're likely to be admin

            # Create one book club with extensive 18-month history (12 books)
            extensive_club = self._create_extensive_history_book_club(users, superuser)
            self.stdout.write(
                self.style.SUCCESS(
                    f"Created book club '{extensive_club.name}' with extensive 18-month history "
                    f"({EXTENSIVE_HISTORY_BOOK_COUNT} books, rotations, standing changes)"
                ),
            )

            # Create 3 additional book clubs with regular 6-month history
            for i in range(3):
                club = self._create_book_club_with_history(i + 2, users, superuser)
                self.stdout.write(
                    self.style.SUCCESS(f"Created book club '{club.name}' with 6-month history"),
                )

            # Create a dedicated RCV-focused book club with closed poll history
            rcv_club = self._create_rcv_focused_book_club(users, superuser)
            self.stdout.write(
                self.style.SUCCESS(
                    f"Created book club '{rcv_club.name}' with ranked-choice voting history "
                    f"(instant runoff elimination rounds)"
                ),
            )

            # Create a book club where superuser is a manager (not admin)
            if superuser:
                manager_club = self._create_manager_test_book_club(users, superuser)
                self.stdout.write(
                    self.style.SUCCESS(
                        f"Created book club '{manager_club.name}' where '{superuser.username}' is a Manager"
                    ),
                )

            # Create a book club where superuser is a regular member with completed rotation history
            if superuser:
                rotation_club = self._create_rotation_member_book_club(users, superuser)
                self.stdout.write(
                    self.style.SUCCESS(
                        f"Created book club '{rotation_club.name}' where '{superuser.username}' is a Member "
                        f"with completed rotation history"
                    ),
                )

            # Create previous book test clubs for manual testing
            if superuser:
                self._create_previous_book_test_clubs(users, superuser)
                self.stdout.write(
                    self.style.SUCCESS("Created 2 previous-book test clubs for manual rating overlap testing"),
                )

            # Create a PICK_X club with closed poll for manager promotion testing
            if superuser:
                pick_x_club = self._create_pick_x_promotion_test_club(users, superuser)
                self.stdout.write(
                    self.style.SUCCESS(
                        f"Created book club '{pick_x_club.name}' with PICK_X config and closed poll "
                        f"(suggester ready to be promoted to Manager)"
                    ),
                )

            # Create attention items for superuser (polls, proposals, unrated meetings)
            if superuser:
                attention_items = self._create_attention_items(superuser)
                self.stdout.write(
                    self.style.SUCCESS(
                        f"Created {attention_items} attention items for '{superuser.username}' "
                        f"(polls, meeting proposals, unrated books)"
                    )
                )

            # Give one member of the extensive club their own rating words, changed once over time
            word_member = give_member_own_words(extensive_club, superuser)
            if word_member:
                self.stdout.write(
                    self.style.SUCCESS(f"Gave '{word_member.username}' their own rating words (2 versions)")
                )

            # Award stickers for the seeded ratings, as `award_stickers --backfill` does on prod
            stickers = UserSticker.objects.backfill()
            self.stdout.write(self.style.SUCCESS(f"Awarded {len(stickers)} stickers for the seeded ratings"))

        self.stdout.write(self.style.SUCCESS("\nDatabase seeding completed successfully!"))

    def _clear_data(self) -> None:
        """Clear all existing data."""
        BookClubRating.objects.all().delete()
        Meeting.objects.all().delete()
        BookClubPollVote.objects.all().delete()
        BookClubPoll.objects.all().delete()
        BookClubMembership.objects.all().delete()
        Book.objects.all().delete()
        BookClub.objects.all().delete()
        User.objects.all().delete()
        self.stdout.write(self.style.SUCCESS("Cleared all existing data"))

    def _create_users(self, count: int) -> list[User]:
        """Create users with realistic data."""
        users = []
        for i in range(count):
            first_name = self.fake.first_name()
            last_name = self.fake.last_name()
            username = f"{first_name.lower()}{last_name.lower()}{i + 1}"
            email = f"{username}@example.com"

            user = User.objects.create_user(
                username=username,
                email=email,
                password="password123",  # noqa: S106
                first_name=first_name,
                last_name=last_name,
            )
            users.append(user)

        return users

    def _create_book_club_with_history(
        self,
        club_number: int,
        users: list[User],
        superuser: User | None = None,
    ) -> BookClub:
        """Create a book club with realistic 6-month history.

        Timeline for each club:
        - 3-4 complete book cycles over 6 months
        - Each cycle: poll (1 week) -> book selected -> meeting (2-3 weeks later) -> ratings
        - Maybe one active poll or upcoming meeting

        Args:
            club_number: The club number (for making superuser admin of first club).
            users: List of users to choose members from.
            superuser: Optional superuser to add to all clubs (admin of first club).
        """
        # Shuffle users for variety (excluding superuser for now)
        available_users = [u for u in users if u != superuser]
        random.shuffle(available_users)

        # Pick members (60-80% of users)
        num_members = random.randint(int(len(available_users) * 0.6), int(len(available_users) * 0.8))  # noqa: S311
        members = available_users[:num_members]

        # Determine admin user (superuser is admin of first club)
        admin_user = superuser if superuser and club_number == 1 else members[0]

        # Create book club
        club_name = self.fake.catch_phrase()
        book_club = BookClub.objects.create_with_admin(name=club_name, admin_user=admin_user)

        # Add superuser as member if they're not already the admin
        if superuser and superuser != admin_user:
            BookClubMembership.objects.create(
                user=superuser,
                book_club=book_club,
                role=book_club.get_role(BookClubRole.RoleType.MEMBER),
            )

        # Add additional members (some as admins)
        start_index = 0 if admin_user == superuser else 1
        for i, member in enumerate(members[start_index:], start=1):
            make_admin = i == 1 and random.random() > SECOND_ADMIN_PROBABILITY  # noqa: S311
            role_type = BookClubRole.RoleType.ADMIN if make_admin else BookClubRole.RoleType.MEMBER
            BookClubMembership.objects.create(
                user=member,
                book_club=book_club,
                role=book_club.get_role(role_type),
            )

        # Build full members list for voting/rating
        if superuser:
            members = [admin_user] + [m for m in members if m != admin_user]
            if superuser not in members:
                members.insert(0, superuser)

        # Create 6-month history starting from 6 months ago (rounded to 15-min)
        start_date = _round_to_15_minutes(timezone.now() - timedelta(days=HISTORY_MONTHS * 30))
        current_date = start_date

        # Pick one cycle where superuser won't rate (1 per club)
        num_cycles = 3
        unrated_cycle = random.randint(0, num_cycles - 1)  # noqa: S311

        # Create 3 complete cycles
        for cycle in range(num_cycles):
            current_date = self._create_book_cycle(
                book_club=book_club,
                members=members,
                start_date=current_date,
                cycle_number=cycle + 1,
                superuser_skips_rating=(cycle == unrated_cycle),
            )

        # Maybe add one more active poll or upcoming meeting
        if random.random() > ACTIVE_POLL_PROBABILITY:  # noqa: S311
            self._create_active_poll(
                book_club=book_club,
                admin_user=admin_user,
                start_date=current_date,
            )
        else:
            self._create_upcoming_meeting(
                book_club=book_club,
                members=members,
                admin_user=admin_user,
            )

        return book_club

    def _create_extensive_history_book_club(
        self,
        users: list[User],
        superuser: User | None = None,
    ) -> BookClub:
        """Create a book club with extensive 18-month history.

        Features:
        - 12 complete book cycles (polls, meetings, ratings)
        - Rotation tracking with multiple rotation completions
        - Member standing changes (bad -> good transitions)
        - Mix of standard and ranked-choice voting

        Args:
            users: List of users to choose members from.
            superuser: Optional superuser to add as admin.
        """
        # Use most users for this club to have realistic dynamics
        available_users = [u for u in users if u != superuser]
        random.shuffle(available_users)

        # Use 80-100% of users for extensive history club
        num_members = random.randint(int(len(available_users) * 0.8), len(available_users))  # noqa: S311
        members = available_users[:num_members]

        # Superuser is admin of this club
        admin_user = superuser or members[0]

        # Create book club with a memorable name
        book_club = BookClub.objects.create_with_admin(
            name="The Seasoned Readers Society",
            admin_user=admin_user,
        )

        # Add superuser as admin if they're not already
        if superuser and superuser != admin_user:
            BookClubMembership.objects.create(
                user=superuser,
                book_club=book_club,
                role=book_club.get_role(BookClubRole.RoleType.ADMIN),
            )

        # Track memberships for standing changes
        memberships: list[BookClubMembership] = []

        # Add members (some as admins)
        start_index = 0 if admin_user == superuser else 1
        for i, member in enumerate(members[start_index:], start=1):
            make_admin = i == 1 and random.random() > SECOND_ADMIN_PROBABILITY  # noqa: S311
            role_type = BookClubRole.RoleType.ADMIN if make_admin else BookClubRole.RoleType.MEMBER
            membership = BookClubMembership.objects.create(
                user=member,
                book_club=book_club,
                role=book_club.get_role(role_type),
            )
            memberships.append(membership)

        # Build full members list for voting/rating
        if superuser:
            all_members = [admin_user] + [m for m in members if m != admin_user]
            if superuser not in all_members:
                all_members.insert(0, superuser)
        else:
            all_members = members

        # Enable rotation feature
        config = book_club.get_configuration()
        if config:
            config.rotation_enabled = True
            config.save(update_fields=["rotation_enabled", "updated_at"])

        # Create 18-month history starting from 18 months ago (rounded to 15-min)
        start_date = _round_to_15_minutes(timezone.now() - timedelta(days=540))  # ~18 months
        current_date = start_date

        # Track which members have had standing changes
        members_with_bad_standing: list[BookClubMembership] = []

        # Create first rotation at the start
        rotation = self._create_rotation(book_club, admin_user)

        # Pick one cycle where superuser won't rate (1 per club)
        unrated_cycle = random.randint(0, EXTENSIVE_HISTORY_BOOK_COUNT - 1)  # noqa: S311

        # Create 12 complete book cycles (approximately one every 6 weeks)
        for cycle in range(EXTENSIVE_HISTORY_BOOK_COUNT):
            current_date = self._create_book_cycle(
                book_club=book_club,
                members=all_members,
                start_date=current_date,
                cycle_number=cycle + 1,
                superuser_skips_rating=(cycle == unrated_cycle),
            )

            # Every 4 cycles, simulate rotation completion and reset
            rotation = self._maybe_reset_rotation(rotation, book_club, admin_user, current_date, cycle)

            # Periodically change member standings (every 2-3 cycles)
            if cycle in (2, 5, 8, 11) and memberships:
                self._change_member_standings(
                    memberships,
                    members_with_bad_standing,
                    cycle,
                )

        # Add one active poll or upcoming meeting
        if random.random() > ACTIVE_POLL_PROBABILITY:  # noqa: S311
            self._create_active_poll(
                book_club=book_club,
                admin_user=admin_user,
                start_date=current_date,
            )
        else:
            self._create_upcoming_meeting(
                book_club=book_club,
                members=all_members,
                admin_user=admin_user,
            )

        return book_club

    def _create_rcv_focused_book_club(
        self,
        users: list[User],
        superuser: User | None = None,
    ) -> BookClub:
        """Create a book club that exclusively uses ranked-choice voting.

        Features:
        - All polls use RCV (instant runoff voting)
        - Multiple closed polls with full voting history
        - Demonstrates vote elimination and transfer scenarios

        Args:
            users: List of users to choose members from.
            superuser: Optional superuser to add as member.

        Returns:
            The created BookClub.
        """
        # Use ALL available users to maximize voters for interesting RCV scenarios
        available_users = [u for u in users if u != superuser]
        random.shuffle(available_users)

        # Use all users (need at least 4 for interesting RCV, ideally 5+)
        members = available_users[: max(len(available_users), 4)]

        # Pick an admin (not superuser for this club - they're just a member)
        admin_user = members[0]

        # Create book club with a descriptive name
        book_club = BookClub.objects.create_with_admin(
            name="The Instant Runoff Readers",
            admin_user=admin_user,
        )

        # Add superuser as a regular member
        if superuser:
            BookClubMembership.objects.create(
                user=superuser,
                book_club=book_club,
                role=book_club.get_role(BookClubRole.RoleType.MEMBER),
            )

        # Add remaining members
        for member in members[1:]:
            BookClubMembership.objects.create(
                user=member,
                book_club=book_club,
                role=book_club.get_role(BookClubRole.RoleType.MEMBER),
            )

        # Build full members list for voting
        all_members = [admin_user, *members[1:]]
        if superuser and superuser not in all_members:
            all_members.insert(0, superuser)

        # Create 4 closed RCV polls over the past 4 months
        # Poll 0: Four-round elimination showcase (5 options, 11 voters)
        # Poll 1: Close race with come-from-behind winner (4 options, 9 voters)
        # Poll 2: Weighted variety pattern (4-5 options)
        # Poll 3: Tie-break demonstration (4 options)
        start_date = _round_to_15_minutes(timezone.now() - timedelta(days=120))  # ~4 months ago
        current_date = start_date

        # Map poll index to (num_options, vote_creator_method)
        poll_scenarios = [
            (4, self._create_multiround_scenario),  # 3 rounds, no first-round ties
            (4, self._create_close_race_scenario),  # Close race, come-from-behind
            (random.randint(4, 5), self._create_rcv_votes_with_variety),  # noqa: S311
            (4, self._create_guaranteed_tie_break_votes),  # Tie-break demo
        ]

        for num_options, vote_creator in poll_scenarios:
            poll_created_date = current_date
            poll_closes_date = poll_created_date + timedelta(days=7)

            poll = self._create_rcv_poll_with_options(
                book_club=book_club,
                admin_user=admin_user,
                created_date=poll_created_date,
                closes_date=poll_closes_date,
                num_options=num_options,
            )

            vote_creator(poll, all_members)

            # Explicitly close the poll
            poll.status = BookClubPoll.Status.CLOSED
            poll.save(update_fields=["status"])

            # Set winner as current book
            winner_option = poll.calculate_winner()
            if winner_option:
                book_club.set_current_book(
                    book=winner_option.book,
                    set_by_user=admin_user,
                    poll=poll,
                )

                # Create meeting for the book
                meeting_date = _evening_in_seed_timezone(poll_closes_date + timedelta(days=random.randint(14, 21)))  # noqa: S311
                if meeting_date < timezone.now():
                    self._create_meeting(
                        book_club=book_club,
                        book=winner_option.book,
                        members=all_members,
                        meeting_date=meeting_date,
                    )

            # Move to next cycle
            current_date = poll_closes_date + timedelta(days=30)

        return book_club

    def _create_manager_test_book_club(
        self,
        users: list[User],
        superuser: User,
    ) -> BookClub:
        """Create a book club where superuser is a Manager (not Admin).

        This demonstrates the Manager role:
        - Another user is the Admin
        - Superuser has Manager role (can manage polls, meetings, current book)
        - Superuser cannot manage members or club settings

        Args:
            users: List of users to choose members from.
            superuser: The superuser to assign as Manager.

        Returns:
            The created BookClub.
        """
        # Use regular users for this club (exclude superuser initially)
        available_users = [u for u in users if u != superuser]
        random.shuffle(available_users)

        # Pick 3-5 members plus superuser
        num_members = random.randint(3, min(5, len(available_users)))  # noqa: S311
        members = available_users[:num_members]

        # First user becomes admin
        admin_user = members[0]

        # Create book club with the regular user as admin
        book_club = BookClub.objects.create_with_admin(
            name="The Manager's Corner",
            admin_user=admin_user,
        )

        # Add superuser as a MANAGER
        BookClubMembership.objects.create(
            user=superuser,
            book_club=book_club,
            role=book_club.get_role(BookClubRole.RoleType.MANAGER),
        )

        # Add remaining members
        for member in members[1:]:
            BookClubMembership.objects.create(
                user=member,
                book_club=book_club,
                role=book_club.get_role(BookClubRole.RoleType.MEMBER),
            )

        # Build full members list
        all_members = [admin_user, superuser, *members[1:]]

        # Create a short history (2 book cycles)
        start_date = _round_to_15_minutes(timezone.now() - timedelta(days=90))  # ~3 months ago
        current_date = start_date

        for cycle in range(2):
            current_date = self._create_book_cycle(
                book_club=book_club,
                members=all_members,
                start_date=current_date,
                cycle_number=cycle + 1,
            )

        # Add an active poll that the manager can manage
        self._create_active_poll(
            book_club=book_club,
            admin_user=superuser,  # Manager creates the poll
            start_date=current_date,
        )

        return book_club

    def _create_rotation_member_book_club(
        self,
        users: list[User],
        superuser: User,
    ) -> BookClub:
        """Create a book club where superuser is a regular member with completed rotation.

        Features:
        - Another user is the Admin
        - Superuser has Member role (can view settings but not edit)
        - Rotation is enabled with at least one completed full rotation cycle
        - Shows rotation history (members removed and rotation reset)

        Args:
            users: List of users to choose members from.
            superuser: The superuser to assign as a regular Member.

        Returns:
            The created BookClub.
        """
        # Use regular users for this club (exclude superuser initially)
        available_users = [u for u in users if u != superuser]
        random.shuffle(available_users)

        # Pick 4-5 members plus superuser (need enough for meaningful rotation)
        num_members = random.randint(4, min(5, len(available_users)))  # noqa: S311
        members = available_users[:num_members]

        # First user becomes admin
        admin_user = members[0]

        # Create book club with the regular user as admin
        book_club = BookClub.objects.create_with_admin(
            name="The Rotating Readers",
            admin_user=admin_user,
        )

        # Add superuser as a regular MEMBER
        BookClubMembership.objects.create(
            user=superuser,
            book_club=book_club,
            role=book_club.get_role(BookClubRole.RoleType.MEMBER),
        )

        # Add remaining members
        for member in members[1:]:
            BookClubMembership.objects.create(
                user=member,
                book_club=book_club,
                role=book_club.get_role(BookClubRole.RoleType.MEMBER),
            )

        # Build full members list
        all_members = [admin_user, superuser, *members[1:]]

        # Enable rotation feature
        config = book_club.get_configuration()
        if config:
            config.rotation_enabled = True
            config.save(update_fields=["rotation_enabled", "updated_at"])

        # Create history starting from 12 months ago
        start_date = _round_to_15_minutes(timezone.now() - timedelta(days=365))
        current_date = start_date

        # Create first rotation with all members
        first_rotation = self._create_rotation(book_club, admin_user, rotation_number=1)

        # Create book cycles for each member (completing the first rotation)
        # Each member gets their book picked, then they're removed from rotation
        all_memberships = list(book_club.memberships.all())

        for cycle, membership in enumerate(all_memberships):
            current_date = self._create_book_cycle(
                book_club=book_club,
                members=all_members,
                start_date=current_date,
                cycle_number=cycle + 1,
            )

            # Remove this member from rotation (their book was picked)
            rotation_membership = BookClubRotationMembership.objects.filter(
                rotation=first_rotation,
                membership=membership,
            ).first()
            if rotation_membership:
                rotation_membership.is_in_rotation = False
                rotation_membership.save(update_fields=["is_in_rotation", "updated_at"])

                # Log the removal
                BookClubRotationHistory.objects.create(
                    rotation=first_rotation,
                    action_type=BookClubRotationHistory.ActionType.MEMBER_REMOVED,
                    performed_by=admin_user,
                    membership=membership,
                )

        # End first rotation (all members have had their turn)
        first_rotation.is_active = False
        first_rotation.ended_at = current_date
        first_rotation.ended_by = admin_user
        first_rotation.save(update_fields=["is_active", "ended_at", "ended_by"])

        # Log the rotation end
        BookClubRotationHistory.objects.create(
            rotation=first_rotation,
            action_type=BookClubRotationHistory.ActionType.ROTATION_RESET,
            performed_by=admin_user,
        )

        # Start second rotation (current active one)
        second_rotation = self._create_rotation(book_club, admin_user, rotation_number=2)

        # Create 1-2 more book cycles in the second rotation
        for cycle in range(2):
            current_date = self._create_book_cycle(
                book_club=book_club,
                members=all_members,
                start_date=current_date,
                cycle_number=len(all_memberships) + cycle + 1,
            )

            # Remove a member from the current rotation
            if cycle < len(all_memberships):
                membership = all_memberships[cycle]
                rotation_membership = BookClubRotationMembership.objects.filter(
                    rotation=second_rotation,
                    membership=membership,
                ).first()
                if rotation_membership:
                    rotation_membership.is_in_rotation = False
                    rotation_membership.save(update_fields=["is_in_rotation", "updated_at"])

                    BookClubRotationHistory.objects.create(
                        rotation=second_rotation,
                        action_type=BookClubRotationHistory.ActionType.MEMBER_REMOVED,
                        performed_by=admin_user,
                        membership=membership,
                    )

        return book_club

    def _create_rcv_poll_with_options(
        self,
        book_club: BookClub,
        admin_user: User,
        created_date,  # noqa: ANN001
        closes_date,  # noqa: ANN001
        num_options: int,
    ) -> BookClubPoll:
        """Create an RCV poll with specified number of options.

        Args:
            book_club: The book club.
            admin_user: The admin user creating the poll.
            created_date: When the poll was created.
            closes_date: When the poll closes.
            num_options: Number of book options to create.
        """
        # Get members to cycle through as suggesters
        members = list(book_club.members.all())

        books_data = []
        for i in range(num_options):
            # Use more memorable book titles for the RCV demo club
            title_templates = [
                f"The {self.fake.word().title()} Chronicles",
                f"{self.fake.word().title()} Rising",
                f"The Last {self.fake.word().title()}",
                f"A Tale of {self.fake.word().title()}",
                f"The {self.fake.word().title()} Legacy",
            ]
            title = title_templates[i % len(title_templates)]
            author = self.fake.name()
            book_entry: dict = {"title": title, "author": author}
            if members:
                book_entry["suggested_by"] = members[i % len(members)]
            books_data.append(book_entry)

        opens_date = closes_date - timedelta(days=1)

        poll = BookClubPoll.objects.create_with_books(
            book_club=book_club,
            owned_by_user=admin_user,
            voting_type=BookClubPoll.VotingType.RANKED_CHOICE,
            poll_closes_at=closes_date,
            books_data=books_data,
            poll_opens_at=opens_date,
        )

        poll.created_at = created_date
        poll.save(update_fields=["created_at"])

        return poll

    def _create_rcv_votes_with_variety(
        self,
        poll: BookClubPoll,
        members: list[User],
    ) -> None:
        """Create RCV votes with weighted distribution to avoid first-round ties.

        Uses weighted random selection for first-choice votes to create clear
        losers in early rounds while maintaining competitive margins. This avoids
        the even distribution that causes ties when using modulo-based assignment.

        Every voter ranks all options. The weights favor earlier options slightly,
        creating a gradient that ensures multiple elimination rounds with clear
        (but not overwhelming) losers.
        """
        poll_options = list(poll.options.order_by("option_index"))
        num_options = len(poll_options)

        # Create descending weights: first option gets highest weight, last gets lowest
        # e.g., for 5 options: [5, 4, 3, 2, 1] → probabilities [5/15, 4/15, 3/15, 2/15, 1/15]
        # This ensures clear losers (last options) without a dominant first-round winner
        weights = list(range(num_options, 0, -1))

        for voter in members:
            # 90% chance the voter participates
            if random.random() > POLL_PARTICIPATION_PROBABILITY:  # noqa: S311
                continue

            # Select first choice using weighted random (favors earlier options)
            preferred = random.choices(poll_options, weights=weights, k=1)[0]  # noqa: S311

            # Build remaining options list and shuffle for ranks 2+
            remaining = [opt for opt in poll_options if opt != preferred]
            random.shuffle(remaining)

            # Rank ALL options (every voter ranks every option)
            options_to_rank = [preferred, *remaining]
            option_ranks = {opt.id: rank for rank, opt in enumerate(options_to_rank, start=1)}

            # Create vote directly (bypass active poll validation for seeding)
            vote = BookClubPollVote.objects.create(poll=poll, user=voter)

            vote_options = [
                BookClubPollVoteOption(
                    vote=vote,
                    option_id=option_id,
                    rank=rank,
                )
                for option_id, rank in option_ranks.items()
            ]
            BookClubPollVoteOption.objects.bulk_create(vote_options)

    def _create_guaranteed_tie_break_votes(
        self,
        poll: BookClubPoll,
        members: list[User],
    ) -> None:
        """Create votes that guarantee a tie-break scenario.

        All options get the same number of first-choice votes (1 each),
        and all voters rank all options. Since total mentions are equal,
        the tie-break falls to option_index.

        Requires at least 4 members and exactly 4 poll options.
        """
        poll_options = list(poll.options.order_by("option_index"))
        voters = members[:4] if len(members) >= 4 else members  # noqa: PLR2004

        # Create votes where each option gets exactly 1 first-choice vote
        # Every voter ranks ALL options
        vote_patterns = [
            # Voter 0: ranks option 0 first
            {poll_options[0].id: 1, poll_options[1].id: 2, poll_options[2].id: 3, poll_options[3].id: 4},
            # Voter 1: ranks option 1 first
            {poll_options[1].id: 1, poll_options[2].id: 2, poll_options[3].id: 3, poll_options[0].id: 4},
            # Voter 2: ranks option 2 first
            {poll_options[2].id: 1, poll_options[1].id: 2, poll_options[0].id: 3, poll_options[3].id: 4},
            # Voter 3: ranks option 3 first
            {poll_options[3].id: 1, poll_options[0].id: 2, poll_options[1].id: 3, poll_options[2].id: 4},
        ]
        # Result: All options have 1 first-choice vote and 4 total mentions
        # Tie-break by option_index -> option 0 wins

        for voter, pattern in zip(voters, vote_patterns, strict=False):
            # 90% chance the voter participates
            if random.random() > POLL_PARTICIPATION_PROBABILITY:  # noqa: S311
                continue

            vote = BookClubPollVote.objects.create(poll=poll, user=voter)
            vote_options = [
                BookClubPollVoteOption(vote=vote, option_id=opt_id, rank=rank) for opt_id, rank in pattern.items()
            ]
            BookClubPollVoteOption.objects.bulk_create(vote_options)

    def _create_close_race_scenario(
        self,
        poll: BookClubPoll,
        members: list[User],
    ) -> None:
        """Create votes showing a come-from-behind victory through vote transfers.

        Designed for 5+ voters and 4 options. Shows how a candidate trailing in
        first-choice votes can win through favorable vote transfers - a key feature
        of ranked-choice voting. Note: RCV eliminates LOWEST index when tied.

        With 5 voters and 4 options (majority threshold = 2.5):
        - Round 1: a=1, b=1, c=1, d=2 → a eliminated (tie-break, lowest index)
        - Round 2: b=1, c=2, d=2 → b eliminated (clear loser)
        - Round 3: c=3, d=2 → c wins with majority (come-from-behind!)

        c starts with 1 vote and wins with 3 through favorable transfers.
        """
        poll_options = list(poll.options.order_by("option_index"))
        num_options = len(poll_options)
        voters = members[: min(len(members), num_options + 1)]

        if num_options < 4 or len(voters) < 4:  # noqa: PLR2004
            self._create_rcv_votes_with_variety(poll, members)
            return

        # Alias: a=lowest index (eliminated first in ties), d=highest index
        a, b, c, d = (opt.id for opt in poll_options[:4])

        # Design for 5 voters showing come-from-behind victory
        # d leads initially with 2 votes, but c wins through transfers
        vote_patterns = [
            {d: 1, b: 2, a: 3, c: 4},  # Voter 0: d first (initial leader)
            {d: 1, b: 2, c: 3, a: 4},  # Voter 1: d first
            {c: 1, d: 2, b: 3, a: 4},  # Voter 2: c first (eventual winner)
            {b: 1, c: 2, d: 3, a: 4},  # Voter 3: b first → transfers to c
            {a: 1, c: 2, b: 3, d: 4},  # Voter 4: a first → transfers to c
        ]
        # Round 1: a, b, c tied with 1, d has 2 → a eliminated (lowest index)
        # Round 2: a's vote transfers to c → b=1, c=2, d=2 → b eliminated (clear loser)
        # Round 3: b's vote transfers to c → c=3, d=2 → c wins with majority!
        # Come-from-behind: c goes from 1 → 2 → 3 votes to beat initial leader d

        for voter, pattern in zip(voters, vote_patterns, strict=False):
            # 90% chance the voter participates
            if random.random() > POLL_PARTICIPATION_PROBABILITY:  # noqa: S311
                continue

            vote = BookClubPollVote.objects.create(poll=poll, user=voter)
            vote_options = [
                BookClubPollVoteOption(vote=vote, option_id=opt_id, rank=rank) for opt_id, rank in pattern.items()
            ]
            BookClubPollVoteOption.objects.bulk_create(vote_options)

    def _create_multiround_scenario(
        self,
        poll: BookClubPoll,
        members: list[User],
    ) -> None:
        """Create votes that go through 3 elimination rounds.

        Adapts to available voters: with 5+ voters and 4+ options, creates a clean
        3-round scenario. Note: The RCV algorithm eliminates the LOWEST index
        when options are tied for fewest votes.

        With 5 voters and 4 options (majority threshold = 2.5):
        - Round 1: a=1, b=1, c=1, d=2 → a eliminated (tie-break, lowest index)
        - Round 2: b=1, c=2, d=2 → b eliminated (clear loser)
        - Round 3: c=2, d=3 → d wins with majority

        Falls back gracefully if fewer voters available.
        """
        poll_options = list(poll.options.order_by("option_index"))
        num_options = len(poll_options)
        voters = members[: min(len(members), num_options + 1)]

        if num_options < 4 or len(voters) < 4:  # noqa: PLR2004
            self._create_rcv_votes_with_variety(poll, members)
            return

        # Alias: a=lowest index (eliminated first in ties), d=highest index
        a, b, c, d = (opt.id for opt in poll_options[:4])

        # Design for 5 voters - Round 1 has a tie-break, Rounds 2-3 have clear outcomes
        # d gets 2 first-choice votes (the eventual winner)
        # a, b, c each get 1 first-choice vote (will be eliminated one by one)
        vote_patterns = [
            {d: 1, c: 2, b: 3, a: 4},  # Voter 0: d first (eventual winner)
            {d: 1, c: 2, a: 3, b: 4},  # Voter 1: d first
            {c: 1, d: 2, b: 3, a: 4},  # Voter 2: c first → transfers to d
            {b: 1, d: 2, c: 3, a: 4},  # Voter 3: b first → transfers to d
            {a: 1, c: 2, d: 3, b: 4},  # Voter 4: a first → transfers to c
        ]
        # Round 1: a, b, c tied with 1 vote each, d has 2 → a eliminated (lowest index)
        # Round 2: a's vote transfers to c → b=1, c=2, d=2 → b eliminated (clear loser)
        # Round 3: b's vote transfers to d → c=2, d=3 → d wins with majority

        for voter, pattern in zip(voters, vote_patterns, strict=False):
            # 90% chance the voter participates
            if random.random() > POLL_PARTICIPATION_PROBABILITY:  # noqa: S311
                continue

            vote = BookClubPollVote.objects.create(poll=poll, user=voter)
            vote_options = [
                BookClubPollVoteOption(vote=vote, option_id=opt_id, rank=rank) for opt_id, rank in pattern.items()
            ]
            BookClubPollVoteOption.objects.bulk_create(vote_options)

    def _create_rotation(
        self,
        book_club: BookClub,
        admin_user: User,
        rotation_number: int = 1,
    ) -> BookClubRotation:
        """Create a rotation with all current members.

        Args:
            book_club: The book club.
            admin_user: The admin user starting the rotation.
            rotation_number: The rotation number (default 1).

        Returns:
            The created BookClubRotation.
        """
        rotation = BookClubRotation.objects.create(
            book_club=book_club,
            rotation_number=rotation_number,
            is_active=True,
            started_by=admin_user,
        )

        # Add all current members to the rotation
        memberships = book_club.memberships.all()
        for membership in memberships:
            BookClubRotationMembership.objects.create(
                rotation=rotation,
                membership=membership,
                is_in_rotation=True,
            )

        # Log the rotation start
        BookClubRotationHistory.objects.create(
            rotation=rotation,
            action_type=BookClubRotationHistory.ActionType.ROTATION_STARTED,
            performed_by=admin_user,
        )

        return rotation

    def _maybe_reset_rotation(
        self,
        rotation: BookClubRotation,
        book_club: BookClub,
        admin_user: User,
        current_date,  # noqa: ANN001
        cycle: int,
    ) -> BookClubRotation:
        """Reset rotation every 4 cycles if not at the end.

        Args:
            rotation: The current active rotation.
            book_club: The book club.
            admin_user: The admin user.
            current_date: The current date in the timeline.
            cycle: The current cycle number (0-indexed).

        Returns:
            The current or new rotation.
        """
        is_rotation_boundary = (cycle + 1) % 4 == 0
        is_not_last_cycle = cycle < EXTENSIVE_HISTORY_BOOK_COUNT - 1

        if not (is_rotation_boundary and is_not_last_cycle):
            return rotation

        # End current rotation
        rotation.is_active = False
        rotation.ended_at = current_date
        rotation.ended_by = admin_user
        rotation.save(update_fields=["is_active", "ended_at", "ended_by"])

        # Start new rotation
        return self._create_rotation(
            book_club,
            admin_user,
            rotation_number=(cycle + 1) // 4 + 1,
        )

    def _change_member_standings(
        self,
        memberships: list[BookClubMembership],
        members_with_bad_standing: list[BookClubMembership],
        cycle: int,
    ) -> None:
        """Change member standings to simulate realistic dynamics.

        Some members go to bad standing, others return to good standing.

        Args:
            memberships: List of all memberships.
            members_with_bad_standing: List tracking members currently in bad standing.
            cycle: Current cycle number for determining actions.
        """
        # First, restore some members from bad standing to good
        if members_with_bad_standing and cycle in (5, 11):
            # Restore 50-100% of bad standing members
            num_to_restore = random.randint(  # noqa: S311
                len(members_with_bad_standing) // 2,
                len(members_with_bad_standing),
            )
            for _ in range(num_to_restore):
                if members_with_bad_standing:
                    membership = members_with_bad_standing.pop()
                    membership.status = BookClubMembership.Status.GOOD
                    membership.save(update_fields=["status", "updated_at"])

        # Then, put some members in bad standing
        if cycle in (2, 8):
            good_standing_members = [
                m for m in memberships if m.status == BookClubMembership.Status.GOOD and not m.is_admin
            ]
            if good_standing_members:
                # Put 1-2 members in bad standing
                num_to_mark_bad = min(random.randint(1, 2), len(good_standing_members))  # noqa: S311
                for membership in random.sample(good_standing_members, num_to_mark_bad):
                    membership.status = BookClubMembership.Status.BAD
                    membership.save(update_fields=["status", "updated_at"])
                    members_with_bad_standing.append(membership)

    def _create_book_cycle(
        self,
        book_club: BookClub,
        members: list[User],
        start_date,  # noqa: ANN001
        cycle_number: int,
        *,
        superuser_skips_rating: bool = False,
    ) -> timezone.datetime:
        """Create one complete book cycle: poll -> book selection -> meeting -> ratings.

        Args:
            book_club: The book club.
            members: List of member users.
            start_date: Start date for this cycle.
            cycle_number: The cycle number.
            superuser_skips_rating: Whether superuser should skip rating this book.

        Returns:
            The date after this cycle completes.
        """
        # Get admin user from book club
        admin_membership = book_club.memberships.admins_only().first()
        admin_user = admin_membership.user if admin_membership else members[0]

        # 1. Create and close poll
        poll_created_date = start_date
        poll_closes_date = poll_created_date + timedelta(days=7)

        # Alternate between standard and ranked-choice voting
        voting_type = (
            BookClubPoll.VotingType.RANKED_CHOICE if cycle_number % 2 == 0 else BookClubPoll.VotingType.STANDARD
        )

        poll = self._create_poll(
            book_club=book_club,
            admin_user=admin_user,
            created_date=poll_created_date,
            closes_date=poll_closes_date,
            voting_type=voting_type,
        )

        # 2. Set poll status based on dates
        now = timezone.now()
        opens_date = poll_closes_date - timedelta(days=1)  # Same logic as _create_poll
        if poll_closes_date < now:
            poll.status = BookClubPoll.Status.CLOSED
            poll.save(update_fields=["status"])
        elif opens_date < now:
            poll.status = BookClubPoll.Status.ACTIVE
            poll.save(update_fields=["status"])

        # 3. Members vote on the poll (skipped while it is still taking suggestions)
        self._create_votes_for_poll(poll, members, voting_type)

        # 4. Set winner as current book (after poll closes)
        winner_option = poll.calculate_winner()
        if winner_option:
            book_club.set_current_book(
                book=winner_option.book,
                set_by_user=admin_user,
                poll=poll,
            )

            # set_current_book stamps "now"; move the reading period onto this cycle's timeline so
            # reading history and Wrapped see books finished across past months, not all today
            self._backdate_current_book(book_club, winner_option.book, min(poll_closes_date, timezone.now()))

            # 5. Schedule meeting 2-3 weeks after poll closes (rounded to 15-min)
            meeting_date = _evening_in_seed_timezone(poll_closes_date + timedelta(days=random.randint(14, 21)))  # noqa: S311
            meeting = self._create_meeting(
                book_club=book_club,
                book=winner_option.book,
                members=members,
                meeting_date=meeting_date,
            )

            # 6. Add ratings after the meeting (if it's in the past)
            if meeting_date < timezone.now():
                self._create_ratings_for_meeting(
                    meeting,
                    members,
                    superuser_skips_rating=superuser_skips_rating,
                )

        # Return date after this cycle (meeting + buffer)
        return poll_closes_date + timedelta(days=random.randint(35, 49))  # noqa: S311

    def _backdate_current_book(self, book_club: BookClub, book: Book, started_at) -> None:  # noqa: ANN001
        """Date the new current book's period and close the previous one at the same moment."""
        recent = timezone.now() - timedelta(minutes=5)
        BookClubCurrentBookHistory.objects.filter(
            book_club=book_club,
            closed_at__isnull=False,
            closed_at__gte=recent,
        ).exclude(book=book).update(closed_at=started_at)
        BookClubCurrentBookHistory.objects.filter(
            book_club=book_club,
            book=book,
            closed_at__isnull=True,
            set_at__gte=recent,
        ).update(set_at=started_at)

    def _create_poll(
        self,
        book_club: BookClub,
        admin_user: User,
        created_date,  # noqa: ANN001
        closes_date,  # noqa: ANN001
        voting_type: str,
    ) -> BookClubPoll:
        """Create a poll with 3-5 book options.

        Args:
            book_club: The book club.
            admin_user: The admin user creating the poll.
            created_date: When the poll was created.
            closes_date: When the poll closes.
            voting_type: The voting type for the poll.
        """
        # Get members to cycle through as suggesters
        members = list(book_club.members.all())

        num_books = random.randint(3, 5)  # noqa: S311
        books_data = []

        for i in range(num_books):
            # Generate realistic book titles
            title_templates = [
                f"The {self.fake.word().title()} of {self.fake.word().title()}",
                f"{self.fake.word().title()} and {self.fake.word().title()}",
                f"The {self.fake.word().title()} {self.fake.word().title()}",
                self.fake.catch_phrase(),
            ]
            title = random.choice(title_templates)  # noqa: S311
            author = self.fake.name()

            book_entry: dict = {"title": title, "author": author}
            if members:
                book_entry["suggested_by"] = members[i % len(members)]
            books_data.append(book_entry)

        # Opens 1 day before close to ensure opens_at < closes_at
        opens_date = closes_date - timedelta(days=1)

        poll = BookClubPoll.objects.create_with_books(
            book_club=book_club,
            owned_by_user=admin_user,
            voting_type=voting_type,
            poll_closes_at=closes_date,
            books_data=books_data,
            poll_opens_at=opens_date,
        )

        # Manually set created_at to match timeline
        poll.created_at = created_date
        poll.save(update_fields=["created_at"])

        # Give each book a page count so page totals (stats, Wrapped) have something to add up
        for option in poll.options.select_related("book"):
            option.book.page_count = random.randint(160, 720)  # noqa: S311
            option.book.save(update_fields=["page_count"])

        return poll

    def _create_votes_for_poll(
        self,
        poll: BookClubPoll,
        members: list[User],
        voting_type: str,
    ) -> None:
        """Create votes for a poll (60-90% of members vote).

        Note: For historical polls, we bypass the active poll validation
        by creating vote objects directly. Polls that are still taking suggestions get
        no votes, because the app only accepts votes once voting opens.
        """
        if poll.status not in (BookClubPoll.Status.ACTIVE, BookClubPoll.Status.CLOSED):
            return

        poll_options = list(poll.options.all())

        for voter in members:
            # 90% chance the voter participates
            if random.random() > POLL_PARTICIPATION_PROBABILITY:  # noqa: S311
                continue

            if voting_type == BookClubPoll.VotingType.STANDARD:
                # Standard voting: just pick one option (rank 1)
                chosen_option = random.choice(poll_options)  # noqa: S311
                option_ranks = {chosen_option.id: 1}
            else:
                # Ranked choice: rank ALL options (realistic voting behavior)
                ranked_options = random.sample(poll_options, len(poll_options))
                option_ranks = {opt.id: rank for rank, opt in enumerate(ranked_options, start=1)}

            # Create vote directly (bypass active poll validation for seeding)
            vote = BookClubPollVote.objects.create(poll=poll, user=voter)

            # Create vote options with ranks
            vote_options = [
                BookClubPollVoteOption(
                    vote=vote,
                    option_id=option_id,
                    rank=rank,
                )
                for option_id, rank in option_ranks.items()
            ]
            BookClubPollVoteOption.objects.bulk_create(vote_options)

    def _create_meeting_proposal(
        self,
        book_club: BookClub,
        created_by: User,
        meeting_date,  # noqa: ANN001
    ) -> MeetingProposal:
        """Create a meeting proposal for a scheduled meeting.

        Args:
            book_club: The book club.
            created_by: User who created the proposal.
            meeting_date: The final meeting date/time.

        Returns:
            The created MeetingProposal with SCHEDULED status.
        """
        # Proposal spans 5 days around the meeting date
        date_start = (meeting_date - timedelta(days=2)).date()
        date_end = (meeting_date + timedelta(days=2)).date()

        # Evening hours for meeting times
        time_start = meeting_date.replace(hour=17, minute=0).time()
        time_end = meeting_date.replace(hour=21, minute=0).time()

        # Generate unique proposal title
        month_name = meeting_date.strftime("%B")
        title_templates = [
            f"{month_name} Book Discussion",
            f"{month_name} Meetup",
            f"Book Club - {month_name}",
            f"{month_name} Reading Session",
            f"Monthly Discussion - {month_name}",
            f"{month_name} Book Chat",
        ]
        title = random.choice(title_templates)  # noqa: S311

        # For scheduled proposals, set closes_at to 1 day before the meeting
        closes_at = meeting_date - timedelta(days=1)

        # Generate selected_dates list from date range
        selected_dates = []
        current = date_start
        while current <= date_end:
            selected_dates.append(current.isoformat())
            current += timedelta(days=1)

        return MeetingProposal.objects.create(
            book_club=book_club,
            created_by=created_by,
            title=title,
            description="When can everyone meet to discuss the book?",
            time_start=time_start,
            time_end=time_end,
            status=MeetingProposal.Status.SCHEDULED,
            closes_at=closes_at,
            selected_dates=selected_dates,
            timezone=SEED_TIMEZONE_NAME,
        )

    def _create_availability_for_proposal(
        self,
        proposal: MeetingProposal,
        members: list[User],
        meeting_datetime,  # noqa: ANN001
    ) -> None:
        """Create availability records for a meeting proposal.

        Args:
            proposal: The meeting proposal.
            members: List of members to create availability for.
            meeting_datetime: The final meeting time (will have high availability).
        """
        # 60-90% of members respond to the availability poll
        num_responders = random.randint(int(len(members) * 0.6), int(len(members) * 0.9))  # noqa: S311
        responders = random.sample(members, num_responders)

        # Always include superuser in responders if they exist and are a member
        if self.superuser and self.superuser in members and self.superuser not in responders:
            responders.append(self.superuser)

        # Generate time slots in the proposal's timezone, matching the model's get_time_slots()
        time_slots = []
        for date_str in proposal.selected_dates:
            current_date = datetime.fromisoformat(date_str).date()
            current_dt = timezone.make_aware(datetime.combine(current_date, proposal.time_start), SEED_TIMEZONE)
            end_dt = timezone.make_aware(datetime.combine(current_date, proposal.time_end), SEED_TIMEZONE)
            while current_dt < end_dt:
                time_slots.append(current_dt)
                current_dt += timedelta(minutes=15)

        availability_records = []
        for user in responders:
            for slot in time_slots:
                # Higher chance of AVAILABLE for the actual meeting time
                if slot == meeting_datetime:
                    # Most responders are available at the actual meeting time
                    level = random.choice(  # noqa: S311
                        [
                            MeetingAvailability.AvailabilityLevel.AVAILABLE,
                            MeetingAvailability.AvailabilityLevel.AVAILABLE,
                            MeetingAvailability.AvailabilityLevel.AVAILABLE,
                        ]
                    )
                else:
                    # Random availability for other slots
                    level = random.choice(  # noqa: S311
                        [
                            MeetingAvailability.AvailabilityLevel.UNAVAILABLE,
                            MeetingAvailability.AvailabilityLevel.UNAVAILABLE,
                            MeetingAvailability.AvailabilityLevel.AVAILABLE,
                        ]
                    )

                availability_records.append(
                    MeetingAvailability(
                        proposal=proposal,
                        user=user,
                        datetime=slot,
                        availability_level=level,
                    )
                )

        MeetingAvailability.objects.bulk_create(availability_records)

    def _create_meeting(
        self,
        book_club: BookClub,
        book: Book,
        members: list[User],
        meeting_date,  # noqa: ANN001
    ) -> Meeting:
        """Create a meeting for a book with associated proposal and availability."""
        # Pick random member to be in charge
        in_charge = random.choice(members)  # noqa: S311

        # Create meeting proposal first
        proposal = self._create_meeting_proposal(
            book_club=book_club,
            created_by=in_charge,
            meeting_date=meeting_date,
        )

        # Add availability data for members
        self._create_availability_for_proposal(
            proposal=proposal,
            members=members,
            meeting_datetime=meeting_date,
        )

        # Generate meeting location
        locations = [
            self.fake.company() + " Cafe",
            self.fake.name() + "'s House",
            "Public Library",
            "Community Center",
            self.fake.street_address(),
        ]
        location = random.choice(locations)  # noqa: S311

        return Meeting.objects.create(
            book_club=book_club,
            book=book,
            in_charge_user=in_charge,
            meeting_at=meeting_date,
            meeting_location=location,
            proposal=proposal,
        )

    def _create_ratings_for_meeting(
        self,
        meeting: Meeting,
        members: list[User],
        *,
        superuser_skips_rating: bool = False,
    ) -> None:
        """Create ratings for a meeting.

        Superuser rates all books except one per club (when superuser_skips_rating=True).
        Other users have 80% chance of rating.

        Args:
            meeting: The meeting to create ratings for.
            members: List of member users.
            superuser_skips_rating: Whether superuser should skip rating this book.
        """
        for member in members:
            # Determine if this user should rate
            if member == self.superuser:
                if superuser_skips_rating:
                    continue
                should_rate = True
            else:
                should_rate = random.random() < RATING_PROBABILITY  # noqa: S311

            if not should_rate:
                continue

            # Generate realistic ratings (normal distribution around 3.5, half-star increments)
            rating_value = _round_rating_to_half_star(random.gauss(3.5, 0.75))

            BookClubRating.objects.create(
                book_club=meeting.book_club,
                book=meeting.book,
                rated_by_user=member,
                rating=rating_value,
            )

    def _create_active_poll(
        self,
        book_club: BookClub,
        admin_user: User,
        start_date,  # noqa: ANN001
    ) -> None:
        """Create an active poll that hasn't closed yet."""
        poll_created = _round_to_15_minutes(start_date + timedelta(days=random.randint(1, 5)))  # noqa: S311
        poll_closes = _round_to_15_minutes(timezone.now() + timedelta(days=random.randint(2, 7)))  # noqa: S311

        self._create_poll(
            book_club=book_club,
            admin_user=admin_user,
            created_date=poll_created,
            closes_date=poll_closes,
            voting_type=BookClubPoll.VotingType.STANDARD,
        )

    def _create_upcoming_meeting(
        self,
        book_club: BookClub,
        members: list[User],
        admin_user: User,
    ) -> None:
        """Create an upcoming meeting with book from a recently closed poll."""
        # Create a poll that closed recently (1-7 days ago)
        poll_created = _round_to_15_minutes(timezone.now() - timedelta(days=random.randint(14, 21)))  # noqa: S311
        poll_closes = _round_to_15_minutes(timezone.now() - timedelta(days=random.randint(1, 7)))  # noqa: S311

        poll = self._create_poll(
            book_club=book_club,
            admin_user=admin_user,
            created_date=poll_created,
            closes_date=poll_closes,
            voting_type=BookClubPoll.VotingType.STANDARD,
        )
        poll.status = BookClubPoll.Status.CLOSED
        poll.save(update_fields=["status"])

        # Members vote on the poll
        self._create_votes_for_poll(poll, members, BookClubPoll.VotingType.STANDARD)

        # Set winner as current book
        winner_option = poll.calculate_winner()
        if winner_option:
            book_club.set_current_book(
                book=winner_option.book,
                set_by_user=admin_user,
                poll=poll,
            )

            # Schedule upcoming meeting (rounded to 15-min)
            meeting_date = _evening_in_seed_timezone(timezone.now() + timedelta(days=random.randint(7, 21)))  # noqa: S311

            self._create_meeting(
                book_club=book_club,
                book=winner_option.book,
                members=members,
                meeting_date=meeting_date,
            )

    def _create_previous_book_test_clubs(
        self,
        users: list[User],
        superuser: User,
    ) -> None:
        """Create two test clubs for manual testing of previous book rating overlap.

        Club A: superuser admin, two open books, previous book has upcoming meeting.
        Club B: superuser admin, two open books, previous book has no meeting.

        Args:
            users: List of users to add as members.
            superuser: The superuser who will be admin of both clubs.
        """
        other_members = [u for u in users if u != superuser][:3]

        for club_name, has_meeting in [
            ("Rating Overlap - With Meeting", True),
            ("Rating Overlap - No Meeting", False),
        ]:
            book_club = BookClub.objects.create_with_admin(name=club_name, admin_user=superuser)

            # Add other members
            for member in other_members:
                BookClubMembership.objects.create(
                    user=member,
                    book_club=book_club,
                    role=book_club.get_role(BookClubRole.RoleType.MEMBER),
                )

            # Create three books: completed → previous (still rateable) → current
            completed_book = Book.objects.create(
                title=f"Completed Book ({club_name})",
                author=self.fake.name(),
            )
            previous_book = Book.objects.create(
                title=f"Previous Book ({club_name})",
                author=self.fake.name(),
            )
            current_book = Book.objects.create(
                title=f"Current Book ({club_name})",
                author=self.fake.name(),
            )

            # Set books in order: completed → previous → current
            # After this: completed has closed_at (in reading history),
            # previous stays open (still rateable), current is active
            book_club.set_current_book(completed_book, superuser)
            book_club.set_current_book(previous_book, superuser)
            book_club.set_current_book(current_book, superuser)

            # Add ratings from all members (including superuser) on the completed book
            for member in [superuser, *other_members]:
                rating_value = _round_rating_to_half_star(random.gauss(3.5, 0.75))
                BookClubRating.objects.create(
                    book_club=book_club,
                    book=completed_book,
                    rated_by_user=member,
                    rating=rating_value,
                )

            # Add ratings from other members on the previous book (not superuser, so they get the CTA)
            for member in other_members:
                rating_value = _round_rating_to_half_star(random.gauss(3.5, 0.75))
                BookClubRating.objects.create(
                    book_club=book_club,
                    book=previous_book,
                    rated_by_user=member,
                    rating=rating_value,
                )

            # For Club A, create an upcoming meeting for the previous book
            if has_meeting:
                Meeting.objects.create(
                    book_club=book_club,
                    book=previous_book,
                    in_charge_user=superuser,
                    meeting_at=_evening_in_seed_timezone(timezone.now() + timedelta(days=5)),
                    meeting_location="Virtual - Zoom",
                )

    def _create_pick_x_promotion_test_club(
        self,
        users: list[User],
        superuser: User,
    ) -> BookClub:
        """Create a PICK_X club with a closed poll for testing manager promotion.

        Features:
        - Superuser is admin
        - Club uses PICK_X (pick 3) suggester type
        - Closed poll where a regular member suggested the winning book
        - Winner has NOT been set as current book yet (ready for finalization)

        Args:
            users: List of users to choose members from.
            superuser: The superuser who will be admin.

        Returns:
            The created BookClub.
        """
        # Get other users (not superuser)
        other_members = [u for u in users if u != superuser][:4]

        # Create book club with superuser as admin
        book_club = BookClub.objects.create_with_admin(
            name="Pick 3 Promotion Test Club",
            admin_user=superuser,
        )

        # Add other members
        for member in other_members:
            BookClubMembership.objects.create(
                user=member,
                book_club=book_club,
                role=book_club.get_role(BookClubRole.RoleType.MEMBER),
            )

        # Configure for PICK_X with 3 suggesters
        config, _ = BookClubConfiguration.objects.get_or_create(book_club=book_club)
        config.poll_suggestor_type = BookClubConfiguration.PollSuggesterType.PICK_X
        config.poll_suggestor_x = 3
        config.save()

        # Create a closed poll
        poll_created = _round_to_15_minutes(timezone.now() - timedelta(days=14))
        poll_opens = _round_to_15_minutes(timezone.now() - timedelta(days=7))
        poll_closes = _round_to_15_minutes(timezone.now() - timedelta(hours=2))

        poll = BookClubPoll.objects.create_poll(
            book_club=book_club,
            owned_by_user=superuser,
            voting_type=BookClubPoll.VotingType.STANDARD,
            poll_opens_at=poll_opens,
            poll_closes_at=poll_closes,
            title="What should we read next?",
        )
        poll.created_at = poll_created
        poll.status = BookClubPoll.Status.CLOSED
        poll.save(update_fields=["created_at", "status"])

        # Add selected suggesters (the first 3 other members)
        selected_suggesters = other_members[:3]
        poll.selected_suggestors.set(selected_suggesters)

        # Create book options - each suggester suggests one book
        books_and_suggesters = [
            ("The Midnight Library", "Matt Haig", selected_suggesters[0]),
            ("Project Hail Mary", "Andy Weir", selected_suggesters[1]),
            ("Atomic Habits", "James Clear", selected_suggesters[2]),
        ]

        for i, (title, author, suggester) in enumerate(books_and_suggesters):
            book = Book.objects.create(title=title, author=author)
            BookClubPollOption.objects.create(
                poll=poll,
                book=book,
                option_index=i,
                added_by_user=suggester,
            )

        # Create votes - make the first suggester's book the winner
        # Superuser and most members vote for the first book
        all_members = [superuser, *other_members]
        poll_options = list(poll.options.order_by("option_index"))

        for i, voter in enumerate(all_members):
            # First 3 voters vote for option 0 (the winner), last voter votes for option 1
            chosen_option = poll_options[0] if i < 3 else poll_options[1]  # noqa: PLR2004

            vote = BookClubPollVote.objects.create(poll=poll, user=voter)
            BookClubPollVoteOption.objects.create(vote=vote, option=chosen_option, rank=1)

        # NOTE: We do NOT set the winner as current book - that's the test scenario!
        # The admin should see the closed poll with a winner and the "promote suggester" checkbox

        return book_club

    def _create_attention_items(self, user: User) -> int:
        """Create items for 'What Needs Your Attention' dashboard section.

        Creates active polls, open meeting proposals, and unrated meetings
        for the specified user.

        Args:
            user: The user to create attention items for.

        Returns:
            Total number of attention items created.
        """
        now = timezone.now()
        items_created = 0

        # Get book clubs the user is a member of
        book_clubs = list(BookClub.objects.filter(members=user))
        if not book_clubs:
            return 0

        # 1. Create 1-2 active polls where user hasn't voted
        # Only select clubs that don't already have an active poll
        clubs_without_active_poll = [
            club for club in book_clubs if not club.polls.filter(status=BookClubPoll.Status.ACTIVE).exists()
        ]
        if clubs_without_active_poll:
            num_polls = min(random.randint(1, 2), len(clubs_without_active_poll))  # noqa: S311
            selected_clubs = random.sample(clubs_without_active_poll, num_polls)
        else:
            selected_clubs = []

        for book_club in selected_clubs:
            # Get members to cycle through as suggesters
            members = list(book_club.members.all())

            books_data = []
            for i in range(random.randint(3, 5)):  # noqa: S311
                title = f"The {self.fake.word().title()} of {self.fake.word().title()}"
                author = self.fake.name()
                book_entry: dict = {"title": title, "author": author}
                if members:
                    book_entry["suggested_by"] = members[i % len(members)]
                books_data.append(book_entry)

            poll_closes_at = _round_to_15_minutes(now + timedelta(days=random.randint(3, 7)))  # noqa: S311

            poll = BookClubPoll.objects.create_with_books(
                book_club=book_club,
                owned_by_user=user,
                voting_type=BookClubPoll.VotingType.STANDARD,
                poll_closes_at=poll_closes_at,
                books_data=books_data,
            )

            poll.status = BookClubPoll.Status.ACTIVE
            poll.poll_opens_at = now - timedelta(hours=1)
            poll.save(update_fields=["status", "poll_opens_at"])
            items_created += 1

        # 2. Create 1-2 open meeting proposals where user hasn't responded
        num_proposals = min(random.randint(1, 2), len(book_clubs))  # noqa: S311
        selected_clubs = random.sample(book_clubs, num_proposals)

        for book_club in selected_clubs:
            date_start = (now + timedelta(days=5)).date()
            date_end = (now + timedelta(days=12)).date()
            time_start = now.replace(hour=18, minute=0, second=0, microsecond=0).time()
            time_end = now.replace(hour=21, minute=0, second=0, microsecond=0).time()
            # For open proposals, set closes_at to 1 day after date_end
            closes_at = timezone.make_aware(
                timezone.datetime.combine(date_end, time_end) + timedelta(days=1), SEED_TIMEZONE
            )

            # Generate selected_dates list from date range
            selected_dates = []
            current = date_start
            while current <= date_end:
                selected_dates.append(current.isoformat())
                current += timedelta(days=1)

            MeetingProposal.objects.create(
                book_club=book_club,
                created_by=user,
                title=f"{book_club.name} - Next Meeting",
                description="When can everyone meet to discuss the book?",
                time_start=time_start,
                time_end=time_end,
                status=MeetingProposal.Status.OPEN,
                closes_at=closes_at,
                selected_dates=selected_dates,
                timezone=SEED_TIMEZONE_NAME,
            )
            items_created += 1

        # 3. Create 1-2 past meetings that are unrated
        num_meetings = min(random.randint(1, 2), len(book_clubs))  # noqa: S311
        selected_clubs = random.sample(book_clubs, num_meetings)

        for book_club in selected_clubs:
            book = Book.objects.create(
                title=f"The {self.fake.word().title()} {self.fake.word().title()}",
                author=self.fake.name(),
            )

            meeting_date = _evening_in_seed_timezone(now - timedelta(days=random.randint(1, 14)))  # noqa: S311

            Meeting.objects.create(
                book_club=book_club,
                book=book,
                in_charge_user=user,
                meeting_at=meeting_date,
                meeting_location=self.fake.company() + " Cafe",
            )
            items_created += 1

        return items_created
