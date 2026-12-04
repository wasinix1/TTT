"""The door, the waiting lists, the one-tap result and challenges
(docs/plan-door-challenge-friction.md), played out end to end.

Run on its own (`python3 sim_door.py`) or as part of sim.py."""

import shutil, sys, tempfile

from tt import server as _srv
from tt.server import App


def check(cond, msg):
    if not cond:
        print("  FAIL:", msg)
        sys.exit(1)
    print("  ok:", msg)


def fresh():
    d = tempfile.mkdtemp()
    return App(d), d


def hall(app, key, op, d=None, post=True):
    """A phone in the hall: it holds tonight's code from the poster."""
    return _srv.phone(app, key, op, d or {}, post, "", app.checkin_code())


def raises(fn, kind=ValueError):
    try:
        fn()
    except kind as e:
        return str(e) or True
    return False


def doubles_night(app, limit=0, tables=1, mode="pairs", rules=None, phase="doors",
                  starts_at="2099-10-04T19:00", start=True):
    """A doubles cup that runs itself: open play, players check in and
    enter results from their phones."""
    app.act("admin", "create_event", {
        "name": "Doppelabend", "starts_at": starts_at,
        "cups": [{"name": "Doppel", "entry": "pair", "registration": "open",
                  "max_entrants": limit, "kind": "open_play",
                  "config": {"mode": mode},
                  "self_checkin": True, "player_scores": True, "score_auto_min": 2,
                  **(rules or {})}],
        "tables": [{"name": f"T{i + 1}", "cup": -1} for i in range(tables)]})
    s = app.store
    cup = s.cup_order[0]
    if phase:
        app.act("admin", "set_phase", {"phase": phase})
    if start:
        app.act("admin", "start_format", {"id": s.cups[cup].format_id})
    return cup


def pair_in(app, cup, a, b):
    """Two people checked in as a team from one phone: (key, entrant id)."""
    out = hall(app, "", "checkin", {"cup_id": cup, "kind": "pair", "name": a, "partner_name": b})
    return out.get("key"), out.get("entrant_id"), out


def on_table(app, n=1):
    s = app.store
    return s.matches.get(s.tables[n].match_id or "")


# --------------------------------------------------------------- phase 0

def test_one_phone_per_team():
    print("\n[3.5: a doubles pair with one phone between them plays a whole evening]")
    app, d = fresh()
    s = app.store
    cup = doubles_night(app)
    ka, ea, out = pair_in(app, cup, "Anna Alt", "Ben Berg")
    kc, ec, _ = pair_in(app, cup, "Cem Cat", "Dana Dorn")
    check(ka and kc and ea and ec, "one phone checks a whole pair in, and holds a key for the team")
    check(set(hall(app, ka, "", post=False)["me"]["entrants"]) == {ea},
          "that key reaches the pair's entry")
    m = on_table(app)
    check(m and {m.entrant_a, m.entrant_b} == {ea, ec}, "the two pairs are called to the table")
    r = hall(app, kc, "score", {"games": [[11, 7], [11, 5]]})
    check(r["claim"]["status"] == "sent", "one phone reports for its pair")
    ask = hall(app, ka, "", post=False)["confirm"]
    check(len(ask) == 1, "the other pair's one phone is asked")
    hall(app, ka, "confirm", {"id": ask[0]["id"], "yes": 1})
    check(m.status == "done", "and its answer settles it — no partner's phone was needed")
    # a partner can still pick their own name on a phone of their own
    ben = next(p for p in s.players.values() if p.full == "Ben Berg")
    kb = hall(app, "", "claim_name", {"player_id": ben.id})["key"]
    check(set(hall(app, kb, "", post=False)["me"]["entrants"]) == {ea},
          "and either phone of the pair acts for the same entry")
    hall(app, ka, "rest", {"eid": ea, "on": 1})
    check(ea in s.opted_out, "a break from the one phone rests the pair (after the match in hand)")
    hall(app, ka, "rest", {"eid": ea, "on": 0})
    check(ea not in s.opted_out, "and the same phone brings them back")
    check(on_table(app) is None, "two pairs who just played each other are not seated again at once")
    real = s.clock
    s.clock = lambda: real() + 7 * 60
    app.sweep()
    m = on_table(app)
    check(m is not None, "but after the six-minute hold, with nobody else, they are")
    r = hall(app, kb, "score", {"games": [[11, 1], [11, 1]]})
    check(r["claim"]["status"] == "sent", "the partner's phone can report too")
    hall(app, ka, "leave", {"eid": ea, "on": 1})
    check(app.entrant_status(s.entrants[ea]) == "withdrawn", "and going home signs the pair out")
    shutil.rmtree(d)


def test_the_cup_poster():
    print("\n[1a: a doubles cup's own poster opens the phone on its form]")
    app, d = fresh()
    cup = doubles_night(app, start=False)
    import http.client, threading
    from http.server import ThreadingHTTPServer
    srv = ThreadingHTTPServer(("127.0.0.1", 0), _srv.Handler)
    srv.app = app
    _srv.Handler.app = app
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    port = srv.server_address[1]

    def get(path):
        c = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        c.request("GET", path)
        r = c.getresponse()
        return r.status, r.getheader("Location"), r.read().decode()

    code = app.checkin_code()
    st, loc, _ = get(f"/checkin?v={code}&c={cup}")
    check(st == 302 and loc == f"/?v={code}&c={cup}", "the poster's address keeps which cup it was")
    st, loc, _ = get(f"/checkin?v={code}")
    check(loc == f"/?v={code}", "the hall's own poster still opens without one")
    st, _, body = get(f"/print?mode=checkin&cup={cup}&base=http%3A%2F%2Fx%2F")
    check(st == 403, "nobody prints it without the door's or the admin's key")
    st, _, body = get(f"/print?mode=checkin&cup={cup}&token={app.keys['door']}&base=http%3A%2F%2Fx%2F")
    check(st == 200 and "Doppel" in body and "Warteliste" in body and "Beide Namen" in body,
          "the door prints it: the cup, three steps and the waiting-list line")
    check("A4 portrait" in body, "on a portrait A4 sheet")
    desk = app.desk_state("door")
    check(desk["poster_cups"] == [{"id": cup, "name": "Doppel"}],
          "the desk offers a poster for each cup players check into")
    srv.shutdown()
    shutil.rmtree(d)


def test_silence_default_in_the_wizard():
    print("\n[3.1: a result nobody answers counts after two minutes, where the cup says so]")
    app, d = fresh()
    cup = doubles_night(app)
    check(app.store.cups[cup].score_auto_min == 2, "the wizard's cup carries two minutes")
    js = open("tt/static/app.js").read()
    check("AUTO_DEFAULT = 2" in js and "c.score_auto_min == null && c.player_scores" in js,
          "the wizard starts a self-scoring cup that never said at two minutes")
    shutil.rmtree(d)


# --------------------------------------------------------------- phase 1

def sign_up(app, cup, a, b):
    """An entry made from home on the landing page."""
    return app.act("public", "register", {"cup_id": cup, "kind": "pair", "name": a,
                                          "partner_name": b})


def never_over(app, cup, what):
    s = app.store
    c = s.cups[cup]
    n = len(s.cup_pool(cup))
    check(not c.max_entrants or n <= c.max_entrants, f"the pool stays within the limit ({what})")


def statuses(app, cup):
    return {r.name: r.status for r in app.store.regs_for_cup(cup, None)}


