# A night nobody referees

Open play on three tables, with nobody at the desk and nobody walking round
with a score pad. People turn up, get in the line from their phone, see on
the wall and on their phone when they are on, enter the result themselves,
and take a break or go home without asking anyone. The organiser is playing
too.

It is made for open play, but each part is a cup setting, so a group stage
can let its players enter results while the desk still checks them in.

## Switching it on

Setup → Event → **Players on their own** has one row per cup, so the
doubles can run themselves while the singles have a desk:

| Cup | Check in | Own results | Unanswered |
|---|---|---|---|
| Open play | ✓ | ✓ | after 3 min |
| Singles cup | | | waits |

- **Check in.** While the doors are open, a phone holding tonight's code
  (below) is offered *Check in* next to *Tap your name* for this cup, until
  its draw starts. Open play takes people all night. It is also what makes
  *Break* and *Going home* the players' own: in a cup the desk checks in,
  those stay with the desk.
- **Own results.** Players enter their own scores, from the web page or
  Telegram.
- **Unanswered.** *Waits* means one side's word waits for the other side,
  however long that takes. With a time set, a result nobody contradicts is
  written once the time is up, so a table never stays blocked by somebody
  without a phone.
- **Nothing entered and running long.** The clock never decides (round
  2): no match is dropped by itself. Once a match has run long
  (`board.overdue_after`, twice the evening's match time, at least ten
  minutes more) with nothing entered, its players' phones ask *Seid ihr
  fertig?* — *Ergebnis eintragen*, *Wir spielen noch* (asks again in ten
  minutes), or *Nicht gespielt* (asked once more; one side is enough; it
  never counts, both are back in the line). The entry first in line sees
  *Tisch 3 sieht leer aus?* and may free that table (asked once more): for
  players who finished and walked off. A result waiting for an answer is
  never touched. (`void_after_min` is still stored on old cups, unused.)

The settings live on the cup (`Cup.self_checkin`, `player_scores`,
`score_auto_min`), so they carry over with the cup to the next event, and
the new-event wizard keeps them. This table is the only place they are set.
An event from before had one switch for the whole evening: on the first
start it is copied onto every cup that never said, and the event's own goes
back to off (`App._rules_onto_cups`). A draw outside any cup still goes by
the event's.

## The poster in the hall

What stands in for the door seeing somebody is a code: Links → **Poster for
the hall** prints a QR code to `/checkin?v=<code>`, and the desk has the same
poster under the directory link. The code is an HMAC of the event id under
the admin key, so it is fixed for the evening, never stored, and different
for every event; it is only in the admin's and the door's payloads.

`/checkin` forwards to the phone page, which keeps the code for the evening
and takes it out of the address. With it, a phone can check in and pick a
name to act as. Without it, the page only shows the tables, and on a night
players run themselves it says to scan the code in the hall. The wall shows
the same QR code when it was opened from Links (the console adds the door
key, `/board?d=…`); opened bare, its strip says to scan the code at the
entrance.

## Who a phone is

Trust, the same as the desk, but only in the hall: a phone holding tonight's
code either picks a name off tonight's list or checks itself in, and the
server hands it a key for that person. No key is handed out on a night where
no cup lets players act. The key is the person's id plus an HMAC signed with the `player`
secret in `keys.json`. Nothing is stored. The same person always gets the
same key, on any phone, and it survives a restart and the next event. A key
that wasn't signed here is turned away.

The key doesn't prove who you are. Anybody can pick anybody's name, just as
anybody can tell the desk any name. What it does is keep the two sides of a
score separate: a report and its confirmation have to come from opposite
sides of the table. Every change a phone makes is logged as `phone`.

## The line

- **Checking in.** Three ways in, all through the door's own `admit`, so it
  is exactly what the desk would have made. The screen asks for the name
  first (*Wie heißt du?*), because most people coming in signed up ahead;
  on an evening nobody signed up for it opens straight on the walk-in form:
  - an entry this phone made at home: one tap (the landing page saved it);
  - an entry made ahead elsewhere, in any cup: it turns up once you type the
    first two letters of a first or last name (`checkin_find`). The list of
    who signed up is never sent whole, and what comes back is the public
    short name — first names, and only as much of a surname as tells two of
    a first name apart (`Store.shorten`, the rule of `Store.labels`);
  - a walk-in, after *Nicht angemeldet? Spontan mitspielen*: the cup, then
    first and last name, as on the form at home, and for a doubles cup the
    partner's too, or *looking for a partner*, who waits until the next one
    checks in alone.

  Who somebody is follows `docs/player-identity.md`. When only the desk can
  tell — a surname a typo away from somebody's here — the phone is sent to
  the desk, where their entry is waiting.
