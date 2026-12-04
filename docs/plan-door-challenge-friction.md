# Plan: the door, the challenge, and less phone

> **Status:** phases 0–3 are built (how they behave: `docs/self-run.md`;
> tests: `sim_door.py`). Phase 4, table stickers, is not. See *As built*
> at the end for where the build decided something the plan left open.

Three items from the list, planned against what the code already does.

1. Poster at the entrance for registering and checking in to the doubles cup, with a waiting list when it is full.
2. Build a challenge mechanism (*Fordern*).
3. Cut friction so each team spends as little time on its phone as possible.

## The goal everything is measured against

> An evening that runs itself. A team looks at its phone **once at the door**
> and **once per match, to report the result**. Everything else comes from
> the wall, the lock screen or not at all.

As a budget, per team:

| moment | today (self-run cup) | target |
|---|---|---|
| check in, registered | scan → find name → tap | scan → 1 tap (cup preselected) |
| check in, walk-in pair | scan → pick cup → both names → send | scan → both names → send |
| cup full | refused, "melde dich am Eingang" | lands on the waiting list, no extra tap |
| being called | push / wall | push / wall *(unchanged, 0 taps)* |
| reporting a result | open page → pad → points per game → send | lock screen → **1 tap** (`2:1`) |
| the other side confirms | open page → *Stimmt* | **nothing** (silence = yes after 2 min) |
| break / home | 1 tap | 1 tap *(unchanged)* |

Two rules hold for every path below:

- **The wall answers, the phone acts.** Nothing new is added to the phone
  that the wall could show instead.
- **Silence is a sensible default.** Every question a phone asks has an
  answer that applies by itself when nobody taps.

Strength stays parked (see `CLAUDE.md`). None of this seeds, pairs or ranks
on it, and none of it asks for it.

---

## 1. The door: poster, doubles check-in, waiting list

### What exists

- **Links → Poster for the hall** (`/print?mode=checkin`, `server.py`
  `_print_page`) prints one generic QR code to `/checkin?v=<code>`.
- Self check-in works for a draw cup **until its draw starts**
  (`_checkin_closed`). Pairs, seekers and "looking for a partner" are already
  handled (`_walk_in`, `op_checkin`).
- `max_entrants` caps a cup. `cup_taken` counts the pool, the pending
  entries, and seekers as half places. When a cup is full, the sign-up, the
  phone and the desk all **refuse**. There is no waiting list.

### Path

**1a. A poster for the doubles cup.** This is small: one print mode and one
query parameter.

- `/print?mode=checkin&cup=<id>` prints a portrait A4 sheet in the paint
  language (bone, ink, one red, Syne). It has the cup name, a big QR code
  and three steps:
  1. *Scannen*
  2. *Angemeldet? Namen tippen. Neu? Beide Namen eintragen.*
  3. *Fertig — die Wand ruft euch auf.*

  Plus one line: *Voll? Ihr kommt automatisch auf die Warteliste.*
- The QR code points to `/checkin?v=<code>&c=<cup_id>`. The phone page keeps
  `c` alongside the code and **skips the cup picker**, opening straight on
  that cup's form. That saves one tap and one decision.
- Desk and Links each get a *Poster: Doppel* button for every cup that has
  self check-in on.
- The wall's bottom strip, while doors are open, adds a live line:
  *Doppel: 14 von 16 · Warteliste 2*. This is the part of the poster that
  can't be printed.

**1b. The waiting list: two lists, one rule.** This is the real work, and it
all follows existing patterns.

The rule: **nobody gets into the event queue without being in the hall.**
That splits the waiting list in two.

| | pre waiting list | live waiting list |
|---|---|---|
| status | `prewait` | `waitlist` |
| who writes it | the public sign-up, while the cup is full | a phone holding tonight's venue code, or the desk |
| where they are | anywhere | in the hall, by construction |
| holds a place | no | no |
| can move up into | a **pending registration** (still has to check in), before doors only | the **event queue** directly (`op_admit`) |

- **Pre waiting list.** The public sign-up for a full cup writes a `prewait`
  entry instead of refusing. Before doors, a place that frees up (a drop, a
  raised limit) moves the head of this list up to an ordinary *pending*
  registration. That is still only an intent: it holds a place and must
  check in at the hall like everyone else, and `hold_until` (below) lapses it
  if it doesn't. Once doors open, the pre list **never moves up on its own**.