def test_the_two_waiting_lists():
    print("\n[1b: a full cup has a pre list from home and a live list in the hall]")
    app, d = fresh()
    s = app.store
    cup = doubles_night(app, limit=2, phase="registration", start=False)
    a = sign_up(app, cup, "Anna Alt", "Ben Berg")
    b = sign_up(app, cup, "Cem Cat", "Dana Dorn")
    check(a["status"] == "pending" and b["status"] == "pending", "two entries fill the two places")
    c = sign_up(app, cup, "Eva Ernst", "Finn Fuchs")
    check(c["status"] == "prewait" and c.get("place") == 1,
          "the third is not turned away: it goes on the pre list, first")
    dd = sign_up(app, cup, "Gil Gans", "Hana Hahn")
    check(dd["status"] == "prewait" and dd.get("place") == 2, "and the fourth behind it")
    check(s.cup_taken(cup) == 2, "the pre list holds no place")
    # a drop before the doors moves the head of the pre list up
    app.act("public", "reg_cancel", {"token": a["token"]})
    st = statuses(app, cup)
    check(st["Eva Ernst"] == "pending" and st["Gil Gans"] == "prewait",
          "a place freed before the doors moves the pre list's head up to an ordinary entry")
    check(s.registrations[c["registration_id"]].promoted_ts, "and remembers it moved up")
    check(not s.cup_pool(cup), "still only an intent: nobody is in the pool from home")
    view = app.act("public", "reg_view", {"token": dd["token"]})
    check(view["status"] == "prewait" and view.get("place") == 1,
          "the personal link shows the pre list and where on it")

    # the doors open
    app.act("admin", "set_phase", {"phase": "doors"})
    app.act("admin", "start_format", {"id": s.cups[cup].format_id})
    app.act("admin", "update_cup", {"id": cup, "max_entrants": 2})
    check(statuses(app, cup)["Gil Gans"] == "prewait", "once the doors are open the pre list never moves on its own")
    # a walk-in to a full cup is on the live list, and holds a key
    w = hall(app, "", "checkin", {"cup_id": cup, "kind": "pair", "name": "Ida Igel",
                                   "partner_name": "Jan Jung"})
    check(w["checkin"].get("waitlist") == 1 and w.get("key"),
          "a walk-in to a full cup lands on the live list, first, and its phone holds a key")
    check(w["toast"] == "waitlist", "and is told so")
    me = hall(app, w["key"], "", post=False)
    check(me["waiting"] and me["waiting"][0]["place"] == 1, "its phone shows where it is on the list")
    # the pre entry arrives: ahead of the walk-in, because it signed up first
    g = hall(app, "", "checkin", {"token": dd["token"]})
    check(g["checkin"].get("waitlist") == 1, "a pre-list entry checking in keeps its place, ahead of a later walk-in")
    check(app.wait_place(s.registrations[w_reg(app, "Ida Igel")]) == 2, "the walk-in is now second")
    never_over(app, cup, "doors")
    shutil.rmtree(d)


def w_reg(app, name):
    return next(r.id for r in app.store.registrations.values() if r.name == name
                and r.status not in ("cancelled", "dropped"))


def test_open_play_moves_the_live_list_all_night():
    print("\n[1b: in open play a team going home lets the next one in]")
    app, d = fresh()
    s = app.store
    cup = doubles_night(app, limit=2)
    ka, ea, _ = pair_in(app, cup, "Anna Alt", "Ben Berg")
    kc, ec, _ = pair_in(app, cup, "Cem Cat", "Dana Dorn")
    w1 = hall(app, "", "checkin", {"cup_id": cup, "kind": "pair", "name": "Eva Ernst", "partner_name": "Finn Fuchs"})
    w2 = hall(app, "", "checkin", {"cup_id": cup, "kind": "pair", "name": "Gil Gans", "partner_name": "Hana Hahn"})
    check(w1["checkin"]["waitlist"] == 1 and w2["checkin"]["waitlist"] == 2, "two pairs wait, in order")
    check(not any(r.status == "waitlist" for r in s.registrations.values()
                  if r.entrant_id in s.entrants), "nobody on the list is in the pool")
    hall(app, ka, "leave", {"eid": ea, "on": 1})
    never_over(app, cup, "after a team went home")
    eva = s.registrations[w_reg(app, "Eva Ernst")]
    check(eva.status == "confirmed" and s.entrants[eva.entrant_id].active,
          "a team going home moves the head of the live list straight in")
    check(app.entrant_status(s.entrants[eva.entrant_id]) in ("waiting", "playing"),
          "and into the line")
    v = hall(app, w1["key"], "", post=False)
    check(not v["waiting"] and v["me"]["entrants"] == [eva.entrant_id],
          "the phone that waited is now that entry's phone")
    # the team that went home comes back: the back of the list
    r = hall(app, ka, "leave", {"eid": ea, "on": 0})
    check(r.get("waitlist") == 2 and not s.entrants[ea].active,
          "coming back to a full cup is the back of the live list")
    check(app.wait_place(s.registrations[w_reg(app, "Gil Gans")]) == 1, "behind whoever was waiting")
    # Gil leaves the list from their phone, and the returning team is next
    gid = w_reg(app, "Gil Gans")
    hall(app, w2["key"], "unwait", {"id": gid})
    check(s.registrations[gid].status == "cancelled", "somebody on the list can leave it from their phone")
    app.act("admin", "update_cup", {"id": cup, "max_entrants": 3})
    check(s.entrants[ea].active and len(s.cup_pool(cup)) == 3,
          "raising the limit lets the next one in — the same entry they had")
    never_over(app, cup, "after raising the limit")
    shutil.rmtree(d)


def test_seekers_on_the_list():
    print("\n[1b: two people looking for a partner are one place, and move up together]")
    app, d = fresh()
    s = app.store
    cup = doubles_night(app, limit=1)
    pair_in(app, cup, "Anna Alt", "Ben Berg")
    k1 = hall(app, "", "checkin", {"cup_id": cup, "kind": "seeking", "name": "Cem Cat"})
    check(not k1["checkin"].get("waitlist") and statuses(app, cup)["Cem Cat"] == "pending",
          "a lone seeker takes no place: looking for a partner, not on the list")
    check(s.cup_taken(cup) == 1, "and the cup counts only the team in it")
    p2 = hall(app, "", "checkin", {"cup_id": cup, "kind": "pair", "name": "Eva Ernst", "partner_name": "Finn Fuchs"})
    check(p2["checkin"]["waitlist"] == 1, "a pair waits for a place")
    app.act("admin", "update_cup", {"id": cup, "max_entrants": 2})
    st = statuses(app, cup)
    check(st["Eva Ernst"] == "confirmed" and st["Cem Cat"] == "pending",
          "one place: the pair moves up, the lone seeker is still looking")
    k2 = hall(app, "", "checkin", {"cup_id": cup, "kind": "seeking", "name": "Dana Dorn"})
    check(k2["checkin"]["waitlist"] == 1, "a second seeker would make a team, which needs a place: the list")
    app.act("admin", "update_cup", {"id": cup, "max_entrants": 3})
    st = statuses(app, cup)
    check(st["Cem Cat"] == "confirmed" and st["Dana Dorn"] == "confirmed",
          "one more place: the two seekers move up as one team")
    e = s.entrants[s.registrations[w_reg(app, "Cem Cat")].entrant_id]
    check(len(e.player_ids) == 2, "playing together")
    never_over(app, cup, "seekers")
    shutil.rmtree(d)


