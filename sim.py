"""Plays complete events through every format and checks the invariants."""

import http.client, json, os, random, shutil, sys, tempfile, threading, time
from datetime import datetime, timedelta
from http.server import ThreadingHTTPServer
from tt.server import App, Handler
from tt import dispatch, formats, play, simulate
from tt.simulate import play_one, drain


def reseed():
    """Put both random sources back where a fresh run starts them. For a test
    whose checks depend on how the draws fall, so it sees the same draws in
    the full suite as it does on its own."""
    random.seed(7)
    formats._draw.seed(1)       # the Swiss round-one draw, so runs repeat


reseed()

# an October evening that is always still to come, so a scheduled event is
# announced (not already live) whenever the suite runs
FUTURE_START = f"{datetime.now().year + 1}-10-04T19:00"


def fresh():
    d = tempfile.mkdtemp()
    return App(d), d


def add_player(app, name, s, cup=None):
    return app.act("admin", "add_player", {"name": name, "strength": s, "solo": True,
                                           "cup_id": cup})["player_id"]


def add_pair(app, n1, s1, n2, s2, label=None, cup=None):
    return app.act("admin", "add_team",
                   {"name": label, "members": [[n1, s1], [n2, s2]],
                    "cup_id": cup})["entrant_id"]


# The two of these that the server also needs — a plausible result, and
# playing until the tables are empty — live in tt/simulate.py, which is where
# the sandbox uses them from. One copy, so a change to how a simulated match
# goes cannot be true here and false in the preview.


def check(cond, msg):
    if not cond:
        print("  FAIL:", msg)
        sys.exit(1)
    print("  ok:", msg)


# --------------------------------------------------------------- open play
def test_open_play():
    print("\n[open play, fixed pairs, wide strength spread]")
    app, d = fresh()
    ents = []
    spread = [9, 8.5, 8, 5, 5, 5, 5, 4.5, 2, 1]      # two outliers at each end
    for i, s in enumerate(spread):
        ents.append(add_pair(app, f"A{i}", s, f"B{i}", s, f"Pair {i} ({s})"))
    fid = app.act("admin", "add_format", {
        "kind": "open_play", "name": "Open",
        "config": {"mode": "pairs", "base_gap": 1.0, "widen_every": 3,
                   "avoid_rematch": True, "scoring": {"best_of": 3, "points_to": 11}},
    })["format_id"]
    app.act("admin", "start_format", {"id": fid})
    for e in ents:
        app.act("admin", "join_queue", {"entrant_id": e, "format_id": fid})

    for _ in range(40):
        for n in sorted(app.store.tables):
            play_one(app, n)

    s = app.store
    counts = {e: 0 for e in ents}
    gaps = []
    for m in s.done_matches():
        counts[m.entrant_a] += 1
        counts[m.entrant_b] += 1
        gaps.append(abs(s.entrant_strength(m.entrant_a) - s.entrant_strength(m.entrant_b)))
    print("   matches per pair:", sorted(counts.values()))
    print(f"   mean strength gap {sum(gaps)/len(gaps):.2f}, worst {max(gaps):.1f}")
    check(min(counts.values()) > 0, "nobody starved, including the 1 and the 9")
    check(max(counts.values()) - min(counts.values()) <= 16, "play is roughly evenly spread")
    if formats.USE_STRENGTH:            # parked: nothing pairs on strength yet
        check(sum(gaps) / len(gaps) < 1.8, "average pairing stays close in strength")
        check(max(gaps) <= 5.0, "even the worst pairing stays inside a sane spread")

    meets = {}
    for m in s.done_matches():
        k = frozenset((m.entrant_a, m.entrant_b))
        meets[k] = meets.get(k, 0) + 1
    print("   worst rematch count:", max(meets.values()))
    check(max(meets.values()) <= 9, "rematches stay bounded even in a lopsided field")
    shutil.rmtree(d)


def test_scramble():
    print("\n[open play, scramble doubles]")
    app, d = fresh()
    for i, s in enumerate([9, 8, 7, 6, 5, 5, 4, 3, 2, 1, 6, 7, 5, 4, 8, 3]):
        add_player(app, f"P{i}", s)
    fid = app.act("admin", "add_format", {
        "kind": "open_play", "name": "Scramble",
        "config": {"mode": "scramble", "base_gap": 1.0, "imbalance_lambda": 0.5,
                   "scoring": {"best_of": 3, "points_to": 11}},
    })["format_id"]
    app.act("admin", "start_format", {"id": fid})
    for e in app.store.entrants:
        app.act("admin", "join_queue", {"entrant_id": e, "format_id": fid})
    for _ in range(30):
        for n in sorted(app.store.tables):
            play_one(app, n)

    s = app.store
    played = {p: 0 for p in s.players}
    partners = {}
    for m in s.done_matches():
        check(len(m.side_a) == 2 and len(m.side_b) == 2, "") if False else None
        for side in (m.side_a, m.side_b):
            assert len(side) == 2
            partners[frozenset(side)] = partners.get(frozenset(side), 0) + 1
        for p in m.players():
            played[p] += 1
    print("   matches per player:", sorted(played.values()))
    print("   most repeated partnership:", max(partners.values()))
    check(min(played.values()) > 0, "every player got games")
    check(max(partners.values()) <= 4, "partners rotate rather than sticking")
    shutil.rmtree(d)


# --------------------------------------------------------------- groups+ko
def test_groups_ko():
    print("\n[groups of 4 into a knockout, with third place]")
    app, d = fresh()
    ents = [add_pair(app, f"G{i}a", 9 - i * 0.6, f"G{i}b", 9 - i * 0.6, f"Team {i}")
            for i in range(12)]
    fid = app.act("admin", "add_format", {
        "kind": "groups", "name": "Main draw", "entrant_ids": ents,
        "config": {"n_groups": 3, "then_ko": True, "advance_per_group": 2,
                   "third_place": True,
                   "scoring": {"best_of": 3, "points_to": 11},
                   "ko_scoring": {"best_of": 5, "points_to": 11}},
    })["format_id"]
    app.act("admin", "start_format", {"id": fid})
    s = app.store
    group_matches = [m for m in s.matches.values() if m.meta.get("phase") == "groups"]
    check(len(group_matches) == 3 * 6, "3 groups of 4 produce 18 group matches")
    drain(app)
    f = s.formats[fid]
    check(f.phase == "ko", "knockout built automatically once groups finished")
    ko = [m for m in s.matches.values() if m.meta.get("phase") == "ko"]
    check(all(m.scoring.best_of == 5 for m in ko), "knockout uses its own best-of-5")
    finals = [m for m in ko if m.meta.get("round_name") == "Final"]
    third = [m for m in ko if m.meta.get("round_name") == "Third place"]
    check(len(finals) == 1 and finals[0].status == "done", "a final was played")
    check(len(third) == 1 and third[0].status == "done", "third place was played")
    champ = finals[0].entrant_a if finals[0].winner == "a" else finals[0].entrant_b
    print("   champion:", s.entrant_name(champ))
    check(f.is_complete(s), "format reports complete")

    # every group table should be full and consistent
    for g in f.standings(s):
        tot = sum(r["played"] for r in g["rows"])
        check(tot == 12, f"{g['group']} played counts add up")
    shutil.rmtree(d)


def test_groups_ko_keeps_group_mates_apart():
    print("\n[the knockout keeps people from one group apart]")
    for n_groups in (2, 3, 4):
        app, d = fresh()
        ents = [add_pair(app, f"X{i}a", 5, f"X{i}b", 5, f"Pair {i}")
                for i in range(n_groups * 4)]
        fid = app.act("admin", "add_format", {
            "kind": "groups", "name": "Main draw", "entrant_ids": ents,
            "config": {"n_groups": n_groups, "then_ko": True,
                       "advance_per_group": 2,
                       "scoring": {"best_of": 1, "points_to": 11}}})["format_id"]
        app.act("admin", "start_format", {"id": fid})
        s = app.store
        group_of = {}
        for m in s.matches.values():
            if m.meta.get("phase") == "groups":
                group_of[m.entrant_a] = group_of[m.entrant_b] = m.meta["group"]
        drain(app)
        ko = [m for m in s.matches.values()
              if m.format_id == fid and m.meta.get("phase") == "ko"]
        first = min(m.meta["round"] for m in ko)
        final = max(m.meta["round"] for m in ko)
        early = [m for m in ko if m.meta["round"] < final
                 and group_of[m.entrant_a] == group_of[m.entrant_b]]
        check(not early, f"{n_groups} groups, top two through: group-mates "
                         f"can only meet again in the final")
        if n_groups == 2:
            semis = sorted(sorted(group_of[e] for e in (m.entrant_a, m.entrant_b))
                           for m in ko if m.meta["round"] == first)
            check(semis == [["A", "B"], ["A", "B"]],
                  "two groups give A1-B2 and B1-A2 semi-finals")
        shutil.rmtree(d)


def test_group_ties_go_to_head_to_head():
    print("\n[a group tie is settled by the matches between those level]")
    app, d = fresh()
    names = ["Xan", "Yva", "Zed", "Wil"]
    for n in names:
        add_player(app, n, 5)
    fid = app.act("admin", "add_format", {
        "kind": "groups", "name": "G", "entrant_ids": entrant_ids(app),
        "config": {"n_groups": 1, "then_ko": False,
                   "scoring": {"best_of": 3, "points_to": 11}}})["format_id"]
    app.act("admin", "start_format", {"id": fid})
    s = app.store
    eid = {s.entrant_name(e): e for e in s.formats[fid].entrant_ids}

    def play(winner, loser, games):
        m = next(m for m in s.matches.values() if m.format_id == fid
                 and {m.entrant_a, m.entrant_b} == {eid[winner], eid[loser]})
        if m.entrant_a != eid[winner]:
            games = [[b, a] for a, b in games]
        app.act("referee", "report", {"match_id": m.id, "games": games})

    w21 = [[11, 5], [5, 11], [11, 9]]
    w20 = [[11, 5], [11, 5]]
    # Xan and Yva both win two. Yva has the better game difference (5:2 to
    # Xan's 5:4), but Xan beat Yva, so Xan goes above.
    play("Xan", "Yva", w21)
    play("Xan", "Wil", w21)
    play("Zed", "Xan", w21)
    play("Yva", "Zed", w20)
    play("Yva", "Wil", w20)
    play("Wil", "Zed", w20)
    rows = s.formats[fid].standings(s)[0]["rows"]
    order = [r["name"] for r in rows]
    check(order[:2] == ["Xan", "Yva"],
          f"two level on wins: the one who won their match goes above ({order})")
    check([r["rank"] for r in rows] == [1, 2, 3, 4], "ranks follow the new order")
    check(order[2:] == ["Wil", "Zed"], "and so are the two below them")
    shutil.rmtree(d)

    print("\n[three level on wins are split on the games between them]")
    app, d = fresh()
    for n in ["Ann", "Bea", "Cal", "Dee"]:
        add_player(app, n, 5)
    fid = app.act("admin", "add_format", {
        "kind": "groups", "name": "G", "entrant_ids": entrant_ids(app),
        "config": {"n_groups": 1, "then_ko": False,
                   "scoring": {"best_of": 3, "points_to": 11}}})["format_id"]
    app.act("admin", "start_format", {"id": fid})
    s = app.store
    eid = {s.entrant_name(e): e for e in s.formats[fid].entrant_ids}
    # a circle: Ann > Bea > Cal > Ann, and all three beat Dee. Among the
    # three, Ann is +1 on games, Cal 0, Bea -1. Over the whole group Bea and
    # Cal are level on games and points, and the name used to put Bea first.
    play("Ann", "Bea", w20)
    play("Bea", "Cal", w21)
    play("Cal", "Ann", w21)
    play("Ann", "Dee", w21)
    play("Bea", "Dee", w20)
    play("Cal", "Dee", w21)
    order = [r["name"] for r in s.formats[fid].standings(s)[0]["rows"]]
    check(order == ["Ann", "Cal", "Bea", "Dee"],
          f"a three-way tie goes on the games between those three ({order})")
    shutil.rmtree(d)


def test_single_elim_byes():
    print("\n[straight knockout with an awkward field of 6]")
    app, d = fresh()
    ents = [add_pair(app, f"K{i}a", 8 - i, f"K{i}b", 8 - i, f"Seed {i+1}") for i in range(6)]
    fid = app.act("admin", "add_format", {
        "kind": "single_elim", "name": "Cup", "entrant_ids": ents,
        "config": {"scoring": {"best_of": 3, "points_to": 11}},
    })["format_id"]
    app.act("admin", "start_format", {"id": fid})
    s = app.store
    r0 = [m for m in s.matches.values() if m.meta.get("round") == 0]
    check(len(r0) == 2, "the two byes create no phantom matches")
    drain(app)
    finals = [m for m in s.matches.values() if m.meta.get("round_name") == "Final"]
    check(len(finals) == 1 and finals[0].status == "done", "bracket resolved to a final")
    total = len([m for m in s.matches.values() if m.status == "done"])
    check(total == 5, "6 entrants need exactly 5 matches")
    shutil.rmtree(d)


def test_swiss():
    print("\n[Swiss, 7 entrants so somebody gets a bye every round]")
    app, d = fresh()
    ents = [add_pair(app, f"S{i}a", 8 - i * 0.8, f"S{i}b", 8 - i * 0.8, f"Sw {i}")
            for i in range(7)]
    fid = app.act("admin", "add_format", {
        "kind": "swiss", "name": "Swiss", "entrant_ids": ents,
        "config": {"rounds": 5, "scoring": {"best_of": 3, "points_to": 11}},
    })["format_id"]
    app.act("admin", "start_format", {"id": fid})
    drain(app)
    s, f = app.store, app.store.formats[fid]
    check(f._rounds_done(s) == 5, "all five rounds generated and played")
    byes = [m.meta["bye"] for m in s.matches.values() if m.meta.get("bye")]
    check(len(byes) == len(set(byes)), "nobody got two byes")
    rows = f.standings(s)[0]["rows"]
    print("   top three:", [(r["name"], r["won"], r["buchholz"]) for r in rows[:3]])
    check(all(r["played"] >= 4 for r in rows), "everyone played at least four")
    check(rows[0]["won"] >= rows[-1]["won"], "table is sorted by wins")
    shutil.rmtree(d)


def test_parallel():
    print("\n[knockout and open play sharing three tables]")
    app, d = fresh()
    ko_ents = [add_pair(app, f"X{i}a", 8, f"X{i}b", 8, f"Cup {i}") for i in range(4)]
    open_ents = [add_pair(app, f"Y{i}a", 5, f"Y{i}b", 5, f"Open {i}") for i in range(4)]
    kf = app.act("admin", "add_format", {
        "kind": "single_elim", "name": "Cup", "entrant_ids": ko_ents,
        "config": {"scoring": {"best_of": 3, "points_to": 11}}})["format_id"]
    of = app.act("admin", "add_format", {
        "kind": "open_play", "name": "Side tables",
        "config": {"mode": "pairs", "scoring": {"best_of": 3, "points_to": 11}}})["format_id"]
    app.act("admin", "start_format", {"id": kf})
    app.act("admin", "start_format", {"id": of})
    for e in open_ents:
        app.act("admin", "join_queue", {"entrant_id": e, "format_id": of})

    s = app.store
    busy_formats = {s.matches[t.match_id].format_id
                    for t in s.tables.values() if t.match_id}
    check(len(busy_formats) == 2, "both formats got a table straight away")
    for _ in range(25):
        for n in sorted(s.tables):
            play_one(app, n)
    kdone = len([m for m in s.done_matches(kf)])
    odone = len([m for m in s.done_matches(of)])
    print(f"   cup matches {kdone}, open play matches {odone}")
    check(kdone == 3, "the four-team cup finished")
    check(odone > 3, "open play kept the spare table busy throughout")
    shutil.rmtree(d)


def test_replay_and_undo():
    print("\n[log replay and correcting a wrong score]")
    app, d = fresh()
    ents = [add_pair(app, f"R{i}a", 7 - i, f"R{i}b", 7 - i, f"R{i}") for i in range(8)]
    fid = app.act("admin", "add_format", {
        "kind": "single_elim", "name": "Cup", "entrant_ids": ents,
        "config": {"scoring": {"best_of": 3, "points_to": 11}}})["format_id"]
    app.act("admin", "start_format", {"id": fid})
    drain(app)
    s = app.store
    before = {m.id: (m.status, m.winner, tuple(map(tuple, m.games)))
              for m in s.matches.values()}
    s.replay()
    after = {m.id: (m.status, m.winner, tuple(map(tuple, m.games)))
             for m in s.matches.values()}
    check(before == after, "replaying the whole log reproduces the state exactly")

    # someone entered a first-round score backwards
    r0 = sorted([m for m in s.matches.values() if m.meta.get("round") == 0],
                key=lambda m: m.id)[0]
    seq_before = r0.seq
    old_winner = r0.winner
    ev = [h for h in s.history(500) if h["type"] == "match_result"
          and h["payload"]["match_id"] == r0.id][0]
    s.rewind(ev["seq"] - 1)
    check(s.matches[r0.id].status in ("pending", "live"), "rewind reopened that match")
    flipped = [[g[1], g[0]] for g in before[r0.id][2]]
    app.act("referee", "report", {"match_id": r0.id, "games": flipped})
    check(s.matches[r0.id].winner != old_winner, "corrected result flipped the winner")
    drain(app)
    finals = [m for m in s.matches.values() if m.meta.get("round_name") == "Final"]
    check(finals[0].status == "done", "bracket re-resolved after the correction")
    shutil.rmtree(d)


def test_cups_and_tables():
    print("\n[cups: two tournaments sharing five tables with a strict split]")
    app, d = fresh()
    s = app.store
    app.act("admin", "event_meta", {"auto_lend": False})    # this is the strict case
    app.act("admin", "set_table", {"number": 4, "name": "Table 4"})
    app.act("admin", "set_table", {"number": 5, "name": "Table 5"})
    cup_a = app.act("admin", "add_cup", {"name": "Cup A"})["cup_id"]
    cup_b = app.act("admin", "add_cup", {"name": "Cup B"})["cup_id"]
    for n in (1, 2, 3):
        app.act("admin", "set_table", {"number": n, "cup_id": cup_a})
    for n in (4, 5):
        app.act("admin", "set_table", {"number": n, "cup_id": cup_b})

    a_ents = [add_pair(app, f"A{i}a", 5, f"A{i}b", 5, f"A{i}", cup=cup_a) for i in range(6)]
    b_ents = [add_pair(app, f"B{i}a", 5, f"B{i}b", 5, f"B{i}", cup=cup_b) for i in range(6)]
    fa = app.act("admin", "add_format", {
        "kind": "open_play", "name": "Cup A open",
        "config": {"mode": "pairs", "cup_id": cup_a,
                   "scoring": {"best_of": 3, "points_to": 11}}})["format_id"]
    fb = app.act("admin", "add_format", {
        "kind": "open_play", "name": "Cup B open",
        "config": {"mode": "pairs", "cup_id": cup_b,
                   "scoring": {"best_of": 3, "points_to": 11}}})["format_id"]
    app.act("admin", "start_format", {"id": fa})
    app.act("admin", "start_format", {"id": fb})
    for e in a_ents:
        app.act("admin", "join_queue", {"entrant_id": e, "format_id": fa})
    for e in b_ents:
        app.act("admin", "join_queue", {"entrant_id": e, "format_id": fb})

    for _ in range(40):
        for n in sorted(s.tables):
            play_one(app, n)

    bad = [(h["payload"]["match_id"], h["payload"]["table"])
           for h in s.history(5000) if h["type"] == "match_assign"
           and s.matches.get(h["payload"]["match_id"])
           and ((s.matches[h["payload"]["match_id"]].format_id == fa
                 and h["payload"]["table"] not in (1, 2, 3))
                or (s.matches[h["payload"]["match_id"]].format_id == fb
                    and h["payload"]["table"] not in (4, 5)))]
    check(not bad, f"cup-tagged matches only ever used their own cup's tables (bad={bad[:5]})")
    check(len(s.done_matches(fa)) > 5, "Cup A matches were played")
    check(len(s.done_matches(fb)) > 5, "Cup B matches were played")
    shutil.rmtree(d)


def test_format_cleanup():
    print("\n[removing/resetting a format leaves no residue]")
    app, d = fresh()
    s = app.store
    ents = [add_pair(app, f"C{i}a", 5, f"C{i}b", 5, f"C{i}") for i in range(4)]
    fid = app.act("admin", "add_format", {
        "kind": "single_elim", "name": "Cup", "entrant_ids": ents,
        "config": {"scoring": {"best_of": 3, "points_to": 11}}})["format_id"]
    app.act("admin", "start_format", {"id": fid})
    play_one(app, sorted(s.tables)[0])          # finish one, leave the other live/pending
    app.act("admin", "remove_format", {"id": fid})
    check(all(m.status == "void" for m in s.matches.values() if m.format_id == fid),
          "every match from a removed format is voided")
    check(all(t.match_id is None for t in s.tables.values()), "tables freed by the removal")
    check(fid not in s.formats, "format itself is gone")

    fid2 = app.act("admin", "add_format", {
        "kind": "single_elim", "name": "Cup2", "entrant_ids": ents,
        "config": {"scoring": {"best_of": 3, "points_to": 11}}})["format_id"]
    app.act("admin", "start_format", {"id": fid2})
    play_one(app, sorted(s.tables)[0])
    app.act("admin", "reset_format", {"id": fid2})
    check(all(m.status == "void" for m in s.matches.values() if m.format_id == fid2),
          "reset voids the format's matches")
    check(s.formats[fid2].status == "setup", "reset puts the format back in setup")
    app.act("admin", "start_format", {"id": fid2})
    check(any(m.status != "void" for m in s.matches.values() if m.format_id == fid2),
          "format can be started again after a reset")
    shutil.rmtree(d)


def test_paced_swiss_odd_field_catches_up():
    print("\n[paced Swiss, odd field: whoever is alone in a tier plays up]")
    app, d = fresh()
    solo_field(app, 7)
    f = app.act("admin", "add_format", {"kind": "swiss", "name": "Swiss",
        "config": {"continuous": True, "paced": True, "rounds": 4},
        "entrant_ids": entrant_ids(app)})["format_id"]
    app.act("admin", "start_format", {"id": f})
    for e in entrant_ids(app):
        app.act("admin", "join_queue", {"entrant_id": e, "format_id": f})
    seen, gaps = set(), []

    def look():
        pl = app.store.formats[f]._played(app.store)
        for t in app.store.tables.values():
            if t.match_id and t.match_id not in seen:
                seen.add(t.match_id)
                m = app.store.matches[t.match_id]
                gaps.append(abs(pl[m.entrant_a] - pl[m.entrant_b]))

    look()
    for _ in range(120):
        moved = False
        for n in sorted(app.store.tables):
            if app.store.tables[n].match_id:
                play_one(app, n)
                moved = True
        look()
        if not moved:
            break
    fmt = app.store.formats[f]
    played = fmt._played(app.store)
    print("   games played per entrant:", sorted(played.values()))
    check(fmt.is_complete(app.store), "the odd one out is never left waiting for ever")
    check(set(played.values()) == {4}, "and everyone still gets their four")
    check(max(gaps) <= 1, "playing up is only ever into the next tier")
    shutil.rmtree(d)


def test_swiss_pairs_on_sets_then_points():
    print("\n[Swiss: level on wins, paired on sets, then points]")
    app, d = fresh()
    solo_field(app, 6)
    fid = app.act("admin", "add_format", {"kind": "swiss", "name": "Swiss",
        "config": {"rounds": 2, "scoring": {"best_of": 3, "points_to": 11}},
        "entrant_ids": entrant_ids(app)})["format_id"]
    app.act("admin", "start_format", {"id": fid})
    s = app.store
    r1 = sorted((m for m in s.matches.values() if m.format_id == fid), key=lambda m: m.seq)
    for m, games in zip(r1, ([[11, 0], [11, 0]],                   # 2-0
                             [[11, 9], [9, 11], [11, 9]],          # 2-1, close
                             [[11, 2], [2, 11], [11, 2]])):        # 2-1, wide
        app.act("referee", "report", {"match_id": m.id, "games": games})
    (w1, l1), (w2, l2), (w3, l3) = [(m.entrant_a, m.entrant_b) for m in r1]
    s.formats[fid].tick(s)
    r2 = {frozenset((m.entrant_a, m.entrant_b)) for m in s.matches.values()
          if m.format_id == fid and m.meta.get("round") == 1}
    # order: w1 (+2 sets), w3 (+1, wide), w2 (+1, close), l2, l3, l1;
    # w2 v l2 is a rematch, so w2 takes the next loser down
    check(r2 == {frozenset((w1, w3)), frozenset((w2, l3)), frozenset((l2, l1))},
          "round two follows wins, then sets, then points")
    shutil.rmtree(d)


def test_swiss_ko():
    print("\n[Swiss into a knockout once rounds finish]")
    app, d = fresh()
    ents = [add_pair(app, f"W{i}a", 8 - i * 0.5, f"W{i}b", 8 - i * 0.5, f"W{i}")
            for i in range(8)]
    fid = app.act("admin", "add_format", {
        "kind": "swiss", "name": "Swiss+KO", "entrant_ids": ents,
        "config": {"rounds": 3, "then_ko": True, "advance": 4,
                   "scoring": {"best_of": 3, "points_to": 11}}})["format_id"]
    app.act("admin", "start_format", {"id": fid})
    s, f = app.store, app.store.formats[fid]
    drain(app)
    check(f.phase == "ko", "Swiss crossed into the knockout once rounds finished")
    ko = [m for m in s.matches.values() if m.format_id == fid and m.meta.get("phase") == "ko"]
    check(len(ko) == 3, "4 advancers need exactly 3 knockout matches")
    check(all(m.status == "done" for m in ko), "the bracket played out")
    check(f.is_complete(s), "format reports complete once the bracket is done")
    shutil.rmtree(d)


def test_swiss_cut_ko():
    print("\n[Swiss cut short into a knockout on demand]")
    app, d = fresh()
    ents = [add_pair(app, f"Z{i}a", 8 - i * 0.4, f"Z{i}b", 8 - i * 0.4, f"Z{i}")
            for i in range(8)]
    fid = app.act("admin", "add_format", {
        "kind": "swiss", "name": "Continuous Swiss", "entrant_ids": ents,
        "config": {"continuous": True, "advance": 4,
                   "scoring": {"best_of": 3, "points_to": 11}}})["format_id"]
    app.act("admin", "start_format", {"id": fid})
    s, f = app.store, app.store.formats[fid]
    for e in ents:
        app.act("admin", "join_queue", {"entrant_id": e, "format_id": fid})
    for _ in range(15):
        for n in sorted(s.tables):
            play_one(app, n)
    check(f.phase != "ko", "still mid-Swiss before the cut")
    app.act("admin", "swiss_cut_ko", {"id": fid})
    check(f.phase == "ko", "cutting short built the knockout immediately")
    stray = [m for m in s.matches.values() if m.format_id == fid
             and m.meta.get("phase") == "swiss" and m.status == "pending"]
    check(not stray, "no leftover swiss pending matches after the cut")
    drain(app)
    check(f.is_complete(s), "the cut-short knockout still finishes cleanly")
    shutil.rmtree(d)


