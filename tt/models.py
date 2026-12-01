"""Data models. Everything here is derived state, rebuilt from the event log."""

from dataclasses import dataclass, field, asdict
from typing import Optional


@dataclass
class Scoring:
    best_of: int = 3
    points_to: int = 11
    win_by: int = 2
    # What players are asked for (docs/plan-door-challenge-friction.md 3.2):
    # "points", game by game, or "sets", the result alone in one tap (2:1).
    # A sets-only result is stored as one [1, 0] or [0, 1] per set — a real
    # game can never end 1:0, so it is unmistakable (is_sets) — which keeps
    # the winner, set difference and two sides agreeing exactly as they
    # were, and invents no points. Standings in a sets cup ignore points.
    detail: str = "points"

    def games_to_win(self) -> int:
        return self.best_of // 2 + 1

    def sets_only(self) -> bool:
        return self.detail == "sets"

    def to_dict(self):
        # by hand: this runs for every row of every running order, and
        # dataclasses.asdict is a deep copy that costs ten times as much
        d = {"best_of": self.best_of, "points_to": self.points_to,
             "win_by": self.win_by}
        if self.detail == "sets":
            d["detail"] = "sets"
        return d

    @staticmethod
    def from_dict(d):
        d = d or {}
        return Scoring(
            best_of=int(d.get("best_of", 3)),
            points_to=int(d.get("points_to", 11)),
            win_by=int(d.get("win_by", 2)),
            detail="sets" if d.get("detail") == "sets" else "points",
        )


def is_sets(games) -> bool:
    """Whether a score is a sets-only result: one [1, 0] or [0, 1] per set."""
    return bool(games) and all(sorted(g) == [0, 1] for g in games)


def sets_games(won, lost):
    """A sets-only result as stored: the winner's sets first, so the two
    sides reporting the same result report the same thing."""
    return [[1, 0]] * int(won) + [[0, 1]] * int(lost)


def score_line(games, sep=" "):
    """A score as people read it: "11:7 11:5", or "2:1" for sets only."""
    if is_sets(games):
        w = sum(1 for a, b in games if a > b)
        return f"{w}:{len(games) - w}"
    return sep.join(f"{a}:{b}" for a, b in games)


@dataclass
class Person:
    """Somebody the club knows, as opposed to somebody playing tonight.

    Venue-level state, like tables and cups: an event clears its roster, this
    outlives it. What it is really for is the strength — a name is as fast to
    type as to search for, but the number you tuned by eye last month is a
    judgement worth keeping, and it is what makes a returning player's first
    pairing a good one."""
    id: str
    name: str
    strength: float = 5.0
    note: str = ""
    last_seen: str = ""            # the event id they last played in
    # the Telegram account that is this person — only ever set by something
    # the door witnessed (see docs/telegram.md), never matched up by name
    tg_id: Optional[int] = None
    tg_name: str = ""              # how the console shows it: @handle or first name

    def to_dict(self):
        return asdict(self)


@dataclass
class Player:
    id: str
    name: str
    strength: float = 5.0          # 1..10, organiser estimate
    active: bool = True
    person_id: Optional[str] = None   # who they are in the club directory
    # the name as given, surname and all. `name` is what everybody else
    # sees: the first name, and only as much of the surname as it takes to
    # tell two of them apart (Store.labels). Empty in older logs, where the
    # name was all there was
    full: str = ""

    def to_dict(self):
        return asdict(self)


@dataclass
class Entrant:
    """A competing unit: one player (singles / scramble pool) or a fixed pair."""
    id: str
    name: str
    player_ids: list[str]
    active: bool = True
    cup_id: str = ""        # the pool they were admitted to; "" = no cup
    added_ts: float = 0.0   # when they came in — the door's "in at 18:32"

    def to_dict(self):
        return asdict(self)


@dataclass
class Match:
    id: str
    format_id: str
    side_a: list[str] = field(default_factory=list)   # player ids
    side_b: list[str] = field(default_factory=list)
    entrant_a: Optional[str] = None
    entrant_b: Optional[str] = None
    label: str = ""
    meta: dict = field(default_factory=dict)          # group / round / bracket wiring
    scoring: Scoring = field(default_factory=Scoring)
    table: Optional[int] = None
    status: str = "pending"                           # pending|live|done|void
    games: list[list[int]] = field(default_factory=list)
    winner: Optional[str] = None                      # 'a' | 'b'
    seq: int = 0
    queued_seq: int = 0
    # wall-clock, taken from the event log so a replay reproduces them: how
    # long matches actually take is what turns a queue position into a time
    started_ts: Optional[float] = None
    done_ts: Optional[float] = None

    def duration(self) -> Optional[float]:
        if self.started_ts and self.done_ts and self.done_ts > self.started_ts:
            return self.done_ts - self.started_ts
        return None

    def is_filled(self) -> bool:
        return bool(self.entrant_a and self.entrant_b)

    def players(self) -> list[str]:
        return list(self.side_a) + list(self.side_b)

    def to_dict(self):
        d = asdict(self)
        d["scoring"] = self.scoring.to_dict()
        return d


@dataclass
class Table:
    number: int
    name: str = ""
    paused: bool = False
    match_id: Optional[str] = None
    cup_id: Optional[str] = None       # None = shared; tagged = reserved for that cup
    loan: bool = False                 # open to any cup for its next match only
    # removed once the match on it is over (round 2): taking a table away
    # never takes a match away from the people playing it
    closing: bool = False

    def to_dict(self):
        return asdict(self)