def test_hold_time_lapses_no_shows():
    print("\n[1b: entries from home hold their place until the hold time, then lapse]")
    app, d = fresh()
    s = app.store
    cup = doubles_night(app, limit=2, phase="registration", start=False)
    a = sign_up(app, cup, "Anna Alt", "Ben Berg")
    b = sign_up(app, cup, "Cem Cat", "Dana Dorn")
    s.event["starts_at"] = "2020-01-01T19:00"          # long started
    app.act("admin", "update_cup", {"id": cup, "hold_min": 0})
    app.act("admin", "set_phase", {"phase": "doors"})
    app.act("admin", "start_format", {"id": s.cups[cup].format_id})
    w = hall(app, "", "checkin", {"cup_id": cup, "kind": "pair", "name": "Eva Ernst", "partner_name": "Finn Fuchs"})
    check(w["checkin"]["waitlist"] == 1, "held all evening (hold 0): the walk-in waits")
    hall(app, "", "checkin", {"token": a["token"]})
    app.act("admin", "update_cup", {"id": cup, "hold_min": 15})
    real = s.clock
    s.clock = lambda: real() + 16 * 60           # fifteen minutes after the doors
    app.sweep()
    s.clock = real
    st = statuses(app, cup)
    check(st["Cem Cat"] == "lapsed", "past the hold time, an entry nobody checked in lapses")
    check(st["Anna Alt"] == "confirmed", "one that checked in is untouched")
    check(st["Eva Ernst"] == "confirmed", "and the live list's head takes the place")
    never_over(app, cup, "after the hold time")
    late = hall(app, "", "checkin", {"token": b["token"]})
    check(late["checkin"].get("waitlist") == 1 and statuses(app, cup)["Cem Cat"] == "waitlist",
          "the lapsed team arriving late goes on the live list")
    w2 = hall(app, "", "checkin", {"cup_id": cup, "kind": "pair", "name": "Gil Gans", "partner_name": "Hana Hahn"})
    check(w2["checkin"]["waitlist"] == 2, "a later walk-in behind them")
    shutil.rmtree(d)


def test_hold_time_is_off_by_default():
    print("\n[1b: entries from home are held all evening unless the cup says otherwise]")
    app, d = fresh()
    s = app.store
    cup = doubles_night(app, limit=2, phase="registration", start=False)
    sign_up(app, cup, "Anna Alt", "Ben Berg")
    s.event["starts_at"] = "2020-01-01T19:00"
    app.act("admin", "set_phase", {"phase": "doors"})
    real = s.clock
    s.clock = lambda: real() + 3 * 3600
    app.sweep()
    s.clock = real
    check(statuses(app, cup)["Anna Alt"] == "pending", "three hours in, a cup that never set a hold time lapses nobody")
    shutil.rmtree(d)


def test_late_doors_do_not_lapse_everybody():
    print("\n[1b: doors opened after the start: the hold time counts from the doors]")
    app, d = fresh()
    s = app.store
    cup = doubles_night(app, limit=2, phase="registration", start=False)
    a = sign_up(app, cup, "Anna Alt", "Ben Berg")
    s.event["starts_at"] = "2020-01-01T19:00"          # long started, doors held
    app.act("admin", "update_cup", {"id": cup, "hold_min": 15})   # default is never
    app.act("admin", "set_phase", {"phase": "doors"})
    app.sweep()
    check(statuses(app, cup)["Anna Alt"] == "pending", "nobody lapses the moment the doors open late")
    real = s.clock
    s.clock = lambda: real() + 16 * 60
    app.sweep()
    s.clock = real
    check(statuses(app, cup)["Anna Alt"] == "lapsed", "but fifteen minutes after the doors, they do")
    shutil.rmtree(d)


def test_the_desk_frees_and_overrides():
    print("\n[1b: the desk frees no-shows' places, and can take somebody in over the limit]")
    app, d = fresh()
    s = app.store
    cup = doubles_night(app, limit=1, phase="registration", start=False, starts_at="")
    a = sign_up(app, cup, "Anna Alt", "Ben Berg")
    app.act("admin", "set_phase", {"phase": "doors"})
    w = hall(app, "", "checkin", {"cup_id": cup, "kind": "pair", "name": "Eva Ernst", "partner_name": "Finn Fuchs"})
    check(w["checkin"]["waitlist"] == 1, "no start time: nothing lapses on its own")
    out = app.act("door", "release_no_shows", {"cup_id": cup})
    st = statuses(app, cup)
    check(out["lapsed"] == 1 and st["Anna Alt"] == "lapsed" and st["Eva Ernst"] == "confirmed",
          "Nicht Erschienene freigeben: the no-show lapses and the list moves up")
    check(raises(lambda: app.act("door", "admit", {"cup_id": cup, "kind": "pair",
                                                     "name": "Gil Gans", "partner_name": "Hana Hahn"})),
          "a walk-in at the desk to a full cup is refused without a word from the desk")
    out = app.act("door", "admit", {"cup_id": cup, "kind": "pair", "name": "Gil Gans",
                                    "partner_name": "Hana Hahn", "force": True})
    check(out.get("entrant_id") and len(s.cup_pool(cup)) == 2, "Trotzdem rein takes them in over the limit")
    out = app.act("door", "add_registration", {"cup_id": cup, "name": "Ida Igel", "waitlist": True})
    check(s.registrations[out["registration_id"]].status == "waitlist",
          "the desk can put somebody on the live list instead")
    shutil.rmtree(d)


def test_replay_reproduces_the_lists():
    print("\n[1b: a replay of the log reproduces every list and every move up]")
    app, d = fresh()
    s = app.store
    cup = doubles_night(app, limit=1)
    ka, ea, _ = pair_in(app, cup, "Anna Alt", "Ben Berg")
    for n in ("Cem Cat", "Eva Ernst", "Gil Gans"):
        hall(app, "", "checkin", {"cup_id": cup, "kind": "seeking", "name": n})
    hall(app, "", "checkin", {"cup_id": cup, "kind": "pair", "name": "Ida Igel", "partner_name": "Jan Jung"})
    hall(app, ka, "leave", {"eid": ea, "on": 1})
    before = {r.id: (r.status, r.wait_seq, r.matched_with, r.entrant_id) for r in s.registrations.values()}
    pool = list(s.cup_pool(cup))
    s.replay()
    after = {r.id: (r.status, r.wait_seq, r.matched_with, r.entrant_id) for r in s.registrations.values()}
    check(before == after and pool == s.cup_pool(cup), "the same lists, places and pool after a replay")
    shutil.rmtree(d)


def _sub():
    import os
    from tt import webpush as wp
    d, pub = wp.new_key()
    return {"endpoint": "https://fcm.googleapis.com/fcm/send/" + wp.b64u(os.urandom(9)),
            "keys": {"p256dh": wp.b64u(pub), "auth": wp.b64u(os.urandom(16))}}


def test_moving_up_is_called():
    print("\n[1b: moving up off the live list reaches the lock screen, once]")
    from tt.push import Push
    from tt import notify
    app, d = fresh()
    s = app.store
    got = []
    app.push = Push(app, d, sender=lambda sub, payload, *a, **kw: got.append(payload) or 201)
    cup = doubles_night(app, limit=1)
    ka, ea, _ = pair_in(app, cup, "Anna Alt", "Ben Berg")
    w = hall(app, "", "checkin", {"cup_id": cup, "kind": "pair", "name": "Eva Ernst", "partner_name": "Finn Fuchs"})
    hall(app, w["key"], "push_subscribe", {"sub": _sub(), "lang": "de"})
    app.push.pump()
    check(not any(p["title"].startswith("Ihr seid drin") for p in got), "nothing while they wait")
    hall(app, ka, "leave", {"eid": ea, "on": 1})
    app.push.pump()
    app.push.pump()
    ins = [p for p in got if p["title"].startswith("Ihr seid drin")]
    check(len(ins) == 1 and "Doppel" in ins[0]["title"],
          "a waiting phone that turned calls on hears it is in, once")
    # Telegram: the same, for an account the door knows
    eva = s.registrations[w_reg(app, "Eva Ernst")]
    s.append("person_link", {"id": eva.person_id, "tg_id": 4242, "tg_name": "eva"})
    msgs = [n for n in notify.plan(app, {4242}, s.clock()) if n["key"].startswith("up:")]
    check(len(msgs) == 1 and "Ihr seid drin" in msgs[0]["params"]["text"],
          "and a linked Telegram account gets it as a message")
    shutil.rmtree(d)


# --------------------------------------------------------------- phase 2

