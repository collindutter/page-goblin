"""Ranked Choice Voting (Instant Runoff) data structures and utilities."""

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from uuid import UUID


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


@dataclass
class RCVResult:
    """Complete result of an RCV calculation with round-by-round data."""

    winner_option_id: UUID | None
    rounds: list[RCVRoundResult]
    total_ballots: int
    exhausted_ballots: int  # Ballots that ran out of ranked choices before winner determined
