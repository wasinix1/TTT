# Table tennis console

Runs an evening on three tables: registration, pairing, dispatch, results,
standings and brackets, on any phone in the room.

```
python3 run.py
```

Python 3.10 or newer. No pip install, no build step, no internet. It prints
three URLs — hand out the referee one at the tables, keep the admin one.

## What it does

Formats:

- **Open play** — a queue. Fixed pairs, singles, or scramble doubles where
  partners get drawn each time. Pairs on strength with a tolerance that widens
  the longer you wait.
- **Groups** — snake-seeded round robin, optionally feeding a knockout that
  builds itself when the last group match finishes.
- **Knockout** — seeded single elimination, byes handled, optional third place.
- **Swiss** — Buchholz, in one of three shapes. *Paced* is the default for a
  new one: pair on demand the moment a table frees up, but only against
  someone who has played the same number of games, and stop at the round
  count. Tiers are strict: the only crossing is somebody left alone in theirs
  (an odd field, a late entry) playing up into the next one to catch up. Fast
  finishers can still get two games ahead of a slow match — holding everyone
  to one would be strict rounds. Within the same wins, a Swiss pairs on set
  difference, then point difference. *Strict rounds* is classic lockstep Swiss. *Free-running* pairs on
  demand with no round limit and ends when you cut it to a knockout. A Swiss
  set up before paced mode existed keeps running free — an event already
  under way does not change shape because the server was updated.

Any two can run at once and share the same tables. A knockout on tables 1 and
2 while everyone already eliminated keeps playing open queue on table 3.
Scheduled draws outrank open play for both tables and players, and anyone a
draw releases drops back into the queue they came from.

Roles are four URLs, no accounts:

| URL | Can |
|---|---|
| `/` | watch |
| `/r/<key>` | enter results, manage the queue |
| `/d/<key>` | the registration desk: check-in, walk-ins and the roster — no scores, draws or setup |
| `/a/<key>` | everything; `/a/<key>/desk` is the same desk for the admin |
| `/board` | the wall display |

## Sharing tables between cups

Group formats into **cups** and each gets its own tab, standings and bracket.
Two cups can share one set of tables, and the question is who gets the next
one free.

Not the cup that asked first — that is not a bias, it is starvation. Not an
equal share either, and this is the part that matters. A Swiss cup's demand
is bursty: it wants every table at once and then none while the last long
match of a round finishes. Hand that idle capacity to the smaller cup on an
equal share and the smaller cup reaches its knockout while the big one is
still in round one.

So the table goes to whichever cup is **furthest from finishing** — matches
left, times how long a match is actually taking tonight, over the tables it
already holds. A cup that gets ahead of schedule has less left to do, so it
starts losing every table it contests until the other catches up. Both
finish around the same time, which is the thing you actually wanted.

Paced Swiss attacks the same problem from the other end: with no round
barrier there is no burst to absorb.

Tables are **shared** or **split**, and that is read off the tables
themselves rather than stored as a mode — no table tagged with a cup means
shared, any table tagged means split, so the two can never disagree. Split
makes "which table" a real answer for a spectator, at the cost of a reserved
table standing idle when its own cup has nothing ready. It tells you when
that happens rather than quietly wasting it.

## When am I playing

`/board` is a wall display for that question, so people stop asking it. Who
is on which table now, then the running order with a rough time against each
name. No key, no controls.

It commits to **order** and never to a single **table**. Order is a promise
that can be kept: it is read from the same function the dispatcher seats
matches with, so what a spectator sees is what actually happens. Naming one
table in advance is what creates idle-table time — table 2 comes free but
the next match is "on table 3", so table 2 waits.

What it names instead is the set a match can land on, once per cup rather
than on every line: `Tables 1-3` for a cup with its own tables, `Any table`
for one drawing on the shared pool. Split the tables and "which table" has
an exact answer without anything being pinned to a number too early.

Times are measured, not guessed: the median of what matches have actually
taken tonight, divided by the tables serving that cup. They drift as the
evening speeds up or slows down. The next wave is flagged *get ready*
instead, which is what a tournament desk would call out anyway.

## How the pairing works

**With strength parked (now): tonight's results.** Open play pairs people
who are doing about as well as each other this evening, like a Swiss. It's
a format setting, *Balanced matchmaking*, on by default; off pairs purely
on wait time and rematches. Players only ever hear "balanced matches". The
form below stays inside the pairing, and the standings remain a plain
table of wins for whoever wants to be top of it.