def sets_night(app, n_pairs=2, tables=1):
    cup = doubles_night(app, tables=tables, start=False)
    s = app.store
    fid = s.cups[cup].format_id
    app.act("admin", "update_format", {"id": fid, "config": {"scoring": {
        "best_of": 3, "points_to": 11, "detail": "sets"}}})
    app.act("admin", "start_format", {"id": fid})
    keys = []
    for i in range(n_pairs):
        k, e, _ = pair_in(app, cup, f"A{i} Alt", f"B{i} Berg")
        keys.append((k, e))
    return cup, keys


def past_hold(app, minutes=7):
    """Move the clock past the six-minute rematch hold and let the
    dispatcher seat whoever was held back."""
    s = app.store
    base = s.clock()
    s.clock = lambda: base + minutes * 60
    app.sweep()


def side_keys(app, keys):
    m = on_table(app)
    by = {e: k for k, e in keys}
    return m, by[m.entrant_a], by[m.entrant_b]


def test_one_tap_result():
    print("\n[3.2: in a cup that asks for sets, the result is one tap]")
    from tt.models import is_sets, score_line
    from tt import bot
    app, d = fresh()
    s = app.store
    cup, keys = sets_night(app)
    m, ka, kb = side_keys(app, keys)
    check(m.scoring.sets_only(), "the match carries the cup's sets-only scoring")
    r = hall(app, ka, "score", {"sets": [2, 1]})
    check(r["claim"]["status"] == "sent", "one tap, 2:1, is a report")
    ask = hall(app, kb, "", post=False)["confirm"]
    check(ask and ask[0]["sets"] == [1, 2], "the other side sees it their way round: 1:2")
    r = hall(app, kb, "score", {"sets": [1, 2]})
    check(r["claim"]["status"] == "agreed" and m.status == "done",
          "the other side tapping the same result from their side agrees it")
    check(is_sets(m.games) and score_line(m.games) == "2:1" and m.winner == "a",
          "stored as the result alone, read as 2:1, no points invented")
    past_hold(app)                      # the same two pairs again: after the hold
    m2, ka, kb = side_keys(app, keys)
    check(raises(lambda: hall(app, ka, "score", {"sets": [2, 2]})), "2:2 is not a result")
    check(raises(lambda: hall(app, ka, "score", {"sets": [3, 0]})), "3:0 is not a best of 3")
    r = hall(app, ka, "score", {"games": [[11, 7], [9, 11], [11, 4]]})
    check(r["claim"]["status"] == "sent", "points can still be entered instead")
    hall(app, kb, "confirm", {"id": r["claim"]["id"], "yes": 1})
    rows = app.store.formats[s.cups[cup].format_id].standings(s)[0]["rows"]
    check(all(x["points"] == "" and x["point_diff"] == 0 for x in rows),
          "a sets cup's table shows no points and never ranks on them, even where given")
    check(sorted(x["games"] for x in rows) == ["2:4", "4:2"], "sets are counted, from both kinds of result")
    # a cup that asks for points does not take the result alone
    app2, d2 = fresh()
    cup2 = doubles_night(app2)
    k1, _, _ = pair_in(app2, cup2, "Anna Alt", "Ben Berg")
    pair_in(app2, cup2, "Cem Cat", "Dana Dorn")
    check(raises(lambda: hall(app2, k1, "score", {"sets": [2, 0]})), "a points cup refuses the result alone")
    # Telegram: the buttons and the text
    past_hold(app, 14)                  # third time the same two: after the hold again
    kb_ = bot.sets_keyboard(on_table(app))
    check([b["text"] for row in kb_ for b in row] == ["2:0", "2:1", "1:2", "0:2"],
          "Telegram's table call carries the four results as buttons")
    check(bot.sets_from_text([[2, 1]], on_table(app)) == [[1, 0], [1, 0], [0, 1]],
          "and a typed 2:1 reads as the result in a sets cup")
    shutil.rmtree(d); shutil.rmtree(d2)


def test_lock_screen():
    print("\n[3.3: the result from the lock screen]")
    from tt.push import Push
    app, d = fresh()
    s = app.store
    got = []
    app.push = Push(app, d, sender=lambda sub, payload, *a, **kw: got.append((sub["endpoint"], payload)) or 201)
    cup, keys = sets_night(app, n_pairs=3)
    ends = {}
    for k, e in keys:
        sub = _sub()
        ends[k] = sub["endpoint"]
        _srv.phone(app, k, "push_subscribe", {"sub": sub, "lang": "de"}, True)
    m, ka, kb = side_keys(app, keys)
    per = s.median_match_seconds(None)
    app.push.pump(now=m.started_ts + per - 30)
    check(not any(p["title"].endswith("ausgegangen?") for _, p in got), "nothing before the match has run its time")
    app.push.pump(now=m.started_ts + per + 5)
    app.push.pump(now=m.started_ts + per + 60)
    asks = [(e, p) for e, p in got if p["title"].endswith("ausgegangen?")]
    check({e for e, _ in asks} == {ends[ka], ends[kb]} and len(asks) == 2,
          "once it has run as long as matches take, both sides are asked, once")
    check(all(p["url"] == "/#report" for _, p in asks), "and the tap opens the score pad")
    # the other side's report carries a Stimmt button that works without the page
    r = hall(app, ka, "score", {"sets": [2, 0]})
    app.push.pump(now=m.started_ts + per + 70)
    claim = next(p for e, p in got if e == ends[kb] and (p.get("acts") or [{}])[0].get("op") == "confirm")
    claim["act"] = claim["acts"][0]
    check(claim["act"]["title"] == "Stimmt" and claim["key"] == kb,
          "the other side's call carries Stimmt, signed for their phone")
    out = _srv.phone(app, claim["key"], claim["act"]["op"], claim["act"]["data"], True, "", "")
    check(m.status == "done" and out["toast"] == "agreed",
          "tapping it on the lock screen settles the result — no page, no venue code needed")
    # the next pair is told to get ready, with a Pause button
    app.push.pump()
    nxt = [dict(p, act=p["acts"][0]) for e, p in got if p["title"].startswith("Gleich") and p.get("acts")]
    check(nxt and nxt[-1]["act"]["op"] == "rest" and nxt[-1]["act"]["title"] == "Pause",
          "the get-ready call carries Pause")
    act = nxt[-1]
    _srv.phone(app, act["key"], "rest", act["act"]["data"], True, "", "")
    check(act["act"]["data"]["eid"] in s.opted_out, "and tapping it takes them out of the line")
    check(not any(p.get("acts") for p in (p for _, p in got) if p["title"].endswith("— du bist dran")),
          "the table call itself has no button")
    shutil.rmtree(d)


def test_tap_ledger():
    print("\n[3.6: the tap ledger — what a self-run evening asks of each team's phone]")
    from collections import Counter
    app, d = fresh()
    s = app.store
    cup, keys = sets_night(app, n_pairs=6, tables=2)
    key_of = {e: k for k, e in keys}
    taps = Counter()          # (team, what) -> required phone actions
    played = Counter()
    t = s.clock()
    s.clock = lambda: t
    matches = 0
    for _ in range(24):
        live = [s.matches[x.match_id] for x in s.tables.values() if x.match_id]
        if not live:
            break
        for m in live:
            # one side reports with one tap; the other side does nothing at all
            hall(app, key_of[m.entrant_a], "score", {"sets": [2, 1]})
            taps[(m.entrant_a, "report")] += 1
        # silence: two minutes later every report counts on its own
        t += 2 * 60 + 1
        app.sweep(now=t)
        for m in live:
            check(m.status == "done", "a result nobody answered counted after two minutes") if matches == 0 else None
            matches += 1
            played[m.entrant_a] += 1
            played[m.entrant_b] += 1
        t += 30
        app.sweep(now=t)
    check(matches >= 12, f"a whole evening played: {matches} matches")
    per_match = max(taps[(e, "report")] / played[e] for e in played if played[e])
    check(per_match <= 1, "at most one required tap per team per match, to report")
    check(not any(k[1] != "report" for k in taps), "nothing required to confirm, or to be called")
    shutil.rmtree(d)


