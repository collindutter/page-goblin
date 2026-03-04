"""Ranked Choice Voting (Instant Runoff) data structures and utilities."""

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from uuid import UUID


@dataclass
class RCVBordaPoints:
    """Borda-style points breakdown used for tiebreaking.

    When RCV results in a tie (either final or for elimination), Borda points
    are calculated: 1st choice = N points, 2nd = N-1, etc. (N = total options in poll).
    """

    option_points: dict[UUID, int]  # option_id -> total points
    option_rank_breakdown: dict[UUID, dict[int, int]]  # option_id -> {rank: count}
    total_books: int  # N (for display: "1st worth N pts, 2nd worth N-1 pts...")
    tiebreaker_used: bool  # True if points broke the tie (vs falling back to option_index)


@dataclass
class RCVVoteTransfer:
    """Represents votes transferred from an eliminated option to another option."""

    from_option_id: UUID
    to_option_id: UUID | None  # None = exhausted ballot (no more ranked choices)
    vote_count: int
    voter_ids: list[UUID] = field(default_factory=list)


@dataclass
class RCVRoundResult:
    """Represents the state after one round of instant-runoff voting."""

    round_number: int
    vote_counts: dict[UUID, int]  # option_id -> vote count
    total_active_votes: int
    majority_threshold: float
    eliminated_option_id: UUID | None  # None if this is the final round with a winner
    winner_option_id: UUID | None  # Set if someone achieved majority
    transfers: list[RCVVoteTransfer]  # How votes moved after elimination
    is_tie_break: bool = False  # True if elimination was decided by tie-breaker
    borda_points: RCVBordaPoints | None = None  # Set when tie-break uses points


@dataclass
class RCVResult:
    """Complete result of an RCV calculation with round-by-round data."""

    winner_option_id: UUID | None
    rounds: list[RCVRoundResult]
    total_ballots: int
    exhausted_ballots: int  # Ballots that ran out of ranked choices before winner determined