How well somebody is doing is their *form*, from 0 to 1. It is mostly
matches won, pulled toward the middle while there are few of them, so
1–0 isn't unbeatable and nobody starts at the bottom. A little of it is
games won, so a 1–2 loss counts as closer than 0–2. Two people's forms
apart, times 5, is their distance, priced in the same units as the rematch
penalty and the waiting tolerance below. So a 1–0 and a 0–1 are just too
far apart for a first choice, and 3–0 against 0–3 only happens after a
long wait. Scramble doubles balances the two teams' average form, which
partners somebody on a run with somebody who isn't.

The first round or two are as good as random, because nobody has results
yet; after that the field sorts itself. On twelve players of mixed
ability over two tables, the average skill gap in the second half of the
evening drops from about 4.1 to about 3.0 (`sim.py`). Everything else
below — anchoring on the longest waiter, the widening tolerance, avoiding
rematches, never leaving a table idle — works as before, so nobody waits
all night for a close match.

**With strength on:** what follows.

Longest waiter anchors, then takes the best available opponent within a
strength tolerance. Not a global optimum: minimum-weight matching over the
whole queue will starve an outlier all evening because the optimum keeps
pairing everyone else.

Two knobs, both under Setup → Formats:

- **Strength gap** and **widen after** — the tolerance and how fast it grows.
  A "pass" is one match dispatched anywhere while you waited, so on three
  tables one turn of the room is about three passes.
- **Avoid rematches** — priced in strength points and counted against the
  tolerance, not just the ranking. That interaction is load-bearing: with a
  hard distance limit alone, the two weakest teams in a lopsided field sit
  permanently inside each other's tolerance, never get passed over, so the
  tolerance never widens and they play each other all night.

Measured on a deliberately nasty field (ten pairs at 9, 8.5, 8, 5, 5, 5, 5,
4.5, 2, 1 — two isolated outliers and a fat middle), 120 matches:

| Avoid rematches | Mean gap | Worst gap | Most repeats | Play spread |
|---|---|---|---|---|
| off | 0.44 | 3.0 | 21 | 20 |
| balanced *(default)* | 1.41 | 4.0 | 7 | 14 |
| strong | 1.90 | 4.5 | 5 | 12 |

Off gives perfect pairings and a boring evening. That is the whole tradeoff;
the default sits where it does on purpose.

Scramble doubles balances on `mean − λ·|difference|` rather than a sum,
because a 5 with a 1 plays below two 3s — the weak partner gets served at
until they crack. λ is `imbalance_lambda`, default 0.5.

If the tolerance leaves a table empty, the dispatcher goes round again
ignoring it. An idle table is worse than an imperfect pairing.

## Corrections

Every change is an event appended to `data/event.db`; the live state is a
replay of that log. Nothing is updated in place. A crashed laptop loses
nothing but the last request.

*Put back* on a table frees it and sends that match to the back of the
queue, so the table goes to whoever is next rather than to the same two
people again. A match put back always comes round again — when nothing else can
use the table (or, in a paced Swiss, nobody else is a fair opponent), that is
immediately, and the console says so instead of pretending. Nobody is put in
the queue by hand: everyone in a running cup who is not on a table and not
sitting out is waiting.

*Gone home* takes somebody out for good. Every match they still owed is
recorded as a walkover to whoever was waiting on them, which frees the table
they were standing at, lets the round close and lets the bracket resolve, and
they carry no place into the knockout. What they already played still counts
for the people they played — an opponent's evening should not change because
somebody else left. It is reversible.

A partner dropping out of a pair is a different thing, and the answer is to
type the substitute's name over theirs. Both halves of a pair are editable, on
a doubles night as much as anywhere, and the team name follows along unless
you gave it one of your own. The club directory is not rewritten underneath
you: the player is re-pointed at whoever the new name is, so nobody's stored
strength gets somebody else's identity.

*Sit out* is the lighter one — not this match, rather than not tonight. It now
holds a scheduled fixture rather than being quietly ignored by it, and the
board says which fixtures are waiting on whom.

Correcting a group or Swiss result after the cut re-draws the bracket around
whoever qualifies now — as long as nobody has played in it yet. Once a
knockout match is under way the draw is left alone and the console says the
two no longer agree, because tearing up a round people have already played is
worse than a wrong seed.

Hover any result and *Edit result* reopens the same pad it was entered on.
Saving a different score puts it right and re-resolves whatever it decided
in later rounds — a first-round score entered backwards fixes the bracket
under it. *Undo result* takes it back altogether and leaves the match to be
played again, taking the player it advanced back out of the next round with
it. Setup → Log still rewinds the whole evening to any point.

## Telegram

Optional, and nothing changes without it. Connect a bot under Setup → Links
→ Telegram (from @BotFather: `/newbot`, paste the token) and the players'
phones join in:

