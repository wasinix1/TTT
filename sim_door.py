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
    m = on_table(app)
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


def run():
    test_one_phone_per_team()
    test_the_cup_poster()
    test_silence_default_in_the_wizard()


if __name__ == "__main__":
    run()
    print("\nall good\n")
