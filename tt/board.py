"""Who plays next, and roughly when.

The point of this module is one question asked out loud all evening: "when am
I playing?". Answering it badly is worse than not answering it. So the board
commits to *order* and never to *place*.

Order is a promise that can be kept. It is read from the same function the
dispatcher seats matches with, so what a spectator is shown is what actually
happens, not a second guess at it.

Place is not. Pre-assigning a table is what creates idle-table time: table 2
comes free but the next match is "on table 3", so table 2 waits. The table is
decided at the instant one frees up, and until then a match shows the set of
tables it could land on — which, when cups have reserved tables, is already a
definite answer.

Times are measured, not guessed: how long a match is actually taking tonight,
from the event log, divided by the tables serving that cup. They drift as the
evening speeds up or slows down, which is the point.
"""

ROUGH = 5 * 60          # round displayed times to five minutes


def _tables_serving(store, cup_id):
    return [n for n in store.tables_for_cup(cup_id)
            if not store.tables[n].paused]


def _range_label(nums):
    """[1,2,3] -> "Tisch 1-3"; [1,3,4,7] -> "Tisch 1, 3-4, 7".

    Which table you are on is the other half of "when am I playing", and a
    cup with its own tables can answer it exactly. Collapsing runs is what
    makes that readable across a hall instead of "table 1 or 2 or 3"."""
    nums = sorted(nums)
    if not nums:
        return "Kein Tisch"
    runs, start, prev = [], nums[0], nums[0]
    for n in nums[1:]:
        if n == prev + 1:
            prev = n
            continue
        runs.append((start, prev))
        start = prev = n
    runs.append((start, prev))
    parts = [str(a) if a == b else f"{a}\u2013{b}" for a, b in runs]
    return "Tisch " + ", ".join(parts)


def _reserved_for(store, cup_id, tables):
    """True when every table this cup can use is held for it, so naming
    them is a promise rather than a guess at the shared pool."""
    return bool(tables) and cup_id is not None and all(
        store.cup_of_table(store.tables[n]) == cup_id for n in tables)


def _share(store, cup_id, tables):
    """How many tables this cup can really expect to be using at once.

    Not the same as the tables it is allowed on. A cup with nothing reserved
    is competing for the shared pool, and saying "get ready" to everyone who
    could theoretically be on the next free table is how you get six people
    standing around while another cup plays on all three. Reserved tables
    count in full; shared ones are divided between the cups contending for
    them."""
    reserved = [n for n in tables if store.cup_of_table(store.tables[n]) == cup_id]
    shared = len(tables) - len(reserved)
    if not shared:
        return float(len(reserved))
    rivals = {store.cup_key(store.formats[i]) for i in store.format_order
              if i in store.formats and store.formats[i].status == "running"}
    return len(reserved) + shared / max(1, len(rivals))