- **Two messages per match.** *Gleich bist du dran* when they are in the
  next wave, *Du bist dran — Tisch 2* when the table is theirs. Afterwards
  the table call turns into the result in place; nothing else is pushed.
- **One-tap entry.** The bot shows what is open with a button per cup.
  Somebody the door has linked before is entered as themselves in one tap.
- **Their own app.** *Mein Abend* beside the message box opens a page inside
  Telegram: *Tisch 2* in red when it is their turn, their place in the
  running order, their results and table, entering in one tap, a score pad.
  Signed by Telegram, so there is nothing to log in to.
- **A live card.** Where they are tonight — on a table, roughly when, sat
  out — kept current by editing, with *Pause* and *going home* one tap away.
- **Talking to the room.** Announce the event (the announcement carries the
  entry buttons), message tonight's players or one cup, and read and answer
  what players write back in Setup → Chat.
- **Players entering scores**, if you switch it on: one side types it, the
  other confirms, and only then is it written. Disagreements show up in Chat
  as a table that needs a referee. The same reports work from the web phone
  page — see below.

Identity is the part that matters. A Telegram account is attached to a
player only by something the door saw happen — confirming an entry made from
that account, or the player scanning the code on their row — never by name.
The server long-polls Telegram, so there is no webhook and nothing to open
on the server. All of it is in [docs/telegram.md](docs/telegram.md).

## A night nobody referees

Open play can run itself. Under Setup → Event → *Players on their own*,
one row per cup, people check themselves in from the phone page, take breaks and go home
from it, and enter their own scores. The other side confirms on their phone
or in Telegram, or, if you set a wait, the score counts once nobody has
contradicted it in that time. Somebody who never came to the table can be
flagged by whoever did, and the table moves on. The console and the wall
point out a report waiting for an answer, two that disagree, and a table
running so long its result was probably forgotten. Phones can turn on calls (Web
Push, written out in the standard library, nothing to install), and the
page and the wall tell players what to do at each step. It is trust, not proof,
the same as giving the desk a name. All of it is in
[docs/self-run.md](docs/self-run.md).

## Hosting

One small server, one permanent URL, HTTPS handled for you.

```
scp -r . root@your-server:/opt/tt-console
ssh root@your-server 'cd /opt/tt-console && deploy/install.sh'
```

That installs Caddy, creates a service user, wires up systemd and gets a TLS
certificate. About €4/month for the box and €10/year for the domain.

- Set your address in `deploy/domains.conf` and point an A record at the
  server's IP before running it.
- Your keys land in `/var/lib/tt-console/keys.json`.
- Ship changes later with `deploy/update.sh root@your-server`. The event log
  lives in `/var/lib` and is never touched by a deploy.

### Changing the address

The address lives in one file, `deploy/domains.conf`, and nowhere in the app:
pages, print sheets and QR codes use whatever address they were opened from.

1. Add a DNS A record for the new name pointing at the server. Keep the old
   record.
2. In `domains.conf`, set `PRIMARY` to the new name and put the old one in
   `ALIASES`, so both serve the app while old posters are still around.
3. `deploy/update.sh root@your-server`. This rebuilds the Caddyfile, checks it
   with `caddy validate` (the live file is untouched if it fails), reloads
   Caddy, and Caddy fetches the certificate for the new name.
4. Open Setup → Access on the new address and reprint the poster.
5. Later, move the old name from `ALIASES` to `REDIRECTS` and deploy again. It
   then forwards to the new address, keeping the path, so old referee and
   admin links still land in the right place. Delete it once nobody uses it.

Don't edit `/etc/caddy/Caddyfile` on the server; the next deploy rebuilds it.

Because the URL is permanent, Setup → Access has a printable poster with a QR
code for the spectator link. Print it once and it works for every future
event. That page needs `segno` (`pip install segno`); without it you get the
URL and no QR.

The referee link is now on the public internet. Anyone holding it can enter
results, which is fine within a club, but don't put it on the poster.

## Live updates

The server pushes a version number over server-sent events the moment
anything changes, and clients refetch state only when it moves. A referee
saving a score lands on every other screen in about 130 ms rather than up to
two seconds later. Plain polling stays on underneath as a fallback for
networks that block SSE.

State is cached per version and served with an ETag, so unchanged polls cost
a 304 with an empty body. For forty phones over a half-hour session that is
roughly 8 MB of traffic instead of 350 MB.

If you put anything other than Caddy in front of it, server-sent events must
not be buffered or updates arrive in batches. `deploy/Caddyfile` sets
`flush_interval -1` on `/api/stream` for exactly this reason.

