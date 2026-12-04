"""Stdlib-only HTTP server.

No pip install, no build step, no internet. That matters: this runs on a
laptop in a sports hall, and every dependency is one more thing that can fail
on the night.
"""

import base64
import hashlib
import hmac
import json
import mimetypes
import os
import re
import secrets
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

from .store import Store, CONSOLE_PHASES
from .models import Scoring, decide_winner
from . import dispatch, board, programme, simulate, play
from .bot import announce_preview


class Ask(Exception):
    """Not an error: the op needs an answer only the organiser has, and
    has written nothing. The client puts `data` to them and sends the op
    again with the answer (docs/player-identity.md)."""

    def __init__(self, data):
        super().__init__(data.get("ask", "ask"))
        self.data = data

HERE = os.path.dirname(os.path.abspath(__file__))
STATIC = os.path.join(HERE, "static")

# `system` is the bot acting for a player it has already checked is the one
# asking (tt/bot.py). No URL key maps to it, so nothing outside the process
# can reach the ops that need it. `door` is not on this ladder at all: it
# gets the list in DOOR_OPS below.
ROLES = {"public": 0, "referee": 1, "door": 0, "admin": 2, "system": 3}


class App:
    is_archive = False
    first_seq = None

    def __init__(self, data_dir):
        os.makedirs(data_dir, exist_ok=True)
        self.data_dir = data_dir
        self.store = Store(os.path.join(data_dir, "event.db"))
        self.keys = self._load_keys()
        # The sandbox: a second App of this same class, on its own file, that
        # the live one owns and nothing else can reach. is_sim is what it
        # knows about itself; sim is what the real event knows about it.
        self.is_sim = False
        self.sim_kind = ""        # "live" in the live sim, "" everywhere else
        self.is_archive = False
        self.sim = None
        # the live sim (simulate.LiveSim): a second sandbox, played by hand
        # with real people, on its own keys, that outlasts a restart
        self.live_sim = None
        self._archives = {}       # first_seq -> ArchiveApp, a few kept warm
        self._cache = {}          # (version, role) -> encoded state JSON
        self._desk_cache = {}     # the same for the registration desk
        self._reg_hits = {}       # ip -> recent registration timestamps
        self._checkin_hits = {}   # the same for checking in from a phone
        # the Telegram layer (tt/telegram.py): only ever set on the live App
        # by serve(), so the sandbox cannot message anybody
        self.telegram = None
        # person id -> when their phone page last asked for anything. Only
        # used to tell a reporter whether the other side can be asked; it
        # is not state, so it lives and dies with the process
        self._phones = {}
        # Web Push (tt/push.py): like Telegram, only ever on the live App
        self.push = None
        if not self.store.tables:
            for n in (1, 2, 3):
                self.store.append("table_set", {"number": n, "name": f"Table {n}"})
        self._rules_onto_cups()
        if os.path.isdir(simulate.live_dir(self)):
            # a broken sandbox must never keep the real event from starting:
            # it is left on disk, unopened, and the next start replaces it
            try:
                self.live_sim = simulate.open_live(self, App)
            except Exception as e:
                print("[live sim] not reopened:", repr(e), flush=True)
                self.live_sim = None

    def _rules_onto_cups(self):
        """Players' own results were once one switch for the whole event.
        Each cup says for itself now, so an event from before gets that
        switch copied onto every cup that never said, once, and the event's
        own goes back to off: the console then shows what is true per cup,
        and a cup added later starts off like any other."""
        s = self.store
        old = {k: s.event.get(k) for k in ("player_scores", "score_auto_min") if s.event.get(k)}
        if not old or not s.cup_order:
            return                  # a draw outside any cup still goes by the event's
        for cid in s.cup_order:
            c = s.cups.get(cid)
            todo = {k: v for k, v in old.items() if c and getattr(c, k, None) is None}
            if todo:
                s.append("cup_update", {"id": cid, **todo})
        s.append("event_meta", {"player_scores": False, "score_auto_min": 0})

    def _load_keys(self):
        path = os.path.join(self.data_dir, "keys.json")
        keys = json.load(open(path)) if os.path.exists(path) else {}
        # these live on the public internet now, not just the hall LAN.
        # A key a newer version added (door) is minted on first start and
        # the ones already handed out are left alone.
        # `player` is not a URL: it signs the keys phones get for a name
        want = {"admin": 12, "referee": 9, "door": 9, "player": 16}
        if not all(keys.get(k) for k in want):
            for k, n in want.items():
                keys[k] = keys.get(k) or secrets.token_urlsafe(n)
            json.dump(keys, open(path, "w"), indent=2)
        return keys

    # A phone filling in a form does this once or twice. Anything hammering
    # it is not a person, and a cheap ceiling here beats a CAPTCHA on a page
    # that club members have to get through.
    REG_BURST, REG_WINDOW = 6, 600

    # Checking in happens in the hall, where everybody is behind the one
    # address of the hall's wifi: the ceiling is a roomful arriving at once.
    CHECKIN_BURST = 60

    def registration_allowed(self, ip, burst=None, bucket="reg") -> bool:
        """Whether this address may make another entry just now. `bucket`
        keeps self check-in's count apart from the landing page's."""
        now = time.time()
        hits_by = self._reg_hits if bucket == "reg" else self._checkin_hits
        if len(hits_by) > 512:                   # never grow without bound
            for k in [k for k, v in hits_by.items()
                      if not v or now - v[-1] >= self.REG_WINDOW]:
                del hits_by[k]
        hits = [t for t in hits_by.get(ip, []) if now - t < self.REG_WINDOW]
        if len(hits) >= (burst or self.REG_BURST):
            hits_by[ip] = hits
            return False
        hits.append(now)
        hits_by[ip] = hits
        return True

    def role_for(self, token):
        if token and secrets.compare_digest(token, self.keys["admin"]):
            return "admin"
        if token and secrets.compare_digest(token, self.keys["referee"]):
            return "referee"
        if token and secrets.compare_digest(token, self.keys["door"]):
            return "door"
        return "public"

    # ------------------------------------------------------------- phones

    def player_key(self, person_id):
        return play.key_for(self.keys["player"], person_id)

    def person_for_key(self, key):
        pid = play.person_from_key(self.keys["player"], key)
        return pid if pid and pid in self.store.people else None

    PHONE_FRESH = 45 * 60

    def phone_seen(self, person_id, now=None):
        t = self._phones.get(person_id)
        return bool(t) and (now or time.time()) - t < self.PHONE_FRESH

    def sweep(self, now=None):
        """What the clock settles on its own: reports nobody answered, and
        in open play a match nobody entered anything for. Run every few
        seconds by serve(); a no-op while no table is in use and no report
        is open."""
        s = self.store
        with s.lock:
            s.actor = "system"
            # the hold time passing frees places nobody acted on
            if self._promote():
                self._relabel()
                dispatch.tick(s)
            # nothing on a table and no report open: still tick while people
            # wait in a line, so a pair held back from an instant rematch is
            # seated once the hold is over even if every table went quiet
            if not any(c["state"] == "open" for c in s.claims.values()) \
                    and not any(t.match_id for t in s.tables.values()):
                if len(s.queue) >= 2:
                    dispatch.tick(s)
                return False
            try:
                now = now or s.clock()
                wrote = play.sweep(self, now)
                dispatch.tick(s)
            finally:
                s.actor = "system"
        return wrote

    # ------------------------------------------------------------ read side

    def entrant_status(self, e):
        """Where this entrant is in the evening, in the words the roster uses.

        playing   on a table now
        resting   sat out by hand; nobody will pair them until they are back
        waiting   in the queue, next in line for a table
        drawn     in a draw that is running but has nobody for them right
                  now — between the fixtures a group stage or bracket set
        entered   in a draw that has not started yet
        outside   admitted to a cup that has no draw taking them: none set
                  up yet, or one that started without them
        withdrawn gone for the night; every fixture they owed has been
                  settled as a walkover and nothing waits for them"""
        s = self.store
        if not e.active:
            return "withdrawn"
        for t in s.tables.values():
            m = s.matches.get(t.match_id) if t.match_id else None
            if m and e.id in (m.entrant_a, m.entrant_b, *(m.meta.get("queued") or [])):
                return "playing"
        if e.id in s.opted_out:
            return "resting"
        if any(q.entrant_id == e.id for q in s.queue):
            return "waiting"
        for f in s.formats.values():
            if e.id in f.entrant_ids:
                return "entered" if f.status == "setup" else "drawn"
        return "outside"

    def elsewhere(self, eid):
        """Who of this entry is on a table for another entry right now —
        somebody in two cups — and where: what the desk, Up next and the
        wall say instead of a bare "blocked" (docs/player-identity.md)."""
        s = self.store
        e = s.entrants.get(eid or "")
        if not e:
            return []
        out = []
        for pid in e.player_ids:
            if pid not in s.players:
                continue
            k = s.who(pid)
            for n, t in sorted(s.tables.items()):
                m = s.matches.get(t.match_id) if t.match_id else None
                if not m or eid in (m.entrant_a, m.entrant_b):
                    continue
                if any(s.who(q) == k for q in m.players()):
                    cup = s.cup_of_format(s.formats.get(m.format_id))
                    out.append({"name": s.players[pid].name, "table": n,
                                "table_name": t.name or f"Table {n}",
                                "cup": s.cups[cup].name if cup else ""})
        return out

    def side_name(self, m, which):
        """What to call one side of a match: the pair's name, the entrant's,
        or the players drawn into it for a scramble."""
        s = self.store
        named = m.meta.get("name_" + which)
        if named:
            return named
        eid = m.entrant_a if which == "a" else m.entrant_b
        if eid:
            return s.entrant_name(eid)
        ids = m.side_a if which == "a" else m.side_b
        return " / ".join(s.players[p].name for p in ids if p in s.players) or "—"
    FORMAT_LINE = {
        "open_play": "Open play — a queue, longest wait plays next",
        "groups": "Group stage, then a knockout",
        "single_elim": "Straight knockout",
        "swiss": "Swiss — everyone plays every round",
    }

    def _podium(self, f):
        """Who won, for the page the event leaves behind.

        A draw that ended in a bracket is decided by its final; anything else
        by its own standings, merged across groups so the answer is the
        event's, not group A's."""
        s = self.store
        done = [m for m in s.matches.values()
                if m.format_id == f.id and m.status == "done"]
        if not done:
            return []
        # Only knockout matches decide a knockout, and the third-place
        # play-off is not the final — it is written with a higher round
        # number than the final, so picking the highest round flat out
        # announced whoever came third as the winner of the whole thing.
        # The Swiss rounds before a cut outrank it the same way.
        ko = [m for m in done if m.meta.get("phase") == "ko"
              and m.meta.get("round_name") != "Third place"]
        if ko:
            final = max(ko, key=lambda m: (m.meta.get("round", 0), m.seq))
            win, lose = ((final.entrant_a, final.entrant_b) if final.winner == "a"
                         else (final.entrant_b, final.entrant_a))
            out = [{"place": 1, "name": s.entrant_name(win)}]
            if lose:
                out.append({"place": 2, "name": s.entrant_name(lose)})
            third = next((m for m in done
                          if m.meta.get("round_name") == "Third place"
                          and m.winner), None)
            if third:
                t = third.entrant_a if third.winner == "a" else third.entrant_b
                out.append({"place": 3, "name": s.entrant_name(t)})
            return out
        rows = [r for sec in f.standings(s) for r in sec["rows"]]
        rows.sort(key=lambda r: (-r["won"], -r["game_diff"], -r["point_diff"], r["name"]))
        return [{"place": i, "name": r["name"], "record": f"{r['won']}–{r['lost']}"}
                for i, r in enumerate(rows[:3], 1)]

    def public_state(self):
        """What the landing page gets. Deliberately not `state()`: no roster,
        no strengths, no contact details, nothing admin-shaped — so the
        public page cannot leak anything, and loads fast on hall wifi."""
        s = self.store
        with s.lock:
            phase = s.phase()
            return {
                "phase": phase,
                "now": time.time(),
                "event_id": s.event.get("id") or "",
                "name": s.event.get("name") or "Table tennis",
                "blurb": s.event.get("blurb") or "",
                "venue": s.event.get("venue") or "",
                "starts_at": s.event.get("starts_at") or "",
                "ends_at": s.event.get("ends_at") or "",
                "starts_ts": s.starts_at_ts(),
                "open": phase == "registration",
                "telegram": self._tg_name(),
                # the event's text, laid out: only while it is still upcoming
                "programme": (programme.web(programme.parse(s.event.get("blurb")))
                              if phase in ("announced", "registration") else ""),
                "cups": [self._public_cup(c, phase)
                         for c in (s.cups[i] for i in s.cup_order if i in s.cups)],
            }

    def _door_count(self, c):
        """The wall's line for a cup with a limit, once the doors are open:
        places taken and how many wait in the hall (plan 1a). Before the
        doors how full a cup is stays off the public side, as it always has;
        in the hall it is what the poster cannot print."""
        s = self.store
        if not c.max_entrants or not s.shows_console():
            return {}
        return {"door": {"taken": s.cup_taken(c.id), "max": c.max_entrants,
                         "waiting": len(s.waiting_list(c.id, "waitlist"))}}

    def _tg_name(self):
        tg = self.telegram
        return tg.username if tg and tg.on else ""

    def _public_cup(self, c, phase):
        s = self.store
        f = s.formats.get(c.format_id)
        sc = (f.config.get("scoring") if f else None) or {}
        out = {
            "id": c.id, "name": c.name, "blurb": c.blurb,
            "entry": c.entry,
            "registration": c.registration,
            "full": s.cup_full(c),
            "format": f.kind if f else "",
            "format_line": self.FORMAT_LINE.get(f.kind, "") if f else "",
            "scoring": (f"Best of {sc.get('best_of', 3)} to {sc.get('points_to', 11)}"
                        if f else ""),
        }
        if phase == "done" and f:
            out["podium"] = self._podium(f)
        return out

    def match_dto(self, m):
        s = self.store
        names = lambda ids: " / ".join(
            s.players[p].name for p in ids if p in s.players) or "—"
        return {
            "id": m.id, "format_id": m.format_id, "label": m.label,
            "a": self.side_name(m, "a"), "b": self.side_name(m, "b"),
            "players_a": names(m.side_a), "players_b": names(m.side_b),
            "entrant_a": m.entrant_a, "entrant_b": m.entrant_b,
            "table": m.table, "status": m.status, "games": m.games,
            "winner": m.winner, "scoring": m.scoring.to_dict(),
            "meta": m.meta, "seq": m.seq,
            "cup_id": s.cup_of_format(s.formats.get(m.format_id)),
            # when it went onto its table: the phone's "since 21:52"
            "started_ts": m.started_ts,
        }

    def table_report(self, m):
        """What the players at this table have said about its score, for the
        console: a report waiting for the other side (and when it counts on
        its own), or two that disagreed."""
        s = self.store
        if not m or m.status != "live":
            return None
        auto = int(s.match_rule(m, "score_auto_min") or 0)
        mine = [c for c in s.claims.values()
                if c["match_id"] == m.id and c["qseq"] == m.queued_seq]
        live = [c for c in mine if c["state"] == "open"]
        if live:
            c = live[-1]
            return {"state": "open", "by": self.side_name(m, c["side"]), "games": c["games"],
                    "counts_at": c["ts"] + auto * 60 if auto else None}
        if mine and mine[-1]["state"] == "disputed":
            return {"state": "disputed"}
        return None

    def state_json(self, role):
        """Encoded state, cached per version. Forty phones asking the same
        question between two results should cost one computation, not forty."""
        v = self.store.version
        hit = self._cache.get((v, role))
        if hit is None:
            hit = json.dumps(self.state(role)).encode()
            self._cache = {(v, role): hit}      # only the current version matters
        return v, hit

    # ------------------------------------------------------------ the desk

    def desk_json(self, role):
        """The registration desk's payload, cached per version like
        state_json. Only admin and door ever get here."""
        v = self.store.version
        # connecting the bot is not a log event, so it is part of the key
        key = ("desk", v, role, bool(self._tg_name()))
        hit = self._desk_cache.get(key)
        if hit is None:
            hit = json.dumps(self.desk_state(role)).encode()
            self._desk_cache = {key: hit}
        return v, hit

    def desk_state(self, role):
        """Everything about who is in the event and nothing about how it is
        played: cups, entries, the pool with where each of them is right now,
        the directory, and a readable account of the last things done.

        Its own payload rather than /api/state, so the desk redraws when
        somebody is checked in and not every time a point is scored — and so
        it carries nothing the door key has no business seeing."""
        s = self.store
        with s.lock:
            seat = {}          # entrant id -> (table, opponent)
            for n, t in s.tables.items():
                m = s.matches.get(t.match_id) if t.match_id else None
                if not m:
                    continue
                for me, them in (("a", "b"), ("b", "a")):
                    eid = getattr(m, "entrant_" + me)
                    if eid:
                        seat[eid] = (n, self.side_name(m, them))
            regs = [s.registrations[i] for i in s.registration_order if i in s.registrations]
            from_reg = {r.entrant_id: r.id for r in regs if r.entrant_id}
            ents = []
            for e in s.entrants.values():
                t = seat.get(e.id)
                ps = [s.players[p] for p in e.player_ids if p in s.players]
                auto = e.name == " / ".join(p.name for p in ps)
                ents.append({
                    # full names at the desk, unless the team named itself
                    "id": e.id, "cup_id": e.cup_id,
                    "name": " / ".join(s.full_name(p) for p in ps) if ps and auto else e.name,
                    # the desk works with full names; `labels` are what
                    # the wall and the phones call them
                    "players": [s.full_name(s.players[p]) for p in e.player_ids if p in s.players],
                    "labels": [s.players[p].name for p in e.player_ids if p in s.players],
                    "player_ids": [p for p in e.player_ids if p in s.players],
                    # who each player is: two entries with one person id are
                    # one human in two cups (docs/player-identity.md)
                    "persons": [s.players[p].person_id for p in e.player_ids if p in s.players],
                    "elsewhere": self.elsewhere(e.id),
                    "status": self.entrant_status(e),
                    "table": t[0] if t else None, "vs": t[1] if t else "",
                    "removable": not self._why_not_removable(e),
                    "added_ts": e.added_ts, "registration_id": from_reg.get(e.id, ""),
                    # Telegram: who here gets their table calls, and who could
                    # still be linked at the door (a person, not a name)
                    "people": [{"id": pl.person_id, "name": pl.name,
                                "tg": bool(pl.person_id in s.people
                                           and s.people[pl.person_id].tg_id)}
                               for pl in (s.players[p] for p in e.player_ids if p in s.players)
                               if pl.person_id],
                })
            ents.sort(key=lambda e: e["name"].casefold())

            def reg_dto(r):
                # an account number is nobody's business at the door: only
                # whether the entry came from Telegram, and whether the account
                # is somebody the club already knows
                d = r.to_dict()
                d["tg"] = bool(d.pop("tg_id", None))
                return d

            return {
                "telegram": bool(self._tg_name()),
                "version": s.version, "role": role,
                "event": {k: s.event.get(k, "") for k in ("name", "starts_at", "venue")},
                "phase": s.phase(), "now": time.time(),
                "cups": [{**{k: c[k] for k in ("id", "name", "entry", "registration", "max_entrants")},
                          "taken": s.cup_taken(c["id"]),
                          # the waiting lists, and whether the doors can free
                          # the places of those who never came
                          "waiting": len(s.waiting_list(c["id"], "waitlist")),
                          "prewait": len(s.waiting_list(c["id"], "prewait")),
                          "hold_ts": s.hold_ts(s.cups[c["id"]])}
                         for c in (s.cups[i].to_dict() for i in s.cup_order if i in s.cups)],
                "registrations": [reg_dto(r) for r in regs],
                "entrants": ents,
                "people": [{"id": p.id, "name": p.name, "playing": bool(s.person_playing(p.id))}
                           for p in (s.people[i] for i in s.people_order if i in s.people)],
                "activity": self.activity(40),
                # the poster for the hall is there while players act at all
                "self_checkin": bool(self.self_run_cups()),
                # a door poster of its own for each cup players check into
                "poster_cups": [{"id": c.id, "name": c.name} for c in self.checkin_cups()],
                "checkin_code": self.checkin_code(),
            }

    def activity(self, limit):
        """The log, told as the desk would say it. Only what is about who is
        in the event; results and dispatching are the console's story."""
        s = self.store
        # Told in the order it happened, so every line uses the names as they
        # were at that moment. Ids are reused once somebody is removed: read
        # backwards, "Removed: E4" would name whoever holds E4 now.
        hist = list(reversed(s.history(400)))
        ents, players = {}, {}
        ent_name = lambda i: ents.get(i) or (s.entrants[i].name if i in s.entrants else "somebody")
        cup_name = lambda c: s.cups[c].name if c in s.cups else ""
        reg = lambda i: s.registrations.get(i)
        who = lambda r: r.name + (f" & {r.partner_name}" if r.partner_name else "")
        out = []
        for h in hist:
            p, ty, line = h["payload"], h["type"], ""
            if ty == "entrant_add" or (ty == "entrant_update" and "name" in p):
                ents[p.get("id")] = p.get("name", "")
                # the desk says full names: a name made of first names is
                # told with the surnames the players gave
                fulls = [players.get(q, "") for q in p.get("player_ids") or ()]
                if fulls and all(fulls) and p.get("name") == " / ".join(
                        s.split_name(n)[0] for n in fulls):
                    ents[p.get("id")] = " / ".join(fulls)
            if ty == "player_update" and "full" in p:
                was = players.get(p.get("id")) or (s.full_name(s.players[p["id"]])
                                                   if p.get("id") in s.players else "")
                line = f"Renamed {was} → {p['full']}" if was and was != p["full"] \
                    else f"Renamed to {p['full']}"
            elif ty == "player_update" and "name" in p and not p.get("label"):
                was = players.get(p.get("id")) or (s.players[p["id"]].name
                                                   if p.get("id") in s.players else "")
                line = f"Renamed {was} → {p['name']}" if was and was != p["name"] \
                    else f"Renamed to {p['name']}"
            if ty in ("player_add", "player_update") and ("full" in p or (
                    "name" in p and not p.get("label"))):
                players[p.get("id")] = p.get("full") or p["name"]
            if ty == "registration_add":
                line = f"New entry: {p.get('name', '')}" + (
                    f" & {p['partner_name']}" if p.get("partner_name") else "") + (
                    f" · {cup_name(p.get('cup_id'))}" if cup_name(p.get("cup_id")) else "")
            elif ty == "registration_update" and p.get("status") == "dropped" and reg(p["id"]):
                line = f"Taken off the list: {who(reg(p['id']))}"
            elif ty == "registration_update" and p.get("status") == "cancelled" and reg(p["id"]):
                line = (f"Cancelled in Telegram: {who(reg(p['id']))}" if h["by"] == "telegram"
                        else f"Cancelled with their link: {who(reg(p['id']))}")
            elif ty == "registration_update" and "note" in p and h["by"] == "public" and reg(p["id"]):
                line = f"Note changed with their link: {who(reg(p['id']))}"
            elif ty == "registration_update" and p.get("status") == "duplicate" and reg(p["id"]):
                line = f"Cleared as a duplicate: {who(reg(p['id']))}"
            elif ty == "registration_update" and p.get("status") == "pending" and reg(p["id"]) \
                    and "entrant_id" not in p:
                line = (f"Registered again with their link: {who(reg(p['id']))}" if h["by"] == "public"
                        else f"Registered again in Telegram: {who(reg(p['id']))}" if h["by"] == "telegram"
                        else f"Put back on the list: {who(reg(p['id']))}")
            elif ty == "registration_update" and p.get("distinct") and reg(p["id"]):
                line = (f"Kept as a separate {'team' if reg(p['id']).partner_name else 'person'}: "
                        f"{who(reg(p['id']))}")
            elif ty == "registration_update" and p.get("matched_with") and reg(p["id"]) \
                    and reg(p["matched_with"]) and p["id"] < p["matched_with"]:
                line = f"{reg(p['id']).name} and {reg(p['matched_with']).name} matched as partners"
            elif ty == "entrant_add":
                line = ("Checked in themselves: " if h["by"] in ("public", "phone") else "In: ") \
                    + (ents.get(p.get("id")) or p.get("name", "")) + (
                    f" · {cup_name(p.get('cup_id'))}" if cup_name(p.get("cup_id")) else "")
            elif ty == "entrant_remove":
                line = f"Removed: {ent_name(p.get('id'))}"
                ents.pop(p.get("id"), None)       # the id is free for the next one
            elif ty == "rest_set":
                n = ent_name(p.get("entrant_id"))
                line = f"{n} sits out" if p.get("resting", True) else f"{n} back in"
            elif ty == "entrant_update" and "active" in p:
                n = ent_name(p.get("id"))
                line = f"{n} gone home" if not p["active"] else f"{n} is back"
            elif ty == "entrant_update" and p.get("cup_id"):
                line = f"{ent_name(p.get('id'))} moved to {cup_name(p['cup_id'])}"
            elif ty == "entrant_update" and "name" in p:
                line = f"Team name: {p['name']}"
            if line:
                out.append({"seq": h["seq"], "ts": h["ts"], "by": h["by"], "text": line})
        return out[::-1][:limit]

    def state(self, role):
        s = self.store
        with s.lock:
            tables = []
            for n, t in sorted(s.tables.items()):
                m = s.matches.get(t.match_id) if t.match_id else None
                tables.append({
                    "number": n, "name": t.name, "paused": t.paused, "closing": t.closing,
                    "cup_id": s.cup_of_table(t),
                    "match": self.match_dto(m) if m else None,
                    "report": self.table_report(m),
                })

            # Who plays next, and roughly when — see tt/board.py. This
            # replaces a flat "still to play" list that was cut off at 24
            # matches and, for open play, was always empty, because those
            # matches do not exist until the moment they are dispatched.
            boards = board.boards(s, self)

            # Every finished match, newest first. This used to stop at 15,
            # which on a busy night pushed a wrongly entered result out of
            # reach before anyone noticed it — and the editor finds matches
            # through this list, so it could not be corrected either. The
            # panel shows the latest few and folds the rest away.
            recent = sorted([m for m in s.matches.values() if m.status == "done"],
                            key=lambda m: -m.seq)

            return {
                "version": s.version, "seq": s.seq, "role": role,
                "event": s.event, "phase": s.phase(),
                "now": time.time(),
                "tables": tables,
                "cups": [{**s.cups[c].to_dict(),
                          # how many have put their name down stays off the public side
                          **({"taken": s.cup_taken(c)} if role in ("admin", "door") else {}),
                          **self._door_count(s.cups[c])}
                         for c in s.cup_order if c in s.cups],
                "board": boards,
                "idle_tables": board.idle_reservations(s) if role == "admin" else [],
                # corrections players asked for on results already written
                "corrections": play.corrections(self) if role in ("admin", "referee") else [],
                # Fordern, for whoever runs the tables to set up on players' behalf
                "challenges": self.challenge_board() if role in ("admin", "referee") else [],
                "recent": [self.match_dto(m) for m in recent],
                "formats": [s.formats[f].to_dict(s) for f in s.format_order
                            if f in s.formats],
                # surnames stay with the people running the evening
                "players": [{k: v for k, v in p.to_dict().items()
                             if k != "full" or role in ("admin", "referee", "door")}
                            for p in sorted(s.players.values(), key=lambda p: p.name.lower())],
                "entrants": [{**e.to_dict(),
                              "strength": round(s.entrant_strength(e.id), 1),
                              "status": self.entrant_status(e),
                              "elsewhere": self.elsewhere(e.id),
                              # which way out applies: delete them outright
                              # while nothing depends on them, or withdraw
                              # them and settle what they owe once something
                              # does. The console shows whichever is true.
                              "removable": not self._why_not_removable(e),
                              "resting": e.id in s.opted_out}
                             for e in sorted(s.entrants.values(),
                                             key=lambda e: e.name.lower())],
                "people": [{**s.people[i].to_dict(),
                            "playing": bool(s.person_playing(i))}
                           for i in s.people_order if i in s.people]
                          if role in ("admin", "door") else [],
                "registrations": [r.to_dict() for r in (
                    s.registrations[i] for i in s.registration_order
                    if i in s.registrations)] if role in ("admin", "door") else [],
                "history": s.history(40) if role == "admin" else [],
                # the player secret signs phone keys; it is no URL to hand out
                "keys": {k: v for k, v in self.keys.items() if k != "player"}
                        if role == "admin" else {},
                "checkin_code": self.checkin_code() if role in ("admin", "door") else "",
                "telegram": (self.telegram.admin_state()
                             if role == "admin" and self.telegram
                             else {"on": bool(self._tg_name()),
                                   "username": self._tg_name()}),
                "sim": self.sim_state() if role == "admin" else None,
                "archive": {"first_seq": self.first_seq,
                            "last_seq": s.seq} if self.is_archive else None,
            }

    # ----------------------------------------------------------- write side

    def act(self, role, op, p, actor=None):
        s = self.store
        need = OP_LEVEL.get(op)
        if need is None:
            raise KeyError(f"unknown action {op!r}")
        if not (ROLES[role] >= need or (role == "door" and op in DOOR_OPS)):
            raise PermissionError(f"{role} cannot {op}")
        if op in UNLOCKED:
            # talks to Telegram, which can take seconds; the tables must
            # not wait for it
            return getattr(self, "op_" + op)(p) or {}
        with s.lock:
            fn = getattr(self, "op_" + op)
            # Everything the op writes is theirs; what the dispatcher does
            # afterwards on its own account is the system's.
            s.actor = actor or ("telegram" if role == "system" else role)
            try:
                out = fn(p)
                self._relabel()
                # a place this freed goes to whoever waits for it, as the
                # system's doing rather than the caller's
                s.actor = "system"
                if self._promote():
                    self._relabel()
                dispatch.tick(s)
            finally:
                s.actor = "system"
        # after the lock: the tables must not wait while it is written out
        if op == "create_event" and p.get("announce"):
            out.update(self._announce_created(p))
        return out or {}

    # players & entrants
    def _resolve_cup(self, cup_id):
        """The cup somebody is being admitted to. Every way in goes through
        here, because "which cup" is the one thing the pool needs to know.

        Named, it must exist. Unnamed, it is only guessable when there is
        exactly one; with several, guessing puts somebody in the wrong
        tournament without a word, so it is an error instead. An event with
        no cups at all is the old kind of evening, and stays cupless."""
        s = self.store
        if cup_id:
            if cup_id not in s.cups:
                raise ValueError("no such cup")
            return s.cups[cup_id]
        if len(s.cups) == 1:
            return s.cups[s.cup_order[0]]
        if s.cups:
            raise ValueError("which cup is this for?")
        return None

    def op_add_player(self, p):
        s = self.store
        cup = self._resolve_cup(p.get("cup_id"))
        if p.get("solo", True):
            self._need_room(cup)
        try:
            person, name = self._identity(" ".join(p["name"].split()), cup, "a",
                                          same_as=self._same_as(p, "a"),
                                          other=self._other(p, "a"))
        except Ask as a:
            return a.data
        pid = self._make_player(name, float(p.get("strength", 5)), person)
        if p.get("solo", True):
            eid = s.new_id("E", s.entrants)
            s.append("entrant_add", {"id": eid, "name": s.players[pid].name,
                                     "player_ids": [pid],
                                     "cup_id": cup.id if cup else ""})
        return {"player_id": pid}

    def op_update_player(self, p):
        s = self.store
        pl = s.players.get(p.get("id"))
        name = " ".join(str(p.get("name") or "").split())
        if pl and name and s.name_key(name) != s.name_key(s.full_name(pl)):
            # A rename is either a typo being fixed or a substitution —
            # somebody else stepping into the team when a partner drops out,
            # which is the fastest way to do it and therefore the way it
            # will get done. Renaming the club record is right for the first
            # and quietly wrong for the second: it rewrites a real member's
            # identity, and their strength, because a roster line changed.
            # So the new name is decided like an admission: whoever it is
            # tonight, or the directory's, or somebody new.
            p = dict(p, name=name)
            others = [q for q in s.players_of(pl.person_id) if q.id != pl.id]
            scope = p.pop("scope", None)
            if others and scope not in ("everywhere", "here"):
                # the same person plays in another cup: is this the name
                # being fixed, or somebody else taking this one place?
                return {"ask": "rename_scope", "name": s.full_name(pl), "new_name": name,
                        "cups": self._cups_of(pl.person_id)}
            if others and scope == "everywhere":
                clash = self._tonight_named(name, skip=pl.person_id)
                if clash:
                    raise ValueError(f"{name} is somebody else tonight — "
                                     f"pick a name that tells them apart")
                strength = p.get("strength")
                for q in [pl] + others:
                    s.append("player_update", {"id": q.id, "full": name})
                s.append("person_update", {"id": pl.person_id, "name": name})
                rest = {k: v for k, v in p.items() if k not in ("name", "person_id", "other")}
                if len(rest) > 1:
                    s.append("player_update", rest)
                if strength is not None:
                    self._remember_strength(pl, strength)
                return {}
            cup = self._cup_of_player(pl)
            try:
                person, name = self._identity(
                    name, cup, "a", same_as=self._same_as(p, "a"),
                    skip_eid=None, skip_pid=pl.id, other=self._other(p, "a"))
            except Ask as a:
                return a.data
            p.pop("same_as", None)
            p.pop("other", None)
            p.pop("name", None)
            p["full"] = name
            if person is None:
                person = self._person_for(name, p.get("strength", pl.strength)).id
            p["person_id"] = person
        else:
            p = {k: v for k, v in p.items() if k not in ("same_as", "scope", "other", "name")}
        s.append("player_update", p)
        pl = s.players.get(p.get("id"))
        if pl and "strength" in p:
            self._remember_strength(pl, p["strength"])

    def _remember_strength(self, pl, strength):
        s = self.store
        if pl.person_id and pl.person_id in s.people:
            # the whole point of the directory: tonight's tuning is next
            # month's starting point
            s.append("person_update", {"id": pl.person_id,
                                       "strength": float(strength),
                                       "last_seen": s.event.get("id", "")})

    def op_add_team(self, p):
        s = self.store
        cup = self._resolve_cup(p.get("cup_id"))
        self._need_room(cup)
        try:
            slots = self._identities(
                [(" ".join(str(n).split()), {}, self._same_as(p, k))
                 for k, (n, _) in zip("ab", p["members"])], cup, p)
        except Ask as a:
            return a.data
        pids = [self._make_player(name, float(strength), person)
                for (person, name), (_, strength) in zip(slots, p["members"])]
        eid = s.new_id("E", s.entrants)
        label = p.get("name") or " / ".join(s.players[q].name for q in pids)
        s.append("entrant_add", {"id": eid, "name": label, "player_ids": pids,
                                 "cup_id": cup.id if cup else ""})
        return {"entrant_id": eid}

    def op_update_entrant(self, p):
        if p.get("cup_id"):
            cup = self._resolve_cup(p["cup_id"])
            e = self.store.entrants.get(p.get("id") or "")
            if e and e.cup_id != cup.id:
                self._need_room(cup)
        self.store.append("entrant_update", p)

    def op_withdraw(self, p):
        """Take somebody out of the event, or put them back.

        Sitting out says "not this one"; this says "gone". The difference
        matters to everything downstream: a rested entrant still owes their
        fixtures and the draw waits for them, while a withdrawn one owes
        nothing — every fixture they had is settled as a walkover to whoever
        was waiting on them, which frees the table they were seated at, lets
        the round close and lets the bracket resolve (see
        dispatch.resolve_walkovers, which runs on the very next tick).

        Nothing is deleted. The matches they played stay in the log and keep
        counting for the people who played them, which is what you want —
        an opponent's evening should not change because somebody else left.
        Reversible: put them back and they return to the pool."""
        s = self.store
        e = s.entrants.get(p.get("entrant_id") or "")
        if not e:
            raise ValueError("no such entrant")
        want_out = bool(p.get("withdrawn", True))
        if p.get("everywhere"):
            return self._withdraw_everywhere(e, p.get("person_id"), want_out)
        if want_out == (not e.active):
            return {"entrant_id": e.id, "withdrawn": want_out, "walkovers": 0}
        cup = s.cups.get(e.cup_id)
        if not want_out and p.get("queue") and cup and not self._cup_open(cup):
            return self._rejoin_list(e, cup)
        owed = [m for m in s.matches.values()
                if m.status in ("pending", "live") and m.is_filled()
                and e.id in (m.entrant_a, m.entrant_b)] if want_out else []
        freed = sorted({m.table for m in owed if m.status == "live" and m.table})
        s.append("entrant_update", {"id": e.id, "active": not want_out})
        return {"entrant_id": e.id, "name": e.name, "withdrawn": want_out,
                "walkovers": len(owed), "freed_tables": freed}

    def _rejoin_list(self, e, cup):
        """Back from going home to a cup that filled up meanwhile: the back
        of the live list, with the entry they had, so tonight's results stay
        theirs. Their place went to somebody who was waiting for it."""
        s = self.store
        have = next((r for r in s.waiting_list(cup.id, "waitlist")
                     if r.rejoin and r.entrant_id == e.id), None)
        if have:
            return {"entrant_id": e.id, "withdrawn": True, "waitlist": self.wait_place(have)}
        ps = [s.players[q] for q in e.player_ids if q in s.players]
        rid = s.new_id("R", s.registrations)
        s.append("registration_add", {
            "id": rid, "cup_id": cup.id, "kind": "pair" if len(ps) == 2 else "single",
            "name": s.full_name(ps[0]) if ps else e.name,
            "partner_name": s.full_name(ps[1]) if len(ps) == 2 else "",
            "team_name": e.name if len(ps) == 2 else "",
            "status": "waitlist", "present": True, "rejoin": True, "entrant_id": e.id,
            "person_id": ps[0].person_id if ps else None,
            "partner_person_id": ps[1].person_id if len(ps) == 2 else None,
            "distinct": True, "ts": time.time()})
        r = s.registrations[rid]
        return {"entrant_id": e.id, "withdrawn": True, "waitlist": self.wait_place(r)}

    def waiting_for(self, person_id):
        """This person's entries waiting tonight: on a live waiting list
        (where, in which cup, and whether the draw has started without them),
        or checked in alone and waiting for a partner."""
        s = self.store
        out = []
        for i in s.registration_order:
            r = s.registrations.get(i)
            if not r or person_id not in (r.person_id, r.partner_person_id):
                continue
            cup = s.cups.get(r.cup_id)
            if r.status == "waitlist":
                out.append({"id": r.id, "cup": cup.name if cup else "", "cup_id": r.cup_id,
                            "place": self.wait_place(r), "kind": r.kind, "desk": r.desk,
                            "closed": self._checkin_closed(cup)})
            elif r.status == "pending" and r.present and r.kind == "seeking" and not r.matched_with:
                out.append({"id": r.id, "cup": cup.name if cup else "", "cup_id": r.cup_id,
                            "place": 0, "kind": "partner", "desk": False, "closed": ""})
        return out

    def op_leave_list(self, p):
        """Off a waiting list: from the phone of somebody on it."""
        s = self.store
        r = s.registrations.get(p.get("id") or "")
        if not r or p.get("person_id") not in (r.person_id, r.partner_person_id):
            raise PermissionError("only they can change that")
        if r.status not in s.LISTS and not (r.status == "pending" and r.present):
            return {}
        s.append("registration_update", {"id": r.id, "status": "cancelled"})
        return {}

    def _withdraw_everywhere(self, e, person_id, want_out):
        """Gone home from every cup, not just this one. For a pair it has to
        say which of the two left: the other may still be playing singles."""
        s = self.store
        persons = {s.players[q].person_id for q in e.player_ids
                   if q in s.players and s.players[q].person_id}
        if person_id:
            if person_id not in persons:
                raise ValueError("they are not in this entry")
        elif len(persons) == 1:
            person_id = next(iter(persons))
        else:
            raise ValueError("which of the two has gone home?")
        out = {"entrant_ids": [], "walkovers": 0, "freed_tables": [],
               "withdrawn": want_out}
        for x in s.entries_of(person_id, active=False):
            if want_out != x.active:
                continue
            r = self.op_withdraw({"entrant_id": x.id, "withdrawn": want_out})
            out["entrant_ids"].append(x.id)
            out["walkovers"] += r.get("walkovers", 0)
            out["freed_tables"] += r.get("freed_tables", [])
        out["freed_tables"] = sorted(set(out["freed_tables"]))
        return out

    def op_set_resting(self, p):
        """Sit somebody out, or bring them back. The queue itself is never
        edited by hand any more — it is whoever in the cup's pool is free
        and not resting."""
        if p["entrant_id"] not in self.store.entrants:
            raise ValueError("no such entrant")
        self.store.append("rest_set", {"entrant_id": p["entrant_id"],
                                       "resting": bool(p.get("resting", True))})

    def op_set_table(self, p):
        self.store.append("table_set", p)

    def op_remove_table(self, p):
        """Refuse while a match is on it.

        Removing the table under a live match left the match with no table
        and no status but "pending" — invisible on every screen, scoreable
        from nowhere, and in a draw that pairs on demand, one that nothing
        would ever pick up again. In a paced Swiss that also meant the cut
        to the knockout never came, because it waits for nothing to be
        outstanding. Put it back or score it first; both take one click."""
        s = self.store
        n = int(p["number"])
        t = s.tables.get(n)
        m = s.matches.get(t.match_id) if t and t.match_id else None
        if m and m.status == "live":
            # the match on it finishes first (round 2): the table takes no
            # new match, and goes the moment this one is over
            s.append("table_set", {"number": n, "paused": True, "closing": True})
            return {"closing": True}
        s.append("table_remove", p)
        return {}

    def op_lend_table(self, p):
        """Open a reserved table to any cup for its next match only.

        The reservation is untouched; the dispatcher seats whoever is waiting
        and the loan is spent with that match, so the owner has it back."""
        n = int(p["number"])
        t = self.store.tables.get(n)
        if not t:
            raise ValueError("no such table")
        self.store.append("table_set", {"number": n, "loan": True})

    def op_share_tables(self, p):
        """Every table back into the shared pool.

        Shared and split are not a stored setting — they are read off the
        tables themselves. No table tagged means shared, any table tagged
        means split. One source of truth, so the mode can never disagree
        with what the tables actually say."""
        for n in sorted(self.store.tables):
            self.store.append("table_set", {"number": n, "cup_id": ""})

    def op_split_tables(self, p):
        """Reserve tables for cups in one go: {"assignments": {"1": "C1"}}.
        A table left out of the mapping goes back to shared."""
        s = self.store
        given = {int(k): (v or "") for k, v in (p.get("assignments") or {}).items()}
        for cid in given.values():
            if cid and cid not in s.cups:
                raise ValueError("unknown cup")
        for n in sorted(s.tables):
            s.append("table_set", {"number": n, "cup_id": given.get(n, "")})

    # formats
    def op_add_format(self, p):
        s = self.store
        fid = s.new_id("F", s.formats)
        cfg = dict(p.get("config", {}))
        cfg["entrant_ids"] = list(p.get("entrant_ids", []))
        if cfg.get("cup_id") in s.cups:
            cfg["entrant_ids"] = []          # a cup's draw is its pool, see dispatch
        s.append("format_add", {"id": fid, "kind": p["kind"],
                                "name": p.get("name") or "", "config": cfg})
        return {"format_id": fid}

    def op_update_format(self, p):
        p = dict(p)
        f = self.store.formats.get(p.get("id"))
        if f and self.store.cup_of_format(f):
            p.pop("entrant_ids", None)       # the pool decides, not the form
        before = dict(f.config) if f else {}
        self.store.append("format_update", p)
        if f and "config" in p:
            f.settings_changed(self.store, before)
        # a new Best-of applies to the matches already drawn but not played.
        # Checked against the matches, not the old setting, so saving the
        # form again also catches ones drawn before this existed
        if f and "scoring" in (p.get("config") or {}):
            sc = f.scoring()
            ko_own = bool(f.config.get("ko_scoring"))
            if any(m.format_id == f.id and m.status in ("pending", "live")
                   and not m.games and m.scoring != sc
                   and not (ko_own and m.meta.get("phase") == "ko")
                   for m in self.store.matches.values()):
                self.store.append("format_rescore", {"id": f.id,
                                                     "scoring": sc.to_dict()})

    def op_start_format(self, p):
        s = self.store
        f = s.formats[p["id"]]
        if f.status == "running":
            return
        dispatch.sync_pools(s)               # start on the pool as it is now
        if "entrant_ids" in p and not s.cup_of_format(f):
            f.entrant_ids = list(p["entrant_ids"])
            s.append("format_update", {"id": f.id, "entrant_ids": f.entrant_ids})
        f.start(s)
        s.append("format_update", {"id": f.id, "status": "running",
                                   "phase": f.phase})

    def op_remove_format(self, p):
        self.store.append("format_remove", p)

    def op_reset_format(self, p):
        self.store.append("format_reset", p)

    def op_open_cut_ko(self, p):
        """Open play: the admin's cut to a knockout (round 2). `size` teams by
        wins; `rest` is "free" (the others play on for fun on spare tables)
        or "done". Nobody new is paired from now; what is on a table
        finishes and counts, then the bracket is drawn (formats.OpenPlay)."""
        s = self.store
        f = s.formats.get(p.get("id") or "")
        if not f or f.kind != "open_play" or f.status != "running":
            raise ValueError("Only a running open-play draw can be cut to a knockout.")
        if f.mode() == "scramble":
            raise ValueError("Scramble doubles have no fixed teams to put in a bracket.")
        if f.phase in ("closing", "ko"):
            raise ValueError("This draw has already been cut.")
        teams = [e for e in f.entrant_ids if not s.withdrawn(e)]
        size = int(p.get("size") or 0)
        if size < 2 or size > len(teams):
            raise ValueError(f"Pick between 2 and {len(teams)} teams.")
        rest = p.get("rest") if p.get("rest") in ("free", "done") else None
        if not rest:
            raise ValueError("Say what the others do: free play or done.")
        f.cut_to_ko(s, size, rest)
        dispatch.tick(s)
        return {"phase": f.phase}

    def op_swiss_cut_ko(self, p):
        s = self.store
        f = s.formats[p["id"]]
        f.cut_to_ko(s)

    # cups
    def op_add_cup(self, p):
        s = self.store
        cid = s.new_id("C", s.cups)
        s.append("cup_add", {"id": cid, "name": p.get("name") or "Cup"})
        return {"cup_id": cid}

    @staticmethod
    def _max_entrants(v):
        """A cup's limit as the forms send it: blank or 0 is no limit."""
        try:
            n = int(v) if v not in (None, "") else 0
        except (TypeError, ValueError):
            n = -1
        if n < 0:
            raise ValueError("max entrants should be a whole number, or blank for no limit")
        return n

    def _need_room(self, cup, seeking=False):
        """The console's and the door's way of hearing a cup is full: they
        can do something about it, so say what."""
        if cup and not self.store.cup_has_room(cup, seeking):
            raise ValueError(f"{cup.name} is full at {cup.max_entrants} — take "
                             "somebody off, or raise its limit in Setup")

    def full_notice(self, cup):
        """What somebody signing up hears when a cup is full, with how the
        other cups taking entries stand — those that have a limit to stand
        against. The one place the public side is told a count."""
        s = self.store
        others = [f"{c.name} {s.cup_taken(c.id)} von {c.max_entrants} belegt"
                  for c in (s.cups[i] for i in s.cup_order if i in s.cups)
                  if c.id != cup.id and c.max_entrants and c.registration == "open"]
        return f"{cup.name} ist leider bereits voll belegt." + (
            f" Andere Cups: {', '.join(others)}." if others else "")

    # ------------------------------------------------- the waiting lists
    #
    # docs/plan-door-challenge-friction.md 1b. Nobody gets into a cup's
    # pool without being in the hall: a full cup puts an entry from home on
    # the pre list (prewait), which before the doors can only move up to an
    # ordinary entry still to check in, and somebody in the hall on the live
    # list (waitlist), which is the only way in once the doors are open.
    # Neither holds a place (Store.cup_taken counts pending and the pool).
    # Moving up is derived, like the queue: `_promote` runs after every
    # action and on the sweeper, and writes ordinary events, so undo and the
    # log work as for everything else.

    def _cup_open(self, cup, seeking=False):
        """Whether one more entry goes straight in: a place, and nobody on
        the list that is moving now waiting ahead of it."""
        s = self.store
        if not cup:
            return True
        return s.cup_has_room(cup, seeking) and not s.waiting_list(cup.id, s.live_list_open())

    def wait_place(self, r):
        """Where an entry stands on its list, from 1."""
        s = self.store
        lst = s.waiting_list(r.cup_id, r.status)
        return next((i for i, x in enumerate(lst, 1) if x.id == r.id), 0)

    def _seekers_fit(self, cup, k):
        """Whether k more seekers, as pending entries, fit under the limit."""
        s = self.store
        if not cup.max_entrants:
            return True
        regs = s.regs_for_cup(cup.id)
        seekers = sum(r.kind == "seeking" for r in regs) + k
        taken = (sum(1 for e in s.entrants.values() if e.cup_id == cup.id and e.active)
                 + sum(r.kind != "seeking" for r in regs) + seekers // 2)
        return taken <= cup.max_entrants

    def _lone_seeker(self, cup, present=False):
        """A pending seeker in this cup nobody is matched with yet."""
        return next((r for r in self.store.regs_for_cup(cup.id)
                     if r.kind == "seeking" and not r.matched_with
                     and (r.present or not present)), None)

    def _promote(self):
        """Move the waiting lists up as far as places allow, and lapse the
        entries made ahead that did not come by their cup's hold time. Never
        lets an error out: a stuck list is the desk's to see, a failed action
        on the night would stop everybody."""
        s = self.store
        moved = False
        for cid in list(s.cup_order):
            cup = s.cups.get(cid)
            if not cup:
                continue
            try:
                moved = self._lapse(cup) or moved
                moved = self._break_limit(cup) or moved
                moved = self._move_up(cup) or moved
            except Exception:
                import traceback
                traceback.print_exc()
        return moved

    # A break while somebody in the hall waits for a place in a full cup
    # (round 2): ten minutes, counted from whichever came later — the break
    # or somebody joining the waiting list. Then the place goes to the
    # list; the team keeps its results and goes to the back of the list
    # when it says it is back. Warned two minutes ahead (push.py, phone).
    BREAK_LIMIT = 10 * 60
    BREAK_WARN = 2 * 60

    def _list_waiting_since(self, cup):
        """Since when somebody has been on this cup's live waiting list in
        the hall, while the cup is full. None when nobody is waiting. Kept
        in memory: after a restart the clock starts again — on the lenient
        side."""
        s = self.store
        if not hasattr(self, "_list_seen"):
            self._list_seen = {}
        waiting = s.live_list_open() == "waitlist" and s.waiting_list(cup.id, "waitlist") \
            and not s.cup_has_room(cup)
        if not waiting:
            self._list_seen.pop(cup.id, None)
            return None
        return self._list_seen.setdefault(cup.id, s.clock())

    def break_deadline(self, e):
        """When this entrant's break costs them their place, or None."""
        s = self.store
        cup = s.cups.get(e.cup_id) if e else None
        if not cup or not e.active or e.id not in s.opted_out or e.id not in s.rest_since:
            return None
        if self.entrant_status(e) == "playing":
            return None                  # a break after this match: not yet
        since = self._list_waiting_since(cup)
        if since is None:
            return None
        # a break asked for at the table begins when that match is over
        last = max([m.done_ts or 0 for m in s.matches.values() if m.status == "done"
                    and e.id in (m.entrant_a, m.entrant_b)] or [0])
        return max(s.rest_since[e.id], since, last) + self.BREAK_LIMIT

    def _break_limit(self, cup):
        s = self.store
        if not s.shows_console():
            return False
        now = s.clock()
        gone = False
        for e in list(s.entrants.values()):
            if e.cup_id != cup.id:
                continue
            d = self.break_deadline(e)
            if d is not None and now >= d:
                s.append("entrant_update", {"id": e.id, "active": False, "why": "break"})
                gone = True
        return gone

    def _lapse(self, cup, now=None, force=False):
        """Entries made ahead that never came stop holding their place: at
        the cup's hold time, or when the desk says so (`force`). Somebody in
        the hall already — a lone seeker waiting for a partner — never."""
        s = self.store
        if not s.shows_console():
            return False
        if not force:
            due = s.hold_ts(cup)
            if due is None or (now or s.clock()) < due:
                return False
        gone = [r for r in s.regs_for_cup(cup.id) if not r.present]
        for r in gone:
            s.append("registration_update", {"id": r.id, "status": "lapsed"})
        return bool(gone)

    def _move_up(self, cup):
        s = self.store
        lst = s.live_list_open()
        live = lst == "waitlist"
        if live:
            f = s.formats.get(cup.format_id or "")
            if f and f.status != "setup" and not f.takes_new_entrants():
                return False          # the draw has started without them
        moved = False
        for _ in range(64):
            queue = [r for r in s.waiting_list(cup.id, lst) if not r.desk]
            step = None
            for i, r in enumerate(queue):
                if r.kind == "seeking":
                    # a lone seeker moves up only with a partner to play
                    # with; until then the line goes past them, and they
                    # keep their place at its head
                    mate = self._lone_seeker(cup, present=live)
                    if mate and self._seekers_fit(cup, 1):
                        step = ([r], mate)
                        break
                    other = next((x for x in queue[i + 1:] if x.kind == "seeking"), None)
                    if other and self._seekers_fit(cup, 2):
                        step = ([r, other], None)
                        break
                    continue
                if s.cup_has_room(cup):
                    step = ([r], None)
                    break
            if not step:
                break
            self._step_up(cup, step[0], step[1], live)
            moved = True
        return moved

    def _step_up(self, cup, regs, mate, live):
        """Move these up: one entry, or two seekers who become a team (or
        one seeker and `mate`, a lone seeker already holding a half place)."""
        s = self.store
        if not live:
            for r in regs:
                s.append("registration_update", {"id": r.id, "status": "pending",
                                                 "promoted": True})
            self._match_seekers(cup.id)
            return
        r = regs[0]
        if r.rejoin:
            e = s.entrants.get(r.entrant_id or "")
            if e and not e.active:
                s.append("entrant_update", {"id": e.id, "active": True})
            s.append("registration_update", {"id": r.id, "status": "confirmed",
                                             "promoted": True})
            return
        for x in regs:
            s.append("registration_update", {"id": x.id, "status": "pending",
                                             "present": True, "promoted": True})
        if r.kind == "seeking":
            # matched with exactly the partner who is here, never with an
            # entry from home that has not come in yet
            other = mate or regs[1]
            s.append("registration_update", {"id": r.id, "matched_with": other.id})
            s.append("registration_update", {"id": other.id, "matched_with": r.id})
        r = s.registrations[r.id]
        try:
            out = self.op_admit({"registration_id": r.id,
                                 "person_id": r.person_id,
                                 "partner_person_id": r.partner_person_id})
        except ValueError:
            out = {}
        if "entrant_id" in out:
            return
        # only the desk can say who they are now: back where they stood,
        # and the line goes on without them
        for x in [r] + ([s.registrations[r.matched_with]] if r.matched_with else []):
            if x.status == "pending":
                s.append("registration_update", {"id": x.id, "status": "waitlist",
                                                 "desk": True})

    def _identify_waiting(self, reg):
        """Who somebody joining the live list is, settled while they stand
        at the door holding the phone (rather than when a place frees, when
        nobody is there to answer): a person in the club directory for each
        name, which is what their phone's key and their calls hang on.
        Raises Ask when only the desk can say, and the entry waits for it."""
        s = self.store
        cup = s.cups.get(reg.cup_id)
        want = [(reg.name, {"tg": [reg.tg_id], "person": [reg.person_id],
                            "holder": [reg.holder]}, None)]
        if reg.kind == "pair":
            want.append((reg.partner_name, {"tg": [reg.partner_tg_id],
                                            "person": [reg.partner_person_id],
                                            "partner_holder": [reg.partner_holder]}, None))
        slots = self._identities(want, cup)
        ids = []
        for person, name in slots:
            who = s.people.get(person) if person else s.person_by_name(name)
            if who is None:
                pid = s.new_id("N", s.people)
                s.append("person_add", {"id": pid, "name": name, "strength": float(reg.strength)})
                who = s.people[pid]
            ids.append(who.id)
        upd = {"id": reg.id, "person_id": ids[0]}
        if len(ids) == 2:
            upd["partner_person_id"] = ids[1]
        s.append("registration_update", upd)
        return ids[0]

    def _to_live_list(self, reg, requeue=False):
        """Somebody in the hall joins the live list with this entry: from
        the pre list keeping their place, from anywhere else at the back.
        Returns the person their phone acts as, or None when the desk has
        to say who they are first."""
        s = self.store
        upd = {"id": reg.id, "status": "waitlist", "present": True}
        if requeue:
            upd["requeue"] = True
        s.append("registration_update", upd)
        if reg.person_id and (reg.kind != "pair" or reg.partner_person_id):
            return reg.person_id
        try:
            return self._identify_waiting(reg)
        except (Ask, ValueError):
            s.append("registration_update", {"id": reg.id, "desk": True})
            return None

    def op_to_waitlist(self, p):
        """The desk putting somebody standing in front of it on the live
        list: an entry from home (from the pre list keeping its place,
        lapsed at the back), or a walk-in, written as one."""
        s = self.store
        reg = s.registrations.get(p.get("registration_id") or "")
        if not reg:
            cup = self._resolve_cup(p.get("cup_id"))
            if not cup:
                raise ValueError("which cup?")
            kind = p.get("kind") if cup.entry == "pair" else "single"
            out = self._take_registration(cup, dict(p, kind=kind, distinct=True), full_to="waitlist")
            reg = s.registrations[out["registration_id"]]
            if reg.status != "waitlist":
                # there was a place after all: written as a pending entry,
                # which the desk then lets in as it would anyone
                return {"registration_id": reg.id, "status": reg.status}
        if reg.status in ("confirmed",):
            raise ValueError("that one is already in")
        if reg.status != "waitlist":
            self._to_live_list(reg, requeue=reg.status not in ("prewait", "pending"))
        elif not reg.person_id:
            self._to_live_list(reg)
        self._promote()                 # a place may be free for them right now
        reg = s.registrations[reg.id]
        return {"registration_id": reg.id, "status": reg.status,
                "place": self.wait_place(reg), "desk": reg.desk}

    def op_take_in(self, p):
        """The desk's Reinnehmen: somebody on a waiting list, in now, over
        the limit and ahead of the line if need be — the organiser's call.
        A team that came back from going home gets the entry it had."""
        s = self.store
        reg = s.registrations.get(p.get("registration_id") or "")
        if not reg or reg.status not in s.LISTS + ("lapsed",):
            raise ValueError("that entry is not on a waiting list")
        if reg.rejoin:
            e = s.entrants.get(reg.entrant_id or "")
            if e and not e.active:
                s.append("entrant_update", {"id": e.id, "active": True})
            s.append("registration_update", {"id": reg.id, "status": "confirmed"})
            return {"entrant_id": reg.entrant_id, "cup": s.cups[reg.cup_id].name
                    if reg.cup_id in s.cups else "", "where": "entered", "why": ""}
        # straight from the list: if the desk is asked who somebody is and
        # walks away from the question, nothing has moved
        return self.op_admit({"registration_id": reg.id, "force": True,
                              "person_id": reg.person_id,
                              "partner_person_id": reg.partner_person_id,
                              **{k: p[k] for k in ("same_as", "other", "name", "partner_name")
                                 if k in p}})

    # --------------------------------------------------------- Fordern
    #
    # docs/plan-door-challenge-friction.md 2: in open play, "we want to play
    # them next". A challenge fixes the opponent, never the place in the line
    # (formats.OpenPlay.propose). Off unless the cup says so; one active
    # challenge per entry, either way round; not the opponent you just
    # played; an unanswered one is a no after ten minutes.

    def _challenge_draw(self, eid):
        """The running open-play draw (pairs or singles) this entry plays in
        and whose cup takes challenges, or None."""
        s = self.store
        e = s.entrants.get(eid or "")
        cup = s.cups.get(e.cup_id) if e else None
        f = s.formats.get(cup.format_id or "") if cup else None
        if not (e and e.active and f and f.kind == "open_play" and f.status == "running"
                and f.mode() != "scramble" and eid in f.entrant_ids
                and s.cup_rule(cup.id, "challenges")):
            return None
        return f

    def _last_opponent(self, eid, fid):
        s = self.store
        done = [m for m in s.matches.values() if m.format_id == fid and m.status == "done"
                and eid in (m.entrant_a, m.entrant_b) and not m.meta.get("walkover")]
        if not done:
            return None
        m = max(done, key=lambda m: m.done_ts or 0)
        return m.entrant_b if m.entrant_a == eid else m.entrant_a

    def _now_opponent(self, eid, fid):
        """Who this entry is on a table with, or already drawn against, now."""
        for m in self.store.matches.values():
            if (m.format_id == fid and m.status in ("pending", "live") and m.is_filled()
                    and eid in (m.entrant_a, m.entrant_b)):
                return m.entrant_b if m.entrant_a == eid else m.entrant_a
        return None

    def _challenge_busy(self, eid, fid):
        return any(eid in (c["from"], c["to"]) for c in self.store.active_challenges(fid))

    def _shown_next(self, fid):
        """The two sides shown as the next match in this draw — on the wall
        and on their phones, from the board itself. A pairing people have
        seen is a promise: neither side is challenged away from it, nor
        challenges anybody else, until it is played."""
        s = self.store
        cid = s.cup_key(s.formats.get(fid))
        if not cid:
            return set()
        row = next((r for r in board.cup_board_cached(s, cid, self)["up"]
                    if r["kind"] == "pairing" and not r.get("challenge")
                    and len(r["entrants"]) == 2), None)
        return set(row["entrants"]) if row else set()

    def challenge_targets(self, eid):
        """Who this entry may challenge right now, and why not, if nobody."""
        s = self.store
        f = self._challenge_draw(eid)
        if not f or self._challenge_busy(eid, f.id):
            return []
        nxt = self._shown_next(f.id)
        if eid in nxt:
            return []                 # up next: that match first
        # not the side they just played, nor the one they are playing now
        last = {self._last_opponent(eid, f.id), self._now_opponent(eid, f.id)} | nxt
        return [o for o in f.entrant_ids if o != eid and o not in last
                and s.entrants.get(o) and s.entrants[o].active
                and not self._challenge_busy(o, f.id)]

    def op_challenge(self, p):
        """`person_id` challenges entry `to` with their entry in the same draw."""
        s = self.store
        to = p.get("to") or ""
        mine = [e for e in play.entrants_of(s, p.get("person_id")) if e.active]
        f = self._challenge_draw(to)
        me = next((e for e in mine if f and e.id in f.entrant_ids), None)
        if not f or not me:
            raise ValueError("Fordern geht hier nicht.")
        if me.id == to:
            raise ValueError("Dich selbst kannst du nicht fordern.")
        if self._challenge_busy(me.id, f.id):
            raise ValueError("Ihr habt schon eine offene Forderung.")
        if self._challenge_busy(to, f.id):
            raise ValueError(f"{s.entrant_name(to)} hat schon eine offene Forderung.")
        if self._now_opponent(me.id, f.id) == to:
            raise ValueError("Gegen die spielt ihr gerade.")
        if self._last_opponent(me.id, f.id) == to:
            raise ValueError("Gegen die habt ihr gerade erst gespielt.")
        nxt = self._shown_next(f.id)
        if me.id in nxt:
            raise ValueError("Ihr seid als Nächstes dran — fordern geht nach diesem Spiel.")
        if to in nxt:
            raise ValueError(f"{s.entrant_name(to)} ist als Nächstes dran — fordern geht nach deren Spiel.")
        auto = bool(s.cup_rule(s.cup_of_format(f), "challenge_auto"))
        cid = s.append("challenge_open", {"from": me.id, "to": to, "format_id": f.id,
                                          "accepted": auto})
        return {"id": cid, "state": "accepted" if auto else "open", "to": s.entrant_name(to)}

    def op_challenge_answer(self, p):
        """Yes or no from the challenged side, or calling it off: the
        challenger while it is open, either side once accepted."""
        s = self.store
        c = s.challenges.get(int(p.get("id") or 0))
        if not c:
            raise ValueError("Diese Forderung gibt es nicht mehr.")
        mine = {e.id for e in play.entrants_of(s, p.get("person_id"))}
        st = s.challenge_state(c)
        if p.get("withdraw"):
            if st not in ("open", "accepted") or not (
                    c["from"] in mine or (st == "accepted" and c["to"] in mine)):
                raise ValueError("Das kannst du nicht zurückziehen.")
            s.append("challenge_answer", {"id": c["id"], "state": "withdrawn"})
            return {"state": "withdrawn"}
        if c["to"] not in mine:
            raise ValueError("Das ist nicht eure Forderung.")
        if st != "open":
            return {"state": st}
        if p.get("yes") and self._shown_next(c["format_id"]) & {c["from"], c["to"]}:
            # shown as the next match since it was sent: that one first
            raise ValueError("Eine der beiden Seiten ist inzwischen als Nächstes dran "
                             "— annehmen geht nach diesem Spiel.")
        s.append("challenge_answer", {"id": c["id"], "yes": bool(p.get("yes"))})
        return {"state": "accepted" if p.get("yes") else "declined",
                "by": s.entrant_name(c["from"])}

    def op_ref_challenge(self, p):
        """Fordern at the referee's table, for two teams who would rather
        not do it on their phones: both are standing there and both said
        yes, so it goes in accepted. If one of them already challenged the
        other and it is still waiting for an answer, this is that answer."""
        s = self.store
        a, b = p.get("from") or "", p.get("to") or ""
        f = self._challenge_draw(a)
        if not f or b not in f.entrant_ids or not self._challenge_draw(b):
            raise ValueError("These two can't challenge each other here.")
        if a == b:
            raise ValueError("Pick two different teams.")
        same = next((c for c in s.active_challenges(f.id)
                     if {c["from"], c["to"]} == {a, b}), None)
        if same:
            if s.challenge_state(same) == "open":
                up = self._shown_next(f.id) & {a, b}
                if up:
                    raise ValueError(f"{s.entrant_name(next(iter(up)))} are up next on the wall — "
                                     "challenge after that match.")
                s.append("challenge_answer", {"id": same["id"], "yes": True})
            return {"id": same["id"], "state": "accepted",
                    "from": s.entrant_name(same["from"]), "to": s.entrant_name(same["to"])}
        for x in (a, b):
            if self._challenge_busy(x, f.id):
                raise ValueError(f"{s.entrant_name(x)} already have a challenge — call that off first.")
        if self._now_opponent(a, f.id) == b:
            raise ValueError("They are playing each other right now.")
        if self._last_opponent(a, f.id) == b:
            raise ValueError("They just played each other.")
        up = self._shown_next(f.id) & {a, b}
        if up:
            raise ValueError(f"{s.entrant_name(next(iter(up)))} are up next on the wall — "
                             "challenge after that match.")
        cid = s.append("challenge_open", {"from": a, "to": b, "format_id": f.id,
                                          "accepted": True})
        return {"id": cid, "state": "accepted",
                "from": s.entrant_name(a), "to": s.entrant_name(b)}

    def op_ref_challenge_cancel(self, p):
        """The referee calling a challenge off, asked or agreed, for either side."""
        s = self.store
        c = s.challenges.get(int(p.get("id") or 0))
        if not c or s.challenge_state(c) not in ("open", "accepted"):
            raise ValueError("That challenge is no longer waiting.")
        s.append("challenge_answer", {"id": c["id"], "state": "withdrawn"})
        return {"state": "withdrawn"}

    def challenge_board(self):
        """For the console: per open-play draw that takes challenges, who is
        in it (with whom they last played, which they cannot challenge) and
        the challenges still to be answered or played."""
        s = self.store
        out = []
        for fid in s.format_order:
            f = s.formats.get(fid)
            cup = s.cups.get(s.cup_of_format(f)) if f else None
            if not (f and cup and f.kind == "open_play" and f.status == "running"
                    and f.mode() != "scramble" and s.cup_rule(cup.id, "challenges")):
                continue
            nxt = self._shown_next(fid)
            teams = [{"id": e, "name": s.entrant_name(e), "last": self._last_opponent(e, fid),
                      "now": self._now_opponent(e, fid), "next": e in nxt}
                     for e in f.entrant_ids if s.entrants.get(e) and s.entrants[e].active]
            active = []
            for c in s.active_challenges(fid):
                st = s.challenge_state(c)
                m = next((m for m in s.matches.values() if m.meta.get("challenge") == c["id"]
                          and m.status == "live"), None)
                active.append({"id": c["id"], "from": c["from"], "to": c["to"], "state": st,
                               "a": s.entrant_name(c["from"]), "b": s.entrant_name(c["to"]),
                               "table": m.table if m else None,
                               "expires": c["ts"] + s.CHALLENGE_TTL if st == "open" else None})
            out.append({"format_id": fid, "cup_id": cup.id, "teams": teams, "active": active})
        return out

    def challenge_view(self, person_id):
        """What a phone shows of challenges for this person: the one they
        are in, and who they could challenge, per open-play draw."""
        s = self.store
        out = []
        for e in play.entrants_of(s, person_id):
            f = self._challenge_draw(e.id)
            if not f:
                continue
            c = next((c for c in s.active_challenges(f.id) if e.id in (c["from"], c["to"])), None)
            cup = s.cups.get(e.cup_id)
            item = {"eid": e.id, "cup": cup.name if cup else "", "targets": [],
                    "mine": None}
            if c:
                st = s.challenge_state(c)
                other = c["to"] if c["from"] == e.id else c["from"]
                item["mine"] = {"id": c["id"], "state": st, "other": s.entrant_name(other),
                                "incoming": c["to"] == e.id,
                                "expires": c["ts"] + s.CHALLENGE_TTL if st == "open" else None}
            else:
                item["targets"] = [{"eid": o, "name": s.entrant_name(o)}
                                   for o in self.challenge_targets(e.id)]
                # the whole cup for the picker: who can't be picked stays in
                # place, greyed, with why (busy / now / last)
                busy = {x for c in s.active_challenges(f.id) for x in (c["from"], c["to"])}
                now, last = self._now_opponent(e.id, f.id), self._last_opponent(e.id, f.id)
                nxt = self._shown_next(f.id)
                # up next themselves: no picker, a line saying why
                item["next"] = e.id in nxt
                item["teams"] = [{"eid": o, "name": s.entrant_name(o),
                                  "why": "busy" if o in busy else "now" if o == now
                                  else "last" if o == last else "next" if o in nxt else ""}
                                 for o in f.entrant_ids
                                 if o != e.id and s.entrants.get(o) and s.entrants[o].active]
            out.append(item)
        return out

    def op_release_no_shows(self, p):
        """The desk's "Nicht Erschienene freigeben": every entry in this cup
        still expected and not in the hall lapses now, and the waiting list
        moves up into the places they held."""
        cup = self.store.cups.get(p.get("cup_id") or "")
        if not cup:
            raise ValueError("no such cup")
        n = len([r for r in self.store.regs_for_cup(cup.id) if not r.present])
        if not self.store.shows_console():
            raise ValueError("only once the doors are open")
        self._lapse(cup, force=True)
        return {"lapsed": n}

    def op_update_cup(self, p):
        if "self_checkin" in p:
            p = dict(p, self_checkin=p["self_checkin"] in (True, 1, "on", "true"))
        if "max_entrants" in p:
            p = dict(p, max_entrants=self._max_entrants(p["max_entrants"]))
        self.store.append("cup_update", self._rules(p))

    def op_remove_cup(self, p):
        self.store.append("cup_remove", p)

    def op_merge_cups(self, p):
        """Fold one cup into another at the last minute — two thin cups
        played as one. The pool is the cup's only list, so this only has to
        say "everyone in B is now in A": the draw picks them up on the next
        tick like any other admission. B's pending entries, and any tables
        reserved for B, go with them; B's own draws and B itself go.

        Only before B has started: once it has matches, its people have
        results in B's standings and there is nothing honest to carry over.
        A must still be able to take them, or they would land in a pool
        with no draw."""
        s = self.store
        src, dst = s.cups.get(p.get("from") or ""), s.cups.get(p.get("into") or "")
        if not src or not dst:
            raise ValueError("no such cup")
        if src.id == dst.id:
            raise ValueError("a cup cannot merge into itself")
        if (src.entry or "single") != (dst.entry or "single"):
            raise ValueError(f"{src.name} and {dst.name} take different entries "
                             "— one is singles, one is pairs")
        fs = lambda cid: [f for f in s.formats.values() if s.cup_of_format(f) == cid]
        if any(f.status != "setup" for f in fs(src.id)):
            raise ValueError(f"{src.name} has already started — reset its draw first")
        if any(f.status != "setup" and not f.takes_new_entrants() for f in fs(dst.id)):
            raise ValueError(f"{dst.name}'s draw has started and cannot take anybody new")

        for e in [e for e in s.entrants.values() if e.cup_id == src.id]:
            s.append("entrant_update", {"id": e.id, "cup_id": dst.id})
        for r in [r for r in s.registrations.values() if r.cup_id == src.id]:
            s.append("registration_update", {"id": r.id, "cup_id": dst.id})
        for n in sorted(s.tables):
            if s.tables[n].cup_id == src.id:
                s.append("table_set", {"number": n, "cup_id": dst.id})
        for f in fs(src.id):
            s.append("format_remove", {"id": f.id})
        if src.registration == "open" and dst.registration != "open":
            # whoever would have signed up for B can still sign up
            s.append("cup_update", {"id": dst.id, "registration": "open"})
        s.append("cup_remove", {"id": src.id})
        self._match_seekers(dst.id)      # two lone seekers may now be a team
        return {"into": dst.id}

    # queue — the console does not use these any more: who waits is worked
    # out from the pool (dispatch.sync_queues), and sitting out is
    # set_resting. They stay as the low-level way to force an entry.
    def op_join_queue(self, p):
        self.store.append("queue_join", {"entrant_id": p["entrant_id"],
                                         "format_id": p["format_id"]})

    def op_leave_queue(self, p):
        self.store.append("queue_leave", {"entrant_id": p["entrant_id"],
                                          "opt_out": p.get("opt_out", True)})

    # matches
    def op_report(self, p):
        s = self.store
        m = s.matches[p["match_id"]]
        games = play.canon([[int(a), int(b)] for a, b in p["games"]])
        winner = p.get("winner") or decide_winner(games, m.scoring)
        if not winner:
            raise ValueError("that score does not decide the match")
        involved = list(dict.fromkeys(
            (m.meta.get("queued") or []) + [x for x in (m.entrant_a, m.entrant_b) if x]))
        res = {"match_id": m.id, "games": games, "winner": winner}
        # a result written here settles any correction asked for on it
        for c in list(s.claims.values()):
            if c.get("fix") and c["match_id"] == m.id and c["state"] in ("open", "disputed") \
                    and p.get("how") != "corrected":
                s.append("claim_close", {"id": c["id"], "state": "settled", "force": True})
        if p.get("by") == "players":
            res["by"] = "players"          # the players entered it themselves
            if p.get("how"):
                res["how"] = p["how"]      # agreed, or counted after the wait
        s.append("match_result", res)
        # everyone is back in the queue by default — that is just what being
        # free means now. Unticking "back in queue" is sitting them out.
        if not p.get("requeue", True):
            for eid in involved:
                s.append("rest_set", {"entrant_id": eid, "resting": True})

    def op_void_match(self, p):
        s = self.store
        m = s.matches.get(p["match_id"])
        live = bool(m and m.status == "live")
        s.append("match_void", {"match_id": p["match_id"]})
        if live:
            self._to_front(m)

    def _to_front(self, m):
        """A match the organisers took off its table: through no fault of
        theirs, so both sides are next in their line (round 2)."""
        s = self.store
        f = s.formats.get(m.format_id)
        if not f or not f.uses_queue():
            return
        ids = [x for x in (m.meta.get("queued") or []) + [m.entrant_a, m.entrant_b] if x]
        if ids:
            s.append("queue_front", {"entrant_ids": list(dict.fromkeys(ids))})

    def op_put_back(self, p):
        """Free the table and put this match back in the queue.

        One button, because the two halves of it are never wanted apart: an
        organiser clicking this has two people standing at a table who are
        not going to play right now, and wants the table used.

        Unseating alone was not enough. For a scheduled fixture the
        dispatcher runs again in the same request and put the identical
        match straight back on the identical table, so the button looked
        broken — it is deferred now, which sends it behind the other
        fixtures and gives the table to the next one. For anything that
        pairs on demand there is no fixture to defer: the match was invented
        at the moment it was seated, so it is scrapped and its players go
        back to the queue they came out of."""
        s = self.store
        m = s.matches[p["match_id"]]
        f = s.formats.get(m.format_id)
        pair = {x for x in (m.entrant_a, m.entrant_b) if x}
        if m.status == "pending" and f:
            # already waiting (from the Up next list): no table to free, just
            # move it behind every other fixture in its draw's line
            line = [x for x in f.pending_fixtures(s) if x.id != m.id]
            back = max([int(x.meta.get("deferred", 0)) for x in line] + [int(m.meta.get("deferred", 0)) - 1]) + 1
            s.append("match_order", {"match_id": m.id, "deferred": back})
            dispatch.tick(s)
            return {"reseated": m.status == "live"}
        if f and not f.can_redispatch_pending():
            s.append("match_void", {"match_id": m.id})
            if p.get("front", True):
                self._to_front(m)
        else:
            s.append("match_defer", {"match_id": m.id})
        # Say what actually happened. When nobody else can use the table the
        # same two come straight back, and a toast claiming they went to the
        # back of the queue is a lie the organiser can see for themselves.
        dispatch.tick(s)
        seated = [s.matches[t.match_id] for t in s.tables.values() if t.match_id]
        return {"reseated": any(pair and pair == {x.entrant_a, x.entrant_b} - {None}
                                for x in seated)}

    def op_queue_front(self, p):
        """Seat now: move a waiting fixture to the front of its draw's line,
        so the next table that can take it goes to it. If a table is free for
        it right now, that is this instant: the dispatcher runs after every
        action, and the answer says where it went.

        Undo is the same op with `restore`, the place it had (which the first
        answer hands back as `was`)."""
        s = self.store
        m = s.matches[p["match_id"]]
        if m.status != "pending":
            raise ValueError("that match is not waiting any more")
        was = int(m.meta.get("deferred", 0))
        if "restore" in p:
            s.append("match_order", {"match_id": m.id, "deferred": int(p["restore"])})
            return {"was": was}
        f = s.formats.get(m.format_id)
        if not f:
            raise ValueError("that match belongs to no draw")
        line = [x for x in f.pending_fixtures(s) if x.id != m.id]
        front = min([int(x.meta.get("deferred", 0)) for x in line] + [0]) - 1
        s.append("match_order", {"match_id": m.id, "deferred": front})
        dispatch.tick(s)
        return {"was": was, "table": m.table if m.status == "live" else None}

    def op_queue_move(self, p):
        """Drag and drop on Up next: put a waiting fixture just before
        another one in its draw's line, or at the end of it (`before` left
        out). The line is written back as the same counter Seat now and Put
        back use, numbered below zero so nothing reads as put back, and only
        the matches whose number actually changes get an event.

        Undo is the same op with `restore`, the map of numbers the first
        answer hands back as `was`."""
        s = self.store
        if "restore" in p:
            for mid, d in (p["restore"] or {}).items():
                m = s.matches.get(mid)
                if m and m.status == "pending":
                    s.append("match_order", {"match_id": mid, "deferred": int(d)})
            dispatch.tick(s)
            return {}
        m = s.matches[p["match_id"]]
        if m.status != "pending":
            raise ValueError("that match is not waiting any more")
        f = s.formats.get(m.format_id)
        if not f:
            raise ValueError("that match belongs to no draw")
        line = [x for x in f.pending_fixtures(s) if x.id != m.id]
        before = p.get("before")
        if before:
            at = next((i for i, x in enumerate(line) if x.id == before), None)
            if at is None:
                raise ValueError("those two are not waiting in the same line")
        else:
            at = len(line)
        line.insert(at, m)
        was = {}
        for i, x in enumerate(line):
            d = i - len(line)
            old = int(x.meta.get("deferred", 0))
            if old != d:
                was[x.id] = old
                s.append("match_order", {"match_id": x.id, "deferred": d})
        dispatch.tick(s)
        return {"was": was, "table": m.table if m.status == "live" else None}

    def op_queue_to_front(self, p):
        """To front: somebody waiting in open play goes ahead of everyone
        else in their line, the way a team taken off a table does — so the
        next match made there is built around them. If a table is free that
        is this instant: the dispatcher runs straight after.

        Undo is the same op with `restore`, the number they had (the first
        answer hands it back as `was`)."""
        s = self.store
        eid = p["entrant_id"]
        q = next((x for x in s.queue if x.entrant_id == eid), None)
        if not q:
            raise ValueError("they are not waiting any more")
        if "restore" in p:
            s.append("queue_passes", {"entrant_id": eid, "passes": int(p["restore"])})
            dispatch.tick(s)
            return {}
        was = q.passes
        others = [x.passes for x in s.queue if x.format_id == q.format_id and x.entrant_id != eid]
        top = max(others + [s.FRONT - 1]) + 1
        if q.passes < top:
            s.append("queue_passes", {"entrant_id": eid, "passes": top})
        dispatch.tick(s)
        seated = next((m for m in s.matches.values() if m.status == "live"
                       and m.format_id == q.format_id and eid in (m.entrant_a, m.entrant_b, *(m.meta.get("queued") or []))), None)
        return {"was": was, "table": seated.table if seated else None}

    def op_reopen_match(self, p):
        """Undo a result. The match becomes unplayed again and anything it
        decided in later rounds is taken back with it."""
        self.store.append("match_reopen", {"match_id": p["match_id"]})

    def op_assign(self, p):
        s = self.store
        m = s.matches[p["match_id"]]
        n = int(p["table"])
        t = s.tables.get(n)
        if not t:
            raise ValueError(f"there is no table {n}")
        # Pausing a table says "send me no more work", not "this table is
        # out of use". Naming it in an assignment is the stronger, later
        # statement of the two, and a table with a match on it is not paused
        # in any sense the dispatcher cares about — so seat it and resume.
        if t.paused:
            s.append("table_set", {"number": n, "paused": False})
        if t.match_id and t.match_id != m.id:
            raise ValueError(f"table {n} is already playing")
        tcup = s.cup_of_table(t)
        if tcup is not None and tcup != s.cup_of_format(s.formats.get(m.format_id)):
            raise ValueError(f"table {n} is reserved for {s.cups[tcup].name}")
        s.append("match_assign", {"match_id": m.id, "table": n})

    def op_manual_result(self, p):
        """Record a result for a match that never went through the queue or
        a table — a walk-up game, or backfilling something that already
        happened. Creates the match and its result in one step."""
        s = self.store
        a, b = p.get("entrant_a"), p.get("entrant_b")
        if not a or not b or a == b:
            raise ValueError("pick two different entrants")
        if a not in s.entrants or b not in s.entrants:
            raise ValueError("unknown entrant")
        scoring = Scoring.from_dict(p.get("scoring"))
        games = [[int(x), int(y)] for x, y in p["games"]]
        winner = p.get("winner") or decide_winner(games, scoring)
        if not winner:
            raise ValueError("that score does not decide the match")
        mid = s.create_match(
            format_id=p.get("format_id") or "manual",
            entrant_a=a, entrant_b=b,
            label=p.get("label") or "Manual entry", meta={"phase": "manual"},
            scoring=scoring.to_dict())
        s.append("match_result", {"match_id": mid, "games": games, "winner": winner})
        return {"match_id": mid}

    def op_manual_match(self, p):
        s = self.store
        mid = s.create_match(
            format_id=p.get("format_id") or (s.format_order[0] if s.format_order else "manual"),
            entrant_a=p["entrant_a"], entrant_b=p["entrant_b"],
            label="Manual", meta={"phase": "manual"},
            scoring=Scoring.from_dict(p.get("scoring")).to_dict())
        if p.get("table"):
            s.append("match_assign", {"match_id": mid, "table": int(p["table"])})
        return {"match_id": mid}

    # the event itself
    @staticmethod
    def _rules(p):
        """What players may do for themselves, as the cup or the event
        stores it: a wait is whole minutes, at most an hour; None on a cup
        means back to the default."""
        p = dict(p)
        for k in ("score_auto_min", "void_after_min"):
            if p.get(k) is not None:
                p[k] = max(0, min(60, int(p[k] or 0)))
        if p.get("hold_min") is not None:          # after the start; 0 holds all evening
            p["hold_min"] = max(0, min(180, int(p["hold_min"] or 0)))
        for k in ("self_checkin", "player_scores"):
            if p.get(k) is not None:
                p[k] = p[k] in (True, 1, "on", "true", "1")
        for k in ("challenges", "challenge_auto"):
            if p.get(k) is not None:
                p[k] = p[k] in (True, 1, "on", "true", "1")
        return p

    def op_event_meta(self, p):
        programme.check(p.get("blurb"))
        self.store.append("event_meta", self._rules(p))

    # a player, for themselves (tt/play.py). Only the bot and /api/player
    # reach these, each having worked out whose they are
    def op_score_claim(self, p):
        return play.claim(self, p)

    def op_score_answer(self, p):
        return play.answer(self, p)

    def op_score_withdraw(self, p):
        return play.withdraw(self, p)

    def op_no_show(self, p):
        return play.no_show(self, p)

    def op_leave_now(self, p):
        return play.leave_now(self, p)

    def op_not_played(self, p):
        return play.not_played(self, p)

    def op_table_free(self, p):
        return play.table_free(self, p)

    def op_score_fix(self, p):
        return play.fix(self, p)

    def op_claim_dismiss(self, p):
        return play.dismiss(self, p)

    def op_event_text_preview(self, p):
        """What a text will look like, for the editor. Changes nothing, and
        the event it describes may not exist yet."""
        text = p.get("text") or ""
        doc = programme.parse(text)
        tg = self.telegram
        return {
            "parts": programme.parts(doc), "web": programme.web(doc),
            "mismatch": programme.date_mismatch(text, p.get("starts_at")),
            "telegram": (announce_preview(p, programme.telegram(doc), bool(tg.public_url()))
                         if tg and tg.on else None),
        }

    def op_new_event(self, p):
        """Start a new event. Players, teams, matches and formats go; tables,
        cups and your access keys carry forward. This is what the old
        danger-zone resets were reaching for."""
        programme.check(p.get("blurb"))
        s = self.store
        s.append("event_new", {
            "name": (p.get("name") or "").strip() or "Table tennis evening",
            "blurb": p.get("blurb", ""), "venue": p.get("venue", ""),
            "starts_at": p.get("starts_at", ""),
            "keep_cups": bool(p.get("keep_cups", True)),
        })
        return {"event_id": s.event["id"]}

    def op_create_event(self, p):
        """Everything the wizard collected, written in one go.

        It emits exactly the events the Setup tabs emit — event_new, cup_add,
        format_add, table_set — so there is no second configuration path and
        anything it sets stays correctable in the normal place afterwards.
        Doing it as one action rather than a dozen round trips also means it
        cannot half-fail and leave a mangled event behind."""
        s = self.store
        cups = p.get("cups") or []
        tables = p.get("tables") or []
        limits = [self._max_entrants(c.get("max_entrants")) for c in cups]   # before anything is written
        programme.check(p.get("blurb"))

        # the wizard is authoritative over cups: it clears them and writes
        # the ones it was given, rather than merging into whatever was there
        s.append("event_new", {
            "name": (p.get("name") or "").strip() or "Table tennis evening",
            "blurb": p.get("blurb", ""), "venue": p.get("venue", ""),
            "starts_at": p.get("starts_at", ""),
            "keep_cups": False,
        })

        cup_ids = []
        for c, limit in zip(cups, limits):
            cid = s.new_id("C", s.cups)
            s.append("cup_add", {
                "id": cid, "name": (c.get("name") or "").strip() or "Cup",
                "blurb": c.get("blurb", ""),
                "entry": c.get("entry") or "single",
                "registration": c.get("registration") or "closed",
                "max_entrants": limit,
                **{k: v for k, v in self._rules(c).items()
                   if k in s.CUP_RULES and v is not None},
            })
            cup_ids.append(cid)

        for c, cid in zip(cups, cup_ids):
            kind = c.get("kind")
            if not kind:
                continue
            cfg = dict(c.get("config") or {})
            cfg["cup_id"] = cid
            cfg["entrant_ids"] = []          # nobody is in it until the door
            fid = s.new_id("F", s.formats)
            s.append("format_add", {
                "id": fid, "kind": kind,
                "name": c.get("format_name") or c.get("name") or "",
                "config": cfg,
            })
            s.append("cup_update", {"id": cid, "format_id": fid})

        if tables:
            wanted = {}
            for n, t in enumerate(tables, start=1):
                ci = t.get("cup")
                wanted[n] = {
                    "number": n, "name": (t.get("name") or "").strip() or f"Table {n}",
                    "cup_id": cup_ids[ci] if isinstance(ci, int) and 0 <= ci < len(cup_ids) else "",
                    "paused": False,
                }
            for n in list(s.tables):
                if n not in wanted:
                    s.append("table_remove", {"number": n})
            for spec in wanted.values():
                s.append("table_set", spec)

        return {"event_id": s.event["id"], "cup_ids": cup_ids}

    def _announce_created(self, p):
        """The round message the wizard was asked to send. The event exists
        by now, so whatever goes wrong here is reported, never raised."""
        s, tg = self.store, self.telegram
        if not (tg and tg.on):
            return {"announce_error": "no Telegram bot is connected"}
        with s.lock:
            ok = (s.phase() in ("announced", "registration")
                  and any(c.registration == "open" for c in s.cups.values()))
        if not ok:
            return {"announce_error": "nothing is taking entries before the start time"}
        try:
            tg.remember_url(p.get("url", ""))
            return {"announced": tg.broadcast("followers", "", announce=True)}
        except Exception as e:
            return {"announce_error": str(e)}

    # registration — the one thing the public side of the wall can write
    MAX_PER_CUP = 300

    def op_register(self, p):
        """Take an entry from the landing page.

        Everything here is a claim, including the strength: it creates a
        Registration and nothing else, so no amount of nonsense arriving on
        this path can reach the dispatcher. It becomes a player when somebody
        confirms it at the door.

        Duplicates are deliberately allowed here. Two phones, or one phone
        twice, is normal, and the notes box is the correction channel; the
        person who can tell two Jana Bergers apart is at the door, so that is
        where the check lives (op_admit)."""
        cup = self.store.cups.get(p.get("cup_id") or "")
        if not cup:
            raise ValueError("pick which cup you are entering")
        if cup.registration != "open" or self.store.shows_console():
            raise ValueError("that cup is not taking entries")
        self._whole_names(p, "Bitte Vor- und Nachnamen — öffentlich zeigen wir nur den Vornamen.")
        # a full cup puts them on the pre list rather than turning them away
        out = self._take_registration(cup, p, full_to="prewait")
        tg = self.telegram
        if tg and tg.on and "registration_id" in out:
            # the entry's own private link into the bot: opening it is how a
            # web registration gets its table calls (docs/telegram.md)
            r = self.store.registrations[out["registration_id"]]
            out["telegram"] = tg.link("r_" + r.token)
            if r.partner_token:
                out["partner_telegram"] = tg.link("q_" + r.partner_token)
        return out

    def op_add_registration(self, p):
        """The door putting somebody down as looking for a partner: the same
        thing the landing page does, without needing the cup to be open."""
        cup = self.store.cups.get(p.get("cup_id") or "")
        if not cup:
            raise ValueError("pick which cup")
        if cup.entry != "pair":
            raise ValueError("only a doubles cup has partners to look for")
        if not p.get("waitlist"):
            self._need_room(cup, seeking=True)
        p = dict(p, kind="seeking")
        out = self._take_registration(cup, p, full_to="waitlist" if p.get("waitlist") else None)
        r = self.store.registrations[out["registration_id"]]
        if not r.present:
            # at the desk, so in the hall: never lapsed as a no-show
            self.store.append("registration_update", {"id": r.id, "present": True})
        return out

    def _whole_names(self, p, why):
        """Signing up from home asks for the whole name: it costs nothing
        there, and the surname is what later tells two of a name apart
        (docs/player-identity.md). The door does not: there a surname is
        only asked for when somebody else has that first name."""
        names = [p.get("name")] + ([p.get("partner_name")] if p.get("partner_name") else [])
        if any(len(str(n or "").split()) < 2 for n in names):
            raise ValueError(why)

    def _take_registration(self, cup, p, tg_id=None, person_id=None, full_to=None):
        """Write an entry. `full_to` is the waiting list it goes on when the
        cup has no place for it (`_cup_open`): "prewait" from home, before
        the doors; "waitlist" from somebody in the hall. Without one, a full
        cup is refused as it always was."""
        s = self.store
        text = lambda v, n: " ".join(str(v or "").split())[:n]
        name = text(p.get("name"), 60)
        if not name:
            raise ValueError("we need a name to put down")

        kind = p.get("kind") or "single"
        if cup.entry != "pair":
            kind = "single"
        elif kind not in ("pair", "seeking"):
            kind = "seeking"

        partner = text(p.get("partner_name"), 60)
        if kind == "pair" and not partner:
            raise ValueError("a pair needs both names — or pick "
                             "\u201clooking for a partner\u201d")

        if len(s.regs_for_cup(cup.id, status=None)) >= self.MAX_PER_CUP:
            raise ValueError("that cup is full")

        # One partner often registers the team and the other does it again,
        # to be safe. Ask before writing anything: the form puts the question
        # to them, and only "we are a different team" comes back, as
        # distinct. It answers yes or no to exactly these two names in this
        # cup and says nothing else — no one else's entry, no counts.
        # The bot cannot put the question yet (it would report "Angemeldet"
        # for an entry it never wrote), so an entry from Telegram goes in and
        # the desk groups it with the other.
        distinct = kind == "pair" and bool(p.get("distinct"))
        if kind == "pair" and not distinct and tg_id is None \
                and self._team_entered(cup.id, name, partner):
            return {"possible_duplicate": True, "cup": cup.name}

        # after the question above: a partner entering a team that is already
        # down should hear that, not that the cup has filled up since
        status = "pending"
        if not self._cup_open(cup, kind == "seeking"):
            if full_to not in s.LISTS:
                raise ValueError(self.full_notice(cup))
            status = full_to

        clamp = lambda v: max(1.0, min(10.0, float(v)))
        try:
            strength = clamp(p.get("strength", 5))
            partner_strength = clamp(p.get("partner_strength", 5))
        except (TypeError, ValueError):
            raise ValueError("strength should be a number from 1 to 10")

        holder = self._holder_from(p.get("prev"), name) or secrets.token_urlsafe(12)
        rid = s.new_id("R", s.registrations)
        s.append("registration_add", {
            "id": rid, "cup_id": cup.id, "kind": kind,
            "name": name, "strength": strength,
            "partner_name": partner if kind == "pair" else "",
            "partner_strength": partner_strength if kind == "pair" else 5.0,
            "team_name": text(p.get("team_name"), 60) if kind == "pair" else "",
            "note": text(p.get("note"), 500),
            "distinct": distinct,
            "token": secrets.token_urlsafe(16),
            "holder": holder,
            **({"partner_token": secrets.token_urlsafe(16),
                "partner_holder": secrets.token_urlsafe(12)} if kind == "pair" else {}),
            "ts": time.time(),
            "tg_id": tg_id, "person_id": person_id,
            **({"status": status, "present": status == "waitlist"} if status != "pending" else {}),
        })
        self._match_seekers(cup.id)
        mate = s.registrations.get(s.registrations[rid].matched_with or "")
        r = s.registrations[rid]
        return {"registration_id": rid, "cup": cup.name,
                "matched_with": mate.name if mate else "",
                "status": r.status,
                **({"place": self.wait_place(r)} if r.status in s.LISTS else {}),
                "token": r.token,
                **({"partner_token": r.partner_token} if r.partner_token else {})}

    def _holder_from(self, prev, name):
        """The identity key of an earlier sign-up from this browser under
        this same name, or "" (docs/player-identity.md). The browser sends
        the links it was given; a wrong or unknown one is ignored without a
        word, so this says nothing about anybody else's entry. Only the same
        name counts: one phone can sign up a whole family."""
        s = self.store
        if not isinstance(prev, list):
            return ""
        k = s.name_key(name)
        for tok in prev[:16]:
            tok = str(tok or "")
            if len(tok) < 16:
                continue
            for r in s.registrations.values():
                if r.token and secrets.compare_digest(r.token, tok):
                    if r.holder and s.name_key(r.name) == k:
                        return r.holder
                elif r.partner_token and secrets.compare_digest(r.partner_token, tok):
                    if r.partner_holder and s.name_key(r.partner_name) == k:
                        return r.partner_holder
        return ""

    # ---------------------------------------------------------- the link
    #
    # Whoever registered gets a personal link, /me/<token>. The token is the
    # whole of the authorisation: it opens that one entry and nothing else,
    # so these four ops are public (level 0) and each starts by finding the
    # entry it names. Registrations are still not live state — the pool, the
    # draw and the tables are only ever touched by the door.

    def _reg_by_token(self, p):
        t = str(p.get("token") or "")
        if len(t) >= 16:
            for r in self.store.registrations.values():
                if r.token and secrets.compare_digest(r.token, t):
                    return r
        raise ValueError("Diesen Link kennen wir nicht — vielleicht ist er unvollständig.")

    def _reg_changeable(self):
        if self.store.phase() not in ("announced", "registration"):
            raise ValueError("Die Veranstaltung läuft schon — sag vor Ort Bescheid.")

    def _reg_by_partner_token(self, p):
        t = str(p.get("token") or "")
        if len(t) >= 16:
            for r in self.store.registrations.values():
                if r.partner_token and secrets.compare_digest(r.partner_token, t):
                    return r
        return None

    def op_reg_view(self, p):
        s = self.store
        r = self._reg_by_partner_token(p)
        if r:
            # the partner's own link: they see the entry, and opening it is
            # what gives them an identity of their own; changing or calling
            # it off stays with whoever registered it
            cup = s.cups.get(r.cup_id)
            return {"role": "partner", "name": r.partner_name, "partner_name": r.name,
                    "team_name": r.team_name, "kind": r.kind, "status": r.status,
                    "created_ts": r.created_ts, "cup": cup.name if cup else "",
                    "event": s.event.get("name", ""), "note": "", "matched": False,
                    "can_change": False, "can_restore": False}
        r = self._reg_by_token(p)
        cup = s.cups.get(r.cup_id)
        before = s.phase() in ("announced", "registration")
        return {"role": "registrant",
            "name": r.name, "partner_name": r.partner_name, "team_name": r.team_name,
            "kind": r.kind, "note": r.note, "status": r.status, "created_ts": r.created_ts,
            "cup": cup.name if cup else "",
            # a partner has been found; who it is, they hear at the door
            "matched": bool(r.matched_with),
            "event": s.event.get("name", ""),
            # on the pre list: where, and what it means on the night
            **({"place": self.wait_place(r)} if r.status in s.LISTS else {}),
            "can_change": before and r.status in ("pending", "prewait"),
            "can_restore": before and r.status == "cancelled"
                           and bool(cup) and cup.registration == "open",
            "starts_at": s.event.get("starts_at") or "",
        }

    def op_reg_note(self, p):
        r = self._reg_by_token(p)
        self._reg_changeable()
        if r.status not in ("pending", "prewait"):
            raise ValueError("Diese Anmeldung ist nicht mehr offen.")
        note = " ".join(str(p.get("note") or "").split())[:500]
        self.store.append("registration_update", {"id": r.id, "note": note})
        return {}

    def op_reg_cancel(self, p):
        r = self._reg_by_token(p)
        self._reg_changeable()
        if r.status not in ("pending", "prewait"):
            raise ValueError("Diese Anmeldung ist nicht mehr offen.")
        self.store.append("registration_update", {"id": r.id, "status": "cancelled"})
        self._match_seekers(r.cup_id)     # whoever was matched with them looks again
        return {}

    def op_reg_restore(self, p):
        s = self.store
        r = self._reg_by_token(p)
        self._reg_changeable()
        cup = s.cups.get(r.cup_id)
        if r.status != "cancelled":
            raise ValueError("Diese Anmeldung ist nicht abgemeldet.")
        if not cup or cup.registration != "open":
            raise ValueError("Für diese Kategorie ist die Anmeldung geschlossen.")
        if not self._cup_open(cup, r.kind == "seeking"):
            # full meanwhile: the back of the pre list, like a new entry
            s.append("registration_update", {"id": r.id, "status": "prewait", "requeue": True})
            return {"status": "prewait", "place": self.wait_place(r)}
        s.append("registration_update", {"id": r.id, "status": "pending"})
        self._match_seekers(r.cup_id)
        return {}

    def _team_entered(self, cup_id, name, partner):
        """Whether these two people, in either order, already have an entry in
        this cup that is waiting or checked in."""
        s = self.store
        want = sorted((s.name_key(name), s.name_key(partner)))
        return any(r.kind == "pair" and r.status in ("pending", "confirmed")
                   and sorted((s.name_key(r.name), s.name_key(r.partner_name))) == want
                   for r in s.regs_for_cup(cup_id, status=None))

    def _match_seekers(self, cup_id):
        """Pair up people who registered alone for a doubles cup.

        First come, first matched: the two longest-waiting are a team, and a
        lone third stays looking until a fourth arrives. The match is written
        down (matched_with) rather than worked out on the fly, because
        somebody gets told at the door who they are playing with, and that
        has to still be true when the next entry comes in."""
        s = self.store
        free = [r for r in s.regs_for_cup(cup_id)
                if r.kind == "seeking" and not r.matched_with]
        while len(free) >= 2:
            a, b = free.pop(0), free.pop(0)
            s.append("registration_update", {"id": a.id, "matched_with": b.id})
            s.append("registration_update", {"id": b.id, "matched_with": a.id})

    # -------------------------------------------------------------- the door

    def _person_for(self, name, strength, person_id=None):
        """Find this person in the club directory, or add them to it.

        Every admin path that creates a player comes through here, so the
        directory fills itself up over an evening rather than being a list
        somebody has to maintain."""
        s = self.store
        who = s.people.get(person_id) if person_id else s.person_by_name(name)
        if who is None:
            pid = s.new_id("N", s.people)
            s.append("person_add", {"id": pid, "name": name,
                                    "strength": float(strength)})
            return s.people[pid]
        s.append("person_update", {"id": who.id, "strength": float(strength),
                                   "last_seen": s.event.get("id", "")})
        return who

    def _make_player(self, name, strength, person_id=None):
        """A player for tonight. `name` is the full name as given; what
        everybody else sees starts as the first name, and _relabel adds
        surname letters when somebody else has it too."""
        s = self.store
        who = self._person_for(name, strength, person_id)
        pid = s.new_id("P", s.players)
        s.append("player_add", {"id": pid, "name": s.split_name(name)[0],
                                "full": name, "strength": float(strength),
                                "person_id": who.id})
        return pid

    def _relabel(self):
        """Keep every public name in step with who is here: a second Max
        arriving turns the first into "Max Mü." as well. Logged like any
        rename, so a replay shows the same names (Store.labels)."""
        s = self.store
        for pid, label in s.labels().items():
            pl = s.players.get(pid)
            if pl and pl.name != label:
                s.append("player_update", {"id": pid, "name": label, "label": True})

    def _intake(self, cup):
        """What becoming part of this cup will mean for somebody: in the
        draw, or on the cup's roster with nothing to play yet. The pool
        carries them into the draw (dispatch.sync_pools); this only says so
        out loud, because quietly dropping somebody into a knockout that has
        already been drawn would be worse than telling the organiser."""
        s = self.store
        f = s.formats.get(cup.format_id) if cup else None
        if not f:
            return "roster", "no draw set up for that cup yet"
        if f.takes_new_entrants():
            return "entered", ""
        return "roster", f"{f.name or f.kind} has already started"

    def op_admit(self, p):
        """Confirm somebody at the door — pre-registered or a walk-in.

        This is where an intent becomes a player. One path for both, because
        a walk-in is just a confirmation with no registration behind it."""
        s = self.store
        reg = s.registrations.get(p.get("registration_id") or "")
        if p.get("registration_id") and not reg:
            raise ValueError("no such entry")
        if reg and reg.status == "confirmed":
            raise ValueError("that one is already in")

        cup = self._resolve_cup(p.get("cup_id") or (reg.cup_id if reg else ""))
        kind = p.get("kind") or (reg.kind if reg else "single")
        name = " ".join(str(p.get("name") or (reg.name if reg else "")).split())[:60]
        if not name:
            raise ValueError("we need a name")
        # a matched team comes in together, whichever of the two was clicked
        mate = s.registrations.get(reg.matched_with) if reg and reg.matched_with else None
        if mate and (mate.status != "pending" or p.get("kind") == "single"):
            mate = None
        if mate:
            kind = "pair"
        partner = " ".join(str(p.get("partner_name")
                                or (reg.partner_name if reg else "")
                                or (mate.name if mate else "")).split())[:60]
        if kind == "pair" and not partner:
            raise ValueError("a pair needs both names")

        num = lambda v, dflt: max(1.0, min(10.0, float(v if v not in (None, "") else dflt)))
        strength = num(p.get("strength"), reg.strength if reg else 5.0)

        # somebody still on the list already holds their place; anyone else
        # is taking a new one
        # (`force`: the desk taking somebody in over the limit — Trotzdem
        # rein, or Reinnehmen from a waiting list)
        if not p.get("force") and not (reg and reg.status == "pending" and cup
                                        and reg.cup_id == cup.id):
            self._need_room(cup)

        # who they are — before anything is written (docs/player-identity.md)
        keys_a = {"tg": [reg.tg_id] if reg else [],
                  "person": [p.get("person_id"), reg.person_id if reg else None],
                  "holder": [reg.holder] if reg else []}
        keys_b = ({"tg": [mate.tg_id], "person": [p.get("partner_person_id"), mate.person_id],
                   "holder": [mate.holder]} if mate else
                  {"tg": [reg.partner_tg_id] if reg else [],
                   "person": [p.get("partner_person_id")],
                   "partner_holder": [reg.partner_holder] if reg else []})
        want = [(name, keys_a, self._same_as(p, "a"))]
        if kind == "pair":
            want.append((partner, keys_b, self._same_as(p, "b")))
        try:
            slots = self._identities(want, cup, p)
        except Ask as a:
            return a.data

        ids = [self._make_player(slots[0][1], strength, slots[0][0])]
        if kind == "pair":
            ps = num(p.get("partner_strength"),
                     mate.strength if mate else reg.partner_strength if reg else 5.0)
            ids.append(self._make_player(slots[1][1], ps, slots[1][0]))
        # The door is the witness: whoever this registration came from on
        # Telegram is now, for good, the person just let in.
        tg_b = (mate.tg_id if mate else reg.partner_tg_id if reg else None)
        for tg, pid in ((reg.tg_id if reg else None, ids[0]),
                        (tg_b if kind == "pair" else None, ids[-1])):
            if tg:
                self._link_tg(s.players[pid].person_id, tg)

        label = (p.get("team_name") or (reg.team_name if reg else "")
                 or (mate.team_name if mate else "")
                 or " / ".join(s.players[i].name for i in ids))
        eid = s.new_id("E", s.entrants)
        s.append("entrant_add", {"id": eid, "name": label, "player_ids": ids,
                                 "cup_id": cup.id if cup else ""})

        where, why = self._intake(cup)
        if reg:
            s.append("registration_update", {"id": reg.id, "status": "confirmed",
                                             "entrant_id": eid})
        if mate:
            s.append("registration_update", {"id": mate.id, "status": "confirmed",
                                             "entrant_id": eid})
        return {"entrant_id": eid, "where": where, "why": why,
                "cup": cup.name if cup else "",
                # as they went in, a surname the desk was asked for included
                "names": [s.full_name(s.players[i]) for i in ids]}

    # ------------------------------------------------------- self check-in
    #
    # An opt-in exception to "nothing public writes to live state": for the
    # cups that have self_checkin switched on, a QR code in the hall lets players check
    # themselves in, pre-registered or walking in. What stands in for the door
    # seeing them is the venue code on that poster — fixed for the event,
    # different for every event, so last month's photo of it lets nobody in.
    # Every check-in still goes through op_admit, with its duplicate refusal
    # and its room check, and the desk sees who did it themselves.
    #
    # Off unless a cup asks for it. A cup that does takes self check-ins
    # until its draw starts. Open play is the
    # exception: it is the format meant to run without anyone watching, and
    # people come and go all night.

    SELF_CHECKIN_ALL_NIGHT = ("open_play",)

    def checkin_code(self):
        ev = (self.store.event.get("id") or "").encode()
        mac = hmac.new(self.keys["admin"].encode(), b"checkin:" + ev, hashlib.sha256)
        return base64.urlsafe_b64encode(mac.digest())[:10].decode()

    def venue_ok(self, code):
        """Whether a phone holds tonight's code from the poster in the hall.
        It is what lets a phone act at all: check in, and take the key that
        lets it take breaks and enter results (tt/play.py). Without it a
        phone can only look."""
        return bool(code) and secrets.compare_digest(str(code), self.checkin_code()) \
            and self.store.phase() in CONSOLE_PHASES

    def _checkin_gate(self, p):
        s = self.store
        if not self.checkin_cups():
            raise ValueError("Selbst einchecken ist gerade aus — melde dich bitte am Eingang.")
        if not secrets.compare_digest(str(p.get("code") or ""), self.checkin_code()):
            raise ValueError("Dieser Code gilt nicht für heute — scanne den Code im Saal.")
        if s.phase() not in CONSOLE_PHASES:
            raise ValueError("Einchecken geht erst, wenn die Türen offen sind.")

    def checkin_cups(self):
        """The cups that take self check-ins at all, in their order."""
        s = self.store
        return [s.cups[i] for i in s.cup_order if i in s.cups and s.cup_rule(i, "self_checkin")]

    def self_run_cups(self):
        """The cups where players do anything for themselves: check in, or
        enter their own results. While there are any, the poster is up."""
        s = self.store
        return [s.cups[i] for i in s.cup_order if i in s.cups
                and (s.cup_rule(i, "self_checkin") or s.cup_rule(i, "player_scores"))]

    def _checkin_closed(self, cup):
        """Why nobody can check themselves into this cup right now, or ""."""
        f = self.store.formats.get(cup.format_id) if cup else None
        if not cup:
            return "Melde dich bitte am Eingang."
        if not self.store.cup_rule(cup.id, "self_checkin"):
            return f"Für {cup.name} checkst du bitte am Eingang ein."
        if not f or f.status == "setup":
            return ""
        if f.kind in self.SELF_CHECKIN_ALL_NIGHT and f.takes_new_entrants():
            return ""
        return "Hier läuft die Auslosung schon — melde dich bitte am Eingang."

    def op_checkin_info(self, p):
        self._checkin_gate(p)
        s = self.store
        # the entries this phone made: which of them are still to check in
        mine = {}
        for t in (p.get("tokens") or [])[:8]:
            try:
                mine[t] = self._reg_by_token({"token": t}).status
            except ValueError:
                pass
        return {
            "mine": mine,
            "event": s.event.get("name") or "",
            "event_id": s.event.get("id") or "",
            "telegram": self._tg_name(),
            "cups": [{"id": c.id, "name": c.name, "entry": c.entry,
                      "closed": self._checkin_closed(c),
                      "full": not s.cup_has_room(c)}
                     for c in self.checkin_cups()],
        }

    def op_checkin_find(self, p):
        """Names still expected that start with what was typed — the
        trust-by-name way in for a phone that did not register. Only for
        somebody holding the code, and only names, never notes or links."""
        self._checkin_gate(p)
        s = self.store
        q = s.name_key(str(p.get("q") or ""))
        if len(q) < 2:
            return {"found": []}
        # the start of any part of the name, surname too — what comes back
        # is only ever the public short name, never the surname typed
        hit = lambda n: any(w.startswith(q) for w in [s.name_key(n)] + s.name_key(n).split())
        regs = [r for r in (s.registrations[i] for i in s.registration_order if i in s.registrations)
                # on the pre list, or lapsed, they check in too: onto the live list
                if r.status in ("pending", "prewait", "lapsed")
                and r.cup_id in s.cups and s.cup_rule(r.cup_id, "self_checkin")]
        # whoever holds the poster code sees these, so they are called as on
        # the wall: first names, and only as much of a surname as tells two
        # of a first name apart — among everyone expected and everyone here
        fulls = {s.name_key(n): n for r in regs for n in (r.name, r.partner_name) if n}
        fulls.update({s.name_key(s.full_name(pl)): s.full_name(pl) for pl in s.players.values()})
        short = s.shorten(fulls)
        call = lambda n: short.get(s.name_key(n), s.split_name(n)[0])
        out = []
        for r in regs:
            cup = s.cups.get(r.cup_id)
            if not (hit(r.name) or (r.partner_name and hit(r.partner_name))):
                continue
            out.append({"id": r.id, "name": call(r.name) + (f" & {call(r.partner_name)}" if r.partner_name else ""),
                        "cup": cup.name if cup else "",
                        **({"listed": True} if r.status != "pending" else {})})
            if len(out) >= 8:
                break
        return {"found": out}

    def op_checkin(self, p):
        """Check somebody in from their own phone: by the entry this phone
        made (its token), by a name picked from the list, or as a walk-in."""
        self._checkin_gate(p)
        s = self.store
        if p.get("token"):
            reg = self._reg_by_token(p)
        elif p.get("registration_id"):
            reg = s.registrations.get(p["registration_id"])
            if not reg:
                raise ValueError("Diese Anmeldung finden wir nicht mehr.")
        else:
            reg = self._walk_in(p)
            if isinstance(reg, dict):
                return reg

        cup = s.cups.get(reg.cup_id)
        who = reg.name + (f" & {reg.partner_name}" if reg.partner_name else "")
        if reg.status == "confirmed":
            e = s.entrants.get(reg.entrant_id or "")
            out = {"already": True, "name": e.name if e else who,
                   "cup": cup.name if cup else ""}
            if p.get("token") and e and e.player_ids and e.player_ids[0] in s.players:
                # this phone's own entry, checked in at the desk: its key
                pl = s.players[e.player_ids[0]]
                out.update(player_id=pl.id, person_id=pl.person_id, entrant_id=e.id)
            return out
        why = self._checkin_closed(cup)
        if reg.status in s.LISTS + ("lapsed",):
            return self._checkin_listed(reg, cup, why)
        if reg.status != "pending":
            raise ValueError("Diese Anmeldung ist nicht mehr offen — melde dich bitte am Eingang.")
        if why:
            raise ValueError(why)
        mate = s.registrations.get(reg.matched_with or "")
        if reg.kind == "seeking" and not (mate and mate.status == "pending"):
            if not reg.present:
                # in the hall now: their place is no longer a no-show's
                s.append("registration_update", {"id": reg.id, "present": True})
            return {"waiting": True, "name": reg.name, "cup": cup.name if cup else "",
                    **self._checkin_links(reg)}
        try:
            out = self.op_admit({"registration_id": reg.id})
        except ValueError:
            if not s.cup_has_room(cup):
                raise
            out = {}
        if "entrant_id" not in out:
            # the same name as somebody here, and only the desk can say
            # whether it is them (an "ask"), or it is them already
            if not reg.present:
                s.append("registration_update", {"id": reg.id, "present": True})
            raise ValueError(f"Bei {who} müssen wir kurz am Eingang schauen, wer wer ist "
                             "— melde dich bitte dort.")
        return self._checked_in(reg, out["entrant_id"], out)

    def _checked_in(self, reg, eid, out=None):
        """What a phone hears once its entry is in the pool: the entry, and
        the player whose key it takes."""
        s = self.store
        e = s.entrants[eid]
        mine = [q for q in e.player_ids if q in s.players
                and s.players[q].person_id and s.players[q].person_id == reg.person_id]
        pl = s.players[mine[0] if mine else e.player_ids[0]]
        where = (out or {}).get("where") or self._intake(s.cups.get(e.cup_id))[0]
        return {"name": e.name, "cup": s.cups[e.cup_id].name if e.cup_id in s.cups else "",
                "drawn": where == "entered", "entrant_id": e.id, "player_id": pl.id,
                "person_id": pl.person_id, **self._checkin_links(reg)}

    def _checkin_listed(self, reg, cup, why):
        """Checking in an entry that is on a waiting list or lapsed: in the
        hall now, so on the live list — from the pre list keeping its place,
        lapsed at the back — and straight in if a place is free for it."""
        s = self.store
        if reg.status != "waitlist":
            if why:
                raise ValueError(why)
            self._to_live_list(reg, requeue=reg.status == "lapsed")
        elif not reg.desk and not (reg.person_id and (reg.kind != "pair" or reg.partner_person_id)):
            self._to_live_list(reg)        # written onto the list just now
        self._promote()
        reg = s.registrations[reg.id]
        if reg.status == "confirmed" and reg.entrant_id in s.entrants:
            return self._checked_in(reg, reg.entrant_id)
        return self._listed(reg, cup)

    def _listed(self, reg, cup):
        """What a phone hears while its entry waits on the live list."""
        return {"waitlist": self.wait_place(reg), "name": reg.name,
                "cup": cup.name if cup else "", "desk": reg.desk,
                "closed": self._checkin_closed(cup),
                "person_id": reg.person_id if not reg.desk else None,
                **self._checkin_links(reg)}

    def _checkin_links(self, reg):
        tg = self.telegram
        return {"token": reg.token,
                "telegram": tg.link("r_" + reg.token) if tg and tg.on and reg.token else ""}

    def _walk_in(self, p):
        """Somebody who did not register: write the entry they would have
        made at home, then check it in. Somebody who did register and typed
        their name instead of finding it gets their own entry, not a second."""
        s = self.store
        cup = s.cups.get(p.get("cup_id") or "")
        if not cup:
            raise ValueError("Such dir aus, wo du mitspielst.")
        why = self._checkin_closed(cup)
        if why:
            raise ValueError(why)
        text = lambda v: " ".join(str(v or "").split())[:60]
        name, partner = text(p.get("name")), text(p.get("partner_name"))
        if not name:
            raise ValueError("Wir brauchen einen Namen.")
        kind = "single" if cup.entry != "pair" else (
            "pair" if p.get("kind") == "pair" else "seeking")
        if kind == "pair" and not partner:
            raise ValueError("Für ein Team brauchen wir beide Namen — oder wähle "
                             "„Partner:in gesucht“.")
        k = s.name_key
        for r in s.regs_for_cup(cup.id, status=None):
            # an entry on a list, or lapsed, is theirs too: checking in with
            # it is what keeps (or loses) their place in the line
            if r.status not in ("pending", "confirmed") + s.LISTS + ("lapsed",):
                continue
            if kind == "pair" and r.kind == "pair" and \
                    sorted((k(r.name), k(r.partner_name))) == sorted((k(name), k(partner))):
                return r
            if kind != "pair" and r.kind != "pair" and k(r.name) == k(name):
                return r
        # the whole name, as from home: the surname is what tells two of a
        # first name apart, and a phone cannot be asked for it later
        self._whole_names({"name": name, "partner_name": partner if kind == "pair" else ""},
                          "Bitte Vor- und Nachnamen — öffentlich zeigen wir nur den Vornamen.")
        out = self._take_registration(cup, dict(
            kind=kind, name=name, partner_name=partner,
            team_name=p.get("team_name"), distinct=True), full_to="waitlist")
        return s.registrations[out["registration_id"]]

    def _link_tg(self, person_id, tg_id, tg_name=None):
        s = self.store
        if not person_id or person_id not in s.people:
            return
        if tg_name is None:
            chat = self.telegram.wire.chat(tg_id) if self.telegram else None
            tg_name = (("@" + chat["username"]) if chat and chat.get("username")
                       else (chat or {}).get("first_name") or "")
        s.append("person_link", {"id": person_id, "tg_id": tg_id, "tg_name": tg_name})

    def _carry_tg(self, dup, e):
        """Somebody registered twice, once from Telegram, and the door let the
        other entry in and cleared this one as the same team. The account
        belongs to whoever is here now: the door has seen that they are the
        same person, which is the witnessing a link needs (docs/telegram.md).
        Without this their table calls would go nowhere."""
        s = self.store
        if not e:
            return
        mine = next((pid for pid in e.player_ids if pid in s.players and
                     s.name_key(s.full_name(s.players[pid])) == s.name_key(dup.name)),
                    e.player_ids[0] if e.player_ids else None)
        if mine in s.players:
            self._link_tg(s.players[mine].person_id, dup.tg_id)
        kept = next((r for r in s.registrations.values() if r.entrant_id == e.id), None)
        if kept and not kept.tg_id:
            s.append("registration_update", {"id": kept.id, "tg_id": dup.tg_id})

    # ------------------------------------------------------------ identity
    #
    # Whether somebody being let in is a person already playing tonight.
    # Decided by evidence or by the organiser, never by a name alone: a name
    # match is a reason to ask (docs/player-identity.md). Three rules hold
    # at every way in — one person, one entry per cup; one name, one person
    # tonight; and so the dispatcher can hold back people, not entries.

    @staticmethod
    def _same_as(p, slot):
        v = p.get("same_as")
        if isinstance(v, dict):
            return v.get(slot) or None
        return (v or None) if slot == "a" else None

    def _cups_of(self, person_id):
        s = self.store
        return [s.cups[e.cup_id].name if e.cup_id in s.cups else ""
                for e in s.entries_of(person_id)]

    def _cup_of_player(self, pl):
        s = self.store
        e = next((e for e in s.entrants.values() if pl.id in e.player_ids), None)
        return s.cups.get(e.cup_id) if e else None

    def _in_cup(self, who, cup, skip_pid=None):
        """Whether this person (a Store.who key) has an entry in this cup."""
        s = self.store
        cid = cup.id if cup else ""
        return any(e.active and (e.cup_id or "") == cid and
                   any(q != skip_pid and q in s.players and s.who(q) == who
                       for q in e.player_ids)
                   for e in s.entrants.values())

    def _tonight_named(self, name, skip=None, skip_pid=None):
        """A player tonight who goes by this name — or is the directory's
        person of that name — other than person `skip`."""
        s = self.store
        k = s.name_key(name)
        if not k:
            return None
        for pl in s.players.values():
            if pl.id != skip_pid and s.name_key(s.full_name(pl)) == k \
                    and not (skip and pl.person_id == skip):
                return pl
        who = s.person_by_name(name)
        if who and who.id != skip:
            return next((q for q in s.players_of(who.id) if q.id != skip_pid), None)
        return None

    def _keyed(self, keys):
        """The person tonight that witnessed evidence points at, if any: the
        same Telegram account, a directory link the door made, or a sign-up
        from the same browser under the same name as one already let in."""
        s = self.store
        for tg in keys.get("tg") or ():
            who = s.person_by_tg(tg) if tg else None
            if who and s.players_of(who.id):
                return who.id
        for pid in keys.get("person") or ():
            if pid and pid in s.people and s.players_of(pid):
                return pid
        held = [(h, False) for h in keys.get("holder") or () if h] + \
               [(h, True) for h in keys.get("partner_holder") or () if h]
        for h, _ in held:
            for r in s.registrations.values():
                if r.status != "confirmed":
                    continue
                e = s.entrants.get(r.entrant_id or "")
                if not e or not e.player_ids:
                    continue
                if r.holder == h:
                    pl = s.players.get(e.player_ids[0])
                elif r.partner_holder == h and len(e.player_ids) == 2:
                    pl = s.players.get(e.player_ids[1])
                else:
                    continue
                if pl and pl.person_id:
                    return pl.person_id
        return None

    @staticmethod
    def _other(p, slot):
        """The organiser said this name is somebody new, not the one with
        the same first name already here."""
        v = p.get("other")
        return bool(v.get(slot)) if isinstance(v, dict) else bool(v) and slot == "a"

    def _longest(self, person_id, name=""):
        """The fullest name anybody gave for this person tonight."""
        names = [self.store.full_name(q) for q in self.store.players_of(person_id)] + [name]
        return max(names, key=len)

    def _identity(self, name, cup, slot, keys=None, same_as=None,
                  skip_eid=None, skip_pid=None, other=False):
        """Who one name being let in is: (person id or None for "nobody
        tonight", the name to use). Raises Ask when only the organiser can
        say, and ValueError when the answer can only be a different name.

        The surname decides (docs/player-identity.md): the same full name as
        somebody here tonight is them; a first name somebody here already
        has, without a surname, is a question for the surname; a surname
        only a typo away, or set against somebody who never gave one, is a
        question for the organiser. Anything else is somebody new."""
        s = self.store
        where = cup.name if cup else "tonight"
        if not name:
            raise ValueError("we need a name")
        if same_as:
            pl = s.players.get(same_as)
            if not pl or not pl.person_id:
                raise ValueError("no such player")
            if self._in_cup(s.who(pl.id), cup, skip_pid):
                raise ValueError(f"{s.full_name(pl)} is already in {where}")
            return pl.person_id, self._longest(pl.person_id, name)
        person = self._keyed(keys or {})
        if person:
            if self._in_cup("N:" + person, cup, skip_pid):
                raise ValueError(f"{name} is already in {where}")
            return person, self._longest(person, name)
        tell = (f"add something to tell them apart, like "
                f"\u201c{name} (blue shirt)\u201d")
        mine_tg = [tg for tg in (keys or {}).get("tg") or () if tg]
        tg_of = lambda pl: s.people[pl.person_id].tg_id if pl.person_id in s.people else None
        first, rest = s.split_name(name)
        hit = self._tonight_named(name, skip_pid=skip_pid)
        if hit and rest:
            # the same first and last name: the same person
            if tg_of(hit) and any(tg != tg_of(hit) for tg in mine_tg):
                raise ValueError(f"The {name} already playing tonight is somebody "
                                 f"else (another Telegram account) — {tell}")
            if not hit.person_id:
                raise ValueError(f"There is already a {name} tonight — {tell}")
            if self._in_cup(s.who(hit.id), cup, skip_pid):
                raise ValueError(f"{name} is already in {where} — if this is somebody "
                                 f"else with the same name, {tell}")
            return hit.person_id, self._longest(hit.person_id, name)
        if other:
            return None, name
        k = s.name_key(first)
        mates = {}
        for pl in s.players.values():
            if pl.id != skip_pid and s.name_key(s.split_name(s.full_name(pl))[0]) == k:
                mates.setdefault(s.who(pl.id), pl)
        if not mates:
            return None, name
        cups = lambda pl: (self._cups_of(pl.person_id) if pl.person_id
                           else [c.name for c in [self._cup_of_player(pl)] if c])
        if not rest:
            raise Ask({"ask": "surname", "slot": slot, "name": name,
                       "cups": sorted({c for pl in mates.values() for c in cups(pl)})})
        for who, pl in mates.items():
            theirs = s.split_name(s.full_name(pl))[1]
            if theirs and not s.near_surname(rest, theirs):
                continue                      # a different surname: somebody else
            if not pl.person_id or self._in_cup(who, cup, skip_pid):
                continue                      # cannot be them: one entry per cup
            if tg_of(pl) and any(tg != tg_of(pl) for tg in mine_tg):
                continue                      # another Telegram account
            raise Ask({"ask": "same_person", "slot": slot, "name": s.full_name(pl),
                       "new_name": name, "player_id": pl.id, "cups": cups(pl)})
        return None, name

    def _identities(self, want, cup, p=None):
        """`_identity` for each name of an entry, and the two of a pair are
        two different people."""
        p = p or {}
        out = [self._identity(n, cup, slot, keys, same, other=self._other(p, slot))
               for slot, (n, keys, same) in zip("ab", want)]
        if len(out) == 2:
            (pa, na), (pb, nb) = out
            if self.store.name_key(na) == self.store.name_key(nb) or (pa and pa == pb):
                raise ValueError("a pair needs two different people")
        return out

    def op_merge_players(self, p):
        """These two players are one person (a wrong "someone else" at the
        door). Every player of the second person becomes the first."""
        s = self.store
        a, b = s.players.get(p.get("into") or ""), s.players.get(p.get("id") or "")
        if not a or not b or not a.person_id or not b.person_id:
            raise ValueError("no such player")
        if a.person_id == b.person_id:
            return {}
        theirs = s.players_of(b.person_id)
        busy_on = {q for t in s.tables.values()
                   if t.match_id in s.matches for q in s.matches[t.match_id].players()}
        if busy_on & {q.id for q in theirs} and busy_on & {q.id for q in s.players_of(a.person_id)}:
            raise ValueError("both are on a table right now — merge them once one finishes")
        mine = {e.cup_id for e in s.entries_of(a.person_id)}
        for e in s.entries_of(b.person_id):
            if e.cup_id in mine:
                cup = s.cups.get(e.cup_id)
                raise ValueError(f"both are in {cup.name if cup else 'the same cup'} "
                                 f"— one person cannot be in a cup twice")
        for q in theirs:
            upd = {"id": q.id, "person_id": a.person_id}
            if s.name_key(s.full_name(q)) != s.name_key(s.full_name(a)):
                upd["full"] = s.full_name(a)
            s.append("player_update", upd)
        return {}

    def op_split_player(self, p):
        """This player is somebody else (a wrong "same" at the door): a new
        person, under a name that tells them apart."""
        s = self.store
        pl = s.players.get(p.get("id") or "")
        if not pl:
            raise ValueError("no such player")
        name = " ".join(str(p.get("name") or "").split())[:60]
        if not name:
            raise ValueError("we need a name that tells them apart")
        if self._tonight_named(name, skip_pid=pl.id):
            raise ValueError(f"{name} is somebody else tonight — pick another name")
        who = s.person_by_name(name)
        if who is None:
            pid = s.new_id("N", s.people)
            s.append("person_add", {"id": pid, "name": name, "strength": pl.strength})
            who = s.people[pid]
        s.append("player_update", {"id": pl.id, "full": name, "person_id": who.id})
        return {}

    def _why_not_removable(self, e):
        """Why this entrant cannot be deleted, or "" if they can. A match
        that was voided (a draw that was reset) no longer counts."""
        s = self.store
        mine = set(e.player_ids)
        for m in s.matches.values():
            if m.status == "void":
                continue
            if e.id in (m.entrant_a, m.entrant_b, *(m.meta.get("queued") or [])) \
                    or mine & set(m.players()):
                return f"{e.name} has already been drawn into a match"
        for f in s.formats.values():
            if e.id in f.entrant_ids and not f.takes_new_entrants():
                return f"{e.name} is in a draw that has started"
        return ""

    def op_remove_entrant(self, p):
        """Take somebody out of the pool — a mistaken confirm, a duplicate, a
        person who went home before their first game.

        Only while nothing depends on them. Once they have played, their
        results are in somebody else's standings and a bracket has been drawn
        around them; deleting them would rewrite that, so it is Sit out
        instead. Reset the draw first and they can go."""
        s = self.store
        e = s.entrants.get(p.get("id") or "")
        if not e:
            raise ValueError("no such player")
        why = self._why_not_removable(e)
        if why:
            raise ValueError(f"{why} — use Gone home, which settles what they "
                             f"owe as walkovers, or reset the draw first")
        s.append("entrant_remove", {"id": e.id})

    def op_remove_entrants(self, p):
        """Empty a cup's pool, skipping anybody who cannot be removed."""
        s = self.store
        cup_id = p.get("cup_id") or ""
        gone, kept = 0, 0
        for eid in [e.id for e in s.entrants.values() if (e.cup_id or "") == cup_id]:
            if self._why_not_removable(s.entrants[eid]):
                kept += 1
            else:
                s.append("entrant_remove", {"id": eid})
                gone += 1
        return {"removed": gone, "kept": kept}

    def op_update_person(self, p):
        self.store.append("person_update", p)

    def op_remove_person(self, p):
        self.store.append("person_remove", p)

    def op_add_from_directory(self, p):
        """Put a known player into tonight's event without retyping them."""
        s = self.store
        who = s.people.get(p.get("person_id") or "")
        if not who:
            raise ValueError("no such person")
        cup = self._resolve_cup(p.get("cup_id"))     # before anything is written
        # picking them from the directory says who they are; the only things
        # left to refuse are a second entry in one cup, and a different
        # person playing tonight under the same name
        if self._in_cup("N:" + who.id, cup):
            raise ValueError(f"{who.name} is already in {cup.name if cup else 'this event'}")
        clash = self._tonight_named(who.name, skip=who.id)
        if clash:
            raise ValueError(f"A different {who.name} is playing tonight — rename "
                             f"one of them so they can be told apart")
        self._need_room(cup)
        pid = self._make_player(who.name, p.get("strength", who.strength), who.id)
        eid = s.new_id("E", s.entrants)
        s.append("entrant_add", {"id": eid, "name": s.players[pid].name, "player_ids": [pid],
                                 "cup_id": cup.id if cup else ""})
        where, why = self._intake(cup) if cup else ("roster", "")
        return {"entrant_id": eid, "where": where, "why": why}

    def op_update_registration(self, p):
        """Correct an entry, take it off the list, or put it back.

        Taken off is a no-show (dropped), the second copy of an entry somebody
        sent twice (duplicate), or the registrant calling it off themselves,
        with their link or in Telegram (cancelled). All keep the entry, so Put
        back can undo any of them. Confirmed is not settable here: that is
        what admit does, and undoing it is removing the entrant, which puts
        the entry back."""
        s = self.store
        reg = s.registrations.get(p.get("id") or "")
        same_as = p.get("same_as")
        p = {k: v for k, v in p.items() if k != "same_as"}
        if "status" in p:
            # back onto a waiting list is the desk's undo of taking somebody
            # off it: the place in line they had (wait_seq) is kept
            if p["status"] not in ("pending", "dropped", "duplicate", "cancelled") + s.LISTS:
                raise ValueError("an entry is only ever waiting, taken off, a duplicate or cancelled")
            if reg and reg.status == "confirmed":
                raise ValueError(f"{reg.name} is already checked in — undo the check-in instead")
            if reg and p["status"] == "pending" and reg.status != "pending":
                self._need_room(s.cups.get(reg.cup_id), reg.kind == "seeking")
        if "distinct" in p:
            p = dict(p, distinct=bool(p["distinct"]))
        s.append("registration_update", p)
        if reg and reg.tg_id and p.get("status") == "duplicate" and same_as:
            self._carry_tg(reg, s.entrants.get(same_as))
        if reg:
            self._match_seekers(reg.cup_id)     # whoever was left alone may have a new match

    # ------------------------------------------------------------ telegram
    #
    # Two kinds. The console's (level 2) set the bot up and talk through it;
    # they reach the network, so they run outside the store lock. The bot's
    # (system, level 3) are players acting for themselves, called only after
    # tt/bot.py has checked they are.

    def _tg(self):
        if not self.telegram:
            raise ValueError("Telegram is not available here")
        return self.telegram

    def op_tg_connect(self, p):
        tg = self._tg()
        return {"username": tg.connect(p.get("token"), p.get("url", ""))}

    def op_tg_disconnect(self, p):
        self._tg().disconnect()

    def op_tg_send(self, p):
        tg = self._tg()
        tg.remember_url(p.get("url", ""))
        return {"sent": tg.broadcast(p.get("audience") or "", p.get("text") or "",
                                     announce=bool(p.get("announce")),
                                     chat_id=p.get("chat_id"))}

    def op_tg_door_link(self, p):
        tg = self._tg()
        tg.remember_url(p.get("url", ""))
        return {"url": tg.door_link(p.get("person_id") or "")}

    def op_tg_read(self, p):
        w = self._tg().wire
        if p.get("all"):
            w.mark_all_read()
        else:
            w.mark_read(p.get("chat_id"))
        self.store.touch()

    def op_tg_register(self, p):
        """An entry from the bot. The same registration the landing page
        makes, carrying the account it came from — and the person, if the
        door ever linked that account — for the door to see."""
        cup = self.store.cups.get(p.get("cup_id") or "")
        if not cup:
            raise ValueError("Das gibt es nicht mehr.")
        if cup.registration != "open" or self.store.shows_console():
            raise ValueError("Dafür ist die Anmeldung gerade zu.")
        person = self.store.person_by_tg(p.get("tg_id"))
        if not person:
            self._whole_names(p, "Bitte Vor- und Nachnamen.")
        return self._take_registration(cup, p, tg_id=p["tg_id"],
                                       person_id=person.id if person else None,
                                       full_to="prewait")

    def _self_join(self, person, cup, kind, partner_name, tg_id=None):
        """Already checked in somewhere tonight, joining another cup that
        takes itself in all night (self_checkin) — the same immediate
        admission a venue walk-in gets, but for somebody already identified
        (a linked Telegram account, or a phone whose key the door's own
        check-in already gave it), so there is nobody to ask who they are.
        Shared by the bot (op_tg_join) and the web page (op_self_join).
        Refused everywhere self-checkin itself would refuse
        (`_checkin_closed`), so this opens nothing new."""
        s = self.store
        why = self._checkin_closed(cup)
        if why:
            raise ValueError(why)
        if self._in_cup("N:" + person.id, cup):
            return {"already": True, "cup": cup.name}
        listed = next((r for r in s.waiting_list(cup.id, "waitlist")
                       if person.id in (r.person_id, r.partner_person_id)), None)
        if listed:
            return {"already": True, "cup": cup.name, "waitlist": self.wait_place(listed)}
        reg = self._take_registration(cup, {"name": person.name, "kind": kind,
                                            "partner_name": partner_name},
                                      tg_id=tg_id, person_id=person.id, full_to="waitlist")
        if reg.get("possible_duplicate"):
            raise ValueError("Dieses Team steht schon auf der Liste.")
        rid = reg["registration_id"]
        r = s.registrations[rid]
        if r.status == "waitlist":
            out = self._checkin_listed(r, cup, "")
            if "entrant_id" in out:
                return {"name": person.name, "cup": out["cup"], "drawn": out["drawn"],
                        "entrant_id": out["entrant_id"]}
            return {"waitlist": out["waitlist"], "name": person.name, "cup": cup.name,
                    "desk": out["desk"]}
        if r.kind == "seeking" and not r.present:
            s.append("registration_update", {"id": r.id, "present": True})
        mate = s.registrations.get(r.matched_with or "")
        if r.kind == "seeking" and not (mate and mate.status == "pending"):
            return {"waiting": True, "name": r.name, "cup": cup.name}
        out = self.op_admit({"registration_id": rid})
        return {"name": person.name, "cup": out["cup"],
                "drawn": out["where"] == "entered", "entrant_id": out["entrant_id"]}

    def op_tg_join(self, p):
        """The bot's side of `_self_join`: the account is identified by its
        Telegram id."""
        person = self.store.person_by_tg(p.get("tg_id"))
        if not person:
            raise ValueError("Wir kennen dich hier noch nicht — melde dich zuerst an.")
        cup = self.store.cups.get(p.get("cup_id") or "")
        if not cup:
            raise ValueError("Das gibt es nicht mehr.")
        kind = {"p": "pair", "k": "seeking"}.get(p.get("kind"), "single")
        partner = " ".join(str(p.get("partner_name") or "").split())[:60]
        return self._self_join(person, cup, kind, partner, tg_id=p.get("tg_id"))

    def op_self_join(self, p):
        """The web page's side of `_self_join`: the phone already holds a
        key from checking in once tonight (tt/server.py `phone`), which is
        how it knows its own `person_id` — nothing it could have typed."""
        person = self.store.people.get(p.get("person_id") or "")
        if not person:
            raise ValueError("Wir kennen dich hier noch nicht.")
        cup = self.store.cups.get(p.get("cup_id") or "")
        if not cup:
            raise ValueError("Das gibt es nicht mehr.")
        kind = p.get("kind") if p.get("kind") in ("pair", "seeking") else "single"
        partner = " ".join(str(p.get("partner_name") or "").split())[:60]
        return self._self_join(person, cup, kind, partner)

    def op_tg_attach(self, p):
        """The web form's private link, opened in Telegram. Before the door
        it marks the entry; after, the entry was already witnessed, so the
        account becomes the person it was confirmed as."""
        s = self.store
        tok = p.get("token") or ""
        if p.get("partner"):
            return self._tg_attach_partner(tok, p)
        reg = next((r for r in s.registrations.values()
                    if tok and r.token == tok and r.status not in OFF_THE_LIST), None)
        if not reg:
            raise ValueError("unknown link")
        cup = s.cups.get(reg.cup_id)
        s.append("registration_update", {"id": reg.id, "tg_id": p["tg_id"]})
        e = s.entrants.get(reg.entrant_id or "")
        if reg.status == "confirmed" and e and e.player_ids[0] in s.players:
            self._link_tg(s.players[e.player_ids[0]].person_id, p["tg_id"],
                          p.get("tg_name", ""))
        return {"name": reg.name, "cup": cup.name if cup else ""}

    def _tg_attach_partner(self, tok, p):
        """The partner's link, opened in Telegram: their account becomes
        the partner slot's key, and once the door has let the pair in, the
        partner's person — so their table calls reach them too."""
        s = self.store
        reg = next((r for r in s.registrations.values()
                    if tok and r.partner_token == tok and r.status not in OFF_THE_LIST), None)
        if not reg:
            raise ValueError("unknown link")
        s.append("registration_update", {"id": reg.id, "partner_tg_id": p["tg_id"]})
        e = s.entrants.get(reg.entrant_id or "")
        if reg.status == "confirmed" and e and len(e.player_ids) == 2 \
                and e.player_ids[1] in s.players:
            self._link_tg(s.players[e.player_ids[1]].person_id, p["tg_id"],
                          p.get("tg_name", ""))
        cup = s.cups.get(reg.cup_id)
        return {"name": reg.partner_name, "partner": reg.name,
                "cup": cup.name if cup else ""}

    def op_tg_link(self, p):
        if p.get("person_id") not in self.store.people:
            raise ValueError("unknown person")
        if p.get("tg_id"):
            self._link_tg(p["person_id"], p["tg_id"], p.get("tg_name", ""))
        else:
            self.store.append("person_link", {"id": p["person_id"], "tg_id": None})

    def op_tg_detach(self, p):
        self.store.append("registration_update", {"id": p["id"], "tg_id": None})

    def op_tg_rsvp(self, p):
        self.store.append("registration_update", {"id": p["id"],
                                                  "rsvp": p.get("rsvp") or ""})

    # ------------------------------------------------------------- sandbox

    def sim_state(self):
        """What the More tab knows about the sandbox. Inside the live sim it
        is its own links, so whoever runs training from the sandbox's tab
        can hand them out without going back to the real console."""
        if self.is_sim:
            out = {"is_sim": True, "running": True, "kind": self.sim_kind}
            if self.sim_kind == "live":
                out["live"] = {"running": True, "keys": {
                    k: self.keys[k] for k in ("admin", "referee", "door")}}
            return out
        return {"is_sim": False, "running": bool(self.sim),
                **(self.sim.info() if self.sim else {}),
                "live": {"running": bool(self.live_sim),
                         **(self.live_sim.info() if self.live_sim else {})}}

    def op_sim_start(self, p):
        """Build a simulated evening and hand back the tab to open it in.

        Deliberately the only way in: the sandbox is created here, held here,
        and torn down here, so there is never a second one and never one
        nobody owns."""
        if self.is_sim:
            raise ValueError("you are already in the sandbox")
        sim = simulate.build(self, App,
                             per_cup=p.get("per_cup", 18),
                             rounds=p.get("rounds", 3),
                             seed=p.get("seed"))
        if self.sim:
            self.sim.close()          # only once the new one stood up
        self.sim = sim
        self.store.touch()
        return {"sim": self.sim_state()}

    def op_sim_stop(self, p):
        if self.is_sim:
            raise ValueError("you are already in the sandbox")
        if self.sim:
            self.sim.close()
            self.sim = None
        self.store.touch()
        return {"sim": self.sim_state()}

    def op_live_sim_start(self, p):
        """Open the live sim: empty, or with tonight's cups and tables in it
        and nobody entered. One at a time, and starting it never replaces one
        already running — people may be mid-match in there; stop it first."""
        if self.is_sim:
            raise ValueError("you are already in a sandbox")
        if self.live_sim:
            raise ValueError("a live sim is already running — stop it first")
        self.live_sim = simulate.start_live(self, App, copy=bool(p.get("copy")))
        self.store.touch()
        return {"sim": self.sim_state()}

    def op_live_sim_stop(self, p):
        """Stop the live sim and throw it away: its results, its people and
        its keys, so the links handed out for it stop working."""
        if self.is_sim:
            raise ValueError("you are already in a sandbox")
        ls, self.live_sim = self.live_sim, None
        if ls:
            ls.close(wipe=True)
        self.store.touch()
        return {"sim": self.sim_state()}

    def op_set_phase(self, p):
        """Pin the phase, or clear the pin and go back to the clock."""
        from .store import PHASES
        ph = p.get("phase") or ""
        if ph and ph not in PHASES:
            raise ValueError(f"unknown phase {ph!r}")
        self.store.append("event_meta", {"phase_pin": ph})

    ARCHIVES_KEPT = 3

    def archive(self, first_seq):
        """A past event for reading, or None. Built on demand and kept for a
        moment: an event that has ended cannot change, and a viewer polls."""
        try:
            first_seq = int(first_seq)
        except (TypeError, ValueError):
            return None
        with self.store.lock:
            hit = self._archives.get(first_seq)
            if hit:
                return hit
            st = self.store.archive_store(first_seq)
            if st is None:
                return None
            app = ArchiveApp(self, st, first_seq)
            if len(self._archives) >= self.ARCHIVES_KEPT:
                self._archives.pop(next(iter(self._archives)))
            self._archives[first_seq] = app
            return app

    def op_past_events(self, p):
        """Who played at every earlier event. Read-only: replays the log
        into a scratch store, so nothing here touches the live event."""
        return {"events": self.store.past_events()}

    def op_rewind(self, p):
        self.store.rewind(int(p["seq"]))
        self._archives.clear()      # a rewind can cut into a past event


class ArchiveApp(App):
    """A past event, opened for reading: the console over a store that was
    replayed to the moment the event ended and refuses every write.

    A subclass of App so state(), the board and every DTO are the code the
    live console runs — the archive cannot drift from what the night showed.
    What it does not do is own a data directory, run the dispatcher, or act:
    `act` says no before anything is looked at, and the store says no again
    underneath it."""

    def __init__(self, live, store, first_seq):
        self.data_dir = None
        self.store = store
        self.keys = live.keys
        self.is_sim = False
        self.sim_kind = ""
        self.is_archive = True
        self.first_seq = first_seq
        self.sim = None
        self.live_sim = None
        self._cache = {}
        self._desk_cache = {}
        self._reg_hits = {}
        self._checkin_hits = {}

    def act(self, role, op, p, actor=None):
        raise PermissionError("this is a past event — read only")


OP_LEVEL = {
    "add_player": 2, "update_player": 2, "add_team": 2, "update_entrant": 2,
    "set_table": 2, "remove_table": 2, "share_tables": 2, "lend_table": 2, "split_tables": 2,
    "add_format": 2, "update_format": 2, "start_format": 2, "remove_format": 2,
    "reset_format": 2, "swiss_cut_ko": 2, "open_cut_ko": 2, "set_resting": 1, "withdraw": 2,
    "add_cup": 2, "update_cup": 2, "remove_cup": 2, "merge_cups": 2,
    "join_queue": 1, "leave_queue": 1,
    "report": 1, "void_match": 1, "reopen_match": 1, "put_back": 2, "assign": 2, "queue_front": 2, "queue_move": 2, "queue_to_front": 2,
    "manual_match": 2, "manual_result": 1, "event_meta": 2, "event_text_preview": 2, "rewind": 2,
    "new_event": 2, "create_event": 2, "set_phase": 2, "past_events": 2,
    "register": 0, "update_registration": 2,
    "reg_view": 0, "reg_note": 0, "reg_cancel": 0, "reg_restore": 0,
    # only through the phone page's own door (/api/player), which counts them
    "checkin_info": 3, "checkin_find": 3,
    "sim_start": 2, "sim_stop": 2, "live_sim_start": 2, "live_sim_stop": 2,
    "merge_players": 2, "split_player": 2,
    "admit": 2, "add_registration": 2, "remove_entrant": 2, "remove_entrants": 2, "update_person": 2, "remove_person": 2, "add_from_directory": 2,
    "tg_connect": 2, "tg_disconnect": 2, "tg_send": 2, "tg_door_link": 2, "tg_read": 2,
    "tg_register": 3, "tg_join": 3, "self_join": 3, "tg_attach": 3, "tg_link": 3, "tg_detach": 3, "tg_rsvp": 3,
    "score_claim": 3, "score_answer": 3, "score_withdraw": 3, "no_show": 3, "leave_now": 3, "not_played": 3, "table_free": 3, "checkin": 3,
    "score_fix": 3, "claim_dismiss": 1,
    "leave_list": 3, "release_no_shows": 2, "challenge": 3, "challenge_answer": 3, "ref_challenge": 1, "ref_challenge_cancel": 1, "to_waitlist": 2, "take_in": 2,
}

# The door key is not a rung on the ladder above: it runs who is in the
# event — check-in, walk-ins, the roster, the directory — and nothing about
# how it is played. So it gets a list rather than a level. Scoring, draws,
# cups, tables, the log, merging cups and forgetting people stay with admin.
DOOR_OPS = frozenset({
    "admit", "add_registration", "update_registration",
    "update_player", "update_entrant",
    "set_resting", "withdraw", "remove_entrant",
    "add_from_directory", "merge_players", "split_player",
    # the QR code that links somebody's Telegram at the door: witnessing
    # who is standing there is the door's job (docs/telegram.md)
    "tg_door_link",
    # the waiting lists: the door frees the places of those who never came
    "release_no_shows", "to_waitlist", "take_in",
})

# An entry that is none of these is off the list: a no-show, a duplicate the
# door cleared, or one cancelled with its link. The bot counts it as gone.
OFF_THE_LIST = ("dropped", "duplicate", "cancelled", "lapsed")

# Ops that talk to Telegram and so must not hold the store lock while they
# wait, and the editor's preview, which never touches the store at all.
UNLOCKED = {"tg_connect", "tg_disconnect", "tg_send", "tg_door_link", "tg_read",
            "event_text_preview"}


class Handler(BaseHTTPRequestHandler):
    app: App = None
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def _send(self, code, body, ctype="application/json; charset=utf-8", etag=None,
              cache="no-store"):
        if isinstance(body, (dict, list)):
            body = json.dumps(body).encode()
        elif isinstance(body, str):
            body = body.encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        # with an ETag the browser may keep a copy, but must ask before using
        # it: a 304 is a few bytes where the full answer was the whole page
        self.send_header("Cache-Control", "no-cache" if etag and cache == "no-store" else cache)
        if etag:
            self.send_header("ETag", etag)
        self.end_headers()
        self.wfile.write(body)

    def _token(self, q):
        t = self.headers.get("X-Key") or ""
        if not t and "token" in q:
            t = q["token"][0]
        return t

    def _route(self, q, body=None):
        """Which event this request is talking about: the real one, a
        sandbox, or a past event opened for reading. A tab asks for its
        target on every single request it makes, so they can never be
        confused for one another by a stale header or a cached page —
        `sim=1` and `past=` are not modes anything is left in.

        Asking for a sandbox that is not there, or an archive the caller may
        not read, or one that does not exist, is a 404 rather than a quiet
        fall back to the live event, which is the one failure that would
        matter: a tab that thinks it is looking at the past, entering real
        results."""
        live = type(self).app
        past = q.get("past", [""])[0] or (body or {}).get("past") or ""
        if past:
            token = self._token(q) or (body or {}).get("token", "")
            if live.role_for(token) != "admin":
                return None
            return live.archive(past)
        return sim_target(live, q.get("sim", [""])[0] or str((body or {}).get("sim") or ""))

    def do_GET(self):
        u = urlparse(self.path)
        q = parse_qs(u.query)
        path = u.path

        self.app = self._route(q)
        if self.app is None:
            if path.startswith("/api/"):
                return self._send(404, {"error": "not available — no such sim or past event"})
            # the page itself still loads; it will say so once it polls
            self.app = type(self).app

        if path == "/api/state":
            role = self.app.role_for(self._token(q))
            v, body = self.app.state_json(role)
            tag = f'W/"{v}-{role}"'
            if self.headers.get("If-None-Match") == tag:
                self.send_response(304)
                self.send_header("ETag", tag)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            return self._send(200, body, etag=tag)

        if path == "/api/public":
            return self._send(200, self.app.public_state())

        if path == "/api/desk":
            role = self.app.role_for(self._token(q))
            if role not in ("admin", "door"):
                return self._send(403, {"error": "the desk needs the admin or door link"})
            v, body = self.app.desk_json(role)
            tag = f'W/"desk-{v}-{role}-{int(bool(self.app._tg_name()))}"'
            if self.headers.get("If-None-Match") == tag:
                self.send_response(304)
                self.send_header("ETag", tag)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            return self._send(200, body, etag=tag)

        # The registration desk: its own page, on the admin or the door key —
        # and the whole of what the door link opens. The key is checked by
        # /api/desk and /api/action, not here; the page is only markup.
        if re.fullmatch(r"/[ad]/[^/]+/desk|/d/[^/]+/?", path):
            return self._static("desk.html")

        if path == "/api/stream":
            return self._stream()

        if path == "/board":
            return self._static("board.html")

        # the phone page's service worker has to come from the root to be
        # allowed to look after the root; and the manifest that lets an
        # iPhone add the page to its home screen, which is where iOS allows
        # pushes from
        if path == "/sw.js":
            return self._static("sw.js")
        if path == "/manifest.webmanifest":
            return self._static("manifest.webmanifest")
        # the poster's QR code: the phone page, which keeps the venue code
        # for the evening (tt/static/mobile.js)
        if path == "/checkin":
            v = re.sub(r"[^A-Za-z0-9_-]", "", q.get("v", [""])[0])[:20]
            # a cup's own poster names the cup, so the phone opens straight
            # on its form (docs/plan-door-challenge-friction.md 1a)
            c = re.sub(r"[^A-Za-z0-9_-]", "", q.get("c", [""])[0])[:20]
            self.send_response(302)
            self.send_header("Location", ("/?v=" + v + ("&c=" + c if c else "")) if v else "/")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return

        if path == "/print":
            return self._print_page(q)

        if path == "/api/qr.svg":
            return self._qr(q.get("u", [""])[0])

        if path.startswith("/static/"):
            return self._static(path[len("/static/"):])

        if path == "/join" or re.fullmatch(r"/me/[A-Za-z0-9_-]+/?", path):
            return self._site_page()

        if path == "/tg":
            return self._static("me.html")

        if path == "/api/me":
            return self._me()

        if path == "/api/player":
            return self._player(q)

        # Role-scoped entry points always get the console: an admin holding
        # the key wants the console whatever phase the event is in. The key
        # is in the path on this first load — the client only starts sending
        # it as a header once the page it is asking for is running — so the
        # prefix is what we have to go on here.
        #
        # The bare root is phase-driven: the site before the doors open, the
        # console once they have.
        if path.startswith(("/a/", "/r/")):
            return self._static("index.html")
        flags = parse_qs(u.query, keep_blank_values=True)
        if "past" in q or "console" in flags:
            # the archive keeps the console, which knows how to ask for it;
            # `console` is the way to the console's public view on purpose
            return self._static("index.html")
        if q.get("sim", [""])[0] in ("1", "live"):
            # the sandbox as a phone sees it: the same mobile page, asking
            # for the sim on every request (tt/static/mobile.js). Always the
            # page, even with no sim running — it says so itself
            return self._static("live.html")
        if self.app.store.shows_console():
            # the bare root on a phone in the hall: the mobile page (see
            # docs/mobile-redesign.md)
            return self._static("live.html")
        return self._site_page()

    def do_POST(self):
        u = urlparse(self.path)
        q = parse_qs(u.query)
        if u.path == "/api/me":
            return self._me(post=True)
        if u.path == "/api/player":
            return self._player(q, post=True)
        if u.path != "/api/action":
            return self._send(404, {"error": "not found"})
        n = int(self.headers.get("Content-Length", 0))
        try:
            body = json.loads(self.rfile.read(n) or b"{}")
        except Exception:
            return self._send(400, {"error": "bad json"})
        self.app = self._route(q, body)
        if self.app is None:
            return self._send(404, {"error": "not available — no such sim or past event"})
        role = self.app.role_for(self._token(q) or body.get("token", ""))
        if body.get("op") == "register" and role == "public" \
                and not self.app.registration_allowed(self.client_address[0]):
            return self._send(429, {"error": "too many entries from here just now — "
                                             "give it a few minutes"})
        try:
            out = self.app.act(role, body["op"], body.get("data", {}))
        except PermissionError as e:
            return self._send(403, {"error": str(e)})
        except KeyError as e:
            return self._send(404, {"error": f"not found: {e}"})
        except Exception as e:
            return self._send(400, {"error": str(e)})
        return self._send(200, {"ok": True, **out})

    def _me(self, post=False):
        """The Mini App's own door: whoever Telegram signed this request for,
        and only them. Always the live event — the sandbox has no bot."""
        from . import me
        tg = type(self).app.telegram
        if not tg or not tg.on:
            return self._send(404, {"error": "Telegram ist hier nicht eingerichtet."})
        user = me.verify(self.headers.get("X-Tg-Init") or "", tg.cfg.get("token", ""))
        if not user:
            return self._send(401, {"error": "Öffne das bitte über Telegram."})
        if tg.wire.chat(user["id"]) is None:
            tg.wire.upsert_chat(user)          # opened the app before the chat
            tg.changed()
        if not post:
            return self._send(200, me.view(tg, user["id"]))
        n = int(self.headers.get("Content-Length", 0))
        try:
            body = json.loads(self.rfile.read(n) or b"{}")
        except Exception:
            return self._send(400, {"error": "bad json"})
        try:
            return self._send(200, me.act(tg, user, body.get("op") or "", body.get("data")))
        except (ValueError, KeyError, PermissionError) as e:
            return self._send(400, {"error": str(e).strip("'\"")})
        except Exception as e:             # a player's phone gets a sentence, not a reset
            print("[me]", repr(e), flush=True)
            return self._send(500, {"error": "Da ist etwas schiefgegangen."})

    def _player(self, q, post=False):
        """The phone page's own door, for whoever this phone says it is.
        The live event, or the sandbox when the page asks for it with
        `sim=1` — never an archive. In the sandbox there is no poster to
        scan, so every phone holds the sim's code: picking a name, checking
        in, breaks and scores all work as they would in the hall."""
        app = type(self).app
        sim = q.get("sim", [""])[0]
        if sim:
            app = sim_target(app, sim)
            if app is None:
                return self._send(404, {"error": "not available — no such sim or past event"})
        body = {}
        if post:
            n = int(self.headers.get("Content-Length", 0))
            try:
                body = json.loads(self.rfile.read(n) or b"{}")
            except Exception:
                return self._send(400, {"error": "bad json"})
        key = self.headers.get("X-Player") or q.get("key", [""])[0] or body.get("key", "")
        try:
            if body.get("op") == "checkin" and \
                    not app.registration_allowed(self.client_address[0],
                                                 app.CHECKIN_BURST, "checkin"):
                return self._send(429, {"error": "too many check-ins from here just now — "
                                                 "give it a few minutes"})
            host = self.headers.get("Host") or ""
            proto = self.headers.get("X-Forwarded-Proto") or ""
            origin = f"{proto}://{host}" if proto and host else ""
            code = body.get("code") or q.get("v", [""])[0]
            if sim:
                with app.store.lock:
                    code = app.checkin_code()
            out = phone(app, key, body.get("op") or "", body.get("data") or {}, post, origin,
                        str(code or "")[:20])
        except PermissionError as e:
            return self._send(403, {"error": str(e)})
        except (ValueError, KeyError) as e:
            return self._send(400, {"error": str(e).strip("'\"")})
        return self._send(200, out)

    def _stream(self):
        """Server-sent events. Pushes a version number the moment anything
        changes, so a referee saving a score updates every other screen in the
        room immediately instead of up to two seconds later."""
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("X-Accel-Buffering", "no")     # tell proxies not to buffer
        self.send_header("Connection", "close")
        self.end_headers()
        last, started, beat = None, time.time(), 0.0
        try:
            while time.time() - started < 900:          # recycle every 15 min
                v = self.app.store.version
                now = time.time()
                if v != last:
                    last = v
                    self.wfile.write(f"data: {v}\n\n".encode())
                    self.wfile.flush()
                    beat = now
                elif now - beat > 20:                   # keep proxies from timing out
                    self.wfile.write(b": ping\n\n")
                    self.wfile.flush()
                    beat = now
                time.sleep(0.25)
        except (BrokenPipeError, ConnectionResetError, OSError):
            return

    def _qr(self, url):
        try:
            import segno
        except ImportError:
            return self._send(501, "install segno for QR codes", "text/plain")
        if not url.startswith(("http://", "https://")):
            return self._send(400, "bad url", "text/plain")
        import io
        try:
            buf = io.BytesIO()          # segno writes bytes, not text
            segno.make(url, error="m").save(
                buf, kind="svg", scale=8, border=2, dark="#10211f",
                light="#ffffff", svgclass=None, lineclass=None)
            svg = buf.getvalue().decode()
        except Exception as e:
            return self._send(500, f"could not build a QR code: {e}", "text/plain")
        self._send(200, svg, "image/svg+xml")

    def _site_page(self):
        """The landing page, with its head filled in from the event.

        Pasted into a club chat, a bare link is a bare link — these tags are
        what turn it into a card with the name, the date and the blurb, which
        is most of what advertising an event actually is."""
        s = self.app.store
        ev = s.event
        name = ev.get("name") or "Table tennis"
        bits = []
        ts = s.starts_at_ts()
        if ts:
            bits.append(time.strftime("%A %d %B, %H:%M", time.localtime(ts)))
        if ev.get("venue"):
            bits.append(ev["venue"])
        short = programme.teaser(ev.get("blurb"))
        desc = short or " · ".join(bits) or "Table tennis"
        if bits and short:
            desc = " · ".join(bits) + " — " + desc
        esc = lambda t: (str(t).replace("&", "&amp;").replace("<", "&lt;")
                         .replace(">", "&gt;").replace('"', "&quot;"))
        meta = (
            f'<title>{esc(name)}</title>\n'
            f'<meta name="description" content="{esc(desc)}">\n'
            f'<meta property="og:type" content="website">\n'
            f'<meta property="og:title" content="{esc(name)}">\n'
            f'<meta property="og:description" content="{esc(desc)}">\n'
            f'<meta name="twitter:card" content="summary">\n'
            f'<meta name="twitter:title" content="{esc(name)}">\n'
            f'<meta name="twitter:description" content="{esc(desc)}">'
        )
        path = os.path.join(STATIC, "site.html")
        with open(path, encoding="utf-8") as fh:
            html = fh.read()
        html = html.replace("<!--META-->", meta)
        self._send(200, html, "text/html; charset=utf-8")

    def _print_page(self, q):
        """A sheet to print and tape to the wall."""
        base = q.get("base", [""])[0] or ""
        ev = self.app.store.event
        name = ev.get("name") or "Table tennis"
        # two posters, one page: the live link for the wall during the
        # evening, and the event itself for the noticeboard beforehand
        announce = q.get("mode", [""])[0] == "event"
        # the self check-in poster carries the venue code, so it is only
        # printed for somebody holding the admin or door key
        checkin = q.get("mode", [""])[0] == "checkin"
        if checkin:
            if self.app.role_for(self._token(q)) not in ("admin", "door"):
                return self._send(403, "the check-in poster needs the admin or door link",
                                  "text/plain")
            cup = self.app.store.cups.get(q.get("cup", [""])[0] or "")
            if cup:
                return self._cup_poster(cup, base)
            base = base.rstrip("/") + "/checkin?v=" + self.app.checkin_code() if base else ""
        ts = self.app.store.starts_at_ts()
        when = time.strftime("%A %d %B · %H:%M", time.localtime(ts)) if ts else ""
        lead = ("Scan to see what is on and enter your name"
                if announce else
                ("Hier scannen und selbst einchecken · Scan to check yourself in"
                 if self.app.checkin_cups() else
                 "Hier scannen: Pause, Ergebnisse, Tischaufrufe · Scan for breaks, results and calls")
                if checkin else
                "Scan for live tables, the queue and results")
        detail = ""
        if announce:
            detail = "".join(
                f'<div class="detail">{x}</div>'
                for x in (when, ev.get("venue") or "", programme.teaser(ev.get("blurb"))) if x)
        has_qr = True
        try:
            import segno  # noqa
        except ImportError:
            has_qr = False
        from urllib.parse import quote
        qr = (f'<img src="/api/qr.svg?u={quote(base, safe="")}" '
              f'alt="QR code" style="width:330px;height:330px">'
              ) if (has_qr and base) else ""
        html = f"""<!doctype html><meta charset="utf-8">
<title>{name}</title>
<link href="https://fonts.googleapis.com/css2?family=Syne:wght@400..800&display=swap" rel="stylesheet" media="print" onload="this.media='all'">
<style>
 body{{font-family:"Syne",ui-sans-serif,system-ui,sans-serif;color:#0a0a0a;background:#fff;
      margin:0;display:flex;min-height:100vh;align-items:center;justify-content:center}}
 .sheet{{text-align:center;padding:40px}}
 h1{{font-size:38px;font-weight:800;margin:0 0 6px;letter-spacing:-.03em}}
 p{{color:#5f5f5f;margin:0 0 28px;font-size:17px}}
 .url{{font-size:23px;margin-top:22px;font-weight:700;color:#d8241a;word-break:break-all}}
 .detail{{font-size:19px;margin-bottom:8px;max-width:30em}}
 .detail:last-of-type{{color:#5f5f5f;font-size:16px;margin-bottom:24px}}
 @media print{{.sheet{{padding:0}}}}
</style>
<div class="sheet"><h1>{name}</h1>
<p>{lead}</p>
{detail}
{qr}<div class="url">{"" if (checkin and qr) else base.replace('https://','')}</div></div>"""
        self._send(200, html, "text/html; charset=utf-8")

    def _cup_poster(self, cup, base):
        """One cup's own door poster (docs/plan-door-challenge-friction.md
        1a): portrait A4 in the paint language, the cup's name, a big QR code
        that opens the phone straight on this cup's form, and three steps.
        Only reached by somebody holding the admin or door key: the code on
        it is tonight's venue code."""
        from urllib.parse import quote
        from html import escape
        url = (base.rstrip("/") + "/checkin?v=" + self.app.checkin_code()
               + "&c=" + quote(cup.id)) if base else ""
        try:
            import segno  # noqa
            has_qr = True
        except ImportError:
            has_qr = False
        qr = (f'<img class="qr" src="/api/qr.svg?u={quote(url, safe="")}" alt="QR code">'
              if has_qr and url else
              f'<div class="url">{escape(url.replace("https://", ""))}</div>')
        pair = cup.entry == "pair"
        steps = ["Scannen",
                 ("Angemeldet? Namen tippen. Neu? Beide Namen eintragen." if pair else
                  "Angemeldet? Namen tippen. Neu? Vor- und Nachnamen eintragen."),
                 ("Fertig \u2014 die Wand ruft euch auf." if pair else
                  "Fertig \u2014 die Wand ruft dich auf.")]
        full = ("Voll? Ihr kommt automatisch auf die Warteliste." if pair else
                "Voll? Du kommst automatisch auf die Warteliste.")
        ev = escape(self.app.store.event.get("name") or "")
        html = f"""<!doctype html><meta charset="utf-8">
<title>{escape(cup.name)}</title>
<link rel="stylesheet" href="/static/fonts.css">
<style>
 @page{{size:A4 portrait;margin:0}}
 *{{box-sizing:border-box}}
 html,body{{margin:0;background:#EDE6DB;color:#1B1B1B}}
 body{{font-family:"Archivo",ui-sans-serif,system-ui,sans-serif;-webkit-print-color-adjust:exact;print-color-adjust:exact}}
 .sheet{{width:210mm;min-height:297mm;margin:0 auto;padding:18mm 16mm;display:flex;flex-direction:column;gap:8mm}}
 .ev{{font:700 14pt/1 "Archivo",sans-serif;letter-spacing:.08em;text-transform:uppercase;color:#5B5750;margin:0}}
 h1{{font:800 54pt/.92 "Syne",sans-serif;letter-spacing:-.04em;margin:0;border-top:3mm solid #1B1B1B;padding-top:6mm}}
 h1 i{{font-style:normal;color:#E8262A}}
 .qr{{width:120mm;height:120mm;align-self:center;background:#F5F0E8;padding:5mm}}
 .url{{font:700 18pt/1.2 "Syne",sans-serif;color:#E8262A;word-break:break-all;align-self:center}}
 ol{{margin:0;padding:0;list-style:none;display:grid;gap:5mm;counter-reset:s}}
 li{{counter-increment:s;display:grid;grid-template-columns:16mm 1fr;align-items:baseline;font:600 19pt/1.2 "Archivo",sans-serif}}
 li::before{{content:counter(s);font:800 30pt/1 "Syne",sans-serif;color:#E8262A}}
 .full{{margin-top:auto;font:700 16pt/1.25 "Archivo",sans-serif;border-top:.6mm solid rgba(27,27,27,.25);padding-top:5mm}}
 @media screen{{.sheet{{box-shadow:0 0 0 1px rgba(27,27,27,.13)}}}}
</style>
<div class="sheet">
 <p class="ev">{ev}</p>
 <h1>{escape(cup.name)}<i>.</i></h1>
 {qr}
 <ol>{"".join(f"<li>{escape(x)}</li>" for x in steps)}</ol>
 <p class="full">{escape(full)}</p>
</div>"""
        self._send(200, html, "text/html; charset=utf-8")

    def _static(self, rel):
        rel = rel.lstrip("/") or "index.html"
        p = os.path.normpath(os.path.join(STATIC, rel))
        if not p.startswith(STATIC) or not os.path.isfile(p):
            return self._send(404, "not found", "text/plain")
        ctype = mimetypes.guess_type(p)[0] or "application/octet-stream"
        # Kept by the browser and checked on each load (no-cache + ETag), so a
        # phone opening the page again gets 304s instead of the fonts, the
        # script and the textures all over again — and still never runs an
        # old copy after an update. Fonts and images do not change in place.
        st = os.stat(p)
        tag = f'W/"{st.st_mtime_ns:x}-{st.st_size:x}"'
        fixed = rel.startswith("fonts/") or ctype.startswith("image/")
        cache = "public, max-age=86400" if fixed else "no-cache"
        if self.headers.get("If-None-Match") == tag:
            self.send_response(304)
            self.send_header("ETag", tag)
            self.send_header("Cache-Control", cache)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        with open(p, "rb") as fh:
            data = fh.read()
        self._send(200, data, ctype + ("; charset=utf-8" if "text" in ctype
                                       or "javascript" in ctype else ""),
                   etag=tag, cache=cache)


mimetypes.add_type("font/woff2", ".woff2")       # self-hosted fonts (tt/static/fonts)
mimetypes.add_type("application/manifest+json", ".webmanifest")


def phone_view(app, pid, code=""):
    """What a phone needs on top of the public state: who it is, which of
    the entries are theirs, the scores waiting on them, and what the
    evening lets players do for themselves. Checking in is only offered to
    a phone holding tonight's code from the poster (App.venue_ok)."""
    s = app.store
    m, _ = play.live_match(s, pid) if pid else (None, None)
    venue = app.venue_ok(code)
    out = {"scores": bool(m and s.match_rule(m, "player_scores")),
           "auto_min": int(s.match_rule(m, "score_auto_min") or 0) if m else 0,
           # whether this phone can act, and whether tonight lets it at all:
           # with self_run and no venue, the page says to scan the poster
           "venue": venue, "self_run": bool(app.self_run_cups()),
           # `expecting`: whether anybody signed up ahead is still to check
           # in here — only yes or no, never who — so a phone on an evening
           # nobody signed up for opens straight on the walk-in form
           "checkin": [{"id": c.id, "name": c.name, "entry": c.entry,
                        "full": not s.cup_has_room(c),
                        "expecting": any(r.status in ("pending", "prewait", "lapsed")
                                         for r in s.regs_for_cup(c.id, status=None))}
                       for c in app.checkin_cups() if not app._checkin_closed(c)]
                      if venue else [],
           "me": None, "confirm": [], "reported": [], "no_show_after": play.NO_SHOW_AFTER,
           # the key a browser subscribes with, when this server sends pushes
           "push_key": app.push.public if app.push else ""}
    if pid:
        who = s.people[pid]
        out["me"] = {"person_id": pid, "name": who.name,
                     "entrants": [e.id for e in play.entrants_of(s, pid)]}
        out["confirm"], out["reported"] = play.pending(app, pid)
        out["fixable"] = play.fix_view(app, pid)
        out["disputed"] = play.disputed(app, pid)
        out["mine_results"] = play.my_results(app, pid)
        out["rules"] = play.rules_for(s, pid)
        # on a live waiting list, or checked in alone waiting for a partner
        out["waiting"] = app.waiting_for(pid)
        out["challenges"] = app.challenge_view(pid)
        # breaks while somebody waits for a place (round 2): when each ends,
        # which cups would limit one, and who already lost their place to it
        ents = play.entrants_of(s, pid)
        out["breaks"] = {e.id: d for e in ents for d in [app.break_deadline(e)] if d}
        out["break_limit"] = sorted({e.cup_id for e in ents if s.cups.get(e.cup_id)
                                     and app._list_waiting_since(s.cups[e.cup_id]) is not None})
        out["break_out"] = [e.id for e in ents if e.id in s.break_out]
        # open play cut to a knockout: in it, playing on for fun, or done
        ko = {}
        for e in ents:
            cup = s.cups.get(e.cup_id)
            f = s.formats.get(cup.format_id or "") if cup else None
            if f and f.kind == "open_play" and f.phase == "ko":
                ko[e.id] = "in" if e.id in (f.config.get("ko_seeds") or []) else f.ko_rest()
        out["ko"] = ko
        # already checked into something tonight: the other self-checkin
        # cups still open that this person has not joined yet — "also join"
        if venue:
            # in it, or waiting for a place in it, is not something to join
            mine = {e.cup_id for e in play.entrants_of(s, pid)} | {w["cup_id"] for w in out["waiting"]}
            out["joinable"] = [{"id": c.id, "name": c.name, "entry": c.entry,
                                "full": not s.cup_has_room(c)}
                               for c in app.checkin_cups()
                               if c.id not in mine and not app._checkin_closed(c)]
    return out


def phone(app, key, op, d, post, origin="", code=""):
    """One request from a phone page. Without a key it can only look and
    say who it is; with one it acts as that person (tt/play.py)."""
    s = app.store
    pid = app.person_for_key(key) if key else None
    if key and not pid:
        raise PermissionError("this phone's name is not known here any more — pick it again")
    if pid:
        app._phones[pid] = time.time()
    if not post:
        with s.lock:
            return phone_view(app, pid, code)
    toast = ""
    out = {}
    with s.lock:
        venue = app.venue_ok(code)
    d = dict(d, code=code)
    if op == "claim_name":
        # trust, as at the desk: a phone says whose it is — but only in the
        # hall, on a night that lets players act (the poster's code)
        if not venue or not app.self_run_cups():
            raise PermissionError("Scanne den Code im Saal — dann kannst du hier Pause machen "
                                  "und Ergebnisse eintragen.")
        with s.lock:
            p = s.players.get(d.get("player_id") or "")
            if not p or not p.person_id or p.person_id not in s.people:
                raise ValueError("that name is not on tonight's list")
            pid = p.person_id
        app._phones[pid] = time.time()
        out["key"] = app.player_key(pid)
    elif op == "find":
        # the names still expected that start with what was typed — never
        # the whole list (op_checkin_find)
        out["found"] = app.act("system", "checkin_find", d)["found"]
    elif op == "mine":
        # which of the entries this phone made are still to check in
        out["mine"] = app.act("system", "checkin_info", d)["mine"]
    elif op == "checkin":
        r = app.act("system", "checkin", d, actor="phone")
        out["checkin"] = {k: r.get(k) for k in ("name", "cup", "drawn", "already", "waiting",
                                                "token", "telegram", "waitlist", "desk", "closed")}
        if r.get("person_id"):
            pid = r["person_id"]
            app._phones[pid] = time.time()
            out["key"] = app.player_key(pid)
            out["player_id"] = r.get("player_id")
            out["entrant_id"] = r.get("entrant_id")
        toast = ("waitlist" if r.get("waitlist") else
                 "in" if r.get("person_id") and not r.get("already") else "")
    elif not pid:
        raise PermissionError("pick your name first")
    elif op in ("rest", "leave"):
        with s.lock:
            mine = {e.id: e for e in play.entrants_of(s, pid)}
            e = mine.get(d.get("eid"))
            # coming and going is the players' own only where they check
            # themselves in; anywhere else it is the desk's
            ours = bool(e) and s.cup_rule(e.cup_id, "self_checkin")
        if not e:
            raise PermissionError("only they can change that")
        if not ours:
            raise PermissionError("Pause und Gehen sagst du hier bitte am Eingang.")
        if op == "rest":
            e = app.store.entrants.get(d["eid"])
            at_table = bool(e) and app.entrant_status(e) == "playing"
            app.act("system", "set_resting", {"entrant_id": d["eid"], "resting": bool(d.get("on"))}, actor="phone")
            if at_table:
                # at the table it is a break once this match is over
                toast = "rest_after_on" if d.get("on") else "rest_after_off"
        else:
            # coming back to a full cup: the back of the live list, not the
            # place somebody waiting has taken since
            r = app.act("system", "withdraw", {"entrant_id": d["eid"], "withdrawn": bool(d.get("on")),
                                               "queue": True}, actor="phone")
            if r.get("waitlist"):
                out["waitlist"] = r["waitlist"]
                toast = "waitlist"
        toast = toast or op + ("_on" if d.get("on") else "_off")
    elif op == "challenge":
        r = app.act("system", "challenge", {"person_id": pid, "to": d.get("to") or ""}, actor="phone")
        toast = "challenge_" + r["state"]
    elif op == "challenge_answer":
        r = app.act("system", "challenge_answer", {"person_id": pid, "id": d.get("id"),
                                                   "yes": bool(d.get("yes")),
                                                   "withdraw": bool(d.get("withdraw"))}, actor="phone")
        toast = "challenge_" + r["state"]
    elif op == "unwait":
        # off a waiting list, from the phone it is on (nobody else's)
        app.act("system", "leave_list", {"person_id": pid, "id": d.get("id") or ""}, actor="phone")
        toast = "unwait"
    elif op == "join":
        # this phone already holds a key (it checked in once tonight), so
        # its person_id is not something it typed — straight into another
        # self-checkin cup, the web page's op_tg_join (tt/server.py _self_join)
        r = app.act("system", "self_join", {"person_id": pid, "cup_id": d.get("cup_id") or "",
                                            "kind": d.get("kind") or "single",
                                            "partner_name": d.get("partner_name") or ""}, actor="phone")
        out["join"] = {k: r.get(k) for k in ("name", "cup", "drawn", "already", "waiting", "entrant_id",
                                             "waitlist", "desk")}
        toast = "waitlist" if r.get("waitlist") else "waiting" if r.get("waiting") else "in" if r.get("entrant_id") and not r.get("already") else ""
    elif op == "score":
        r = app.act("system", "score_claim", {"person_id": pid, "via": "phone",
                                               "games": d.get("games") or [],
                                               "sets": d.get("sets")}, actor="phone")
        if r["status"] == "not_playing":
            raise ValueError("no match of yours is on a table")
        if r["status"] == "off":
            raise ValueError("results here are entered by the organisers")
        if r["status"] == "invalid":
            raise ValueError(f"that does not finish the match — it takes {r['need']} games")
        out["claim"] = r
        toast = r["status"]
    elif op == "confirm":
        r = app.act("system", "score_answer", {"person_id": pid, "claim_id": d.get("id"),
                                                "yes": bool(d.get("yes"))}, actor="phone")
        toast = r["status"]
    elif op == "fix":
        r = app.act("system", "score_fix", {"person_id": pid, "via": "phone",
                                             "match_id": d.get("match_id"),
                                             "games": d.get("games") or [],
                                             "sets": d.get("sets")}, actor="phone")
        if r["status"] == "invalid":
            raise ValueError(f"that does not finish the match — it takes {r['need']} games")
        out["fix"] = r
        toast = "fix_" + r["status"]
    elif op == "withdraw_claim":
        r = app.act("system", "score_withdraw", {"person_id": pid, "claim_id": d.get("id")}, actor="phone")
        toast = "withdrawn" if r["withdrawn"] else "gone"
    elif op == "not_played":
        app.act("system", "not_played", {"person_id": pid}, actor="phone")
        toast = "not_played"
    elif op == "table_free":
        app.act("system", "table_free", {"person_id": pid, "table": d.get("table")}, actor="phone")
        toast = "table_free"
    elif op == "leave_now":
        r = app.act("system", "leave_now", {"person_id": pid}, actor="phone")
        out["other"] = r["other"]
        toast = "leave_now"
    elif op == "no_show":
        r = app.act("system", "no_show", {"person_id": pid}, actor="phone")
        out["rested"] = r["rested"]
        toast = "no_show"
    elif op == "push_subscribe":
        if not app.push:
            raise ValueError("this server does not send pushes")
        app.push.subscribe(pid, d.get("sub") or {}, d.get("lang") or "en", origin)
        toast = "push_on"
    elif op == "push_unsubscribe":
        if app.push:
            app.push.unsubscribe(str(d.get("endpoint") or ""), pid)
        toast = "push_off"
    else:
        raise ValueError("unknown action")
    with s.lock:
        out["view"] = phone_view(app, pid, code)
    out["toast"] = toast
    return out


def sim_target(live, which):
    """The App a request's `sim=` asks for: "" the real event, "1" the
    preview sim, "live" the live sim. None when that one is not running —
    and never a quiet fall back to the real event, for the same reason as
    _route: a tab that thinks it is in a sandbox must not write to the night."""
    if not which:
        return live
    if which == "live":
        return live.live_sim.app if live.live_sim else None
    if which in ("1", "true", "True"):
        return live.sim.app if live.sim else None
    return None


def _sweeper(app):
    while True:
        time.sleep(5)
        try:
            app.sweep()
        except Exception as e:           # never let the clock take the server down
            print("[sweep]", repr(e), flush=True)
        # the live sim is played by real people, so the clock settles things
        # in there the way it does on the night
        ls = app.live_sim
        if ls:
            try:
                ls.app.sweep()
            except Exception as e:
                if app.live_sim is ls:      # not just one stopped mid-sweep
                    print("[sweep live sim]", repr(e), flush=True)


def lan_ip():
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("10.255.255.255", 1))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except Exception:
        return "127.0.0.1"


def serve(data_dir="data", host="0.0.0.0", port=8000):
    from .telegram import Bot
    app = App(data_dir)
    app.telegram = Bot(app, data_dir)
    app.telegram.start()             # does nothing until a token is set
    from .push import Push
    app.push = Push(app, data_dir)
    app.push.start()
    Handler.app = app
    threading.Thread(target=_sweeper, args=(app,), daemon=True).start()
    srv = ThreadingHTTPServer((host, port), Handler)
    ip = lan_ip()
    print(f"\n  Table tennis console\n")
    print(f"  Everyone   http://{ip}:{port}/")
    print(f"  Referees   http://{ip}:{port}/r/{app.keys['referee']}")
    print(f"  Door       http://{ip}:{port}/d/{app.keys['door']}")
    print(f"  Admin      http://{ip}:{port}/a/{app.keys['admin']}\n")
    if app.live_sim:
        k = app.live_sim.app.keys
        print(f"  Live sim   http://{ip}:{port}/a/{k['admin']}?sim=live  (still running)\n")
    print(f"  Data in {os.path.abspath(data_dir)}  (delete event.db to reset)\n")
    srv.serve_forever()