- **Break / I'm back.** A break takes you out of the line, and coming back
  puts you at the end of it. The button is there straight after a result as
  well, which is when most people want it.
- **Going home.** Signs you out. Anything you still owed goes as a walkover.
- **The other side never came.** Three minutes after a match is called,
  either side can say so. The match is scrapped, and whoever didn't come is
  put on a break, so they aren't called again until they say they're back.
  The one who waited goes back in the line, and the table goes to the next
  match.

## Scores

A report is a claim (`claim_open` in the event log) and writes nothing until
it is settled:

| what happens | result |
|---|---|
| the other side taps *Right*, or reports the same score | written (`how: agreed`) |
| the other side taps *Not right*, or reports a different one | nothing; both are asked to enter it again |
| the wait runs out with no answer | written (`how: timed`) |
| the reporter takes it back | nothing |
| anyone enters it on the console | the console wins; the report is dropped |

Telegram and the web page share these reports. A score typed in the bot can
be confirmed on a web phone, and the other way round. The bot's *Stimmt
das?* message is now planned like table calls are (`tt/notify.py`), so it
turns into the answer wherever the answer came from.

The console shows each table's state: *X reported 11:7 11:5 — counts at
21:40*, with an *Accept* button, or *the players' scores don't match*. If a
match runs far longer than matches take tonight (twice the median, and at
least ten minutes over), it shows *Running long — finished with nobody
entering it?*, and when it will be dropped if the cup drops it. On a night
players enter their own scores, the wall says *Ergebnis eintragen!* on that
table too.

## Scramble doubles on the board

The board now shows scramble's next match as its two teams of two. The
numbers on phones count four people to a match, not two, so *2 before
yours* is true for scramble as well as for singles and pairs.

## Correcting a result

Got the score the wrong way round? For 30 minutes after a match, the phone
offers *Wrong result against Ben?* under the main display. It opens the
score pad with what was entered already filled in. A correction is a report
like any other, but on a finished match:

- The other side is asked on their phone, or in Telegram, or by a push
  call. They see what was entered next to what it would become.
- Confirmed, the result is rewritten, and anything it decided further on is
  re-resolved, as when the console corrects a result. The log marks it
  `how: corrected`.
- **It never counts on the wait alone,** whatever the cup's setting. A
  result both sides agreed isn't changed on one side's word.
- Two corrections that disagree change nothing. The console lists open and
  disputed corrections above Results, with **Accept** and **Dismiss**;
  entering the result there settles it too.
- Only your latest result can be corrected, only in a cup where players
  enter their own scores, and only for 30 minutes. After that it's the
  organisers' to change.

## Calls on a locked phone: Web Push

Once the phone page knows who you are, it offers **Turn on calls**. The
phone then gets the same calls the bot sends: *Get ready* when you're in
the next wave, *Table 2 — you're on* when the table is yours, and *Ana
reported a result — is that right?* when the other side reported a score.
A newer call replaces the older one on the lock screen.

- `tt/webpush.py` is Web Push in the standard library: P-256 ECDSA and
  ECDH, HKDF-SHA256 and AES-128-GCM, written out. It reproduces the RFC 8291
  test vector byte for byte (in `sim.py`), and its VAPID signatures verify
  with Node's own crypto.
- `tt/push.py` plans calls from the state the way `tt/notify.py` does for
  Telegram: each call has a key, and a key is sent once. A restart, a replay
  or a rewind sends nothing twice. Subscriptions and sent keys are in
  `push.db`, and the server's VAPID key is generated there on first start.
- Only the push services browsers actually use (Google, Mozilla, Apple,
  Microsoft) are accepted as endpoints. A subscription is something a phone
  hands in, and the server shouldn't post wherever it's told to.
- `static/sw.js` is the service worker. It only shows pushes and caches
  nothing.
- **iPhone:** iOS only allows pushes for a page added to the home screen, so
  there the page says *Share → Add to Home Screen*. It ships a manifest and
  an icon for that.
- **HTTPS only.** Push works on the deployed server, and on `localhost`, but
  not over plain `http://` on the hall LAN.

## Players know what to do without asking

- **One line under the big number** says what to do right now: in the
  line, *step away? tap Break*; called, *head over now*; on a table, *after
  the match one of you enters the result* (or, where the desk scores,
  *report the result to the ref or the desk right away*); on a break, *tap
  I'm back*.
- **How tonight works:** a few lines, only the ones that apply to the cups
  you're in, shown when someone first opens the page, and any time from the
  `?` at the top right or the link at the bottom. Each line is a bold
  headline with a smaller detail under it, grouped into getting a match,
  after the match, and if something comes up. It comes back by itself once if a new line turns up
  during the evening (say, you join a cup where players enter results).