def test_swiss_respects_sitout():
    print("\n[Swiss stops pairing someone once they sit out]")
    app, d = fresh()
    s = app.store
    for i in range(6):
        add_player(app, f"P{i}", 5)
    ents = [e.id for e in sorted(s.entrants.values(), key=lambda e: e.name)]
    fid = app.act("admin", "add_format", {
        "kind": "swiss", "name": "Swiss", "entrant_ids": ents,
        "config": {"rounds": 3, "scoring": {"best_of": 3, "points_to": 11}}})["format_id"]
    app.act("admin", "start_format", {"id": fid})
    r0 = [m for m in s.matches.values() if m.format_id == fid and m.meta.get("round") == 0]
    target = r0[0]
    sitout_pid = s.entrants[target.entrant_a].player_ids[0]
    for m in r0:
        if m.id != target.id:
            play_one(app, m.table)
    app.act("admin", "update_player", {"id": sitout_pid, "active": False})
    play_one(app, target.table)          # last round-0 result triggers round 1
    round1 = [m for m in s.matches.values() if m.format_id == fid and m.meta.get("round") == 1]
    check(bool(round1), "round 1 was generated")
    check(not any(sitout_pid in m.players() for m in round1),
          "the player who sat out mid-round-0 was excluded from round 1")
    shutil.rmtree(d)


def test_permissions():
    print("\n[roles]")
    app, d = fresh()
    add_pair(app, "a", 5, "b", 5)
    ok = True
    try:
        app.act("public", "add_player", {"name": "x"})
        ok = False
    except PermissionError:
        pass
    check(ok, "spectators cannot change anything")
    try:
        app.act("referee", "add_format", {"kind": "open_play"})
        ok = False
    except PermissionError:
        pass
    check(ok, "referees cannot create formats")
    shutil.rmtree(d)


def test_the_door_key():
    print("\n[door key]")
    app, d = fresh()
    s = app.store
    cup = door_event(app)
    check(app.role_for(app.keys["door"]) == "door", "the door link is its own role")

    def refused(op, data):
        try:
            app.act("door", op, data)
        except PermissionError:
            return True
        return False

    rid = app.act("public", "register", {"cup_id": cup, "name": "Jana Berger"})["registration_id"]
    eid = app.act("door", "admit", {"registration_id": rid})["entrant_id"]
    check(s.entrants[eid].name == "Jana", "the door can check somebody in")
    app.act("door", "admit", {"cup_id": cup, "name": "Ilya Marek"})
    app.act("door", "set_resting", {"entrant_id": eid, "resting": True})
    check(eid in s.opted_out, "and sit them out")
    check(all(refused(op, data) for op, data in [
        ("report", {"match_id": "M1", "games": [[11, 5]]}),
        ("start_format", {"id": s.cups[cup].format_id}),
        ("merge_cups", {"from": cup, "into": cup}),
        ("remove_entrants", {"cup_id": cup}),
        ("remove_person", {"id": "P1"}),
        ("rewind", {"seq": 1}),
        ("set_phase", {"phase": "live"}),
    ]), "but not score, draw, merge, empty a cup, forget people, rewind or change the phase")

    by = {h["type"]: h["by"] for h in reversed(s.history(200))}
    check(by["registration_add"] == "public", "the log says the public wrote the entry")
    check(by["entrant_add"] == "door", "and that the door checked them in")
    check(by["rest_set"] == "door", "and sat them out")
    check(by["event_new"] == "admin", "and that the admin set the event up")
    check(s.actor == "system", "and nothing is left attributed afterwards")

    st = app.state("door")
    check(st["registrations"] and st["people"] and not st["keys"] and not st["history"],
          "the door sees entries and the directory, never the keys or the log")

    # a keys.json from before the door key existed gains one and keeps the rest
    json.dump({"admin": "A" * 16, "referee": "R" * 12}, open(os.path.join(d, "keys.json"), "w"))
    again = App(d)
    check(again.keys["admin"] == "A" * 16 and again.keys["referee"] == "R" * 12,
          "an older install keeps its admin and referee links")
    check(again.keys.get("door") and json.load(open(os.path.join(d, "keys.json")))["door"]
          == again.keys["door"], "and gets a door link, written down")
    shutil.rmtree(d)


def test_the_desk_payload():
    print("\n[registration desk]")
    app, d = fresh()
    s = app.store
    cup = door_event(app)
    rid = app.act("public", "register", {"cup_id": cup, "name": "Jana Berger",
                                         "note": "komme später"})["registration_id"]
    app.act("public", "register", {"cup_id": cup, "name": "Tobias Wendt"})
    eid = app.act("door", "admit", {"registration_id": rid})["entrant_id"]
    app.act("door", "admit", {"cup_id": cup, "name": "Ilya Marek"})
    app.act("door", "set_resting", {"entrant_id": eid, "resting": True})

    desk = app.desk_state("door")
    check(desk["cups"][0]["id"] == cup and set(desk["cups"][0]) == {"id", "name", "entry", "registration",
                                                                   "max_entrants", "taken",
                                                                   "waiting", "prewait", "hold_ts"},
          "the desk gets the cups and only what it needs of them")
    check(sum(r["status"] == "pending" for r in desk["registrations"]) == 1,
          "the one entry still expected")
    jana = next(e for e in desk["entrants"] if e["id"] == eid)
    check(jana["registration_id"] == rid and jana["status"] == "resting" and jana["added_ts"] > 0,
          "who is here, where they came from, when, and where they are now")
    check(next(e for e in desk["entrants"] if e["name"] == "Ilya Marek")["registration_id"] == "",
          "a walk-in says so")
    texts = [a["text"] for a in desk["activity"]]
    check("Jana Berger sits out" in texts and any(t.startswith("In: Ilya Marek") for t in texts),
          "the activity reads as sentences")
    check(all(a["by"] in ("door", "public", "admin", "system", "") for a in desk["activity"])
          and next(a for a in desk["activity"] if a["text"] == "Jana Berger sits out")["by"] == "door",
          "and says who did it")
    check("keys" not in desk and "history" not in desk and "matches" not in desk,
          "no keys, no raw log, no scores")

    # over HTTP: the key decides, not the page
    Handler.app = app
    srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    port = srv.server_address[1]

    def get(path, key="", tag=""):
        c = http.client.HTTPConnection("127.0.0.1", port)
        h = {"X-Key": key}
        if tag:
            h["If-None-Match"] = tag
        c.request("GET", path, headers=h)
        r = c.getresponse()
        return r.status, r.read().decode(), r.getheader("ETag")

    check("desk.js" in get("/d/" + app.keys["door"] + "/desk")[1], "the door link has a desk")
    check("desk.js" in get("/a/" + app.keys["admin"] + "/desk")[1], "so does the admin link")
    check(get("/api/desk")[0] == 403 and get("/api/desk", app.keys["referee"])[0] == 403,
          "the public and the referees get nothing from the desk")
    code, body, tag = get("/api/desk", app.keys["door"])
    check(code == 200 and json.loads(body)["role"] == "door", "the door key does")
    check(get("/api/desk", app.keys["door"], tag)[0] == 304, "and asking again unchanged costs nothing")
    app.act("door", "set_resting", {"entrant_id": eid, "resting": False})
    check(get("/api/desk", app.keys["door"], tag)[0] == 200, "until something changes")
    srv.shutdown()
    shutil.rmtree(d)


def test_the_desk_actions_and_their_undo():
    print("\n[registration desk: every action, and its undo]")
    app, d = fresh()
    s = app.store
    cup = door_event(app)
    reg = lambda n: app.act("public", "register", {"cup_id": cup, "name": n})["registration_id"]
    r1, r2 = reg("Mira Scholz"), reg("Mira Scholz")

    e1 = app.act("door", "admit", {"registration_id": r1})["entrant_id"]
    app.act("door", "remove_entrant", {"id": e1})
    check(s.registrations[r1].status == "pending" and not s.entrants,
          "undoing a check-in puts the entry back in Expected")
    e1 = app.act("door", "admit", {"registration_id": r1})["entrant_id"]

    try:
        app.act("door", "admit", {"registration_id": r2})
        ok = False
    except ValueError:
        ok = True
    check(ok, "the second Mira Scholz is still refused by the server")
    e2 = app.act("door", "admit", {"registration_id": r2, "name": "Mira Scholz (2)"})["entrant_id"]
    check(s.entrants[e2].name == "Mira Scholz (2)" and s.registrations[r2].status == "confirmed",
          "and goes in under the name the desk offers")

    app.act("door", "update_registration", {"id": reg("Felix Hahn"), "status": "dropped"})
    fx = next(r for r in s.registrations.values() if r.name == "Felix Hahn")
    app.act("door", "update_registration", {"id": fx.id, "status": "pending"})
    check(fx.status == "pending", "a no-show can be put back")

    pid = s.entrants[e2].player_ids[0]
    app.act("door", "update_player", {"id": pid, "name": "Mira S."})
    app.act("door", "update_player", {"id": pid, "name": "Mira Scholz (2)"})
    check(s.entrants[e2].name == "Mira Scholz (2)", "a rename and its undo")

    app.act("door", "set_resting", {"entrant_id": e1, "resting": True})
    app.act("door", "set_resting", {"entrant_id": e1, "resting": False})
    check(e1 not in s.opted_out, "sitting out and back in")

    app.act("door", "withdraw", {"entrant_id": e1, "withdrawn": True})
    app.act("door", "withdraw", {"entrant_id": e1, "withdrawn": False})
    check(s.entrants[e1].active, "gone home and brought back")

    person = next(p for p in s.people.values() if p.name == "Mira Scholz")
    app.act("door", "remove_entrant", {"id": e1})
    e3 = app.act("door", "add_from_directory", {"person_id": person.id, "cup_id": cup})["entrant_id"]
    check(s.entrants[e3].name == "Mira Scholz", "somebody can come back in from the directory")
    # ids are reused after a removal; the activity still names who it was then
    lines = [x["text"] for x in app.activity(50)]
    check(lines[0] == "In: Mira Scholz · Cup" and lines[1] == "Removed: Mira Scholz",
          "the activity reads newest first")
    gone = app.act("door", "admit", {"cup_id": cup, "name": "Jana Berger"})["entrant_id"]
    app.act("door", "remove_entrant", {"id": gone})
    app.act("door", "admit", {"cup_id": cup, "name": "Ilya Marek"})
    lines = [x["text"] for x in app.activity(3)]
    check(lines[:2] == ["In: Ilya Marek · Cup", "Removed: Jana Berger"],
          "and names whoever it was at the time, though the id went to somebody else")
    check("Renamed Mira Scholz (2) → Mira S." in [x["text"] for x in app.activity(50)],
          "and says what a rename changed")
    shutil.rmtree(d)


def test_duplicates_are_grouped_never_lost():
    print("\n[registration desk: an entry sent twice]")
    app, d = fresh()
    s = app.store
    cup = door_event(app, entry="pair", kind="open_play")
    reg = lambda **k: app.act("public", "register", {"cup_id": cup, "kind": "pair", **k})["registration_id"]
    a = reg(name="Lea Hoffmann", partner_name="Ben Krüger")
    # the form asks before a second entry for the same team now (see the next
    # test); this is one from before it did, which the desk still has to handle
    b = "R99"
    s.append("registration_add", {"id": b, "cup_id": cup, "kind": "pair", "name": "Ben Krüger",
                                  "partner_name": "Lea Hoffmann", "note": "sicherheitshalber"})

    app.act("door", "admit", {"registration_id": b})
    check(s.registrations[a].status == "pending",
          "checking in one entry leaves the other where it was, for somebody to decide")
    app.act("door", "update_registration", {"id": a, "status": "duplicate"})
    check(s.registrations[a].status == "duplicate" and s.registrations[a].entrant_id is None,
          "same team: it is cleared as a duplicate, and kept")
    app.act("door", "update_registration", {"id": a, "status": "pending"})
    check(s.registrations[a].status == "pending", "and can be put back")

    app.act("door", "update_registration", {"id": a, "distinct": 1})
    check(s.registrations[a].distinct is True, "different team: it is kept apart from the other")
    # both of them, now: one name is one person tonight, and nobody plays in
    # one cup twice (docs/player-identity.md)
    try:
        app.act("door", "admit", {"registration_id": a, "name": "Lea Hoffmann (2)"})
        half = False
    except ValueError:
        half = True
    check(half, "a different team that shares one name is asked to tell that one apart too")
    app.act("door", "admit", {"registration_id": a, "name": "Lea Hoffmann (2)",
                              "partner_name": "Ben Krüger (2)"})
    check(len(s.entrants) == 2, "and comes in as a second team under names that tell them apart")

    def refused(data):
        try:
            app.act("door", "update_registration", data)
        except ValueError:
            return True
        return False
    check(refused({"id": a, "status": "pending"}),
          "a checked-in entry cannot be put back on the list behind the pool's back")
    check(refused({"id": reg(name="X Ray", partner_name="Y Zed"), "status": "confirmed"}),
          "and confirming is only ever done by checking in")

    texts = [x["text"] for x in app.activity(20)]
    check("Cleared as a duplicate: Lea Hoffmann & Ben Krüger" in texts
          and "Put back on the list: Lea Hoffmann & Ben Krüger" in texts
          and "Kept as a separate team: Lea Hoffmann & Ben Krüger" in texts,
          "the activity says what was decided")

    # a seeker whose match is cleared as a duplicate goes back to looking
    k = app.act("public", "register", {"cup_id": cup, "kind": "seeking", "name": "Kim Vogel"})["registration_id"]
    o = app.act("public", "register", {"cup_id": cup, "kind": "seeking", "name": "Ole Brandt"})["registration_id"]
    check(s.registrations[k].matched_with == o, "two people looking are matched")
    app.act("door", "update_registration", {"id": o, "status": "duplicate"})
    check(s.registrations[k].matched_with is None, "clearing one of them sets the other looking again")
    shutil.rmtree(d)


def test_self_checkin():
    print("\n[self check-in]")
    from tt.server import phone, phone_view
    app, d = fresh()
    s = app.store
    # the phone page's own door, as the poster's code opens it
    ph = lambda a, op, data, code: phone(a, None, op, data, True, "", code)

    def refused(a, op, data, code):
        try:
            ph(a, op, data, code)
        except (ValueError, PermissionError):
            return True
        return False

    cup = door_event(app)
    rid = app.act("public", "register", {"cup_id": cup, "name": "Jana Berger"})["registration_id"]
    tok = s.registrations[rid].token
    r2 = app.act("public", "register", {"cup_id": cup, "name": "Tobias Wendt"})["registration_id"]
    app.act("public", "register", {"cup_id": cup, "name": "Mira Scholz"})
    code = app.checkin_code()
    app.act("admin", "set_phase", {"phase": "doors"})
    check(refused(app, "checkin", {"token": tok}, code),
          "nobody checks themselves in while no cup has it switched on")
    app.act("admin", "update_cup", {"id": cup, "self_checkin": "on"})
    check(s.cups[cup].self_checkin is True, "it is switched on per cup")
    check(refused(app, "checkin", {"token": tok}, "wrong") and not phone_view(app, None, "wrong")["checkin"],
          "and never without the code from the poster")
    check(not app.state("public")["checkin_code"] and not app.state("referee")["checkin_code"]
          and app.state("door")["checkin_code"] == code,
          "the code is for the admin and the door, not in anybody else's payload")
    check(refused(app, "claim_name", {"player_id": "P1"}, ""),
          "without the code a phone can look, but not take a name to act as")

    out = ph(app, "checkin", {"token": tok}, code)
    check(s.registrations[rid].status == "confirmed" and out["checkin"]["name"] == "Jana"
          and out.get("key"),
          "a pre-registered phone checks itself in with its own entry, and can act from then on")
    check(ph(app, "checkin", {"token": tok}, code)["checkin"].get("already"),
          "doing it twice only says so")
    check("Checked in themselves: Jana Berger · Cup" in [x["text"] for x in app.activity(10)],
          "and the desk can see who did it themselves")

    found = ph(app, "find", {"q": "tob"}, code)["found"]
    check([f["id"] for f in found] == [r2] and found[0]["name"] == "Tobias",
          "typing the start of a name finds who is expected, called by first name")
    found = ph(app, "find", {"q": "wen"}, code)["found"]
    check([f["id"] for f in found] == [r2] and found[0]["name"] == "Tobias",
          "a surname finds them too, and still shows only the first name")
    check(not ph(app, "find", {"q": "jan"}, code)["found"], "and not who is already in")
    check(refused(app, "find", {"q": "wen"}, ""), "and only with the code")
    check("registered" not in phone_view(app, None, code), "the list of who signed up is never sent whole")
    ph(app, "checkin", {"registration_id": r2}, code)
    check(s.registrations[r2].status == "confirmed", "picking the name checks it in")

    check(refused(app, "checkin", {"cup_id": cup, "name": "Ilya"}, code),
          "a walk-in gives their whole name, as on the form at home")
    out = ph(app, "checkin", {"cup_id": cup, "name": "Ilya Marek"}, code)
    check(out["checkin"]["drawn"] and any(s.full_name(s.players[e.player_ids[0]]) == "Ilya Marek"
                                          for e in s.entrants.values()),
          "a walk-in is put down and checked in in one go")
    check(not refused(app, "checkin", {"cup_id": cup, "name": "Ilya  marek"}, code)
          and sum(e.name == "Ilya" for e in s.entrants.values()) == 1,
          "typing the same name again finds them rather than adding a second")
    n = len(s.registrations)
    ph(app, "checkin", {"cup_id": cup, "name": "mira scholz"}, code)
    check(len(s.registrations) == n and any(e.name == "Mira" for e in s.entrants.values()),
          "a registered name typed as a walk-in uses their entry")

    app.act("admin", "start_format", {"id": s.cups[cup].format_id})
    check(refused(app, "checkin", {"cup_id": cup, "name": "Late Larry"}, code),
          "a Swiss stops taking self check-ins once its draw starts")

    # open play takes people all night
    app2, d2 = fresh()
    cup2 = door_event(app2, kind="open_play")
    app2.act("admin", "update_cup", {"id": cup2, "self_checkin": "on"})
    app2.act("admin", "set_phase", {"phase": "live"})
    c2 = app2.checkin_code()
    ph(app2, "checkin", {"cup_id": cup2, "name": "Anna Alt"}, c2)
    ph(app2, "checkin", {"cup_id": cup2, "name": "Bert Berg"}, c2)
    app2.act("admin", "start_format", {"id": app2.store.cups[cup2].format_id})
    out = ph(app2, "checkin", {"cup_id": cup2, "name": "Late Larry"}, c2)
    check(out["checkin"]["drawn"], "open play keeps taking self check-ins after it starts")

    # doubles: a walk-in looking for a partner waits, the next one completes the team
    app3, d3 = fresh()
    cup3 = door_event(app3, entry="pair", kind="open_play")
    app3.act("admin", "update_cup", {"id": cup3, "self_checkin": True})
    app3.act("admin", "set_phase", {"phase": "live"})
    c3 = app3.checkin_code()
    out = ph(app3, "checkin", {"cup_id": cup3, "kind": "seeking", "name": "Kim Vogel"}, c3)
    check(out["checkin"].get("waiting") and not out.get("key"),
          "somebody looking for a partner waits for one")
    out = ph(app3, "checkin", {"cup_id": cup3, "kind": "seeking", "name": "Ole Brandt"}, c3)
    check(set(out["checkin"]["name"].split(" / ")) == {"Kim", "Ole"} and len(app3.store.entrants) == 1,
          "and the next one checks the two of them in as a team")
    out = ph(app3, "checkin", {"cup_id": cup3, "kind": "pair",
                               "name": "Lea Hoffmann", "partner_name": "Ben Ott"}, c3)
    check(len(app3.store.entrants) == 2, "a team walking in checks in together")

    # only the cups that ask for it: a second cup without it stays at the desk
    app4, d4 = fresh()
    app4.act("admin", "create_event", {
        "name": "Two cups", "starts_at": "2099-10-04T19:00",
        "cups": [{"name": "Open", "kind": "open_play", "registration": "open", "self_checkin": True},
                 {"name": "Cup", "kind": "swiss", "registration": "open", "config": {"rounds": 3}}],
        "tables": [{"name": "T1", "cup": -1}]})
    on, off = app4.store.cup_order
    r = app4.act("public", "register", {"cup_id": off, "name": "Desk Dora"})["registration_id"]
    app4.act("admin", "set_phase", {"phase": "doors"})
    c4 = app4.checkin_code()
    check([c["id"] for c in phone_view(app4, None, c4)["checkin"]] == [on],
          "the phone page offers only the cups that take it")
    check(refused(app4, "checkin", {"cup_id": off, "name": "Walk Wanda"}, c4)
          and refused(app4, "checkin", {"registration_id": r}, c4)
          and not ph(app4, "find", {"q": "dor"}, c4)["found"],
          "a cup without it is checked in at the desk, walk-in or registered")
    app4.act("admin", "update_cup", {"id": on, "self_checkin": "off"})
    check(refused(app4, "find", {"q": "dor"}, c4) and not phone_view(app4, None, c4)["checkin"],
          "switching the last one off closes it")

    # cups carry over to the next event with their switch; the code does not
    app.act("admin", "new_event", {"name": "November"})
    check(app.checkin_code() != code and app.store.cups[cup].self_checkin,
          "a new event keeps the cup's switch but not the code")
    for x in (d, d2, d3, d4):
        shutil.rmtree(x)


def test_joining_a_second_cup_from_the_web_page():
    print("\n[the web page: also joining a second cup once checked in]")
    from tt.server import phone, phone_view
    app, d = fresh()
    s = app.store
    ph = lambda a, op, data, code="": phone(a, data.pop("key", None), op, data, True, "", code)

    app.act("admin", "create_event", {
        "name": "Two cups", "starts_at": "2099-10-04T19:00",
        "cups": [{"name": "Einzelcup", "kind": "swiss", "registration": "open", "config": {"rounds": 3}},
                 {"name": "Open play", "kind": "open_play", "registration": "open",
                  "self_checkin": True}],
        "tables": [{"name": "T1", "cup": -1}]})
    first, open_play = s.cup_order
    app.act("admin", "set_phase", {"phase": "doors"})
    out = app.act("admin", "admit", {"cup_id": first, "name": "Jana Berger"})
    pid = s.players[s.entrants[out["entrant_id"]].player_ids[0]].person_id
    key = app.player_key(pid)
    code = app.checkin_code()

    check([c["id"] for c in phone_view(app, pid, code)["joinable"]] == [open_play],
          "already checked into one cup, the other that takes itself in all night offers itself to join")

    out = ph(app, "join", {"key": key, "cup_id": open_play, "kind": "single"}, code)
    check(out["join"]["entrant_id"] and out["toast"] == "in", "one tap and she is in")
    cups_now = {e.cup_id for e in s.entries_of(pid)}
    check(cups_now == {first, open_play}, "and now has an entry in both cups, as the same person")
    check(not phone_view(app, pid, code)["joinable"], "and the page no longer offers it")

    again = ph(app, "join", {"key": key, "cup_id": open_play, "kind": "single"}, code)
    check(again["join"]["already"], "joining it twice just says so")
    shutil.rmtree(d)


def test_the_form_asks_before_a_team_registers_twice():
    print("\n[public form: a team sent twice]")
    app, d = fresh()
    s = app.store
    cup = door_event(app, entry="pair", kind="open_play")
    send = lambda **k: app.act("public", "register", {"cup_id": cup, "kind": "pair", **k})
    first = send(name="Lea Hoffmann", partner_name="Ben Krüger")
    check("registration_id" in first, "the first entry goes in")
    out = send(name="ben  krüger", partner_name="Lea Hoffmann")
    check(out == {"possible_duplicate": True, "cup": "Cup"} and len(s.registrations) == 1,
          "the same two names, either order, any case: asked, and nothing written")
    check(set(out) == {"possible_duplicate", "cup"},
          "and the answer names nobody and counts nothing")
    out = send(name="Ben Krüger", partner_name="Lea Hoffmann", distinct=True)
    r = s.registrations[out["registration_id"]]
    check(r.distinct and len(s.registrations) == 2,
          "\"we are a different team\" goes in, marked to be kept apart at the door")
    check("registration_id" in send(name="Lea Hoffmann", partner_name="Max Weber"),
          "one of the two with somebody else is not asked about")
    k = app.act("public", "register", {"cup_id": cup, "kind": "seeking", "name": "Lea Hoffmann"})
    check("registration_id" in k, "and neither is somebody looking for a partner")
    app.act("door", "update_registration", {"id": first["registration_id"], "status": "dropped"})
    check(send(name="Lea Hoffmann", partner_name="Ben Krüger").get("possible_duplicate"),
          "the one kept apart still counts once the first is off the list")
    app.act("door", "update_registration", {"id": r.id, "status": "duplicate"})
    check("registration_id" in send(name="Lea Hoffmann", partner_name="Ben Krüger"),
          "entries taken off the list do not")
    shutil.rmtree(d)


