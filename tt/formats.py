"""Formats.

Every format answers one question: which match is ready to go on a table now?
That is the whole interface. Group stage, bracket, Swiss and open play differ
only in how they answer it, which is why they can share a table pool.

Replay safety: `on_result` may only mutate existing matches (filling bracket
slots). Anything that *creates* a match happens in `start` / `tick` /
`commit`, which run at request time and emit events into the log.

Deciding and committing are deliberately separate. `propose` works out what
this format would put on a table and changes nothing; `Proposal.commit` is
what actually writes it to the log. That split is what lets the dispatcher
ask every cup what it wants *before* choosing between them, instead of
handing the table to the first format that answered — which is how one cup
used to take every table all evening.
"""

import math
import random
from collections import defaultdict

from .models import Scoring

# its own generator, so drawing a round never disturbs anybody else's
# random sequence (the simulator's seeded results included)
_draw = random.Random()

# Strength is parked, same as in the console (SHOW_STRENGTH in app.js): it is
# still stored, but nothing pairs, seeds or draws on it while this is off.
# Flip to bring the strength-based matchmaking back.
USE_STRENGTH = False


class Proposal:
    """A match a format is offering to put on a table. Nothing is written
    until `commit`, so proposals can be compared, ranked and thrown away."""

    __slots__ = ("format_id", "match_id", "create", "entrants")

    def __init__(self, format_id, match_id=None, create=None, entrants=()):
        self.format_id = format_id
        self.match_id = match_id          # an already-scheduled fixture
        self.create = create              # or kwargs for a new pairing
        self.entrants = tuple(entrants)   # who it takes out of the queue

    def commit(self, store) -> str:
        if self.match_id:
            return self.match_id
        return store.create_match(**self.create)


# ----------------------------------------------------------------- matching

def anchor_pair(entries, dist, tol, penalty, closeness=None, prefer=None, margin=0.0):
    """Pair the longest waiter with its best available opponent.

    Deliberately not a global optimum. Minimum-weight matching over the whole
    queue will happily starve an outlier all evening because the optimum keeps
    pairing everyone else. Anchoring on wait time and widening the tolerance is
    what guarantees everybody plays.

    The rematch penalty is priced in strength units and counts against the
    tolerance itself, not just the ranking. That interaction matters: with a
    hard distance limit alone, the two weakest teams in a lopsided field sit
    permanently inside each other's tolerance, never get passed over, so the
    tolerance never widens and they play each other all night.

    `closeness` breaks ties between equally good opponents without touching
    the tolerance — a Swiss uses it to prefer the nearest sets and points
    among people on the same wins.
    """
    for a in entries:
        limit = tol(a)
        ok = []
        for b in entries:
            if b is a:
                continue
            cost = dist(a, b) + penalty(a, b)
            if cost > limit:
                continue
            near = closeness(a, b) if closeness else ()
            ok.append(((cost, near, -b.passes, b.joined_seq), b))
        if not ok:
            continue
        best = min(ok, key=lambda x: x[0])
        # `prefer`: open play's "who has been waiting" (round 2). Among the
        # opponents within `margin` of the best match, one that waited comes
        # before one that only just finished; a just-finished team is still
        # picked when it is clearly the closer match. Measured on simulated
        # evenings: pairings stay as even as before, and somebody playing
        # again straight away while others wait drops from ~18 to ~3.
        if prefer:
            waited = [x for x in ok if prefer(x[1]) and x[0][0] <= best[0][0] + margin]
            if waited:
                return a, min(waited, key=lambda x: x[0])[1]
        return a, best[1]
    return None


def seed_positions(size: int) -> list[int]:
    """Standard bracket order: 1 plays the lowest seed, 2 sits in the far half."""
    order = [0]
    while len(order) < size:
        m = len(order) * 2
        nxt = []
        for x in order:
            nxt.append(x)
            nxt.append(m - 1 - x)
        order = nxt
    return order


def round_name(remaining: int) -> str:
    return {2: "Final", 4: "Semi-final", 8: "Quarter-final"}.get(
        remaining, f"Round of {remaining}")