- **The wall** shows a dark strip along the bottom whenever a cup on it lets
  players check in or enter results: scan the code, tap Break when you step
  away (where players check themselves in), enter your result after the
  match (where they enter results). The QR code (if `segno` is installed) is
  the poster's, when the wall was opened from Links.

## Round 2 on the phone

- **Spielmodus** opens over the page, the rest blurred, the first time
  someone opens it at an evening: the three or four things that count
  (called on the wall and here; one side enters the result, the other
  confirms; Pause; *Fordern* where the cup takes challenges). *Verstanden*
  sits under the text and takes a tap after four seconds. It closes by
  itself once they have been called and it has been up five minutes.
- **Results:** *gewonnen / gewinnt* green and *verloren / verliert* red in
  the headline of every card that asks to confirm or correct a result.
- **At the table** (cups where players take their own breaks): *Pause nach
  diesem Spiel* keeps the match going and starts the break once it is over;
  *Doch nicht* takes it back. *Wir müssen jetzt weg* asks once more, then
  calls the match off (it never counts), puts the other side first in
  line and the leavers on a break. Not once a result has been entered:
  that is confirmed or corrected first.
- **Removing a table** with a match on it lets that match finish: the
  console tile, the setup list and the wall say *last match here*, and the
  table goes as soon as the result is in.

## Breaks while somebody waits (round 2)

A cup that is full, with somebody in the hall on its waiting list: a break
is ten minutes at most, counted from the later of the break and somebody
joining the list (a break asked for at a table starts when that match is
over). Tapping *Pause* then asks first, with how long until they are up —
a short absence usually fits, and without a break they keep their place.
On a break the phone says until when; the last two minutes it turns red
and a push comes, with *Wieder da* on it. Then the place goes to the head
of the waiting list; the team keeps its results, the phone says why, and
*Wieder da* puts it at the back of the list. With nobody waiting, a break
is as long as it likes.

## Open play: cut to a knockout

*Cut to K.O. …* (Live, above the standings; Setup, on the draw) opens the
cut: how many teams go through (by wins, then fewer losses, sets,
points — the table as it stands, with a tie on the line said out loud),
and what the others do: *free play* on tables the knockout does not need
(counting for nothing) or *done for the night*. *Cut now*: nobody new is
paired; the matches on the tables finish and count; then the bracket is
drawn and seeded from the final table. Challenges end at the cut. The
wall names the rounds (*Halbfinale*, *Finale*) and puts free play under
*Freies Spiel · zählt nicht*; the phones of those not in it say so.

## Fair turns (round 2)

- **No instant rematch.** Two teams who just played each other are not
  seated against each other again for 6 minutes (`rematch_hold_min` on the
  draw). Another table usually finishes in that time and the field mixes;
  if not, they are seated after the hold. The console warns when a cup has
  so few teams for its tables (teams ≤ 2 × tables) that this will happen
  often.
- **Waiting teams first.** A team that just finished is picked as an
  opponent only when no team that has been waiting is about as good a
  match (`waited_margin`, 0.5). On simulated evenings this keeps pairings
  as even as before and cuts "playing again straight away while others
  wait" from about 18 times an evening to about 3.
- **Taken off by the organisers = first in line.** A match the console
  voids or puts back puts both teams at the front of the line. After
  *Opponent not here?*, only the side that waited at the table goes first.
- **Hold time** for entries from home is now *never* unless the cup says.

## A cup's own poster

Links and the desk also print one poster per cup that players check into
(*Poster: Doppel*): portrait A4, the cup's name, a big QR code and three
steps. Its code is `/checkin?v=<code>&c=<cup>`, which opens the phone page
straight on that cup's check-in form. Once the doors are open, the wall's
strip adds how full each such cup with a limit is: *Doppel: 14 von 16 ·
Warteliste 2*.

## Waiting lists

A cup with a limit no longer turns anybody away. There are two lists, and
neither holds a place:

| | pre list (`prewait`) | live list (`waitlist`) |
|---|---|---|
| written by | the sign-up from home or Telegram, while the cup is full | a phone holding tonight's code, or the desk |
| moves up into | an ordinary entry, still to check in — **before the doors only** | the cup itself, at once — **the only way in once the doors are open** |

- Order is who was put at the back of the list first. Somebody on the pre
  list who checks in at the hall keeps their place on the live list; a
  walk-in goes behind them.
- Moving up is worked out after every action and every few seconds, like
  the queue, and writes ordinary events, so undo and the log work.