# --------------------------------------------------------------- phase 3

def challenge_night(app, n=6, auto=False, tables=1):
    cup = doubles_night(app, tables=tables, rules={"challenges": True, "challenge_auto": auto})
    out = []
    for i in range(n):
        k, e, _ = pair_in(app, cup, f"P{i} Alt", f"Q{i} Berg")
        out.append((k, e))
    return cup, out


def finish(app, m, winner="a"):
    app.act("referee", "report", {"match_id": m.id,
                                  "games": [[11, 5], [11, 5]] if winner == "a" else [[5, 11], [5, 11]]})


def test_challenges():
    print("\n[2: Fordern — a challenge fixes the opponent, never the place in the line]")
    app, d = fresh()
    s = app.store
    cup, teams = challenge_night(app)
    key = {e: k for k, e in teams}
    ids = [e for _, e in teams]
    m = on_table(app)
    free = [e for e in ids if e not in (m.entrant_a, m.entrant_b)]
    a, b = free[-1], free[-2]          # the two who waited longest are not these
    v = hall(app, key[a], "", post=False)["challenges"]
    check(v and any(t["eid"] == b for t in v[0]["targets"]), "a phone offers everybody else in the draw to challenge")
    r = hall(app, key[a], "challenge", {"to": b})
    cid = next(iter(s.challenges))
    check(s.challenge_state(s.challenges[cid]) == "open", "a challenge is open until the other side answers")
    check(raises(lambda: hall(app, key[a], "challenge", {"to": free[0]})), "only one challenge at a time")
    check(raises(lambda: hall(app, key[free[0]], "challenge", {"to": b})),
          "and nobody else can challenge somebody already challenged")
    check(raises(lambda: hall(app, key[free[0]], "challenge_answer", {"id": cid, "yes": 1})),
          "only the challenged side answers")
    inc = hall(app, key[b], "", post=False)["challenges"][0]["mine"]
    check(inc["incoming"] and inc["state"] == "open", "the challenged side sees it, to answer")
    hall(app, key[b], "challenge_answer", {"id": cid, "yes": 1})
    check(s.challenge_state(s.challenges[cid]) == "accepted", "and accepting it fixes the opponent")
    # it does not jump the line: the next match is the longest waiter's
    first = s.queue and sorted(s.queue, key=lambda q: (-q.passes, q.joined_seq))[0].entrant_id
    finish(app, m)
    m2 = on_table(app)
    if first in (a, b):
        check(m2.meta.get("challenge") == cid, "one side was next in line anyway: the challenge is played")
    else:
        check(m2.meta.get("challenge") != cid and first in (m2.entrant_a, m2.entrant_b),
              "nobody uninvolved who waited longer is passed over")
    seen = m2.meta.get("challenge") == cid
    for _ in range(10):
        if seen:
            break
        finish(app, on_table(app))
        mm = on_table(app)
        seen = mm.meta.get("challenge") == cid
        if seen:
            check(mm.label == "Challenge" and {mm.entrant_a, mm.entrant_b} == {a, b},
                  "within the turn of the line, the two who agreed are seated together")
    check(seen, "the accepted challenge is played")
    mc = next(x for x in s.matches.values() if x.meta.get("challenge") == cid)
    finish(app, mc) if mc.status == "live" else None
    check(s.challenge_state(s.challenges[cid]) == "played", "and then it is done")
    check(raises(lambda: hall(app, key[a], "challenge", {"to": b})), "no challenging the opponent you just played")
    shutil.rmtree(d)


def test_challenge_silence_and_settings():
    print("\n[2: silence is a no; a friendly night accepts by itself; the switch is the cup's]")
    app, d = fresh()
    s = app.store
    cup, teams = challenge_night(app, n=6)
    # two on the table, two shown next (a promise), these two free
    (ka, a), (kb, b) = teams[4], teams[5]
    hall(app, ka, "challenge", {"to": b})
    cid = max(s.challenges)
    t0 = s.challenges[cid]["ts"]
    check(s.challenge_state(s.challenges[cid], now=t0 + 9 * 60) == "open", "still open after nine minutes")
    check(s.challenge_state(s.challenges[cid], now=t0 + 10 * 60) == "expired",
          "after ten minutes unanswered it has expired: nobody is ambushed")
    real = s.clock
    s.clock = lambda: t0 + 11 * 60
    check(not s.active_challenges() and hall(app, ka, "", post=False)["challenges"][0]["targets"],
          "and has no effect: they can challenge again")
    s.clock = real
    # withdrawing
    hall(app, ka, "challenge", {"to": b}) if s.challenge_state(s.challenges[cid]) != "open" else None
    c2 = max(s.challenges)
    hall(app, ka, "challenge_answer", {"id": c2, "withdraw": 1})
    check(s.challenge_state(s.challenges[c2]) == "withdrawn", "the challenger can call it off")
    app.act("admin", "update_cup", {"id": cup, "challenge_auto": True})
    r = hall(app, ka, "challenge", {"to": b})
    check(s.challenge_state(s.challenges[max(s.challenges)]) == "accepted",
          "with always-accepted on, a challenge is accepted at once")
    hall(app, kb, "challenge_answer", {"id": max(s.challenges), "withdraw": 1})
    check(s.challenge_state(s.challenges[max(s.challenges)]) == "withdrawn",
          "either side can call off an accepted one")
    app.act("admin", "update_cup", {"id": cup, "challenges": False})
    check(raises(lambda: hall(app, ka, "challenge", {"to": b})), "a cup that does not take challenges refuses them")
    check(not hall(app, ka, "", post=False)["challenges"], "and the phone offers none")
    # going home ends it
    app.act("admin", "update_cup", {"id": cup, "challenges": True, "challenge_auto": True})
    hall(app, ka, "challenge", {"to": b})
    c3 = max(s.challenges)
    hall(app, kb, "leave", {"eid": b, "on": 1})
    check(s.challenge_state(s.challenges[c3]) == "gone", "one side going home ends a challenge")
    shutil.rmtree(d)


def test_challenge_at_the_referee():
    print("\n[2: Fordern at the referee's table, for teams who would rather not use their phones]")
    app, d = fresh()
    s = app.store
    cup, teams = challenge_night(app, n=8)
    key = {e: k for k, e in teams}
    ids = [e for _, e in teams]
    m = on_table(app)
    nxt = app._shown_next(m.format_id)
    # not the two shown next on the wall: theirs is a promise
    a, b, c, x = [e for e in ids if e not in (m.entrant_a, m.entrant_b) and e not in nxt]
    st = app.state("referee")["challenges"]
    check(st and len(st[0]["teams"]) == 8, "the referee's screen lists the draw's teams to pick from")
    check({t["id"] for t in st[0]["teams"] if t["next"]} == nxt, "and marks the two up next on the wall")
    check(raises(lambda: app.act("referee", "ref_challenge", {"from": a, "to": next(iter(nxt))})),
          "the referee does not challenge them away either")
    check(not app.state("public")["challenges"], "the public view does not")
    check(raises(lambda: app.act("public", "ref_challenge", {"from": a, "to": b}), PermissionError),
          "and cannot set one up")
    r = app.act("referee", "ref_challenge", {"from": a, "to": b})
    check(s.challenge_state(s.challenges[r["id"]]) == "accepted",
          "both stand at the table: it goes in accepted, nobody is asked")
    check(raises(lambda: app.act("referee", "ref_challenge", {"from": a, "to": c})),
          "one challenge per team, at the referee as on the phone")
    hall(app, key[c], "challenge", {"to": x})
    cid = max(s.challenges)
    r2 = app.act("referee", "ref_challenge", {"from": x, "to": c})
    check(r2["id"] == cid and s.challenge_state(s.challenges[cid]) == "accepted",
          "a challenge asked on a phone is accepted for them, not doubled")
    app.act("referee", "ref_challenge_cancel", {"id": cid})
    check(s.challenge_state(s.challenges[cid]) == "withdrawn", "the referee can call one off")
    finish(app, m)
    check(raises(lambda: app.act("referee", "ref_challenge", {"from": m.entrant_a, "to": m.entrant_b})),
          "not the opponent they just played")
    seen = False
    for _ in range(10):
        mm = on_table(app)
        if mm.meta.get("challenge") == r["id"]:
            seen = True
            break
        finish(app, mm)
    check(seen, "and the challenge the referee set up is played")
    shutil.rmtree(d)