def _eta(index, share, per, a_table_is_free):
    """Seconds until the match at this position is likely to start."""
    if share <= 0:
        return None
    waves = int(index // share)
    # if every table is busy, the first one off still has to finish; on
    # average that is half a match away
    head = 0 if a_table_is_free else per / 2
    return head + waves * per


def _round_to(seconds):
    if seconds is None:
        return None
    return int(round(seconds / ROUGH) * ROUGH // 60)


def cup_board(store, cup_id, app):
    """The running order for one cup: playing now, then everyone waiting."""
    running = [store.formats[i] for i in store.format_order
               if i in store.formats and store.formats[i].status == "running"
               and store.cup_key(store.formats[i]) == cup_id]
    running.sort(key=lambda f: (f.priority(), store.format_order.index(f.id)))

    tables = _tables_serving(store, cup_id)
    share = _share(store, cup_id, tables)
    per = store.median_match_seconds(cup_id)
    free = any(store.tables[n].match_id is None for n in tables)
    busy = store.busy_players()

    now = []
    for n in sorted(store.tables):
        t = store.tables[n]
        m = store.matches.get(t.match_id) if t.match_id else None
        if m and store.cup_key(store.formats.get(m.format_id)) == cup_id:
            now.append({"kind": "playing", "id": m.id, "table": n,
                        "a": app.side_name(m, "a"), "b": app.side_name(m, "b"),
                        "label": m.label, "started_ts": m.started_ts,
                        "challenge": bool(m.meta.get("challenge")),
                        # paused or being removed: this is its last match
                        "last": bool(t.paused),
                        # a result waiting for an answer: nobody asks "fertig?"
                        "entered": bool(store.open_claims(m)),
                        # a knockout round after open play's cut: the wall names it
                        "round": m.meta.get("round_name") if m.meta.get("phase") == "ko" else None})

    rows = []
    # scheduled fixtures first — they outrank open play for a table, so they
    # outrank it on the board too
    for f in running:
        # open play after its cut: the bracket is fixtures, even while the
        # others play on for fun from the line
        if f.uses_queue() and getattr(f, "phase", "") != "ko":
            continue
        for m in f.pending_fixtures(store):
            rows.append({
                "kind": "fixture", "id": m.id, "format_id": f.id, "format_name": f.name,
                "entrants": [m.entrant_a, m.entrant_b],
                "a": app.side_name(m, "a"), "b": app.side_name(m, "b"),
                "label": m.label, "scoring": m.scoring.to_dict(),
                "deferred": int(m.meta.get("deferred", 0)),
                "blocked": not (store.entrant_available(m.entrant_a, busy)
                                and store.entrant_available(m.entrant_b, busy)),
                "elsewhere": app.elsewhere(m.entrant_a) + app.elsewhere(m.entrant_b),
            })
    # then whoever is waiting in a queue. The match they will make is shown
    # as a pairing, worked out by the very function that will seat them, so
    # the board is not a second guess; the rest wait behind it as names
    # because a pairing that depends on results still to come is not real yet
    for f in running:
        if not f.uses_queue():
            continue
        if getattr(f, "phase", "") == "closing":
            continue                     # cut to a knockout: nobody new is paired
        free_play = getattr(f, "phase", "") == "ko"
        first = len(rows)
        qs = sorted([q for q in store.queue if q.format_id == f.id],
                    key=lambda q: (-q.passes, q.joined_seq))
        # scramble doubles draws four people a match, not two
        need = f.min_entries() if hasattr(f, "min_entries") else 2
        if len(qs) >= need:
            if getattr(f, "phase", "") == "ko" and hasattr(f, "_pair"):
                # free play after the cut: never the bracket's fixtures again
                seeds = set(f.config.get("ko_seeds") or [])
                qs = [q for q in qs if q.entrant_id not in seeds]
                prop = f._pair(store, busy, skip=seeds) or f._pair(store, busy, True, skip=seeds)
            else:
                prop = f.propose(store, busy) or f.propose(store, busy, force=True)
            # an accepted challenge goes on at its own place in the line,
            # below; proposed first only because nobody ahead of it has an
            # opponent free yet — the teams coming off a table will be. Shown
            # at the top it would push whoever is ahead back on the wall,
            # and then they would be called first anyway
            if prop and ((prop.create or {}).get("meta") or {}).get("challenge"):
                prop = None
            if prop and len(prop.entrants) >= 2:
                ents = list(prop.entrants)
                meta = (prop.create or {}).get("meta") or {}
                rows.append({
                    "kind": "pairing", "id": f"{f.id}:" + ":".join(ents),
                    "format_name": f.name, "entrants": ents,
                    "a": meta.get("name_a") or store.entrant_name(ents[0]),
                    "b": meta.get("name_b") or store.entrant_name(ents[1]),
                    "label": f.name, "blocked": False, "elsewhere": [],
                    # an accepted challenge (plan 2): the wall says so
                    "challenge": bool(meta.get("challenge")),
                })
                qs = [q for q in qs if q.entrant_id not in ents]
        wait = [{
                "kind": "waiting", "id": q.entrant_id, "format_name": f.name,
                "entrants": [q.entrant_id],
                "a": store.entrant_name(q.entrant_id), "b": None,
                "label": f.name, "_need": need,
                "blocked": not store.entrant_available(q.entrant_id, busy),
                "elsewhere": app.elsewhere(q.entrant_id),
            } for q in qs]
        # Fordern (round 2): an accepted challenge is one row, at the place
        # of whichever of the two is further back; with one side still on a
        # table, the other's row says whom they wait for (formats.OpenPlay)
        pairs = f.challenge_pairs(store) if hasattr(f, "challenge_pairs") else {}
        for cid, (x, y) in pairs.items():
            if x in store.opted_out or y in store.opted_out:
                continue
            ix = next((i for i, r in enumerate(wait) if r["id"] == x), None)
            iy = next((i for i, r in enumerate(wait) if r["id"] == y), None)
            if ix is not None and iy is not None:
                at = max(ix, iy) - 1
                blocked = wait[ix]["blocked"] or wait[iy]["blocked"]
                for i in sorted((ix, iy), reverse=True):
                    wait.pop(i)
                wait.insert(at, {
                    "kind": "pairing", "id": f"{f.id}:ch{cid}", "format_name": f.name,
                    "entrants": [x, y], "a": store.entrant_name(x), "b": store.entrant_name(y),
                    "label": f.name, "blocked": blocked, "elsewhere": [], "challenge": True})
            elif ix is not None or iy is not None:
                # "x fordert y" either way round; the row is the waiting side's
                i, me = (ix, x) if ix is not None else (iy, y)
                row = dict(wait[i], kind="pairing", entrants=[me], challenge=True,
                           after=True, blocked=True,
                           a=store.entrant_name(x), b=store.entrant_name(y))
                row.pop("_need", None)
                wait[i] = row
        rows.extend(wait)
        if free_play:                    # after the cut: for fun, counts for nothing
            for r in rows[first:]:
                r["free"] = True

    nxt = 0                      # the next match-slot nobody has yet
    fill = None                  # [slot, how many so far, how many it takes]
    for i, r in enumerate(rows):
        r["position"] = i + 1
        if r["kind"] == "waiting":
            need = r.pop("_need", 2)
            # a slot is taken by the first who waits for it: somebody waiting
            # alone ahead of a challenge is seated before it, with whoever
            # turns up for them, and the challenge gets the slot after
            if fill is None or fill[2] != need:  # or another queue's: a match of their own
                fill = [nxt, 0, need]
                nxt += 1
            r["_slot"] = fill[0]
            fill[1] += 1
            if fill[1] == fill[2]:
                fill = None
        else:
            r["_slot"] = nxt
            nxt += 1
    for r in rows:
        # how many matches go before this one — the number on a player's
        # phone. Order, not time, so it is exact.
        r["ahead"] = r["_slot"]
        secs = _eta(r.pop("_slot"), share, per, free)
        r["eta_min"] = _round_to(secs)
        r["tables"] = tables
        r["on_deck"] = (not r["blocked"]) and secs is not None and secs < per

    reserved = _reserved_for(store, cup_id, tables)
    return {
        "cup_id": cup_id,
        "playing": now,
        "up": rows,
        "tables": tables,
        # the set a match here could land on: named, because that is the
        # other half of the question, and a cup with its own tables can
        # answer it exactly. Only a cup that could turn up anywhere gets
        # the vague version.
        "tables_label": ("Alle Tische"
                         if not reserved and len(tables) == len(store.tables)
                         else _range_label(tables)),
        "reserved": reserved,
        "match_minutes": int(per // 60),
        # a match on a table longer than this has probably finished with
        # nobody entering it: the console and the wall say so (clients do the
        # clock, since this is cached per state)
        "overdue_after": overdue_after(store, cup_id, per),
        "waiting": sum(1 for r in rows if r["kind"] == "waiting"),
        "fixtures": sum(1 for r in rows if r["kind"] in ("fixture", "pairing")),
    }


def overdue_after(store, cup_id, per=None):
    """Seconds on a table after which a match has probably finished with
    nobody entering it: twice how long matches take tonight, and at least
    ten minutes more. The console and the wall say so from here, and the
    players' phones ask whether they are done (round 2: the clock asks,
    never decides)."""
    per = store.median_match_seconds(cup_id) if per is None else per
    return int(max(2 * per, per + 600))


def cup_board_cached(store, cup_id, app):
    """The running order for a cup, worked out once per state of the event.

    The Telegram layer asks "where is this player?" for every linked player
    after every result; computing the whole order once each time made that
    the most expensive thing the server did. The order is a function of the
    store alone, so it keys on its version. Callers must not change what
    they get back."""
    cache = getattr(store, "_board_cache", None)
    if cache is None or cache[0] != store.version:
        cache = store._board_cache = (store.version, {})
    if cup_id not in cache[1]:
        cache[1][cup_id] = cup_board(store, cup_id, app)
    return cache[1][cup_id]


def boards(store, app, limit=24):
    """One board per cup, plus one for anything not in a cup."""
    keys = []
    for fid in store.format_order:
        f = store.formats.get(fid)
        if f and f.status == "running":
            k = store.cup_key(f)
            if k not in keys:
                keys.append(k)
    out = []
    for k in keys:
        b = cup_board(store, k, app)
        b["total"] = len(b["up"])
        # the tail is nobody's next question, and forty phones refetching it
        # after every single result is how the wire bill gets paid twice
        b["up"] = b["up"][:limit]
        out.append(b)
    return out


def idle_reservations(store):
    """Reserved tables sitting empty while another cup has people waiting.

    Strict reservations are the right default — a spectator told "table 3,
    Cup B" should not find Cup A on it — but an idle reserved table with a
    queue next to it is worth an admin's attention rather than silence.
    """
    # one person alone is not a match: a queue only counts once it holds
    # enough people to make one, or the warning fires over a table nobody
    # could have used
    waiting = set()
    counts = {}
    for q in store.queue:
        f = store.formats.get(q.format_id)
        if f:
            counts.setdefault((store.cup_key(f), f.id), 0)
            counts[(store.cup_key(f), f.id)] += 1
    for (cup, fid), n in counts.items():
        need = store.formats[fid].min_entries() if hasattr(store.formats[fid], "min_entries") else 2
        if n >= need:
            waiting.add(cup)
    for m in store.matches.values():
        if m.status == "pending" and m.is_filled():
            waiting.add(store.cup_key(store.formats.get(m.format_id)))
    out = []
    for n, t in sorted(store.tables.items()):
        cup = store.cup_of_table(t)
        if cup is None or t.paused or t.match_id:
            continue
        others = [c for c in waiting if c != cup]
        if others:
            names = [store.cups[c].name for c in others if c in store.cups]
            out.append({"table": n, "cup_id": cup,
                        "waiting_for": names or ["another format"]})
    return out