- **Live waiting list.** Only a phone with the venue code or the desk can
  join it. That covers somebody scanning the poster when the cup is full,
  and somebody on the pre list arriving. A pre-list entry that checks in
  becomes a live entry and **keeps its original place in line**, so signing
  up early still counts, but only once you are there. A walk-in joins
  behind them.
- **Moving up during doors and live** comes only from the live list, and goes
  straight through `op_admit`: an entrant at once, in the queue at the next
  tick.

*Model.* `Registration.status` gains `prewait` and `waitlist`. `cup_taken`
counts only `pending` and the pool, so neither list holds a place by
construction. Order is `created_seq`, and a pre entry that checks in keeps
its seq.

*Writing.* Every place that currently raises "full" writes to a list
instead:

- `_take_registration` (the public sign-up): `prewait`
- `_walk_in` and `op_checkin` (the phone in the hall): `waitlist`
- the desk's walk-in: `waitlist`, with an explicit *Trotzdem rein* that
  overrides the limit

*Moving up.* Derived, like the queue, on every tick next to
`dispatch.sync_pools`. While `cup_has_room(cup)` holds, the head of the right
list for the phase moves up. It writes a normal `registration_update`, so
undo and the Log keep working. Two seekers on a list together are one place
and move up together, the same rule `cup_taken` already uses.