def test_not_the_team_on_the_table_with_you():
    print("\n[round 2: Fordern — not the team you are playing right now, and the picker says why]")
    app, d = fresh()
    s = app.store
    cup, teams = challenge_night(app)
    key = {e: k for k, e in teams}
    m = on_table(app)
    a, b = m.entrant_a, m.entrant_b
    v = hall(app, key[a], "", post=False)["challenges"][0]
    check(all(t["eid"] != b for t in v["targets"]), "the opponent on the table is not offered")
    byid = {t["eid"]: t for t in v["teams"]}
    check(byid[b]["why"] == "now" and a not in byid, "the picker shows them greyed, playing you now — and never yourself")
    check(len(byid) == len(teams) - 1, "every other team of the cup is in the picker")
    check(raises(lambda: hall(app, key[a], "challenge", {"to": b})), "and a challenge sent anyway is refused")
    check(raises(lambda: app.act("referee", "ref_challenge", {"from": a, "to": b})), "at the referee too")
    st = {t["id"]: t for t in app.state("referee")["challenges"][0]["teams"]}
    check(st[a]["now"] == b and st[b]["now"] == a, "the referee's grid knows who is playing whom")
    free = [e for _, e in teams if e not in (a, b) and e not in app._shown_next(m.format_id)]
    other = free[0]
    hall(app, key[other], "challenge", {"to": free[1]})
    v = hall(app, key[a], "", post=False)["challenges"][0]
    check({t["why"] for t in v["teams"] if t["eid"] == other} == {"busy"}, "a team with a challenge running shows as busy")
    finish(app, m)
    v = hall(app, key[a], "", post=False)["challenges"][0]
    check({t["why"] for t in v["teams"] if t["eid"] == b} == {"last"}, "once it is over: just played")
    shutil.rmtree(d)


def test_a_challenge_has_its_place():
    print("\n[round 2: an accepted challenge has one place in the line — the later team's]")
    from tt import board as _b
    app, d = fresh()
    s = app.store
    cup, teams = challenge_night(app, n=8, auto=True, tables=1)
    key = {e: k for k, e in teams}
    m = on_table(app)
    line = lambda: [r for r in _b.cup_board(s, cup, app)["up"]]
    up = line()
    order = [e for r in up for e in r["entrants"]]
    # the front of the line not already shown next (that pairing is a promise)
    first = next(e for e in order if e not in app._shown_next(m.format_id))
    last = order[-1]
    hall(app, key[first], "challenge", {"to": last})
    up = line()
    row = next(r for r in up if r.get("challenge"))
    check(set(row["entrants"]) == {first, last} and row["position"] == len(up),
          "one row for both, at the place of the team further back")
    ahead = [e for r in up[:row["position"] - 1] for e in r["entrants"]]
    check(first not in ahead and last not in ahead, "neither shows anywhere else in the line")
    played = []
    for _ in range(10):
        finish(app, on_table(app))
        mm = on_table(app)
        played.append({mm.entrant_a, mm.entrant_b})
        if mm.meta.get("challenge"):
            break
    check(played[-1] == {first, last}, "it is played when its place comes up")
    check(all(first not in p for p in played[:-1]), "the team further ahead is paired with nobody else meanwhile")
    check(all(x in {e for p in played[:-1] for e in p} for x in ahead), "everybody who was ahead of that place played first")
    shutil.rmtree(d)
    # one side still on a table: the other's row says whom they wait for
    app, d = fresh()
    s = app.store
    cup, teams = challenge_night(app, n=6, auto=True, tables=1)
    key = {e: k for k, e in teams}
    m = on_table(app)
    free = [e for _, e in teams if e not in (m.entrant_a, m.entrant_b)
            and e not in app._shown_next(m.format_id)]
    hall(app, key[free[0]], "challenge", {"to": m.entrant_a})
    row = next(r for r in line() if r.get("challenge"))
    check(row.get("after") and row["entrants"] == [free[0]] and row["blocked"],
          "the other side still playing: the row waits for them, and says so")
    hall(app, key[m.entrant_a], "rest", {"eid": m.entrant_a, "on": 1})
    check(not any(r.get("challenge") for r in line()), "one side on a break: nobody is held for them")
    shutil.rmtree(d)

    # a pairing shown next on the wall and the phones is a promise: neither
    # side is challenged away from it, nor challenges anybody, until played
    app, d = fresh()
    s = app.store
    cup, teams = challenge_night(app, n=5, auto=False, tables=1)
    key = {e: k for k, e in teams}
    nxt = line()[0]
    check(nxt["kind"] == "pairing" and len(nxt["entrants"]) == 2, "a pairing is shown next")
    mine, theirs = nxt["entrants"]
    other = next(e for _, e in teams if e not in nxt["entrants"]
                 and e not in (on_table(app).entrant_a, on_table(app).entrant_b))
    v = hall(app, key[other], "", post=False)["challenges"][0]
    check(theirs not in {x["eid"] for x in v["targets"]}
          and {x["eid"]: x["why"] for x in v["teams"]}[theirs] == "next",
          "the phone does not offer a team that is up next, and says why")
    check(raises(lambda: hall(app, key[other], "challenge", {"to": theirs})), "and the server refuses it")
    mv = hall(app, key[mine], "", post=False)["challenges"][0]
    check(mv["next"] and not mv["targets"], "the team up next cannot challenge anybody meanwhile")
    check(raises(lambda: hall(app, key[mine], "challenge", {"to": other})), "on the server either")
    finish(app, on_table(app))
    mm = on_table(app)
    check({mm.entrant_a, mm.entrant_b} == {mine, theirs}, "the pairing shown is the one played")
    shutil.rmtree(d)