- Somebody looking for a partner holds no place until matched: two of them
  are one team and share one, and one left on their own — their match
  dropped out — is looking again and frees it. So a lone one is never on a
  list for a place; the second, who would make a team that needs one, is,
  and they move up together. While a lone one waits, pairs behind move past.
- **Hold time.** An entry from home holds its place until 15 minutes after
  the start (or after the doors, if they opened later); Setup → Players on
  their own has it per cup, with *never*. After that, entries nobody checked
  in lapse and the live list takes their places. A lapsed entry that turns
  up goes on the back of the live list. Only cups with a limit lapse
  anybody. The desk's *Nicht Erschienene freigeben* does the same at once.
- **Going home and coming back** to a cup that filled meanwhile is the back
  of the live list, with the entry you had.
- Who somebody on the live list is gets settled when they join it, at the
  door, so their phone holds a key, can turn on calls, and hears *Ihr seid
  drin* (push or Telegram) when they move up. When only the desk can say
  who is who, the entry waits for the desk.
- The desk shows the live list with *Reinnehmen* (in now, over the limit),
  the pre list, and offers a walk-in to a full cup *Put on the waiting list*
  or *Trotzdem rein*.

## One tap to report

A format can ask for **sets only** (Setup → the format → Results). The score
pad is then the possible results, your sets first — *2:0 · 2:1 · 1:2 · 0:2*
for best of 3 — one tap each, with *Punkte nachtragen* a link away. Telegram's
table call carries the same buttons, and a typed *2:1* counts. The console
has them on the table card.

A result like that is stored as one `[1, 0]` or `[0, 1]` per set. No real
game ends 1:0, so it is unmistakable (`models.is_sets`), and the winner, set
difference and the two sides agreeing work exactly as for points. Standings
in a sets cup never use points, even where somebody entered them.

A new cup whose players enter results waits **2 minutes** for an answer
before a result counts (the wizard, and switching *Own results* on, start
there unless the cup already said).

## From the lock screen

- Once a match has run about as long as matches take tonight, both sides
  get one push: *Tisch 2 — wie ist's ausgegangen?* It opens the page
  straight on the score pad.
- On Android, the other side's result carries **Stimmt**, *Gleich bist du
  dran* carries **Pause**, and a challenge carries **Annehmen / Nein**. The
  service worker sends them with the phone's own key, which travels in the
  push (encrypted to that phone). iPhones show no buttons; the tap opens the
  page.

## Fordern

In an open-play cup (pairs or singles) that switches it on (Setup → Players
on their own), one entry may challenge another to be its next opponent:

- On the phone, the *Fordern* button opens the same picker the referee has:
  you on the left, the opponent's slot on the right, a search line (any
  first or last name), and every entry of the cup in a grid. Those you
  can't pick stay in place, greyed, with why: *hat schon eine Forderung*,
  *spielt gerade gegen euch*, *gerade gegen euch gespielt*. One button at
  the bottom sends it. The other
  side is asked on their phone, as a push with *Annehmen / Nein*, or in
  Telegram. Ten minutes without an answer is a no. *Always accepted* skips
  the question.
- An accepted challenge is one place in the line: the place of whichever
  of the two is further back. It is one row on the wall and on both phones
  ("A fordert B"), neither side is paired with anybody else meanwhile, and
  it is played when that place is at the front. Nobody else is overtaken:
  whoever is ahead of that place stays ahead on the wall and the phones
  too, with *Gegen: noch offen* if nobody free is left to pair them with
  yet — the teams coming off the next table will be.
- The pairing shown as next is a promise. Neither of its two sides can be
  challenged (*ist als Nächstes dran*), nor challenge anybody, until it is
  played; a challenge sent earlier cannot be accepted once one side is up
  next. The phone, the referee and the server all read it from the board
  (`App._shown_next`).
  With one side still on a table, the other's row waits for them (*nach
  dem laufenden Spiel*); with one side on a break, nobody is held.
- One challenge per entry at a time, either way round; not the opponent you
  are playing right now, nor the one you just played. The challenger can call off an open one, either side an
  accepted one. Going home ends it. The wall marks it *fordert* / *Forderung*.
- Teams who would rather not use their phones can ask the referee: the
  referee screen (and the admin console, under Up next) has a *Fordern*
  fold. Tap who challenges, then whom; it goes in accepted, since both are
  standing there. A challenge asked on a phone and not yet answered can be
  accepted there for them (*They agree*), and any waiting one called off.
  The same rules apply: one per team, not the opponent on the table with
  them now or just played.

## What it does not do

- **Checking in to a draw that has started.** A cup can allow checking in,
  but somebody arriving after a bracket is drawn lands on its roster, not in
  the bracket, just as they would at the desk.