def test_the_personal_link():
    print("\n[the personal link]")
    app, d = fresh()
    s = app.store
    cup = door_event(app, entry="pair", kind="open_play")
    out = app.act("public", "register", {"cup_id": cup, "kind": "pair", "name": "Lea Hoffmann",
                                         "partner_name": "Ben Krüger", "note": "komme später"})
    tok = out["token"]
    check(len(tok) >= 20, "registering hands back a personal link")
    blob = json.dumps([app.state("admin"), app.desk_state("admin"), app.public_state(), s.history(50)])
    check(tok not in blob, "and it is in no payload and no log view, not even the admin's")

    view = app.act("public", "reg_view", {"token": tok})
    check(view["name"] == "Lea Hoffmann" and view["status"] == "pending" and view["can_change"],
          "the link opens that entry")
    other = app.act("public", "register", {"cup_id": cup, "kind": "seeking", "name": "Kim Vogel"})["token"]
    check(app.act("public", "reg_view", {"token": other})["name"] == "Kim Vogel"
          and "partner_name" in view and "token" not in view, "and only that one")
    for bad in ("", "short", tok[:-1] + ("A" if tok[-1] != "A" else "B")):
        try:
            app.act("public", "reg_view", {"token": bad})
            ok = False
        except ValueError:
            ok = True
        check(ok, f"a wrong link opens nothing ({bad[:6] or 'empty'}…)")

    app.act("public", "reg_note", {"token": tok, "note": "  doch pünktlich  "})
    rid = out["registration_id"]
    check(s.registrations[rid].note == "doch pünktlich", "the note can be changed")
    app.act("public", "reg_cancel", {"token": tok})
    check(s.registrations[rid].status == "cancelled", "and the entry cancelled")
    check(app.act("public", "reg_view", {"token": tok})["can_restore"], "which offers to undo it")
    app.act("public", "reg_restore", {"token": tok})
    check(s.registrations[rid].status == "pending", "and undoing it puts them back on the list")

    k2 = app.act("public", "register", {"cup_id": cup, "kind": "seeking", "name": "Ole Brandt"})["token"]
    kim = next(r for r in s.registrations.values() if r.name == "Kim Vogel")
    check(kim.matched_with, "two people looking are matched")
    app.act("public", "reg_cancel", {"token": k2})
    check(kim.matched_with is None, "one of them cancelling sets the other looking again")

    texts = [x["text"] for x in app.activity(20)]
    check("Cancelled with their link: Ole Brandt" in texts and "Note changed with their link: Lea Hoffmann & Ben Krüger" in texts
          and "Registered again with their link: Lea Hoffmann & Ben Krüger" in texts,
          "the desk's activity says what was done with a link")

    app.act("admin", "set_phase", {"phase": "doors"})
    try:
        app.act("public", "reg_cancel", {"token": tok})
        ok = False
    except ValueError:
        ok = True
    check(ok and s.registrations[rid].status == "pending",
          "once the doors are open a link only shows the entry — changes are made at the door")
    check(not app.act("public", "reg_view", {"token": tok})["can_change"], "and says so")

    Handler.app = app
    srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    c = http.client.HTTPConnection("127.0.0.1", srv.server_address[1])
    c.request("GET", "/me/" + tok)
    r = c.getresponse()
    check(r.status == 200 and "site.js" in r.read().decode(),
          "/me/<link> is the public site, whatever the phase")
    srv.shutdown()
    shutil.rmtree(d)


def solo_field(app, n, base=5.0, step=0.0):
    return [add_player(app, f"P{i}", base + i * step) for i in range(n)]


def entrant_ids(app):
    return [e.id for e in app.store.entrants.values()]


def into_cups(app, mapping):
    """Put already-admitted entrants into cups, the way the console does: by
    saying which cup they are in, and nothing else."""
    for cid, eids in mapping.items():
        for e in eids:
            app.act("admin", "update_entrant", {"id": e, "cup_id": cid})


def test_fair_cup_share():
    print("\n[two cups sharing tables get served fairly]")
    app, d = fresh()
    solo_field(app, 16)
    ca = app.act("admin", "add_cup", {"name": "Cup A"})["cup_id"]
    cb = app.act("admin", "add_cup", {"name": "Cup B"})["cup_id"]
    es = entrant_ids(app)
    into_cups(app, {ca: es[:8], cb: es[8:]})
    fa = app.act("admin", "add_format", {"kind": "groups", "name": "A",
         "config": {"n_groups": 1, "then_ko": False, "cup_id": ca},
         "entrant_ids": es[:8]})["format_id"]
    fb = app.act("admin", "add_format", {"kind": "groups", "name": "B",
         "config": {"n_groups": 1, "then_ko": False, "cup_id": cb},
         "entrant_ids": es[8:]})["format_id"]
    app.act("admin", "start_format", {"id": fa})
    app.act("admin", "start_format", {"id": fb})
    seen = []
    for _ in range(300):
        moved = False
        for n in sorted(app.store.tables):
            t = app.store.tables[n]
            if t.match_id:
                seen.append("A" if app.store.matches[t.match_id].format_id == fa else "B")
                play_one(app, n)
                moved = True
        if not moved:
            break
    first = "".join(seen[:20])
    print("   first twenty dispatched:", first)
    # the old dispatcher handed every table to whichever cup was created
    # first until it ran out of matches entirely
    check(6 <= first.count("B") <= 14, "neither cup starves early on")
    check(seen.count("A") > 0 and seen.count("B") > 0, "both cups played out")
    shutil.rmtree(d)


def test_swiss_does_not_outrun_a_bigger_cup():
    print("\n[a small cup cannot reach its knockout while a big one is in round one]")
    app, d = fresh()
    solo_field(app, 20)
    big = app.act("admin", "add_cup", {"name": "Big"})["cup_id"]
    small = app.act("admin", "add_cup", {"name": "Small"})["cup_id"]
    es = entrant_ids(app)
    into_cups(app, {big: es[:16], small: es[16:]})
    fbig = app.act("admin", "add_format", {"kind": "swiss", "name": "Big draw",
           "config": {"continuous": True, "paced": True, "rounds": 4,
                      "cup_id": big}, "entrant_ids": es[:16]})["format_id"]
    fsm = app.act("admin", "add_format", {"kind": "swiss", "name": "Small draw",
          "config": {"continuous": True, "paced": True, "rounds": 4,
                     "cup_id": small}, "entrant_ids": es[16:]})["format_id"]
    for f in (fbig, fsm):
        app.act("admin", "start_format", {"id": f})
        for e in app.store.formats[f].entrant_ids:
            app.act("admin", "join_queue", {"entrant_id": e, "format_id": f})
    worst = 0
    for _ in range(400):
        moved = False
        for n in sorted(app.store.tables):
            if app.store.tables[n].match_id:
                play_one(app, n)
                moved = True
        s = app.store
        pb = s.formats[fbig].remaining_work(s)
        ps = s.formats[fsm].remaining_work(s)
        big_frac = 1 - pb / 32.0
        small_frac = 1 - ps / 8.0
        worst = max(worst, small_frac - big_frac)
        if not moved:
            break
    print(f"   worst lead the small cup ever built: {worst:.0%} of its draw")
    check(worst < 0.60, "the small draw never runs away with the tables")
    check(app.store.formats[fbig].is_complete(app.store), "the big draw finished too")
    shutil.rmtree(d)


def test_paced_swiss_keeps_the_field_level():
    print("\n[paced Swiss: on demand, strict tiers]")
    app, d = fresh()
    solo_field(app, 8, 5.0, 0.2)
    f = app.act("admin", "add_format", {"kind": "swiss", "name": "Swiss",
        "config": {"continuous": True, "paced": True, "rounds": 4},
        "entrant_ids": entrant_ids(app)})["format_id"]
    app.act("admin", "start_format", {"id": f})
    for e in entrant_ids(app):
        app.act("admin", "join_queue", {"entrant_id": e, "format_id": f})
    seen, crossed = set(), []

    def look():
        # a match's two entrants were busy from the moment it was seated, so
        # their games played now is what it was when they were paired
        pl = app.store.formats[f]._played(app.store)
        for t in app.store.tables.values():
            if t.match_id and t.match_id not in seen:
                seen.add(t.match_id)
                m = app.store.matches[t.match_id]
                if pl[m.entrant_a] != pl[m.entrant_b]:
                    crossed.append((pl[m.entrant_a], pl[m.entrant_b]))

    look()
    for _ in range(120):
        moved = False
        for n in sorted(app.store.tables):
            if app.store.tables[n].match_id:
                play_one(app, n)
                moved = True
        look()
        if not moved:
            break
    played = app.store.formats[f]._played(app.store)
    print("   games played per entrant:", sorted(played.values()))
    check(not crossed, f"every match was between equal games played {crossed}")
    check(set(played.values()) == {4}, "everyone played exactly the round budget")
    check(app.store.formats[f].is_complete(app.store), "it knows when it is done")
    shutil.rmtree(d)


def test_lowering_the_round_count_cuts_off():
    print("\n[a round count lowered mid-event cuts off what was drawn past it]")
    for pace in ("paced", "strict"):
        app, d = fresh()
        s = app.store
        solo_field(app, 8, 5.0, 0.2)
        cfg = {"rounds": 4, "continuous": pace != "strict", "paced": pace == "paced",
               "then_ko": True, "advance": 4}
        f = app.act("admin", "add_format", {"kind": "swiss", "name": "Swiss",
            "config": cfg, "entrant_ids": entrant_ids(app)})["format_id"]
        app.act("admin", "start_format", {"id": f})
        if pace != "strict":
            for e in entrant_ids(app):
                app.act("admin", "join_queue", {"entrant_id": e, "format_id": f})
        fo = s.formats[f]
        # play three rounds' worth; round four is then already under way
        while sum(1 for m in s.matches.values() if m.format_id == f
                  and m.status == "done" and m.meta.get("phase") == "swiss") < 12:
            for n in sorted(s.tables):
                if s.tables[n].match_id:
                    play_one(app, n)
        check(any(m.format_id == f and m.status == "live"
                  and m.meta.get("phase") == "swiss" for m in s.matches.values()),
              f"{pace}: a fourth-round match is on a table")
        before = fo._played(s)
        app.act("admin", "update_format", {"id": f, "config": dict(cfg, rounds=3)})
        check(not [m for m in s.matches.values() if m.format_id == f
                   and m.meta.get("phase") == "swiss" and m.status in ("pending", "live")],
              f"{pace}: lowering to three takes it back off the table")
        check(fo.phase == "ko", f"{pace}: and the knockout is drawn straight away")
        drain(app)
        # a fourth game already finished stays: it was played
        after = fo._played(s)
        check(all(after[e] <= max(before[e], 3) for e in after),
              f"{pace}: nobody played past three after the change")
        shutil.rmtree(d)


def test_paced_to_strict_mid_round_adapts():
    print("\n[switching paced to strict rounds in round one keeps everyone playing]")
    app, d = fresh()
    s = app.store
    solo_field(app, 10, 5.0, 0.2)
    cfg = {"rounds": 3, "continuous": True, "paced": True,
           "then_ko": True, "advance": 4}
    f = app.act("admin", "add_format", {"kind": "swiss", "name": "Swiss",
        "config": cfg, "entrant_ids": entrant_ids(app)})["format_id"]
    app.act("admin", "start_format", {"id": f})
    for e in entrant_ids(app):
        app.act("admin", "join_queue", {"entrant_id": e, "format_id": f})
    mine = lambda: [m for m in s.matches.values() if m.format_id == f
                    and m.status != "void"]
    check(len(mine()) >= 1, "paced draw has seated a first game")
    app.act("admin", "update_format", {"id": f, "config": dict(cfg, continuous=False, paced=False)})
    seen = {}
    for m in mine():
        for e in (m.entrant_a, m.entrant_b):
            if e:
                seen[e] = seen.get(e, 0) + 1
    check(all(seen.get(e, 0) == 1 for e in entrant_ids(app)),
          "everyone has exactly one first-round game after the switch")
    check({m.meta.get("round") for m in mine()} == {0}, "all numbered round one")
    check(not s.queue, "the stale queue is cleared")
    drain(app)
    fo = s.formats[f]
    check(fo.phase == "ko", "and the event runs on through the rounds to the knockout")
    shutil.rmtree(d)


def test_swiss_ko_drops_the_queue():
    print("\n[cutting a continuous Swiss to a knockout closes its queue]")
    app, d = fresh()
    solo_field(app, 8, 5.0, 0.1)
    f = app.act("admin", "add_format", {"kind": "swiss", "name": "Swiss",
        "config": {"continuous": True, "then_ko": True, "advance": 4},
        "entrant_ids": entrant_ids(app)})["format_id"]
    app.act("admin", "start_format", {"id": f})
    for e in entrant_ids(app):
        app.act("admin", "join_queue", {"entrant_id": e, "format_id": f})
    for _ in range(12):
        for n in sorted(app.store.tables):
            play_one(app, n)
    app.act("admin", "swiss_cut_ko", {"id": f})
    check(not app.store.queue, "the cut empties the Swiss queue")
    drain(app)
    check(not app.store.queue,
          "no knockout player gets dropped back into a queue nothing dispatches")
    check(not [m for m in app.store.matches.values()
               if m.format_id == f and m.status == "pending"
               and m.meta.get("phase") == "swiss"],
          "no stray Swiss fixtures survive the cut")
    shutil.rmtree(d)


def test_put_back_returns_players():
    print("\n[putting an open-play match back off its table]")
    app, d = fresh()
    solo_field(app, 10)
    f = app.act("admin", "add_format", {"kind": "open_play", "name": "Open",
        "config": {"mode": "singles"}})["format_id"]
    app.act("admin", "start_format", {"id": f})
    for e in entrant_ids(app):
        app.act("admin", "join_queue", {"entrant_id": e, "format_id": f})
    s = app.store
    m = [x for x in s.matches.values() if x.status == "live"][0]
    pair = [m.entrant_a, m.entrant_b]
    app.act("admin", "put_back", {"match_id": m.id})
    queued = {q.entrant_id for q in s.queue}
    playing = set()
    for t in s.tables.values():
        if t.match_id:
            mm = s.matches[t.match_id]
            playing |= {mm.entrant_a, mm.entrant_b}
    check(all(e in queued or e in playing for e in pair),
          "both players land back in the queue instead of vanishing")
    check(not [x for x in s.matches.values()
               if x.status == "pending" and x.format_id == f],
          "no un-seatable open-play match is left behind")
    shutil.rmtree(d)


def test_put_back_frees_the_table():
    print("\n[putting a scheduled fixture back gives the table to the next one]")
    app, d = fresh()
    solo_field(app, 16)
    f = app.act("admin", "add_format", {"kind": "groups", "name": "Main",
        "config": {"n_groups": 1, "then_ko": False},
        "entrant_ids": entrant_ids(app)})["format_id"]
    app.act("admin", "start_format", {"id": f})
    s = app.store
    first = s.tables[1].match_id
    app.act("admin", "put_back", {"match_id": first})
    # unseating alone put the identical fixture straight back on the same
    # table, because it was still the next one due
    check(s.tables[1].match_id != first, "the table goes to a different match")
    check(s.matches[first].status == "pending", "the put-back match is still to be played")
    check(s.matches[first].table is None, "and is not holding a table")
    check(s.matches[first].meta.get("deferred") == 1, "it is marked as put back once")

    order = app.store.formats[f].pending_fixtures(s)
    check(order and order[-1].id == first, "it sits at the back of the queue")

    app.act("admin", "put_back", {"match_id": s.tables[1].match_id})
    check(s.matches[first].meta.get("deferred") == 1, "putting another back leaves the first alone")

    # it must still get played rather than being lost
    drain(app)
    check(s.matches[first].status == "done", "a put-back match still gets played in the end")
    check(all(m.status == "done" for m in s.matches.values()
              if m.format_id == f and m.status != "void"),
          "and the draw finishes completely")
    shutil.rmtree(d)


def test_put_back_comes_round_again():
    print("\n[a put-back match returns when nothing else can use the table]")
    app, d = fresh()
    solo_field(app, 2)
    f = app.act("admin", "add_format", {"kind": "groups", "name": "Solo",
        "config": {"n_groups": 1, "then_ko": False},
        "entrant_ids": entrant_ids(app)})["format_id"]
    app.act("admin", "start_format", {"id": f})
    s = app.store
    mid = s.tables[1].match_id
    app.act("admin", "put_back", {"match_id": mid})
    check(s.matches[mid].meta.get("deferred") == 1, "it was put back once")
    # the only fixture there is, so the table has nothing else to offer and
    # it comes straight back rather than the evening stalling
    check(s.tables[1].match_id == mid,
          "with nothing else to play it comes round again by itself")
    app.act("admin", "put_back", {"match_id": mid})
    check(s.matches[mid].meta.get("deferred") == 2, "putting it back again counts again")
    drain(app)
    check(s.matches[mid].status == "done", "and it still gets played")
    shutil.rmtree(d)


def test_seat_now_moves_to_the_front():
    print("\n[Seat now moves a waiting match to the front, and Undo puts it back]")
    app, d = fresh()
    solo_field(app, 6)
    f = app.act("admin", "add_format", {"kind": "groups", "name": "Solo",
        "config": {"n_groups": 1, "then_ko": False},
        "entrant_ids": entrant_ids(app)})["format_id"]
    app.act("admin", "start_format", {"id": f})
    s = app.store
    line = lambda: [r["id"] for b in app.state("admin")["board"] for r in b["up"]]
    before = line()
    last = before[-1]
    out = app.act("admin", "queue_front", {"match_id": last})
    check(line()[0] == last or out.get("table"), "the match is first in line (or on a table)")
    check(set(line()) | ({last} if out.get("table") else set()) >= set(before) - {last},
          "nobody else left the line")
    check(all(r.get("deferred", 0) <= 0 for b in app.state("admin")["board"] for r in b["up"]),
          "nothing is marked put back by it")
    app.act("admin", "queue_front", {"match_id": last, "restore": out["was"]})
    if not out.get("table"):
        check(line() == before, "Undo puts the line back exactly as it was")
    try:
        app.act("referee", "queue_front", {"match_id": before[0]})
        check(False, "a referee cannot reorder the line")
    except PermissionError:
        check(True, "a referee cannot reorder the line")
    drain(app)
    check(all(m.status == "done" for m in s.matches.values() if m.format_id == f),
          "and every match still gets played")
    shutil.rmtree(d)


def test_drag_reorders_the_line():
    print("\n[Dragging on Up next puts a match where it was dropped, and Undo puts it back]")
    app, d = fresh()
    solo_field(app, 6)
    f = app.act("admin", "add_format", {"kind": "groups", "name": "Solo",
        "config": {"n_groups": 1, "then_ko": False},
        "entrant_ids": entrant_ids(app)})["format_id"]
    app.act("admin", "start_format", {"id": f})
    s = app.store
    line = lambda: [r["id"] for b in app.state("admin")["board"] for r in b["up"]]
    before = line()
    check(len(before) >= 4, "a line long enough to rearrange")
    # the third one up to second: nobody free, so nothing is seated by it
    mv = before[2]
    out = app.act("admin", "queue_move", {"match_id": mv, "before": before[1]})
    want = [before[0], mv, before[1]] + before[3:]
    check(line() == want, "it lands exactly where it was dropped")
    check(all(r.get("deferred", 0) <= 0 for b in app.state("admin")["board"] for r in b["up"]),
          "nothing is marked put back by it")
    seq = s.seq
    app.act("admin", "queue_move", {"match_id": mv, "before": before[1]})
    check(s.seq == seq, "dropping it where it already is writes nothing")
    app.act("admin", "queue_move", {"match_id": before[0]})
    check(line() == want[1:] + [before[0]], "no target sends it to the end")
    app.act("admin", "queue_move", {"match_id": before[0], "before": want[1]})
    app.act("admin", "queue_move", {"match_id": mv, "restore": out["was"]})
    check(line() == before, "Undo puts the line back exactly as it was")
    try:
        app.act("referee", "queue_move", {"match_id": before[0], "before": before[2]})
        check(False, "a referee cannot reorder the line")
    except PermissionError:
        check(True, "a referee cannot reorder the line")
    drain(app)
    check(all(m.status == "done" for m in s.matches.values() if m.format_id == f),
          "and every match still gets played")
    shutil.rmtree(d)


def test_to_front_in_open_play():
    print("\n[To front puts somebody waiting in open play ahead of everyone, and Undo puts them back]")
    app, d = fresh()
    ents = [add_pair(app, f"A{i}", 5, f"B{i}", 5, f"Pair {i}") for i in range(10)]
    fid = app.act("admin", "add_format", {"kind": "open_play", "name": "Open",
        "config": {"mode": "pairs", "scoring": {"best_of": 3, "points_to": 11}}})["format_id"]
    app.act("admin", "start_format", {"id": fid})
    for e in ents:
        app.act("admin", "join_queue", {"entrant_id": e, "format_id": fid})
    s = app.store
    waiting = lambda: [r["id"] for b in app.state("admin")["board"] for r in b["up"] if r["kind"] == "waiting"]
    nxt = lambda: [r["entrants"] for b in app.state("admin")["board"] for r in b["up"] if r["kind"] == "pairing"]
    before = waiting()
    check(len(before) >= 2, "people waiting behind the next pairing")
    last = before[-1]
    out = app.act("admin", "queue_to_front", {"entrant_id": last})
    check(not out.get("table"), "every table busy, so nobody is seated by it")
    check(any(last in p for p in nxt()), "the next match is made around them")
    other = waiting()[-1]
    app.act("admin", "queue_to_front", {"entrant_id": other})
    check(any(other in p for p in nxt()), "a second To front goes ahead of the first")
    app.act("admin", "queue_to_front", {"entrant_id": other, "restore": 0})
    app.act("admin", "queue_to_front", {"entrant_id": last, "restore": out["was"]})
    check(waiting() == before, "Undo puts the line back as it was")
    try:
        app.act("referee", "queue_to_front", {"entrant_id": last})
        check(False, "a referee cannot reorder the line")
    except PermissionError:
        check(True, "a referee cannot reorder the line")
    # a table frees: whoever was sent to the front is on it
    app.act("admin", "queue_to_front", {"entrant_id": last})
    play_one(app, sorted(s.tables)[0])
    check(any(m.status == "live" and last in (m.entrant_a, m.entrant_b) for m in s.matches.values()),
          "and the next free table goes to them")
    shutil.rmtree(d)


def test_undo_unwinds_a_bracket():
    print("\n[undoing a result takes back what it decided]")
    app, d = fresh()
    solo_field(app, 4, 8.0, -1.0)
    f = app.act("admin", "add_format", {"kind": "single_elim", "name": "KO",
        "config": {}, "entrant_ids": entrant_ids(app)})["format_id"]
    app.act("admin", "start_format", {"id": f})
    s = app.store
    semi = [m for m in s.matches.values()
            if m.format_id == f and m.meta.get("round") == 0][0]
    app.act("referee", "report", {"match_id": semi.id, "games": [[11, 5], [11, 5]]})
    feeds = semi.meta["feeds"]
    advanced = getattr(s.matches[feeds[0]], "entrant_" + feeds[1])
    check(advanced is not None, "the winner went through to the next round")
    app.act("referee", "reopen_match", {"match_id": semi.id})
    check(getattr(s.matches[feeds[0]], "entrant_" + feeds[1]) is None,
          "undoing it takes that player back out of the next round")
    check(s.matches[semi.id].status in ("pending", "live"),
          "and the match can be played again")
    app.act("referee", "report", {"match_id": semi.id, "games": [[5, 11], [5, 11]]})
    check(getattr(s.matches[feeds[0]], "entrant_" + feeds[1]) not in (None, advanced),
          "re-scoring it sends the other player through")
    shutil.rmtree(d)


def test_correcting_a_result_in_place():
    print("\n[fixing a score without undoing it first]")
    app, d = fresh()
    solo_field(app, 4, 8.0, -1.0)
    f = app.act("admin", "add_format", {"kind": "single_elim", "name": "KO",
        "config": {}, "entrant_ids": entrant_ids(app)})["format_id"]
    app.act("admin", "start_format", {"id": f})
    s = app.store
    semi = [m for m in s.matches.values()
            if m.format_id == f and m.meta.get("round") == 0][0]
    app.act("referee", "report", {"match_id": semi.id, "games": [[11, 5], [11, 5]]})
    feeds = semi.meta["feeds"]
    before = getattr(s.matches[feeds[0]], "entrant_" + feeds[1])
    app.act("referee", "report", {"match_id": semi.id, "games": [[5, 11], [5, 11]]})
    check(getattr(s.matches[feeds[0]], "entrant_" + feeds[1]) != before,
          "entering it the right way round re-resolves the bracket")
    check(s.matches[semi.id].games == [[5, 11], [5, 11]], "the corrected score is stored")
    shutil.rmtree(d)


def test_housekeeping():
    print("\n[sitting out, removing a table, seating by hand]")
    app, d = fresh()
    solo_field(app, 12)
    f = app.act("admin", "add_format", {"kind": "open_play", "name": "Open",
        "config": {"mode": "singles"}})["format_id"]
    app.act("admin", "start_format", {"id": f})
    for e in entrant_ids(app):
        app.act("admin", "join_queue", {"entrant_id": e, "format_id": f})
    s = app.store
    waiting = [q.entrant_id for q in s.queue][0]
    app.act("admin", "update_player",
            {"id": s.entrants[waiting].player_ids[0], "active": False})
    check(not any(q.entrant_id == waiting for q in s.queue),
          "sitting a waiting player out takes them out of the queue")
    busy = s.busy_players()
    check(not [q for q in s.queue if not s.entrant_available(q.entrant_id, busy)],
          "no permanently blocked ghost rows are left in the queue")

    # Removing a table with a live match on it once left the match with no
    # table and no way to score it. Now (round 2) the match finishes first:
    # the table takes nothing new and goes once it is free.
    mid = s.tables[1].match_id
    out = app.act("admin", "remove_table", {"number": 1})
    check(out.get("closing") and 1 in s.tables, "a table holding a live match is not pulled from under it")
    check(s.tables[1].match_id == mid, "and the match is still on it, scoreable")
    app.act("admin", "set_table", {"number": 1, "paused": True})
    app.act("admin", "put_back", {"match_id": mid})
    app.act("admin", "remove_table", {"number": 1})
    check(1 not in s.tables, "once it is free the table goes")

    cup = app.act("admin", "add_cup", {"name": "Cup A"})["cup_id"]
    app.act("admin", "set_table", {"number": 2, "cup_id": cup})
    pend = [m for m in s.matches.values() if m.status == "pending"]
    if pend:
        blocked = False
        try:
            app.act("admin", "assign", {"match_id": pend[0].id, "table": 2})
        except Exception:
            blocked = True
        check(blocked or s.tables[2].match_id != pend[0].id,
              "seating by hand respects another cup's reserved table")
    shutil.rmtree(d)


def test_table_split_and_share():
    print("\n[splitting tables between cups, and sharing them again]")
    app, d = fresh()
    ca = app.act("admin", "add_cup", {"name": "A"})["cup_id"]
    cb = app.act("admin", "add_cup", {"name": "B"})["cup_id"]
    app.act("admin", "split_tables", {"assignments": {"1": ca, "2": cb}})
    s = app.store
    check(s.tables[1].cup_id == ca and s.tables[2].cup_id == cb,
          "split assigns the tables it was given")
    check(s.tables[3].cup_id is None, "a table left out of the split stays shared")
    app.act("admin", "share_tables", {})
    check(all(t.cup_id is None for t in s.tables.values()),
          "sharing again clears every reservation")
    shutil.rmtree(d)


def test_lending_a_table_for_one_game():
    print("\n[lending a reserved table for one game]")
    app, d = fresh()
    s = app.store
    a, b = pool_event(app, cups=2)
    app.act("admin", "split_tables", {"assignments": {"1": a, "2": b}})
    app.act("admin", "event_meta", {"auto_lend": False})
    for n in ("Cleo", "Dan", "Eve", "Fay"):
        admit(app, n, b)
    app.act("admin", "set_table", {"number": 3, "cup_id": a})
    app.act("admin", "start_format", {"id": s.cups[b].format_id})
    busy_b = [t.number for t in s.tables.values() if t.match_id]
    check(2 in busy_b and 1 not in busy_b and 3 not in busy_b,
          "without a loan the other cup's tables stay empty")
    app.act("admin", "lend_table", {"number": 1})
    m = s.matches.get(s.tables[1].match_id) if s.tables[1].match_id else None
    check(m is not None and s.cup_of_format(s.formats[m.format_id]) == b,
          "the waiting cup is seated on the lent table")
    check(not s.tables[1].loan and s.tables[1].cup_id == a,
          "the loan is spent and the reservation is still the owner's")
    check(s.tables[3].match_id is None, "other reserved tables are untouched")
    shutil.rmtree(d)


