"""Append-only event log with derived state.

Nothing is ever updated in place on disk. Every change is an event; the live
state is a replay of the log. That gives correction and undo for free, and
means a crashed laptop loses nothing but the last request.
"""

import json
import os
import sqlite3
import threading
import time
import unicodedata
from collections import defaultdict
from datetime import datetime

from .models import (
    Player, Entrant, Match, Table, QueueEntry, Scoring, Cup, Registration,
    Person, decide_winner,
)


PHASES = ("announced", "registration", "doors", "live", "done")

# Phases that show the console rather than the public site.
CONSOLE_PHASES = ("doors", "live")

BLANK_EVENT = {
    "id": "",
    "name": "Table tennis evening",
    "note": "",
    "blurb": "",            # what the landing page says about the event
    "venue": "",
    "starts_at": "",        # naive local "YYYY-MM-DDTHH:MM", "" = unscheduled
    "ends_at": "",          # optional "HH:MM", shown as a range on the landing
    "phase_pin": "",        # admin override; "" = derive from the clock
    # players enter their own results. Each cup says so for itself now
    # (Cup.player_scores); this is what a cup that never said falls back on
    "player_scores": False,
    # and how long a report nobody answers waits before it counts; 0 is
    # for ever. Also only a fallback for a cup that never said
    "score_auto_min": 0,
}

# Event fields that are really the club's habits rather than one evening's,
# so a new event keeps them — decided once, like the tables.
CARRIED = ("player_scores", "score_auto_min")


