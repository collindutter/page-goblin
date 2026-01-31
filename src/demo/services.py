"""Demo session services.

This module handles creation and cleanup of ephemeral demo sessions.
Creates isolated sandbox environments with rich pre-seeded data.
"""

from __future__ import annotations

import random
import uuid
from datetime import datetime, timedelta
from typing import TYPE_CHECKING

from actstream import action
from actstream.models import Action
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
    BookClubRole,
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
DEMO_MEMBER_COUNT = 7  # Total members including demo user
HISTORY_MONTHS = 6
RATING_PROBABILITY = 0.80  # 80% chance other users rate a book
MIN_MEMBERS_FOR_ROTATION_HISTORY = 2  # Need at least this many members to remove one


# Time rounding constants
MINUTES_PER_HOUR = 60
MINUTE_INCREMENT = 15


def _round_to_15_minutes(dt: datetime) -> datetime:
    """Round a datetime to the nearest 15-minute increment.

    Args:
        dt: The datetime to round.

    Returns:
        The datetime rounded to the nearest 15 minutes.
    """
    minute = dt.minute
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
    rounded = round(value * 2) / 2
    return max(0.5, min(5.0, rounded))


class DemoDataGenerator:
    """Generates demo data for a demo session.

    Creates book clubs with realistic history, including polls,
    meetings, ratings, and rotations over 6 months.
    """

    def __init__(self, demo_user: User, expires_at: datetime) -> None:
        """Initialize the generator.

        Args:
            demo_user: The primary demo user.
            expires_at: When the demo session expires.
        """
        self.demo_user = demo_user
        self.expires_at = expires_at
        self.fake = Faker()
        # Use session-specific seed for variety
        session_seed = hash(demo_user.username) % (2**32)
        Faker.seed(session_seed)
        random.seed(session_seed)
        # Track actions for backdating
        self._pending_action_updates: list[tuple[int, datetime]] = []

    def generate_all(self) -> None:
        """Generate all demo data."""
        # Create fake demo members (6 others + demo user = 7 total)
        other_members = self._create_demo_members(count=DEMO_MEMBER_COUNT - 1)
        all_members = [self.demo_user, *other_members]

        # ===== 2 ADMIN CLUBS (demo user is admin) =====

        # Admin Club 1: Rotation enabled with ended rotation, 1 book/month, RANKED_CHOICE voting
        admin_club_1 = self._create_admin_club(
            name="The Seasoned Readers",
            members=all_members[:6],  # 6 members
            books_per_cycle=1,  # monthly
            include_rotation=True,
            rotation_ended=True,
            voting_type=BookClubPoll.VotingType.RANKED_CHOICE,
        )

        # Admin Club 2: Different config, 1 book every 2 months
        self._create_admin_club(
            name=f"The {self.fake.word().title()} Circle",
            members=all_members[1:5],  # 4 members (demo + 3 others)
            books_per_cycle=2,  # bi-monthly
            include_rotation=False,
            rotation_ended=False,
        )

        # ===== 3 NON-ADMIN CLUBS (demo user is member) =====

        # Non-admin Club 1: 1 book/month, RANKED_CHOICE voting
        self._create_member_club(
            name=f"{self.fake.city()} Book Society",
            admin=other_members[0],
            members=all_members[:5],  # 5 members
            books_per_cycle=1,
            voting_type=BookClubPoll.VotingType.RANKED_CHOICE,
        )

        # Non-admin Club 2: 1 book/month
        self._create_member_club(
            name=f"The {self.fake.word().title()} Readers",
            admin=other_members[1],
            members=[self.demo_user, *other_members[1:6]],  # 6 members
            books_per_cycle=1,
        )

        # Non-admin Club 3: 1 book every 2 months
        self._create_member_club(
            name=f"{self.fake.last_name()}'s Book Club",
            admin=other_members[2],
            members=[self.demo_user, *other_members[2:6]],  # 5 members
            books_per_cycle=2,
        )

        # Create attention items for demo user in admin club
        self._create_attention_items(admin_club_1, all_members[:6])

        # Apply all backdated timestamps to actions
        self._apply_action_backdates()

    def _create_demo_members(self, count: int) -> list[User]:
        """Create fake demo member users.

        Args:
            count: Number of members to create.

        Returns:
            List of created demo users.
        """
        members = []
        for i in range(count):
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

    def _create_admin_club(  # noqa: PLR0913
        self,
        name: str,
        members: Sequence[User],
        books_per_cycle: int,
        *,
        include_rotation: bool,
        rotation_ended: bool,
        voting_type: BookClubPoll.VotingType = BookClubPoll.VotingType.STANDARD,
    ) -> BookClub:
        """Create a book club where demo user is admin.

        Args:
            name: Book club name.
            members: List of member users (demo user should be first).
            books_per_cycle: Months per book (1 = monthly, 2 = bi-monthly).
            include_rotation: Whether to enable rotation.
            rotation_ended: Whether to have an ended rotation.
            voting_type: The voting type for polls.

        Returns:
            The created BookClub.
        """
        book_club = BookClub.objects.create_with_admin(name=name, admin_user=self.demo_user)
        self._backdate_action(book_club, months_ago=HISTORY_MONTHS)

        # Add other members
        for member in members:
            if member != self.demo_user:
                BookClubMembership.objects.create(
                    user=member,
                    book_club=book_club,
                    role=book_club.get_role(BookClubRole.RoleType.MEMBER),
                )

        # Handle rotation
        if include_rotation:
            self._setup_rotation(book_club, with_history=rotation_ended)

        # Create historical book cycles
        self._create_history(book_club, list(members), books_per_cycle, voting_type=voting_type)

        return book_club

    def _create_member_club(
        self,
        name: str,
        admin: User,
        members: Sequence[User],
        books_per_cycle: int,
        voting_type: BookClubPoll.VotingType = BookClubPoll.VotingType.STANDARD,
    ) -> BookClub:
        """Create a book club where demo user is just a member.

        Args:
            name: Book club name.
            admin: The admin user (not demo user).
            members: List of member users (must include demo user).
            books_per_cycle: Months per book (1 = monthly, 2 = bi-monthly).
            voting_type: The voting type for polls.

        Returns:
            The created BookClub.
        """
        book_club = BookClub.objects.create_with_admin(name=name, admin_user=admin)
        self._backdate_action(book_club, months_ago=HISTORY_MONTHS)

        # Add other members including demo user
        for member in members:
            if member != admin:
                BookClubMembership.objects.create(
                    user=member,
                    book_club=book_club,
                    role=book_club.get_role(BookClubRole.RoleType.MEMBER),
                )

        # Create historical book cycles
        self._create_history(book_club, list(members), books_per_cycle, voting_type=voting_type)

        return book_club

    def _setup_rotation(self, book_club: BookClub, *, with_history: bool) -> None:
        """Set up an active rotation for a book club with optional history.

        Args:
            book_club: The book club.
            with_history: If True, create history showing rotation started and
                          one member removed from rotation.
        """
        config = book_club.get_configuration()
        if config:
            config.rotation_enabled = True
            config.save(update_fields=["rotation_enabled", "updated_at"])

        admin_membership = book_club.memberships.admins_only().first()
        if not admin_membership:
            return

        # Create an active rotation
        rotation = BookClubRotation.objects.create(
            book_club=book_club,
            rotation_number=1,
            is_active=True,
            started_by=admin_membership.user,
        )

        # Add all members to rotation
        memberships = list(book_club.memberships.all())
        for membership in memberships:
            BookClubRotationMembership.objects.create(
                rotation=rotation,
                membership=membership,
                is_in_rotation=True,
            )

        # Record rotation started
        start_date = _round_to_15_minutes(timezone.now() - timedelta(days=HISTORY_MONTHS * 30))
        history_entry = BookClubRotationHistory.objects.create(
            rotation=rotation,
            action_type=BookClubRotationHistory.ActionType.ROTATION_STARTED,
            performed_by=admin_membership.user,
        )
        history_entry.performed_at = start_date
        BookClubRotationHistory.objects.filter(pk=history_entry.pk).update(performed_at=start_date)

        # Send activity action for rotation start
        action.send(
            admin_membership.user,
            verb="started rotation",
            target=rotation,
            action_object=book_club,
        )
        self._backdate_action(rotation, timestamp=start_date)

        if with_history and len(memberships) > MIN_MEMBERS_FOR_ROTATION_HISTORY:
            # Remove one non-admin member from rotation to show history
            non_admin_memberships = [m for m in memberships if not m.is_admin]
            if non_admin_memberships:
                removed_membership = non_admin_memberships[0]
                rotation_membership = BookClubRotationMembership.objects.get(
                    rotation=rotation,
                    membership=removed_membership,
                )
                rotation_membership.is_in_rotation = False
                rotation_membership.save(update_fields=["is_in_rotation"])

                # Record the removal (2 months ago)
                removal_date = _round_to_15_minutes(timezone.now() - timedelta(days=60))
                removal_history = BookClubRotationHistory.objects.create(
                    rotation=rotation,
                    action_type=BookClubRotationHistory.ActionType.MEMBER_REMOVED,
                    membership=removed_membership,
                    performed_by=admin_membership.user,
                )
                BookClubRotationHistory.objects.filter(pk=removal_history.pk).update(performed_at=removal_date)

                # Send activity action for member removal
                action.send(
                    admin_membership.user,
                    verb="removed from rotation",
                    target=removed_membership.user,
                    action_object=book_club,
                )
                self._backdate_action(removed_membership.user, timestamp=removal_date)

    def _create_history(
        self,
        book_club: BookClub,
        members: list[User],
        books_per_cycle: int,
        voting_type: BookClubPoll.VotingType = BookClubPoll.VotingType.STANDARD,
    ) -> None:
        """Create 6 months of book club history.

        Args:
            book_club: The book club.
            members: Member users.
            books_per_cycle: Months per book (1 = monthly, 2 = bi-monthly).
            voting_type: The voting type for polls.
        """
        admin_user = book_club.memberships.admins_only().first()
        if not admin_user:
            return
        admin = admin_user.user

        num_books = HISTORY_MONTHS // books_per_cycle
        start_date = _round_to_15_minutes(timezone.now() - timedelta(days=HISTORY_MONTHS * 30))

        for i in range(num_books):
            cycle_start = start_date + timedelta(days=i * books_per_cycle * 30)
            self._create_book_cycle(
                book_club=book_club,
                members=members,
                admin_user=admin,
                start_date=cycle_start,
                voting_type=voting_type,
            )

    def _create_book_cycle(
        self,
        book_club: BookClub,
        members: list[User],
        admin_user: User,
        start_date: datetime,
        voting_type: BookClubPoll.VotingType = BookClubPoll.VotingType.STANDARD,
    ) -> None:
        """Create a complete book cycle: poll -> meeting -> ratings.

        Args:
            book_club: The book club.
            members: Member users.
            admin_user: Admin user.
            start_date: Start date for this cycle.
            voting_type: The voting type for the poll.
        """
        poll_created_date = start_date
        poll_closes_date = poll_created_date + timedelta(days=7)

        # Create poll with books
        poll = self._create_poll(
            book_club=book_club,
            admin_user=admin_user,
            created_date=poll_created_date,
            closes_date=poll_closes_date,
            voting_type=voting_type,
        )

        # Members vote
        self._create_votes_for_poll(poll, members)

        # Explicitly close the poll so RCV visualization works
        poll.status = BookClubPoll.Status.CLOSED
        poll.save(update_fields=["status"])

        # Set winner as current book
        winner_option = poll.calculate_winner()
        if not winner_option:
            return

        book_club.set_current_book(
            book=winner_option.book,
            set_by_user=admin_user,
            poll=poll,
        )
        self._backdate_action(winner_option.book, timestamp=poll_closes_date)

        # Create meeting (2-3 weeks after poll closes)
        meeting_offset = random.randint(14, 21)  # noqa: S311
        meeting_date = _round_to_15_minutes(poll_closes_date + timedelta(days=meeting_offset))

        # Only create meeting if it's in the past
        if meeting_date < timezone.now():
            meeting = self._create_meeting(
                book_club=book_club,
                book=winner_option.book,
                members=members,
                meeting_date=meeting_date,
            )

            # Create ratings
            self._create_ratings(
                book_club=book_club,
                book=meeting.book,
                members=members,
                rating_date=_round_to_15_minutes(meeting_date + timedelta(days=1)),
            )

    def _create_poll(  # noqa: PLR0913
        self,
        book_club: BookClub,
        admin_user: User,
        created_date: datetime,
        closes_date: datetime,
        voting_type: BookClubPoll.VotingType = BookClubPoll.VotingType.STANDARD,
        min_books: int = 3,
    ) -> BookClubPoll:
        """Create a poll with book options.

        Args:
            book_club: The book club.
            admin_user: User creating the poll.
            created_date: When poll was created.
            closes_date: When poll closes.
            voting_type: The voting type for the poll.
            min_books: Minimum number of book options.

        Returns:
            The created poll.
        """
        # Get members to cycle through as suggesters
        members = list(book_club.members.all())

        num_books = random.randint(max(3, min_books), max(5, min_books))  # noqa: S311
        books_data: list[dict] = []

        for i in range(num_books):
            title_templates = [
                f"The {self.fake.word().title()} of {self.fake.word().title()}",
                f"{self.fake.word().title()} and {self.fake.word().title()}",
                f"The {self.fake.word().title()} {self.fake.word().title()}",
                f"A {self.fake.word().title()} in {self.fake.word().title()}",
            ]
            title = random.choice(title_templates)  # noqa: S311
            author = self.fake.name()
            book_entry: dict = {"title": title, "author": author}
            if members:
                book_entry["suggested_by"] = members[i % len(members)]
            books_data.append(book_entry)

        opens_date = _round_to_15_minutes(created_date + timedelta(days=1))

        poll = BookClubPoll.objects.create_with_books(
            book_club=book_club,
            owned_by_user=admin_user,
            voting_type=voting_type,
            poll_closes_at=closes_date,
            books_data=books_data,
            poll_opens_at=opens_date,
        )

        # Backdate the poll
        poll.created_at = created_date
        poll.save(update_fields=["created_at"])

        # Send activity action for poll creation (create_with_books doesn't do this)
        action.send(
            admin_user,
            verb="created book poll",
            target=poll,
            action_object=book_club,
        )
        self._backdate_action(poll, timestamp=created_date)

        return poll

    def _create_votes_for_poll(
        self,
        poll: BookClubPoll,
        members: list[User],
    ) -> None:
        """Create votes for a poll.

        For RCV polls, creates varied ranking patterns to demonstrate
        instant runoff elimination rounds.

        Args:
            poll: The poll to vote on.
            members: Member users.
        """
        # 60-100% of members vote
        num_voters = random.randint(int(len(members) * 0.6), len(members))  # noqa: S311
        voters = random.sample(members, num_voters)
        poll_options = list(poll.options.all())

        is_rcv = poll.voting_type == BookClubPoll.VotingType.RANKED_CHOICE

        for i, voter in enumerate(voters):
            vote = BookClubPollVote.objects.create(poll=poll, user=voter)

            if is_rcv:
                # Create varied RCV rankings for interesting elimination scenarios
                self._create_rcv_vote_options(vote, poll_options, voter_index=i)
            else:
                # Standard voting: just pick one option
                chosen_option = random.choice(poll_options)  # noqa: S311
                BookClubPollVoteOption.objects.create(
                    vote=vote,
                    option=chosen_option,
                    rank=1,
                )

    def _create_rcv_vote_options(
        self,
        vote: BookClubPollVote,
        poll_options: list,
        voter_index: int,
    ) -> None:
        """Create RCV vote options where voter ranks ALL options.

        Creates voting patterns that lead to interesting elimination scenarios
        by distributing first-choice votes across options while ensuring every
        voter ranks every option.

        Args:
            vote: The vote to add options to.
            poll_options: List of poll options.
            voter_index: Index of voter for distributing first choices.
        """
        # Bias toward different options based on voter index to spread first-choice votes
        shuffled_options = poll_options.copy()
        preferred_idx = voter_index % len(poll_options)
        preferred = shuffled_options.pop(preferred_idx)
        random.shuffle(shuffled_options)
        shuffled_options.insert(0, preferred)

        # Rank ALL options (every voter ranks every option)
        vote_options = [
            BookClubPollVoteOption(
                vote=vote,
                option=opt,
                rank=rank,
            )
            for rank, opt in enumerate(shuffled_options, start=1)
        ]
        BookClubPollVoteOption.objects.bulk_create(vote_options)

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
        date_start = (meeting_date - timedelta(days=5)).date()
        date_end = (meeting_date + timedelta(days=2)).date()
        time_start = meeting_date.replace(hour=17, minute=0).time()
        time_end = meeting_date.replace(hour=21, minute=0).time()
        closes_at = _round_to_15_minutes(meeting_date - timedelta(days=1))

        # Generate selected_dates list from date range
        selected_dates = []
        current = date_start
        while current <= date_end:
            selected_dates.append(current.isoformat())
            current += timedelta(days=1)

        proposal = MeetingProposal.objects.create(
            book_club=book_club,
            created_by=in_charge,
            title=f"{meeting_date.strftime('%B')} Book Discussion",
            description="When can everyone meet?",
            time_start=time_start,
            time_end=time_end,
            status=MeetingProposal.Status.SCHEDULED,
            closes_at=closes_at,
            selected_dates=selected_dates,
        )

        # Create availability
        self._create_availability_for_proposal(proposal, members, meeting_date)

        # Create meeting
        locations = [
            f"{self.fake.company()} Cafe",
            f"{self.fake.first_name()}'s House",
            "Public Library",
            "Community Center",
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

        time_slots = self._generate_time_slots(proposal)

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

    def _create_partial_availability_for_proposal(
        self,
        proposal: MeetingProposal,
        members: list[User],
    ) -> None:
        """Create partial availability from some members (not demo user).

        This makes the open proposal look more realistic with some responses.

        Args:
            proposal: The meeting proposal.
            members: Member users.
        """
        # Get members excluding demo user (they haven't responded yet)
        other_members = [m for m in members if m != self.demo_user]
        if not other_members:
            return

        # 50-80% of other members have responded
        num_responders = random.randint(  # noqa: S311
            max(1, int(len(other_members) * 0.5)),
            len(other_members),
        )
        responders = random.sample(other_members, num_responders)

        time_slots = self._generate_time_slots(proposal)

        availability_records = []
        for user in responders:
            for slot in time_slots:
                # Random availability
                level = random.choice(  # noqa: S311
                    [
                        MeetingAvailability.AvailabilityLevel.UNAVAILABLE,
                        MeetingAvailability.AvailabilityLevel.UNAVAILABLE,
                        MeetingAvailability.AvailabilityLevel.AVAILABLE,
                        MeetingAvailability.AvailabilityLevel.AVAILABLE,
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

    def _generate_time_slots(self, proposal: MeetingProposal) -> list[datetime]:
        """Generate time slots for a proposal.

        Args:
            proposal: The meeting proposal.

        Returns:
            List of datetime objects for each 15-minute slot.
        """
        from datetime import date as dt_date  # noqa: PLC0415

        time_slots = []
        # Parse selected_dates to get date range
        selected_dates = [dt_date.fromisoformat(d) for d in proposal.selected_dates]
        if not selected_dates:
            return time_slots

        date_start = min(selected_dates)
        date_end = max(selected_dates)

        current_date = date_start
        while current_date <= date_end:
            current_dt = timezone.make_aware(datetime.combine(current_date, proposal.time_start))
            end_dt = timezone.make_aware(datetime.combine(current_date, proposal.time_end))
            while current_dt < end_dt:
                time_slots.append(current_dt)
                current_dt += timedelta(minutes=15)
            current_date += timedelta(days=1)
        return time_slots

    def _create_ratings(
        self,
        book_club: BookClub,
        book: Book,
        members: list[User],
        rating_date: datetime,
    ) -> None:
        """Create ratings for a book.

        All users (including demo user) have 80% chance of rating each book.

        Args:
            book_club: The book club.
            book: The book to rate.
            members: Member users.
            rating_date: When ratings were created.
        """
        for member in members:
            # All users have 80% chance of rating
            should_rate = random.random() < RATING_PROBABILITY  # noqa: S311

            if not should_rate:
                continue

            # Generate rating (uniform distribution across valid half-star values)
            rating_value = _round_rating_to_half_star(random.uniform(0.5, 5.0))  # noqa: S311

            rating = BookClubRating.objects.create(
                book_club=book_club,
                book=book,
                rated_by_user=member,
                rating=rating_value,
            )
            rating.created_at = rating_date
            rating.save(update_fields=["created_at"])
            self._backdate_action(book, timestamp=rating_date, actor=member, verb="rated")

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
        now = _round_to_15_minutes(timezone.now())

        # Create active poll (user hasn't voted) - use RANKED_CHOICE to match the club
        books_data = [
            {
                "title": f"The {self.fake.word().title()} {self.fake.word().title()}",
                "author": self.fake.name(),
                "suggested_by": members[i % len(members)] if members else None,
            }
            for i in range(4)
        ]

        poll = BookClubPoll.objects.create_with_books(
            book_club=book_club,
            owned_by_user=self.demo_user,
            voting_type=BookClubPoll.VotingType.RANKED_CHOICE,
            poll_closes_at=_round_to_15_minutes(now + timedelta(days=5)),
            books_data=books_data,
        )
        poll.status = BookClubPoll.Status.ACTIVE
        poll.poll_opens_at = _round_to_15_minutes(now - timedelta(hours=1))
        poll.save(update_fields=["status", "poll_opens_at"])

        # Create open meeting proposal with valid future dates and 15-minute aligned times
        from datetime import time as dt_time  # noqa: PLC0415

        date_start = (now + timedelta(days=5)).date()
        date_end = (now + timedelta(days=12)).date()
        # Generate selected_dates list (YYYY-MM-DD format) - required for time slot generation
        selected_dates = []
        current = date_start
        while current <= date_end:
            selected_dates.append(current.isoformat())
            current += timedelta(days=1)
        # Use explicit times aligned to 15-minute increments
        time_start = dt_time(hour=18, minute=0)  # 6:00 PM
        time_end = dt_time(hour=21, minute=0)  # 9:00 PM
        # closes_at should be after date_end (rounded to 15-min)
        closes_at = _round_to_15_minutes(timezone.now() + timedelta(days=14))

        proposal = MeetingProposal.objects.create(
            book_club=book_club,
            created_by=members[1] if len(members) > 1 else self.demo_user,
            title=f"{book_club.name} - Next Meeting",
            description="When can everyone meet to discuss the book?",
            selected_dates=selected_dates,
            time_start=time_start,
            time_end=time_end,
            status=MeetingProposal.Status.OPEN,
            closes_at=closes_at,
        )

        # Add some existing availability from other members so it looks realistic
        self._create_partial_availability_for_proposal(proposal, members)

        # Create past meeting that needs rating (demo user hasn't rated)
        book = Book.objects.create(
            title=f"The {self.fake.word().title()} {self.fake.word().title()}",
            author=self.fake.name(),
        )

        Meeting.objects.create(
            book_club=book_club,
            book=book,
            in_charge_user=self.demo_user,
            meeting_at=_round_to_15_minutes(now - timedelta(days=3)),
            meeting_location=f"{self.fake.company()} Cafe",
        )

    def _backdate_action(
        self,
        target: Book | BookClub | BookClubPoll | BookClubRotation | User,
        timestamp: datetime | None = None,
        months_ago: int | None = None,
        actor: User | None = None,
        verb: str | None = None,
    ) -> None:
        """Queue an action for backdating.

        Args:
            target: The target object of the action.
            timestamp: Exact timestamp to set.
            months_ago: Alternative to timestamp - set to X months ago.
            actor: Specific actor to match (optional).
            verb: Specific verb to match (optional).
        """
        if months_ago is not None:
            timestamp = timezone.now() - timedelta(days=months_ago * 30)

        if timestamp is None:
            return

        # Find the most recent action for this target
        from django.contrib.contenttypes.models import ContentType  # noqa: PLC0415

        ct = ContentType.objects.get_for_model(target)
        actions = Action.objects.filter(
            target_content_type=ct,
            target_object_id=str(target.pk),  # type: ignore[union-attr]
        )

        if actor:
            actions = actions.filter(actor_object_id=str(actor.pk))
        if verb:
            actions = actions.filter(verb__icontains=verb)

        actions = actions.order_by("-timestamp")

        if actions.exists():
            action = actions.first()
            if action:
                self._pending_action_updates.append((action.pk, timestamp))

    def _apply_action_backdates(self) -> None:
        """Apply all pending action timestamp updates."""
        for action_pk, timestamp in self._pending_action_updates:
            Action.objects.filter(pk=action_pk).update(timestamp=timestamp)


def create_demo_session() -> User:
    """Create an ephemeral demo user with pre-seeded data.

    Creates a unique demo user with a random username suffix,
    sets expiry time, and clones template demo data.

    Returns:
        The created demo User instance.
    """
    with transaction.atomic():
        # Generate unique username
        fake = Faker()
        first_name = fake.first_name()
        last_name = fake.last_name()
        unique_id = str(uuid.uuid4())[:8]
        username = f"demo_{unique_id}"
        expires_at = timezone.now() + timedelta(hours=DEMO_SESSION_HOURS)

        # Create demo user
        demo_user = User.objects.create_user(
            username=username,
            email=f"{username}@demo.invalid",
            password=None,
            first_name=first_name,
            last_name=last_name,
            is_demo=True,
            demo_expires_at=expires_at,
        )

        # Clone template data
        generator = DemoDataGenerator(demo_user, expires_at)
        generator.generate_all()

        return demo_user


def cleanup_expired_demo_sessions() -> int:
    """Delete all expired demo users and their data.

    Also cleans up orphaned book clubs (no members) and orphan books
    (no relationships) that may remain after demo user deletion.

    Returns:
        Number of demo sessions cleaned up.
    """
    expired_users = User.objects.filter(
        is_demo=True,
        demo_expires_at__lt=timezone.now(),
    )

    count = expired_users.count()

    for user in expired_users:
        # Activity stream cleanup handled by middleware
        user.delete()  # Cascade handles related data

    # Clean up orphan book clubs (no members left after demo user deletion)
    BookClub.objects.filter(memberships__isnull=True).delete()

    # Clean up orphan books (no poll options, ratings, meetings, or current_book refs)
    Book.objects.filter(
        poll_options__isnull=True,
        book_club_ratings__isnull=True,
        meetings__isnull=True,
        current_for_book_clubs__isnull=True,
    ).delete()

    return count
