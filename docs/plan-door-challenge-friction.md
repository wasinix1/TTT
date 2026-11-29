# Plan: the door, the challenge, and less phone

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

**1b. The waiting list.** This is the real work, and it all follows existing
patterns.

*Model.* `Registration.status` gains `waitlist`. `cup_taken` already counts
only `pending` and the pool, so a waitlisted entry holds no place by
construction. Its order is `created_seq`.

*Writing.* Every place that currently raises "full" writes a `waitlist`
registration instead:

- `_take_registration` (the public sign-up)
- `_walk_in` (the phone in the hall)
- the desk's walk-in

The desk keeps an explicit *Trotzdem rein* that overrides the limit.

*Promotion.* This is derived, like the queue, and runs on every tick next to
`dispatch.sync_pools`. While `cup_has_room(cup)` holds, the head of the list
moves up. Promotion writes a normal `registration_update` event, so undo and
the Log keep working.

- **During doors and live, only people in the hall move up.** A waitlist
  entry made from a phone holding tonight's code carries `present: true`. A
  present entry is promoted straight through `op_admit`, so it becomes an
  entrant at once. Nobody at home takes a place from somebody standing in
  the hall.
- **Before doors**, promotion goes by order and produces an ordinary pending
  entry.
- Two seekers on the list together are one place and move up together, the
  same rule `cup_taken` already uses.

*Freeing places held by no-shows.* A pending registration holds its place
until the cup's new **`hold_until`**. The default is the draw's start time
minus 10 minutes. The desk also gets a button: *Nicht Erschienene freigeben*.
At that moment, still-pending entries become `lapsed`, which counts as no
place, and the waiting list moves up. This one setting is what makes the list
useful on the night.

*What people see.*

- Phone hero: **Warteliste · 2.** with the line *Wir rufen euch, sobald ein
  Platz frei wird.*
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

- A full cup puts the next entry on the list.
- A drop promotes the head of the list.
- A present entry is promoted ahead of one at home.
- Seekers on the list pair up.
- Raising `max_entrants` promotes.
- `hold_until` lapses no-shows and promotes in order.
- The pool never goes over the limit.
- Replay is deterministic.

---

## 2. Fordern: a challenge mechanism

*Fordern* can mean two different things in a table tennis club. The shared
core comes first, then the two shapes. **Shape A first**, because it sits on
open play's existing queue. Shape B is a new format.

### Shared core: the challenge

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

### Shape A: challenges in open play

"I want to play *them* next."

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

### Shape B: a challenge ladder (*Forderungsrangliste*) as a format

This is a fifth `KINDS` entry, `ladder`, and needs only `propose`,
`on_result` and `standings`.

- **Start order:** check-in order, or random. Never strength.
- **Standings** are the ladder itself.
- **`on_result`:** if the challenger wins, they take the defender's rung and
  everyone in between moves down one.
- **`propose` runs itself:** a free table takes the oldest accepted
  challenge. If there isn't one, it makes an **automatic challenge**: the
  longest waiter against the nearest free entrant 1 to `reach` (default 3)
  rungs above. A ladder night needs no taps at all, and choosing whom to
  challenge is an optional extra.
- **Later, if wanted:** the directory (`Person`) could carry a club ladder
  from one event to the next. Not in the first cut.

**Open question for you:** did you mean A (open play, "we want them next"),
B (a ladder night), or both? A takes about a third of the work of B.

---

## 3. Less phone per team

Ordered by how much phone time each step saves for the work it takes.

**3.1 Silence counts as yes.** Effort: S.

- For cups with *Own results* on, the new-event wizard defaults
  `score_auto_min` to **2 min**. The confirmation prompt still appears, but
  nobody has to answer it.
- Corrections keep needing both sides, as now.

**3.2 One-tap result.** Effort: M.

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
| 3 | 2 challenge, shape A | builds on the queue and on 3.3's push actions |
| 4 | 3.4 table stickers, 2 shape B ladder | worth it once the rest is proven on a real night |

## Open decisions

1. **Fordern:** A, B or both? (Section 2.)
2. **Waiting list:** promote only people in the hall once doors are open? This
   is recommended, and is what the plan assumes.
3. **Doubles cup:** is it a draw (groups or knockout) or open play pairs? A
   draw needs `hold_until`. Open play takes people all night, so its waiting
   list only matters while it is capped.
4. **Sets only:** acceptable for the doubles cup's standings, if set
   difference replaces point difference as the tiebreak?
