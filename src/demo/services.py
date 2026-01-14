"""Demo session services.

This module handles creation and cleanup of ephemeral demo sessions.
Creates isolated sandbox environments with rich pre-seeded data.
"""

from __future__ import annotations

import random
import uuid
from datetime import datetime, timedelta
from typing import TYPE_CHECKING
from zoneinfo import ZoneInfo

from django.db import transaction
from django.utils import timezone
from faker import Faker

from core.models import (
    Book,
    BookClub,
    BookClubMembership,
    BookClubPoll,
    BookClubPollVote,
    BookClubPollVoteOption,
    BookClubRating,
    BookClubRotation,
    BookClubRotationHistory,
    BookClubRotationMembership,
    Meeting,
    MeetingAvailability,
    MeetingProposal,
    User,
)

if TYPE_CHECKING:
    from collections.abc import Sequence

# Demo session duration
DEMO_SESSION_HOURS = 12

# Demo data settings
DEMO_MEMBER_COUNT = 4
DEMO_BOOK_CYCLES = 4
UNRATED_BOOK_PROBABILITY = 0.1


class DemoDataGenerator:
    """Generates demo data for a demo session.

    Creates book clubs with realistic history, including polls,
    meetings, ratings, and rotations.
    """

    def __init__(self, demo_user: User, expires_at: datetime) -> None:
        """Initialize the generator.

        Args:
            demo_user: The primary demo user (will be admin).
            expires_at: When the demo session expires.
        """
        self.demo_user = demo_user
        self.expires_at = expires_at
        self.fake = Faker()
        # Use session-specific seed for variety
        session_seed = hash(demo_user.username) % (2**32)
        Faker.seed(session_seed)
        random.seed(session_seed)

    def generate_all(self) -> None:
        """Generate all demo data."""
        # Create fake demo members
        members = self._create_demo_members()
        all_members = [self.demo_user, *members]

        # Create first book club with extensive history (demo user is admin)
        club1 = self._create_book_club_with_history(
            name="The Seasoned Readers",
            members=all_members,
            admin_user=self.demo_user,
            cycles=DEMO_BOOK_CYCLES,
            include_rotation=True,
        )

        # Create second book club (simpler)
        self._create_book_club_with_history(
            name=f"{self.fake.word().title()} Book Society",
            members=all_members[:3],  # Fewer members
            admin_user=self.demo_user,
            cycles=2,
            include_rotation=False,
        )

        # Create attention items for demo user
        self._create_attention_items(club1, all_members)

    def _create_demo_members(self) -> list[User]:
        """Create fake demo member users.

        Returns:
            List of created demo users.
        """
        members = []
        for i in range(DEMO_MEMBER_COUNT):
            first_name = self.fake.first_name()
            last_name = self.fake.last_name()
            unique_id = str(uuid.uuid4())[:6]
            username = f"demo_{first_name.lower()}{i}_{unique_id}"

            user = User.objects.create_user(
                username=username,
                email=f"{username}@demo.invalid",
                password=None,
                first_name=first_name,
                last_name=last_name,
                is_demo=True,
                demo_expires_at=self.expires_at,
            )
            members.append(user)

        return members

    def _create_book_club_with_history(
        self,
        name: str,
        members: Sequence[User],
        admin_user: User,
        cycles: int,
        *,
        include_rotation: bool,
    ) -> BookClub:
        """Create a book club with historical data.

        Args:
            name: Book club name.
            members: List of member users.
            admin_user: User to be admin.
            cycles: Number of book cycles to create.
            include_rotation: Whether to include rotation history.

        Returns:
            The created BookClub.
        """
        # Create book club
        book_club = BookClub.objects.create_with_admin(name=name, admin_user=admin_user)

        # Add other members
        memberships = []
        for member in members:
            if member != admin_user:
                membership = BookClubMembership.objects.create(
                    user=member,
                    book_club=book_club,
                    is_admin=False,
                )
                memberships.append(membership)

        # Enable rotation if requested
        if include_rotation:
            config = book_club.get_configuration()
            if config:
                config.rotation_enabled = True
                config.save(update_fields=["rotation_enabled", "updated_at"])

            # Create rotation
            rotation = BookClubRotation.objects.create(
                book_club=book_club,
                rotation_number=1,
                is_active=True,
                started_by=admin_user,
            )

            # Add members to rotation
            for membership in book_club.memberships.all():
                BookClubRotationMembership.objects.create(
                    rotation=rotation,
                    membership=membership,
                    is_in_rotation=True,
                )

            BookClubRotationHistory.objects.create(
                rotation=rotation,
                action_type=BookClubRotationHistory.ActionType.ROTATION_STARTED,
                performed_by=admin_user,
            )

        # Create book cycles (historical)
        start_date = timezone.now() - timedelta(days=cycles * 45)
        current_date = start_date

        for _cycle in range(cycles):
            current_date = self._create_book_cycle(
                book_club=book_club,
                members=list(members),
                admin_user=admin_user,
                start_date=current_date,
            )

        return book_club

    def _create_book_cycle(
        self,
        book_club: BookClub,
        members: list[User],
        admin_user: User,
        start_date: datetime,
    ) -> datetime:
        """Create a complete book cycle: poll -> meeting -> ratings.

        Args:
            book_club: The book club.
            members: Member users.
            admin_user: Admin user.
            start_date: Start date for this cycle.

        Returns:
            Date after cycle completes.
        """
        # Create poll dates
        poll_created_date = start_date
        poll_closes_date = poll_created_date + timedelta(days=7)

        # Create poll with books
        poll = self._create_poll(
            book_club=book_club,
            admin_user=admin_user,
            created_date=poll_created_date,
            closes_date=poll_closes_date,
        )

        # Members vote
        self._create_votes_for_poll(poll, members)

        # Set winner as current book
        winner_option = poll.calculate_winner()
        if winner_option:
            book_club.set_current_book(
                book=winner_option.book,
                set_by_user=admin_user,
                poll=poll,
            )

            # Create meeting
            meeting_date = poll_closes_date + timedelta(days=random.randint(14, 21))  # noqa: S311
            meeting = self._create_meeting(
                book_club=book_club,
                book=winner_option.book,
                members=members,
                meeting_date=meeting_date,
            )

            # Create ratings if meeting is in the past
            if meeting_date < timezone.now():
                self._create_ratings_for_meeting(meeting, members)

        return poll_closes_date + timedelta(days=random.randint(35, 49))  # noqa: S311

    def _create_poll(
        self,
        book_club: BookClub,
        admin_user: User,
        created_date: datetime,
        closes_date: datetime,
    ) -> BookClubPoll:
        """Create a poll with book options.

        Args:
            book_club: The book club.
            admin_user: User creating the poll.
            created_date: When poll was created.
            closes_date: When poll closes.

        Returns:
            The created poll.
        """
        num_books = random.randint(3, 5)  # noqa: S311
        books_data = []

        for _ in range(num_books):
            title_templates = [
                f"The {self.fake.word().title()} of {self.fake.word().title()}",
                f"{self.fake.word().title()} and {self.fake.word().title()}",
                f"The {self.fake.word().title()} {self.fake.word().title()}",
            ]
            title = random.choice(title_templates)  # noqa: S311
            author = self.fake.name()
            books_data.append({"title": title, "author": author})

        opens_date = closes_date - timedelta(days=1)

        poll = BookClubPoll.objects.create_with_books(
            book_club=book_club,
            owned_by_user=admin_user,
            voting_type=BookClubPoll.VotingType.STANDARD,
            poll_closes_at=closes_date,
            books_data=books_data,
            poll_opens_at=opens_date,
        )

        poll.created_at = created_date
        poll.save(update_fields=["created_at"])

        return poll

    def _create_votes_for_poll(
        self,
        poll: BookClubPoll,
        members: list[User],
    ) -> None:
        """Create votes for a poll.

        Args:
            poll: The poll to vote on.
            members: Member users.
        """
        num_voters = random.randint(int(len(members) * 0.6), len(members))  # noqa: S311
        voters = random.sample(members, num_voters)
        poll_options = list(poll.options.all())

        for voter in voters:
            chosen_option = random.choice(poll_options)  # noqa: S311
            vote = BookClubPollVote.objects.create(poll=poll, user=voter)
            BookClubPollVoteOption.objects.create(
                vote=vote,
                option=chosen_option,
                rank=1,
            )

    def _create_meeting(
        self,
        book_club: BookClub,
        book: Book,
        members: list[User],
        meeting_date: datetime,
    ) -> Meeting:
        """Create a meeting with proposal.

        Args:
            book_club: The book club.
            book: The book being discussed.
            members: Member users.
            meeting_date: When the meeting occurs.

        Returns:
            The created meeting.
        """
        in_charge = random.choice(members)  # noqa: S311

        # Create proposal
        date_start = (meeting_date - timedelta(days=2)).date()
        date_end = (meeting_date + timedelta(days=2)).date()
        time_start = meeting_date.replace(hour=17, minute=0).time()
        time_end = meeting_date.replace(hour=21, minute=0).time()
        closes_at = meeting_date - timedelta(days=1)

        proposal = MeetingProposal.objects.create(
            book_club=book_club,
            created_by=in_charge,
            title=f"{meeting_date.strftime('%B')} Book Discussion",
            description="When can everyone meet?",
            date_start=date_start,
            date_end=date_end,
            time_start=time_start,
            time_end=time_end,
            status=MeetingProposal.Status.SCHEDULED,
            closes_at=closes_at,
        )

        # Create availability
        self._create_availability_for_proposal(proposal, members, meeting_date)

        # Create meeting
        locations = [
            f"{self.fake.company()} Cafe",
            f"{self.fake.name()}'s House",
            "Public Library",
        ]

        return Meeting.objects.create(
            book_club=book_club,
            book=book,
            in_charge_user=in_charge,
            meeting_at=meeting_date,
            meeting_location=random.choice(locations),  # noqa: S311
            proposal=proposal,
        )

    def _create_availability_for_proposal(
        self,
        proposal: MeetingProposal,
        members: list[User],
        meeting_datetime: datetime,
    ) -> None:
        """Create availability records for a proposal.

        Args:
            proposal: The meeting proposal.
            members: Member users.
            meeting_datetime: The chosen meeting time.
        """
        num_responders = random.randint(int(len(members) * 0.6), len(members))  # noqa: S311
        responders = random.sample(members, num_responders)

        local_tz = ZoneInfo("America/Los_Angeles")
        time_slots = []
        current_date = proposal.date_start
        while current_date <= proposal.date_end:
            current_dt = datetime.combine(current_date, proposal.time_start, tzinfo=local_tz)
            end_dt = datetime.combine(current_date, proposal.time_end, tzinfo=local_tz)
            while current_dt < end_dt:
                time_slots.append(current_dt)
                current_dt += timedelta(minutes=15)
            current_date += timedelta(days=1)

        availability_records = []
        for user in responders:
            for slot in time_slots:
                if slot == meeting_datetime:
                    level = MeetingAvailability.AvailabilityLevel.AVAILABLE
                else:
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

    def _create_ratings_for_meeting(
        self,
        meeting: Meeting,
        members: list[User],
    ) -> None:
        """Create ratings for a past meeting.

        Args:
            meeting: The meeting.
            members: Member users.
        """
        num_raters = random.randint(int(len(members) * 0.5), int(len(members) * 0.8))  # noqa: S311
        raters = random.sample(members, num_raters)

        for rater in raters:
            if random.random() < UNRATED_BOOK_PROBABILITY:  # noqa: S311
                rating_value = None
            else:
                rating_value = round(random.gauss(3.5, 0.75), 1)
                rating_value = max(0.5, min(5.0, rating_value))

            BookClubRating.objects.create(
                book_club=meeting.book_club,
                book=meeting.book,
                rated_by_user=rater,
                rating=rating_value,
            )

    def _create_attention_items(
        self,
        book_club: BookClub,
        members: list[User],
    ) -> None:
        """Create items requiring demo user attention.

        Creates active poll and open meeting proposal.

        Args:
            book_club: The book club.
            members: Member users.
        """
        now = timezone.now()

        # Create active poll (user hasn't voted)
        books_data = [
            {"title": f"The {self.fake.word().title()} {self.fake.word().title()}", "author": self.fake.name()}
            for _ in range(4)
        ]

        poll = BookClubPoll.objects.create_with_books(
            book_club=book_club,
            owned_by_user=self.demo_user,
            voting_type=BookClubPoll.VotingType.STANDARD,
            poll_closes_at=now + timedelta(days=5),
            books_data=books_data,
        )
        poll.status = BookClubPoll.Status.ACTIVE
        poll.poll_opens_at = now - timedelta(hours=1)
        poll.save(update_fields=["status", "poll_opens_at"])

        # Create open meeting proposal
        date_start = (now + timedelta(days=5)).date()
        date_end = (now + timedelta(days=12)).date()
        time_start = now.replace(hour=18, minute=0, second=0, microsecond=0).time()
        time_end = now.replace(hour=21, minute=0, second=0, microsecond=0).time()
        closes_at = timezone.make_aware(timezone.datetime.combine(date_end, time_end) + timedelta(days=1))

        MeetingProposal.objects.create(
            book_club=book_club,
            created_by=members[1] if len(members) > 1 else self.demo_user,
            title=f"{book_club.name} - Next Meeting",
            description="When can everyone meet to discuss the book?",
            date_start=date_start,
            date_end=date_end,
            time_start=time_start,
            time_end=time_end,
            status=MeetingProposal.Status.OPEN,
            closes_at=closes_at,
        )

        # Create past meeting that needs rating
        book = Book.objects.create(
            title=f"The {self.fake.word().title()} {self.fake.word().title()}",
            author=self.fake.name(),
        )

        Meeting.objects.create(
            book_club=book_club,
            book=book,
            in_charge_user=self.demo_user,
            meeting_at=now - timedelta(days=3),
            meeting_location=f"{self.fake.company()} Cafe",
        )


def create_demo_session() -> User:
    """Create an ephemeral demo user with pre-seeded data.

    Creates a unique demo user with a random username suffix,
    sets expiry time, and clones template demo data.

    Returns:
        The created demo User instance.
    """
    with transaction.atomic():
        # Generate unique username
        unique_id = str(uuid.uuid4())[:8]
        username = f"demo_{unique_id}"
        expires_at = timezone.now() + timedelta(hours=DEMO_SESSION_HOURS)

        # Create demo user
        demo_user = User.objects.create_user(
            username=username,
            email=f"{username}@demo.invalid",
            password=None,
            is_demo=True,
            demo_expires_at=expires_at,
        )

        # Clone template data
        generator = DemoDataGenerator(demo_user, expires_at)
        generator.generate_all()

        return demo_user


def cleanup_expired_demo_sessions() -> int:
    """Delete all expired demo users and their data.

    Returns:
        Number of demo sessions cleaned up.
    """
    expired_users = User.objects.filter(
        is_demo=True,
        demo_expires_at__lt=timezone.now(),
    )

    count = expired_users.count()

    for user in expired_users:
        # Activity stream cleanup will be added in Step 8
        user.delete()  # Cascade handles related data

    return count