class Store:
    def __init__(self, db_path: str):
        self.db_path = db_path
        self.lock = threading.RLock()
        # Where "now" comes from. Real time, except in a sandbox, where an
        # evening has to be played out in a second and still look like it
        # took three hours — see tt/simulate.py.
        self.clock = time.time
        self.conn = sqlite3.connect(db_path, check_same_thread=False)
        self.conn.execute(
            "CREATE TABLE IF NOT EXISTS events ("
            " seq INTEGER PRIMARY KEY AUTOINCREMENT,"
            " ts REAL NOT NULL, type TEXT NOT NULL, payload TEXT NOT NULL)"
        )
        # Who wrote each event: admin, door, referee, public, or system for
        # what the dispatcher does on its own. Logs from before this column
        # existed read as "" — unknown, not guessed.
        cols = [r[1] for r in self.conn.execute("PRAGMA table_info(events)")]
        if "actor" not in cols:
            self.conn.execute("ALTER TABLE events ADD COLUMN actor TEXT NOT NULL DEFAULT ''")
        self.conn.commit()
        self.actor = "system"    # set by App.act for the length of one op
        self._replaying = False
        self.readonly = False    # an archived event: replayed, never written
        self._depth = 0          # nested appends commit with the outermost
        self.reset_state()
        self.replay()

    # ---------------------------------------------------------------- state

    def reset_state(self):
        self.players: dict[str, Player] = {}
        self.entrants: dict[str, Entrant] = {}
        self.matches: dict[str, Match] = {}
        self.tables: dict[int, Table] = {}
        self.cups: dict[str, Cup] = {}
        self.cup_order: list[str] = []
        self.formats = {}            # id -> Format instance
        self.format_order: list[str] = []
        self.queue: list[QueueEntry] = []
        self.registrations: dict[str, Registration] = {}
        self.registration_order: list[str] = []
        # the club directory — venue level, so event_new leaves it alone
        self.people: dict[str, Person] = {}
        self.people_order: list[str] = []
        self.opted_out: set[str] = set()
        # when each break began, and who lost their place to the waiting
        # list by staying away too long (round 2: App._break_limit)
        self.rest_since: dict[str, float] = {}
        self.break_out: set[str] = set()
        # entrants who go to the front of the line the next time they join
        # it: their match was taken away by the organisers (round 2)
        self.front: set[str] = set()
        # who was pulled out of which queue, so a scheduled match can hand
        # them back to open play when it finishes
        self.came_from: dict[str, str] = {}
        # scores players reported for their own match, by the seq that
        # opened them: open until the other side agrees, disputes, or time
        # runs out (tt/play.py)
        self.claims: dict[int, dict] = {}
        # challenges in open play, by the seq that opened them (plan 2)
        self.challenges: dict[int, dict] = {}
        self.doors_ts = None         # when the doors were last opened by hand
        self.event: dict = dict(BLANK_EVENT)
        self.seq = 0
        self.version = 0             # bumped on every applied event, for polling
        self._now = 0.0              # timestamp of the event being applied

    # ------------------------------------------------------------- log core

    def append(self, etype: str, payload: dict):
        """Record a decision and apply it. The only way state ever changes.

        The write is not committed until the apply has succeeded. This used
        to be the other way round, and the failure it allowed was quiet and
        fatal: a payload the handler could not read was already in the log
        by the time it raised, so the caller got an error and assumed
        nothing had happened, while the event sat there forever. Nothing
        went wrong until the next restart, when replay hit it and the store
        would not load at all — which is to say, on the night, in the hall,
        days after whatever wrote it.

        An event that cannot be applied did not happen, so it does not get
        to be in the log. Applying can also append — a result that finishes
        a Swiss builds the knockout — and those inner writes join the outer
        one: the whole cascade commits together or not at all, which is
        what you want from "this result ended the round" anyway."""
        if self.readonly:
            raise PermissionError("this is a past event and cannot be changed")
        with self.lock:
            ts = self.clock()
            cur = self.conn.execute(
                "INSERT INTO events (ts, type, payload, actor) VALUES (?,?,?,?)",
                (ts, etype, json.dumps(payload), self.actor),
            )
            seq = cur.lastrowid
            self._depth += 1
            try:
                self.apply(etype, payload, seq, ts)
            except Exception:
                self._depth -= 1
                if not self._depth:
                    # take the event back out, and rebuild from the log in
                    # case the handler got half way through before it threw
                    self.conn.rollback()
                    self.replay()
                raise
            self._depth -= 1
            if not self._depth:
                self.conn.commit()
            self.seq = seq
            self.version += 1
            return seq

    def touch(self):
        """Say that what a client sees has changed, without anything having
        happened to the event. The sandbox is the only thing that needs it:
        whether one exists is state the console shows and the log knows
        nothing about, so without this every screen keeps its cached copy and
        the Sim section never notices its own button worked."""
        with self.lock:
            self.version += 1

    def replay(self):
        with self.lock:
            self._replaying = True
            self.reset_state()
            for seq, etype, payload, ts in self.conn.execute(
                "SELECT seq, type, payload, ts FROM events ORDER BY seq"
            ):
                self.apply(etype, json.loads(payload), seq, ts)
                self.seq = seq
            self._replaying = False
            self.version += 1

    def rewind(self, to_seq: int):
        """Drop every event after to_seq. Admin undo."""
        with self.lock:
            self.conn.execute("DELETE FROM events WHERE seq > ?", (to_seq,))
            self.conn.commit()
            self.replay()

    def _spans(self):
        """(first_seq, last_seq) of every event in the log, oldest first.

        An event is the run of log entries from one `event_new` to the next;
        whatever precedes the first `event_new` is the event that was there
        before events had ids. Seqs are never reused (AUTOINCREMENT), so a
        span keyed by its first_seq names the same event for ever — unless a
        rewind cuts into it, which makes it the live one."""
        with self.lock:
            rows = self.conn.execute(
                "SELECT seq, type FROM events ORDER BY seq").fetchall()
        spans, first, prev = [], None, 0
        for seq, etype in rows:
            if etype == "event_new" and first is not None:
                spans.append((first, prev))
                first = None
            if first is None:
                first = seq
            prev = seq
        if first is not None:
            spans.append((first, prev))
        return spans

    def _scratch(self, upto):
        """A throwaway store holding the log replayed through seq `upto`."""
        with self.lock:
            rows = self.conn.execute(
                "SELECT seq, type, payload, ts FROM events WHERE seq <= ? "
                "ORDER BY seq", (upto,)).fetchall()
        st = Store(":memory:")
        st._replaying = True
        for seq, etype, payload, ts in rows:
            st.apply(etype, json.loads(payload), seq, ts)
            st.seq = seq
        st._replaying = False
        st.version = 1
        return st

    def archive_store(self, first_seq):
        """The state of the event that began at `first_seq`, as it stood when
        it ended, in a store that refuses every write. None if there is no
        such event, or if it is the one still running."""
        spans = self._spans()
        for i, (a, b) in enumerate(spans):
            if a == first_seq and i < len(spans) - 1:
                st = self._scratch(b)
                st.readonly = True
                return st
        return None

    def past_events(self):
        """Who actually played at each event in the log, newest first.

        The log is never truncated, so every earlier event is still in it.
        Nothing in live state remembers them, so this replays the log into a
        scratch store and reads the roster off it at the end of each event.
        Read-only: nothing here writes to the log or to the live state.

        "Played" means on a finished match that was not a walkover, so
        somebody who registered, turned up and was withdrawn before their
        first game is not on it."""
        spans = self._spans()
        out = []
        for i, (a, b) in enumerate(spans):
            st = self._scratch(b)
            ev = st.event
            if not st.roster_played() and not ev.get("id"):
                continue            # the empty stretch before the first event
            out.append({"id": ev.get("id", ""), "name": ev.get("name", ""),
                        "starts_at": ev.get("starts_at", ""),
                        "first_seq": a, "last_seq": b,
                        "played": st.roster_played(),
                        "current": i == len(spans) - 1})
        return out[::-1]

    def roster_played(self):
        """Players on at least one finished, non-walkover match, with how
        many they played and won. Sorted by name."""
        tally = {}
        for m in self.matches.values():
            if m.status != "done" or m.meta.get("walkover"):
                continue
            for side, ids in (("a", m.side_a), ("b", m.side_b)):
                for pid in ids:
                    t = tally.setdefault(pid, [0, 0])
                    t[0] += 1
                    t[1] += m.winner == side
        rows = []
        for pid, (n, w) in tally.items():
            pl = self.players.get(pid)
            if pl:
                rows.append({"name": pl.name, "strength": pl.strength,
                             "played": n, "won": w})
        return sorted(rows, key=lambda r: r["name"].lower())

    def history(self, limit=60):
        rows = self.conn.execute(
            "SELECT seq, ts, type, payload, actor FROM events ORDER BY seq DESC LIMIT ?",
            (limit,),
        ).fetchall()
        # a registration's secret link is in its own event and nowhere else:
        # the log is shown to the admin, and it is not theirs to see either
        out = []
        for s, t, ty, p, a in rows:
            p = json.loads(p)
            p.pop("token", None)
            out.append({"seq": s, "ts": t, "type": ty, "payload": p, "by": a})
        return out

    # ---------------------------------------------------------------- apply

    def apply(self, etype: str, p: dict, seq: int, ts: float = 0.0):
        fn = getattr(self, "_ev_" + etype, None)
        if fn is None:
            raise ValueError(f"unknown event type {etype!r}")
        self._now = ts or time.time()
        fn(p, seq)

    def _ev_event_meta(self, p, seq):
        self.event.update(p)
        if p.get("phase_pin") in CONSOLE_PHASES:
            # when the doors were opened by hand: an entry's hold time never
            # runs out before anybody could check in (hold_ts)
            self.doors_ts = self._now

    def _ev_person_add(self, p, seq):
        self.people[p["id"]] = Person(
            id=p["id"], name=p["name"],
            strength=float(p.get("strength", 5.0)),
            note=p.get("note", ""), last_seen=p.get("last_seen", ""),
            tg_id=p.get("tg_id"), tg_name=p.get("tg_name", ""),
        )
        if p["id"] not in self.people_order:
            self.people_order.append(p["id"])

    def _ev_person_update(self, p, seq):
        who = self.people.get(p["id"])
        if not who:
            return
        for k in ("name", "note", "last_seen"):
            if k in p:
                setattr(who, k, p[k])
        if "strength" in p:
            who.strength = float(p["strength"])

    def _ev_person_link(self, p, seq):
        """Attach a Telegram account to a person, or take it off them.

        An account is exactly one person: linking it here takes it off
        whoever had it before, so a phone handed to a new member last month
        stops getting the old one's table calls."""
        who = self.people.get(p["id"])
        if not who:
            return
        tg = p.get("tg_id")
        if tg:
            for other in self.people.values():
                if other.tg_id == tg and other.id != who.id:
                    other.tg_id, other.tg_name = None, ""
        who.tg_id = tg or None
        who.tg_name = p.get("tg_name", "") if tg else ""

    def _ev_person_remove(self, p, seq):
        self.people.pop(p["id"], None)
        self.people_order = [i for i in self.people_order if i != p["id"]]

    def _ev_player_add(self, p, seq):
        self.players[p["id"]] = Player(
            id=p["id"], name=p["name"],
            strength=float(p.get("strength", 5.0)),
            active=p.get("active", True),
            person_id=p.get("person_id"),
            full=p.get("full", ""),
        )

    def _ev_player_update(self, p, seq):
        pl = self.players.get(p["id"])
        if not pl:
            return
        if "name" in p:
            was = pl.name
            pl.name = p["name"]
            # An entrant's name is its players' names at the time it was
            # created, unless somebody typed a team name over it. Keep the
            # first kind in step — otherwise every picker, the queue, the
            # match label and the wall all keep showing the old name for
            # ever, which on a doubles night is how a substitute stays
            # invisible. A name somebody chose is left alone.
            for e in self.entrants.values():
                if pl.id not in e.player_ids:
                    continue
                nm = lambda q: (was if q == pl.id
                                else self.players[q].name if q in self.players else "")
                if e.name == " / ".join(nm(q) for q in e.player_ids):
                    e.name = " / ".join(self.players[q].name
                                        for q in e.player_ids if q in self.players)
        if "full" in p:
            pl.full = p["full"]
        if "strength" in p:
            pl.strength = float(p["strength"])
        if "person_id" in p:
            pl.person_id = p["person_id"]
        if "active" in p:
            pl.active = bool(p["active"])
            if not pl.active:
                # otherwise they sit in the queue as a permanently "blocked"
                # row that can never be dispatched and never goes away
                stuck = {e.id for e in self.entrants.values() if pl.id in e.player_ids}
                self.queue = [q for q in self.queue if q.entrant_id not in stuck]

    def _ev_entrant_add(self, p, seq):
        self.entrants[p["id"]] = Entrant(
            id=p["id"], name=p["name"], player_ids=list(p["player_ids"]),
            active=p.get("active", True), cup_id=p.get("cup_id") or "",
            added_ts=self._now,
        )

    def _ev_entrant_update(self, p, seq):
        e = self.entrants.get(p["id"])
        if not e:
            return
        if "name" in p:
            e.name = p["name"]
        if "player_ids" in p:
            e.player_ids = list(p["player_ids"])
        if "active" in p:
            e.active = bool(p["active"])
            if not e.active:
                self.queue = [q for q in self.queue if q.entrant_id != e.id]
            if p.get("why") == "break" and not e.active:
                self.break_out.add(e.id)
            else:
                self.break_out.discard(e.id)
        if "cup_id" in p and (p["cup_id"] or "") != e.cup_id:
            # moved to another cup's pool: whatever queue they were in
            # belonged to the old one
            e.cup_id = p["cup_id"] or ""
            self.queue = [q for q in self.queue if q.entrant_id != e.id]

    def _ev_table_set(self, p, seq):
        n = int(p["number"])
        t = self.tables.get(n) or Table(number=n)
        t.name = p.get("name", t.name)
        if "paused" in p:
            t.paused = bool(p["paused"])
        if "cup_id" in p:
            t.cup_id = p["cup_id"] or None
        if "loan" in p:
            t.loan = bool(p["loan"])
        if "closing" in p:
            t.closing = bool(p["closing"])
        elif p.get("paused") is False:
            t.closing = False        # Resume: the table stays after all
        self.tables[n] = t

    def _ev_table_remove(self, p, seq):
        n = int(p["number"])
        t = self.tables.pop(n, None)
        # a live match on a table that no longer exists is unreachable: it
        # shows on no table card and in no list, so nobody can ever score it
        if t and t.match_id and t.match_id in self.matches:
            m = self.matches[t.match_id]
            if m.status == "live":
                m.status = "pending"
            m.table = None
            m.started_ts = None

    CUP_FIELDS = ("name", "blurb", "entry", "registration", "format_id", "max_entrants")
    # what players may do for themselves: None means "as the default"
    CUP_RULES = ("self_checkin", "player_scores", "score_auto_min", "void_after_min",
                 "hold_min", "challenges", "challenge_auto")

    def _ev_cup_add(self, p, seq):
        c = Cup(id=p["id"], name=p.get("name") or "Cup")
        for k in self.CUP_FIELDS + self.CUP_RULES:
            if k in p and k != "name":
                setattr(c, k, p[k])
        self.cups[p["id"]] = c
        if p["id"] not in self.cup_order:
            self.cup_order.append(p["id"])

    def _ev_cup_update(self, p, seq):
        c = self.cups.get(p["id"])
        if not c:
            return
        for k in self.CUP_FIELDS:
            if k in p:
                setattr(c, k, p[k] or (0 if k == "max_entrants"
                                       else "" if k != "format_id" else None))
        for k in self.CUP_RULES:
            if k in p:
                setattr(c, k, p[k])

    def _ev_cup_remove(self, p, seq):
        self.cups.pop(p["id"], None)
        self.cup_order = [i for i in self.cup_order if i != p["id"]]
        # tables/formats that pointed at it fall back to shared/ungrouped —
        # cup_of_table / cup_of_format only trust ids still present in self.cups

    def _ev_format_add(self, p, seq):
        from .formats import build_format
        f = build_format(p["id"], p["kind"], p.get("name", ""), p.get("config", {}))
        self.formats[f.id] = f
        if f.id not in self.format_order:
            self.format_order.append(f.id)

    def _ev_format_update(self, p, seq):
        f = self.formats.get(p["id"])
        if not f:
            return
        if "config" in p:
            f.config.update(p["config"])
        if "name" in p:
            f.name = p["name"]
        if "status" in p:
            f.status = p["status"]
        if "entrant_ids" in p:
            f.entrant_ids = list(p["entrant_ids"])
        if "phase" in p:
            f.phase = p["phase"]

    def _ev_format_rescore(self, p, seq):
        """A changed Best-of reaching the matches already drawn.

        Matches copy their scoring when they are made, so editing the format
        used to change only what was drawn after it. Its own event rather
        than part of format_update, so an old log replays exactly as it was
        recorded. Only matches with no result yet are touched; a finished
        one keeps the rules it was played under."""
        sc = Scoring.from_dict(p["scoring"])
        f = self.formats.get(p["id"])
        ko_own = bool(f and f.config.get("ko_scoring"))   # KO has its own rules
        for m in self.matches.values():
            if (m.format_id == p["id"] and m.status in ("pending", "live")
                    and not m.games
                    and not (ko_own and m.meta.get("phase") == "ko")):
                m.scoring = Scoring.from_dict(sc.to_dict())

    def _ev_format_remove(self, p, seq):
        self._purge_format_matches(p["id"])
        self.formats.pop(p["id"], None)
        self.format_order = [i for i in self.format_order if i != p["id"]]

    def _ev_format_reset(self, p, seq):
        """Clear a format's matches/queue in place, keep its config so it
        can be started again without recreating entrants or settings."""
        fid = p["id"]
        self._purge_format_matches(fid)
        f = self.formats.get(fid)
        if f:
            f.status = "setup"
            f.phase = ""

    def _purge_format_matches(self, fid):
        """Void every match still hanging off a format — done or not — so
        removing/resetting a format leaves no residue in results, standings
        or rematch-avoidance history, and frees any table it was holding."""
        for m in self.matches.values():
            if m.format_id != fid or m.status == "void":
                continue
            if m.table in self.tables and self.tables[m.table].match_id == m.id:
                self.tables[m.table].match_id = None
            m.table = None
            m.status = "void"
            m.games = []
            m.winner = None
        self.queue = [q for q in self.queue if q.format_id != fid]

    def _ev_event_new(self, p, seq):
        """Start a new event inside the same log.

        Clears what is evening-level — players, entrants, matches, queue,
        formats — and carries forward what is venue-level: tables, cup
        definitions, access keys. The log is never truncated, so Setup -> Log
        still rewinds across the boundary, and each event is a marked span,
        which is what makes a real multi-event entity additive later rather
        than a rewrite.
        """
        for fid in list(self.formats.keys()):
            self._purge_format_matches(fid)
        self.formats = {}
        self.format_order = []
        self.players = {}
        self.entrants = {}
        self.queue = []
        self.opted_out = set()
        self.rest_since = {}
        self.break_out = set()
        self.front = set()
        self.came_from = {}
        self.registrations = {}
        self.registration_order = []
        self.claims = {}
        self.challenges = {}
        self.doors_ts = None
        for c in self.cups.values():
            c.format_id = None          # the formats it pointed at are gone
        if not p.get("keep_cups", True):
            self.cups = {}
            self.cup_order = []
        carried = {k: self.event.get(k, BLANK_EVENT[k]) for k in CARRIED}
        self.event = dict(BLANK_EVENT, **carried)
        self.event["id"] = p.get("id") or f"EV{seq}"
        for k in ("name", "note", "blurb", "venue", "starts_at", "ends_at", "phase_pin"):
            if k in p:
                self.event[k] = p[k]

    REG_FIELDS = ("cup_id", "kind", "name", "strength", "partner_name",
                  "partner_strength", "team_name", "note", "status", "entrant_id",
                  "matched_with", "distinct", "tg_id", "person_id", "token", "rsvp",
                  "holder", "partner_token", "partner_tg_id", "partner_holder",
                  "present", "partner_person_id", "rejoin", "desk")

    # the two waiting lists, and what is not a place either way
    LISTS = ("prewait", "waitlist")
    GONE = ("dropped", "duplicate", "cancelled", "lapsed")

    def _ev_registration_add(self, p, seq):
        r = Registration(id=p["id"], cup_id=p.get("cup_id", ""),
                         created_ts=p.get("ts") or time.time())
        for k in self.REG_FIELDS:
            if k in p and k != "cup_id":
                setattr(r, k, p[k])
        r.wait_seq = seq
        self.registrations[r.id] = r
        if r.id not in self.registration_order:
            self.registration_order.append(r.id)

    def _ev_registration_update(self, p, seq):
        r = self.registrations.get(p["id"])
        if not r:
            return
        for k in self.REG_FIELDS:
            if k in p:
                setattr(r, k, p[k])
        if p.get("requeue"):
            r.wait_seq = seq              # to the back of the list it is on
        if p.get("promoted"):
            r.promoted_ts = self._now
        if r.status in self.GONE + self.LISTS and r.matched_with:
            # the one who was matched with them is looking again
            mate = self.registrations.get(r.matched_with)
            if mate and mate.matched_with == r.id:
                mate.matched_with = None
            r.matched_with = None

    def _ev_entrant_remove(self, p, seq):
        """Take somebody out of the pool altogether: the entrant, the players
        it was made of, and every place the roster remembered them. Only
        ever written for somebody who has not played (see op_remove_entrant)
        — the log stays replayable because nothing else refers to them."""
        e = self.entrants.pop(p["id"], None)
        if not e:
            return
        still = {q for o in self.entrants.values() for q in o.player_ids}
        for pid in e.player_ids:
            if pid not in still:
                self.players.pop(pid, None)
        self.queue = [q for q in self.queue if q.entrant_id != e.id]
        self.opted_out.discard(e.id)
        for f in self.formats.values():
            if e.id in f.entrant_ids:
                f.entrant_ids = [i for i in f.entrant_ids if i != e.id]
        for r in self.registrations.values():
            if r.entrant_id == e.id and r.status == "confirmed":
                r.status, r.entrant_id = "pending", None

    def _ev_players_reset(self, p, seq):
        """No longer emitted — the new-event wizard replaced it. Kept so that
        event logs written before that still replay.

        Wipe the whole roster — players, entrants, and every match/queue
        entry that depends on them — so a stale player list doesn't linger
        between events. Tables, cups and format settings are untouched, so
        formats just drop back to 'setup' with nobody entered yet rather
        than needing to be rebuilt."""
        for fid in list(self.formats.keys()):
            self._purge_format_matches(fid)
            f = self.formats[fid]
            f.entrant_ids = []
            f.status = "setup"
            f.phase = ""
        self.players = {}
        self.entrants = {}
        self.opted_out = set()
        self.rest_since = {}
        self.break_out = set()
        self.came_from = {}

    FRONT = 1000                 # passes that put somebody ahead of everyone waiting

    def _ev_queue_join(self, p, seq):
        eid = p["entrant_id"]
        self.opted_out.discard(eid)
        if any(q.entrant_id == eid for q in self.queue):
            return
        self.queue.append(QueueEntry(
            entrant_id=eid, format_id=p["format_id"], joined_seq=seq,
            passes=self.FRONT if eid in self.front else 0,
        ))
        self.front.discard(eid)

    def _ev_queue_front(self, p, seq):
        """These go to the front of their line: now if they are in it, or
        the moment they join it."""
        for eid in p["entrant_ids"]:
            q = next((q for q in self.queue if q.entrant_id == eid), None)
            if q:
                q.passes = max(q.passes, self.FRONT)
            else:
                self.front.add(eid)

    def _ev_queue_passes(self, p, seq):
        """Set where somebody stands in an open-play line outright: To front
        on the console raises it above everyone waiting, Undo writes back
        the number they had."""
        for q in self.queue:
            if q.entrant_id == p["entrant_id"]:
                q.passes = int(p["passes"])

    def _ev_queue_leave(self, p, seq):
        self.queue = [q for q in self.queue if q.entrant_id != p["entrant_id"]]
        if p.get("opt_out"):
            self.opted_out.add(p["entrant_id"])

    def _ev_rest_set(self, p, seq):
        """Sit somebody out, or bring them back. Resting is the only thing
        an organiser ever needs to say about the queue: who is waiting is
        worked out from the cup's pool, so the one manual input left is who
        is not to be picked."""
        eid = p["entrant_id"]
        if p.get("resting", True):
            if eid not in self.opted_out:
                self.rest_since[eid] = self._now
            self.opted_out.add(eid)
            self.queue = [q for q in self.queue if q.entrant_id != eid]
        else:
            self.opted_out.discard(eid)
            self.rest_since.pop(eid, None)

    def _ev_queue_pass(self, p, seq):
        ids = set(p["entrant_ids"])
        for q in self.queue:
            if q.entrant_id in ids:
                q.passes += 1

    def _ev_match_create(self, p, seq):
        m = Match(
            id=p["id"], format_id=p["format_id"],
            side_a=list(p.get("side_a", [])), side_b=list(p.get("side_b", [])),
            entrant_a=p.get("entrant_a"), entrant_b=p.get("entrant_b"),
            label=p.get("label", ""), meta=dict(p.get("meta", {})),
            scoring=Scoring.from_dict(p.get("scoring")),
            status=p.get("status", "pending"), seq=seq,
        )
        self.matches[m.id] = m
        # scramble matches carry no entrant_a/entrant_b, so the four players
        # they drew are listed in meta["queued"]; all of them leave the queue
        leaving = set(m.meta.get("queued") or [])
        leaving.update(x for x in (m.entrant_a, m.entrant_b) if x)
        for q in self.queue:
            if q.entrant_id in leaving:
                self.came_from[q.entrant_id] = q.format_id
        self.queue = [q for q in self.queue if q.entrant_id not in leaving]

    def _ev_match_fill(self, p, seq):
        """Fill a bracket slot. Emitted by format.on_result during replay too."""
        m = self.matches.get(p["match_id"])
        if not m:
            return
        self._fill_slot(m, p["slot"], p.get("entrant_id"))

    def _fill_slot(self, m: Match, slot: str, entrant_id):
        e = self.entrants.get(entrant_id) if entrant_id else None
        if slot == "a":
            m.entrant_a = entrant_id
            m.side_a = list(e.player_ids) if e else []
        else:
            m.entrant_b = entrant_id
            m.side_b = list(e.player_ids) if e else []

    def _ev_match_assign(self, p, seq):
        m = self.matches.get(p["match_id"])
        if not m:
            return
        n = int(p["table"])
        for t in self.tables.values():
            if t.match_id == m.id:
                t.match_id = None
        m.table = n
        m.status = "live"
        m.queued_seq = seq
        m.started_ts = self._now
        m.done_ts = None
        if n in self.tables:
            self.tables[n].match_id = m.id
            self.tables[n].loan = False      # a loan is for one game

    def _ev_match_unassign(self, p, seq):
        m = self.matches.get(p["match_id"])
        if not m:
            return
        if m.table in self.tables and self.tables[m.table].match_id == m.id:
            self.tables[m.table].match_id = None
        m.table = None
        if m.status == "live":
            m.status = "pending"

    def _ev_match_defer(self, p, seq):
        """Take a match off its table and send it to the back of the line.

        Unseating alone did nothing visible: the dispatcher runs again in the
        same request and put the very same fixture straight back on the very
        same table, because it was still the next one due. The deferral is
        what actually gives the table to somebody else, and it is counted
        rather than flagged so pressing it twice pushes the match back twice.
        """
        m = self.matches.get(p["match_id"])
        if not m:
            return
        if m.table in self.tables and self.tables[m.table].match_id == m.id:
            self.tables[m.table].match_id = None
        m.table = None
        m.started_ts = None
        if m.status == "live":
            m.status = "pending"
        m.meta["deferred"] = int(m.meta.get("deferred", 0)) + 1

    def _ev_match_order(self, p, seq):
        """Set where a waiting fixture stands in its draw's line: the same
        counter put-back raises (order_key leads with it), set outright. Seat
        now puts it below every other, which is the front; Undo writes back
        the value it had."""
        m = self.matches.get(p["match_id"])
        if not m:
            return
        m.meta["deferred"] = int(p.get("deferred", 0))

    def _ev_match_round(self, p, seq):
        """Renumber a Swiss fixture's round. A draw that paired on demand
        numbers its matches as they come, which means nothing once the format
        is changed to strict rounds, so it is put back in step with games
        played. Its own event so an old log replays as it was recorded."""
        m = self.matches.get(p["match_id"])
        if m:
            m.meta["round"] = int(p["round"])

    def _ev_match_result(self, p, seq):
        m = self.matches.get(p["match_id"])
        if not m:
            return
        if p.get("walkover"):
            # so every screen can say what this was rather than showing a
            # whitewash somebody has to explain
            m.meta["walkover"] = p["walkover"]
        if p.get("how"):
            # agreed, timed (the wait ran out) or corrected: a result that
            # counted on the clock is the one its other side may not know of
            m.meta["how"] = p["how"]
        m.games = [list(g) for g in p["games"]]
        m.winner = p.get("winner") or decide_winner(m.games, m.scoring)
        was_done = m.status == "done"
        prior = m.winner if was_done else None
        m.status = "done"
        if not was_done:
            m.done_ts = self._now
        if was_done and prior and prior != m.winner:
            self._unwind_bracket(m)
        if m.table in self.tables and self.tables[m.table].match_id == m.id:
            self.tables[m.table].match_id = None
        m.table = None
        f = self.formats.get(m.format_id)
        if f:
            f.on_result(self, m)

    def _ev_claim_open(self, p, seq):
        """One side's word on their match. Writes nothing on its own: the
        result is a separate match_result, once the claim is settled."""
        self.claims[seq] = {
            "id": seq, "match_id": p["match_id"], "qseq": int(p["qseq"]),
            "side": p["side"], "person_id": p.get("person_id"),
            "via": p.get("via", ""), "games": [list(g) for g in p["games"]],
            "ts": self._now, "state": "open", "closed_ts": None,
            # a correction to a result already written, rather than a score
            # for a match still on its table (tt/play.py fix)
            "fix": bool(p.get("fix"))}

    def _ev_claim_close(self, p, seq):
        c = self.claims.get(int(p["id"]))
        # `force`: the organisers closing one already settled as disputed
        if c and (c["state"] == "open" or p.get("force")):
            c["state"] = p["state"]
            c["closed_ts"] = self._now

    # ---------------------------------------------------------- challenges

    CHALLENGE_TTL = 10 * 60      # an unanswered challenge is a no after this

    def _ev_challenge_open(self, p, seq):
        """One entry asking another to be its next opponent (plan 2). The
        state is open until answered; `accepted` already for a cup where
        every challenge is."""
        self.challenges[seq] = {
            "id": seq, "from": p["from"], "to": p["to"], "format_id": p["format_id"],
            "ts": self._now, "state": "accepted" if p.get("accepted") else "open",
            "answered_ts": self._now if p.get("accepted") else None}

    def _ev_challenge_answer(self, p, seq):
        c = self.challenges.get(int(p["id"]))
        if not c:
            return
        if p.get("state") == "withdrawn":
            if c["state"] in ("open", "accepted"):
                c["state"] = "withdrawn"
                c["answered_ts"] = self._now
            return
        if c["state"] == "open":
            c["state"] = "accepted" if p.get("yes") else "declined"
            c["answered_ts"] = self._now

    def challenge_state(self, c, now=None):
        """Where a challenge stands, derived: open | accepted | on (its match
        is on a table) | played | declined | expired | withdrawn | gone (one
        side went home). Silence is a no: an open one expires on its own."""
        st = c["state"]
        if st in ("declined", "withdrawn"):
            return st
        for m in self.matches.values():
            if m.meta.get("challenge") == c["id"]:
                if m.status == "done":
                    return "played"
                if m.status == "live":
                    return "on"
        if not (self.entrants.get(c["from"]) and self.entrants[c["from"]].active
                and self.entrants.get(c["to"]) and self.entrants[c["to"]].active):
            return "gone"
        f = self.formats.get(c["format_id"])
        if not f or f.status != "running":
            return "gone"
        if st == "open" and (now if now is not None else self.clock()) - c["ts"] >= self.CHALLENGE_TTL:
            return "expired"
        return st

    def active_challenges(self, format_id=None, now=None):
        """Challenges still to be played or answered."""
        return [c for c in self.challenges.values()
                if (format_id is None or c["format_id"] == format_id)
                and self.challenge_state(c, now) in ("open", "accepted", "on")]

    def open_claims(self, m):
        """The reports still standing for this match as it is now — a match
        put back and seated again is a new match as far as scores go."""
        if not m or m.status != "live":
            return []
        return [c for c in self.claims.values()
                if c["state"] == "open" and c["match_id"] == m.id
                and c["qseq"] == m.queued_seq and not c.get("fix")]

    def open_fixes(self, m):
        """Corrections asked for on this finished match, still unanswered."""
        if not m or m.status != "done":
            return []
        return [c for c in self.claims.values()
                if c["state"] == "open" and c["match_id"] == m.id and c.get("fix")]

    def _ev_match_void(self, p, seq):
        m = self.matches.get(p["match_id"])
        if not m:
            return
        self._unwind_bracket(m)
        if m.table in self.tables and self.tables[m.table].match_id == m.id:
            self.tables[m.table].match_id = None
        m.table = None
        m.status = "void"
        m.games = []
        m.winner = None
        m.started_ts = m.done_ts = None

    def _ev_match_reopen(self, p, seq):
        """Undo a result: the match goes back to unplayed and anything it
        decided downstream is taken back with it. Voiding used to leave the
        player it had advanced sitting in the next round, with the match
        itself void and therefore impossible to replay."""
        m = self.matches.get(p["match_id"])
        if not m or m.status == "void":
            return
        self._unwind_bracket(m)
        if m.table in self.tables and self.tables[m.table].match_id == m.id:
            self.tables[m.table].match_id = None
        m.table = None
        m.status = "pending"
        m.games = []
        m.winner = None
        m.started_ts = m.done_ts = None

    def _unwind_bracket(self, m, _seen=None):
        """Take back whatever this match's result did to the rounds after it:
        empty the slot it fed, and reopen the match downstream if it has
        already been played, because it was played against the wrong person."""
        _seen = _seen if _seen is not None else set()
        if m.id in _seen:
            return
        _seen.add(m.id)
        for key in ("feeds", "loser_feeds"):
            wiring = m.meta.get(key)
            if not wiring:
                continue
            nxt = self.matches.get(wiring[0])
            if not nxt:
                continue
            self._unwind_bracket(nxt, _seen)
            self._fill_slot(nxt, wiring[1], None)
            if nxt.status in ("done", "live"):
                if nxt.table in self.tables and self.tables[nxt.table].match_id == nxt.id:
                    self.tables[nxt.table].match_id = None
                nxt.table = None
                nxt.status = "pending"
                nxt.games = []
                nxt.winner = None
                nxt.started_ts = nxt.done_ts = None

    # --------------------------------------------------------------- phase

    def starts_at_ts(self):
        """The start time as an epoch, or None if unscheduled."""
        raw = (self.event.get("starts_at") or "").strip()
        if not raw:
            return None
        try:
            return datetime.fromisoformat(raw).timestamp()
        except ValueError:
            return None

    def phase(self) -> str:
        """Which phase the event is in. Derived from the clock unless an
        admin has pinned it — pinning is how you open the doors early, hold
        them, or put the page back to the landing view afterwards.

        An unscheduled event is 'live', so an evening that never touches any
        of this behaves exactly as it did before."""
        pin = self.event.get("phase_pin") or ""
        if pin in PHASES:
            return pin
        start = self.starts_at_ts()
        if start is None or time.time() >= start:
            return "live"
        if any(c.registration == "open" for c in self.cups.values()):
            return "registration"
        return "announced"

    def shows_console(self) -> bool:
        return self.phase() in CONSOLE_PHASES

    # ------------------------------------------------------------- helpers

    def new_id(self, prefix: str, pool: dict) -> str:
        n = 1
        while f"{prefix}{n}" in pool:
            n += 1
        return f"{prefix}{n}"

    def create_match(self, **kw) -> str:
        mid = kw.get("id") or self.new_id("M", self.matches)
        kw["id"] = mid
        if isinstance(kw.get("scoring"), Scoring):
            kw["scoring"] = kw["scoring"].to_dict()
        for slot in ("a", "b"):
            eid = kw.get(f"entrant_{slot}")
            if eid and not kw.get(f"side_{slot}"):
                e = self.entrants.get(eid)
                kw[f"side_{slot}"] = list(e.player_ids) if e else []
        self.append("match_create", kw)
        return mid

    def fill_slot(self, match_id: str, slot: str, entrant_id):
        """Called from format.on_result. Mutates directly during replay."""
        m = self.matches.get(match_id)
        if not m:
            return
        self._fill_slot(m, slot, entrant_id)

    # ------------------------------------------------------------ directory

    @staticmethod
    def name_key(name: str) -> str:
        """A name as it is compared: case, spacing and spelling of umlauts
        aside, so "Müller", "Mueller" and "MÜLLER " are one name. Accents go
        too ("José" is "Jose"): one person typed on two phones is the case
        to catch, and nobody is told apart by an accent."""
        k = " ".join(str(name or "").split()).casefold()
        for a, b in (("ä", "ae"), ("ö", "oe"), ("ü", "ue"), ("ß", "ss")):
            k = k.replace(a, b)
        return "".join(c for c in unicodedata.normalize("NFKD", k)
                       if not unicodedata.combining(c))

    @staticmethod
    def split_name(name):
        """(first name, the rest): "Max Müller" is ("Max", "Müller")."""
        first, _, rest = " ".join(str(name or "").split()).partition(" ")
        return first, rest

    @classmethod
    def near_surname(cls, a, b):
        """Whether two surnames could be one typed twice: "Müler" for
        "Müller". Not the same — that is not a question — but close enough
        that the door should be asked rather than guessing."""
        a, b = cls.name_key(a), cls.name_key(b)
        if not a or not b or a == b:
            return False
        if abs(len(a) - len(b)) > 2:
            return False
        prev = list(range(len(b) + 1))
        for i, x in enumerate(a, 1):
            cur = [i]
            for j, y in enumerate(b, 1):
                cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (x != y)))
            prev = cur
        return prev[-1] <= (1 if min(len(a), len(b)) < 5 else 2)

    def full_name(self, pl):
        """A player's name as given, surname and all."""
        return (pl.full or pl.name) if pl else ""

    @classmethod
    def shorten(cls, by_who):
        """{key: full name} -> {key: what to call them in public}: the first
        name, and when somebody else in `by_who` has the same first name,
        just enough of the surname to tell them apart ("Max Mü."). The rule
        of `labels`, for any set of names — the check-in search uses it for
        entries nobody has checked in yet."""
        groups = defaultdict(list)
        for k, full in by_who.items():
            groups[cls.name_key(cls.split_name(full)[0])].append(k)
        label = {}
        for ks in groups.values():
            if len(ks) == 1:
                label[ks[0]] = cls.split_name(by_who[ks[0]])[0]
                continue
            for k in ks:
                first, rest = cls.split_name(by_who[k])
                mine = cls.name_key(rest)
                others = [cls.name_key(cls.split_name(by_who[o])[1]) for o in ks if o != k]
                if not mine:
                    label[k] = first            # the others carry the difference
                    continue
                # the fewest letters of the surname that nobody else's starts with
                n = next((n for n in range(1, len(rest) + 1)
                          if all(cls.name_key(rest[:n]) != o[:len(cls.name_key(rest[:n]))]
                                 for o in others)), len(rest))
                if " " in rest[:n].strip():
                    # the difference is in a later word ("Scholz (2)"): all of it
                    n = len(rest) if " " not in rest[n:] else rest.index(" ", n)
                label[k] = f"{first} {rest[:n].strip()}" + ("." if n < len(rest) else "")
        return label

    def labels(self):
        """What each player is called where everybody can see it: their
        first name — the surname stays with the desk and the console —
        unless somebody else tonight has the same first name. Then each of
        them gets just enough of their surname to tell them apart: "Max
        Mü." and "Max Ma.". One label per person, so somebody in two cups
        is called the same in both; worked out over the whole evening, not
        per cup, because the wall lists every cup's tables together."""
        by_who = {}
        for pid, pl in self.players.items():
            full = self.full_name(pl)
            k = self.who(pid)
            if len(full) > len(by_who.get(k, "")):
                by_who[k] = full
        label = self.shorten(by_who)
        out = {pid: label[self.who(pid)] for pid in self.players}
        # two still the same (two people with one full name): the whole name
        seen = defaultdict(set)
        for pid, l in out.items():
            seen[l].add(self.who(pid))
        return {pid: (self.full_name(self.players[pid]) if len(seen[l]) > 1 else l)
                for pid, l in out.items()}

    def person_by_name(self, name):
        """Whoever in the directory goes by that name, ignoring case and
        stray spaces. Deliberately exact beyond that: guessing that "J.
        Berger" is "Jana Berger" is the kind of helpfulness that silently
        gives somebody else's strength to a stranger."""
        k = self.name_key(name)
        if not k:
            return None
        for i in self.people_order:
            who = self.people.get(i)
            if who and self.name_key(who.name) == k:
                return who
        return None

    def person_by_tg(self, tg_id):
        """The person this Telegram account was linked to at the door."""
        if not tg_id:
            return None
        for i in self.people_order:
            who = self.people.get(i)
            if who and who.tg_id == tg_id:
                return who
        return None

    def person_playing(self, person_id):
        """The player in tonight's roster who is this person, if any."""
        for pl in self.players.values():
            if pl.person_id and pl.person_id == person_id:
                return pl
        return None

    # --------------------------------------------------------- registration

    def cup_pool(self, cup_id):
        """Everyone admitted to this cup and still in it, in the order they
        were admitted. This is the one list a cup has; its draws read from it.

        Somebody withdrawn is out of the pool but not out of the log: a draw
        already under way keeps them in `entrant_ids` so the matches they
        played still count for the people they played, and a draw that has
        not started simply never sees them."""
        return [e.id for e in self.entrants.values()
                if e.cup_id == cup_id and e.active]

    def regs_for_cup(self, cup_id, status="pending"):
        return [r for r in (self.registrations[i] for i in self.registration_order
                            if i in self.registrations)
                if r.cup_id == cup_id and (status is None or r.status == status)]

    def waiting_list(self, cup_id, status):
        """One of a cup's waiting lists, in its order: who was put at the
        back of it first comes first (Registration.wait_seq)."""
        return sorted(self.regs_for_cup(cup_id, status), key=lambda r: r.wait_seq)

    def live_list_open(self):
        """Which list is moving: the pre list before the doors, the live one
        (people in the hall) once they are open."""
        return "waitlist" if self.shows_console() else "prewait"

    HOLD_MIN = 0                 # never, unless the cup says (round 2)

    def hold_ts(self, cup):
        """When entries made ahead stop holding their place in this cup, or
        None: no limit to free places under, no start time to count from,
        or held all evening."""
        if not cup or not cup.max_entrants:
            return None
        start = self.starts_at_ts()
        if start is None:
            return None
        n = self.HOLD_MIN if cup.hold_min is None else int(cup.hold_min or 0)
        # counted from the start, or from the doors if they opened later
        return max(start, self.doors_ts or 0) + n * 60 if n > 0 else None

    def cup_taken(self, cup_id, plus_seeker=False):
        """How many places in a cup are spoken for: everyone in its pool and
        everyone still expected. Two people looking for a partner are one
        team, so they share a place; a lone one holds none until they are
        matched — somebody left on their own when their match drops out is
        looking again, and frees the place the two of them had."""
        regs = self.regs_for_cup(cup_id)
        seekers = sum(r.kind == "seeking" for r in regs) + bool(plus_seeker)
        return (sum(1 for e in self.entrants.values()
                    if e.cup_id == cup_id and e.active)
                + sum(r.kind != "seeking" for r in regs) + seekers // 2)

    def cup_has_room(self, cup, seeking=False):
        """Whether one more entry fits. Somebody looking for a partner takes
        no place on their own, so they always fit — unless they make a team
        with a lone one already looking, and that team needs a place."""
        if not cup.max_entrants:
            return True
        if seeking:
            return self.cup_taken(cup.id, plus_seeker=True) <= cup.max_entrants
        return self.cup_taken(cup.id) < cup.max_entrants

    def cup_full(self, cup):
        return not self.cup_has_room(cup)

    def pending_regs(self):
        return [self.registrations[i] for i in self.registration_order
                if i in self.registrations
                and self.registrations[i].status == "pending"]

    # ------------------------------------------------------------ cups

    def cup_of_table(self, t: Table):
        """A table's cup, or None if shared — self-heals if the cup was removed."""
        return t.cup_id if t.cup_id in self.cups else None

    def cup_rule(self, cup_id, key):
        """What players may do for themselves in this cup (Cup.CUP_RULES).
        A cup that never said: no self check-in, and scores and the wait as
        the event-wide settings say — which is also all a draw outside any
        cup has."""
        c = self.cups.get(cup_id or "")
        v = getattr(c, key, None) if c else None
        if v is not None:
            return v
        if key == "player_scores":
            return bool(self.event.get("player_scores"))
        if key == "score_auto_min":
            return int(self.event.get("score_auto_min") or 0)
        return False

    def match_rule(self, m, key):
        return self.cup_rule(self.cup_of_format(self.formats.get(m.format_id)) if m else None, key)

    def cup_of_format(self, f):
        c = f.config.get("cup_id") if f else None
        return c if c in self.cups else None

    def auto_lend(self):
        """Whether an idle reserved table is lent to a waiting cup for one
        game without anybody asking. On unless the organiser turned it off."""
        return self.event.get("auto_lend", True) is not False

    def tables_for_cup(self, cup_id):
        """Table numbers a format tagged `cup_id` may be dispatched to: the
        shared pool plus any table reserved for that same cup."""
        return [n for n, t in sorted(self.tables.items())
                if self.cup_of_table(t) in (None, cup_id)]

    def cup_key(self, f):
        """The bucket a format competes in for tables. Formats with no cup
        share one bucket, which keeps single-cup evenings behaving exactly
        as they did before any of this existed."""
        return self.cup_of_format(f)

    def tables_held(self, cup_id):
        """Tables this cup is playing on right now."""
        n = 0
        for t in self.tables.values():
            m = self.matches.get(t.match_id) if t.match_id else None
            if m and self.cup_of_format(self.formats.get(m.format_id)) == cup_id:
                n += 1
        return n

    def median_match_seconds(self, cup_id=None, sample=15, default=None):
        """How long a match actually takes, measured rather than guessed.

        Used to turn a queue position into a time. `cup_id` of None means
        every match rather than the untagged ones — a median wants samples,
        and how long a match takes is a property of the room more than of
        the draw. Falls back to a plain guess before anything has finished."""
        durs = []
        for m in sorted(self.matches.values(), key=lambda m: -m.seq):
            if m.status != "done":
                continue
            if cup_id is not None and \
                    self.cup_of_format(self.formats.get(m.format_id)) != cup_id:
                continue
            d = m.duration()
            if d and 60 <= d <= 3600:        # ignore backfilled and abandoned
                durs.append(d)
            if len(durs) >= sample:
                break
        if not durs:
            return default if default is not None else 12 * 60.0
        durs.sort()
        return durs[len(durs) // 2]

    def who(self, pid):
        """The human behind a player: their person, which is the identity
        for tonight (docs/player-identity.md). A player with no person —
        only in logs older than the directory — is only themselves."""
        pl = self.players.get(pid)
        return ("N:" + pl.person_id) if pl and pl.person_id else ("P:" + pid)

    def players_of(self, person_id):
        """Every player tonight who is this person: one per entry."""
        return [pl for pl in self.players.values()
                if person_id and pl.person_id == person_id]

    def entries_of(self, person_id, active=True):
        """Every entrant tonight this person is part of, in any cup."""
        mine = {pl.id for pl in self.players_of(person_id)}
        return [e for e in self.entrants.values()
                if mine & set(e.player_ids) and (e.active or not active)]

    def multi_cup(self, person_id):
        """Whether this person is entered in more than one cup tonight."""
        return len({e.cup_id for e in self.entries_of(person_id)}) > 1

    def busy_players(self) -> set[str]:
        """Who cannot be called to a table: every player whose person is
        already on one.

        People, not players, because one person in two cups is two players
        and must still never be called to two tables. This was once tried
        with the person id and given up, because people were then linked by
        name and two namesakes blocked each other all evening; identity is
        now decided at the door, by evidence or by asking, never by name
        alone (docs/player-identity.md), so the person id can be trusted."""
        on = set()
        for t in self.tables.values():
            if t.match_id and t.match_id in self.matches:
                on.update(self.matches[t.match_id].players())
        held = {self.who(p) for p in on}
        return on | {p for p in self.players if self.who(p) in held}

    BREATHER = 120

    def breather(self):
        """Seconds after a match during which somebody playing in two cups
        is only called if nothing else can use the table. 0 turns it off."""
        try:
            return max(0, int(self.event.get("breather", self.BREATHER)))
        except (TypeError, ValueError):
            return self.BREATHER

    def last_played(self):
        """Per person: (when their last match finished, which cup it was
        in). Only for people in more than one cup — nobody else is affected
        by the breather or by alternating."""
        out = {}
        for m in self.matches.values():
            if m.status != "done" or not m.done_ts:
                continue
            cup = self.cup_key(self.formats.get(m.format_id)) \
                if m.format_id in self.formats else None
            for pid in m.players():
                pl = self.players.get(pid)
                if not pl or not pl.person_id:
                    continue
                k = pl.person_id
                if k not in out or out[k][0] < m.done_ts:
                    out[k] = (m.done_ts, cup)
        return {k: v for k, v in out.items() if self.multi_cup(k)}

    def breathing_players(self, now=None):
        """Players who just finished a match and are in another cup too."""
        gap = self.breather()
        if not gap:
            return set()
        now = time.time() if now is None else now
        fresh = {k for k, (ts, _) in self.last_played().items() if now - ts < gap}
        return {pl.id for pl in self.players.values() if pl.person_id in fresh}

    def entrant_available(self, eid: str, busy: set[str]) -> bool:
        """Whether this entrant can be put on a table right now.

        Resting counts here, not just in the queue. It used to be checked
        only where the queue was built, so sitting somebody out stopped them
        being paired in open play but did nothing at all about a group or
        bracket fixture already on the books — the dispatcher seated it
        anyway and called somebody who had asked not to be called."""
        e = self.entrants.get(eid)
        if not e or not e.active:
            return False
        if eid in self.opted_out:
            return False
        for pid in e.player_ids:
            if pid in busy:
                return False
        return all(self.players[p].active for p in e.player_ids if p in self.players)

    def withdrawn(self, eid: str) -> bool:
        e = self.entrants.get(eid)
        return bool(e) and not e.active

    def walkover_games(self, scoring) -> list[list[int]]:
        """The score a walkover is recorded as: the minimum whitewash the
        match's own scoring allows, so it decides cleanly and reads as what
        it is wherever a result is shown."""
        return [[scoring.points_to, 0] for _ in range(scoring.games_to_win())]

    def entrant_strength(self, eid: str) -> float:
        e = self.entrants.get(eid)
        if not e or not e.player_ids:
            return 5.0
        vals = [self.players[p].strength for p in e.player_ids if p in self.players]
        return sum(vals) / len(vals) if vals else 5.0

    def entrant_name(self, eid) -> str:
        e = self.entrants.get(eid)
        return e.name if e else "—"

    def done_matches(self, format_id=None):
        return [m for m in self.matches.values()
                if m.status == "done" and (format_id is None or m.format_id == format_id)]

    def meetings(self) -> dict:
        c = defaultdict(int)
        for m in self.matches.values():
            if m.status in ("done", "live") and m.entrant_a and m.entrant_b:
                c[frozenset((m.entrant_a, m.entrant_b))] += 1
        return c

    def partnerships(self) -> dict:
        c = defaultdict(int)
        for m in self.matches.values():
            if m.status in ("done", "live"):
                for side in (m.side_a, m.side_b):
                    if len(side) == 2:
                        c[frozenset(side)] += 1
        return c