def test_idle_reserved_tables_are_lent_by_themselves():
    print("\n[idle reserved tables lent automatically]")
    app, d = fresh()
    s = app.store
    a, b = pool_event(app, cups=2)
    app.act("admin", "split_tables", {"assignments": {"1": a, "2": b}})
    app.act("admin", "event_meta", {"auto_lend": False})
    for n in ("Cleo", "Dan", "Eve", "Fay"):
        admit(app, n, b)
    app.act("admin", "start_format", {"id": s.cups[b].format_id})
    check(s.tables[1].match_id is None, "switched off, the idle table stays empty")
    app.act("admin", "event_meta", {"auto_lend": True})
    check(s.tables[1].match_id is not None, "switched on, it is lent without asking")
    check(s.tables[1].cup_id == a, "and it is still reserved for its owner")
    shutil.rmtree(d)


def test_phase():
    print("\n[event phase]")
    app, d = fresh()
    s = app.store
    check(s.phase() == "live",
          "an unscheduled event behaves exactly as it did before")

    soon = (datetime.now() + timedelta(days=3)).strftime("%Y-%m-%dT%H:%M")
    app.act("admin", "event_meta", {"starts_at": soon})
    check(s.phase() == "announced", "scheduled ahead with nothing open — announced")

    cid = app.act("admin", "add_cup", {"name": "Singles"})["cup_id"]
    app.act("admin", "update_cup", {"id": cid, "registration": "open"})
    check(s.phase() == "registration", "a cup taking entries — registration")

    past = (datetime.now() - timedelta(minutes=5)).strftime("%Y-%m-%dT%H:%M")
    app.act("admin", "event_meta", {"starts_at": past})
    check(s.phase() == "live", "the clock flips it on its own at the start time")

    app.act("admin", "set_phase", {"phase": "doors"})
    check(s.phase() == "doors" and s.shows_console(), "a pin outranks the clock")
    app.act("admin", "set_phase", {"phase": ""})
    check(s.phase() == "live", "clearing the pin hands it back to the clock")
    shutil.rmtree(d)


def test_public_payload():
    print("\n[the public payload]")
    app, d = fresh()
    app.act("admin", "event_meta", {"blurb": "Bats provided.", "venue": "Turnhalle"})
    app.act("admin", "add_cup", {"name": "Singles"})
    add_player(app, "Jana", 7)
    pub = app.public_state()
    flat = json.dumps(pub)
    check(pub["blurb"] == "Bats provided." and pub["venue"] == "Turnhalle",
          "carries what the landing page needs")
    check([c["name"] for c in pub["cups"]] == ["Singles"], "lists the cups")
    check("Jana" not in flat, "leaks no roster")
    check("strength" not in flat, "leaks no strengths")
    check(app.keys["admin"] not in flat, "leaks no keys")
    shutil.rmtree(d)


def test_new_event():
    print("\n[new event]")
    app, d = fresh()
    s = app.store
    add_pair(app, "a", 5, "b", 5)
    cid = app.act("admin", "add_cup", {"name": "Singles"})["cup_id"]
    app.act("admin", "update_cup", {"id": cid, "registration": "open"})
    fid = app.act("admin", "add_format",
                  {"kind": "open_play", "config": {"cup_id": cid}})["format_id"]
    app.act("admin", "update_cup", {"id": cid, "format_id": fid})
    app.act("admin", "set_table", {"number": 2, "name": "Far table", "cup_id": cid})
    before = s.seq

    app.act("admin", "new_event", {"name": "October open"})
    check(not s.players and not s.entrants, "players and teams cleared")
    check(not s.formats and not s.format_order, "formats cleared")
    check(not s.queue, "queue cleared")
    check(s.tables[2].name == "Far table", "tables carry forward")
    check(cid in s.cups and s.cups[cid].registration == "open",
          "cups carry forward with their registration setup")
    check(s.cups[cid].format_id is None, "the cup's dead format pointer was cleared")
    check(s.event["name"] == "October open" and s.event["id"], "the new event is named")
    check(s.seq > before, "nothing was deleted from the log")

    eid = s.event["id"]
    s.replay()
    check(s.event["id"] == eid and not s.players, "replay is deterministic across it")
    s.rewind(before)
    check(any(p.name == "a" for p in s.players.values()),
          "rewinding back past it restores the old event")
    shutil.rmtree(d)


def test_wizard():
    print("\n[the new-event wizard]")
    app, d = fresh()
    s = app.store

    # last month: a roster, a cup, a format, a reserved table
    add_pair(app, "a", 5, "b", 5)
    old_cup = app.act("admin", "add_cup", {"name": "Singles"})["cup_id"]
    app.act("admin", "add_format", {"kind": "swiss", "config": {"cup_id": old_cup}})
    app.act("admin", "set_table", {"number": 1, "name": "By the door"})

    starts = FUTURE_START
    out = app.act("admin", "create_event", {
        "name": "October open", "venue": "Turnhalle", "blurb": "Bats provided.",
        "starts_at": starts,
        "cups": [
            {"name": "Singles cup", "entry": "single", "registration": "open",
             "blurb": "Five rounds.", "kind": "swiss",
             "config": {"rounds": 5, "paced": True, "continuous": True,
                        "scoring": {"best_of": 5, "points_to": 11}}},
            {"name": "Doubles cup", "entry": "pair", "registration": "closed",
             "kind": "groups", "config": {"n_groups": 2, "then_ko": True}},
        ],
        "tables": [{"name": "Table 1", "cup": -1}, {"name": "Table 2", "cup": 0},
                   {"name": "Table 3", "cup": 1}],
    })

    check(s.event["name"] == "October open" and s.event["venue"] == "Turnhalle",
          "the event is what the wizard was given")
    check(s.event["starts_at"] == starts, "with its start time")
    check(not s.players and not s.entrants, "last month's roster is gone")
    check("Singles" not in [c.name for c in s.cups.values()],
          "and so are the cups it replaced — ids recycle, names do not lie")
    check([c.name for c in s.cups.values()] == ["Singles cup", "Doubles cup"],
          "the cups it was given exist, in order")

    a, b = out["cup_ids"]
    check(s.cups[a].registration == "open" and s.cups[a].entry == "single",
          "a cup keeps its entry setup")
    fa = s.formats[s.cups[a].format_id]
    check(fa.kind == "swiss" and fa.config["rounds"] == 5,
          "each cup got its format, configured")
    check(fa.config["scoring"]["best_of"] == 5, "including its scoring")
    check(s.cup_of_format(fa) == a, "and the format points back at its cup")
    check(fa.entrant_ids == [], "nobody is entered until the door")

    check(len(s.tables) == 3, "the tables it was given")
    check(s.cup_of_table(s.tables[1]) is None, "a shared table stays shared")
    check(s.cup_of_table(s.tables[2]) == a, "a reserved one is reserved")
    check(s.tables[1].name == "Table 1", "the old table name was replaced, not merged")

    check(s.phase() == "announced" or s.phase() == "registration",
          "a scheduled event comes up on the site, not the console")

    s.replay()
    check(len(s.cups) == 2 and s.event["name"] == "October open",
          "the whole thing replays from the log")
    shutil.rmtree(d)


def test_wizard_writes_ordinary_events():
    print("\n[the wizard is not a second config path]")
    app, d = fresh()
    app.act("admin", "create_event", {
        "name": "Test", "cups": [{"name": "Cup", "kind": "single_elim",
                                  "config": {"third_place": True}}],
        "tables": [{"name": "T1", "cup": 0}]})
    kinds = [h["type"] for h in app.store.history(40)]
    check(set(kinds) <= {"event_new", "cup_add", "format_add", "cup_update",
                         "table_set", "table_remove"},
          "it emits only the events the Setup tabs already emit")
    check("event_new" in kinds, "starting with the event_new marker")
    shutil.rmtree(d)


def test_site():
    print("\n[the site]")
    app, d = fresh()
    s = app.store
    app.act("admin", "create_event", {
        "name": "October open", "venue": "Turnhalle", "blurb": "Bats provided.",
        "starts_at": FUTURE_START,
        "cups": [{"name": "Singles cup", "entry": "single", "registration": "open",
                  "kind": "swiss", "config": {"rounds": 3,
                                              "scoring": {"best_of": 5, "points_to": 11}}}],
        "tables": [{"name": "Table 1", "cup": -1}, {"name": "Table 2", "cup": -1}]})

    pub = app.public_state()
    cup = pub["cups"][0]
    check(cup["format_line"] and cup["scoring"] == "Best of 5 to 11",
          "a cup explains its own format and scoring")
    check(pub["open"] is True, "the payload says entries are open")
    check("podium" not in cup, "no results while it has not been played")

    # play it out, then put the site back up
    eids = [add_pair(app, f"p{i}", 5, f"q{i}", 5) for i in range(4)]
    fid = s.cups[pub["cups"][0]["id"]].format_id
    app.act("admin", "start_format", {"id": fid, "entrant_ids": eids})
    drain(app)
    app.act("admin", "set_phase", {"phase": "done"})

    pub = app.public_state()
    podium = pub["cups"][0].get("podium") or []
    check(podium and podium[0]["place"] == 1, "afterwards the site says who won")
    check(all(p["name"] for p in podium), "with real names on it")
    check(len(podium) <= 3, "and stops at three")

    flat = json.dumps(pub)
    check(app.keys["admin"] not in flat and "strength" not in flat,
          "the results face leaks no more than the rest of it")
    shutil.rmtree(d)


def test_link_preview():
    print("\n[a pasted link]")
    app, d = fresh()
    Handler.app = app
    srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    port = srv.server_address[1]

    def get(path):
        c = http.client.HTTPConnection("127.0.0.1", port)
        c.request("GET", path)
        return c.getresponse().read().decode()

    app.act("admin", "create_event", {
        "name": "October open", "venue": "Turnhalle",
        "blurb": 'Bats & "everything" provided.',
        "starts_at": FUTURE_START, "cups": [], "tables": []})
    html = get("/")
    check("<title>October open</title>" in html, "the page is titled after the event")
    check('og:title" content="October open"' in html, "and carries a link-preview card")
    check("Turnhalle" in html and "October" in html,
          "with the date and venue in the description")
    check("&quot;everything&quot;" in html and '"everything"' not in html.split("og:description")[1][:200],
          "a blurb with quotes in it cannot break out of the tag")
    check("<!--META-->" not in html, "the placeholder is gone")

    poster = get("/print?mode=event&base=http%3A%2F%2Fx%2F")
    check("October open" in poster and "Turnhalle" in poster,
          "the noticeboard poster advertises the event")
    check("enter your name" in poster, "and says what the QR code is for")
    srv.shutdown()
    shutil.rmtree(d)


def test_registration():
    print("\n[registration]")
    app, d = fresh()
    s = app.store
    app.act("admin", "create_event", {
        "name": "October open", "starts_at": "2099-10-04T19:00",
        "cups": [{"name": "Singles", "entry": "single", "registration": "open",
                  "kind": "swiss", "config": {"rounds": 3}},
                 {"name": "Doubles", "entry": "pair", "registration": "open",
                  "kind": "groups", "config": {}},
                 {"name": "Veterans", "entry": "single", "registration": "closed",
                  "kind": "swiss", "config": {}}],
        "tables": [{"name": "T1", "cup": -1}]})
    singles, doubles, shut = [c["id"] for c in app.public_state()["cups"]]

    out = app.act("public", "register",
                  {"cup_id": singles, "name": "Jana Berger", "strength": 7,
                   "note": "Arriving a bit late."})
    r = s.registrations[out["registration_id"]]
    check(r.name == "Jana Berger" and r.strength == 7.0, "an entry is taken")
    check(r.status == "pending", "and sits pending")
    check(not s.players and not s.entrants,
          "it creates no player and no entrant — nothing the dispatcher sees")

    app.act("public", "register", {"cup_id": doubles, "kind": "pair",
                                   "name": "Ada Lenz", "partner_name": "Ben Ott",
                                   "team_name": "Two Left Hands"})
    app.act("public", "register", {"cup_id": doubles, "kind": "seeking", "name": "Milo Frey"})
    check(len(s.regs_for_cup(doubles)) == 2, "pairs and lone entrants both land")
    check(s.regs_for_cup(doubles)[1].kind == "seeking",
          "somebody without a partner says so")

    def refused(data, why):
        try:
            app.act("public", "register", data)
        except ValueError:
            return True
        print("   (accepted when it should not have:", why + ")")
        return False

    check(refused({"cup_id": shut, "name": "X"}, "closed cup"),
          "a cup that is not taking entries refuses")
    check(refused({"cup_id": singles, "name": "  "}, "blank name"),
          "so does a blank name")
    check(refused({"cup_id": "nope", "name": "X"}, "unknown cup"),
          "and an unknown cup")
    check(refused({"cup_id": doubles, "kind": "pair", "name": "A"}, "half a pair"),
          "a pair needs both names")
    check(refused({"cup_id": singles, "name": "Jana"}, "first name only")
          and refused({"cup_id": doubles, "kind": "pair", "name": "Ada Lenz", "partner_name": "Ben"},
                      "partner by first name only"),
          "signing up from home takes whole names, the partner's too")

    # claims are claims: clamped and trimmed, never trusted
    out = app.act("public", "register",
                  {"cup_id": singles, "name": "  Spacey   Name  ", "strength": 99,
                   "note": "x" * 900})
    r = s.registrations[out["registration_id"]]
    check(r.strength == 10.0, "a silly strength is clamped, not believed")
    check(r.name == "Spacey Name", "whitespace is tidied")
    check(len(r.note) == 500, "the notes box has a ceiling")

    # entering a singles cup as a pair cannot smuggle a second player in
    out = app.act("public", "register", {"cup_id": singles, "kind": "pair",
                                         "name": "Solo Single", "partner_name": "Ghost Pair"})
    check(s.registrations[out["registration_id"]].partner_name == "",
          "a singles cup takes one name however the form is filled in")

    check(app.public_state().get("registrations") is None
          and "Jana" not in json.dumps(app.public_state()),
          "the public payload gives no entry list away")
    check(len(app.state("admin")["registrations"]) == 5, "the admin sees them all")
    check(app.state("public")["registrations"] == [], "a spectator sees none")

    s.replay()
    check(len(s.registrations) == 5, "they replay from the log")
    shutil.rmtree(d)


def test_registration_closes():
    print("\n[registration and the clock]")
    app, d = fresh()
    s = app.store
    app.act("admin", "create_event", {
        "name": "E", "starts_at": "2099-10-04T19:00",
        "cups": [{"name": "Singles", "registration": "open", "kind": "swiss",
                  "config": {}}], "tables": []})
    cid = app.public_state()["cups"][0]["id"]
    app.act("admin", "set_phase", {"phase": "live"})
    ok = True
    try:
        app.act("public", "register", {"cup_id": cid, "name": "Late Comer"})
        ok = False
    except ValueError:
        pass
    check(ok, "once the console is up the form stops taking entries")

    app.act("admin", "set_phase", {"phase": ""})
    app.act("public", "register", {"cup_id": cid, "name": "Early Bird"})
    check(len(s.pending_regs()) == 1, "and takes them again when it is not")

    app.act("admin", "new_event", {"name": "Next one"})
    check(not s.registrations, "a new event does not inherit last event's entries")
    shutil.rmtree(d)


def test_registration_throttle():
    print("\n[the public write path has a ceiling]")
    app, d = fresh()
    Handler.app = app
    srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    port = srv.server_address[1]
    app.act("admin", "create_event", {
        "name": "E", "starts_at": "2099-10-04T19:00",
        "cups": [{"name": "Singles", "registration": "open", "kind": "swiss",
                  "config": {}}], "tables": []})
    cid = app.public_state()["cups"][0]["id"]

    def post(name):
        c = http.client.HTTPConnection("127.0.0.1", port)
        c.request("POST", "/api/action", json.dumps(
            {"op": "register", "data": {"cup_id": cid, "name": name + " Doe"}}),
            {"Content-Type": "application/json"})
        return c.getresponse().status

    codes = [post(f"P{i}") for i in range(9)]
    check(codes[0] == 200, "the first one goes through")
    check(429 in codes, "hammering it gets cut off")
    check(len(app.store.pending_regs()) == app.REG_BURST,
          "and no more than the burst was ever written")
    srv.shutdown()
    shutil.rmtree(d)


def door_event(app, entry="single", kind="swiss"):
    app.act("admin", "create_event", {
        "name": "October open", "starts_at": "2099-10-04T19:00",
        "cups": [{"name": "Cup", "entry": entry, "registration": "open",
                  "kind": kind, "config": {"rounds": 3}}],
        "tables": [{"name": "T1", "cup": -1}]})
    return app.public_state()["cups"][0]["id"]


def test_the_door():
    print("\n[the door]")
    app, d = fresh()
    s = app.store
    cup = door_event(app)
    rid = app.act("public", "register",
                  {"cup_id": cup, "name": "Jana Berger", "strength": 9})["registration_id"]

    out = app.act("admin", "admit", {"registration_id": rid, "strength": 7})
    check(s.registrations[rid].status == "confirmed", "confirming marks the entry")
    check(s.registrations[rid].entrant_id == out["entrant_id"],
          "and records what it became")
    e = s.entrants[out["entrant_id"]]
    check(e.name == "Jana" and len(e.player_ids) == 1, "a player exists now")
    check(s.players[e.player_ids[0]].full == "Jana Berger",
          "the wall calls her Jana; the desk keeps the surname")
    check(s.players[e.player_ids[0]].strength == 7.0,
          "at the strength the door set, not the one they claimed")
    f = s.formats[s.cups[cup].format_id]
    check(out["entrant_id"] in f.entrant_ids, "and they are in the draw")
    check(out["where"] == "entered", "which the door is told")

    ok = True
    try:
        app.act("admin", "admit", {"registration_id": rid})
        ok = False
    except ValueError:
        pass
    check(ok, "confirming twice is refused")

    # a walk-in is the same thing with no entry behind it
    out = app.act("admin", "admit", {"cup_id": cup, "name": "Ilya Marek", "strength": 6})
    check(out["where"] == "entered" and len(s.entrants) == 2,
          "a walk-in goes in the same way")
    check(not s.pending_regs(), "and leaves no phantom entry behind")
    shutil.rmtree(d)


def test_the_door_pairs():
    print("\n[the door, pairs]")
    app, d = fresh()
    s = app.store
    cup = door_event(app, entry="pair", kind="groups")
    rid = app.act("public", "register",
                  {"cup_id": cup, "kind": "pair", "name": "Ada Lenz", "strength": 6,
                   "partner_name": "Ben Ott", "partner_strength": 4,
                   "team_name": "Two Left Hands"})["registration_id"]
    out = app.act("admin", "admit", {"registration_id": rid})
    e = s.entrants[out["entrant_id"]]
    check(len(e.player_ids) == 2, "a pair confirms as two players")
    check(e.name == "Two Left Hands", "under the name they gave themselves")
    check(sorted(s.players[i].strength for i in e.player_ids) == [4.0, 6.0],
          "each with their own strength")

    rid2 = app.act("public", "register",
                   {"cup_id": cup, "kind": "seeking", "name": "Milo Frey"})["registration_id"]
    out = app.act("admin", "admit", {"registration_id": rid2,
                                     "kind": "pair", "partner_name": "Sofia"})
    check(len(s.entrants[out["entrant_id"]].player_ids) == 2,
          "somebody who wanted a partner can be paired up at the door")
    shutil.rmtree(d)


def test_the_door_after_the_draw_starts():
    print("\n[confirming late]")
    app, d = fresh()
    s = app.store
    cup = door_event(app, kind="single_elim")
    fid = s.cups[cup].format_id
    for n in ("A", "B", "C", "D"):
        app.act("admin", "admit", {"cup_id": cup, "name": n})
    app.act("admin", "start_format", {"id": fid})

    out = app.act("admin", "admit", {"cup_id": cup, "name": "Latecomer"})
    check(out["where"] == "roster", "a started knockout does not silently take them")
    check(out["why"], "and the door is told why")
    check(any(e.name == "Latecomer" for e in s.entrants.values()),
          "they are still in the roster, not dropped on the floor")
    shutil.rmtree(d)


def test_directory():
    print("\n[the club directory]")
    app, d = fresh()
    s = app.store
    cup = door_event(app)
    rid = app.act("public", "register",
                  {"cup_id": cup, "name": "Jana Berger", "strength": 9})["registration_id"]
    app.act("admin", "admit", {"registration_id": rid, "strength": 7})
    who = s.person_by_name("Jana Berger")
    check(who is not None, "confirming somebody adds them to the directory")
    check(who.strength == 7.0, "at the strength the door settled on")

    # tuning during the evening is what next month starts from
    pl = [p for p in s.players.values() if p.full == "Jana Berger"][0]
    app.act("admin", "update_player", {"id": pl.id, "strength": 8})
    check(s.people[who.id].strength == 8.0, "a strength tuned tonight writes back")

    app.act("admin", "new_event", {"name": "November open"})
    check(not s.players, "a new event clears the roster")
    check(s.person_by_name("Jana Berger").strength == 8.0,
          "but the directory outlives it, with the number still on it")

    out = app.act("admin", "add_from_directory", {"person_id": who.id})
    check(s.players[s.entrants[out["entrant_id"]].player_ids[0]].strength == 8.0,
          "adding her back starts from what we learned, not from five")
    check(s.person_playing(who.id) is not None, "and she counts as playing")

    ok = True
    try:
        app.act("admin", "add_from_directory", {"person_id": who.id})
        ok = False
    except ValueError:
        pass
    check(ok, "adding the same person twice is refused")

    check("  jana   BERGER " and s.person_by_name("  jana   BERGER ") is not None,
          "matching ignores case and stray spaces")
    check(s.person_by_name("J. Berger") is None,
          "and does not guess at near misses")

    flat = json.dumps(app.public_state())
    check("Jana" not in flat, "the directory never reaches the public page")
    check(len(app.state("admin")["people"]) >= 1, "the admin sees it")
    check(app.state("referee")["people"] == [], "a referee does not")
    shutil.rmtree(d)


def test_routing():
    print("\n[phase-driven root]")
    app, d = fresh()
    Handler.app = app
    srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    port = srv.server_address[1]

    def get(path):
        c = http.client.HTTPConnection("127.0.0.1", port)
        c.request("GET", path)
        r = c.getresponse()
        return r.status, r.read().decode()

    soon = (datetime.now() + timedelta(days=3)).strftime("%Y-%m-%dT%H:%M")
    app.act("admin", "event_meta", {"starts_at": soon})
    check("site.js" in get("/")[1], "the plain URL is the site before the doors open")
    check("app.js" in get("/a/" + app.keys["admin"])[1],
          "the admin link is the console whatever the phase")
    check("app.js" in get("/r/" + app.keys["referee"])[1],
          "so is the referee link")
    check("desk.js" in get("/d/" + app.keys["door"])[1],
          "the door link is the registration desk")
    check("site.js" in get("/join")[1], "/join is the site")
    check(get("/api/public")[0] == 200, "/api/public answers")
    app.act("admin", "set_phase", {"phase": "live"})
    check("/static/mobile.js" in get("/")[1], "once live the plain URL is the phone page")
    check("/static/app.js" in get("/?console")[1], "and ?console still opens the console")
    check("/static/mobile.js" in get("/?sim=1")[1], "the sandbox has a phone page too")
    check("/static/app.js" in get("/?sim=1&console")[1], "and its console behind ?console")
    check("/static/app.js" in get("/?past=x")[1], "a past event is the console")
    check("/static/mobile.js" in get("/tg")[1], "the Mini App is the same page")
    st = json.loads(get("/api/state")[1])
    check(all("ahead" in r for b in st["board"] for r in b["up"]),
          "every board row says how many matches go before it")
    app.act("admin", "set_phase", {"phase": "done"})
    check("site.js" in get("/")[1], "afterwards the site comes back")
    srv.shutdown()
    shutil.rmtree(d)


def test_a_bad_event_never_reaches_the_log():
    """The log is the truth, so nothing that cannot be replayed may enter it.

    Committing before applying meant a payload the handler could not read
    was already written by the time it raised: the caller saw an error and
    assumed nothing had happened, and the store then refused to load on the
    next restart. Days later, in the hall."""
    print("\n[a bad event never reaches the log]")
    app, d = fresh()
    app.act("admin", "add_cup", {"name": "Singles"})
    good = app.store.seq

    # "cup_id" is not the key the handler reads; it wants "id"
    try:
        app.act("admin", "update_cup", {"cup_id": "C1", "registration": "open"})
        check(False, "a payload the handler cannot read is refused")
    except Exception:
        check(True, "a payload the handler cannot read is refused")

    check(app.store.seq == good, "and the log did not grow")
    rows = app.store.conn.execute(
        "SELECT COUNT(*) FROM events WHERE type='cup_update'").fetchone()[0]
    check(rows == 0, "nothing was written to take back")

    # the state it half-touched is still sound, and still writable
    app.act("admin", "update_cup", {"id": "C1", "registration": "open"})
    check(app.store.cups["C1"].registration == "open", "the correct call still works")

    # and the whole point: it still opens next time
    app.store.conn.close()
    reopened = App(d)
    check(reopened.store.cups["C1"].registration == "open",
          "and the store still replays from cold")
    shutil.rmtree(d)


def test_a_failed_cascade_is_all_or_nothing():
    """Applying can append — a result that ends a Swiss builds the knockout.
    Those inner writes belong to the outer one."""
    print("\n[a failed cascade leaves nothing behind]")
    app, d = fresh()
    app.act("admin", "add_cup", {"name": "Cup"})
    before = app.store.seq
    try:
        app.act("admin", "update_cup", {})          # no id at all
    except Exception:
        pass
    check(app.store.seq == before, "a throwing apply advances nothing")
    n = app.store.conn.execute("SELECT COUNT(*) FROM events").fetchone()[0]
    check(n == before, "and the log holds exactly what succeeded")
    shutil.rmtree(d)



def pool_event(app, cups=1, kind="swiss", config=None):
    app.act("admin", "create_event", {
        "name": "Pool night", "starts_at": "2099-10-04T19:00",
        "cups": [{"name": f"Cup {chr(65 + i)}", "entry": "single", "registration": "open",
                  "kind": kind, "config": config or {"continuous": True, "paced": True,
                                                     "rounds": 3}}
                 for i in range(cups)],
        "tables": [{"name": "T1", "cup": -1}, {"name": "T2", "cup": -1}]})
    return list(app.store.cup_order)