@dataclass
class Cup:
    """A sub-tournament inside the event, and the unit of entry: a
    registration names exactly one cup, and confirming it lands the entrant
    in that cup's nominated format."""
    id: str
    name: str
    blurb: str = ""                    # one line for the landing page
    entry: str = "single"              # single | pair — what the form asks for
    registration: str = "closed"       # open | closed
    format_id: Optional[str] = None    # where confirmations land
    max_entrants: int = 0              # places in the cup; 0 = no limit
    # what players may do for themselves in this cup (tt/play.py). None is
    # "nobody said": no self check-in, no wait, and scores as the event's
    # old Telegram switch says, so a cup from before this keeps behaving
    self_checkin: Optional[bool] = None
    player_scores: Optional[bool] = None
    score_auto_min: Optional[int] = None
    # open play: minutes past "running long" after which a match nobody
    # kept only so older events load: the clock no longer drops a match (round 2: it asks)
    void_after_min: Optional[int] = None
    # How long past the event's start an entry made ahead holds its place
    # (docs/plan-door-challenge-friction.md 1b). Once it is up, every entry
    # still expected and not in the hall lapses, and the waiting list moves
    # up. None is the default, HOLD_MIN; 0 holds them all evening. Minutes
    # after the start rather than a clock time, so it carries over to the
    # next event with the cup. Only a cup with a limit lapses anybody:
    # without one there is nothing to free.
    hold_min: Optional[int] = None
    # Fordern (plan 2): in open play, one entry may challenge another to
    # be its next opponent. Off unless the cup says so; `challenge_auto`
    # makes every challenge accepted without asking, for a friendly night.
    challenges: Optional[bool] = None
    challenge_auto: Optional[bool] = None

    def to_dict(self):
        return asdict(self)


@dataclass
class Registration:
    """Somebody who put their name down before the night.

    An intent, not an entry: it creates no Player and no Entrant, so nothing
    the dispatcher can see comes from the public side of the wall. It becomes
    real only when an admin confirms whoever actually turned up."""
    id: str
    cup_id: str
    kind: str = "single"           # single | pair | seeking (a partner)
    name: str = ""
    strength: float = 5.0          # claimed, not authoritative
    partner_name: str = ""
    partner_strength: float = 5.0
    team_name: str = ""
    note: str = ""
    # pending | confirmed | dropped | duplicate | cancelled, and the two
    # waiting lists (docs/plan-door-challenge-friction.md 1b):
    #   prewait  signed up from home while the cup was full. Holds no place;
    #            before the doors open it moves up to pending
    #   waitlist in the hall, waiting for a place. Holds no place; it is the
    #            only way into a full cup once the doors are open
    #   lapsed   was pending, did not come by the cup's hold time
    status: str = "pending"
    entrant_id: Optional[str] = None
    matched_with: Optional[str] = None   # kind = seeking: the other one looking
    created_ts: float = 0.0
    # the same names as another entry, and somebody said they are a different
    # team: never grouped with it at the door
    distinct: bool = False
    # Telegram: the account it came from (or was carried onto by `token`),
    # and the person that account already is, if the door ever linked it.
    # Both are claims until confirmation, like everything else here.
    tg_id: Optional[int] = None
    person_id: Optional[str] = None
    # The entry's one secret. It is the registrant's personal link on the web
    # (/me/<token>) and the private link that carries it into the bot
    # (r_<token>). Only ever handed back to them when they register; never
    # in any payload or log view.
    token: str = ""
    rsvp: str = ""                 # "yes" once they answered the reminder
    # Who is behind the entry, across entries (docs/player-identity.md).
    # `holder` is shared by sign-ups from one browser under one name, so
    # the door knows two cups' entries are one person without asking. The
    # partner of a pair gets the same three things: a link of their own
    # (`partner_token`, forwarded by whoever registered), the Telegram
    # account that opened it, and a holder their own later sign-ups share.
    holder: str = ""
    partner_token: str = ""
    partner_tg_id: Optional[int] = None
    partner_holder: str = ""
    # Where it stands on a waiting list: the seq of the event that put it at
    # the back of one. Checking in from the pre list keeps it (signing up
    # early counts, once you are here); anything that sends somebody to the
    # back of a list sets it anew.
    wait_seq: int = 0
    # In the hall without a place in the cup yet: on the live list, or a lone
    # seeker who checked in and waits for a partner. Never lapses.
    present: bool = False
    # who the partner is, settled at the door when a pair joins the live list
    partner_person_id: Optional[str] = None
    # Going home and coming back to a full cup: the entry it returns, rather
    # than a new one, so tonight's results stay theirs
    rejoin: bool = False
    # the desk has to say who somebody is before they can move up
    desk: bool = False
    promoted_ts: Optional[float] = None   # when a waiting list moved it up

    def to_dict(self):
        d = asdict(self)
        for k in ("token", "partner_token", "holder", "partner_holder"):
            d.pop(k, None)
        return d


@dataclass
class QueueEntry:
    entrant_id: str
    format_id: str
    joined_seq: int
    passes: int = 0        # dispatch rounds survived without being matched

    def to_dict(self):
        return asdict(self)


def decide_winner(games: list[list[int]], scoring: Scoring) -> Optional[str]:
    need = scoring.games_to_win()
    a = sum(1 for g in games if g[0] > g[1])
    b = sum(1 for g in games if g[1] > g[0])
    if a >= need:
        return "a"
    if b >= need:
        return "b"
    return None