def test_a_break_while_somebody_waits():
    print("\n[round 2: a break while somebody waits for a place — ten minutes, warned at eight]")
    app, d = fresh()
    s = app.store
    cup = doubles_night(app, limit=3)
    kx, ex, _ = pair_in(app, cup, "Xia Xu", "Yan Yu")
    kc, ec, _ = pair_in(app, cup, "Cem Cat", "Dana Dorn")
    ka, ea, _ = pair_in(app, cup, "Anna Alt", "Ben Berg")      # waits: one table
    check(app.entrant_status(s.entrants[ea]) == "waiting", "the third team waits for the one table")
    real = s.clock
    t0 = real()
    s.clock = lambda: t0
    hall(app, ka, "rest", {"eid": ea, "on": 1})
    s.clock = lambda: t0 + 3600
    app.sweep(now=t0 + 3600)
    check(s.entrants[ea].active and app.break_deadline(s.entrants[ea]) is None,
          "with nobody waiting, a break is as long as it likes")
    w = hall(app, "", "checkin", {"cup_id": cup, "kind": "pair", "name": "Eva Ernst", "partner_name": "Finn Fuchs"})
    d0 = app.break_deadline(s.entrants[ea])
    check(d0 == t0 + 3600 + app.BREAK_LIMIT, "somebody joins the list: ten minutes from then, not from the break")
    v = hall(app, ka, "", post=False)
    check(v["breaks"].get(ea) == d0 and cup in v["break_limit"], "the phone knows when the break ends")
    hall(app, kc, "", post=False)
    check(cup in hall(app, kc, "", post=False)["break_limit"], "and the others know a break is limited now")
    s.clock = lambda: d0 - 60
    app.sweep(now=d0 - 60)
    check(s.entrants[ea].active, "nine minutes: still theirs")
    s.clock = lambda: d0 + 1
    app.sweep(now=d0 + 1)
    check(not s.entrants[ea].active and ea in s.break_out, "ten minutes: the place goes to the list")
    eva = s.registrations[w_reg(app, "Eva Ernst")]
    check(eva.status == "confirmed", "and the head of the list moves in")
    check(ea in hall(app, ka, "", post=False)["break_out"], "the phone says why")
    r = hall(app, ka, "leave", {"eid": ea, "on": 0})
    check(r.get("waitlist") == 1 and not s.entrants[ea].active, "back: the end of the waiting list")
    # the warning: once, two minutes ahead, with "Wieder da" on it
    from tt.push import Push
    got = []
    app.push = Push(app, d, sender=lambda sub, payload, *a, **kw: got.append((sub["endpoint"], payload)) or 201)
    ke, ee = w["key"], eva.entrant_id
    check(app.entrant_status(s.entrants[ee]) == "waiting", "Eva and Finn wait in the line")
    _srv.phone(app, ke, "push_subscribe", {"sub": _sub(), "lang": "de"}, True)
    s.clock = lambda: t0 + 7200
    hall(app, ke, "rest", {"eid": ee, "on": 1})
    dc = app.break_deadline(s.entrants[ee])
    s.clock = lambda: dc - 200
    app.push.pump(now=dc - 200)
    check(not any(p["title"].startswith("Eure Pause") for _, p in got), "not before the last two minutes")
    s.clock = lambda: dc - 100
    app.push.pump(now=dc - 100)
    app.push.pump(now=dc - 90)
    warn = [p for _, p in got if p["title"].startswith("Eure Pause")]
    check(len(warn) == 1 and warn[0]["acts"][0]["op"] == "rest" and warn[0]["acts"][0]["data"]["on"] is False,
          "two minutes ahead: one push, with Wieder da on it")
    # a break at the table starts its clock only once the match is over
    s.clock = real
    shutil.rmtree(d)


def test_open_play_cut_to_ko():
    print("\n[open play: the admin cuts to a knockout — by wins, the rest play free or are done]")
    for rest in ("free", "done"):
        app, d = fresh()
        s = app.store
        cup = doubles_night(app, tables=2)
        keys = {}
        for i in range(8):
            k, e, _ = pair_in(app, cup, f"T{i} Alt", f"U{i} Berg")
            keys[e] = k
        f = s.formats[s.cups[cup].format_id]
        for _ in range(12):
            finish(app, on_table(app, 1)); finish(app, on_table(app, 2))
        live = [m for m in s.matches.values() if m.status == "live"]
        check(raises(lambda: app.act("admin", "open_cut_ko", {"id": f.id, "size": 9, "rest": rest})),
              "no more than there are teams")
        check(raises(lambda: app.act("public", "open_cut_ko", {"id": f.id, "size": 4, "rest": rest}), PermissionError),
              "only the admin cuts")
        table_before = [r["entrant_id"] for r in f.standings(s)[0]["rows"]]
        app.act("admin", "open_cut_ko", {"id": f.id, "size": 4, "rest": rest})
        check(f.phase == "closing" and all(m.status == "live" for m in live),
              "cut: what is on the tables keeps playing")
        check(not any(m.status == "live" and m.id not in {x.id for x in live} for m in s.matches.values()),
              "and nobody new is paired")
        for m in live:
            finish(app, m)
        check(f.phase == "ko", "the last result in: the bracket is drawn")
        top = [r["entrant_id"] for r in f.standings(s)[0]["rows"]][:4]
        check(list(f.config["ko_seeds"]) == top, "from the top four by wins, in that order")
        ko = [m for m in s.matches.values() if m.meta.get("phase") == "ko" and m.status == "live"]
        check(len(ko) == 2, "both semi-finals go on the two tables")
        before = [dict(r) for r in f.standings(s)[0]["rows"]]
        while not f.is_complete(s):
            m = next(m for m in s.matches.values() if m.meta.get("phase") == "ko" and m.status == "live")
            finish(app, m)
            free = [m for m in s.matches.values() if m.meta.get("phase") == "free" and m.status == "live"]
            for m in free:
                check(not set(top) & {m.entrant_a, m.entrant_b}, "free play never takes a qualifier")
        after = f.standings(s)[0]["rows"]
        check([(r["entrant_id"], r["won"]) for r in after] == [(r["entrant_id"], r["won"]) for r in before],
              "knockout results leave the open-play table as it was")
        others = [e for e in keys if e not in top]
        fp = [m for m in s.matches.values() if m.meta.get("phase") == "free"]
        if rest == "free":
            check(fp and all({m.entrant_a, m.entrant_b} <= set(others) for m in fp),
                  "free: the others play on, among themselves")
        else:
            check(not fp, "done: nobody else is paired")
        check(f.is_complete(s), "the final decides it")
        shutil.rmtree(d)


def test_challenges_do_not_starve():
    print("\n[2: with challenges flying, everybody still plays]")
    import random
    from collections import Counter
    # one random evening swings a game or two either way: judge six of them
    gaps, least = [], []
    for seed in range(6):
        rnd = random.Random(seed)
        app, d = fresh()
        s = app.store
        cup, teams = challenge_night(app, n=8, auto=True, tables=2)
        key = {e: k for k, e in teams}
        ids = list(key)
        played = Counter()
        for step in range(80):
            live = [s.matches[t.match_id] for t in s.tables.values() if t.match_id]
            if not live:
                break
            m = rnd.choice(live)
            finish(app, m, rnd.choice("ab"))
            played.update([m.entrant_a, m.entrant_b])
            x = rnd.choice(ids)
            targets = hall(app, key[x], "", post=False)["challenges"][0]["targets"]
            if targets and rnd.random() < 0.6:
                hall(app, key[x], "challenge", {"to": rnd.choice(targets)["eid"]})
        gaps.append(max(played.values()) - min(played.values()))
        least.append(min(played.values()))
        shutil.rmtree(d)
    mean = sum(gaps) / len(gaps)
    check(min(least) > 0 and mean <= 6 and max(gaps) <= 9,
          f"every team keeps playing (gap per evening {gaps}, mean {mean:.1f})")


def test_challenge_calls():
    print("\n[2: a challenge reaches the lock screen and Telegram, with the answer on it]")
    from tt.push import Push
    from tt import notify
    app, d = fresh()
    s = app.store
    got = []
    app.push = Push(app, d, sender=lambda sub, payload, *a, **kw: got.append(payload) or 201)
    cup, teams = challenge_night(app, n=6)
    # two on the table, two shown next (a promise), these two free
    (ka, a), (kb, b) = teams[4], teams[5]
    hall(app, kb, "push_subscribe", {"sub": _sub(), "lang": "de"})
    hall(app, ka, "challenge", {"to": b})
    cid = max(s.challenges)
    app.push.pump()
    call = next(p for p in got if "fordern euch" in p["title"])
    check([x["title"] for x in call["acts"]] == ["Annehmen", "Nein"] and call["key"] == kb,
          "the challenged phone is asked, with Annehmen and Nein on the call")
    no = call["acts"][1]
    _srv.phone(app, call["key"], no["op"], no["data"], True, "", "")
    check(s.challenge_state(s.challenges[cid]) == "declined", "Nein from the lock screen declines it")
    # Telegram
    hall(app, ka, "challenge", {"to": b})
    cid = max(s.challenges)
    bperson = s.players[s.entrants[b].player_ids[0]].person_id
    s.append("person_link", {"id": bperson, "tg_id": 777, "tg_name": "b"})
    msgs = [n for n in notify.plan(app, {777}, s.clock()) if n["key"].startswith("ch:")]
    kb_ = msgs and msgs[0]["params"]["reply_markup"]["inline_keyboard"][0]
    check(msgs and [x["callback_data"] for x in kb_] == [f"f+:{cid}", f"f-:{cid}"],
          "a linked Telegram account gets it with the two buttons")
    app.act("system", "challenge_answer", {"person_id": bperson, "id": cid, "yes": True})
    row = {"ref": msgs[0]["ref"], "chat": 777, "message_id": 1}
    ed = notify.settle(app, [row], {777})
    check(ed and "Angenommen" in ed[0]["params"]["text"], "and the message turns into the answer")
    check(not notify.still_true(app, msgs[0]["ref"]), "an answered one is never sent late")
    shutil.rmtree(d)