def admit(app, name, cup=None, **kw):
    return app.act("admin", "admit", {"name": name, "cup_id": cup, "kind": "single",
                                      "strength": 5, **kw})


def test_the_pool():
    print("\n[a cup has one list of people, and the draw is fed from it]")
    app, d = fresh()
    s = app.store
    (cup,) = pool_event(app)
    f = s.formats[s.cups[cup].format_id]

    # people arrive by every route before the draw starts: the door (a
    # registration), a walk-in, the directory, and add-by-hand
    reg = app.act("public", "register", {"cup_id": cup, "name": "Reg Ina", "strength": 5,
                                         "kind": "single"})["registration_id"]
    admit(app, "", cup, registration_id=reg)
    admit(app, "Walk Ulf", cup)
    app.act("admin", "add_player", {"name": "Hand Hedda", "strength": 5, "cup_id": cup})
    check(len(s.cup_pool(cup)) == 3, "every way in lands in the cup's pool")
    check(f.entrant_ids == s.cup_pool(cup), "and the draw reads the same list")

    app.act("admin", "start_format", {"id": f.id})
    check(sum(1 for t in s.tables.values() if t.match_id) == 1,
          "starting it seats a match straight away")
    playing = {x for t in s.tables.values() if t.match_id
               for x in (s.matches[t.match_id].entrant_a, s.matches[t.match_id].entrant_b)}
    waiting = {q.entrant_id for q in s.queue}
    check(playing | waiting == set(s.cup_pool(cup)),
          "everybody is either playing or waiting — nobody was left off the queue")

    admit(app, "Late Lena", cup)
    late = s.cup_pool(cup)[-1]
    on_a_table = {x for t in s.tables.values() if t.match_id
                  for x in (s.matches[t.match_id].entrant_a, s.matches[t.match_id].entrant_b)}
    check(late in f.entrant_ids and (late in {q.entrant_id for q in s.queue}
                                     or late in on_a_table),
          "somebody admitted mid-evening goes straight into the pairing pool")
    check(len(on_a_table) == 4, "and with a second free table they are paired at once")

    # finishing a match puts both back without anyone doing anything
    m = s.matches[[t.match_id for t in s.tables.values() if t.match_id][0]]
    app.act("referee", "report", {"match_id": m.id, "games": [[11, 5], [11, 5]]})
    back = {q.entrant_id for q in s.queue} | {
        x for t in s.tables.values() if t.match_id
        for x in (s.matches[t.match_id].entrant_a, s.matches[t.match_id].entrant_b)}
    check({m.entrant_a, m.entrant_b} <= back, "finishing a match returns both players to the pool")
    shutil.rmtree(d)


def test_the_pool_rules():
    print("\n[which cup — the one thing every way in has to say]")
    app, d = fresh()
    s = app.store
    a, b = pool_event(app, cups=2)
    for op, body in (("add_player", {"name": "X", "strength": 5}),
                     ("admit", {"name": "X", "kind": "single"})):
        try:
            app.act("admin", op, body)
            ok = False
        except ValueError:
            ok = True
        check(ok, f"{op} with two cups and no cup named is refused, not guessed")
    check(not s.players and not s.entrants,
          "and the refusal leaves nothing half-written behind")
    admit(app, "Ana", a)
    e = s.cup_pool(a)[0]
    fa, fb = (s.formats[s.cups[c].format_id] for c in (a, b))
    check(fa.entrant_ids == [e] and fb.entrant_ids == [], "each draw sees only its own cup")
    app.act("admin", "update_entrant", {"id": e, "cup_id": b})
    check(fa.entrant_ids == [] and fb.entrant_ids == [e],
          "moving somebody to the other cup moves them between the draws")
    shutil.rmtree(d)

    app, d = fresh()
    (only,) = pool_event(app)
    app.act("admin", "add_player", {"name": "Solo", "strength": 5})
    check(app.store.entrants["E1"].cup_id == only,
          "with exactly one cup there is nothing to ask")
    shutil.rmtree(d)


def test_resting_and_put_back():
    print("\n[resting, and putting a match back]")
    # The Swiss below may only pair players who have not met, so whether a
    # different fair pairing still exists after four rounds depends on the
    # draws. Start from the same random state every time, not whatever the
    # tests before this one left behind.
    reseed()
    app, d = fresh()
    s = app.store
    (cup,) = pool_event(app, config={"continuous": True, "paced": False})
    for n in "ABCDEF":
        admit(app, n, cup)
    f = s.formats[s.cups[cup].format_id]
    app.act("admin", "start_format", {"id": f.id})
    waiting = [q.entrant_id for q in s.queue][0]
    app.act("referee", "set_resting", {"entrant_id": waiting})
    check(waiting not in {q.entrant_id for q in s.queue}, "resting takes somebody out of the queue")
    for _ in range(4):
        for n in sorted(s.tables):
            play_one(app, n)
    check(waiting not in {q.entrant_id for q in s.queue}
          and not any(waiting in (s.matches[t.match_id].entrant_a, s.matches[t.match_id].entrant_b)
                      for t in s.tables.values() if t.match_id),
          "and they stay out however many matches finish around them")
    app.act("referee", "set_resting", {"entrant_id": waiting, "resting": False})
    check(waiting in {q.entrant_id for q in s.queue} or any(
        waiting in (s.matches[t.match_id].entrant_a, s.matches[t.match_id].entrant_b)
        for t in s.tables.values() if t.match_id), "bringing them back puts them in the pool")

    old = s.tables[1].match_id
    out = app.act("admin", "put_back", {"match_id": old})
    check(out["reseated"] is False and s.tables[1].match_id != old,
          "putting a match back gives the table to somebody else when there is somebody")
    shutil.rmtree(d)

    app, d = fresh()
    s = app.store
    (cup,) = pool_event(app)
    admit(app, "P", cup); admit(app, "Q", cup)
    app.act("admin", "start_format", {"id": s.cups[cup].format_id})
    out = app.act("admin", "put_back", {"match_id": s.tables[1].match_id})
    check(out["reseated"] is True,
          "and says so when nobody else can play, instead of pretending they went away")
    shutil.rmtree(d)


def test_a_reset_draw_leaves_no_old_bracket():
    print("\n[a draw that was reset does not show its old bracket]")
    from tt.formats import bracket_view
    app, d = fresh()
    s = app.store
    (cup,) = pool_event(app, config={"continuous": True, "paced": True, "rounds": 3,
                                     "then_ko": True, "advance": 4})
    for n in "ABCDEF":
        admit(app, n, cup)
    f = s.formats[s.cups[cup].format_id]
    app.act("admin", "start_format", {"id": f.id})
    app.act("admin", "swiss_cut_ko", {"id": f.id})
    check(bracket_view(s, f.id) is not None, "a real bracket is shown")
    app.act("admin", "reset_format", {"id": f.id})
    check(bracket_view(s, f.id) is None, "a reset draw shows none")
    shutil.rmtree(d)


# ------------------------------------------------- a night nobody referees
from tt import server as _srv


def phone_in_hall(app, key, op, d, post, origin=""):
    """The phone page as a phone in the hall uses it: with tonight's code
    from the poster, which is what lets it act at all."""
    return _srv.phone(app, key, op, d, post, origin, app.checkin_code())


def self_run_night(app, mode="singles", n=4, tables=1):
    """An open-play night set up to run itself, with n people checked in."""
    (cup,) = pool_event(app, kind="open_play", config={"mode": mode})
    s = app.store
    for t in list(s.tables)[tables:]:
        app.act("admin", "remove_table", {"number": t})
    app.act("admin", "set_phase", {"phase": "doors"})
    app.act("admin", "update_cup", {"id": cup, "self_checkin": True, "player_scores": True})
    app.act("admin", "start_format", {"id": s.cups[cup].format_id})
    keys = {}
    for i in range(n):
        out = phone_in_hall(app, "", "checkin", {"cup_id": cup, "name": f"P{i} Test"}, True)
        keys[f"P{i}"] = out["key"]
    return cup, keys


def on_table(app, keys):
    """The two keys whose people are on table 1, a-side first."""
    s = app.store
    m = s.matches[s.tables[1].match_id]
    name = lambda pid: s.players[pid].name
    return m, keys[name(m.side_a[0])], keys[name(m.side_b[0])]


def _raises(fn, exc=Exception):
    try:
        fn()
    except exc:
        return True
    return False


def test_the_clock_asks_and_never_decides():
    print("\n[round 2: a match running long is never dropped by the clock — the players are asked]")
    app, d = fresh()
    s = app.store
    (cup,) = pool_event(app, kind="open_play", config={"mode": "singles"})
    for t in list(s.tables)[1:]:
        app.act("admin", "remove_table", {"number": t})
    app.act("admin", "set_phase", {"phase": "live"})
    for n in ("Ana Roth", "Ben Ott", "Cem Kaya", "Dora Lenz"):
        app.act("admin", "admit", {"cup_id": cup, "name": n})
    app.act("admin", "update_cup", {"id": cup, "player_scores": True, "void_after_min": 5})
    app.act("admin", "start_format", {"id": s.cups[cup].format_id})
    m = s.matches[s.tables[1].match_id]
    real = s.clock
    late = m.started_ts + 3 * 3600
    app.sweep(now=late)
    check(m.status == "live", "hours past running long, even with the old drop setting: still on its table")
    who = lambda pid: s.players[pid].person_id
    a = who(next(iter(m.side_a)))
    check(_raises(lambda: play.not_played(app, {"person_id": a})), "'not played' only once it has run long")
    from tt import board
    up = board.cup_board(s, s.cup_key(s.formats[m.format_id]), app)["up"]
    nxt = next(r for r in up if r.get("on_deck"))
    waiting = who(s.entrants[nxt["entrants"][0]].player_ids[0])
    check(_raises(lambda: play.table_free(app, {"person_id": waiting, "table": 1})), "nor 'the table looks empty'")
    t_late = m.started_ts + 3 * 3600
    s.clock = lambda: t_late
    st = app.state("public")
    row = st["board"][0]["playing"][0]
    check(not row["entered"] and st["board"][0]["overdue_after"] < 3 * 3600, "the phones can see it has run long with nothing entered")
    out = play.claim(app, {"person_id": a, "games": [[11, 5], [11, 5]]})
    check(_raises(lambda: play.not_played(app, {"person_id": a})), "a result waiting for an answer is never thrown away")
    check(_raises(lambda: play.table_free(app, {"person_id": waiting, "table": 1})), "not from the next in line either")
    app.act("system", "score_withdraw", {"person_id": a, "claim_id": out["id"]})
    check(_raises(lambda: play.table_free(app, {"person_id": who(m.side_b[0]), "table": 1})),
          "only the entry next up may free it")
    play.table_free(app, {"person_id": waiting, "table": 1})
    check(m.status == "void" and not s.done_matches(), "the next in line frees it: nothing counts")
    m2 = s.matches[s.tables[1].match_id]
    check(nxt["entrants"][0] in (m2.entrant_a, m2.entrant_b), "and they are the ones seated")
    t_late2 = m2.started_ts + 3 * 3600
    s.clock = lambda: t_late2
    p2 = who(next(iter(m2.side_a)))
    play.not_played(app, {"person_id": p2})
    check(m2.status == "void" and not s.done_matches(), "'not played': one side is enough, nothing counts")
    s.clock = real
    shutil.rmtree(d)


def test_what_a_phone_may_do_follows_its_cup():
    print("\n[a phone acts only where its cup lets players act]")
    app, d = fresh()
    s = app.store
    (cup,) = pool_event(app, kind="open_play", config={"mode": "singles"})
    for t in list(s.tables)[1:]:
        app.act("admin", "remove_table", {"number": t})
    app.act("admin", "set_phase", {"phase": "doors"})
    for n in ("Ana Roth", "Ben Ott"):
        app.act("admin", "admit", {"cup_id": cup, "name": n})
    app.act("admin", "start_format", {"id": s.cups[cup].format_id})
    pid = next(p.id for p in s.players.values() if p.name == "Ana")
    eid = next(e.id for e in s.entrants.values() if pid in e.player_ids)

    def refused(*a):
        try:
            phone_in_hall(app, *a)
        except (ValueError, PermissionError):
            return True
        return False

    check(refused("", "claim_name", {"player_id": pid}, True),
          "a night run at the desk gives no phone a key, code or not")
    app.act("admin", "update_cup", {"id": cup, "player_scores": True})
    key = phone_in_hall(app, "", "claim_name", {"player_id": pid}, True)["key"]
    check(key, "with players entering results, a phone in the hall takes its name")
    check(refused(key, "rest", {"eid": eid, "on": 1}, True)
          and refused(key, "leave", {"eid": eid, "on": 1}, True),
          "but breaks and going home stay with the desk while it checks people in")
    check(eid not in phone_in_hall(app, key, "", {}, False)["rules"]["breaks"],
          "and the page is told so, so it offers neither")
    app.act("admin", "update_cup", {"id": cup, "self_checkin": True})
    check(not refused(key, "rest", {"eid": eid, "on": 1}, True),
          "once players check themselves in, coming and going is theirs too")
    phone_in_hall(app, key, "rest", {"eid": eid, "on": 0}, True)
    app.act("admin", "update_cup", {"id": cup, "player_scores": False})
    s.clock = lambda: time.time() + 3600
    check(refused(key, "no_show", {}, True),
          "and scrapping a match for a no-show is only for a night players run themselves")
    shutil.rmtree(d)


def test_the_old_event_switch_moves_onto_the_cups():
    print("\n[an event from before per-cup settings keeps behaving, and says so per cup]")
    app, d = fresh()
    (a, b) = pool_event(app, cups=2)
    app.act("admin", "event_meta", {"player_scores": True, "score_auto_min": 3})
    app.act("admin", "update_cup", {"id": b, "player_scores": False})
    app2 = App(app.data_dir)
    s = app2.store
    check(s.cups[a].player_scores is True and s.cups[a].score_auto_min == 3,
          "a cup that never said takes the event's old switch")
    check(s.cups[b].player_scores is False, "a cup that did keeps its own")
    check(not s.event.get("player_scores") and not s.event.get("score_auto_min"),
          "and the event's own goes back to off")
    shutil.rmtree(d)


def test_phones_check_in_and_come_and_go():
    print("\n[players check themselves in, take breaks and go home from their phone]")
    app, d = fresh()
    s = app.store
    (cup,) = pool_event(app, kind="open_play", config={"mode": "singles"})
    app.act("admin", "set_phase", {"phase": "doors"})
    try:
        phone_in_hall(app, "", "checkin", {"cup_id": cup, "name": "Ana Roth"}, True)
        ok = False
    except ValueError:
        ok = True
    check(ok, "nobody checks themselves in unless their cup says so")
    app.act("admin", "update_cup", {"id": cup, "self_checkin": True})
    check([c["id"] for c in phone_in_hall(app, "", "", {}, False)["checkin"]] == [cup],
          "then a phone is offered the cup that says so")
    out = phone_in_hall(app, "", "checkin", {"cup_id": cup, "name": "Ana Roth"}, True)
    e = s.entrants[out["entrant_id"]]
    check(e.cup_id == cup and out["key"], "a walk-in is in the cup, and the phone holds a key")
    app.act("admin", "set_phase", {"phase": "announced"})
    reg = app.act("public", "register", {"cup_id": cup, "name": "Ben Ott", "kind": "single"})["registration_id"]
    app.act("admin", "set_phase", {"phase": "doors"})
    found = phone_in_hall(app, "", "find", {"q": "be"}, True)["found"]
    check([r["name"] for r in found] == ["Ben"], "an entry made ahead can be found — by first name only")
    check([r["name"] for r in phone_in_hall(app, "", "find", {"q": "ott"}, True)["found"]] == ["Ben"],
          "found by surname, shown by first name")
    app.act("admin", "set_phase", {"phase": "announced"})
    app.act("public", "register", {"cup_id": cup, "name": "Ben Okafor", "kind": "single"})
    app.act("admin", "set_phase", {"phase": "doors"})
    found = phone_in_hall(app, "", "find", {"q": "be"}, True)["found"]
    check(sorted(r["name"] for r in found) == ["Ben Ok.", "Ben Ot."],
          "two of a first name get just enough of the surname to tell them apart")
    ben = phone_in_hall(app, "", "checkin", {"registration_id": reg}, True)
    check(s.registrations[reg].status == "confirmed", "and checking it in confirms it, as the door would")
    app.act("admin", "start_format", {"id": s.cups[cup].format_id})
    check(app.entrant_status(e) in ("playing", "waiting"), "once it starts they are in the line")

    # a phone that picked a name is that person; a forged key is nobody
    ana_key = out["key"]
    check(app.person_for_key(ana_key) == s.players[e.player_ids[0]].person_id,
          "the key names the person it was given for")
    try:
        phone_in_hall(app, ana_key[:-1] + ("x" if ana_key[-1] != "x" else "y"), "", {}, False)
        ok = False
    except PermissionError:
        ok = True
    check(ok, "a key that was not signed here is turned away")
    picked = phone_in_hall(app, "", "claim_name", {"player_id": e.player_ids[0]}, True)["key"]
    check(picked == ana_key, "picking a name gives the same key, on any phone")

    ben_e = ben["entrant_id"]
    try:
        phone_in_hall(app, ana_key, "rest", {"eid": ben_e, "on": 1}, True)
        ok = False
    except PermissionError:
        ok = True
    check(ok, "a phone cannot sit somebody else out")
    phone_in_hall(app, ana_key, "rest", {"eid": e.id, "on": 1}, True)
    for t in s.tables.values():           # a break starts after the match in hand
        if t.match_id:
            app.act("referee", "report", {"match_id": t.match_id, "games": [[11, 3], [11, 3]]})
    check(app.entrant_status(e) == "resting", "a break from the phone takes them out of the line")
    phone_in_hall(app, ana_key, "rest", {"eid": e.id, "on": 0}, True)
    check(app.entrant_status(e) in ("waiting", "playing"), "and I'm back puts them back in it")
    phone_in_hall(app, ana_key, "leave", {"eid": e.id, "on": 1}, True)
    check(app.entrant_status(e) == "withdrawn", "going home signs them out")
    check(any(h["by"] == "phone" for h in s.history(10)), "and the log says it came from a phone")
    shutil.rmtree(d)


def test_phones_enter_their_own_scores():
    print("\n[a score from one phone, confirmed from the other]")
    app, d = fresh()
    s = app.store
    cup, keys = self_run_night(app)
    m, ka, kb = on_table(app, keys)
    r = phone_in_hall(app, ka, "score", {"games": [[11, 7], [11, 5]]}, True)
    check(r["claim"]["status"] == "sent" and m.status == "live",
          "one side's word writes nothing")
    ask = phone_in_hall(app, kb, "", {}, False)["confirm"]
    check(len(ask) == 1 and ask[0]["games"] == [[7, 11], [5, 11]],
          "the other phone is asked, the way round they played it")
    check(app.state("admin")["tables"][0]["report"]["state"] == "open",
          "and the console shows the report waiting")
    phone_in_hall(app, kb, "confirm", {"id": ask[0]["id"], "yes": True}, True)
    check(m.status == "done" and m.winner == "a", "confirming writes it")
    check(any(h["payload"].get("by") == "players" for h in s.history(10)),
          "and the log says the players entered it")
    check(s.tables[1].match_id and s.tables[1].match_id != m.id,
          "the table goes straight to the next match")

    m, ka, kb = on_table(app, keys)
    phone_in_hall(app, ka, "score", {"games": [[11, 7], [11, 5]]}, True)
    r = phone_in_hall(app, kb, "score", {"games": [[11, 7], [11, 5]]}, True)
    check(r["claim"]["status"] == "disputed" and m.status == "live",
          "two different scores write nothing")
    check(app.state("admin")["tables"][0]["report"]["state"] == "disputed",
          "and the console says the players disagree")
    phone_in_hall(app, ka, "score", {"games": [[9, 11], [9, 11]]}, True)
    r = phone_in_hall(app, kb, "score", {"games": [[11, 9], [11, 9]]}, True)
    check(r["claim"]["status"] == "agreed" and m.status == "done",
          "entering it again, the same both ways, is agreement")

    m, ka, kb = on_table(app, keys)
    r = phone_in_hall(app, ka, "score", {"games": [[11, 7], [11, 5]]}, True)
    phone_in_hall(app, ka, "withdraw_claim", {"id": r["claim"]["id"]}, True)
    check(not phone_in_hall(app, kb, "", {}, False)["confirm"], "a report taken back asks nobody")
    try:
        phone_in_hall(app, ka, "score", {"games": [[11, 7]]}, True)
        ok = False
    except ValueError:
        ok = True
    check(ok, "a score that does not finish the match is refused")
    shutil.rmtree(d)


def test_an_unanswered_score_counts_after_the_wait():
    print("\n[a report nobody answers counts once the wait is up — if the evening says so]")
    app, d = fresh()
    s = app.store
    cup, keys = self_run_night(app)
    m, ka, kb = on_table(app, keys)
    r = phone_in_hall(app, ka, "score", {"games": [[11, 7], [11, 5]]}, True)
    app.sweep(now=s.clock() + 3600)
    check(m.status == "live", "with no wait set, a report waits however long it takes")
    app.act("admin", "update_cup", {"id": cup, "score_auto_min": 3})
    app.sweep(now=s.clock() + 60)
    check(m.status == "live", "inside the wait it still waits")
    app.sweep(now=s.clock() + 181)
    check(m.status == "done" and m.winner == "a", "after it, it counts")
    check(s.claims[r["claim"]["id"]]["state"] == "timed", "and says it counted on time, not agreement")
    check(any(h["payload"].get("how") == "timed" for h in s.history(10)), "so does the log")
    shutil.rmtree(d)


def test_each_cup_says_what_its_players_do():
    print("\n[each cup says for itself what its players do]")
    app, d = fresh()
    s = app.store
    a, b = pool_event(app, cups=2, kind="open_play", config={"mode": "singles"})
    app.act("admin", "split_tables", {"assignments": {"1": a, "2": b}})
    app.act("admin", "set_phase", {"phase": "doors"})
    app.act("admin", "update_cup", {"id": a, "self_checkin": True, "player_scores": True,
                                    "score_auto_min": 2})
    check([c["id"] for c in phone_in_hall(app, "", "", {}, False)["checkin"]] == [a],
          "only the cup that lets players in shows up on a phone")
    for f in (s.cups[a].format_id, s.cups[b].format_id):
        app.act("admin", "start_format", {"id": f})
    keys = {}
    for cup in (a, b):
        for i in range(2):
            e = app.act("admin", "admit", {"name": f"{cup}{i}", "cup_id": cup, "kind": "single"})
            pid = s.players[s.entrants[e["entrant_id"]].player_ids[0]].person_id
            keys[f"{cup}{i}"] = app.player_key(pid)
    r = phone_in_hall(app, keys[f"{a}0"], "score", {"games": [[11, 1], [11, 1]]}, True)
    check(r["claim"]["status"] == "sent" and r["claim"]["auto_min"] == 2,
          "players in the one cup report, with that cup's wait")
    try:
        phone_in_hall(app, keys[f"{b}0"], "score", {"games": [[11, 1], [11, 1]]}, True)
        ok = False
    except ValueError:
        ok = True
    check(ok, "in the other, results stay with the organisers")
    app.act("admin", "update_cup", {"id": b, "player_scores": None})
    app.act("admin", "event_meta", {"player_scores": True})
    r = phone_in_hall(app, keys[f"{b}0"], "score", {"games": [[11, 1], [11, 1]]}, True)
    check(r["claim"]["status"] == "sent", "a cup that never said follows the event-wide switch")
    shutil.rmtree(d)


def test_a_wrong_result_can_be_corrected():
    print("\n[a result entered wrong is corrected by the players, the other side agreeing]")
    app, d = fresh()
    s = app.store
    cup, keys = self_run_night(app, n=4)
    app.act("admin", "update_cup", {"id": cup, "score_auto_min": 2})
    m, ka, kb = on_table(app, keys)
    phone_in_hall(app, ka, "score", {"games": [[11, 7], [11, 5]]}, True)
    phone_in_hall(app, kb, "score", {"games": [[7, 11], [5, 11]]}, True)
    check(m.status == "done" and m.winner == "a", "sanity: the score as both entered it")
    f = phone_in_hall(app, ka, "", {}, False)["fixable"]
    check(f and f["match_id"] == m.id and f["games"] == [[11, 7], [11, 5]],
          "straight after, the phone offers that result to correct, the way round they played it")
    r = phone_in_hall(app, ka, "fix", {"match_id": m.id, "games": [[7, 11], [5, 11]]}, True)
    check(r["fix"]["status"] == "sent" and m.winner == "a", "a correction writes nothing on one side's word")
    ask = phone_in_hall(app, kb, "", {}, False)["confirm"]
    check(len(ask) == 1 and ask[0]["fix"] and ask[0]["was"] == [[7, 11], [5, 11]]
          and ask[0]["games"] == [[11, 7], [11, 5]],
          "the other side is asked, shown what was entered and what it would become")
    app.sweep(now=s.clock() + 20 * 60)
    check(m.winner == "a", "and it never counts on the wait alone, whatever the cup's wait")
    phone_in_hall(app, kb, "confirm", {"id": ask[0]["id"], "yes": True}, True)
    check(m.status == "done" and m.winner == "b" and m.games == [[7, 11], [5, 11]],
          "confirmed, the result is put right")
    check(any(h["payload"].get("how") == "corrected" for h in s.history(10)),
          "and the log says it was corrected by the players")

    m2, ka2, kb2 = on_table(app, keys)
    phone_in_hall(app, ka2, "score", {"games": [[11, 1], [11, 1]]}, True)
    phone_in_hall(app, kb2, "score", {"games": [[1, 11], [1, 11]]}, True)
    phone_in_hall(app, ka2, "fix", {"match_id": m2.id, "games": [[11, 9], [11, 9]]}, True)
    r = phone_in_hall(app, kb2, "fix", {"match_id": m2.id, "games": [[11, 9], [11, 9]]}, True)
    check(r["fix"]["status"] == "disputed" and m2.games == [[11, 1], [11, 1]],
          "two different corrections change nothing")
    cs = app.state("admin")["corrections"]
    check(len(cs) == 1 and cs[0]["state"] == "disputed", "and the console sees the disagreement")
    app.act("admin", "claim_dismiss", {"claim_id": cs[0]["claim_id"]})
    check(not app.state("admin")["corrections"], "the organisers can let it stand")
    phone_in_hall(app, ka2, "fix", {"match_id": m2.id, "games": [[11, 9], [11, 9]]}, True)
    app.act("referee", "report", {"match_id": m2.id, "games": [[11, 9], [11, 8]]})
    check(not app.state("admin")["corrections"], "or write the result themselves, which settles it")

    stranger = next(k for k in keys.values() if k not in (ka2, kb2))
    try:
        phone_in_hall(app, stranger, "fix", {"match_id": m2.id, "games": [[1, 11], [1, 11]]}, True)
        ok = False
    except ValueError:
        ok = True
    check(ok, "nobody corrects a match they did not play")
    s.clock = lambda: time.time() + 3600
    rs = phone_in_hall(app, ka2, "", {}, False)["mine_results"]
    check(any(r["match_id"] == m2.id and r["appeal"] for r in rs),
          "an hour later it can still be appealed from their own list: all evening (round 2)")
    shutil.rmtree(d)