def circle_fixtures(ids: list[str]) -> list[tuple[int, str, str]]:
    """Round-robin schedule. Returns (round, a, b)."""
    ps = list(ids)
    if len(ps) < 2:
        return []
    bye = None
    if len(ps) % 2:
        bye = "__bye__"
        ps.append(bye)
    n = len(ps)
    out = []
    for r in range(n - 1):
        for i in range(n // 2):
            a, b = ps[i], ps[n - 1 - i]
            if bye not in (a, b):
                out.append((r, a, b) if r % 2 == 0 else (r, b, a))
        ps = [ps[0]] + [ps[-1]] + ps[1:-1]
    return out


# -------------------------------------------------------------- base format

class Format:
    kind = "base"
    label = "Format"
    default_priority = 0        # lower goes first when tables are scarce

    def __init__(self, fid, name, config):
        self.id = fid
        self.name = name or self.label
        self.config = dict(config or {})
        self.status = self.config.get("status", "setup")
        self.phase = self.config.get("phase", "")
        self.entrant_ids = list(self.config.get("entrant_ids", []))

    def priority(self) -> int:
        return int(self.config.get("priority", self.default_priority))

    def cup_id(self):
        return self.config.get("cup_id") or None

    # -- config helpers
    def scoring(self) -> Scoring:
        return Scoring.from_dict(self.config.get("scoring"))

    def uses_queue(self) -> bool:
        return False

    def takes_new_entrants(self) -> bool:
        """Whether somebody admitted now can still join this draw. A group
        stage or a bracket that has been drawn cannot: its fixtures already
        exist. Pairing-on-demand formats can, right up to the last match."""
        return self.status == "setup"

    def queue_candidates(self, store):
        """Who belongs in this format's queue when they are not on a table:
        the whole draw, unless the format has a reason to say otherwise."""
        return list(self.entrant_ids)

    # -- lifecycle
    def start(self, store):
        self.status = "running"

    def tick(self, store):
        """Phase transitions and round generation. Runtime only."""
        return

    def settings_changed(self, store, before=None):
        """The admin just saved this format's settings. Anything already
        drawn that the new settings rule out is taken back here; reading the
        config afresh is enough for everything that has not been drawn yet.
        `before` is the config as it was ahead of the save."""
        return

    def propose(self, store, busy, force=False):
        """Return a Proposal for the match this format wants to seat, or None.

        Must not change anything: the dispatcher asks several formats and
        uses at most one answer. `force` means a table is free and nothing
        else could fill it, so offer the best available pairing regardless
        of the strength tolerance."""
        return None

    def remaining_work(self, store):
        """Matches this format still has to play, or None if it is open-ended.

        Drives the share of tables it gets when cups compete: the cup with
        the most left to do is furthest from finishing, so it needs them
        most. An open-ended format returns None and only fills gaps."""
        return None

    def can_redispatch_pending(self) -> bool:
        """Whether a match of this format, left pending, will find its way
        onto a table again. False for anything that pairs on demand: those
        matches are created at the moment they are seated, so one that gets
        unseated is an orphan nothing will ever pick up."""
        return True

    def _scheduled_remaining(self, store):
        return sum(1 for m in store.matches.values()
                   if m.format_id == self.id and m.status in ("pending", "live"))

    def on_result(self, store, match):
        return

    # -- the cut into a knockout, and keeping it honest afterwards
    def _qualifiers(self, store):
        """Who the bracket would be drawn from if it were drawn right now,
        in seed order. None for a format that has no cut."""
        return None

    def _build_ko(self, store, seeded):
        """Draw the bracket and remember what it was drawn from, so a later
        correction can be noticed rather than silently disagreed with."""
        ko_sc = Scoring.from_dict(self.config.get("ko_scoring")
                                  or self.config.get("scoring"))
        build_bracket(store, self.id, seeded, ko_sc,
                      third_place=bool(self.config.get("third_place")))
        self.phase = "ko"
        self.config["ko_seeds"] = list(seeded)
        store.append("format_update", {"id": self.id, "phase": "ko",
                                       "config": {"ko_seeds": list(seeded)}})

    def _ko_matches(self, store):
        return [m for m in store.matches.values()
                if m.format_id == self.id and m.meta.get("phase") == "ko"
                and m.status != "void"]

    def bracket_stale(self, store) -> bool:
        """True when the standings no longer agree with who is in the draw.

        A group score entered backwards and put right an hour later changes
        who should have qualified, and nothing downstream noticed: group and
        Swiss matches carry no bracket wiring, so there is nothing for an
        undo to unwind. The table and the bracket just quietly disagreed."""
        if self.phase != "ko":
            return False
        want = self._qualifiers(store)
        if want is None:
            return False
        have = self.config.get("ko_seeds")
        if have is None:
            return False            # drawn before this was recorded
        return list(want) != list(have)

    def _maybe_redraw(self, store):
        """Redraw the bracket after a correction — but only while nobody has
        played in it. Once a knockout match is under way, a wrong seed is a
        far smaller problem than wiping a round people already played, so it
        is reported to the organiser instead and left for them to decide."""
        if not self.bracket_stale(store):
            return
        if any(m.status in ("done", "live") for m in self._ko_matches(store)):
            return
        want = self._qualifiers(store)
        if len(want) < 2:
            return
        for m in self._ko_matches(store):
            store.append("match_void", {"match_id": m.id})
        self._build_ko(store, want)

    def is_complete(self, store) -> bool:
        ms = [m for m in store.matches.values()
              if m.format_id == self.id and m.status != "void"]
        return bool(ms) and all(m.status == "done" for m in ms)

    def warnings(self, store):
        """Things about this draw an organiser would want to know before
        they bite, in plain words. Information only — nothing here changes
        what the draw does, because the shape of somebody's tournament is
        not a decision this should be making on its own at ten past seven."""
        return []

    # -- reporting
    def standings(self, store):
        return []

    def view(self, store):
        return {}

    def to_dict(self, store):
        return {
            "id": self.id, "kind": self.kind, "name": self.name,
            "status": self.status, "phase": self.phase, "priority": self.priority(),
            "cup_id": self.cup_id(),
            "config": self.config, "entrant_ids": self.entrant_ids,
            "uses_queue": self.uses_queue(),
            "standings": self.standings(store),
            "view": self.view(store),
            "complete": self.is_complete(store),
            "bracket_stale": self.bracket_stale(store),
            "warnings": self.warnings(store),
        }

    def order_key(self, m):
        """The order this format wants its fixtures seated in. The board
        shows people their place in exactly this order, so it has to be the
        same function the dispatcher uses, not a second guess at it.

        A match put back goes behind everything else, which is the whole
        point of putting it back."""
        return (m.meta.get("deferred", 0), m.meta.get("round", 0), m.seq)

    def pending_fixtures(self, store):
        return sorted((m for m in store.matches.values()
                       if m.format_id == self.id and m.status == "pending"
                       and m.is_filled()), key=self.order_key)

    # -- shared: pull ready pre-generated matches
    def _pending(self, store, busy, order_key=None):
        cands = [
            m for m in store.matches.values()
            if m.format_id == self.id and m.status == "pending" and m.is_filled()
            and store.entrant_available(m.entrant_a, busy)
            and store.entrant_available(m.entrant_b, busy)
        ]
        if not cands:
            return None
        cands.sort(key=order_key or self.order_key)
        m = cands[0]
        return Proposal(self.id, match_id=m.id,
                        entrants=[e for e in (m.entrant_a, m.entrant_b) if e])


# ------------------------------------------------------------------ helpers

def _round_cap(config):
    """How many rounds a group plays. 0 is the whole round robin."""
    return max(0, int(config.get("max_rounds") or 0))


def _record(store, fid, group=None):
    """Per-entrant results table for round robin / Swiss."""
    rec = defaultdict(lambda: dict(
        played=0, won=0, lost=0, gw=0, gl=0, pw=0, pl=0, opp=[]))
    for m in store.matches.values():
        if m.format_id != fid or m.status != "done":
            continue
        if group is not None and m.meta.get("group") != group:
            continue
        if m.meta.get("bye"):
            r = rec[m.meta["bye"]]          # a bye is worth a full point
            r["played"] += 1
            r["won"] += 1
            continue
        if not (m.entrant_a and m.entrant_b):
            continue
        gw = sum(1 for g in m.games if g[0] > g[1])
        gl = sum(1 for g in m.games if g[1] > g[0])
        pa = sum(g[0] for g in m.games)
        pb = sum(g[1] for g in m.games)
        for eid, w, l, pf, pa_, opp in (
            (m.entrant_a, gw, gl, pa, pb, m.entrant_b),
            (m.entrant_b, gl, gw, pb, pa, m.entrant_a),
        ):
            r = rec[eid]
            r["played"] += 1
            r["gw"] += w
            r["gl"] += l
            r["pw"] += pf
            r["pl"] += pa_
            r["opp"].append(opp)
            if (m.winner == "a") == (eid == m.entrant_a):
                r["won"] += 1
            else:
                r["lost"] += 1
    return rec


def _table(store, rec, eids, extra=None, points=True):
    """`points`: whether point difference breaks ties. Not in a cup that
    asks for sets only, even where somebody entered points: only some did,
    and a tiebreak only some teams can have is no tiebreak."""
    rows = []
    for eid in eids:
        r = rec.get(eid, dict(played=0, won=0, lost=0, gw=0, gl=0, pw=0, pl=0))
        row = {
            "entrant_id": eid, "name": store.entrant_name(eid),
            "played": r["played"], "won": r["won"], "lost": r["lost"],
            "games": f"{r['gw']}:{r['gl']}", "game_diff": r["gw"] - r["gl"],
            "points": f"{r['pw']}:{r['pl']}" if points else "",
            "point_diff": r["pw"] - r["pl"] if points else 0,
        }
        row["withdrawn"] = store.withdrawn(eid)
        if extra:
            row.update(extra(eid, r))
        rows.append(row)
    rows.sort(key=lambda x: (-x["won"], -x["game_diff"], -x["point_diff"], x["name"]))
    for i, r in enumerate(rows, 1):
        r["rank"] = i
    return rows


def _cross_seed(tiers, group_of):
    """Seed order for a bracket drawn from group places, keeping people from
    the same group apart for as long as the bracket allows.

    `tiers` is every group winner, then every runner-up, and so on, each in
    group order. Winners take the top seeds as they come. Each later tier is
    then ordered so that two people from one group meet as late as possible:
    never in the first round when the draw can avoid it, and in the far half
    from their own winner when it can do that too.

    Reversing the runners-up, which this used to do, only happens to work
    for an odd number of groups. With two it gave A1-A2 and B1-B2 semis."""
    seeded = list(tiers[0]) if tiers else []
    for tier in tiers[1:]:
        seeded.extend(tier)
        lo = len(seeded) - len(tier)
        n = len(seeded)
        best = _clash_cost(seeded, group_of)
        improved = True
        while improved and best:
            improved = False
            for i in range(lo, n):
                for j in range(i + 1, n):
                    seeded[i], seeded[j] = seeded[j], seeded[i]
                    cost = _clash_cost(seeded, group_of)
                    if cost < best:
                        best, improved = cost, True
                    else:
                        seeded[i], seeded[j] = seeded[j], seeded[i]
    return seeded


def _clash_cost(seeded, group_of):
    """How early people from the same group could meet in a bracket drawn in
    this seed order. A first-round meeting outweighs any number of later
    ones, a second-round one any number after that, and so on."""
    n = len(seeded)
    if n < 2:
        return 0
    size = 2 ** math.ceil(math.log2(n))
    rounds = int(math.log2(size))
    where = {seed: pos for pos, seed in enumerate(seed_positions(size))}
    cost = 0
    for i in range(n):
        for j in range(i + 1, n):
            if group_of.get(seeded[i]) != group_of.get(seeded[j]):
                continue
            meet = (where[i] ^ where[j]).bit_length() - 1   # 0 = first round
            cost += (n * n) ** (rounds - 1 - meet)
    return cost


def _rank_head_to_head(store, fid, group, rows, points=True):
    """Order a group table the way a round robin is decided: on wins, and
    among people level on wins, by the matches between just those people —
    wins, then game difference, then point difference among them. A tie the
    head-to-head separates only in part is worked out again among the ones
    still level. Only when the matches between them cannot split them at all
    do the whole-group game and point differences come in, then the name."""
    ms = [m for m in store.matches.values()
          if m.format_id == fid and m.status == "done"
          and m.meta.get("group") == group and m.entrant_a and m.entrant_b]

    def mini(ids):
        rec = {e: [0, 0, 0] for e in ids}
        for m in ms:
            if m.entrant_a not in rec or m.entrant_b not in rec:
                continue
            gw = sum(1 for g in m.games if g[0] > g[1])
            gl = sum(1 for g in m.games if g[1] > g[0])
            pd = sum(g[0] - g[1] for g in m.games) if points else 0
            win = m.entrant_a if m.winner == "a" else m.entrant_b
            rec[win][0] += 1
            rec[m.entrant_a][1] += gw - gl
            rec[m.entrant_b][1] += gl - gw
            rec[m.entrant_a][2] += pd
            rec[m.entrant_b][2] -= pd
        return {e: tuple(-v for v in r) for e, r in rec.items()}

    by_id = {r["entrant_id"]: r for r in rows}

    def settle(ids):
        if len(ids) < 2:
            return list(ids)
        key = mini(ids)
        levels = sorted(set(key[e] for e in ids))
        if len(levels) == 1:            # the matches between them do not help
            return sorted(ids, key=lambda e: (-by_id[e]["game_diff"],
                                              -by_id[e]["point_diff"],
                                              by_id[e]["name"]))
        out = []
        for k in levels:
            out.extend(settle([e for e in ids if key[e] == k]))
        return out

    ordered = []
    for w in sorted({r["won"] for r in rows}, reverse=True):
        ordered.extend(settle([r["entrant_id"] for r in rows if r["won"] == w]))
    out = [by_id[e] for e in ordered]
    for i, r in enumerate(out, 1):
        r["rank"] = i
    return out


def build_bracket(store, fid, seeded, scoring, third_place=False, prefix="ko"):
    """Create a single-elimination bracket. Byes never become matches."""
    n = len(seeded)
    if n < 2:
        return
    size = 2 ** math.ceil(math.log2(n))
    order = seed_positions(size)
    slots = [seeded[i] if i < n else None for i in range(size)]
    placed = [slots[p] for p in order]

    rounds = int(math.log2(size))
    # A semi-final that is a bye is not a match, so it has no loser to send
    # to the third-place play-off — which then sits half-filled for ever,
    # keeps the draw from ever reading as complete, and shows a permanent
    # "to be decided" on the wall. Only offer it when both semis are real.
    third_place = bool(third_place) and rounds >= 2 and (rounds > 2 or n == size)
    # wire from the final backwards so ids are deterministic
    ids = {(r, i): f"{fid}_{prefix}r{r}m{i}"
           for r in range(rounds) for i in range(size // 2 ** (r + 1))}

    carry = {}          # (round, index, slot) -> entrant advanced by a bye
    for r in range(rounds):
        count = size // 2 ** (r + 1)
        for i in range(count):
            feeds = None
            if r + 1 < rounds:
                feeds = [ids[(r + 1, i // 2)], "a" if i % 2 == 0 else "b"]
            meta = {"round": r, "slot": i, "phase": "ko",
                    "round_name": round_name(count * 2)}
            if feeds:
                meta["feeds"] = feeds
            if r == 0:
                a, b = placed[2 * i], placed[2 * i + 1]
                if a and not b or b and not a:
                    # bye: push straight through, create nothing
                    if feeds:
                        carry[(feeds[0], feeds[1])] = a or b
                    continue
                if not a and not b:
                    continue
            else:
                a = carry.pop((ids[(r, i)], "a"), None)
                b = carry.pop((ids[(r, i)], "b"), None)
            if third_place and r == rounds - 2 and count == 2:
                meta["loser_feeds"] = [f"{fid}_{prefix}_third",
                                       "a" if i == 0 else "b"]
            store.create_match(
                id=ids[(r, i)], format_id=fid, entrant_a=a, entrant_b=b,
                label=meta["round_name"], meta=meta, scoring=scoring.to_dict(),
            )
    if third_place and rounds >= 2:
        store.create_match(
            id=f"{fid}_{prefix}_third", format_id=fid,
            label="Third place",
            meta={"round": rounds, "slot": 0, "phase": "ko",
                  "round_name": "Third place"},
            scoring=scoring.to_dict(),
        )


def bracket_view(store, fid):
    # a voided bracket is a bracket that was thrown away — a reset or a redo —
    # and drawing it is how an old run kept haunting the next one
    ms = [m for m in store.matches.values()
          if m.format_id == fid and m.meta.get("phase") == "ko"
          and m.status != "void"]
    if not ms:
        return None
    by_round = defaultdict(list)
    for m in ms:
        by_round[m.meta.get("round", 0)].append(m)
    out = []
    for r in sorted(by_round):
        items = sorted(by_round[r], key=lambda m: m.meta.get("slot", 0))
        out.append({
            "round": r,
            "name": items[0].meta.get("round_name", f"Round {r+1}"),
            "matches": [{
                # where it sits in the draw: slot i feeds slot i // 2 of the
                # next round. Byes are not matches, so list order cannot say it
                "id": m.id, "slot": m.meta.get("slot", 0), "status": m.status,
                "a": store.entrant_name(m.entrant_a) if m.entrant_a else None,
                "b": store.entrant_name(m.entrant_b) if m.entrant_b else None,
                "winner": m.winner, "games": m.games, "table": m.table,
            } for m in items],
        })
    return out


def ko_on_result(store, m):
    feeds = m.meta.get("feeds")
    if feeds:
        winner = m.entrant_a if m.winner == "a" else m.entrant_b
        store.fill_slot(feeds[0], feeds[1], winner)
    lf = m.meta.get("loser_feeds")
    if lf:
        loser = m.entrant_b if m.winner == "a" else m.entrant_a
        store.fill_slot(lf[0], lf[1], loser)


# ---------------------------------------------------------------- open play

class OpenPlay(Format):
    kind = "open_play"
    label = "Open play"
    # open play is the filler that keeps spare tables warm; a scheduled draw
    # always gets first call on a free table and on the players it needs
    default_priority = 10

    def uses_queue(self):
        # after the cut to a knockout the line is only for free play, and
        # only where the organiser chose it for those who did not qualify
        return self.phase != "ko" or self.ko_rest() == "free"

    def takes_new_entrants(self):
        return self.status != "done" and self.phase not in ("closing", "ko")

    def start(self, store):
        self.status = "running"

    def mode(self):
        return self.config.get("mode", "pairs")   # pairs | singles | scramble

    # -- the cut to a knockout (round 2). The admin cuts; nobody new is
    # paired ("closing"); what is on a table finishes and counts; then the
    # top of the table by wins goes into a seeded bracket. Those who did
    # not make it either play on for fun on tables the bracket does not
    # need ("free", counting for nothing) or are done ("done").
    def ko_rest(self):
        return self.config.get("ko_rest", "done")

    def cut_to_ko(self, store, size=8, rest="done"):
        if self.status != "running" or self.phase in ("closing", "ko") or self.mode() == "scramble":
            return False
        store.append("format_update", {"id": self.id, "phase": "closing",
                                       "config": {"ko_size": int(size), "ko_rest": rest}})
        # a challenge still waiting is for open play, which is over
        for c in store.active_challenges(self.id):
            store.append("challenge_answer", {"id": c["id"], "state": "withdrawn"})
        self.tick(store)
        return True

    def tick(self, store):
        if self.status != "running":
            return
        if self.phase == "ko":
            self._maybe_redraw(store)
            return
        if self.phase != "closing":
            return
        # the last open-play match is in: draw
        if any(m.format_id == self.id and m.status in ("live", "pending")
               and m.meta.get("phase", "open") == "open" for m in store.matches.values()):
            return
        seeded = self._qualifiers(store) or []
        if len(seeded) < 2:
            return
        for m in store.matches.values():
            if m.format_id == self.id and m.status == "pending":
                store.append("match_void", {"match_id": m.id})
        keep = self.ko_rest() == "free"
        for q in [q.entrant_id for q in store.queue if q.format_id == self.id]:
            if not keep or q in seeded:
                store.append("queue_leave", {"entrant_id": q, "opt_out": False})
        self._build_ko(store, seeded)

    def _qualifiers(self, store):
        blocks = self.standings(store)
        rows = blocks[0]["rows"] if blocks else []
        n = max(2, int(self.config.get("ko_size", 8)))
        return [r["entrant_id"] for r in rows if not store.withdrawn(r["entrant_id"])][:n]

    def on_result(self, store, m):
        if m.meta.get("phase") == "ko":
            ko_on_result(store, m)

    def view(self, store):
        b = bracket_view(store, self.id) if self.phase == "ko" else None
        return {"bracket": b} if b else {}

    def can_redispatch_pending(self):
        return self.phase == "ko"      # bracket fixtures are real; open play pairs on the spot

    def by_results(self):
        """Pair people who are doing about as well as each other tonight —
        Swiss-like, read off the evening's own results rather than a
        strength somebody typed in. On unless the organiser turned it off."""
        return self.config.get("by_results", True) is not False

    # How far apart two forms may be before it costs as much as the
    # tolerance starts at: 5 makes a 1-0 and a 0-1 (forms .67 and .33) just
    # too far for a first pick, and 3-0 against 0-3 something only a long
    # wait allows. Priced in the same units as the rematch penalty.
    RESULTS_SCALE = 5.0

    def record(self, store):
        """Every entrant's results in this draw, scramble included — a
        scramble match has no entrant per side, only the four it drew, so
        each of them is found on their side by their player."""
        rec = defaultdict(lambda: dict(played=0, won=0, lost=0, gw=0, gl=0, pw=0, pl=0))
        for m in store.matches.values():
            if m.format_id != self.id or m.status != "done" or m.meta.get("bye"):
                continue
            if m.meta.get("phase", "open") != "open":
                continue                 # the knockout and free play count for nothing here
            gw = sum(1 for g in m.games if g[0] > g[1])
            gl = sum(1 for g in m.games if g[1] > g[0])
            pa = sum(g[0] for g in m.games)
            pb = sum(g[1] for g in m.games)
            if m.meta.get("queued"):
                sides = {eid: ("a" if set(store.entrants[eid].player_ids) & set(m.side_a) else "b")
                         for eid in m.meta["queued"] if eid in store.entrants}
            else:
                sides = {e: s for e, s in ((m.entrant_a, "a"), (m.entrant_b, "b")) if e}
            for eid, side in sides.items():
                r = rec[eid]
                mine = side == "a"
                r["played"] += 1
                r["won" if m.winner == side else "lost"] += 1
                r["gw"] += gw if mine else gl
                r["gl"] += gl if mine else gw
                r["pw"] += pa if mine else pb
                r["pl"] += pb if mine else pa
        return rec

    @staticmethod
    def form(r):
        """How well somebody is doing tonight, 0 to 1. Matches won, pulled
        toward the middle while there are few of them — 1-0 is not
        unbeatable and nobody starts at the bottom — with a little of games
        won, so a 1-2 loss reads closer than 0-2."""
        if not r:
            return 0.5
        matches = (r["won"] + 1) / (r["played"] + 2)
        games = (r["gw"] + 1) / (r["gw"] + r["gl"] + 2)
        return 0.8 * matches + 0.2 * games

    def _entries(self, store, busy):
        out = [q for q in store.queue
               if q.format_id == self.id and store.entrant_available(q.entrant_id, busy)]
        out.sort(key=lambda q: (-q.passes, q.joined_seq))
        return out

    def min_entries(self):
        return 4 if self.mode() == "scramble" else 2

    def propose(self, store, busy, force=False):
        if self.phase == "closing":
            return None                  # cut: nobody new until the draw
        if self.phase == "ko":
            p = self._pending(store, busy)
            if p or self.ko_rest() != "free":
                return p
            return self._pair(store, busy, force, skip=set(self.config.get("ko_seeds") or []))
        return self._pair(store, busy, force)

    def _pair(self, store, busy, force=False, skip=frozenset()):
        free_play = bool(skip)
        entries = [q for q in self._entries(store, busy) if q.entrant_id not in skip]
        if len(entries) < self.min_entries():
            return None
        if self.mode() == "scramble":
            return self._scramble(store, entries, force)

        gap = float(self.config.get("base_gap", 1.5))
        # a "pass" is one match dispatched to some table while you waited, so
        # with three tables one full turn of the room is about three passes
        widen = max(1, int(self.config.get("widen_every", 3)))
        step = float(self.config.get("widen_step", 1.0))
        w_rematch = (float(self.config.get("rematch_weight", 0.6))
                     if self.config.get("avoid_rematch", True) else 0.0)
        meets = store.meetings()
        rec = self.record(store) if self.by_results() and not USE_STRENGTH else None

        def dist(a, b):
            if USE_STRENGTH:
                return abs(store.entrant_strength(a.entrant_id)
                           - store.entrant_strength(b.entrant_id))
            if rec is not None:    # Swiss-like: how they are doing tonight
                return self.RESULTS_SCALE * abs(self.form(rec.get(a.entrant_id))
                                                - self.form(rec.get(b.entrant_id)))
            return 0.0             # wait time and rematches decide on their own

        cap = float(self.config.get("max_gap", 4.0))

        def tol(a):
            if force:
                return 99.0        # an idle table is worse than a mismatch
            return min(gap + (a.passes // widen) * step, cap)

        hold = self.rematch_hold(store)

        def penalty(a, b):
            # the two who just played each other wait for somebody else,
            # however long the line has waited, until the hold is over
            if frozenset((a.entrant_id, b.entrant_id)) in hold:
                return 1e9
            return w_rematch * meets.get(frozenset((a.entrant_id, b.entrant_id)), 0)

        # Fordern (round 2): an accepted challenge is one place in the line,
        # the place of whichever of the two is further back. Neither is
        # paired with anybody else meanwhile; everybody waiting moves up as
        # tables are seated, and so does that place. Seated when it is the
        # front of the line and both are free. No tolerance and no rematch
        # penalty: they asked for this opponent.
        # one side on a break: nobody is held for them meanwhile
        ch = {} if free_play else {c: (x, y) for c, (x, y) in self.challenge_pairs(store).items()
                                   if x not in store.opted_out and y not in store.opted_out}
        held = {e for pair in ch.values() for e in pair}
        pool = [q for q in entries if q.entrant_id not in held]
        # a team that has waited through at least one seating comes before a
        # team that only just finished (round 2)
        found = anchor_pair(pool, dist, tol, penalty, prefer=lambda q: q.passes > 0,
                            margin=float(self.config.get("waited_margin", 0.5))) if len(pool) >= 2 else None
        if ch:
            at = {q.entrant_id: i for i, q in enumerate(entries)}
            upto = at[found[0].entrant_id] if found else len(entries)
            best = None
            for cid, (x, y) in ch.items():
                if x in at and y in at:
                    i = max(at[x], at[y])
                    if i < upto and (best is None or i < best[0]):
                        best = (i, cid, x, y)
            if best:
                _, cid, x, y = best
                return Proposal(self.id, create=dict(
                    format_id=self.id, entrant_a=x, entrant_b=y,
                    label="Challenge", meta={"phase": "open", "challenge": cid},
                    scoring=self.scoring().to_dict(),
                ), entrants=[x, y])
        if not found:
            return None
        a, b = found
        return Proposal(self.id, create=dict(
            format_id=self.id, entrant_a=a.entrant_id, entrant_b=b.entrant_id,
            label="Free play" if free_play else "Open play",
            meta={"phase": "free" if free_play else "open"},
            scoring=self.scoring().to_dict(),
        ), entrants=[a.entrant_id, b.entrant_id])

    # How long two teams who just played each other wait for somebody else
    # before they are seated against each other again (round 2): long
    # enough for another table to finish and mix the field, short enough
    # that a table is not left empty all evening. Minutes, per draw.
    REMATCH_HOLD_MIN = 6

    def rematch_hold(self, store, now=None):
        """Pairs that may not be seated again yet: both played each other in
        their last match, and it finished less than the hold ago."""
        hold = 60 * float(self.config.get("rematch_hold_min", self.REMATCH_HOLD_MIN))
        if hold <= 0:
            return set()
        now = store.clock() if now is None else now
        last = {}
        for m in store.matches.values():
            if m.format_id != self.id or m.status != "done" or not m.done_ts:
                continue
            for e, o in ((m.entrant_a, m.entrant_b), (m.entrant_b, m.entrant_a)):
                if e and (e not in last or last[e][1] < m.done_ts):
                    last[e] = (o, m.done_ts)
        return {frozenset((e, o)) for e, (o, ts) in last.items()
                if o and last.get(o, (None,))[0] == e and now - ts < hold}

    def warnings(self, store):
        """Too few teams for the tables: when a table frees, the only free
        teams are often the two who just finished."""
        cup = store.cup_of_format(self)
        if self.mode() == "scramble" or not cup:
            return []
        teams = len(store.cup_pool(cup))
        tables = len([n for n in store.tables_for_cup(cup) if not store.tables[n].paused])
        if teams and tables and teams <= 2 * tables:
            return [f"{teams} teams on {tables} tables: when a table frees, the only free "
                    f"teams are often the two who just played each other. They wait up to "
                    f"{int(self.config.get('rematch_hold_min', self.REMATCH_HOLD_MIN))} minutes "
                    f"for somebody else before they are paired again — fewer tables, or more "
                    f"teams, keeps the field mixing."]
        return []

    def challenge_pairs(self, store):
        """Accepted challenges in this draw still to be seated: id -> (from, to)."""
        if self.mode() == "scramble" or not getattr(store, "challenges", None) or self.phase in ("closing", "ko"):
            return {}
        return {c["id"]: (c["from"], c["to"]) for c in store.active_challenges(self.id)
                if store.challenge_state(c) == "accepted"}

    # -- scramble doubles: four solo entrants, partners assigned on the spot
    def _scramble(self, store, entries, force=False):
        lam = float(self.config.get("imbalance_lambda", 0.5))
        w_partner = float(self.config.get("partner_repeat_weight", 1.5))
        pool = entries[:8]
        anchor = pool[0]
        partners = store.partnerships()
        meets = store.meetings()
        rec = self.record(store) if self.by_results() and not USE_STRENGTH else None
        tolerance = 99.0 if force else min(
            float(self.config.get("base_gap", 1.5)) +
            (anchor.passes // max(1, int(self.config.get("widen_every", 3)))) *
            float(self.config.get("widen_step", 1.0)),
            float(self.config.get("max_gap", 4.0)))

        def eff(x, y):
            """Doubles strength is not additive: a 5 with a 1 plays below two 3s,
            because the weak partner gets served at until they crack."""
            return (x + y) / 2 - lam * abs(x - y)

        best, best_key = None, None
        rest = pool[1:]
        for i in range(len(rest)):
            for j in range(i + 1, len(rest)):
                for k in range(j + 1, len(rest)):
                    four = [anchor, rest[i], rest[j], rest[k]]
                    for split in ((0, 1, 2, 3), (0, 2, 1, 3), (0, 3, 1, 2)):
                        pa = (four[split[0]], four[split[1]])
                        pb = (four[split[2]], four[split[3]])
                        imb = 0.0
                        if USE_STRENGTH:
                            sa = eff(*[store.entrant_strength(q.entrant_id) for q in pa])
                            sb = eff(*[store.entrant_strength(q.entrant_id) for q in pb])
                            imb = abs(sa - sb)
                        elif rec is not None:
                            # two teams doing as well as each other tonight:
                            # somebody on a run is partnered with somebody
                            # who is not, rather than the two of them together
                            fa = sum(self.form(rec.get(q.entrant_id)) for q in pa) / 2
                            fb = sum(self.form(rec.get(q.entrant_id)) for q in pb) / 2
                            imb = self.RESULTS_SCALE * abs(fa - fb)
                        rep = 0.0
                        for p in (pa, pb):
                            ids = frozenset(
                                store.entrants[q.entrant_id].player_ids[0] for q in p)
                            rep += partners.get(ids, 0) * w_partner
                        rep += meets.get(frozenset(
                            (pa[0].entrant_id, pb[0].entrant_id)), 0) * 0.2
                        if imb + rep > tolerance:      # repeats cost tolerance too
                            continue
                        key = (round(imb + rep, 3), -sum(q.passes for q in four),
                               sum(q.joined_seq for q in four))
                        if best_key is None or key < best_key:
                            best, best_key = (pa, pb), key
        if not best:
            return None
        pa, pb = best
        side_a = [store.entrants[q.entrant_id].player_ids[0] for q in pa]
        side_b = [store.entrants[q.entrant_id].player_ids[0] for q in pb]
        names_a = " / ".join(store.entrant_name(q.entrant_id) for q in pa)
        names_b = " / ".join(store.entrant_name(q.entrant_id) for q in pb)
        drawn = [q.entrant_id for q in pa + pb]
        return Proposal(self.id, create=dict(
            format_id=self.id, side_a=side_a, side_b=side_b,
            label="Scramble doubles",
            meta={"phase": "open", "scramble": True,
                  "queued": drawn,
                  "name_a": names_a, "name_b": names_b},
            scoring=self.scoring().to_dict(),
        ), entrants=drawn)

    def standings(self, store):
        rec = self.record(store)
        ids = sorted(rec.keys(), key=lambda e: store.entrant_name(e))
        if not ids:
            return []
        # a plain table — wins, then games, then points — for whoever wants
        # to be on top of it. The form pairing uses stays the pairing's own:
        # it is a tool for balanced matches, not a score to show anybody
        rows = _table(store, rec, ids, points=not self.scoring().sets_only())
        # by wins, then fewer losses (the same wins from fewer matches), then
        # sets, then points — the order the console shows and the cut to a
        # knockout takes
        rows.sort(key=lambda x: (-x["won"], x["lost"], -x["game_diff"], -x["point_diff"], x["name"]))
        for i, r in enumerate(rows, 1):
            r["rank"] = i
        return [{"group": "Open play", "rows": rows}]

    def is_complete(self, store):
        # open play never ends by itself; a knockout after the cut does
        if self.phase != "ko":
            return False
        ko = self._ko_matches(store)
        return bool(ko) and all(m.status == "done" for m in ko)


# --------------------------------------------------------------- round robin

class GroupStage(Format):
    kind = "groups"
    label = "Groups"

    def start(self, store):
        self.status = "running"
        self.phase = "groups"
        ids = [e for e in self.entrant_ids if not store.withdrawn(e)]
        if USE_STRENGTH:
            ids.sort(key=lambda e: -store.entrant_strength(e))
        else:
            _draw.shuffle(ids)                           # no seeds: a straight draw
        n = max(1, int(self.config.get("n_groups", 1)))
        groups = [[] for _ in range(n)]
        for i, eid in enumerate(ids):                    # snake seeding
            row = i // n
            col = i % n if row % 2 == 0 else n - 1 - (i % n)
            groups[col].append(eid)
        drawn = {chr(ord("A") + gi): members for gi, members in enumerate(groups)}
        # kept so rounds held back by a cap can still be drawn in the same order
        self.config["group_members"] = drawn
        store.append("format_update", {"id": self.id,
                                       "config": {"group_members": drawn}})
        for gname, members in drawn.items():
            self._draw_fixtures(store, gname, members)

    def _draw_fixtures(self, store, gname, members, first=0):
        """Create this group's rounds from `first` up to the cap, skipping
        any pairing that already has a match and anybody who has gone home."""
        cap = _round_cap(self.config)
        sc = self.scoring().to_dict()
        have = {frozenset((m.entrant_a, m.entrant_b)) for m in store.matches.values()
                if m.format_id == self.id and m.meta.get("phase") == "groups"
                and m.status != "void"}
        for rnd, a, b in circle_fixtures(members):
            if rnd < first or (cap and rnd >= cap) or frozenset((a, b)) in have \
                    or store.withdrawn(a) or store.withdrawn(b):
                continue
            store.create_match(
                format_id=self.id, entrant_a=a, entrant_b=b,
                label=f"Group {gname}",
                meta={"group": gname, "round": rnd, "phase": "groups"},
                scoring=sc,
            )

    def settings_changed(self, store, before=None):
        """Max rounds moved on a draw already made. Lowered, it cuts off the
        way a Swiss does: past the new count, anything with no result yet is
        voided, and a result already in stays. Raised or cleared, the rounds
        it was holding back are drawn now. Once the bracket is out the groups
        are over and neither applies."""
        if self.status != "running" or self.phase != "groups":
            return
        old, new = _round_cap(before or {}), _round_cap(self.config)
        if new:
            cut = [m for m in store.matches.values()
                   if m.format_id == self.id and m.meta.get("phase") == "groups"
                   and m.meta.get("round", 0) >= new
                   and m.status not in ("done", "void")]
            for m in cut:
                store.append("match_void", {"match_id": m.id})
        if old and (not new or new > old):
            for gname, members in self.config.get("group_members", {}).items():
                self._draw_fixtures(store, gname, members, first=old)

    def warnings(self, store):
        n = max(1, int(self.config.get("n_groups", 1)))
        field = len([e for e in self.entrant_ids if not store.withdrawn(e)])
        out = []
        if field and field < 2 * n:
            short = n - field // 2
            out.append(
                f"{field} in {n} groups leaves {short} group"
                f"{'' if short == 1 else 's'} with one entrant and nobody to "
                f"play — they get no matches at all and cannot qualify. "
                f"{max(1, field // 2)} groups or fewer fits this field.")
        return out + self._cap_warnings(n, field)

    def _cap_warnings(self, n, field):
        """A capped group with an odd number in it cannot come out even: one
        bye a round, and a different person has it each time. Read off the
        groups as drawn once there are any, because a withdrawal afterwards
        does not change who was given a bye."""
        cap = _round_cap(self.config)
        if not cap or self.phase == "ko":
            return []
        setup = self.status == "setup"
        sizes = {field // n, (field + n - 1) // n} if setup else \
            {len(g) for g in self.config.get("group_members", {}).values()}
        fix = "Clear Max rounds so the group plays out" + (
            ", or change the number of groups so each has an even number"
            if setup else "")
        return [
            f"Not advised: a group of {size} has someone sitting out every "
            f"round, so after {cap} round{'' if cap == 1 else 's'}, {cap} of "
            f"them have played one match fewer than the rest. The table ranks "
            f"on wins, so that can cost them a place. {fix}."
            for size in sorted(sizes) if size >= 3 and size % 2 and cap < size]

    def _group_names(self, store):
        return sorted({m.meta.get("group") for m in store.matches.values()
                       if m.format_id == self.id and m.meta.get("phase") == "groups"}
                      - {None})

    def _qualifiers(self, store):
        adv = max(1, int(self.config.get("advance_per_group", 2)))
        blocks = self.standings(store)
        qualified = []
        for gname in self._group_names(store):
            rows = next((g["rows"] for g in blocks
                         if g["group"] == f"Group {gname}"), [])
            # somebody who went home does not take a place in the bracket
            # with them, or the first thing the knockout does is walk them over
            live = [r["entrant_id"] for r in rows
                    if not store.withdrawn(r["entrant_id"])]
            qualified.append(live[:adv])
        group_of = {e: gi for gi, g in enumerate(qualified) for e in g}
        tiers = [[g[place] for g in qualified if len(g) > place]
                 for place in range(adv)]
        return _cross_seed(tiers, group_of)

    def tick(self, store):
        if not self.config.get("then_ko"):
            return
        if self.phase == "ko":
            self._maybe_redraw(store)
            return
        if self.phase != "groups":
            return
        gm = [m for m in store.matches.values()
              if m.format_id == self.id and m.meta.get("phase") == "groups"]
        # a voided group match is one that was thrown away, not one still to
        # be played; treating it as outstanding held the knockout for ever
        if not gm or any(m.status not in ("done", "void") for m in gm):
            return
        seeded = self._qualifiers(store)
        if len(seeded) < 2:
            return
        self._build_ko(store, seeded)

    def order_key(self, m):
        return (m.meta.get("deferred", 0),
                0 if m.meta.get("phase") == "groups" else 1,
                m.meta.get("round", 0), m.meta.get("group", ""), m.seq)

    def propose(self, store, busy, force=False):
        return self._pending(store, busy)

    def remaining_work(self, store):
        left = self._scheduled_remaining(store)
        if self.phase == "groups" and self.config.get("then_ko"):
            # the bracket does not exist yet, but it is still work this cup
            # has to get through, and the table share has to account for it
            adv = max(1, int(self.config.get("advance_per_group", 2)))
            n = adv * max(1, len(self._group_names(store)))
            left += max(0, n - 1) + (1 if self.config.get("third_place") else 0)
        return left

    def on_result(self, store, m):
        if m.meta.get("phase") == "ko":
            ko_on_result(store, m)

    def standings(self, store):
        out = []
        for gname in self._group_names(store):
            rec = _record(store, self.id, group=gname)
            ids = [e for e in self.entrant_ids
                   if any(m.meta.get("group") == gname
                          and e in (m.entrant_a, m.entrant_b)
                          for m in store.matches.values() if m.format_id == self.id)]
            pts = not self.scoring().sets_only()
            rows = _rank_head_to_head(store, self.id, gname,
                                      _table(store, rec, ids, points=pts), points=pts)
            out.append({"group": f"Group {gname}", "rows": rows})
        return out

    def view(self, store):
        return {"bracket": bracket_view(store, self.id)}


class SingleElim(Format):
    kind = "single_elim"
    label = "Knockout"

    def start(self, store):
        self.status = "running"
        self.phase = "ko"
        ids = [e for e in self.entrant_ids if not store.withdrawn(e)]
        if USE_STRENGTH:
            ids.sort(key=lambda e: -store.entrant_strength(e))
        else:
            _draw.shuffle(ids)                           # no seeds: a straight draw
        build_bracket(store, self.id, ids, self.scoring(),
                      third_place=bool(self.config.get("third_place")))

    def propose(self, store, busy, force=False):
        return self._pending(store, busy)

    def remaining_work(self, store):
        return self._scheduled_remaining(store)

    def on_result(self, store, m):
        ko_on_result(store, m)

    def view(self, store):
        return {"bracket": bracket_view(store, self.id)}


# --------------------------------------------------------------------- swiss

class Swiss(Format):
    kind = "swiss"
    label = "Swiss"

    def uses_queue(self):
        # once the bracket is up the queue is over: leaving it open meant
        # every knockout match that finished put both players back into a
        # queue nothing would ever dispatch them from again
        return bool(self.config.get("continuous")) and self.phase != "ko"

    def takes_new_entrants(self):
        # a newcomer starts on 0 and is paired like anyone else on 0, so this
        # is right up to the cut; after it the bracket is already drawn
        return self.status == "setup" or (self.status == "running" and self.phase != "ko")

    def queue_candidates(self, store):
        budget = self._round_budget()
        if not budget:
            return list(self.entrant_ids)
        played = self._played(store)
        return [e for e in self.entrant_ids if played.get(e, 0) < budget]

    def paced(self):
        """Continuous pairing in strict tiers: an entrant is only paired
        against someone who has played the same number of matches, and
        stops at the round budget.

        Strict tiers are not a round barrier. Two people who finish quickly
        can play again while a slow match is still going, so the games-played
        spread can open past one; stopping that would mean waiting on the
        slowest match every time, which is strict rounds.

        This is the answer to the round barrier. Strict rounds make a cup's
        demand bursty — it wants every table at once, then none while the
        last long match finishes — and whoever it shares tables with soaks
        up the idle capacity and runs away to their own knockout. Pairing on
        demand within a games-played tier keeps the structure without ever
        making a table wait.

        Off unless the format says otherwise. The console always writes
        this key, so the only configs missing it were written before paced
        mode existed — and an event already under way must not change shape
        because the server was updated between rounds."""
        return bool(self.config.get("continuous")) and \
            bool(self.config.get("paced")) and \
            int(self.config.get("rounds", 0) or 0) > 0

    def _played(self, store):
        """Swiss games played, which is what the round count is counting.

        Only the Swiss phase: once the bracket is up, knockout matches would
        otherwise push everybody past their round budget and make it look
        like nobody ever finished short. A friendly entered by hand against
        this draw does not eat somebody's round either."""
        n = {e: 0 for e in self.entrant_ids}
        for m in store.matches.values():
            if m.format_id != self.id or m.status != "done":
                continue
            if m.meta.get("phase") != "swiss":
                continue
            bye = m.meta.get("bye")
            if bye:
                if bye in n:
                    n[bye] += 1
                continue
            for e in (m.entrant_a, m.entrant_b):
                if e in n:
                    n[e] += 1
        return n

    def start(self, store):
        self.status = "running"
        self.phase = "swiss"
        if not self.config.get("continuous"):
            self._generate_round(store, 0)

    def _score(self, store):
        rec = _record(store, self.id)
        return {e: rec.get(e, {"won": 0})["won"] for e in self.entrant_ids}

    def _form(self, store):
        """Wins, then set difference, then point difference — the order a
        Swiss pairs in. Wins alone leave most of the field tied, and a tie
        settled by whoever was admitted first is not a pairing."""
        rec = _record(store, self.id)
        out = {}
        for e in self.entrant_ids:
            r = rec.get(e)
            pts = 0 if self.scoring().sets_only() else (r["pw"] - r["pl"] if r else 0)
            out[e] = (r["won"], r["gw"] - r["gl"], pts) if r else (0, 0, 0)
        return out

    def _rounds_done(self, store):
        rs = [m.meta.get("round", 0) for m in store.matches.values()
              if m.format_id == self.id and m.status != "void"]
        return max(rs) + 1 if rs else 0

    def _eligible(self, store, e):
        """Same bar as entrant_available, minus the busy check: a player sat
        out mid-tournament must not keep getting drawn into new rounds."""
        ent = store.entrants.get(e)
        if not ent or not ent.active or e in store.opted_out:
            return False
        return all(store.players[p].active for p in ent.player_ids if p in store.players)

    def _generate_round(self, store, rnd, only=None):
        form = self._form(store)
        meets = store.meetings()
        # Shuffled first, so whatever the sort leaves tied is drawn at random —
        # all of round one, where nobody has a result yet. Sorting round one
        # by strength just seeded the favourites into each other. Runs at
        # request time and the matches go into the log, so replay never
        # re-rolls it.
        pool = [e for e in self.entrant_ids if self._eligible(store, e)
                and (only is None or e in only)]
        _draw.shuffle(pool)
        def key(e):
            won, sets, points = form.get(e, (0, 0, 0))
            k = (-won, -sets, -points)
            if USE_STRENGTH and rnd > 0:
                k += (-store.entrant_strength(e),)
            return k
        pool.sort(key=key)
        byes = {m.meta.get("bye") for m in store.matches.values()
                if m.format_id == self.id and m.meta.get("bye")}
        if len(pool) % 2:
            # prefer someone who hasn't had a bye yet; if the field has
            # shrunk enough that everyone left already has, give it to the
            # weakest-ranked entrant anyway rather than silently dropping them
            pick = next((e for e in reversed(pool) if e not in byes), pool[-1])
            pool.remove(pick)
            store.create_match(
                format_id=self.id, entrant_a=pick, entrant_b=None,
                label=f"Round {rnd+1} bye", status="done",
                meta={"round": rnd, "phase": "swiss", "bye": pick},
                scoring=self.scoring().to_dict(),
            )
        used, pairs = set(), []
        for i, a in enumerate(pool):
            if a in used:
                continue
            used.add(a)
            partner = None
            for b in pool[i + 1:]:
                if b in used:
                    continue
                if meets.get(frozenset((a, b)), 0) == 0:
                    partner = b
                    break
            if partner is None:                     # rematch unavoidable
                for b in pool[i + 1:]:
                    if b not in used:
                        partner = b
                        break
            if partner:
                used.add(partner)
                pairs.append((a, partner))
        sc = self.scoring().to_dict()
        for a, b in pairs:
            store.create_match(
                format_id=self.id, entrant_a=a, entrant_b=b,
                label=f"Round {rnd+1}",
                meta={"round": rnd, "phase": "swiss"}, scoring=sc,
            )

    def tick(self, store):
        if self.status != "running":
            return
        if self.phase == "ko":
            self._maybe_redraw(store)
            return
        if self.config.get("continuous"):
            if self._budget_spent(store) and self.config.get("then_ko"):
                self._start_ko(store)
            return
        total = int(self.config.get("rounds", 5))
        cur = self._rounds_done(store)
        if cur == 0:
            return
        if cur >= total:
            if self.config.get("then_ko"):
                live = [m for m in store.matches.values()
                        if m.format_id == self.id and m.meta.get("round") == total - 1
                        and m.status not in ("done", "void")]
                if not live:
                    self._start_ko(store)
            return
        live = [m for m in store.matches.values()
                if m.format_id == self.id and m.meta.get("round") == cur - 1
                and m.status not in ("done", "void")]
        if not live:
            self._generate_round(store, cur)

    def _adopt_strict_rounds(self, store):
        """Paced or free-running turned into strict rounds part-way through.

        Strict rounds read the round off each match, but a draw that pairs on
        demand numbers its matches as they are made, so the games on the
        tables meant nothing to it, and everybody not yet seated had no queue
        to wait in any more: they sat out until the whole lot was over. So
        every Swiss match is renumbered by games played, the stale queue is
        cleared, and whoever has not had a game in the current round is drawn
        into it now, alongside the matches already out."""
        mine = sorted((m for m in store.matches.values()
                       if m.format_id == self.id and m.status != "void"
                       and m.meta.get("phase") == "swiss"),
                      key=lambda m: m.id)
        seen = defaultdict(int)
        for m in mine:
            who = [e for e in ((m.meta.get("bye"),) if m.meta.get("bye")
                               else (m.entrant_a, m.entrant_b)) if e]
            rnd = max((seen[e] for e in who), default=0)
            for e in who:
                seen[e] = rnd + 1
            if m.meta.get("round") != rnd:
                store.append("match_round", {"match_id": m.id, "round": rnd})
        for q in [q.entrant_id for q in store.queue if q.format_id == self.id]:
            store.append("queue_leave", {"entrant_id": q, "opt_out": False})
        cur = max(seen.values(), default=0)
        if cur == 0:
            self._generate_round(store, 0)
        elif cur < int(self.config.get("rounds", 5)):
            behind = {e for e in self.entrant_ids if seen.get(e, 0) < cur}
            self._generate_round(store, cur - 1, only=behind)

    def settings_changed(self, store, before=None):
        """A round count lowered mid-event has to cut off, not just stop
        pairing. Everything reads the count live, so nothing new is drawn
        past it, but whatever was already drawn beyond it used to be played
        out: a strict draw put the knockout up with the old last round still
        on the tables, and its results then moved the standings under a
        bracket already seeded from them. So anything past the new count
        that has no result yet is voided, a bye in a cut round included.
        A result already in stays — it was played."""
        if self.status != "running" or self.phase == "ko":
            return
        if before and before.get("continuous") \
                and not self.config.get("continuous"):
            self._adopt_strict_rounds(store)
        total = int(self.config.get("rounds", 0) or 0)
        if total <= 0:
            return
        mine = [m for m in store.matches.values()
                if m.format_id == self.id and m.meta.get("phase") == "swiss"
                and m.status != "void"]
        if not self.config.get("continuous"):
            cut = [m for m in mine if m.meta.get("round", 0) >= total
                   and (m.status != "done" or m.meta.get("bye"))]
        elif self.paced():
            played = self._played(store)
            cut = [m for m in mine if m.status in ("pending", "live")
                   and any(played.get(e, 0) >= total
                           for e in (m.entrant_a, m.entrant_b) if e)]
        else:
            return                  # free-running has no round count to cut at
        for m in cut:
            store.append("match_void", {"match_id": m.id})

    def _budget_spent(self, store):
        """Paced Swiss is over when everyone has had their rounds and no
        match is still out on a table — or when it cannot give anybody
        another one.

        That second clause is arithmetic, not indulgence. Every match is
        worth two games played, so a field can only all reach the round
        count when entrants times rounds is even. An odd pair of numbers
        leaves exactly one person a game short, and a withdrawal part-way
        through can flip the parity of a field that was going to come out
        fine. Without this the draw simply stopped: one person waiting for
        an opponent who cannot exist, every table idle, and no knockout —
        silently, at the one moment you wanted it. Ending when there is
        nothing left to give anybody is the honest reading of "everyone has
        had their rounds", and the console says who finished short."""
        budget = self._round_budget()
        if not budget:
            return False
        if any(m.format_id == self.id and m.status in ("pending", "live")
               for m in store.matches.values()):
            return False
        played = self._played(store)
        field = [e for e in self.entrant_ids if self._eligible(store, e)]
        if not field:
            return False
        under = [e for e in field if played.get(e, 0) < budget]
        # Fewer than two still owed a game means there is nobody to play
        # whoever is left. Counted off the field rather than off the queue:
        # the queue is rebuilt after this runs, so reading it here sees an
        # empty one between a result and the next seating and ends the draw
        # in its first five minutes.
        return len(under) < 2

    def short_of_budget(self, store):
        """Who ended up a game or more short, once it is over."""
        budget = self._round_budget()
        if not budget:
            return []
        played = self._played(store)
        return [e for e in self.entrant_ids
                if self._eligible(store, e) and played.get(e, 0) < budget]

    def _qualifiers(self, store):
        blocks = self.standings(store)
        rows = blocks[0]["rows"] if blocks else []
        adv = max(2, int(self.config.get("advance", 4)))
        # somebody who went home does not take a bracket place with them
        return [r["entrant_id"] for r in rows
                if not store.withdrawn(r["entrant_id"])][:adv]

    def _start_ko(self, store):
        """Cross into the knockout stage: top N by standings, seeded bracket.
        Shared by the normal end-of-rounds transition and the manual cut.
        Whatever path got us here, a swiss match still sitting in "pending"
        would otherwise keep getting dispatched to tables forever — nothing
        ever marks it done or void once the format has moved past it — so
        it's scrapped here rather than trusting every caller to have done
        that already."""
        if self.phase == "ko":
            return
        seeded = self._qualifiers(store) or []
        if len(seeded) < 2:
            # bail out before scrapping anything: voiding first and then
            # returning left the format mid-Swiss with its fixtures gone,
            # happily generating replacements for the rest of the evening
            return
        stray = [m for m in store.matches.values()
                 if m.format_id == self.id and m.status == "pending"]
        for m in stray:
            store.append("match_void", {"match_id": m.id})
        for q in [q.entrant_id for q in store.queue if q.format_id == self.id]:
            store.append("queue_leave", {"entrant_id": q, "opt_out": False})
        self._build_ko(store, seeded)

    def cut_to_ko(self, store):
        """Admin override: stop the Swiss short of its planned rounds (or end
        a continuous one) and build the bracket from standings as they stand
        right now. Anything not yet seated on a table is scrapped."""
        if self.phase == "ko" or self.status != "running":
            return
        self._start_ko(store)

    def can_redispatch_pending(self):
        # while it is pairing on demand, a pending match is one nothing will
        # pick up again; once the bracket is up, fixtures are real again
        return self.phase == "ko" or not self.config.get("continuous")

    def propose(self, store, busy, force=False):
        if self.phase == "ko" or not self.config.get("continuous"):
            return self._pending(store, busy)
        # A fixture left pending while this draw pairs on demand is an
        # orphan: nothing here ever looks at pending matches, so it would
        # sit there for the rest of the evening — and in a paced draw it
        # also holds back the cut to the knockout, because that waits for
        # nothing to be outstanding. Undoing a result and removing a table
        # from under a live match both produce one. Re-seat it before
        # inventing a new pairing: two people were told they were playing.
        orphan = self._pending(store, busy)
        if orphan:
            return orphan
        entries = [q for q in store.queue
                   if q.format_id == self.id
                   and store.entrant_available(q.entrant_id, busy)]
        played, budget = self._played(store), self._round_budget()
        if budget:
            entries = [q for q in entries
                       if played.get(q.entrant_id, 0) < budget]
        entries.sort(key=lambda q: (-q.passes, q.joined_seq))
        if len(entries) < 2:
            return None
        score = self._score(store)
        form = self._form(store)
        meets = store.meetings()
        gap = float(self.config.get("base_gap", 1.0))
        widen = max(1, int(self.config.get("widen_every", 3)))
        tiered = self.paced()
        # who is still owed a game, by games played: the tiers
        tiers = defaultdict(int)
        for e in self.entrant_ids:
            if self._eligible(store, e) and (not budget or played.get(e, 0) < budget):
                tiers[played.get(e, 0)] += 1

        def same_tier_ok(x, y):
            """Strict tiers: only people on the same number of games play,
            however long a table sits empty. The one way across is for
            somebody alone in their tier — an odd field, a late admission, a
            withdrawal — who would otherwise wait for an opponent who cannot
            exist. They play up into the nearest tier above, which is them
            catching up, not anybody getting ahead."""
            px, py = played.get(x, 0), played.get(y, 0)
            if px == py:
                return True
            lo = min(px, py)
            if tiers.get(lo, 0) != 1:
                return False
            above = min((t for t in tiers if t > lo), default=None)
            return max(px, py) == above

        def penalty(a, b):
            rep = 1.2 * meets.get(frozenset((a.entrant_id, b.entrant_id)), 0)
            if tiered and not same_tier_ok(a.entrant_id, b.entrant_id):
                return 1e6
            return rep

        def closeness(a, b):
            fa, fb = form.get(a.entrant_id, (0, 0, 0)), form.get(b.entrant_id, (0, 0, 0))
            return (abs(fa[1] - fb[1]), abs(fa[2] - fb[2]))

        found = anchor_pair(
            entries,
            dist=lambda a, b: abs(score.get(a.entrant_id, 0) - score.get(b.entrant_id, 0)),
            tol=lambda a: 99.0 if force else min(gap + a.passes // widen, 6.0),
            penalty=penalty,
            closeness=closeness,
        )
        if not found:
            return None
        a, b = found
        return Proposal(self.id, create=dict(
            format_id=self.id, entrant_a=a.entrant_id, entrant_b=b.entrant_id,
            label="Swiss", meta={"phase": "swiss", "round": self._rounds_done(store)},
            scoring=self.scoring().to_dict(),
        ), entrants=[a.entrant_id, b.entrant_id])

    def warnings(self, store):
        """The paced draw has one arithmetic trap and one way of getting
        stuck in it, and both are silent — which is the worst part, because
        they only show up at the moment you want the knockout."""
        if not self.paced():
            return []
        out = []
        field = [e for e in self.entrant_ids if self._eligible(store, e)]
        rounds = int(self.config.get("rounds", 0) or 0)
        n = len(field)
        # every match adds two to the total games played, so the field can
        # only all reach the round count if n * rounds is even
        if n and rounds and (n * rounds) % 2:
            out.append(
                f"{n} entrants over {rounds} rounds cannot come out even — "
                f"every match is worth two games played, so one of them will "
                f"finish a game short. Nothing stops: the knockout is drawn "
                f"when there is nobody left to pair, and you are told who it "
                f"was. An even number of rounds avoids it altogether; so does "
                f"strict rounds, which hands out a bye instead.")
        short = self.short_of_budget(store) if self.phase == "ko" else []
        if short:
            who = " and ".join(store.entrant_name(e) for e in short)
            out.append(
                f"{who} finished a game short — the field could not come out "
                f"even, so there was nobody left to play. Everything else ran "
                f"to its round count.")
        return out

    def _round_budget(self):
        if not self.config.get("continuous"):
            return 0
        return int(self.config.get("rounds", 0) or 0) if self.paced() else 0

    def remaining_work(self, store):
        if self.phase == "ko":
            return self._scheduled_remaining(store)
        field = [e for e in self.entrant_ids if store.entrants.get(e)]
        if self.config.get("continuous"):
            budget = self._round_budget()
            if not budget:
                return None                 # free-running: never finishes
            played = self._played(store)
            return sum(max(0, budget - played.get(e, 0)) for e in field) // 2
        total = int(self.config.get("rounds", 5)) * (len(field) // 2)
        return max(0, total - len(store.done_matches(self.id)))

    def standings(self, store):
        rec = _record(store, self.id)
        wins = {e: rec.get(e, {"won": 0})["won"] for e in self.entrant_ids}

        def extra(eid, r):
            buch = sum(wins.get(o, 0) for o in r.get("opp", []))
            return {"buchholz": buch}

        rows = _table(store, rec, self.entrant_ids, extra=extra,
                      points=not self.scoring().sets_only())
        rows.sort(key=lambda x: (-x["won"], -x.get("buchholz", 0),
                                 -x["game_diff"], -x["point_diff"]))
        for i, r in enumerate(rows, 1):
            r["rank"] = i
        return [{"group": self.name, "rows": rows}]

    def on_result(self, store, m):
        if m.meta.get("phase") == "ko":
            ko_on_result(store, m)

    def view(self, store):
        return {"bracket": bracket_view(store, self.id)}

    def is_complete(self, store):
        if self.phase == "ko":
            return super().is_complete(store)
        if self.config.get("continuous"):
            return self._budget_spent(store)
        return super().is_complete(store) and \
            self._rounds_done(store) >= int(self.config.get("rounds", 5))


KINDS = {f.kind: f for f in (OpenPlay, GroupStage, SingleElim, Swiss)}


def build_format(fid, kind, name, config):
    cls = KINDS.get(kind)
    if not cls:
        raise ValueError(f"unknown format kind {kind!r}")
    return cls(fid, name, config)