# --------------------------------------------------------------- round 2: fairness

def test_no_instant_rematch():
    print("\n[fairness: two teams who just played wait for somebody else]")
    app, d = fresh()
    s = app.store
    cup = doubles_night(app, tables=2)
    teams = [pair_in(app, cup, f"T{i} Alt", f"U{i} Berg")[1] for i in range(4)]
    f = s.formats[s.cups[cup].format_id]
    check(f.warnings(s), "four teams on two tables: the console warns that rematches loom")
    m1 = on_table(app, 1)
    pair1 = {m1.entrant_a, m1.entrant_b}
    finish(app, m1)
    check(on_table(app, 1) is None, "the two who just finished are not seated against each other at once")
    m2 = on_table(app, 2)
    finish(app, m2)
    new = {on_table(app, n) and frozenset((on_table(app, n).entrant_a, on_table(app, n).entrant_b)) for n in (1, 2)}
    check(frozenset(pair1) not in new and all(x for x in new),
          "once another table frees, the four mix: nobody plays the same team twice running")
    for n in (1, 2):
        finish(app, on_table(app, n))
    shutil.rmtree(d)


def test_taken_off_goes_to_the_front():
    print("\n[fairness: a match the organisers take away puts both teams first in line]")
    app, d = fresh()
    s = app.store
    cup = doubles_night(app, tables=1)
    keys = {}
    for i in range(5):
        k, e, _ = pair_in(app, cup, f"T{i} Alt", f"U{i} Berg")
        keys[e] = k
    m = on_table(app)
    pair = {m.entrant_a, m.entrant_b}
    app.act("admin", "void_match", {"match_id": m.id})
    m2 = on_table(app)
    check({m2.entrant_a, m2.entrant_b} == pair, "voided by the organisers: the same two are next, ahead of everyone waiting")
    # Opponent not here: only the side that waited goes first
    real = s.clock
    s.clock = lambda: real() + 4 * 60
    me = m2.entrant_a
    r = hall(app, keys[me], "no_show")
    s.clock = real
    check(m2.entrant_b in s.opted_out, "the side that never came is on a break")
    q = sorted(s.queue, key=lambda q: (-q.passes, q.joined_seq))
    m3 = on_table(app)
    check(me in (m3.entrant_a, m3.entrant_b), "the side that waited at the table plays next")
    check(not s.front, "and the absent side carries no head start into their return")
    shutil.rmtree(d)


def test_pause_after_and_leaving_now():
    print("\n[round 2: at a table — a break after this match, or leaving now]")
    app, d = fresh()
    s = app.store
    cup = doubles_night(app, tables=1)
    keys = {}
    for i in range(5):
        k, e, _ = pair_in(app, cup, f"T{i} Alt", f"U{i} Berg")
        keys[e] = k
    m = on_table(app)
    a, b = m.entrant_a, m.entrant_b
    hall(app, keys[a], "rest", {"eid": a, "on": 1})
    check(m.status == "live" and s.tables[m.table].match_id == m.id, "a break asked for at the table keeps the match going")
    finish(app, m)
    m2 = on_table(app)
    check(a not in (m2.entrant_a, m2.entrant_b) and a in s.opted_out, "and starts once it is over: they are not called")
    hall(app, keys[a], "rest", {"eid": a, "on": ""})
    x, y = m2.entrant_a, m2.entrant_b
    hall(app, keys[x], "score", {"games": [[11, 7], [11, 5]]})
    check(raises(lambda: hall(app, keys[x], "leave_now")), "not over a result already entered")
    check(m2.status == "live", "which stays as it was")
    shutil.rmtree(d)
    # a clean table this time
    app, d = fresh()
    s = app.store
    cup = doubles_night(app, tables=1)
    keys = {}
    for i in range(5):
        k, e, _ = pair_in(app, cup, f"T{i} Alt", f"U{i} Berg")
        keys[e] = k
    m = on_table(app)
    x, y = m.entrant_a, m.entrant_b
    r = hall(app, keys[x], "leave_now")
    check(m.status != "live" and not any(t.match_id == m.id for t in s.tables.values()),
          "leaving now gives the table back; the match never counts")
    check(not s.matches[m.id].winner, "no winner is written")
    check(x in s.opted_out, "whoever had to go is on a break")
    m2 = on_table(app)
    check(y in (m2.entrant_a, m2.entrant_b), "the other side plays next, ahead of everyone waiting")
    shutil.rmtree(d)


def test_a_table_goes_after_its_match():
    print("\n[fairness: taking a table away never takes a match away]")
    app, d = fresh()
    s = app.store
    cup = doubles_night(app, tables=2)
    for i in range(6):
        pair_in(app, cup, f"T{i} Alt", f"U{i} Berg")
    m = on_table(app, 2)
    out = app.act("admin", "remove_table", {"number": 2})
    check(out.get("closing") and m.status == "live" and s.tables[2].match_id == m.id,
          "removing a table with a match on it leaves the match playing")
    st = app.state("admin")
    check(next(t for t in st["board"][0]["playing"] if t["table"] == 2)["last"],
          "the wall knows it is the last match there")
    check(next(t for t in st["tables"] if t["number"] == 2)["closing"],
          "the console knows the table goes after it")
    app.act("admin", "set_table", {"number": 2, "paused": False})
    check(not s.tables[2].closing and not s.tables[2].paused, "Resume keeps the table after all")
    app.act("admin", "remove_table", {"number": 2})
    finish(app, m)
    check(2 not in s.tables, "and once it is over the table is gone")
    check(all(x.table != 2 for x in s.matches.values() if x.status == "live"), "nobody is seated at it again")
    app.act("admin", "set_table", {"number": 1, "paused": True})
    m1 = on_table(app, 1)
    check(m1 and m1.status == "live", "pausing a table lets the match on it finish")
    finish(app, m1)
    check(on_table(app, 1) is None, "then it stays empty")
    shutil.rmtree(d)


def run():
    test_one_phone_per_team()
    test_the_cup_poster()
    test_silence_default_in_the_wizard()
    test_the_two_waiting_lists()
    test_open_play_moves_the_live_list_all_night()
    test_seekers_on_the_list()
    test_hold_time_lapses_no_shows()
    test_hold_time_is_off_by_default()
    test_late_doors_do_not_lapse_everybody()
    test_the_desk_frees_and_overrides()
    test_replay_reproduces_the_lists()
    test_moving_up_is_called()
    test_one_tap_result()
    test_lock_screen()
    test_tap_ledger()
    test_challenges()
    test_challenge_at_the_referee()
    test_not_the_team_on_the_table_with_you()
    test_a_challenge_has_its_place()
    test_a_break_while_somebody_waits()
    test_open_play_cut_to_ko()
    test_challenge_silence_and_settings()
    test_challenges_do_not_starve()
    test_challenge_calls()
    test_no_instant_rematch()
    test_taken_off_goes_to_the_front()
    test_a_table_goes_after_its_match()
    test_pause_after_and_leaving_now()


if __name__ == "__main__":
    run()
    print("\nall good\n")