def test_the_other_side_never_came():
    print("\n[the other side never came to the table]")
    app, d = fresh()
    s = app.store
    cup, keys = self_run_night(app, n=5)
    m, ka, kb = on_table(app, keys)
    try:
        phone_in_hall(app, ka, "no_show", {}, True)
        ok = False
    except ValueError:
        ok = True
    check(ok, "not the moment they are called — walking over takes a minute")
    s.clock = lambda: time.time() + 300
    phone_in_hall(app, ka, "no_show", {}, True)
    gone = s.entrants[m.entrant_b]
    check(m.status != "live" and app.entrant_status(gone) == "resting",
          "after a few minutes: the match is off and they are on a break")
    check(s.tables[1].match_id, "and the table is playing the next match")
    check(m.entrant_a not in (s.matches[s.tables[1].match_id].entrant_a,
                              s.matches[s.tables[1].match_id].entrant_b)
          or app.entrant_status(s.entrants[m.entrant_a]) == "playing",
          "the one who waited is back in the line")
    shutil.rmtree(d)


def test_the_board_draws_scramble_doubles_by_four():
    print("\n[scramble doubles on the board: four to a match]")
    app, d = fresh()
    s = app.store
    cup, keys = self_run_night(app, mode="scramble", n=13)
    b = app.state("admin")["board"][0]
    rows = b["up"]
    check(rows[0]["kind"] == "pairing" and len(rows[0]["entrants"]) == 4 and " / " in rows[0]["a"],
          "the next match shows its two teams of two")
    waiting = [r for r in rows if r["kind"] == "waiting"]
    check([r["ahead"] for r in waiting] == [1, 1, 1, 1, 2],
          "and the rest wait four to a match, not two")
    check(b["overdue_after"] >= 600, "the board says when a table has been going too long")
    shutil.rmtree(d)


# ---------------------------------------------------------------- web push
from tt import webpush as _wp
from tt.push import Push as _Push


def test_web_push_crypto():
    print("\n[web push: the crypto, against the RFC's own numbers]")
    U = _wp.unb64u
    as_d = int.from_bytes(U("yfWPiYE-n46HLnH0KqZOF1fJJU3MYrct3AELtAQ-oRw"), "big")
    ua_d = int.from_bytes(U("q1dXpw3UpT5VOmu_cf_v6ih07Aems3njxI-JWgLcM94"), "big")
    ua_pub = U("BCVxsr7N_eNgVRqvHtD0zTZsEc6-VV-JvLexhqUzORcxaOzi6-AYWXvTBHm4bjyPjs7Vd8pZGH6SRpkNtoIAiw4")
    auth = U("BTBZMqHH6r4Tts7J_aSIgg")
    check(_wp.public_of(ua_d) == ua_pub, "P-256: a private key makes the RFC's public key")
    body = _wp.encrypt(b"When I grow up, I want to be a watermelon", ua_pub, auth,
                       salt=U("DGv6ra1nlYgDCS1FRnbzlw"), as_key=(as_d, _wp.public_of(as_d)))
    check(_wp.b64u(body) == (
        "DGv6ra1nlYgDCS1FRnbzlwAAEABBBP4z9KsN6nGRTbVYI_c7VJSPQTBtkgcy27mlmlMoZIIgDll6e3vCYLocIn"
        "mYWAmS6TlzAC8wEqKK6PBru3jl7A_yl95bQpu6cVPTpK4Mqgkf1CXztLVBSt2Ks3oZwbuwXPXLWyouBWLVWGNW"
        "QexSgSxsj_Qulcy4a-fN"), "RFC 8291 appendix A: the encrypted message, byte for byte")
    rk = _wp._expand(bytes(range(16)))
    check(_wp._encrypt_block(rk, bytes.fromhex("00112233445566778899aabbccddeeff")).hex()
          == "69c4e0d86a7b0430d8cdb78070b4c55a", "AES-128: the FIPS-197 example")
    d, pub = _wp.new_key()
    hdr = _wp.vapid_header(d, "https://fcm.googleapis.com/fcm/send/x", "mailto:a@b.c")
    jwt = hdr.split("t=")[1].split(",")[0]
    h, c, sig = jwt.split(".")
    check(_wp.verify(pub, f"{h}.{c}".encode(), U(sig)), "VAPID: the JWT verifies with the key it names")
    check(json.loads(U(c))["aud"] == "https://fcm.googleapis.com", "and is addressed to the push service")


def _phone_sub():
    d, pub = _wp.new_key()
    auth = os.urandom(16)
    return d, auth, {"endpoint": "https://fcm.googleapis.com/fcm/send/" + _wp.b64u(os.urandom(9)),
                     "keys": {"p256dh": _wp.b64u(pub), "auth": _wp.b64u(auth)}}


def test_web_push_calls():
    print("\n[web push: the calls a phone gets, each once]")
    app, d = fresh()
    s = app.store
    got = []
    status = {"code": 201}

    def fake(sub, payload, vapid, subject, **kw):
        got.append((sub["endpoint"], payload, kw.get("topic")))
        return status["code"]
    app.push = _Push(app, d, sender=fake)
    cup, keys = self_run_night(app, n=6)
    m, ka, kb = on_table(app, keys)
    who = {k: app.person_for_key(v) for k, v in keys.items()}
    subs = {}
    for name, key in keys.items():
        priv, auth, sub = _phone_sub()
        subs[name] = sub
        phone_in_hall(app, key, "push_subscribe", {"sub": sub, "lang": "de"}, True)
    try:
        phone_in_hall(app, ka, "push_subscribe", {"sub": dict(subs["P0"], endpoint="https://10.0.0.1/x")}, True)
        ok = False
    except ValueError:
        ok = True
    check(ok, "only the push services browsers use are accepted as endpoints")
    app.push.pump()
    a_end = next(v["endpoint"] for k, v in subs.items() if keys[k] == ka)
    calls = [p for e, p, t in got if e == a_end]
    check(any(p["title"] == "T1 — du bist dran" for p in calls),
          "the player on the table is called to it, in their language")
    check(any(p["title"].startswith("Gleich") for e, p, t in got),
          "and whoever is next is told to get ready")
    n = len(got)
    app.push.pump()
    check(len(got) == n, "nothing is sent twice")
    phone_in_hall(app, ka, "score", {"games": [[11, 4], [11, 4]]}, True)
    app.push.pump()
    b_end = next(v["endpoint"] for k, v in subs.items() if keys[k] == kb)
    check(any(e == b_end and "meldet" in p["title"] and "4:11" in p["body"] for e, p, t in got[n:]),
          "a reported score asks the other side, the way round they played it")
    check(all(t in ("call", "claim") for e, p, t in got), "and a newer call replaces an older one in transit")
    status["code"] = 410
    phone_in_hall(app, kb, "confirm", {"id": phone_in_hall(app, kb, "", {}, False)["confirm"][0]["id"],
                                    "yes": True}, True)
    app.push.pump()
    check(len(app.push.subs()) < 6, "a phone that unsubscribed (410) is forgotten")
    shutil.rmtree(d)