*Open play specifically* (the doubles cup's format for now) takes people all
night, so places also free up mid-evening: a team going home moves the head
of the live list straight onto the wall.

*Freeing places held by no-shows.* A pending registration holds its place
until the cup's new **`hold_until`**. The default is the event's start time
plus 15 minutes, since open play has no draw start to anchor it. The desk also gets a button: *Nicht Erschienene freigeben*.
At that moment, still-pending entries become `lapsed`, which counts as no
place, and the waiting list moves up. This one setting is what makes the list
useful on the night.

*What people see.*

- Phone hero, live list: **Warteliste · 2.** with the line *Wir rufen euch,
  sobald ein Platz frei wird.*
- Site, pre list: *Ihr steht auf der Warteliste (Platz 3). Kommt trotzdem
  vorbei — wer da ist, rückt nach.*
- On promotion: a push or Telegram message, *Ihr seid drin — Doppel startet
  19:30*. This uses the planned-call pattern in `push.py` and `notify.py`, so
  it is sent once.
- The site shows *Voll — Warteliste offen* instead of *Voll belegt*.

*No dead end.* When the draw starts, anyone still on the list gets one
button: *Solange: Open play mitspielen?* It reuses "join a second cup"
(`_self_join`).

**Files:**

- `models.py`: `Registration.status`, `present`; `Cup.hold_until`
- `store.py`: `regs_for_cup` and the waitlist order
- `server.py`: the three refusal sites, `_print_page`, `op_checkin_info` (the
  preselected cup)
- `dispatch.py`: promotion in the tick
- `mobile.js`: the hero state and the `c` parameter
- `desk.js`: a waiting-list column with *Reinnehmen*
- `site.js`
- `board.js`: the strip

**Tests (`sim.py`):**

- A full cup puts a public sign-up on the pre list and a hall check-in on
  the live list.
- Before doors, a drop moves the pre list's head up to pending.
- After doors open, the pre list never moves up, and nothing reaches the
  queue without the venue code or the desk.
- A pre entry that checks in keeps its place ahead of a later walk-in.
- In open play, a team going home moves up the live list's head.
- Seekers on the list pair up.
- Raising `max_entrants` promotes.
- `hold_until` lapses no-shows and promotes in order.
- The pool never goes over the limit.
- Replay is deterministic.

---

## 2. Fordern: a challenge mechanism

*Fordern* here means **a challenge in open play**: "we want to play *them*
next". A ladder format (*Forderungsrangliste*) is out of scope for now.

### The challenge

The challenge is a log event, like everything else:

- `challenge_open {from_entrant, to_entrant, format_id}`
- `challenge_answer {id, yes}`
- Derived state: `open → accepted | declined | expired → played`

Limits:

- One open challenge per entrant, in either direction.
- No challenging the opponent you just played.
- An unanswered challenge expires after 10 minutes. Silence means no, so
  nobody is ambushed.
- A cup setting can make challenges *always accepted*, for a friendly night.

### In open play

*Pairing* (`OpenPlay.propose`, before `anchor_pair`): an accepted challenge
**fixes the opponent, never the place in the queue**. When either side
becomes the anchor and the other is free, that pair is seated.

- If the other side is on a table, the anchor plays a normal match and the
  challenge waits for the next turn. A challenge never idles a table and
  never lets anyone jump the line.
- The rematch penalty does not apply to an accepted challenge.

*Phone:*

- A *Fordern* button on each name in the cup's list. That is 1 tap.
- The other side gets a push: *Anna & Ben fordern euch* with **Annehmen** /
  **Nein**. That is 1 tap, or none.
- Telegram gets the same as inline buttons.

*Wall:* the running order tags that row *Forderung*.

**Tests:**

- An accepted challenge is seated within one turn of either side anchoring.
- It never seats ahead of a longer waiter who isn't involved.
- An expired challenge has no effect.
- Starvation bounds still hold.

---

## 3. Less phone per team

Ordered by how much phone time each step saves for the work it takes.

**3.1 Silence counts as yes.** Effort: S.

- For cups with *Own results* on, the new-event wizard defaults
  `score_auto_min` to **2 min**. The confirmation prompt still appears, but
  nobody has to answer it.
- Corrections keep needing both sides, as now.

**3.2 One-tap result.** Effort: M. Agreed for the doubles cup.

- Scoring gains `detail: "sets" | "points"`. With `sets`, the pad's first
  and only screen is the possible results, from the reporter's side: **2:0 ·
  2:1 · 1:2 · 0:2** for best of 3, or the five or six for best of 5.
  *Punkte nachtragen* stays as a small link.
- Points are stored only when they are given. With sets only, standings fall
  back from point difference to set difference (`formats._table`, Swiss
  tiers) and never invent points.

**Files:** `models.Scoring`, `formats.py` tiebreaks, the `mobile.js` pad,
the `telegram.py` pad, the console pad (it keeps points as an option).

**3.3 Result from the lock screen.** Effort: M.

- When a match has run about the median time, send one push: *Tisch 2 —
  wie ist's ausgegangen?* Tapping it opens `/live#report` **straight on the
  pad** for that match, with no navigating.
- On Android, Web Push `actions` add the buttons directly to the
  notification:
  - the confirm call gets *Stimmt*
  - the call to the table gets *Pause*

  The handlers go in `sw.js` `notificationclick`, which POSTs with the
  stored player key.
- iOS doesn't show buttons, but the tap still lands on the right screen.

**3.4 QR stickers on the tables.** Effort: M.

- `/print?mode=tables` prints one sticker per table, linking to
  `/t/<n>?v=<code>`.
- Scanning it opens the pad for **whatever match is on that table now**,
  with two big buttons: *Wir sind Anna & Ben* / *Wir sind Cem & Dana*.
- This works for a team that never checked in on a phone. One phone per
  table is enough, and the pick lands in the same claim path (`play.py`), so
  the other side still confirms or stays silent.

**3.5 One phone per team.** Effort: S. This is an audit, not a feature.

- In doubles, the phone that checks a pair in gets the key for the team.
  Calls go to every linked phone of the pair, and either one can report.
- Check that no path asks the partner's phone for anything.
- A `sim.py` test: a pair with one phone plays a whole evening.

**3.6 Measure it, so it stays low.** Effort: S.

- `sim.py` gets a **tap ledger**: in a simulated self-run evening, count the
  phone actions *required* per team per match. Assert the budget at the top:
  ≤ 1 to report, 0 to confirm, 0 to be called.
- A Playwright pass at 390 px counts taps from opening a notification to a
  result being sent.
- A change that adds a required tap fails the suite.

---

## Order

| phase | what | why first |
|---|---|---|
| 0 | 3.1 silence = yes, 1a doubles poster + cup preselect, 3.5 audit | small, and they help at the next event |
| 1 | 1b waiting list + `hold_until` | the doubles night needs it, and it touches the most code, so it goes in before anything builds on it |
| 2 | 3.2 one-tap result, 3.3 lock screen, 3.6 tap ledger | the biggest cut in phone time per match |
| 3 | 2 challenge in open play | builds on the queue and on 3.3's push actions |
| 4 | 3.4 table stickers | worth it once the rest is proven on a real night |

## Decisions

1. **Fordern** is a challenge in open play. No ladder format for now.
2. **Waiting list:** two lists. The pre list (from home) only ever moves up
   to *pending* and never into the event queue. The live list is only for
   phones holding the venue code and the desk, and it is the only way into
   the queue once doors are open.
3. **Formats:** every format change for now is in open play. The doubles cup
   runs as open play pairs.
4. **Sets only:** yes for the doubles cup. Set difference replaces point
   difference as the tiebreak.

## As built

Decided with the organiser while building:

- A lone seeker at the head of the live list keeps first place; a pair
  behind moves up past them when one place frees.
- A lapsed entry that turns up, and a team coming back after going home to
  a full cup, go to the back of the live list.
- Joining the live list settles who somebody is at the door, so the move up
  can reach their lock screen.
- In a sets-only cup, points never decide a tie, even where entered.
- *Pause* is on the get-ready call only; the table call has no button.
- Challenges: a per-cup switch, off by default; one active per entry (open
  or accepted); accepted ones do not lapse; the result reminder goes to both
  sides.

Decided in the build, within the plan:

- `Cup.hold_min` (minutes after the start) instead of a `hold_until` clock
  time, so it carries over to the next event; the default is 15. It counts
  from the doors when they opened after the start, and only cups with a
  limit lapse anybody.
- A sets-only result is stored as `[1,0]`/`[0,1]` per set (see
  `models.Scoring`), not as a new field.
- Either side may call off an accepted challenge.
- The Playwright tap count was run once (one tap from the notification to a
  sent result); the suite's own guard is the tap ledger in `sim_door.py`.

## Round 2: after the first self-run test night (30 Nov)

What the sandbox log showed: 6 teams on 3 tables went into instant
rematches on every table (E1 v E2 three times in a row); results were
entered in 28 seconds to escape them; pausing tables left E5 v E6 sitting
on a paused table for 36 minutes; the organiser's voids that cleaned it up
are the "removed from tables while seated"; one team played twice in a row
while others waited; one result was settled by the clock alone.

Decided, in this order of work:

**Fairness first**

1. **Instant rematch:** when a table frees and the only possible pairing is
   the two teams who just finished, the table waits up to ~6 minutes for
   another table to finish and mix the field; only then is the rematch
   seated. Setup warns when there are too many tables for the teams.
2. **Opponent choice:** a team that just finished is picked only when
   nobody who has been waiting is a reasonable opponent.
3. **Taking a table away** (pause or remove) with a match on it: the match
   finishes, then the table closes. The console gets an explicit *Put back
   now*, which sends both teams to the front of the line. Nobody is ever
   left on a paused table.
4. **A match the organiser voids:** both teams go to the front of the line.
5. **Break while called to a table:** reads *Pause nach diesem Spiel*. A
   separate *Ich muss jetzt weg* forces it: the table is given back, the
   opponent goes to the front of the line, and the leaver goes on a break.
6. **The clock prompts, never decides.** The automatic "nothing entered"
   drop goes. A long-running match asks both sides *Seid ihr fertig?*
   (Ergebnis / Wir spielen noch / Nicht gespielt); the team next in line can
   confirm *Tisch sieht leer aus*. One side's *Nicht gespielt* or *Ja, leer*
   frees the table (nothing counts).

**Results**

7. **Entering:** three steps — *Wer hat gewonnen?* (team names) → sets for
   the losers (0 / 1) → one check sentence + *Ja, eintragen*. Points stay a
   link. Telegram's entry follows the same steps.
8. **Confirming stays one tap** (page, lock screen *Stimmt*, Telegram).
9. **Silence still counts after 2 minutes** — trust the players — but the
   side recorded as losing must *see* it unmistakably (on the page and as a
   push) with an obvious *Stimmt nicht — wir haben gewonnen* to appeal.

**Then check-in and the phone** (mockups first)

10. After the QR scan: one screen that opens by itself — the cup, the
    name field(s), one big button; *schon da? Namen tippen* as a small link.
11. Phone clean-up: *How tonight works* only behind the ?, extra sections
    (Fordern, Auch spielen) folded into one area below the hero.

**Settled from the PR**

- Hold time: default *never*, switched on per cup.
- Either side may call off an accepted challenge.
- No day-before reminder for the pre list.
- Wall counts: shown as screenshots first, then decided.