**Strength is parked for now.** It is still stored, but the console hides it
(`SHOW_STRENGTH` in `tt/static/app.js`) and nothing pairs, seeds or draws on it
(`USE_STRENGTH` in `tt/formats.py`): open play pairs on wait time, rematches
and — Swiss-like — how people are doing tonight (below),
groups, knockouts and Swiss round one are drawn at random. Flip both to bring it
back. The strength sections of this README describe it as it works when on.

Strength is your estimate on a 1–10 scale, editable mid-event. Resist bolting
Elo onto it: with six or eight games each, a K-factor big enough to move the
needle is also big enough to be noise. Nudge two or three numbers by eye after
the first round instead.

## Seeing what it looks like an hour in

Everything the console does interestingly, it does mid-tournament: standings
that mean something, a bracket half full, three matches running with a queue
behind them and a time against each name. Getting there to look at it used to
mean forty results typed in by hand.

**Setup → More → Sim** copies the shape of tonight — the cups, the draws, the
tables, the scoring — into a second store, puts a made-up field in it, plays
it a few rounds in and hands you a tab. The copy takes the setup and none of
the people: no real name is ever in a simulated draw, and no simulated name
ever reaches the club directory.

The sandbox is a second `App` on its own sqlite file in a temp directory, and
a request reaches it only by carrying `sim=1` — on every single request, so
it is not a mode a tab can be left in or a header that can go stale. Ask for a
sandbox that is not there and you get a 404, never a quiet fall back to the
real event, because a tab that thinks it is simulating while entering real
results is the one failure here worth designing against. Add `?sim=1` to the
admin, referee or `/board` URL to point any screen at it. It is stopped from
the same place, and goes anyway at the next restart.

It plays with a fake clock. Match durations are not decoration: the board's
"when am I playing" is the median of what matches have actually taken, so an
evening simulated in a tenth of a second would answer that question with
nonsense. The sandbox runs its clock at a plausible pace and then slides the
whole log back so the last result lands now, which puts every elapsed time and
every estimate where it would be an hour into a real night.

Rounds is where to stop, and it means rounds of games rather than matches: a
free-running Swiss numbers every match it creates, so what holds across all
four formats is games played, and a bracket — where half the field is knocked
out every round and the median stops moving — is counted its own way. It stops
with matches still live on the tables, because a console with three matches
running is the thing being looked at.

### Live sim — a sandbox played for real

**Setup → More → Live sim** is the other half: nobody made up and nothing
played for you. A training night, or open play tried out on the club before
it goes near an event. Start it empty (or with tonight's cups and tables and
nobody in them), open its console, set up a cup, switch on self check-in, and
people join from their phones and play real matches on real tables.

It has **links of its own** — admin, referee, door, phone page and wall, all
carrying `?sim=live` and its own keys. Its keys are nobody on the night and
the night's keys are nobody in it, so a referee link handed round at training
cannot touch tonight's registrations, roster, directory or results, and the
other way round. A phone that picks a name in there keeps it apart from the
name it uses on the night.

Unlike the preview sim it lasts: it lives in `data/live-sim/`, survives a
restart or an update, and the sweeper looks after it like the real event (an
unentered open-play match dropped, an unanswered score settled). Stopping it
deletes it and its links stop working. Telegram and pushes never run in it.

## Layout

```
tt/models.py     dataclasses
tt/store.py      event log, replay, derived state
tt/formats.py    the four formats behind one interface
tt/dispatch.py   tables, and which cup gets the next one
tt/board.py      who plays next, and roughly when
tt/server.py     HTTP, roles, JSON state
tt/simulate.py   the sandbox: a copy of tonight with nobody real in it
tt/static/       the client
sim.py           plays full events through every format
```

`python3 sim.py` runs the lot: starvation, rematch bounds, byes, bracket
byes, Swiss byes scoring a point, two formats sharing tables, replay
determinism, correcting a result mid-bracket, fair table share between cups,
a small draw not outrunning a big one, paced Swiss only pairing equal
games played, somebody walking out mid-match, one person entered
in two cups never being called to two tables at once, and a corrected group
score redrawing a bracket nobody has played in yet, and the sandbox copying
the shape of an event without any of its people while the live log does not
move.

A paced Swiss can only bring a field out even when entrants times rounds is
even, because every match is worth two games played. Nine people over five
rounds leaves one of them a game short and no knockout; nine over four is
fine. The console says so when you set it up rather than when it bites, and
offers the cut if it happens anyway. Strict rounds hands out a bye instead
and has no such constraint.

Adding a format means implementing `propose`, `on_result` and `standings`,
then adding it to `KINDS`. The dispatcher does not need to know it exists.
`propose` must not change anything — it is asked speculatively, and only one
answer per pass is committed.