def test_web_push_over_the_wire():
    print("\n[web push: one real request, signed and encrypted]")
    from http.server import BaseHTTPRequestHandler
    seen = {}

    class FakePushService(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_POST(self):
            seen["headers"] = dict(self.headers)
            seen["body"] = self.rfile.read(int(self.headers["Content-Length"]))
            self.send_response(201)
            self.send_header("Content-Length", "0")
            self.end_headers()
    srv = ThreadingHTTPServer(("127.0.0.1", 0), FakePushService)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    priv, auth, sub = _phone_sub()
    sub["endpoint"] = f"http://127.0.0.1:{srv.server_address[1]}/push/abc"
    vapid, vpub = _wp.new_key()
    code = _wp.send(sub, {"title": "Tisch 2 — du bist dran"}, vapid, "https://club.example",
                    topic="call")
    srv.shutdown()
    h = seen["headers"]
    check(code == 201 and h["Content-Encoding"] == "aes128gcm" and h["Topic"] == "call",
          "it goes as aes128gcm, with its topic")
    jwt = h["Authorization"].split("t=")[1].split(",")[0]
    a, c, sig = jwt.split(".")
    check(_wp.verify(vpub, f"{a}.{c}".encode(), _wp.unb64u(sig))
          and h["Authorization"].endswith("k=" + _wp.b64u(vpub)), "signed with the server's key")
    check(json.loads(_wp.decrypt(seen["body"], priv, auth))["title"] == "Tisch 2 — du bist dran",
          "and only the phone can read it")


def test_open_play_pairs_by_tonights_results():
    print("\n[balanced matchmaking: open play pairs on tonight's results]")

    def night(by_results, seed=3):
        app, d = fresh()
        s = app.store
        (cup,) = pool_event(app, kind="open_play",
                            config={"mode": "singles", "by_results": by_results})
        skill = {}
        for i, st in enumerate([9.5, 9, 8, 7, 6, 5, 5, 4, 3, 2, 1.5, 1]):
            e = app.act("admin", "admit", {"name": f"S{i}", "cup_id": cup, "kind": "single",
                                           "strength": st})["entrant_id"]
            skill[e] = st
        app.act("admin", "start_format", {"id": s.cups[cup].format_id})
        rng = random.Random(seed)
        for _ in range(45):
            for n in sorted(s.tables):
                play_one(app, n, upset=0.15, rng=rng)
        done = sorted(s.done_matches(), key=lambda m: m.seq)
        late = done[len(done) // 2:]
        gap = sum(abs(skill[m.entrant_a] - skill[m.entrant_b]) for m in late) / len(late)
        played = {e: 0 for e in skill}
        for m in done:
            played[m.entrant_a] += 1
            played[m.entrant_b] += 1
        rows = s.formats[s.cups[cup].format_id].standings(s)[0]
        shutil.rmtree(d)
        return gap, played, rows, skill

    _, played, rows, skill = night(True)
    # over five evenings rather than one: a single evening's draws swing the
    # gap by more than the margin being tested
    on_gap = sum(night(True, sd)[0] for sd in range(1, 6)) / 5
    off_gap = sum(night(False, sd)[0] for sd in range(1, 6)) / 5
    print(f"   skill gap in the second half: {on_gap:.2f} by results, {off_gap:.2f} without")
    check(on_gap < off_gap - 0.6, "pairing by results brings people of a level together")
    check(min(played.values()) >= max(played.values()) - 6 and min(played.values()) > 0,
          "and nobody is left waiting for a close match all night")
    wins = [r["won"] for r in rows["rows"]]
    check(wins == sorted(wins, reverse=True) and [r["rank"] for r in rows["rows"]] == list(range(1, 13)),
          "the standings are a plain table of wins")
    check(not any("form" in r for r in rows["rows"]) and "ranked" not in rows,
          "and how the pairing rates people stays the pairing's own")
    top = sum(skill[r["entrant_id"]] for r in rows["rows"][:4]) / 4
    bottom = sum(skill[r["entrant_id"]] for r in rows["rows"][-4:]) / 4
    check(top > bottom + 3, "the table sorts the field: the top four are well above the bottom four")


def test_the_board_shows_the_next_pairing():
    print("\n[coming up shows a pairing, not a list of strangers]")
    app, d = fresh()
    s = app.store
    (cup,) = pool_event(app)
    for n in "ABCDEF":
        admit(app, n, cup)
    app.act("admin", "start_format", {"id": s.cups[cup].format_id})
    rows = app.state("admin")["board"][0]["up"]
    check(rows and rows[0]["kind"] == "pairing" and rows[0]["b"],
          "the head of the list is the pair that will play next")
    check(all(r["kind"] != "waiting" or r["a"] not in (rows[0]["a"], rows[0]["b"]) for r in rows),
          "and nobody appears twice")
    seated = s.tables[1].match_id
    check(seated is not None, "sanity: a match is on a table")
    shutil.rmtree(d)


def test_merging_cups():
    print("\n[two thin cups folded into one at the last minute]")
    app, d = fresh()
    s = app.store
    a, b = pool_event(app, cups=2)
    app.act("admin", "split_tables", {"assignments": {"1": a, "2": b}})
    for n in ("Ana", "Ben"):
        admit(app, n, a)
    for n in ("Cleo", "Dan", "Eve"):
        admit(app, n, b)
    reg = app.act("public", "register", {"cup_id": b, "name": "Late Fritz", "strength": 5,
                                         "kind": "single"})["registration_id"]
    fb = s.cups[b].format_id
    app.act("admin", "merge_cups", {"from": b, "into": a})
    fa = s.formats[s.cups[a].format_id]
    check(b not in s.cups and fb not in s.formats, "the merged cup and its draw are gone")
    check(len(s.cup_pool(a)) == 5 and fa.entrant_ids == s.cup_pool(a),
          "everyone in it is in the other cup's pool, and its draw")
    check(s.registrations[reg].cup_id == a, "pre-registered entries follow them")
    check(s.tables[2].cup_id == a, "and so do the tables reserved for it")

    c = app.act("admin", "add_cup", {"name": "Doubles"})["cup_id"]
    app.act("admin", "update_cup", {"id": c, "entry": "pair"})
    for body, why in (({"from": c, "into": a}, "singles and pairs do not merge"),
                      ({"from": a, "into": a}, "a cup does not merge into itself")):
        try:
            app.act("admin", "merge_cups", body)
            ok = False
        except ValueError:
            ok = True
        check(ok, why)

    g = app.act("admin", "add_cup", {"name": "Late"})["cup_id"]
    admit(app, "Gus", g)
    app.act("admin", "start_format", {"id": fa.id})
    try:
        app.act("admin", "merge_cups", {"from": a, "into": g})
        ok = False
    except ValueError:
        ok = True
    check(ok and a in s.cups, "a cup that has started cannot be merged away")
    app.act("admin", "merge_cups", {"from": g, "into": a})
    check(s.entrants[s.cup_pool(a)[-1]].name == "Gus" and s.cup_pool(a)[-1] in fa.entrant_ids,
          "but a running Swiss can still take a cup folded into it")

# ------------------------------------------------- somebody goes home early
def test_withdrawal_walks_over_and_frees_the_table():
    print("\n[somebody goes home, mid-match]")
    app, d = fresh()
    cup = app.act("admin", "add_cup", {"name": "Cup"})["cup_id"]
    for i in range(10):
        add_player(app, f"W{i}", 9 - i * 0.4, cup)
    fid = app.act("admin", "add_format", {"kind": "swiss", "name": "S", "config": {
        "cup_id": cup, "rounds": 4, "continuous": False, "then_ko": True,
        "advance": 4, "scoring": {"best_of": 3, "points_to": 11}}})["format_id"]
    app.act("admin", "update_cup", {"id": cup, "format_id": fid})
    app.act("admin", "start_format", {"id": fid})
    s = app.store
    m = s.matches[s.tables[2].match_id]
    gone, opp = m.entrant_a, m.entrant_b
    out = app.act("admin", "withdraw", {"entrant_id": gone})
    check(out["walkovers"] == 1 and out["freed_tables"] == [2],
          "withdrawing says what it settled and which table it freed")
    check(m.status == "done" and m.winner == "b",
          "the match they were in is a walkover to the other side")
    check(m.meta.get("walkover") == gone,
          "and it is recorded as a walkover, not as a whitewash")
    check(s.tables[2].match_id and s.tables[2].match_id != m.id,
          "the table did not stand empty — it was reseated at once")
    check(gone not in s.cup_pool(cup), "they are out of the cup's pool")
    drain(app)
    f = s.formats[fid]
    check(f.is_complete(s) and f.phase == "ko", "the evening still finishes on its own")
    check(not any(gone in (x.entrant_a, x.entrant_b)
                  for x in s.matches.values() if x.meta.get("phase") == "ko"),
          "and they take no place in the bracket with them")
    row = next(r for r in f.standings(s)[0]["rows"] if r["entrant_id"] == gone)
    check(row["withdrawn"], "standings say they withdrew rather than quietly ranking them")
    check(len([x for x in s.matches.values()
               if x.status == "done" and opp in (x.entrant_a, x.entrant_b)]) >= 1,
          "their opponent keeps the matches they played")
    app.act("admin", "withdraw", {"entrant_id": gone, "withdrawn": False})
    check(gone in s.cup_pool(cup), "and it is reversible")
    shutil.rmtree(d)


def test_withdrawal_resolves_a_bracket():
    print("\n[somebody goes home with a bracket match outstanding]")
    app, d = fresh()
    cup = app.act("admin", "add_cup", {"name": "Cup"})["cup_id"]
    for i in range(8):
        add_player(app, f"K{i}", 9 - i * 0.4, cup)
    fid = app.act("admin", "add_format", {"kind": "single_elim", "name": "KO", "config": {
        "cup_id": cup, "scoring": {"best_of": 3, "points_to": 11}}})["format_id"]
    app.act("admin", "update_cup", {"id": cup, "format_id": fid})
    app.act("admin", "start_format", {"id": fid})
    s = app.store
    m = s.matches[s.tables[1].match_id]
    gone, opp = m.entrant_a, m.entrant_b
    app.act("admin", "withdraw", {"entrant_id": gone})
    nxt = s.matches[m.meta["feeds"][0]]
    check(opp in (nxt.entrant_a, nxt.entrant_b),
          "the walkover advances their opponent into the next round")
    drain(app)
    check(s.formats[fid].is_complete(s), "and the bracket plays itself out")
    shutil.rmtree(d)


# --------------------------------------------- resting means what it says
def test_resting_holds_a_scheduled_fixture():
    print("\n[sitting out holds a fixture instead of being ignored]")
    app, d = fresh()
    cup = app.act("admin", "add_cup", {"name": "Cup"})["cup_id"]
    for i in range(8):
        add_player(app, f"T{i}", 9 - i, cup)
    fid = app.act("admin", "add_format", {"kind": "groups", "name": "G", "config": {
        "cup_id": cup, "n_groups": 1, "advance_per_group": 2, "then_ko": False,
        "scoring": {"best_of": 3, "points_to": 11}}})["format_id"]
    app.act("admin", "update_cup", {"id": cup, "format_id": fid})
    app.act("admin", "start_format", {"id": fid})
    s = app.store
    seated = set()
    for t in s.tables.values():
        if t.match_id:
            seated |= {s.matches[t.match_id].entrant_a, s.matches[t.match_id].entrant_b}
    idle = [e for e in s.cup_pool(cup) if e not in seated][0]
    app.act("admin", "set_resting", {"entrant_id": idle, "resting": True})
    for _ in range(14):
        for n in sorted(s.tables):
            t = s.tables.get(n)
            if t and t.match_id:
                app.act("referee", "report", {"match_id": t.match_id,
                                              "games": [[11, 5], [11, 6]]})
    check(not [m for m in s.matches.values()
               if idle in (m.entrant_a, m.entrant_b) and m.status in ("live", "done")],
          "a rested player is not called to a group fixture behind their back")
    board = app.state("admin")["board"][0]
    name = s.entrant_name(idle)
    check(all(r["blocked"] for r in board["up"] if name in (r["a"], r["b"])),
          "and the board says why those fixtures are not moving")
    app.act("admin", "set_resting", {"entrant_id": idle, "resting": False})
    for _ in range(16):
        for n in sorted(s.tables):
            t = s.tables.get(n)
            if t and t.match_id:
                app.act("referee", "report", {"match_id": t.match_id,
                                              "games": [[11, 5], [11, 6]]})
    check(s.formats[fid].is_complete(s), "bringing them back finishes the group")
    shutil.rmtree(d)


# ------------------------------------- one human, two cups, one table each

# ------------------------------------------------ player identity across cups
# docs/player-identity.md: identity is decided by evidence or by the desk,
# never by a name alone, and one person is never on two tables at once.

def two_cup_night(entry_b="single", tables=4, registration="closed", kind="groups"):
    app, d = fresh()
    for t in range(1, tables + 1):
        app.act("admin", "set_table", {"number": t, "name": f"T{t}"})
    c1 = app.act("admin", "add_cup", {"name": "Open singles"})["cup_id"]
    c2 = app.act("admin", "add_cup", {"name": "Second"})["cup_id"]
    app.act("admin", "update_cup", {"id": c2, "entry": entry_b})
    for c in (c1, c2):
        app.act("admin", "update_cup", {"id": c, "registration": registration})
    return app, d, c1, c2


def start_cups(app, *cups, kind="groups"):
    for cup in cups:
        cfg = {"cup_id": cup, "scoring": {"best_of": 1, "points_to": 11}}
        cfg.update({"groups": 1} if kind == "groups" else {"rounds": 3, "continuous": False})
        fid = app.act("admin", "add_format", {"kind": kind, "name": "D", "config": cfg})["format_id"]
        app.act("admin", "update_cup", {"id": cup, "format_id": fid})
        app.act("admin", "start_format", {"id": fid})


def seated_twice(s):
    """Any person on two tables at once."""
    seen = {}
    for t in s.tables.values():
        m = s.matches.get(t.match_id) if t.match_id else None
        for pid in (m.players() if m else []):
            k = s.who(pid)
            if k in seen and seen[k] != t.number:
                return True
            seen[k] = t.number
    return False


def drain_watching(app, limit=600):
    """drain(), checking after every result that nobody is on two tables."""
    s = app.store
    twice = seated_twice(s)
    for _ in range(limit):
        played = False
        for n in sorted(s.tables):
            if play_one(app, n):
                played = True
                twice = twice or seated_twice(s)
        if not played:
            return twice
    raise AssertionError("did not settle")


def test_one_person_two_cups():
    print("\n[one person in a singles and a doubles cup: told by the surname, never on two tables]")
    app, d, c1, c2 = two_cup_night(entry_b="pair", tables=3)
    s = app.store
    app.act("admin", "admit", {"cup_id": c1, "name": "Jana Berger"})
    pair = {"cup_id": c2, "name": "Jana", "partner_name": "Tom Frei", "kind": "pair"}
    n = s.seq
    ask = app.act("admin", "admit", pair)
    check(ask.get("ask") == "surname" and ask["slot"] == "a"
          and ask["cups"] == ["Open singles"],
          "only a first name somebody here has: the door is asked for the surname")
    check(s.seq == n and len(s.entrants) == 1, "and nothing is written until it is answered")
    out = app.act("admin", "admit", {**pair, "name": "jana  berger"})
    jana = [p for p in s.players.values() if s.name_key(s.full_name(p)) == "jana berger"]
    check(len(jana) == 2 and len({p.person_id for p in jana}) == 1 and "entrant_id" in out,
          "the same surname is the same person, with two entries")
    for i in range(5):
        app.act("admin", "admit", {"cup_id": c1, "name": f"S{i}"})
    for i in range(3):
        app.act("admin", "admit", {"cup_id": c2, "name": f"D{i}", "partner_name": f"E{i}",
                                   "kind": "pair"})
    start_cups(app, c1, c2)
    dispatch.tick(s)
    check(not seated_twice(s), "she is not called to two tables at once")
    check(not drain_watching(app), "nor at any point of the evening")
    check(all(f.is_complete(s) for f in s.formats.values()), "and both cups still finish")
    shutil.rmtree(d)


def test_namesakes_in_two_cups():
    print("\n[two different people with one name: told apart, never blocking each other]")
    app, d, c1, c2 = two_cup_night()
    s = app.store
    app.act("admin", "admit", {"cup_id": c1, "name": "Max Müller"})
    ask = app.act("admin", "admit", {"cup_id": c2, "name": "Max"})
    check(ask.get("ask") == "surname", "a second Max in another cup is asked for a surname")
    out = app.act("admin", "admit", {"cup_id": c2, "name": "Max Mayer"})
    maxes = [p for p in s.players.values() if p.name.startswith("Max")]
    check("entrant_id" in out and len({p.person_id for p in maxes}) == 2,
          "a different surname is somebody else, without a question")
    check(sorted(p.name for p in maxes) == ["Max Ma.", "Max Mü."],
          "and the wall gets just enough of each surname to tell them apart")
    pub = app.state("public")
    check(all("full" not in p for p in pub["players"])
          and "Müller" not in json.dumps(pub, ensure_ascii=False),
          "the surnames themselves never reach the public side")
    try:
        app.act("admin", "admit", {"cup_id": c1, "name": "max  mueller"})
        refused = False
    except ValueError as e:
        refused = "Open singles" in str(e)
    check(refused, "the same full name twice in one cup is refused, however it is spelled")
    for i in range(3):
        app.act("admin", "admit", {"cup_id": c1, "name": f"a{i}"})
        app.act("admin", "admit", {"cup_id": c2, "name": f"b{i}"})
    start_cups(app, c1, c2)
    dispatch.tick(s)
    on = [t for t in s.tables.values() if t.match_id and
          {p.id for p in maxes} & set(s.matches[t.match_id].players())]
    check(len(on) == 2, "both Maxes are seated at the same time")
    ask = app.act("admin", "admit", {"cup_id": c2, "name": "Max Müler"})
    check(ask.get("ask") == "same_person" and ask["name"] == "Max Müller",
          "a surname a letter off is put to the door: one person typed twice?")
    app.act("admin", "admit", {"cup_id": c2, "name": "Max Müler", "other": {"a": True}})
    check(len({p.person_id for p in s.players.values() if p.name.startswith("Max")}) == 3,
          "“someone else” keeps them apart")
    shutil.rmtree(d)


def test_one_cup_once_two_cups_fine():
    print("\n[the same person twice in one cup is refused; the same pair in two doubles cups is not]")
    app, d, c1, c2 = two_cup_night(entry_b="pair")
    s = app.store
    app.act("admin", "update_cup", {"id": c1, "entry": "pair"})
    pair = lambda cup, a="Ana Roth", b="Ola Berg", **k: app.act("admin", "admit", {
        "cup_id": cup, "name": a, "kind": "pair", "partner_name": b, **k})
    pair(c1)
    a = pair(c2, a="Ana", b="Ola")
    b = pair(c2, a="Ana Roth", b="Ola")
    check(a.get("ask") == "surname" and a["slot"] == "a" and b.get("ask") == "surname"
          and b["slot"] == "b", "each of the two first names is asked about, one at a time")
    out = pair(c2)
    check("entrant_id" in out and len(s.entrants) == 2, "and the same pair is in both doubles cups")
    try:
        pair(c2)
        twice = False
    except ValueError:
        twice = True
    check(twice, "but not twice in one")
    try:
        app.act("admin", "admit", {"cup_id": c1, "name": "Kim", "kind": "pair",
                                   "partner_name": "kim"})
        same = False
    except ValueError:
        same = True
    check(same, "a pair is two different people")
    shutil.rmtree(d)


def test_witnessed_keys_decide_without_asking():
    print("\n[a Telegram account or the same browser says who it is; different accounts are different people]")
    app, d = fresh()
    app.act("admin", "create_event", {
        "name": "Cups", "starts_at": FUTURE_START,
        "cups": [{"name": "Open singles", "entry": "single", "registration": "open", "kind": "swiss"},
                 {"name": "Doubles", "entry": "pair", "registration": "open", "kind": "swiss"},
                 {"name": "U18", "entry": "single", "registration": "open", "kind": "swiss"}],
        "tables": [{"name": "T1", "cup": -1}]})
    s = app.store
    c1, c2, c3 = s.cup_order
    tg = lambda cup, uid, name, **k: app.act("system", "tg_register", {
        "cup_id": cup, "tg_id": uid, "name": name, **k})["registration_id"]
    r1 = tg(c1, 101, "Jana Berger")
    r2 = tg(c2, 101, "Jana Berger", kind="pair", partner_name="Tom Frei")
    r3 = tg(c3, 202, "Jana Berger")
    app.act("admin", "set_phase", {"phase": "live"})
    app.act("door", "admit", {"registration_id": r1})
    out = app.act("door", "admit", {"registration_id": r2})
    jana = [p for p in s.players.values() if s.full_name(p) == "Jana Berger"]
    check("entrant_id" in out and len({p.person_id for p in jana}) == 1,
          "the same Telegram account in two cups is one person, without a question")
    try:
        app.act("door", "admit", {"registration_id": r3})
        told = ""
    except ValueError as e:
        told = str(e)
    check("Telegram" in told, "another account under the same name is somebody else, and has to be told apart")

    # the web form: the same browser, the same name
    app2, d2 = fresh()
    app2.act("admin", "create_event", {
        "name": "Cups", "starts_at": FUTURE_START,
        "cups": [{"name": "Open singles", "entry": "single", "registration": "open", "kind": "swiss"},
                 {"name": "U18", "entry": "single", "registration": "open", "kind": "swiss"}],
        "tables": [{"name": "T1", "cup": -1}]})
    s2 = app2.store
    k1, k2 = s2.cup_order
    reg = lambda cup, name, prev=(): app2.act("public", "register", {
        "cup_id": cup, "name": name, "prev": list(prev)})
    a = reg(k1, "Max Keller")
    b = reg(k2, "Max Keller", [a["token"]])
    kid = reg(k2, "Lena Keller", [a["token"], b["token"]])
    stranger = reg(k2, "Max Keller (U18)", ["x" * 22])
    R = s2.registrations
    check(R[a["registration_id"]].holder == R[b["registration_id"]].holder,
          "a second sign-up from the same browser under the same name shares its key")
    check(R[kid["registration_id"]].holder != R[a["registration_id"]].holder,
          "a sign-up for somebody else from that phone does not")
    check(R[stranger["registration_id"]].holder != R[a["registration_id"]].holder,
          "and a link the server does not know is ignored")
    check(all(k not in R[a["registration_id"]].to_dict() for k in ("holder", "token")),
          "the key never leaves the server")
    app2.act("admin", "set_phase", {"phase": "live"})
    app2.act("door", "admit", {"registration_id": a["registration_id"]})
    out = app2.act("door", "admit", {"registration_id": b["registration_id"]})
    check("entrant_id" in out, "and the door lets the second in as the same person, without a question")
    shutil.rmtree(d); shutil.rmtree(d2)


def test_the_partner_link():
    print("\n[a partner named on a pair entry: their own link, or the door asks]")
    app, d = fresh()
    app.act("admin", "create_event", {
        "name": "Cups", "starts_at": FUTURE_START,
        "cups": [{"name": "Open singles", "entry": "single", "registration": "open", "kind": "swiss"},
                 {"name": "Doubles", "entry": "pair", "registration": "open", "kind": "swiss"}],
        "tables": [{"name": "T1", "cup": -1}]})
    s = app.store
    c1, c2 = s.cup_order
    pair = app.act("public", "register", {"cup_id": c2, "kind": "pair", "name": "Max Keller",
                                          "partner_name": "Tom Frei"})
    check(pair.get("partner_token") and pair["partner_token"] != pair["token"],
          "a pair entry comes with a second link, for the partner")
    view = app.act("public", "reg_view", {"token": pair["partner_token"]})
    check(view["role"] == "partner" and view["name"] == "Tom Frei" and not view["can_change"],
          "which shows the partner the entry, and changes nothing")
    try:
        app.act("public", "reg_cancel", {"token": pair["partner_token"]})
        cancelled = True
    except ValueError:
        cancelled = False
    check(not cancelled, "calling it off stays with whoever registered it")
    app.act("system", "tg_attach", {"token": pair["partner_token"], "tg_id": 555, "partner": True})
    tom = app.act("system", "tg_register", {"cup_id": c1, "tg_id": 555, "name": "Tom Frei"})
    eva = app.act("public", "register", {"cup_id": c1, "name": "Eva Roth"})
    lone = app.act("public", "register", {"cup_id": c2, "kind": "pair", "name": "Ute Lang",
                                          "partner_name": "Eva Roth"})
    app.act("admin", "set_phase", {"phase": "live"})
    app.act("door", "admit", {"registration_id": tom["registration_id"]})
    out = app.act("door", "admit", {"registration_id": pair["registration_id"]})
    toms = [p for p in s.players.values() if s.full_name(p) == "Tom Frei"]
    check("entrant_id" in out and len({p.person_id for p in toms}) == 1,
          "a partner who opened their link is recognised at the door without a question")
    check(s.people[toms[0].person_id].tg_id == 555, "and gets the table calls")
    app.act("door", "admit", {"registration_id": eva["registration_id"]})
    out = app.act("door", "admit", {"registration_id": lone["registration_id"]})
    evas = [p for p in s.players.values() if s.full_name(p) == "Eva Roth"]
    check("entrant_id" in out and len({p.person_id for p in evas}) == 1,
          "a partner named in full who already plays tonight is that person, without a question")
    ask = app.act("door", "admit", {"cup_id": c2, "kind": "pair", "name": "Ida Wolf",
                                    "partner_name": "Tom"})
    check(ask.get("ask") == "surname" and ask["slot"] == "b",
          "a partner named by first name only is asked for a surname")
    shutil.rmtree(d)


def test_renames_and_gone_home_across_cups():
    print("\n[a person in two cups: renaming asks which, gone home reaches both]")
    app, d, c1, c2 = two_cup_night()
    s = app.store
    app.act("admin", "admit", {"cup_id": c1, "name": "Mxa Keller"})
    app.act("admin", "admit", {"cup_id": c2, "name": "Mxa Keller"})
    p1, p2 = [p.id for p in s.players.values()]
    q = app.act("admin", "update_player", {"id": p1, "name": "Max Keller"})
    check(q.get("ask") == "rename_scope" and s.full_name(s.players[p1]) == "Mxa Keller",
          "renaming somebody in two cups asks: a typo, or someone else stepping in?")
    app.act("admin", "update_player", {"id": p1, "name": "Max Keller", "scope": "everywhere"})
    check(s.full_name(s.players[p1]) == s.full_name(s.players[p2]) == "Max Keller"
          and s.players[p1].name == "Max"
          and s.players[p1].person_id == s.players[p2].person_id
          and s.people[s.players[p1].person_id].name == "Max Keller",
          "a typo is fixed in both cups and in the directory")
    app.act("admin", "update_player", {"id": p2, "name": "Ben Ott", "scope": "here"})
    check(s.players[p2].name == "Ben" and s.players[p1].name == "Max"
          and s.players[p1].person_id != s.players[p2].person_id,
          "someone stepping in is somebody else, in that cup only")
    q = app.act("admin", "update_player", {"id": p2, "name": "Max", "scope": "here"})
    check(q.get("ask") == "surname" and s.players[p2].name == "Ben",
          "renaming to a first name somebody already has asks for the surname")

    e1 = next(e for e in s.entrants.values() if p1 in e.player_ids)
    app.act("admin", "update_player", {"id": p2, "name": "Max Keller"})
    check(s.players[p2].person_id == s.players[p1].person_id, "with the same surname, they are one again")
    app.act("admin", "withdraw", {"entrant_id": e1.id, "everywhere": True})
    check(all(not e.active for e in s.entrants.values()), "gone home from all cups withdraws both entries")
    app.act("admin", "withdraw", {"entrant_id": e1.id, "everywhere": True, "withdrawn": False})
    check(all(e.active for e in s.entrants.values()), "and back again")

    e2 = next(e for e in s.entrants.values() if p2 in e.player_ids)
    app.act("admin", "remove_entrant", {"id": e2.id})
    check(p1 in s.players and e1.id in s.entrants and p2 not in s.players,
          "taking one entry out leaves the other as it was")
    shutil.rmtree(d)


def test_merge_and_split():
    print("\n[a wrong answer at the door is fixed with Merge or Split, and undone]")
    app, d, c1, c2 = two_cup_night()
    s = app.store
    app.act("admin", "admit", {"cup_id": c1, "name": "Max Keller"})
    app.act("admin", "admit", {"cup_id": c2, "name": "Max Braun"})
    a, b = [p.id for p in s.players.values()]
    before = s.seq
    app.act("door", "merge_players", {"id": b, "into": a})
    check(s.players[a].person_id == s.players[b].person_id and s.players[b].name == "Max"
          and s.full_name(s.players[b]) == "Max Keller",
          "Merge makes them one person, under one name")
    app.act("admin", "rewind", {"seq": before})
    check(s.players[a].person_id != s.players[b].person_id, "and Undo takes it back")
    app.act("door", "merge_players", {"id": b, "into": a})
    try:
        app.act("door", "split_player", {"id": b, "name": "Max Keller"})
        same = False
    except ValueError:
        same = True
    check(same, "Split needs a name that tells them apart")
    app.act("door", "split_player", {"id": b, "name": "Max Braun"})
    check(s.players[a].person_id != s.players[b].person_id and s.players[b].name == "Max B.",
          "Split makes a second person")
    app.act("admin", "admit", {"cup_id": c1, "name": "Ute"})
    u = next(p.id for p in s.players.values() if p.name == "Ute")
    try:
        app.act("door", "merge_players", {"id": u, "into": a})
        same = False
    except ValueError:
        same = True
    check(same, "two people in the same cup cannot be merged")
    shutil.rmtree(d)


def test_a_breather_between_cups():
    print("\n[somebody in two cups gets a breather, but never at the cost of an empty table]")
    app, d, c1, c2 = two_cup_night(tables=1)
    s = app.store
    app.act("admin", "admit", {"cup_id": c1, "name": "Max Keller"})
    app.act("admin", "admit", {"cup_id": c2, "name": "Max Keller"})
    app.act("admin", "admit", {"cup_id": c1, "name": "A"})
    for n in ("B", "C"):
        app.act("admin", "admit", {"cup_id": c2, "name": n})
    start_cups(app, c1)
    dispatch.tick(s)
    play_one(app, 1)
    check(s.breathing_players() == {p.id for p in s.players.values() if p.name == "Max"},
          "just off a table, he is breathing")
    start_cups(app, c2)
    dispatch.tick(s)
    m = s.matches[s.tables[1].match_id]
    maxes = {p.id for p in s.players.values() if p.name == "Max"}
    check(not (maxes & set(m.players())), "the table goes to B and C first")
    play_one(app, 1)
    m = s.matches[s.tables[1].match_id]
    check(maxes & set(m.players()), "and with nobody else ready, he plays rather than the table standing empty")
    app.act("admin", "event_meta", {"breather": 0})
    check(not s.breathing_players(), "a breather of 0 turns it off")
    shutil.rmtree(d)

def test_playing_elsewhere_is_said():
    print("\n[somebody on a table for their other cup: the desk, Up next and the wall say where]")
    app, d, c1, c2 = two_cup_night(tables=2)
    s = app.store
    app.act("admin", "admit", {"cup_id": c1, "name": "Max Keller"})
    app.act("admin", "admit", {"cup_id": c2, "name": "Max Keller"})
    for n in ("A",):
        app.act("admin", "admit", {"cup_id": c1, "name": n})
    for n in ("B", "C"):
        app.act("admin", "admit", {"cup_id": c2, "name": n})
    start_cups(app, c1)
    dispatch.tick(s)
    start_cups(app, c2)
    dispatch.tick(s)
    mine = [e for e in s.entrants.values() if e.cup_id == c2 and e.name == "Max"][0]
    where = app.elsewhere(mine.id)
    check(where and where[0]["cup"] == "Open singles" and where[0]["table"],
          "his Second entry knows he is on a table for Open singles")
    row = next(e for e in app.desk_state("door")["entrants"] if e["id"] == mine.id)
    check(row["elsewhere"] and row["elsewhere"][0]["cup"] == "Open singles",
          "the door sees it on his row")
    up = [r for b in app.state("admin")["board"] for r in b["up"] if mine.id in r.get("entrants", [])]
    check(up and up[0]["elsewhere"], "and Up next says it on his match")
    shutil.rmtree(d)


# ---------------------------------------- Best of changed after the draw
def test_best_of_change_mid_event():
    print("\n[changing Best of mid-event reaches matches already drawn]")
    app, d = fresh()
    for t in (1, 2):
        app.act("admin", "set_table", {"number": t, "name": f"T{t}"})
    c = app.act("admin", "add_cup", {"name": "S"})["cup_id"]
    for i in range(6):
        app.act("admin", "admit", {"cup_id": c, "name": f"X{i}", "strength": 5})
    fid = app.act("admin", "add_format", {"kind": "swiss", "name": "S", "config": {
        "cup_id": c, "rounds": 3, "continuous": False,
        "scoring": {"best_of": 1, "points_to": 11}}})["format_id"]
    app.act("admin", "update_cup", {"id": c, "format_id": fid})
    app.act("admin", "start_format", {"id": fid})
    s = app.store
    dispatch.tick(s)
    first = next(m for m in s.matches.values() if m.status == "live")
    app.act("admin", "report", {"match_id": first.id, "games": [[11, 5]]})
    app.act("admin", "update_format", {"id": fid, "config": {
        "scoring": {"best_of": 3, "points_to": 11}}})
    open_ = [m for m in s.matches.values() if m.status in ("pending", "live")]
    check(open_ and all(m.scoring.best_of == 3 for m in open_),
          "unplayed matches take the new Best of")
    check(s.matches[first.id].scoring.best_of == 1,
          "a finished match keeps the rules it was played under")
    n = s.seq
    app.act("admin", "update_format", {"id": fid, "config": {
        "scoring": {"best_of": 3, "points_to": 11}}})
    check(not any(r[1] == "format_rescore" for r in s.conn.execute(
        "SELECT seq, type FROM events WHERE seq > ?", (n,))),
          "saving it again with nothing left to change logs nothing extra")
    s.replay()
    check(all(m.scoring.best_of == 3 for m in s.matches.values()
              if m.status in ("pending", "live"))
          and s.matches[first.id].status == "done",
          "and a restart replays it the same way")
    drain(app)
    check(all(f.is_complete(s) for f in s.formats.values()), "and the cup finishes")
    shutil.rmtree(d)


# ------------------------------- a correction that changes who qualified
def _groups_to_the_cut(app, cup, n=8):
    fid = app.act("admin", "add_format", {"kind": "groups", "name": "G", "config": {
        "cup_id": cup, "n_groups": 2, "advance_per_group": 2, "then_ko": True,
        "scoring": {"best_of": 3, "points_to": 11}}})["format_id"]
    app.act("admin", "update_cup", {"id": cup, "format_id": fid})
    app.act("admin", "start_format", {"id": fid})
    s = app.store
    left = lambda: [m for m in s.matches.values()
                    if m.meta.get("phase") == "groups" and m.status != "done"]
    while len(left()) > 1:
        for m in list(s.matches.values()):
            if m.meta.get("phase") == "groups" and m.status == "live":
                play_one(app, m.table)
                break
    for t in list(s.tables):                 # shut the hall before the cut,
        app.act("admin", "set_table", {"number": t, "paused": True})
    app.act("referee", "report", {"match_id": left()[0].id,
                                  "games": [[11, 6], [11, 8]]})
    return fid


def test_a_correction_redraws_an_unplayed_bracket():
    print("\n[a group score put right after the cut]")
    app, d = fresh()
    cup = app.act("admin", "add_cup", {"name": "Cup"})["cup_id"]
    for i, st in enumerate([9, 8, 7, 6, 5, 4, 3, 2]):
        add_player(app, f"C{i}", st, cup)
    fid = _groups_to_the_cut(app, cup)
    s, f = app.store, app.store.formats[fid]
    check(f.phase == "ko", "the bracket is drawn")
    drawn = list(f.config["ko_seeds"])
    # re-enter group scores the other way round until one of them actually
    # changes who goes through — which one depends on how the night fell
    changed = None
    for m in sorted((x for x in s.matches.values()
                     if x.meta.get("phase") == "groups" and x.status == "done"),
                    key=lambda x: x.seq):
        before = m.winner
        app.act("referee", "report", {"match_id": m.id,
            "games": [[0, 11], [0, 11]] if before == "a" else [[11, 0], [11, 0]]})
        if f._qualifiers(s) != drawn:
            changed = m
            break
    check(changed is not None, "a corrected group score can change who qualifies")
    check(list(f.config["ko_seeds"]) == f._qualifiers(s),
          "putting the score right redraws the bracket around who qualified now")
    check(not f.bracket_stale(s), "and the draw and the table agree again")
    for t in list(s.tables):
        app.act("admin", "set_table", {"number": t, "paused": False})
    drain(app)
    check(f.is_complete(s), "the redrawn bracket plays out")
    shutil.rmtree(d)


def test_a_late_correction_is_reported_not_forced():
    print("\n[the same correction, once the knockout is under way]")
    # Whether swapping second and third changes the seeding depends on how
    # the groups were drawn and played, so do not inherit earlier tests' draws.
    reseed()
    app, d = fresh()
    cup = app.act("admin", "add_cup", {"name": "Cup"})["cup_id"]
    for i, st in enumerate([9, 8, 7, 6, 5, 4, 3, 2]):
        add_player(app, f"L{i}", st, cup)
    fid = _groups_to_the_cut(app, cup)
    s, f = app.store, app.store.formats[fid]
    for t in list(s.tables):
        app.act("admin", "set_table", {"number": t, "paused": False})
    play_one(app, 1)                                   # a knockout match played
    seeds_before = list(f.config["ko_seeds"])
    rows = f.standings(s)[0]["rows"]
    second, third = rows[1]["entrant_id"], rows[2]["entrant_id"]
    m = next((x for x in s.matches.values()
              if x.meta.get("phase") == "groups" and x.status == "done"
              and {x.entrant_a, x.entrant_b} == {second, third}), None)
    if m:
        app.act("referee", "report", {"match_id": m.id,
            "games": [[0, 11], [0, 11]] if m.entrant_a == second else [[11, 0], [11, 0]]})
        check(list(f.config["ko_seeds"]) == seeds_before,
              "a bracket people are already playing in is not torn up under them")
        check(f.bracket_stale(s), "it is flagged for the organiser instead")
        check(any(x["bracket_stale"] for x in app.state("admin")["formats"]),
              "and the flag reaches the console")
    drain(app)
    check(f.is_complete(s), "the evening still finishes")
    shutil.rmtree(d)


# ----------------------------------------------- brackets of awkward sizes
def test_third_place_with_an_odd_bracket():
    print("\n[third place, in a bracket that has a bye in the semis]")
    app, d = fresh()
    cup = app.act("admin", "add_cup", {"name": "Cup"})["cup_id"]
    for i, st in enumerate([8, 6, 4]):
        add_player(app, f"B{i}", st, cup)
    fid = app.act("admin", "add_format", {"kind": "single_elim", "name": "KO", "config": {
        "cup_id": cup, "third_place": True,
        "scoring": {"best_of": 3, "points_to": 11}}})["format_id"]
    app.act("admin", "update_cup", {"id": cup, "format_id": fid})
    app.act("admin", "start_format", {"id": fid})
    drain(app)
    s, f = app.store, app.store.formats[fid]
    check(not [m for m in s.matches.values()
               if m.status != "void" and not m.is_filled()],
          "no half-filled play-off is left that nothing can ever fill")
    check(f.is_complete(s), "and the draw reads as finished")
    shutil.rmtree(d)


def test_the_podium_names_the_actual_winner():
    print("\n[who the results page says won]")
    app, d = fresh()
    cup = app.act("admin", "add_cup", {"name": "Cup"})["cup_id"]
    for i, st in enumerate([9, 7, 5, 3]):
        add_player(app, f"F{i}", st, cup)
    fid = app.act("admin", "add_format", {"kind": "single_elim", "name": "KO", "config": {
        "cup_id": cup, "third_place": True,
        "scoring": {"best_of": 3, "points_to": 11}}})["format_id"]
    app.act("admin", "update_cup", {"id": cup, "format_id": fid})
    app.act("admin", "start_format", {"id": fid})
    drain(app)
    s, f = app.store, app.store.formats[fid]
    final = next(m for m in s.matches.values()
                 if m.meta.get("round_name") == "Final")
    won = s.entrant_name(final.entrant_a if final.winner == "a" else final.entrant_b)
    pod = app._podium(f)
    check(pod[0]["name"] == won,
          "the winner of the final, not the winner of the third-place match")
    third = next(m for m in s.matches.values()
                 if m.meta.get("round_name") == "Third place")
    check(pod[2]["name"] == s.entrant_name(
              third.entrant_a if third.winner == "a" else third.entrant_b),
          "and third place is third")
    shutil.rmtree(d)


# ------------------------------------- a fixture nothing would pick up again
def test_an_undone_result_is_not_an_orphan():
    print("\n[undoing a result in a draw that pairs on demand]")
    app, d = fresh()
    cup = app.act("admin", "add_cup", {"name": "Cup"})["cup_id"]
    for i in range(8):
        add_player(app, f"O{i}", 9 - i * 0.4, cup)
    fid = app.act("admin", "add_format", {"kind": "swiss", "name": "S", "config": {
        "cup_id": cup, "rounds": 4, "continuous": True, "paced": True,
        "then_ko": True, "advance": 4,
        "scoring": {"best_of": 3, "points_to": 11}}})["format_id"]
    app.act("admin", "update_cup", {"id": cup, "format_id": fid})
    app.act("admin", "start_format", {"id": fid})
    s = app.store
    m = s.matches[s.tables[1].match_id]
    app.act("referee", "report", {"match_id": m.id, "games": [[11, 5], [11, 7]]})
    app.act("referee", "reopen_match", {"match_id": m.id})
    drain(app)
    f = s.formats[fid]
    check(m.status == "done", "the match comes back round and gets played again")
    check(f.phase == "ko" and f.is_complete(s),
          "and the cut to the knockout still happens")
    shutil.rmtree(d)


# --------------------------------------------- saying so before it bites
def test_a_paced_swiss_says_when_it_cannot_come_out_even():
    print("\n[a draw that warns instead of quietly stopping]")
    app, d = fresh()
    cup = app.act("admin", "add_cup", {"name": "Cup"})["cup_id"]
    for i in range(9):
        add_player(app, f"N{i}", 9 - i * 0.4, cup)
    fid = app.act("admin", "add_format", {"kind": "swiss", "name": "S", "config": {
        "cup_id": cup, "rounds": 5, "continuous": True, "paced": True,
        "then_ko": True, "advance": 4,
        "scoring": {"best_of": 3, "points_to": 11}}})["format_id"]
    app.act("admin", "update_cup", {"id": cup, "format_id": fid})
    app.act("admin", "start_format", {"id": fid})
    s, f = app.store, app.store.formats[fid]
    check(any("cannot come out even" in w for w in f.warnings(s)),
          "nine over five rounds is flagged the moment the draw starts")
    drain(app)
    check(f.phase == "ko", "it reaches its knockout anyway rather than stopping dead")
    short = f.short_of_budget(s)
    check(len(short) == 1, "exactly one of them is a game short, as the arithmetic says")
    check(any("finished a game short" in w for w in f.warnings(s)),
          "and the console says who, rather than leaving it to be noticed")
    check(any(x["warnings"] for x in app.state("admin")["formats"]),
          "the console is told")
    check(f.is_complete(s), "the evening finishes on its own")
    shutil.rmtree(d)


def test_an_even_round_count_does_not_warn():
    print("\n[the same field over an even number of rounds]")
    app, d = fresh()
    cup = app.act("admin", "add_cup", {"name": "Cup"})["cup_id"]
    for i in range(9):
        add_player(app, f"M{i}", 9 - i * 0.4, cup)
    fid = app.act("admin", "add_format", {"kind": "swiss", "name": "S", "config": {
        "cup_id": cup, "rounds": 4, "continuous": True, "paced": True,
        "then_ko": True, "advance": 4,
        "scoring": {"best_of": 3, "points_to": 11}}})["format_id"]
    app.act("admin", "update_cup", {"id": cup, "format_id": fid})
    app.act("admin", "start_format", {"id": fid})
    s, f = app.store, app.store.formats[fid]
    check(not f.warnings(s), "nothing to warn about")
    drain(app)
    check(f.phase == "ko" and f.is_complete(s),
          "and it reaches its knockout on its own")
    shutil.rmtree(d)


def test_too_many_groups_is_flagged():
    print("\n[more groups than the field can fill]")
    app, d = fresh()
    cup = app.act("admin", "add_cup", {"name": "Cup"})["cup_id"]
    for i in range(5):
        add_player(app, f"G{i}", 9 - i, cup)
    fid = app.act("admin", "add_format", {"kind": "groups", "name": "G", "config": {
        "cup_id": cup, "n_groups": 4, "advance_per_group": 2, "then_ko": True,
        "scoring": {"best_of": 3, "points_to": 11}}})["format_id"]
    app.act("admin", "update_cup", {"id": cup, "format_id": fid})
    dispatch.tick(app.store)
    f = app.store.formats[fid]
    check(any("nobody to play" in w for w in f.warnings(app.store)),
          "five in four groups is flagged before the draw is ever started")
    shutil.rmtree(d)


def group_cup(app, players, **config):
    cup = app.act("admin", "add_cup", {"name": "Cup"})["cup_id"]
    for i in range(players):
        add_player(app, f"G{i}", 5, cup)
    fid = app.act("admin", "add_format", {"kind": "groups", "name": "G", "config": {
        "cup_id": cup, "scoring": {"best_of": 3, "points_to": 11}, **config}})["format_id"]
    app.act("admin", "update_cup", {"id": cup, "format_id": fid})
    dispatch.tick(app.store)
    return fid


def group_matches_of(s, fid, *statuses):
    return [m for m in s.matches.values() if m.format_id == fid
            and m.meta.get("phase") == "groups"
            and (not statuses or m.status in statuses)]


def test_max_rounds_caps_the_groups():
    print("\n[max rounds caps a group stage]")
    app, d = fresh()
    s = app.store
    fid = group_cup(app, 8, n_groups=2, advance_per_group=2, then_ko=True, max_rounds=2)
    app.act("admin", "start_format", {"id": fid})
    check(len(group_matches_of(s, fid)) == 8, "two groups of four over two rounds is eight matches")
    drain(app)
    f = s.formats[fid]
    check(all(r["played"] == 2 for g in f.standings(s) for r in g["rows"]),
          "everybody played exactly two")
    check(f.phase == "ko", "the knockout still follows the shortened groups")
    shutil.rmtree(d)


def test_max_rounds_can_move_on_a_running_draw():
    print("\n[max rounds moved after the draw]")
    app, d = fresh()
    s = app.store
    cfg = dict(n_groups=1, then_ko=False, max_rounds=2)
    fid = group_cup(app, 4, **cfg)
    app.act("admin", "start_format", {"id": fid})
    check(len(group_matches_of(s, fid)) == 4, "four in one group over two rounds is four matches")
    app.act("admin", "update_format", {"id": fid, "config": dict(cfg, max_rounds=0)})
    check(len(group_matches_of(s, fid)) == 6, "clearing the cap draws the rest of the round robin")
    play_one(app, 1)
    app.act("admin", "update_format", {"id": fid, "config": dict(cfg, max_rounds=1)})
    left = group_matches_of(s, fid, "pending", "live")
    check(all(m.meta["round"] == 0 for m in left), "lowering it takes back what is past the cap")
    check(len(group_matches_of(s, fid, "done")) == 1, "a result already in stays")
    app.act("admin", "update_format", {"id": fid, "config": dict(cfg, max_rounds=3)})
    live = group_matches_of(s, fid, "pending", "live", "done")
    pairs = [frozenset((m.entrant_a, m.entrant_b)) for m in live]
    check(len(live) == 6 and len(set(pairs)) == 6, "raising it again repeats no pairing")
    shutil.rmtree(d)


def test_max_rounds_warns_about_the_odd_group():
    print("\n[max rounds and the odd group]")
    app, d = fresh()
    f = app.store.formats[group_cup(app, 5, n_groups=1, then_ko=False, max_rounds=3)]
    check(any(w.startswith("Not advised") and "match fewer" in w
              for w in f.warnings(app.store)),
          "three rounds of a group of five is advised against")
    f.config["max_rounds"] = 5
    check(not f.warnings(app.store), "playing the group out is not")
    shutil.rmtree(d)
    app, d = fresh()
    f = app.store.formats[group_cup(app, 6, n_groups=1, then_ko=False, max_rounds=3)]
    check(not f.warnings(app.store), "nor is a capped even group")
    app.act("admin", "start_format", {"id": f.id})
    app.act("admin", "withdraw", {"entrant_id": f.entrant_ids[0]})
    check(app.store.withdrawn(f.entrant_ids[0]) and not f.warnings(app.store),
          "a withdrawal after the draw does not make an even group odd")
    shutil.rmtree(d)


# ------------------------------------------------------------------ sandbox

def sim_event(app, kind="groups", entry="single", config=None, tables=3):
    app.act("admin", "create_event", {
        "name": "Thursday",
        "cups": [{"name": "Open", "entry": entry, "kind": kind,
                  "config": config or {"n_groups": 4, "then_ko": True}}],
        "tables": [{"name": f"Table {n}"} for n in range(1, tables + 1)]})


def test_the_sandbox_copies_the_shape_and_none_of_the_people():
    print("\n[sandbox]")
    app, d = fresh()
    sim_event(app)
    add_player(app, "Real Person", 6)
    before = app.store.seq

    sb = simulate.build(app, App, per_cup=12, rounds=3, seed=5)
    s = sb.app.store
    check(app.store.seq == before, "nothing about building one reaches the live log")
    check(len(app.store.entrants) == 1, "the live event still has only its own entrant")
    check(sb.app.store.db_path != app.store.db_path, "and it is a different file")

    check(len(s.cups) == 1 and s.cups[list(s.cups)[0]].name == "Open",
          "the sandbox has the same cup")
    check(len(s.tables) == 3, "and the same tables")
    check([e.name for e in s.entrants.values()].count("Real Person") == 0,
          "and nobody real in it")
    check(len(s.entrants) == 12, "twelve made-up entrants went in")
    f = s.formats[s.format_order[0]]
    check(f.status == "running", "the draw is under way")
    check(simulate.rounds_played(s, f) == 3, "three rounds deep")
    check(any(t.match_id for t in s.tables.values()), "with matches still on the tables")
    sb.close()
    shutil.rmtree(d)


def test_the_sandbox_looks_like_time_passed():
    """The board's times are the median of what matches actually took, so a
    sandbox where every match started and finished at the same instant is
    the one thing it must not be."""
    print("\n[sandbox clock]")
    app, d = fresh()
    sim_event(app)
    sb = simulate.build(app, App, per_cup=12, rounds=3, seed=5)
    s = sb.app.store
    med = s.median_match_seconds()
    check(300 < med < 1500, f"a match took about as long as a match does ({round(med)}s)")
    now = time.time()
    done = [m for m in s.matches.values() if m.status == "done"]
    check(all(m.done_ts <= now + 1 for m in done), "and the evening ends now, not later")
    check(max(m.done_ts for m in done) > now - 1800,
          "with the last result a few minutes old")
    live = [m for m in s.matches.values() if m.status == "live"]
    check(live and all(0 <= now - m.started_ts < 3600 for m in live),
          "and whatever is on a table started within the hour")
    sb.close()
    shutil.rmtree(d)


def test_every_format_stops_where_it_was_told():
    print("\n[sandbox rounds]")
    for kind, cfg, entry in (
            ("open_play", {"mode": "singles"}, "single"),
            ("groups", {"n_groups": 4, "then_ko": True}, "single"),
            ("single_elim", {"third_place": True}, "single"),
            ("swiss", {"rounds": 5}, "single"),
            ("swiss", {"rounds": 5, "continuous": True, "paced": True}, "pair"),
    ):
        app, d = fresh()
        sim_event(app, kind=kind, entry=entry, config=cfg)
        sb = simulate.build(app, App, per_cup=16, rounds=3, seed=9)
        s = sb.app.store
        f = s.formats[s.format_order[0]]
        what = f"{kind}{' in pairs' if entry == 'pair' else ''}"
        n = simulate.rounds_played(s, f)
        check(n == 3, f"{what} stopped 3 rounds in, at {n}")
        check(len(s.entrants) == 16, f"{what} got its 16 entrants")
        sb.close()
        shutil.rmtree(d)


def test_the_sandbox_is_reachable_only_by_asking_for_it():
    print("\n[sandbox routing]")
    app, d = fresh()
    sim_event(app)
    Handler.app = app
    srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    port = srv.server_address[1]
    key = app.keys["admin"]

    def call(method, path, body=None):
        c = http.client.HTTPConnection("127.0.0.1", port)
        h = {"X-Key": key}
        if body is not None:
            h["Content-Type"] = "application/json"
        c.request(method, path, json.dumps(body) if body is not None else None, h)
        r = c.getresponse()
        raw = r.read()
        try:
            return r.status, json.loads(raw)
        except Exception:
            return r.status, raw.decode()

    check(call("GET", "/api/state?sim=1")[0] == 404,
          "asking for a sandbox that is not there is a 404, never the real event")
    check(call("POST", "/api/action",
               {"op": "sim_start", "data": {"per_cup": 8, "rounds": 2}})[0] == 200,
          "an admin can build one")
    sim = call("GET", "/api/state?sim=1")[1]
    live = call("GET", "/api/state")[1]
    check(len(sim["entrants"]) == 8 and not live["entrants"],
          "the flagged request gets the sandbox and the plain one does not")
    check(live["sim"]["running"] and sim["sim"]["is_sim"],
          "each one says which it is")

    seq = live["seq"]
    m = next(t["match"] for t in sim["tables"] if t["match"])
    check(call("POST", "/api/action?sim=1",
               {"op": "report", "data": {"match_id": m["id"],
                                         "games": [[11, 3], [11, 5]]}})[0] == 200,
          "a result can be entered in the sandbox")
    check(call("GET", "/api/state")[1]["seq"] == seq,
          "and the live log did not move")
    check(call("POST", "/api/action?sim=1", {"op": "sim_start", "data": {}})[0] == 400,
          "there is no sandbox inside the sandbox")
    check(call("POST", "/api/action", {"op": "sim_stop", "data": {}})[0] == 200
          and call("GET", "/api/state?sim=1")[0] == 404,
          "stopping it takes it away")
    srv.shutdown()
    shutil.rmtree(d)


def test_the_live_sim_is_its_own_event():
    """The live sim: an empty sandbox on links of its own, played by hand
    by real people — training open play while the night's registrations sit
    untouched. Its keys open nothing live and the live keys open nothing in
    it; it outlasts a restart and is gone when stopped."""
    print("\n[live sim]")
    app, d = fresh()
    sim_event(app, kind="open_play", config={"mode": "singles"})
    add_player(app, "Real Person", 5)
    Handler.app = app
    srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    port = srv.server_address[1]

    def call(method, path, body=None, key=None, h=None):
        c = http.client.HTTPConnection("127.0.0.1", port)
        h = dict(h or {})
        if key:
            h["X-Key"] = key
        if body is not None:
            h["Content-Type"] = "application/json"
        c.request(method, path, json.dumps(body) if body is not None else None, h)
        r = c.getresponse()
        raw = r.read()
        try:
            return r.status, json.loads(raw)
        except Exception:
            return r.status, raw.decode()

    live_key = app.keys["admin"]
    check(call("GET", "/api/state?sim=live")[0] == 404,
          "no live sim, no live sim — never the real event instead")
    st, out = call("POST", "/api/action", {"op": "live_sim_start", "data": {}}, live_key)
    check(st == 200 and out["sim"]["live"]["running"], "an admin can start one")
    k = out["sim"]["live"]["keys"]
    check(not set(k.values()) & set(app.keys.values()), "with keys of its own")
    check(call("POST", "/api/action", {"op": "live_sim_start", "data": {}}, live_key)[0] == 400,
          "starting it again does not throw away a session in progress")
    check(app.sim is None, "and it is not the preview sim")

    sb = call("GET", "/api/state?sim=live", key=k["admin"])[1]
    check(sb["role"] == "admin" and not sb["cups"] and not sb["entrants"],
          "it starts empty, and its own admin key runs it")
    check(call("GET", "/api/state?sim=live", key=live_key)[1]["role"] == "public",
          "the night's admin key is nobody in there")
    check(call("GET", "/api/state", key=k["admin"])[1]["role"] == "public",
          "and its admin key is nobody on the night")
    check(call("POST", "/api/action?sim=live",
               {"op": "add_cup", "data": {"name": "Nope"}}, live_key)[0] == 403,
          "so the night's links cannot change it")

    seq, before = app.store.seq, len(app.store.entrants)
    out = call("POST", "/api/action?sim=live", {"op": "create_event", "data": {
        "name": "Training", "cups": [{"name": "Open play", "entry": "single",
                                       "kind": "open_play", "config": {"mode": "singles"}}],
        "tables": [{"name": "T1"}, {"name": "T2"}]}}, k["admin"])
    check(out[0] == 200, f"a cup with open play is set up in it ({out[1]})")
    ls = app.live_sim.app
    cup = ls.store.cup_order[0]
    call("POST", "/api/action?sim=live", {"op": "update_cup",
         "data": {"id": cup, "self_checkin": True, "player_scores": True}}, k["admin"])
    call("POST", "/api/action?sim=live", {"op": "event_meta", "data": {"phase_pin": "live"}}, k["admin"])
    for n in ("Ana", "Bo", "Cato"):
        call("POST", "/api/action?sim=live", {"op": "admit",
             "data": {"cup_id": cup, "kind": "single", "name": n + " Training"}}, k["door"])
    st, out = call("POST", "/api/player?sim=live", {"op": "checkin",
                   "data": {"cup_id": cup, "name": "Dilan Training"}})
    check(st == 200 and out.get("key"), f"a phone checks itself in, no poster needed ({out})")
    fid = ls.store.cups[cup].format_id
    if ls.store.formats[fid].status == "setup":
        call("POST", "/api/action?sim=live", {"op": "start_format", "data": {"id": fid}}, k["admin"])
    ls.sweep()
    m = next((ls.store.matches[t.match_id] for t in ls.store.tables.values() if t.match_id), None)
    check(m is not None, "open play puts people on its tables")
    check(call("POST", "/api/action?sim=live", {"op": "report", "data": {
        "match_id": m.id, "games": [[11, 3]] * m.scoring.games_to_win()}}, k["referee"])[0] == 200,
          "its referee link scores in it")
    check(call("POST", "/api/action", {"op": "report", "data": {
        "match_id": m.id, "games": [[11, 3]]}}, k["referee"])[0] == 403,
          "and nowhere else")
    check(app.store.seq == seq and len(app.store.entrants) == before
          and not any("Training" in p.name for p in app.store.people.values()),
          "the night's log, roster and directory never moved")

    again = App(d)
    check(again.live_sim and again.live_sim.app.keys == ls.keys
          and len(again.live_sim.app.store.entrants) == 4,
          "a restart picks it up where it was, on the same links")
    again.live_sim.close()

    bad = tempfile.mkdtemp()
    os.makedirs(os.path.join(bad, "live-sim"))
    open(os.path.join(bad, "live-sim", "event.db"), "wb").write(b"not a database" * 64)
    real = App(bad)
    check(real.live_sim is None and real.store is not None,
          "a broken live sim on disk never keeps the real event from starting")
    real.act("admin", "live_sim_start", {})
    check(real.live_sim and not real.live_sim.app.store.cups,
          "and starting a new one replaces it")
    real.act("admin", "live_sim_stop", {})
    shutil.rmtree(bad)

    check(call("POST", "/api/action", {"op": "live_sim_stop", "data": {}}, live_key)[0] == 200
          and call("GET", "/api/state?sim=live")[0] == 404
          and not os.path.exists(os.path.join(d, "live-sim")),
          "stopping it deletes it, and its links stop working")
    st, out = call("POST", "/api/action", {"op": "live_sim_start", "data": {"copy": True}}, live_key)
    c = app.live_sim.app.store
    check(st == 200 and [x.name for x in c.cups.values()] == ["Open"] and not c.entrants
          and out["sim"]["live"]["keys"] != k,
          "started from tonight's cups it has the cups, nobody in them, and new links")
    app.act("admin", "live_sim_stop", {})
    srv.shutdown()
    shutil.rmtree(d)


def test_the_sandbox_has_a_phone():
    """The phone page works on the sandbox: pick a name, get a key without
    a poster to scan, enter a score — all in the sim, none of it live."""
    print("\n[sandbox phone]")
    app, d = fresh()
    sim_event(app)
    cup = app.store.cup_order[0]
    app.act("admin", "update_cup", {"id": cup, "player_scores": True})
    Handler.app = app
    srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    port = srv.server_address[1]

    def call(method, path, body=None, h=None):
        c = http.client.HTTPConnection("127.0.0.1", port)
        h = dict(h or {})
        if body is not None:
            h["Content-Type"] = "application/json"
        c.request(method, path, json.dumps(body) if body is not None else None, h)
        r = c.getresponse()
        raw = r.read()
        try:
            return r.status, json.loads(raw)
        except Exception:
            return r.status, raw.decode()

    check(call("GET", "/api/player?sim=1")[0] == 404,
          "no sandbox, no sandbox phone — never the real event instead")
    check("/static/mobile.js" in call("GET", "/?sim=1")[1],
          "the page itself still loads, to say so")
    app.act("admin", "sim_start", {"per_cup": 8, "rounds": 1})
    sb = app.sim.app
    check(sb.store.cup_rule(sb.store.cup_order[0], "player_scores"),
          "the sim copies what players may do in each cup")
    seq = app.store.seq
    view = call("GET", "/api/player?sim=1")[1]
    check(view["venue"] and view["self_run"],
          "a sandbox phone acts without the poster's code")
    m = next(sb.store.matches[t.match_id] for t in sb.store.tables.values() if t.match_id)
    p = sb.store.players[m.side_a[0]]
    st, out = call("POST", "/api/player?sim=1",
                   {"op": "claim_name", "data": {"player_id": p.id}})
    check(st == 200 and out.get("key"), "picking a name in the sim gives a key")
    key = out["key"]
    check(call("POST", "/api/player", {"op": "claim_name", "data": {"player_id": p.id}})[0] == 403,
          "the same pick without the flag is the real event's, which wants the code")
    st, out = call("POST", "/api/player?sim=1",
                   {"op": "score", "data": {"games": [[11, 3]] * m.scoring.games_to_win()}},
                   {"X-Player": key})
    check(st == 200 and out["claim"]["status"] in ("sent", "agreed"),
          f"and the score goes in from the phone ({out.get('claim', out)})")
    check(app.store.seq == seq, "the live log never moved")
    srv.shutdown()
    app.sim.close()
    shutil.rmtree(d)


def test_nobody_in_a_sandbox_shares_a_name():
    """Two people with the same name is refused at the door, for a good
    reason — it is how the wrong strength ends up on the wrong person — so a
    generated field that draws one twice does not fail the draw, it fails the
    build. The hat is small and the fields are not."""
    print("\n[sandbox names]")
    app, d = fresh()
    app.act("admin", "create_event", {
        "name": "Big",
        "cups": [{"name": f"Cup {i}", "entry": "pair" if i % 2 else "single",
                  "kind": "swiss", "config": {"rounds": 5}} for i in range(3)],
        "tables": [{"name": f"Table {n}"} for n in range(1, 5)]})
    sb = simulate.build(app, App, per_cup=32, rounds=1, seed=2)
    names = [p.name for p in sb.app.store.players.values()]
    check(len(names) == 128, f"a big field went in whole ({len(names)} players)")
    check(len(set(names)) == len(names), "and no two of them are the same person")
    sb.close()
    shutil.rmtree(d)


def test_a_sandbox_needs_something_to_copy():
    print("\n[sandbox with nothing to copy]")
    app, d = fresh()
    try:
        simulate.build(app, App)
        check(False, "an empty event refuses")
    except ValueError as e:
        check("nothing to simulate" in str(e), f"an empty event refuses: {e}")
    shutil.rmtree(d)


def test_three_cups_sharing_tables_all_finish():
    """The evening this is actually for: a singles cup and two doubles cups,
    all Swiss into a knockout, contending for one pool of tables."""
    print("\n[one singles and two doubles cups, sharing six tables]")
    app, d = fresh()
    for t in (4, 5, 6):
        app.act("admin", "set_table", {"number": t, "name": f"Table {t}"})
    cups = [app.act("admin", "add_cup", {"name": n})["cup_id"]
            for n in ("Singles", "Doubles A", "Doubles B")]
    for i in range(14):
        app.act("admin", "admit", {"cup_id": cups[0], "name": f"S{i}",
                                   "strength": 8 - i * 0.4})
    for ci, cup in ((0, cups[1]), (1, cups[2])):
        for i in range(6):
            app.act("admin", "admit", {
                "cup_id": cup, "kind": "pair", "name": f"{'AB'[ci]}{i}a",
                "strength": 7 - i * 0.5, "partner_name": f"{'AB'[ci]}{i}b",
                "partner_strength": 6 - i * 0.4})
    # one person playing in the singles and in a doubles cup
    app.act("admin", "admit", {"cup_id": cups[0], "name": "Jana Berger",
                               "strength": 7})
    app.act("admin", "admit", {"cup_id": cups[1], "kind": "pair",
                               "name": "Jana Berger", "strength": 7,
                               "partner_name": "Tom Frei", "partner_strength": 6})
    s = app.store
    for cup in cups:
        fid = app.act("admin", "add_format", {"kind": "swiss", "name": "Swiss",
            "config": {"cup_id": cup, "rounds": 4, "continuous": False,
                       "then_ko": True, "advance": 4, "third_place": True,
                       "scoring": {"best_of": 5, "points_to": 11}}})["format_id"]
        app.act("admin", "update_cup", {"id": cup, "format_id": fid})
        app.act("admin", "start_format", {"id": fid})
    # somebody goes home part-way through
    for _ in range(6):
        for n in sorted(s.tables):
            play_one(app, n)
    victim = [m for m in s.matches.values() if m.status == "live"][0].entrant_a
    app.act("admin", "withdraw", {"entrant_id": victim})
    drain(app)
    check(all(f.is_complete(s) for f in s.formats.values()),
          "all three cups finish, with a withdrawal in the middle of it")
    check(all(f.phase == "ko" for f in s.formats.values()),
          "each one crossed into its knockout by itself")
    check(not [m for m in s.matches.values() if m.status in ("pending", "live")],
          "and nothing is left hanging")
    for f in s.formats.values():
        pod = app._podium(f)
        check(len(pod) >= 2, f"{s.cups[f.cup_id()].name} has a winner and a runner-up")
    before = sorted((m.id, m.status, m.winner) for m in s.matches.values())
    s.replay()
    check(before == sorted((m.id, m.status, m.winner) for m in s.matches.values()),
          "the whole evening replays identically")
    shutil.rmtree(d)
def test_the_door_flags_a_name_already_playing():
    print("\n[a name that is already on tonight's roster]")
    app, d = fresh()
    c1 = app.act("admin", "add_cup", {"name": "Singles"})["cup_id"]
    c2 = app.act("admin", "add_cup", {"name": "Doubles"})["cup_id"]
    first = app.act("admin", "admit", {"cup_id": c1, "name": "Jana Berger",
                                       "strength": 6})
    check(not first["already"], "the first Jana Berger is unremarkable")
    again = app.act("admin", "admit", {"cup_id": c1, "name": "Jana Berger",
                                       "strength": 6})
    check(again["already"] == ["Jana Berger"],
          "a second one is flagged rather than quietly admitted twice")
    across = app.act("admin", "admit", {
        "cup_id": c2, "kind": "pair", "name": "Jana Berger", "strength": 6,
        "partner_name": "Tom Frei", "partner_strength": 5})
    check(across["already"] == ["Jana Berger"],
          "and flagged across cups too, where it matters most")
    other = app.act("admin", "admit", {"cup_id": c1, "name": "Bo Lind",
                                       "strength": 5})
    check(not other["already"], "somebody new is not")
    shutil.rmtree(d)


if __name__ == "__main__":
    test_open_play()
    test_scramble()
    test_groups_ko()
    test_groups_ko_keeps_group_mates_apart()
    test_group_ties_go_to_head_to_head()
    test_single_elim_byes()
    test_swiss()
    test_parallel()
    test_replay_and_undo()
    test_cups_and_tables()
    test_format_cleanup()
    test_swiss_ko()
    test_swiss_cut_ko()
    test_swiss_respects_sitout()
    test_permissions()
    test_fair_cup_share()
    test_swiss_does_not_outrun_a_bigger_cup()
    test_paced_swiss_keeps_the_field_level()
    test_paced_swiss_odd_field_catches_up()
    test_swiss_pairs_on_sets_then_points()
    test_paced_to_strict_mid_round_adapts()
    test_swiss_ko_drops_the_queue()
    test_put_back_returns_players()
    test_put_back_frees_the_table()
    test_put_back_comes_round_again()
    test_seat_now_moves_to_the_front()
    test_drag_reorders_the_line()
    test_to_front_in_open_play()
    test_undo_unwinds_a_bracket()
    test_correcting_a_result_in_place()
    test_housekeeping()
    test_table_split_and_share()
    test_lending_a_table_for_one_game()
    test_idle_reserved_tables_are_lent_by_themselves()
    test_phase()
    test_public_payload()
    test_new_event()
    test_wizard()
    test_wizard_writes_ordinary_events()
    test_site()
    test_link_preview()
    test_registration()
    test_registration_closes()
    test_registration_throttle()
    test_the_door()
    test_the_door_pairs()
    test_the_door_key()
    test_self_checkin()
    test_joining_a_second_cup_from_the_web_page()
    test_the_desk_payload()
    test_the_desk_actions_and_their_undo()
    test_duplicates_are_grouped_never_lost()
    test_the_form_asks_before_a_team_registers_twice()
    test_the_personal_link()
    test_the_door_after_the_draw_starts()
    test_directory()
    test_routing()
    test_a_bad_event_never_reaches_the_log()
    test_a_failed_cascade_is_all_or_nothing()
    test_the_pool()
    test_the_pool_rules()
    test_merging_cups()
    test_resting_and_put_back()
    test_a_reset_draw_leaves_no_old_bracket()
    test_the_board_shows_the_next_pairing()
    test_the_clock_asks_and_never_decides()
    test_what_a_phone_may_do_follows_its_cup()
    test_the_old_event_switch_moves_onto_the_cups()
    test_phones_check_in_and_come_and_go()
    test_phones_enter_their_own_scores()
    test_an_unanswered_score_counts_after_the_wait()
    test_each_cup_says_what_its_players_do()
    test_a_wrong_result_can_be_corrected()
    test_the_other_side_never_came()
    test_the_board_draws_scramble_doubles_by_four()
    test_open_play_pairs_by_tonights_results()
    test_web_push_crypto()
    test_web_push_calls()
    test_web_push_over_the_wire()
    test_withdrawal_walks_over_and_frees_the_table()
    test_withdrawal_resolves_a_bracket()
    test_resting_holds_a_scheduled_fixture()
    test_one_person_two_cups()
    test_namesakes_in_two_cups()
    test_one_cup_once_two_cups_fine()
    test_witnessed_keys_decide_without_asking()
    test_the_partner_link()
    test_renames_and_gone_home_across_cups()
    test_merge_and_split()
    test_a_breather_between_cups()
    test_playing_elsewhere_is_said()
    test_best_of_change_mid_event()
    test_a_correction_redraws_an_unplayed_bracket()
    test_a_late_correction_is_reported_not_forced()
    test_third_place_with_an_odd_bracket()
    test_the_podium_names_the_actual_winner()
    test_an_undone_result_is_not_an_orphan()
    test_a_paced_swiss_says_when_it_cannot_come_out_even()
    test_lowering_the_round_count_cuts_off()
    test_an_even_round_count_does_not_warn()
    test_too_many_groups_is_flagged()
    test_max_rounds_caps_the_groups()
    test_max_rounds_can_move_on_a_running_draw()
    test_max_rounds_warns_about_the_odd_group()
    test_three_cups_sharing_tables_all_finish()
    test_the_sandbox_copies_the_shape_and_none_of_the_people()
    test_the_sandbox_looks_like_time_passed()
    test_every_format_stops_where_it_was_told()
    test_the_sandbox_is_reachable_only_by_asking_for_it()
    test_the_sandbox_has_a_phone()
    test_nobody_in_a_sandbox_shares_a_name()
    test_a_sandbox_needs_something_to_copy()
    test_the_live_sim_is_its_own_event()
    import sim_telegram           # the Telegram layer, against a fake Bot API
    sim_telegram.run()
    import sim_door               # the door, waiting lists, results, challenges
    sim_door.run()
    print("\nall good\n")
