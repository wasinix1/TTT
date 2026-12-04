/* TTT mobile — the phone page for players and the people watching them.

   One page, two shells, one set of renderers:

   web   /         (doors, live)  role public. Reads /api/state. "Playing
                                  tonight?" picks a name once (or checks in,
                                  when the evening lets players do that);
                                  this phone remembers it (localStorage) with
                                  the key the server gave it for that name,
                                  and works out where that person is from the
                                  same board the wall shows. With the key it
                                  can act through /api/player (tt/play.py):
                                  pause, go home, report and confirm scores,
                                  say the other side never came.
   tg    /tg       (every phase)  the Telegram Mini App. Who is asking is
                                  whatever Telegram signed (/api/me, see
                                  tt/me.py); the room comes from the same
                                  public /api/state. Can act: pause, go home,
                                  report a score, confirm one, message the
                                  organisers, register before the night.

   The top of the page is one person's evening (the Focus hero): a painted
   table, out of focus while you wait (blur is distance), sharp when you are
   on it, behind one big word or number. Below it is the room: the tables,
   who plays next, the standings, the results, filtered by cup.

   Everything here is a function of data the server already sends. Where the
   page needs a field the server does not send yet, the name is marked
   PROPOSED and there is a fallback; docs/mobile-redesign.md lists them.

   Nothing in the room is red unless it is you. */

(function () {
'use strict';

let SHELL = document.documentElement.dataset.shell === 'tg' ? 'tg' : 'web';
const tg = window.Telegram && window.Telegram.WebApp;
const INIT = (tg && tg.initData)
  || new URLSearchParams(location.hash.slice(1)).get('tgWebAppData') || '';

const $ = id => document.getElementById(id);
const esc = s => String(s ?? '').replace(/[&<>"']/g, c =>
  ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const reduced = () => matchMedia('(prefers-reduced-motion: reduce)').matches;

/* ------------------------------------------------------------ words

   The public console has always been English and the Mini App German; that
   stays the default (web → en, tg → de). Every string the page shows is
   here, so a later per-event language is one switch. */

const ord = n => n + (['th', 'st', 'nd', 'rd'][(n % 100 - 20) % 10] || ['th', 'st', 'nd', 'rd'][n % 100] || 'th');
const plural = (n, one, many) => n === 1 ? one : many;

const STR = {
  en: {
    tables: r => !r ? 'No table' : /^\d+$/.test(String(r)) ? 'Table ' + r : 'Tables ' + r, table1: n => 'Table ' + n, allTables: 'All tables',
    // hero
    ahead: n => plural(n, 'match before yours', 'matches before yours'),
    nextWord: 'Next', nextM: 'first free table is yours', stayClose: 'Stay close',
    yourTable: 'Your table', since: t => 'Since ' + t, bestOf: (b, p) => `Best of ${b} to ${p}`,
    with: names => 'with ' + names,
    against: 'Against', nextAgainst: 'Next against', played: 'Played', open: 'to be drawn',
    toBeDrawn: 'drawn when a table comes free',
    won: 'You won', lost: 'You lost',
    nowRank: (r, g) => `Now ${ord(r)}${g ? ' in ' + g : ''}`, upFrom: r => `up from ${ord(r)}`, downFrom: r => `down from ${ord(r)}`,
    stillRank: (r, g) => `Still ${ord(r)}${g ? ' in ' + g : ''}`,
    record: (w, l) => `${w}–${l} so far`, recordWord: 'So far',
    laterWord: 'Later', laterM: 'No match for you right now', laterF: 'Your next one is not drawn yet',
    pauseWord: 'Break', pauseM: 'You won’t be called', pauseF: 'Tell the desk when you’re back', pauseFtg: 'until you’re back',
    goneWord: 'Home', goneM: 'Signed out for tonight', goneF: 'Your open matches went to your opponents',
    soonWord: 'Soon', soonM: 'Starting soon', soonF: 'This page moves when you do',
    inWord: 'In', inM: 'You’re in', inF: 'Your draw is still to come',
    inCup: 'In',
    almostWord: 'Almost', almostM: 'You’re on the list', almostF: c => `${c} · we confirm you at the door`,
    // the waiting lists (docs/plan-door-challenge-friction.md 1b)
    wlM: 'Waiting list', wlF: 'We’ll call you as soon as a place comes free.',
    wlDesk: 'Please see the desk — they need to check who is who.',
    wlClosed: 'The draw has started without you — play open play meanwhile?', wlClosedWord: 'Drawn',
    partnerWord: 'Partner', partnerM: 'Looking for a partner', partnerF: 'You’ll play with the next one who checks in alone.',
    unwait: 'Leave the waiting list', unwaitQ: 'Leave the waiting list? Your place in it goes.',
    listTag: n => 'Waiting list · ' + n, prewaitNote: 'Full — come anyway: whoever is here moves up.',
    notinWord: 'Not in', notinM: 'You’re not entered tonight', notinF: 'Tell the door if you’d like to play',
    tonight: 'Tonight', thanksWord: 'Thanks', thanksM: 'Thanks for playing',
    daysTo: n => plural(n, 'day to go', 'days to go'), hoursTo: n => plural(n, 'hour to go', 'hours to go'), minsTo: n => plural(n, 'minute to go', 'minutes to go'),
    entered: 'Entered', nothingYet: 'nothing yet',
    notYou: 'Not you?',
    nowAt: t => 'now at ' + t, onDeck: 'next', aheadShort: n => n + ' before yours', paused: 'break', gone: 'gone home', inDraw: 'in the draw',
    // web way in
    pillQ: 'Playing tonight?', pillA: 'Tap your name →', pillCi: 'Check in →', pillOn: t => t + ' →',
    whoH: 'Who are you?', whoP: 'Pick your name once. This phone remembers it for the evening.', find: 'Search your name',
    noName: 'No one by that name tonight.',
    pairWith: n => 'with ' + n,
    // room
    everyone: 'Everyone', onTables: 'On the tables', upNext: 'Up next', standings: 'Standings', results: 'Results',
    playing: n => n + ' playing', freeN: n => n + ' free', pausedN: n => n + ' on break',
    free: 'free', tablePaused: 'break', finishing: c => `finishing a ${c} match`, otherCup: 'another cup',
    toPlay: n => n + ' to play', waitingN: n => n + ' waiting', playedN: n => n + ' played',
    getReady: 'Get ready', nextChip: 'next', putBack: 'put back', waitsMatch: 'waiting for a match',
    more: n => `${n} more`, andMore: n => `and ${n} more after that`, nothingQueued: 'Nothing queued.',
    yourCup: 'you play here',
    goThrough: n => `Top ${n} go through`, winsTonight: 'Standings', youAre: r => `You’re ${ord(r)}`, leads: n => n + ' leads',
    colW: 'W', colL: 'L', colBh: 'Bh', colDiff: '±',
    knockout: 'Knockout', champion: 'Winner', tbd: 'to be decided', liveAt: n => 'table ' + n,
    beat: n => 'beat ' + n, walkover: 'walkover', bye: 'bye',
    findP: 'Find a player', showAll: n => `Show all ${n}`, showLess: 'Show fewer', noResult: 'No result with that name.', nothingPlayed: 'Nothing played yet.',
    noTables: 'No tables yet.',
    // telegram
    report: 'Enter result', reported: (s, o) => `Reported ${s} — ${o} still has to confirm`, withdraw: 'Take it back',
    tgOffer: 'We’ll message you on Telegram when you’re up and when your table is free.', tgGo: 'Table calls on Telegram',
    claimBy: b => `${b} reported a result`, claimQ: (w, a, b) => `${w ? 'You win' : 'You lose'} ${a}:${b} — right?`,
    yes: 'Right', no: 'Not right',
    paAfter: 'Break after this match', paAfterOn: () => 'Your break starts after this match.',
    lvGo: () => 'We have to go now', lvH: () => 'You have to go now?',
    lvQ: (o) => `The match is called off and doesn’t count. ${o} play next; you’re on a break.`,
    lvYes: () => 'Yes, we have to go', lvNo: 'Never mind',
    dqH: () => 'Are you done?', dqP: m => `This match has been going for ${m} minutes and nothing is entered yet.`,
    dqStill: () => 'Still playing', npGo: 'Not played', npH: 'Not played?',
    npQ: () => 'The match doesn’t count, and both sides are back in the line.', npYes: 'Yes, not played',
    tfH: t => `${t} looks empty?`, tfP: m => `A match there has been going for ${m} minutes with nothing entered. If nobody is playing there any more, free the table — then you’re on.`,
    tfGo: t => `${t} is empty`, tfSure: 'Really empty?', tfQ: 'Anyone still playing there loses their match — it won’t count.', tfYes: t => `Yes, ${t} is empty`,
    rsH: () => 'Need to step away?', rsQ: (eta, pos) => eta != null && eta < 10
      ? `You’re up in about ${eta} min — enough for something quick, otherwise take a break. With a break, the waiting list moves up after 10 minutes.`
      : `You’re ${eta != null ? `up in about ${eta} min` : pos ? `number ${pos} in line` : 'not up yet'}. Until then you keep your place without a break. With a break, the waiting list moves up after 10 minutes.`,
    rsSoon: () => 'You’re up next. Leave now and the wall calls you for nothing — better take a break. With a break, the waiting list moves up after 10 minutes.',
    rsYes: 'Break anyway', rsNo: () => 'Stay in line',
    brkUntil: t => `Break until ${t}`, brkWhy: () => 'Someone is waiting for a place. If you’re not back by then, the waiting list moves up — your results stay.',
    brkLostH: 'Your place has gone', brkLost: () => 'Your break ran over 10 minutes while someone waited for a place. Your results stay. Back? Then you go to the end of the waiting list.',
    brkBack: 'Back — onto the waiting list', brkLostF: 'The break ran over 10 minutes',
    koOutH: 'The knockout is on', koThanks: 'Thanks', koDoneF: 'Without you — your results stay in the table', koFree: () => 'You’re not in it — play on if you like: free matches on tables the knockout doesn’t need. They no longer count.',
    koDone: () => 'You’re not in it — thanks for playing! Your results stay in the table.',
    pause: 'Break', back: 'I’m back', leave: 'I’m going home', stay: 'Still here',
    leaveQ: 'Going home? Your open matches go to your opponents as walkovers.',
    evening: 'Your evening', stillToPlay: 'Still to play', w: 'W', l: 'L',
    orga: 'Message the organisers', orgaPh: 'I’ll be ten minutes late …', send: 'Send',
    news: 'News', newsSub: 'New evenings and announcements', linkedSub: k => k ? 'Your calls come here' : 'After the door, your calls come here', unlink: 'Unlink',
    unlinkQ: 'You won’t get table calls any more, and we won’t know you here. Sure?',
    // registration (before the night)
    signup: 'Sign up', confirmed: 'Confirmed', youreIn: 'You’re in', comingQ: 'Coming?', yesSee: 'Yes, see you', cant: 'Can’t make it',
    drop: 'Withdraw', dropQ: c => `Withdraw from ${c}?`, withPartner: 'With a partner', seeking: 'Looking for one', partnerPh: 'Your partner’s name',
    seekNote: 'We’ll draw you someone who comes alone too.', imIn: 'I’m in', yourName: 'Your name', namePh: 'First and last name',
    nameNote: 'As we’ll find you at the door.', regClosed: 'Sign-up isn’t open yet — we’ll tell you.', needName: 'We need your name.',
    single: 'Singles', pair: 'Doubles', drawn: n => `with ${n} — drawn`, lookingFor: 'looking for a partner', comes: 'coming',
    alsoPlay: 'Also play', alsoIn: 'Also join',
    // pad
    result: 'Result', game: n => 'Game ' + n, you: 'You', youWin: (a, b) => `You win ${a}:${b}`, youLose: (a, b) => `You lose ${a}:${b}`,
    padNote: o => `${o} confirms — then it counts.`,
    simTag: 'Sandbox', simGoneH: 'No sim running', simGoneP: 'This sandbox has been stopped, or was never built. Run one from the console, under Setup → More.',
    outsideH: 'Open this in Telegram', outsideP: 'Your evening — when you play, your matches, your table — is in our bot.',
    // playing without a desk
    pauseFweb: 'Tap “I’m back” when you are', noShow: 'Opponent not here?', noShowQ: o => `${o} never came to the table? They go on a break and the table goes to the next match — you’re back in the line.`,
    reportedAuto: (s, t) => `Reported ${s} — counts at ${t} unless they object`, reportedWait: s => `Reported ${s} — waiting for the other side`,
    padNoteAuto: (o, m) => `${o} confirms, or it counts after ${m} min.`,
    setsNote: 'Tap the result, your sets first.', addPoints: 'Enter points instead',
    // the result in three steps: who won, the losers' sets, one sentence to check
    rWho: 'Who won?', rYou: pl => pl ? 'you two' : 'you', rTable: (t, bo) => [t, 'Best of ' + bo].filter(Boolean).join(' · '),
    rWon: (w, pl) => `${w} won`, rLost: l => `How many sets did ${l} win?`,
    rCheck: 'Is that right?', rWins: pl => pl ? 'win' : 'wins', rAgainst: 'against',
    rNoteAuto: (o, m, pl) => `${o} ${pl ? 'see' : 'sees'} it straight away. If nobody objects, it counts after ${m} minutes.`,
    rNote: (o, pl) => `${o} ${pl ? 'confirm' : 'confirms'} it.`,
    rSend: 'Yes, enter it', rBack: 'Back', rCancel: 'Cancel',
    dMine: (o, won, sc, pl) => `You entered: you ${won ? 'win' : 'lose'} ${sc}. ${o} ${/ & /.test(o) ? 'say' : 'says'} that’s not right.`,
    dTheirs: (o, won, sc, pl) => `${o} entered: you ${won ? 'win' : 'lose'} ${sc}. You said that’s not right.`,
    dAgain: 'Enter it again together — what both of you enter counts.',
    // what the other side sees
    cBy: (b, pl) => `${b} entered the result`, cLost: (a, b, pl) => `You lost ${a}:${b}`,
    cWon: (a, b, pl) => `You won ${a}:${b}`, cAt: (t, pl) => `Counts at ${t} unless you object.`,
    cNoWon: pl => pl ? 'Not right — we won' : 'Not right — I won', cNo: 'Not right',
    // Fordern (plan 2)
    chH: 'Challenge', chClose: 'Close', chUs: 'You', chMe: 'You', chThem: 'Opponent', chTap: pl => pl ? 'Tap a team' : 'Tap a player',
    chWhy: { busy: () => 'has a challenge', now: () => 'playing you now', last: () => 'just played you', next: () => 'up next' },
    chNext: pl => pl ? 'You’re up next — challenge after this match.' : 'You’re up next — challenge after this match.',
    chSend: (a, b) => `${a} challenge ${b}`, chPickOne: () => 'Who do you want to challenge?',
    chKeep: () => 'You play at the place of whichever side is further back in the line — and against nobody else until then.',
    chFindT: 'Find a team or name', chFindP: 'Find a name', chNone: 'Nobody by that name can be challenged right now.', chNote: 'Pick who you want to play next.',
    chGo: 'Challenge', chInBy: w => `${w} challenge you`, chInQ: 'To play you next, once it is your turn. No answer is a no.',
    chYes: 'Accept', chNo: 'No', chOff: 'Call off',
    chOut: (o, t) => `Challenge to ${o} — waiting for an answer` + (t ? ` until ${t}` : ''),
    chOn: o => `Accepted — your next match is against ${o}. When: see above.`,
    chPlaying: o => `Your challenge against ${o} is on`,
    ciH: 'Not on the list?', ciP: 'Check yourself in and you’re in the line.', ciName: 'First and last name', ciPartner: 'Partner, first and last name', ciGo: 'Check me in',
    ciReg: 'Signed up already? Search your name.', ciRegRow: c => 'signed up · ' + c, ciTap: 'check in',
    // the check-in screen after the scan (round 2)
    c2Kick: 'Check in', c2Where: 'Where are you playing?', c2Name: 'Your name', c2NameP: 'First and last name',
    c2Mate: 'Who are you playing with?', c2MateP: 'First and last name', c2Seek: 'I’m still looking for a partner',
    c2SeekNote: 'You’ll play with the next one who checks in alone.',
    c2Signed: 'Signed up', c2OnPhone: 'Signed up on this phone', c2Here: 'Already here',
    c2UsPair: 'That’s us — check in', c2UsOne: 'That’s me — check in', c2MeHere: 'That’s me',
    c2GoPair: 'We’re here', c2GoOne: 'I’m here', c2GoSeek: 'I’m here — find me a partner',
    c2Whole: 'First and last name — the wall only shows first names.',
    c2Already: 'Already checked in? Tap your name', c2Watch: 'Just watching', c2Change: 'change',
    c2Full: 'Full — waiting list', c2Listed: 'On the waiting list',
    c2FindH: 'What’s your name?', c2FindHint: 'Signed up? Type your name — your entry shows up here.',
    c2None: n => `No entry under “${n}”.`, c2TapHit: 'That’s you? Tap it.', c2New: 'Not signed up? Play anyway', c2NewGo: 'Play without signing up',
    c2Back: '← Signed up? Find your name',
    ciPairK: 'With a partner', ciSeekK: 'Looking for one',
    ciWhole: 'First and last name, please — the wall only shows the first name.',
    ciWaiting: 'You’re on the list — you’ll play with the next one who checks in alone.',
    ciAlready: 'Already checked in — nothing more to do.',
    scanHint: 'To check in, take breaks and enter results: scan the code in the hall.',
    // calls on this phone (Web Push)
    callH: 'Get called on this phone', callP: 'A buzz when you’re next and when your table is free — even with the screen locked.',
    callGo: 'Turn on calls', callOn: 'Calls come to this phone', callOff: 'Turn off', orTg: 'or on Telegram',
    iosAdd: 'On an iPhone: tap Share → Add to Home Screen, open TTT from there, and turn on calls.',
    callBlocked: 'Notifications are blocked for this page — allow them in your browser’s settings.',
    // what to do now, in a line
    // the evening in a few lines
    howLink: 'How tonight works', guideH: 'How tonight works', gotIt: 'Got it',
    // the evening as three steps, the current one lit (round 2)
    fSteps: ['Wait', 'Play', 'Result'],
    fWait: own => own ? 'The wall and this phone call you. Stepping away? Tap Break.' : 'The wall and this phone call you. Stepping away? Tell the desk.',
    fNext: own => own ? 'Need to step away? Tap Break now.' : '', fRest: () => '',
    fPlay: sc => sc ? 'Afterwards one side enters the result.' : 'Afterwards, tell the ref or the desk the result.',
    fMine: () => '',
    fTheirs: 'Confirm the other side’s result above.',
    // first visit: three rules, then gone (round 2)
    iH: 'GAME MODE:', iCalled: 'You’re called — on the wall and here.',
    iResult: sc => sc ? 'After the match one side enters the result, the other confirms.' : 'After the match, tell the ref or the desk the result.',
    iBreak: 'Stepping away? Tap Break.', iOk: 'Got it',
    iCh: pl => `<b>Challenge:</b> want to play a particular ${pl ? 'team' : 'person'}? Tap “Challenge”, or tell a referee.`,
    // the guide: a headline you get at a glance, then the detail
    gsPlay: 'Getting a match', gsAfter: 'After the match', gsIf: 'If something comes up',
    g1: ['Check in and you’re in the line', 'Nobody keeps a list.'],
    // open play: being in the line and stepping out of it, together up front
    g1op: ['Check in and you’re in the line', 'Not ready to play yet, or taking a break? Tap “Break”, then “I’m back” once you’re ready. Leaving? Tap “I’m going home”.'],
    g1opDesk: ['Check in and you’re in the line', 'Not ready to play yet, or taking a break? Tell the desk, and again once you’re ready.'],
    g2: p => ['Watch for your table', 'This page and the screen on the wall show “Get ready”, then your table.' + (p ? ' Turn on calls and your phone buzzes, even locked.' : '')],
    g3: a => ['One of you enters the result', 'Right here on this page; the other side confirms it.' + (a ? ` If nobody answers, it counts after ${a} minutes.` : '')],
    g3desk: ['Report the result to the ref right away', 'Straight after the match, tell the ref or the desk the score, so the table is free for the next match.'],
    g4: ['Stepping away? Tap Break', 'So nobody waits for you, and I’m back when you return. Leaving? Tap I’m going home.'],
    g5: ['Opponent not there after 3 minutes?', 'Tap “Opponent not here?” and you go back in the line.'],
    g6: ['Wrong result? Fix it within 30 minutes', 'The other side confirms the correction.'],
    gBal: ['Matches even out', 'As the evening goes on, you mostly play people at your level tonight.'],
    gCh: ['Challenge somebody', 'Under Challenge, pick who you want to play next. Once they accept, you meet as soon as one of you is next in line — nobody skips the queue.'],
    // correcting your last result
    fixLink: o => `Wrong result against ${o}?`, fixH: 'Correct the result', fixNote: o => `${o} ${/ & /.test(o) ? 'confirm' : 'confirms'} the correction — then it’s changed.`,
    fixSent: s => `Correction sent: ${s} — waiting for the other side`,
    // your results tonight, each one appealable (round 2)
    mH: 'Your matches', mVs: o => 'against ' + o, mAppeal: 'Not right?', mUnconf: pl => 'counted without ' + (pl ? 'your' : 'your') + ' confirmation',
    mFix: s => `Correction sent: ${s}`,
    pH: pl => 'Counted without your confirmation', pLost: (o, sc, pl) => `You lost ${sc} against ${o}`,
    pOk: 'That’s right', pNo: 'Not right',
    fxBy: b => `${b} ${/ & /.test(b) ? 'want' : 'wants'} to correct a result`,
    fxNow: (won, sc, pl) => `Should be: you ${won ? 'win' : 'lose'} ${sc}`,
    fxWas: (won, sc, pl, t) => `Entered: you ${won ? 'win' : 'lose'} ${sc}` + (t ? ` · match at ${t}` : ''),
    fixBy: b => `${b} says your last result was wrong`, fixWas: g => `Entered: ${g}`, fixQ: (w, a, b) => `It should be ${a}:${b} — ${w ? 'you win' : 'you lose'}. Right?`,
    t: { push_on: 'Calls on ✓', push_off: 'Calls off',
         fix_same: 'That’s what was entered', fix_sent: 'Sent — the other side confirms', fix_agreed: 'Corrected ✓',
         fix_disputed: 'That doesn’t match theirs — tell the organisers', rest_on: 'On a break — you won’t be called', rest_off: 'Welcome back — you’re in the line', leave_on: 'Signed out — safe home', leave_off: 'Glad you’re still here',
         sent: 'Sent — the other side confirms', agreed: 'Entered ✓', disputed: 'That doesn’t match — enter it again, both of you',
         stale: 'Already entered', gone: 'Already settled', withdrawn: 'Taken back', no_show: 'Table freed', leave_now: 'Called off — you’re on a break', not_played: 'Doesn’t count — you’re back in the line', table_free: 'Table freed — you’re on next', rest_after_on: 'Break after this match ✓', rest_after_off: 'No break after all', in: 'You’re in ✓',
         waiting: 'Looking for a partner — we’ll let you know',
         waitlist: 'Full — you’re on the waiting list', unwait: 'Off the waiting list',
         challenge_open: 'Challenge sent — they have 10 minutes', challenge_accepted: 'Accepted ⚔️',
         challenge_declined: 'Declined', challenge_withdrawn: 'Called off', challenge_expired: 'That one has expired',
         challenge_played: 'Already played', challenge_gone: 'That one is over', challenge_on: 'Already on' },
  },
  de: {
    tables: r => r ? 'Tisch ' + r : 'Kein Tisch', table1: n => 'Tisch ' + n, allTables: 'Alle Tische',
    ahead: n => plural(n, 'Spiel vor deinem', 'Spiele vor deinem'),
    nextWord: 'Gleich', nextM: 'der erste freie Tisch ist deiner', stayClose: 'Bleib in der Nähe',
    yourTable: 'Dein Tisch', since: t => 'seit ' + t, bestOf: (b, p) => `Best of ${b} bis ${p}`,
    with: names => 'mit ' + names,
    against: 'Gegen', nextAgainst: 'Als Nächstes gegen', played: 'Gespielt', open: 'noch offen',
    toBeDrawn: 'wird ausgelost, sobald ein Tisch frei ist',
    won: 'Gewonnen', lost: 'Verloren',
    nowRank: (r, g) => `Jetzt ${r}.${g ? ' in ' + g : ''}`, upFrom: r => `vorher ${r}.`, downFrom: r => `vorher ${r}.`,
    stillRank: (r, g) => `Weiter ${r}.${g ? ' in ' + g : ''}`,
    record: (w, l) => `Bisher ${w}:${l}`, recordWord: 'Bisher',
    laterWord: 'Später', laterM: 'Gerade kein Spiel für dich', laterF: 'Dein nächstes steht noch nicht fest',
    pauseWord: 'Pause', pauseM: 'Wir rufen dich nicht auf', pauseF: 'Sag am Eingang Bescheid, wenn du wieder da bist', pauseFtg: 'bis du wieder da bist',
    goneWord: 'Daheim', goneM: 'Für heute abgemeldet', goneF: 'Deine offenen Spiele gingen an deine Gegner:innen',
    soonWord: 'Bald', soonM: 'Gleich geht’s los', soonF: 'Sobald du dran bist, steht es hier',
    inWord: 'Dabei', inM: 'Du bist dabei', inF: 'Deine Auslosung kommt noch',
    inCup: 'Im',
    almostWord: 'Fast', almostM: 'Du stehst auf der Liste', almostF: c => `${c} · am Eingang bestätigen wir dich`,
    wlM: 'Warteliste', wlF: 'Wir rufen euch, sobald ein Platz frei wird.',
    wlDesk: 'Bitte kurz am Eingang melden — dort klären wir, wer wer ist.',
    wlClosed: 'Die Auslosung läuft schon — solange Open play mitspielen?', wlClosedWord: 'Ausgelost',
    partnerWord: 'Partner', partnerM: 'Partner:in gesucht', partnerF: 'Du spielst mit der nächsten Person, die allein eincheckt.',
    unwait: 'Von der Warteliste gehen', unwaitQ: 'Von der Warteliste gehen? Dein Platz darauf ist dann weg.',
    listTag: n => 'Warteliste · ' + n, prewaitNote: 'Voll — kommt trotzdem vorbei: wer da ist, rückt nach.',
    notinWord: 'Heute nicht', notinM: 'Heute bist du nicht eingetragen', notinF: 'Sag am Eingang Bescheid, wenn du mitspielen willst',
    tonight: 'Heute', thanksWord: 'Danke', thanksM: 'Danke fürs Mitspielen!',
    daysTo: n => plural(n, 'Tag bis zum Abend', 'Tage bis zum Abend'), hoursTo: n => plural(n, 'Stunde bis zum Abend', 'Stunden bis zum Abend'), minsTo: n => plural(n, 'Minute bis los geht’s', 'Minuten bis los geht’s'),
    entered: 'Angemeldet', nothingYet: 'noch nichts',
    notYou: 'Nicht du?',
    nowAt: t => 'jetzt an ' + t, onDeck: 'gleich dran', aheadShort: n => n + ' vor deinem', paused: 'Pause', gone: 'daheim', inDraw: 'im Turnier',
    pillQ: 'Spielst du heute?', pillA: 'Tipp deinen Namen →', pillCi: 'Einchecken →', pillOn: t => t + ' →',
    whoH: 'Wer bist du?', whoP: 'Einmal auswählen. Dieses Handy merkt es sich für den Abend.', find: 'Namen suchen',
    noName: 'Heute niemand mit diesem Namen.',
    pairWith: n => 'mit ' + n,
    everyone: 'Alle', onTables: 'An den Tischen', upNext: 'Als Nächstes', standings: 'Tabelle', results: 'Ergebnisse',
    playing: n => n + ' spielen', freeN: n => n + ' frei', pausedN: n => n + ' Pause',
    free: 'frei', tablePaused: 'Pause', finishing: c => `${c}-Spiel läuft noch`, otherCup: 'anderer Bewerb',
    toPlay: n => n + ' zu spielen', waitingN: n => n + ' warten', playedN: n => n + ' gespielt',
    getReady: 'Mach dich bereit', nextChip: 'als nächstes', putBack: 'zurückgestellt', waitsMatch: 'wartet auf ein Spiel',
    more: n => `${n} weitere`, andMore: n => `und ${n} weitere danach`, nothingQueued: 'Noch niemand in der Reihe.',
    yourCup: 'du spielst hier',
    goThrough: n => `Die ersten ${n} kommen weiter`, winsTonight: 'Tabelle', youAre: r => `Du bist ${r}.`, leads: n => n + ' führt',
    colW: 'S', colL: 'N', colBh: 'Bh', colDiff: '±',
    knockout: 'K.o.-Runde', champion: 'Sieger:in', tbd: 'steht noch nicht fest', liveAt: n => 'Tisch ' + n,
    beat: n => 'gegen ' + n, walkover: 'kampflos', bye: 'Freilos',
    findP: 'Spieler:in suchen', showAll: n => `Alle ${n} zeigen`, showLess: 'Weniger zeigen', noResult: 'Kein Ergebnis mit diesem Namen.', nothingPlayed: 'Noch nichts gespielt.',
    noTables: 'Noch keine Tische.',
    report: 'Ergebnis eintragen', reported: (s, o) => `Gemeldet: ${s} — ${o} bestätigt noch`, withdraw: 'Zurückziehen',
    tgOffer: 'Wir schreiben dir auf Telegram — wenn du gleich dran bist, und wenn dein Tisch frei ist.', tgGo: 'Tischaufrufe aufs Handy',
    claimBy: b => `${b} meldet ein Ergebnis`, claimQ: (w, a, b) => `${w ? 'Du gewinnst' : 'Du verlierst'} ${a}:${b} — stimmt das?`,
    yes: 'Stimmt', no: 'Stimmt nicht',
    paAfter: 'Pause nach diesem Spiel', paAfterOn: pl => pl ? 'Nach diesem Spiel habt ihr Pause.' : 'Nach diesem Spiel hast du Pause.',
    lvGo: pl => pl ? 'Wir müssen jetzt weg' : 'Ich muss jetzt weg', lvH: pl => pl ? 'Ihr müsst jetzt weg?' : 'Du musst jetzt weg?',
    lvQ: (o, pl) => `Das Spiel wird abgebrochen und zählt nicht. ${o} ${/ & /.test(o) ? 'sind' : 'ist'} als Nächstes dran, ${pl ? 'ihr habt' : 'du hast'} Pause.`,
    lvYes: pl => pl ? 'Ja, wir müssen weg' : 'Ja, ich muss weg', lvNo: 'Doch nicht',
    dqH: pl => pl ? 'Seid ihr fertig?' : 'Bist du fertig?', dqP: m => `Das Spiel läuft schon ${m} Minuten, und noch ist nichts eingetragen.`,
    dqStill: pl => pl ? 'Wir spielen noch' : 'Ich spiele noch', npGo: 'Nicht gespielt', npH: 'Nicht gespielt?',
    npQ: pl => `Das Spiel zählt nicht, und ${pl ? 'ihr seid' : 'du bist'} wieder in der Reihe — die andere Seite auch.`, npYes: 'Ja, nicht gespielt',
    tfH: t => `${t} sieht leer aus?`, tfP: (m, pl) => `Dort läuft seit ${m} Minuten ein Spiel, und nichts ist eingetragen. Spielt dort niemand mehr, ${pl ? 'gebt' : 'gib'} den Tisch frei — dann geht es los.`,
    tfGo: t => `${t} ist leer`, tfSure: 'Wirklich leer?', tfQ: 'Wer dort noch spielt, verliert sein Spiel — es zählt nicht.', tfYes: t => `Ja, ${t} ist leer`,
    rsH: pl => pl ? 'Ihr müsst kurz weg?' : 'Du musst kurz weg?',
    rsQ: (eta, pos, pl) => eta != null && eta < 10
      ? `${pl ? 'Ihr seid' : 'Du bist'} in ca. ${eta} Min. dran — für ganz kurz reicht das, sonst Pause. Mit Pause rückt nach 10 Minuten die Warteliste nach.`
      : `${pl ? 'Ihr seid' : 'Du bist'} ${eta != null ? `erst in ca. ${eta} Min.` : pos ? `auf Platz ${pos}` : 'noch nicht gleich'} dran. Bis dahin ${pl ? 'behaltet ihr euren' : 'behältst du deinen'} Platz auch ohne Pause. Mit Pause rückt nach 10 Minuten die Warteliste nach.`,
    rsSoon: pl => `${pl ? 'Ihr seid' : 'Du bist'} gleich dran. ${pl ? 'Geht ihr' : 'Gehst du'} jetzt, ruft die Wand ${pl ? 'euch' : 'dich'} vergeblich — dann lieber Pause. Mit Pause rückt nach 10 Minuten die Warteliste nach.`,
    rsYes: 'Trotzdem Pause', rsNo: pl => pl ? 'Wir bleiben dran' : 'Ich bleibe dran',
    brkUntil: t => `Pause bis ${t}`, brkWhy: pl => `Jemand wartet auf einen Platz. ${pl ? 'Seid ihr' : 'Bist du'} bis dahin nicht zurück, rückt die Warteliste nach — ${pl ? 'eure' : 'deine'} Ergebnisse bleiben.`,
    brkLostH: 'Euer Platz ist weitergegangen', brkLost: pl => `${pl ? 'Eure' : 'Deine'} Pause war länger als 10 Minuten, und jemand hat auf einen Platz gewartet. ${pl ? 'Eure' : 'Deine'} Ergebnisse bleiben. Wieder da? Dann ${pl ? 'kommt ihr' : 'kommst du'} hinten auf die Warteliste.`,
    brkBack: 'Wieder da — auf die Warteliste', brkLostF: 'Die Pause war länger als 10 Minuten',
    koOutH: 'Das K.O. läuft', koThanks: 'Danke', koDoneF: 'Ohne euch — eure Ergebnisse bleiben in der Tabelle', koFree: pl => `${pl ? 'Ihr seid' : 'Du bist'} nicht dabei — ${pl ? 'spielt' : 'spiel'} gern weiter: freie Spiele auf den Tischen, die das K.O. nicht braucht. Sie zählen nicht mehr.`,
    koDone: pl => `${pl ? 'Ihr seid' : 'Du bist'} nicht dabei — danke fürs Mitspielen! ${pl ? 'Eure' : 'Deine'} Ergebnisse bleiben in der Tabelle.`,
    pause: 'Pause', back: 'Ich bin wieder da', leave: 'Ich gehe heim', stay: 'Doch noch da',
    leaveQ: 'Gehst du für heute? Deine offenen Spiele gehen dann kampflos an deine Gegner:innen.',
    evening: 'Dein Abend', stillToPlay: 'Noch zu spielen', w: 'S', l: 'N',
    orga: 'Nachricht an die Orga', orgaPh: 'Ich bin zehn Minuten später da …', send: 'Senden',
    news: 'Neuigkeiten', newsSub: 'Neue Abende und Ansagen der Orga', linkedSub: k => k ? 'Deine Aufrufe kommen hierher' : 'Nach dem Eingang kommen deine Aufrufe hierher', unlink: 'Lösen',
    unlinkQ: 'Dann bekommst du keine Tischaufrufe mehr, und wir kennen dich hier nicht mehr. Sicher?',
    signup: 'Anmeldung', confirmed: 'Bestätigt', youreIn: 'Du bist dabei', comingQ: 'Kommst du?', yesSee: 'Ja, bis dann', cant: 'Kann nicht',
    drop: 'Abmelden', dropQ: c => `Von ${c} abmelden?`, withPartner: 'Mit Partner:in', seeking: 'Partner:in gesucht', partnerPh: 'Name deiner Partnerin / deines Partners',
    seekNote: 'Wir losen dir jemanden zu, der auch alleine kommt.', imIn: 'Ich bin dabei', yourName: 'Dein Name', namePh: 'Vor- und Nachname',
    nameNote: 'So, wie wir dich am Eingang finden.', regClosed: 'Die Anmeldung ist noch nicht offen — wir sagen dir Bescheid.', needName: 'Wir brauchen deinen Namen.',
    single: 'Einzel', pair: 'Doppel', drawn: n => `mit ${n} — zugelost`, lookingFor: 'Partner:in gesucht', comes: 'kommt',
    alsoPlay: 'Auch dabei', alsoIn: 'Auch mitspielen',
    result: 'Ergebnis', game: n => 'Satz ' + n, you: 'Du', youWin: (a, b) => `Du gewinnst ${a}:${b}`, youLose: (a, b) => `Du verlierst ${a}:${b}`,
    padNote: o => `${o} bestätigt — dann ist es eingetragen.`,
    simTag: 'Sandbox', simGoneH: 'Keine Simulation', simGoneP: 'Diese Simulation wurde beendet oder nie gestartet. Starte eine in der Konsole unter Setup → More.',
    outsideH: 'Öffne das in Telegram', outsideP: 'Dein Abend — wann du dran bist, deine Spiele, dein Tisch — steht in unserem Bot.',
    pauseFweb: 'Tipp „Ich bin wieder da“, wenn du zurück bist', noShow: 'Gegenseite nicht da?', noShowQ: o => `${o} ist nicht an den Tisch gekommen? Dann gehen sie in Pause und der Tisch an das nächste Spiel — du bist wieder in der Reihe.`,
    reportedAuto: (s, t) => `Gemeldet: ${s} — zählt um ${t}, wenn niemand widerspricht`, reportedWait: s => `Gemeldet: ${s} — wartet auf die andere Seite`,
    padNoteAuto: (o, m) => `${o} bestätigt, sonst zählt es nach ${m} Min.`,
    setsNote: 'Tipp das Ergebnis, deine Sätze zuerst.', addPoints: 'Punkte nachtragen',
    rWho: 'Wer hat gewonnen?', rYou: pl => pl ? 'ihr' : 'du', rTable: (t, bo) => [t, 'Best of ' + bo].filter(Boolean).join(' · '),
    rWon: (w, pl) => `${w} ${pl ? 'haben' : 'hat'} gewonnen`, rLost: l => `Wie viele Sätze ${/ & /.test(l) ? 'haben' : 'hat'} ${l} geholt?`,
    rCheck: 'Stimmt das?', rWins: pl => pl ? 'gewinnen' : 'gewinnt', rAgainst: 'gegen',
    rNoteAuto: (o, m, pl) => `${o} ${pl ? 'sehen' : 'sieht'} es sofort. Sagt niemand etwas, zählt es nach ${m} Minuten.`,
    rNote: (o, pl) => `${o} ${pl ? 'bestätigen' : 'bestätigt'} es.`,
    rSend: 'Ja, eintragen', rBack: 'Zurück', rCancel: 'Abbrechen',
    dMine: (o, won, sc, pl) => `${pl ? 'Ihr hattet' : 'Du hattest'} eingetragen: ${pl ? 'ihr' : 'du'} ${won ? (pl ? 'gewinnt' : 'gewinnst') : (pl ? 'verliert' : 'verlierst')} ${sc}. ${o} ${/ & /.test(o) ? 'sagen' : 'sagt'}: stimmt nicht.`,
    dTheirs: (o, won, sc, pl) => `${o} ${/ & /.test(o) ? 'hatten' : 'hatte'} eingetragen: ${pl ? 'ihr' : 'du'} ${won ? (pl ? 'gewinnt' : 'gewinnst') : (pl ? 'verliert' : 'verlierst')} ${sc}. ${pl ? 'Ihr habt' : 'Du hast'} gesagt: stimmt nicht.`,
    dAgain: 'Tragt es nochmal ein — zählt, wenn beide dasselbe eintragen.',
    cBy: (b, pl) => `${b} ${pl ? 'haben' : 'hat'} eingetragen`, cLost: (a, b, pl) => `${pl ? 'Ihr habt' : 'Du hast'} ${a}:${b} verloren`,
    cWon: (a, b, pl) => `${pl ? 'Ihr habt' : 'Du hast'} ${a}:${b} gewonnen`, cAt: (t, pl) => `Zählt um ${t}, wenn ${pl ? 'ihr' : 'du'} nichts ${pl ? 'sagt' : 'sagst'}.`,
    cNoWon: pl => pl ? 'Stimmt nicht — wir haben gewonnen' : 'Stimmt nicht — ich habe gewonnen', cNo: 'Stimmt nicht',
    chH: 'Fordern', chClose: 'Schließen', chUs: 'Ihr', chMe: 'Du', chThem: 'Gegner', chTap: pl => pl ? 'Team antippen' : 'Name antippen',
    chWhy: { busy: () => 'hat schon eine Forderung', now: pl => pl ? 'spielt gerade gegen euch' : 'spielt gerade gegen dich', last: pl => pl ? 'gerade gegen euch gespielt' : 'gerade gegen dich gespielt', next: () => 'ist als Nächstes dran' },
    chNext: pl => pl ? 'Ihr seid als Nächstes dran — fordern geht nach diesem Spiel.' : 'Du bist als Nächstes dran — fordern geht nach diesem Spiel.',
    chSend: (a, b, pl) => `${a} ${pl ? 'fordern' : 'fordert'} ${b}`, chPickOne: pl => pl ? 'Wen wollt ihr fordern?' : 'Wen willst du fordern?',
    chKeep: pl => `Gespielt wird auf dem Platz ${pl ? 'des Teams' : 'von dem'}, ${pl ? 'das' : 'der'} weiter hinten in der Reihe steht — bis dahin ${pl ? 'spielt ihr' : 'spielst du'} gegen niemand anderen.`,
    chFindT: 'Team oder Name suchen', chFindP: 'Name suchen', chNone: 'Niemand mit diesem Namen, der gerade gefordert werden kann.', chNote: 'Such dir aus, gegen wen ihr als Nächstes spielen wollt.',
    chGo: 'Fordern', chInBy: w => `${w} fordern euch`, chInQ: 'Als nächstes Spiel, sobald ihr dran seid. Keine Antwort heißt nein.',
    chYes: 'Annehmen', chNo: 'Nein', chOff: 'Absagen',
    chOut: (o, t) => `Forderung an ${o} — wartet auf Antwort` + (t ? ` bis ${t}` : ''),
    chOn: o => `Angenommen — euer nächstes Spiel ist gegen ${o}. Wann, steht oben.`,
    chPlaying: o => `Eure Forderung gegen ${o} läuft`,
    ciH: 'Nicht auf der Liste?', ciP: 'Trag dich selbst ein und du bist in der Reihe.', ciName: 'Vor- und Nachname', ciPartner: 'Partner:in, Vor- und Nachname', ciGo: 'Ich bin da',
    ciReg: 'Schon angemeldet? Such deinen Namen.', ciRegRow: c => 'angemeldet · ' + c, ciTap: 'einchecken',
    c2Kick: 'Einchecken', c2Where: 'Wo spielst du mit?', c2Name: 'Wie heißt du?', c2NameP: 'Vor- und Nachname',
    c2Mate: 'Mit wem spielst du?', c2MateP: 'Vor- und Nachname', c2Seek: 'Ich suche noch jemanden',
    c2SeekNote: 'Du spielst mit der nächsten Person, die allein eincheckt.',
    c2Signed: 'Angemeldet', c2OnPhone: 'Auf diesem Handy angemeldet', c2Here: 'Schon da',
    c2UsPair: 'Das sind wir — einchecken', c2UsOne: 'Das bin ich — einchecken', c2MeHere: 'Das bin ich',
    c2GoPair: 'Wir sind da', c2GoOne: 'Ich bin da', c2GoSeek: 'Ich bin da — such mir jemanden',
    c2Whole: 'Bitte Vor- und Nachnamen — die Wand zeigt nur Vornamen.',
    c2Already: 'Schon eingecheckt? Namen tippen', c2Watch: 'Nur zuschauen', c2Change: 'ändern',
    c2Full: 'Voll — Warteliste', c2Listed: 'Auf der Warteliste',
    c2FindH: 'Wie heißt du?', c2FindHint: 'Angemeldet? Tipp deinen Namen — deine Anmeldung erscheint hier.',
    c2None: n => `Keine Anmeldung unter „${n}“.`, c2TapHit: 'Das bist du? Tipp drauf.', c2New: 'Nicht angemeldet? Spontan mitspielen', c2NewGo: 'Spontan mitspielen',
    c2Back: '← Angemeldet? Namen suchen',
    ciPairK: 'Mit Partner:in', ciSeekK: 'Partner:in gesucht',
    ciWhole: 'Bitte Vor- und Nachnamen — öffentlich zeigen wir nur den Vornamen.',
    ciWaiting: 'Du stehst auf der Liste — du spielst mit der nächsten Person, die allein eincheckt.',
    ciAlready: 'Ist schon eingecheckt — du musst nichts mehr tun.',
    scanHint: 'Zum Einchecken, für Pause und Ergebnisse: den Code im Saal scannen.',
    callH: 'Aufrufe aufs Handy', callP: 'Es summt, wenn du gleich dran bist und wenn dein Tisch frei ist — auch bei gesperrtem Bildschirm.',
    callGo: 'Aufrufe einschalten', callOn: 'Aufrufe kommen auf dieses Handy', callOff: 'Ausschalten', orTg: 'oder über Telegram',
    iosAdd: 'Auf dem iPhone: Teilen → Zum Home-Bildschirm, TTT von dort öffnen und Aufrufe einschalten.',
    callBlocked: 'Mitteilungen sind für diese Seite blockiert — erlaube sie in den Browser-Einstellungen.',
    howLink: 'So läuft der Abend', guideH: 'So läuft der Abend', gotIt: 'Alles klar',
    fSteps: ['Warten', 'Spielen', 'Ergebnis'],
    fWait: own => own ? 'Wand und Handy rufen dich. Kurz weg? Pause tippen.' : 'Wand und Handy rufen dich. Kurz weg? Sag am Eingang Bescheid.',
    fNext: own => own ? 'Musst du kurz weg? Dann jetzt Pause tippen.' : '', fRest: () => '',
    fPlay: sc => sc ? 'Danach trägt eine Seite das Ergebnis ein.' : 'Danach das Ergebnis beim Schiri oder der Orga melden.',
    fMine: () => '',
    fTheirs: 'Bestätige oben das Ergebnis der anderen Seite.',
    iH: 'SPIELMODUS:', iCalled: 'Du wirst aufgerufen — auf der Wand und hier.',
    iResult: sc => sc ? 'Nach dem Spiel trägt eine Seite das Ergebnis ein, die andere bestätigt.' : 'Nach dem Spiel sagst du das Ergebnis beim Schiri oder der Orga.',
    iBreak: 'Kurz weg? Pause tippen.', iOk: 'Verstanden',
    iCh: pl => `<b>Fordern:</b> Du willst gegen ${pl ? 'ein bestimmtes Team' : 'eine bestimmte Person'} spielen? Drücke „Fordern“ oder gib einer Referee-Person Bescheid.`,
    gsPlay: 'Ans Spielen', gsAfter: 'Nach dem Spiel', gsIf: 'Wenn was ist',
    g1: ['Eingecheckt heißt: in der Reihe', 'Niemand führt eine Liste.'],
    g1op: ['Eingecheckt heißt: in der Reihe', 'Noch nicht bereit oder kurz weg? Tipp „Pause“, dann „Ich bin wieder da“, sobald du bereit bist. Gehst du? Tipp „Ich gehe heim“.'],
    g1opDesk: ['Eingecheckt heißt: in der Reihe', 'Noch nicht bereit oder kurz weg? Sag am Eingang Bescheid, und wieder, sobald du bereit bist.'],
    g2: p => ['Achte auf deinen Tisch', 'Diese Seite und der Bildschirm an der Wand zeigen „Gleich“, dann deinen Tisch.' + (p ? ' Mit Aufrufen summt dein Handy, auch gesperrt.' : '')],
    g3: a => ['Eine Seite trägt das Ergebnis ein', 'Hier auf der Seite; die andere bestätigt.' + (a ? ` Antwortet niemand, zählt es nach ${a} Minuten.` : '')],
    g3desk: ['Ergebnis sofort beim Schiri melden', 'Direkt nach dem Spiel dem Schiri oder der Orga sagen, damit der Tisch fürs nächste Spiel frei wird.'],
    g4: ['Kurz weg? Tipp Pause', 'Damit niemand auf dich wartet, und „Ich bin wieder da“, wenn du zurück bist. Gehst du? Tipp „Ich gehe heim“.'],
    g5: ['Gegenseite nach 3 Minuten nicht da?', 'Tipp „Gegenseite nicht da?“ — du bist wieder in der Reihe.'],
    g6: ['Falsch eingetragen? 30 Minuten zum Korrigieren', 'Die andere Seite bestätigt die Korrektur.'],
    gBal: ['Ausgeglichene Spiele', 'Im Lauf des Abends spielst du meist gegen Leute auf deinem Niveau.'],
    gCh: ['Fordern', 'Unter „Fordern“ suchst du aus, gegen wen ihr als Nächstes spielen wollt. Nehmen sie an, spielt ihr, sobald einer von euch dran ist — niemand überholt die Reihe.'],
    fixLink: o => `Falsches Ergebnis gegen ${o}?`, fixH: 'Ergebnis korrigieren', fixNote: o => `${o} ${/ & /.test(o) ? 'bestätigen' : 'bestätigt'} die Korrektur — dann wird es geändert.`,
    fixSent: s => `Korrektur gesendet: ${s} — wartet auf die andere Seite`,
    mH: 'Deine Spiele', mVs: o => 'gegen ' + o, mAppeal: 'Stimmt nicht?', mUnconf: pl => 'ohne ' + (pl ? 'eure' : 'deine') + ' Bestätigung gezählt',
    mFix: s => `Korrektur gesendet: ${s}`,
    pH: pl => 'Ohne ' + (pl ? 'eure' : 'deine') + ' Bestätigung gezählt', pLost: (o, sc, pl) => `${pl ? 'Ihr habt' : 'Du hast'} ${sc} gegen ${o} verloren`,
    pOk: 'Passt', pNo: 'Stimmt nicht',
    fxBy: b => `${b} ${/ & /.test(b) ? 'wollen' : 'will'} ein Ergebnis korrigieren`,
    fxNow: (won, sc, pl) => `Richtig wäre: ${pl ? 'ihr' : 'du'} ${won ? (pl ? 'gewinnt' : 'gewinnst') : (pl ? 'verliert' : 'verlierst')} ${sc}`,
    fxWas: (won, sc, pl, t) => `Eingetragen ist: ${pl ? 'ihr' : 'du'} ${won ? (pl ? 'gewinnt' : 'gewinnst') : (pl ? 'verliert' : 'verlierst')} ${sc}` + (t ? ` · Spiel von ${t}` : ''),
    fixBy: b => `${b} meldet einen Fehler im letzten Ergebnis`, fixWas: g => `Eingetragen: ${g}`, fixQ: (w, a, b) => `Richtig wäre ${a}:${b} — ${w ? 'du gewinnst' : 'du verlierst'}. Stimmt das?`,
    t: { push_on: 'Aufrufe an ✓', push_off: 'Aufrufe aus',
         fix_same: 'So ist es schon eingetragen', fix_sent: 'Gesendet — die andere Seite bestätigt', fix_agreed: 'Korrigiert ✓',
         fix_disputed: 'Passt nicht zur anderen Seite — sag der Orga Bescheid', rest_on: 'Pause — wir rufen dich nicht auf', rest_off: 'Willkommen zurück', leave_on: 'Gute Heimfahrt!', leave_off: 'Schön, dass du noch da bist',
         sent: 'Gesendet — die andere Seite bestätigt', agreed: 'Eingetragen ✓', disputed: 'Passt nicht zusammen — tragt es beide nochmal ein',
         stale: 'Schon eingetragen', gone: 'Schon erledigt', withdrawn: 'Zurückgezogen', no_show: 'Tisch frei', leave_now: 'Abgebrochen — ihr habt Pause', not_played: 'Zählt nicht — ihr seid wieder in der Reihe', table_free: 'Tisch frei — gleich geht es los', rest_after_on: 'Nach diesem Spiel: Pause ✓', rest_after_off: 'Doch keine Pause', in: 'Du bist dabei ✓',
         waiting: 'Partner:in gesucht — wir sagen Bescheid' ,
         waitlist: 'Voll — ihr steht auf der Warteliste', unwait: 'Von der Warteliste genommen',
         challenge_open: 'Gefordert — sie haben 10 Minuten', challenge_accepted: 'Angenommen ⚔️',
         challenge_declined: 'Abgelehnt', challenge_withdrawn: 'Abgesagt', challenge_expired: 'Die ist schon verfallen',
         challenge_played: 'Schon gespielt', challenge_gone: 'Die ist erledigt', challenge_on: 'Läuft schon' },
  },
};
// the phone's own language: German phones get German, like the wall and the
// bot; anything else English
let LANG = SHELL === 'tg' || /^de\b/i.test((navigator.languages || [navigator.language || ''])[0] || '') ? 'de' : 'en';
let L = STR[LANG];

/* The console's labels as a player says them — tt/bot.py label_de, ported. */
const LABEL_FIXED = {
  de: { 'Final': 'Finale', 'Semi-final': 'Halbfinale', 'Quarter-final': 'Viertelfinale',
        'Third place': 'Spiel um Platz 3', 'Scramble doubles': 'Zufallsdoppel', 'Challenge': 'Forderung' },
  en: {},
};
const LABEL_EMPTY = ['Open play', 'Swiss', 'Manual', 'Manual entry'];
function labelL(label) {
  label = String(label || '').trim();
  if (LABEL_EMPTY.includes(label)) return '';
  const fixed = LABEL_FIXED[LANG][label];
  if (fixed) return fixed;
  if (LANG === 'de') {
    let m;
    if ((m = label.match(/^Group (.+)$/))) return 'Gruppe ' + m[1];
    if ((m = label.match(/^Round of (\d+)$/))) return 'Runde der letzten ' + m[1];
    if ((m = label.match(/^Round (\d+)$/))) return 'Runde ' + m[1];
  }
  return label;
}

/* Names. A pair is sent as "Nina Wagner / Ana Petrović" (or the team's own
   name); on a phone it reads as "Nina & Ana". */
const sides = name => String(name || '').split(' / ').filter(Boolean);
const first = n => String(n).trim().split(/\s+/)[0];
function nice(name) {
  const p = sides(name);
  return p.length > 1 ? p.map(first).join(' & ') : (p[0] || '');
}
function short(name) {             // "Maximilian Hofbauer" -> "Maximilian H."
  const w = String(name).trim().split(/\s+/);
  return w.length > 1 ? `${w[0]} ${w[w.length - 1][0]}.` : w[0];
}
const hhmm = ts => { if (!ts) return ''; const d = new Date(ts * 1000); return d.getHours() + ':' + String(d.getMinutes()).padStart(2, '0'); };
const setsOf = games => { let a = 0, b = 0; (games || []).forEach(([x, y]) => { if (x > y) a++; else if (y > x) b++; }); return [a, b]; };
// a sets-only result is one [1,0] or [0,1] per set (tt/models.py is_sets)
const isSets = games => !!(games && games.length) && games.every(([a, b]) => a + b === 1 && a * b === 0);
const scoreLine = games => isSets(games)
  ? (w => `${w}:${games.length - w}`)(games.filter(([a, b]) => a > b).length)
  : (games || []).map(([a, b]) => `${a}:${b}`).join(' · ');

/* ------------------------------------------------------------ state */

/* The sandbox (tt/simulate.py) as a phone sees it: /?sim=1. Every request
   asks for the sim, the way the console's sim tab does, so a sandbox phone
   can never act on the real evening. It keeps its own name and cup on this
   phone, and leaves out what reaches the outside: Telegram and pushes.
   /?sim=live is the live sim, played by real people at training: same page,
   its own name and cup on this phone, apart from both the night and the sim. */
const SIMV = (v => v === '1' || v === 'live' ? v : '')(new URLSearchParams(location.search).get('sim'));
const SIM = !!SIMV;
const simq = sep => SIM ? sep + 'sim=' + SIMV : '';

let S = null;                      // /api/state, role public
let V = null;                      // /api/me (tg only)
let skew = 0;
let busy = false;
const ME_KEY = SIM ? 'ttt_me_sim' + (SIMV === 'live' ? 'live' : '') : 'ttt_me';
let me = null;                     // web: { event, player, key } — who this phone is
let P = null;                      // web: /api/player — the key's person, scores, check-in
const ui = {
  cup: null,                       // the strip's choice; null = not chosen yet
  q: '', all: false,               // results search
  upAll: false, stAll: {}, eveAll: false,   // lists opened past their first rows
  msg: '', name: null, kind: {}, partner: {},
  pad: null,
  moment: null,                    // a result that just landed: { until, ... }
  seen: null,                      // done match ids of mine, to notice a new one
  rank: {},                        // eid -> last known rank, for "up from 3rd"
  playingKey: '',
};
const CUP_KEY = SIM ? 'ttt_cup_sim' + (SIMV === 'live' ? 'live' : '') : 'ttt_cup';
// tonight's code from the poster in the hall (/checkin?v=…): what lets this
// phone check in and act, not only look (App.venue_ok). Kept for the evening,
// and taken out of the address so a shared link does not carry it
const VENUE_KEY = 'ttt_venue';
const store = {
  get(k) { try { return JSON.parse(localStorage.getItem(k) || 'null'); } catch (e) { return null; } },
  set(k, v) { try { localStorage.setItem(k, JSON.stringify(v)); } catch (e) { } },
  del(k) { try { localStorage.removeItem(k); } catch (e) { } },
};

/* ------------------------------------------------------------ io

   The real thing talks to the server. A mockup or a test hands in its own
   object with the same four calls as window.TTT_IO. */

let venue = '';
// a poster scanned just now (the code came in with the address), as against
// a phone that has it from earlier this evening
let venueFresh = false;
const CI_SEEN = () => 'ttt_ci_seen_' + (venue || '');
// a cup's own poster (/checkin?v=…&c=<cup>): open straight on that cup's
// form, once, for this scan — the next visit is an ordinary one
let posterCup = '';
if (!SIM) try {
  const u = new URL(location.href), v = u.searchParams.get('v');
  if (v) {
    localStorage.setItem(VENUE_KEY, JSON.stringify(v));
    posterCup = (u.searchParams.get('c') || '').replace(/[^A-Za-z0-9_-]/g, '').slice(0, 20);
    venueFresh = true;
    u.searchParams.delete('v');
    u.searchParams.delete('c');
    history.replaceState(null, '', u.pathname + u.search + u.hash);
  }
  venue = JSON.parse(localStorage.getItem(VENUE_KEY) || '""') || '';
} catch (e) { }

const IO = window.TTT_IO || {
  state: () => fetch('/api/state' + simq('?')).then(r => {
    if (SIM && r.status === 404) simGone();
    return r.ok ? r.json() : null;
  }),
  me: () => INIT ? fetch('/api/me', { headers: { 'X-Tg-Init': INIT }, cache: 'no-store' })
    .then(r => (r.status === 401 || r.status === 404) ? { outside: true } : r.json()) : Promise.resolve({ outside: true }),
  act: (op, data) => fetch('/api/me', {
    method: 'POST', cache: 'no-store',
    headers: { 'Content-Type': 'application/json', 'X-Tg-Init': INIT },
    body: JSON.stringify({ op, data: data || {} }),
  }).then(async r => ({ ok: r.ok, body: await r.json().catch(() => ({})) })),
  // the web page's own door (tt/server.py phone): who this phone says it is
  player: key => fetch('/api/player' + (venue ? '?v=' + encodeURIComponent(venue) : '') + simq(venue ? '&' : '?'),
    { headers: key ? { 'X-Player': key } : {}, cache: 'no-store' })
    .then(async r => ({ ok: r.ok, status: r.status, body: await r.json().catch(() => ({})) })),
  playerAct: (key, op, data) => fetch('/api/player' + simq('?'), {
    method: 'POST', cache: 'no-store',
    headers: { 'Content-Type': 'application/json', ...(key ? { 'X-Player': key } : {}) },
    body: JSON.stringify({ op, data: data || {}, code: venue }),
  }).then(async r => ({ ok: r.ok, body: await r.json().catch(() => ({})) })),
  listen: cb => {
    let es = null, soon = null;
    const open = () => {
      try { es = new EventSource('/api/stream' + simq('?')); } catch (e) { return; }
      es.onmessage = () => { clearTimeout(soon); soon = setTimeout(cb, 250); };
      es.onerror = () => { es.close(); setTimeout(open, 4000); };
    };
    open();
  },
};

const sim = () => SIM;
async function load() {
  try {
    const web = SHELL === 'web' && IO.player;
    const [s, v, p] = await Promise.all([IO.state(), SHELL === 'tg' ? IO.me() : null,
                                         web ? IO.player(me && me.key) : null]);
    if (s) S = s;
    if (SHELL === 'tg') {
      if (v && v.outside) return outside();
      if (v) { V = v; skew = v.now - Date.now() / 1000; }
    } else if (s) {
      skew = s.now - Date.now() / 1000;
    }
    if (p && p.ok) {
      P = p.body; pushFollow();
      // moved up off a waiting list: this phone's person now has an entry
      if (me && me.key && !me.player && P.me && (P.me.entrants || []).length && S) {
        const pl = (S.players || []).find(q => q.person_id === P.me.person_id);
        if (pl) { me.player = pl.id; store.set(ME_KEY, me); }
      }
    }
    else if (p && p.status === 403 && me) { me.key = null; store.set(ME_KEY, me); }
    render();
  } catch (e) { /* hall wifi; the next push or tick catches up */ }
}

/* What the person behind this page can do: the Mini App's view, or the web
   page's own when its key is good. */
const PV = () => SHELL === 'tg' ? V : (me && me.key && P && P.me ? P : null);
const toastText = (code, fallback) => (L.t && L.t[code]) || fallback || code;

async function act(op, data, after) {
  if (busy) return false;
  busy = true;
  buzz('light');
  try {
    const web = SHELL === 'web';
    const r = web ? await IO.playerAct(me && me.key, op, data) : await IO.act(op, data);
    if (!r.ok) { toast(r.body.error || (LANG === 'de' ? 'Das hat nicht geklappt.' : 'That didn’t work.'), true); buzz('bad'); return false; }
    if (web) P = r.body.view || P; else V = r.body.view || V;
    if (after) after(r.body);
    if (web) load(); else render();
    if (r.body.toast) toast(web ? toastText(r.body.toast) : r.body.toast);
    buzz('ok');
    return true;
  } catch (e) {
    toast(LANG === 'de' ? 'Gerade keine Verbindung — versuch es gleich noch einmal.' : 'No connection right now — try again in a moment.', true);
    return false;
  } finally { busy = false; }
}

/* ------------------------------------------------------------ derive

   Where one entrant is tonight. On the Mini App the server says it
   (tt/bot.py state_of, through /api/me "tonight"); on the web page this
   works it out from /api/state in exactly the same shape, so one hero
   renders both. */

const cupOf = id => (S && S.cups || []).find(c => c.id === id) || null;
const cupName = id => (cupOf(id) || {}).name || '';
const fmtOf = cupId => {
  const c = cupOf(cupId);
  return (S.formats || []).find(f => c ? f.id === c.format_id : f.cup_id === cupId) || null;
};
const boardFor = cupId => (S && S.board || []).find(b => (b.cup_id || '') === (cupId || '')) || null;
const multiCup = () => (S && S.cups || []).length > 1;

/* Which match-slot each row waits for — tt/board.py cup_board, the `seat`
   loop. A fixture or a pairing takes a slot; two people waiting alone share
   one. The number of matches before yours is your slot. */
function slots(up) {
  const out = new Map();
  let seat = 0, half = null;
  for (const r of up) {
    if (r.kind === 'waiting') {
      if (half === null) { half = seat; out.set(r.id, seat); }
      else { out.set(r.id, half); half = null; seat += 1; }
    } else { out.set(r.id, seat); seat += 1; }
  }
  return out;
}

/* "Tisch 1–3" / "Alle Tische", in the page's language — the board sends a
   German tables_label; the numbers it is made from are right next to it. */
function tablesLabel(b) {
  if (!b) return '';
  const nums = (b.tables || []).slice().sort((x, y) => x - y);
  if (!nums.length) return L.tables('');
  if (!b.reserved && nums.length === (S.tables || []).length) return L.allTables;
  const runs = [];
  let a = nums[0], p = nums[0];
  for (const n of nums.slice(1)) { if (n === p + 1) { p = n; continue; } runs.push([a, p]); a = p = n; }
  runs.push([a, p]);
  return L.tables(runs.map(([x, y]) => x === y ? x : `${x}–${y}`).join(', '));
}

function sideOf(m, e, playerName) {
  if (m.entrant_a === e.id) return 'a';
  if (m.entrant_b === e.id) return 'b';
  // a scramble: four solo entrants, partners drawn on the spot
  return sides(m.players_a).includes(playerName) ? 'a' : 'b';
}

function record(eid) {
  let w = 0, l = 0;
  for (const m of (S.recent || [])) {
    if (m.meta && m.meta.bye) continue;
    const side = m.entrant_a === eid ? 'a' : m.entrant_b === eid ? 'b'
      : (m.meta && (m.meta.queued || []).includes(eid)) ? 'q' : null;
    if (!side || side === 'q') continue;      // a scramble's sides are players, not entrants
    if (m.winner === side) w++; else if (m.winner) l++;
  }
  return [w, l];
}

function stateOf(e, playerName) {
  const st = e.status;
  const x = { state: st, table: '', table_no: null, match: null, opponent: '', partners: [],
              label: '', best_of: '', bo: 3, need: 2, eta_min: null, position: null,
              on_deck: false, ahead: null, since: null, tables: '', won: 0, lost: 0,
              eid: e.id, cup: multiCup() ? cupName(e.cup_id) : '', cup_id: e.cup_id };
  const b = boardFor(e.cup_id);
  if (b) x.tables = tablesLabel(b);
  if (st === 'playing') {
    for (const t of S.tables) {
      const m = t.match;
      if (!m || !(m.entrant_a === e.id || m.entrant_b === e.id || ((m.meta || {}).queued || []).includes(e.id))) continue;
      const side = sideOf(m, e, playerName);
      const mine = sides(side === 'a' ? m.players_a : m.players_b);
      Object.assign(x, {
        table: tableName(t), table_no: t.number, match: m.id,
        opponent: side === 'a' ? m.b : m.a,
        partners: mine.filter(n => n !== playerName),
        label: labelL(m.label), best_of: m.scoring.detail === 'sets' ? 'Best of ' + m.scoring.best_of
          : L.bestOf(m.scoring.best_of, m.scoring.points_to),
        bo: m.scoring.best_of, pts: m.scoring.points_to, need: Math.floor(m.scoring.best_of / 2) + 1,
        sets: m.scoring.detail === 'sets',
        since: m.started_ts || null,                       // PROPOSED in match_dto
      });
      break;
    }
  } else if ((st === 'waiting' || st === 'drawn') && b) {
    const r = b.up.find(r => (r.entrants || []).includes(e.id));
    if (r) {
      const at = r.ahead ?? slots(b.up).get(r.id);         // PROPOSED: row.ahead
      Object.assign(x, { on_deck: !!r.on_deck, eta_min: r.eta_min, position: r.position, ahead: at,
                         label: labelL(r.label) === cupName(e.cup_id) ? '' : labelL(r.label) });
      if (r.kind !== 'waiting') {
        const other = (r.entrants || []).find(id => id && id !== e.id);
        const oe = (S.entrants || []).find(z => z.id === other);
        x.opponent = oe ? oe.name : (r.a === e.name ? r.b : r.a) || '';
      }
    } else if (st === 'waiting' && b.total > b.up.length) {
      // past the 24 rows the board sends: at least that many before
      x.ahead = b.up.length;
      x.ahead_more = true;
    }
  }
  [x.won, x.lost] = record(e.id);
  return x;
}

/* Most urgent first — tt/me.py _rank. */
const URGENT = { playing: 0, waiting: 1, drawn: 1, entered: 2, resting: 3, outside: 4, withdrawn: 5 };
const urgency = x => {
  const base = URGENT[x.state] ?? 9;
  if (x.state === 'waiting' || x.state === 'drawn')
    return [base, x.on_deck ? 0 : 1, x.eta_min ?? 999];
  return [base, 0, 0];
};
const byUrgency = (p, q) => { const a = urgency(p), b = urgency(q); return a[0] - b[0] || a[1] - b[1] || a[2] - b[2]; };

function tableName(t) {
  const n = String(t.name || '').trim();
  return (!n || /^Table\s+\d+$/.test(n)) ? L.table1(t.number) : n;
}

/* The person this page is about, as a list of entrant states. */
function myPlayer() {
  if (SHELL !== 'web' || !me || !S) return null;
  return (S.players || []).find(p => p.id === me.player) || null;
}
function myEntrants() {
  if (!S) return [];
  if (SHELL === 'tg') {
    const ids = new Set((V && V.tonight || []).map(x => x.eid));
    return (S.entrants || []).filter(e => ids.has(e.id));
  }
  const p = myPlayer();
  if (!p) return [];
  // every player row of this person, not only the one first checked into —
  // joining a second cup (op_self_join) makes another one of these
  const mine = new Set(p.person_id
    ? (S.players || []).filter(q => q.person_id === p.person_id).map(q => q.id)
    : [p.id]);
  return (S.entrants || []).filter(e => e.player_ids.some(id => mine.has(id)));
}
function tonight() {
  if (SHELL === 'tg') {
    // the Mini App's own list (state_of), with what the room adds to it:
    // which cup, and the tables that cup plays on
    return (V && V.tonight || []).map(x => {
      const e = S && (S.entrants || []).find(z => z.id === x.eid);
      const cup_id = x.cup_id ?? (e ? e.cup_id : '');
      return { ...x, cup_id, tables: x.tables || (S ? tablesLabel(boardFor(cup_id)) : '') };
    });
  }
  const p = myPlayer();
  if (!p) return [];
  return myEntrants().map(e => stateOf(e, p.name)).sort(byUrgency);
}
function myIds() { return new Set(myEntrants().map(e => e.id)); }
const known = () => SHELL === 'tg' ? !!V : !!myPlayer();
function isMine(m, ids) {
  if (!m) return false;
  return ids.has(m.entrant_a) || ids.has(m.entrant_b) || ((m.meta || {}).queued || []).some(q => ids.has(q));
}

/* Where an entrant stands in its standings, for "Now 2nd in group A". */
function rankOf(eid) {
  const e = (S.entrants || []).find(z => z.id === eid);
  const f = e && fmtOf(e.cup_id);
  if (!f || !f.standings) return null;
  for (const g of f.standings) {
    const r = g.rows.find(r => r.entrant_id === eid);
    if (r) return { rank: r.rank, group: f.standings.length > 1 ? labelL(g.group) : '' };
  }
  return null;
}

/* ------------------------------------------------------------ the hero

   One object, one number, three lines of text. A hero is plain data first
   (what to say), then painted (where the table is, how sharp). */

function heroData() {
  if (SHELL === 'tg' && V) {
    const ph = V.phase;
    if (ph === 'announced' || ph === 'registration') return heroBefore();
    if (ph === 'done') return heroDone();
  }
  const t = tonight();
  if (ui.moment && ui.moment.until > Date.now()) {
    // the result is the picture; what they can do next (a break, straight
    // after a match, is the usual one) is already under it
    const H = heroResult(ui.moment);
    if (t.length) H.x = t[0];
    return H;
  }
  // on a waiting list with nothing else going on tonight: where on it
  const wH = heroWait();
  if (wH && !t.some(x => ['playing', 'waiting', 'drawn', 'resting', 'entered'].includes(x.state))) return wH;
  if (!t.length) {
    if (SHELL !== 'tg') return null;
    const pend = (V.entries || []).find(e => e.status === 'pending');
    return pend
      ? { key: 'almost', kind: 'word', a: 4, big: L.almostWord, m: L.almostM, facts: [L.almostF(pend.cup)], oppL: L.tonight, opp: pend.cup }
      : { key: 'notin', kind: 'word', a: 4, big: L.notinWord, m: L.notinM, facts: [L.notinF], oppL: L.tonight, opp: '', soft: L.nothingYet };
  }
  const x = t[0];
  const H = heroFor(x);
  H.x = x;
  H.also = t.slice(1);
  return H;
}

/* On a live waiting list (tt/server.py waiting_for), or checked in alone
   waiting for a partner: the place in line is the number. */
function heroWait() {
  let w = null;
  if (SHELL === 'tg') {
    const e = V && (V.entries || []).find(e => e.status === 'waitlist');
    if (e) w = { id: e.id, cup: e.cup, place: e.place, kind: e.kind };
  } else {
    w = ((PV() || (me && me.key && P && P.me ? P : null) || {}).waiting || [])[0] || null;
  }
  if (!w) return null;
  if (w.kind === 'partner')
    return { key: 'partner', kind: 'word', a: 4, big: L.partnerWord, m: L.partnerM, facts: [L.partnerF],
      oppL: L.inCup, opp: w.cup, wl: w };
  if (w.closed)
    return { key: 'wlclosed', kind: 'word', a: 4, quiet: true, big: L.wlClosedWord, m: L.wlM,
      facts: [L.wlClosed], oppL: L.inCup, opp: w.cup, wl: w };
  return { key: 'wl' + w.place, kind: 'ahead', a: Math.min(w.place || 4, 4), big: (w.place || '•') + '.',
    m: L.wlM, facts: [w.desk ? L.wlDesk : L.wlF], oppL: L.inCup, opp: w.cup, wl: w };
}

function heroFor(x) {
  const rec = (x.won || x.lost) ? L.record(x.won, x.lost) : '';
  const facts = (...xs) => xs.filter(Boolean);
  if (x.state === 'playing') {
    return { key: 'table' + (x.table_no || x.table), kind: 'table', big: String(x.table_no ?? tableNoFromV(x) ?? '•'),
      m: L.yourTable + (x.table && !/^(Tisch|Table) \d+$/.test(x.table) ? ' · ' + x.table : ''),
      facts: facts(x.since ? L.since(hhmm(x.since)) : '', x.best_of, x.label, x.partners.length ? L.with(x.partners.map(first).join(', ')) : ''),
      oppL: L.against, opp: nice(x.opponent) };
  }
  if (((PV() || {}).ko || {})[x.eid] === 'done' && x.state !== 'playing') {
    // open play was cut to a knockout without them, and the rest are done
    return { key: 'kodone', kind: 'word', a: 4, quiet: true, big: L.koThanks, m: L.koOutH, facts: [L.koDoneF],
      oppL: L.recordWord, opp: rec ? `${x.won} : ${x.lost}` : '', soft: L.nothingYet };
  }
  if (x.state === 'waiting' || x.state === 'drawn') {
    if (x.on_deck) {
      return { key: 'next', kind: 'next', big: L.nextWord, m: L.nextM, facts: facts(L.stayClose, x.tables, x.label),
        oppL: L.against, opp: nice(x.opponent), soft: x.opponent ? '' : L.open };
    }
    if (x.ahead != null) {
      return { key: 'ahead' + x.ahead, kind: 'ahead', a: Math.min(x.ahead, 4), big: x.ahead + (x.ahead_more ? '+' : ''),
        m: L.ahead(x.ahead), facts: facts(x.tables, x.label, rec),
        oppL: L.nextAgainst, opp: nice(x.opponent), soft: x.opponent ? '' : L.toBeDrawn };
    }
    // in the draw, nothing for them right now: between rounds, or waiting
    // for the other half of a bracket
    return { key: 'later', kind: 'word', a: 4, big: L.laterWord, m: L.laterM, facts: facts(L.laterF, x.label),
      oppL: L.recordWord, opp: x.won || x.lost ? `${x.won} : ${x.lost}` : '', soft: L.nothingYet };
  }
  if (x.state === 'resting') {
    return { key: 'rest', kind: 'word', a: 4, quiet: true, big: L.pauseWord, m: L.pauseM,
      facts: [SHELL === 'tg' ? L.pauseFtg : PV() ? L.pauseFweb : L.pauseF], oppL: L.recordWord, opp: rec ? `${x.won} : ${x.lost}` : '', soft: L.nothingYet };
  }
  if (x.state === 'withdrawn' && ((PV() || {}).break_out || []).includes(x.eid)) {
    // the break ran over while somebody waited: not "home", and they can come back
    return { key: 'gone', kind: 'word', a: 4, quiet: true, big: L.pauseWord, m: L.brkLostH, facts: [L.brkLostF],
      oppL: L.recordWord, opp: rec ? `${x.won} : ${x.lost}` : '', soft: L.nothingYet };
  }
  if (x.state === 'withdrawn') {
    return { key: 'gone', kind: 'word', a: 4, quiet: true, big: L.goneWord, m: L.goneM, facts: [L.goneF],
      oppL: L.recordWord, opp: rec ? `${x.won} : ${x.lost}` : '', soft: L.nothingYet };
  }
  const cup = x.cup || cupName(x.cup_id) || '';
  if (x.state === 'entered') {
    return { key: 'soon', kind: 'word', a: 4, big: L.soonWord, m: L.soonM, facts: facts(L.soonF, x.tables),
      oppL: L.inCup, opp: cup };
  }
  return { key: 'in', kind: 'word', a: 4, big: L.inWord, m: L.inM, facts: [L.inF], oppL: L.inCup, opp: cup };
}

/* The Mini App's state_of names the table ("Tisch 3") but not its number;
   until it sends table_no (PROPOSED), the table marked mine has it. */
function tableNoFromV(x) {
  const t = (V && V.tables || []).find(t => t.mine);
  if (t) return t.number;
  const m = String(x.table || '').match(/(\d+)\s*$/);
  return m ? +m[1] : null;
}

function heroResult(mo) {
  return { key: 'result' + mo.id, kind: 'result', a: 4, big: `${mo.sets[0]}–${mo.sets[1]}`,
    m: mo.won ? L.won : L.lost, facts: mo.rankLine.length ? mo.rankLine : [scoreLine(mo.games)],
    oppL: L.played, opp: nice(mo.opponent) };
}

function heroBefore() {
  const ev = V.event;
  const left = ev.starts_ts ? ev.starts_ts - (Date.now() / 1000 + skew) : null;
  const cups = (V.entries || []).map(e => e.cup).filter(Boolean);
  const H = { key: 'before', kind: 'word', a: 4, big: '', m: '', facts: [ev.when].filter(Boolean),
    oppL: L.entered, opp: cups.join(' & '), soft: L.nothingYet };
  if (left && left > 0) {
    const d = Math.floor(left / 86400), h = Math.floor(left / 3600), m = Math.max(1, Math.floor(left / 60));
    Object.assign(H, d >= 1 ? { big: String(d), m: L.daysTo(d) } : h >= 1 ? { big: String(h), m: L.hoursTo(h) } : { big: String(m), m: L.minsTo(m) });
    H.kind = 'count';
    H.key = 'before' + H.big;
  } else {
    Object.assign(H, { big: L.soonWord, m: L.soonM });
  }
  return H;
}

function heroDone() {
  const t = V.tonight || [];
  const w = t.reduce((n, x) => n + (x.won || 0), 0), l = t.reduce((n, x) => n + (x.lost || 0), 0);
  const places = (V.places || []).map(p => p.replace(/^\W+\s*/u, ''));
  return { key: 'done', kind: 'word', a: 2, big: L.thanksWord, m: L.thanksM,
    facts: places.length ? places : [], oppL: L.tonight, opp: w || l ? `${w} : ${l}` : '', soft: L.nothingYet };
}

/* Where the table sits, how big, how sharp. It is always the table, only
   out of focus: each match before yours brings it a little closer. */
function geom(H, W) {
  const r = 1.2;
  if (H.kind === 'table') {
    const w = Math.min(226, W - 120), h = w * r;
    return { x: (W - w) / 2, y: 58, w, h, b: 0, lines: .9, sharp: true, ny: 58 + h * .5 - 74 };
  }
  if (H.kind === 'next') { const w = 250; return { x: (W - w) / 2 + 34, y: 54, w, h: w * r, b: 5, lines: .55 }; }
  const a = Math.max(0, Math.min(H.a ?? 4, 4));
  const w = [250, 240, 230, 220, 210][a];
  return { x: (W - w) / 2 + 46, y: 58 + a * 6, w, h: w * r,
    b: H.kind === 'result' ? 30 : [9, 18, 27, 35, 42][a], lines: H.quiet ? .35 : .5 };
}

/* Write a block only when what it shows has changed. Every push from the
   room (any score at any table) redraws the page; rebuilding blocks that came
   out the same threw away their DOM, re-ran paint.js over every button and
   made the phone lay out and paint it all again. Now an unchanged block is
   left alone, and keeps its scroll, its open folds and its focus. */
function put(el, html) {
  if (!el || el._html === html) return false;
  // what was opened stays open (the guide's lines, a hint, a fold)
  const open = new Set([...el.querySelectorAll('details[open] > summary')].map(x => x.textContent));
  el.innerHTML = html;
  el._html = html;
  if (open.size) el.querySelectorAll('details > summary').forEach(x => { if (open.has(x.textContent)) x.parentNode.open = true; });
  return true;
}

let lastKey = null, pulled = false;
function paintHero(H, entering) {
  const hero = $('hero');
  hero.hidden = !H;
  if (!H) { lastKey = null; return; }
  const W = hero.clientWidth || Math.min(innerWidth, 460);
  const g = geom(H, W), o = $('obj');
  // The table is drawn at its own size and moved by transform, the GPU's job:
  // its paint is drawn once, not once per frame. A change of size is played
  // backwards (FLIP): the box takes the new size at once, a scale makes it
  // look as it did, and the scale runs back to 1, so at rest the paint is
  // drawn 1:1, exactly as before. (A blur is drawn before the scale.)
  const put1 = (k, v) => { if (o.style.getPropertyValue(k) !== String(v)) o.style.setProperty(k, v); };
  const write = (gg, s) => {
    put1('--w', gg.w + 'px'); put1('--h', gg.h + 'px');
    const px = v => Math.round(v * devicePixelRatio) / devicePixelRatio + 'px';   // whole device pixels: a layer between them is resampled soft
    put1('--x', px(gg.x)); put1('--y', px(gg.y));
    put1('--s', s.toFixed(4)); put1('--b', (gg.b / s).toFixed(1) + 'px');
  };
  const still = fn => { o.style.transition = 'none'; fn(); void o.offsetWidth; o.style.removeProperty('transition'); };
  const set = (gg, from) => {
    put1('--lines', gg.lines);
    const cw = parseFloat(o.style.getPropertyValue('--w')) || 0;
    if (!from && cw && Math.abs(cw - gg.w) > .5) {
      // where it is on screen right now, mid-move or not
      const cs = getComputedStyle(o);
      const m = cs.transform && cs.transform !== 'none' ? new DOMMatrix(cs.transform) : null;
      const b = parseFloat((cs.filter.match(/blur\(([\d.]+)px\)/) || [])[1]) || 0;
      if (m) from = { x: m.e, y: m.f, s: m.a * cw / gg.w, b: b * m.a };
    }
    if (from) still(() => write({ w: gg.w, h: gg.h, x: from.x, y: from.y, b: from.b }, from.s));
    write(gg, 1);
  };
  if (entering && !reduced()) {
    // the focus pull: start far away and soft, then come in
    put1('--lines', 0);
    still(() => write({ ...g, x: g.x + 30, y: g.y + 30, b: 60 }, .8));
    requestAnimationFrame(() => requestAnimationFrame(() => setTimeout(() => set(g), 60)));
  } else set(g);
  o.classList.toggle('sharp', !!g.sharp);

  const changed = H.key !== lastKey;
  const n = $('num');
  if (changed || entering) {
    n.className = 'num' + ({ next: ' word', word: ' word', result: ' score' }[H.kind] || '') + (g.sharp ? ' on' : '') + (!reduced() ? ' in' : '');
    n.style.removeProperty('font-size');
    n.innerHTML = [...H.big].map((c, k) => `<span style="animation-delay:${(entering ? 250 : 0) + k * 70}ms">${c === ' ' ? '&nbsp;' : esc(c)}</span>`).join('');
    // once the last letter is in, the number is still and may wear its chalk
    const last = n.lastElementChild;
    if (last && n.classList.contains('in')) last.addEventListener('animationend', () => { if (n.lastElementChild === last) n.classList.remove('in'); }, { once: true });
    fit(n, W);
  }
  if (g.sharp) n.style.setProperty('--ny', g.ny + 'px');

  const lab = $('lab');
  lab.className = 'lab' + (g.sharp ? ' center' : '');
  lab.style.setProperty('--ly', (g.sharp ? g.y + g.h + 20 : 318) + 'px');
  put(lab, `<span class="m">${esc(H.m)}</span>${H.facts.length
    ? `<span class="f micro">${H.facts.map(esc).join('<i>·</i>')}</span>` : ''}`);
  put($('opp'), `<span class="micro">${esc(H.oppL)}</span>${H.opp
    ? `<b>${esc(H.opp)}</b>` : `<b class="soft">${esc(H.soft || '')}</b>`}`);

  const name = SHELL === 'tg' ? (V.me.name || V.me.first) : (myPlayer() || {}).name;
  put($('who'), `<span>${esc(name || '')}${H.x && H.x.cup ? ' · ' + esc(H.x.cup) : ''}</span>${SHELL === 'web'
    ? `<button type="button" data-act="not-me">${esc(L.notYou)}</button>` : ''}`);

  if (changed && H.kind === 'table' && lastKey !== null) buzz('call');
  lastKey = H.key;
}

/* Long words ("Daheim", "Heute nicht") and two-digit numbers ("20 hours")
   shrink to the width; a word keeps air on its right. */
function fit(n, W) {
  if (n.classList.contains('on')) return;            // a table number sits inside the table
  const room = n.classList.contains('word') ? W - 80 : W - 44;
  const w = n.scrollWidth;
  if (w > room) n.style.fontSize = Math.floor(parseFloat(getComputedStyle(n).fontSize) * room / w) + 'px';
}

/* Under the hero: the person's other entries, and (Mini App) what they can do. */
function also(H) {
  if (!H || !H.also || !H.also.length) return '';
  // an entry on a break or gone home can be brought back from here too,
  // not only when it happens to be the most urgent one
  const back = o => !PV() || !ownBreaks(PV(), o.eid) ? ''
    : o.state === 'resting' ? ` <button class="link" data-act="rest" data-eid="${esc(o.eid)}" data-on="">${esc(L.back)}</button>`
    : o.state === 'withdrawn' ? ` <button class="link" data-act="leave" data-eid="${esc(o.eid)}" data-on="">${esc(L.stay)}</button>` : '';
  return `<div class="also">${H.also.map(o => `<div><b>${esc(o.cup || cupName(o.cup_id))}</b><span class="st2">${shortState(o)}${back(o)}</span></div>`).join('')}</div>`;
}
function shortState(o) {
  if (o.state === 'playing') return `<span class="red">${esc(L.nowAt(o.table))}</span>`;
  if (o.state === 'resting') return `<span>${esc(L.paused)}</span>`;
  if (o.state === 'withdrawn') return `<span>${esc(L.gone)}</span>`;
  if (o.on_deck) return `<span class="red">${esc(L.onDeck)}</span>`;
  if (o.ahead != null) return `<span>${esc(L.aheadShort(o.ahead))}</span>`;
  return `<span>${esc(L.inDraw)}</span>`;
}

/* The web page, once it knows who you are: the way onto Telegram for your
   table calls (tt/bot.py links you on /start c_<event>_<player>). The same
   offer the console's public view makes; never in the sandbox. */
function tgOffer() {
  const p = myPlayer();
  const bot = S && S.telegram && S.telegram.on && S.telegram.username;
  if (!p || !bot || new URLSearchParams(location.search).has('sim')) return '';
  if (S.phase !== 'doors' && S.phase !== 'live') return '';
  const href = `https://t.me/${encodeURIComponent(bot)}?start=c_${encodeURIComponent(((S.event && S.event.id) || '') + '_' + p.id)}`;
  return `<div class="acts tg-offer"><p class="note">${esc(L.tgOffer)}</p>
      <a class="btn ghost" href="${href}" target="_blank" rel="noopener">${esc(L.tgGo)} →</a></div>`;
}

/* Calls on this phone: Web Push (tt/push.py, static/sw.js). Offered once the
   page knows who you are; Telegram stays the other way to the same calls. */
const pushable = () => 'serviceWorker' in navigator && 'PushManager' in window && 'Notification' in window;
const isIOS = () => /iP(hone|ad|od)/.test(navigator.userAgent) || (navigator.platform === 'MacIntel' && navigator.maxTouchPoints > 1);
const standalone = () => matchMedia('(display-mode: standalone)').matches || navigator.standalone === true;
let pushSub = null;
/* A hint with nothing to press right here (add the page to the home screen,
   allow notifications, the Telegram way) is one quiet line that opens. */
function tip(head, body) {
  return `<details class="tip"><summary>${esc(head)}<i aria-hidden="true">+</i></summary>${body}</details>`;
}
const tgTip = tgLink => tgLink ? tip(L.tgGo, tgLink) : '';
function callCard() {
  const tgLink = tgOffer();
  if (!PV()) return tgTip(tgLink);          // nobody to call yet
  if (!P || !P.push_key || sim() || !S || !(S.phase === 'doors' || S.phase === 'live')) return tgTip(tgLink);
  if (pushSub) return `<div class="acts"><p class="note">✓ ${esc(L.callOn)}</p>
      <button class="link" data-act="push-off">${esc(L.callOff)}</button></div>`;
  if (!pushable()) return isIOS() && !standalone()
    ? tip(L.callH, `<p class="note">${esc(L.iosAdd)}</p>` + tgLink) : tgTip(tgLink);
  if (Notification.permission === 'denied') return tip(L.callH, `<p class="note">${esc(L.callBlocked)}</p>` + tgLink);
  const bot = tgLink ? (tgLink.match(/href="([^"]+)"/) || [])[1] : '';
  return `<div class="acts tg-offer"><p class="note"><b>${esc(L.callH)}</b> — ${esc(L.callP)}</p>
      <button class="btn red wide" data-act="push-on">${esc(L.callGo)}</button>
      ${bot ? `<a class="link" href="${bot}" target="_blank" rel="noopener">${esc(L.orTg)} →</a>` : ''}</div>`;
}
const keyBytes = k => Uint8Array.from(atob(k.replace(/-/g, '+').replace(/_/g, '/') + '='.repeat((4 - k.length % 4) % 4)), c => c.charCodeAt(0));
async function pushInit() {
  if (SHELL !== 'web' || !pushable() || sim()) return;
  try {
    const reg = await navigator.serviceWorker.register('/sw.js');
    pushSub = await reg.pushManager.getSubscription();
    render();
  } catch (e) { /* no service worker here (plain http, private mode): no calls, nothing else changes */ }
}
async function pushOn() {
  try {
    if (await Notification.requestPermission() !== 'granted') { toast(L.callBlocked, true); return render(); }
    const reg = await navigator.serviceWorker.ready;
    let sub = await reg.pushManager.getSubscription();
    // one made for another server's key (this one was reinstalled) cannot be used
    if (sub && sub.options && sub.options.applicationServerKey
        && keyB64(sub.options.applicationServerKey) !== P.push_key) { await sub.unsubscribe(); sub = null; }
    if (!sub) sub = await reg.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: keyBytes(P.push_key) });
    if (await act('push_subscribe', { sub: sub.toJSON(), lang: LANG })) { pushSub = sub; ui.pushFor = me && me.key; }
    render();
  } catch (e) { toast(String(e.message || e), true); }
}
const keyB64 = buf => btoa(String.fromCharCode(...new Uint8Array(buf))).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');
async function pushOff(quiet) {
  const sub = pushSub;
  pushSub = null;
  ui.pushFor = null;
  if (!sub) return;
  if (me && me.key) await IO.playerAct(me.key, 'push_unsubscribe', { endpoint: sub.endpoint }).catch(() => { });
  try { await sub.unsubscribe(); } catch (e) { }
  if (!quiet) { toast(toastText('push_off')); render(); }
}
/* Calls already on and a name picked (again, or a different one): the
   server hears whose phone this is now. */
function pushFollow() {
  if (!pushSub || !me || !me.key || ui.pushFor === me.key || !IO.playerAct) return;
  ui.pushFor = me.key;
  IO.playerAct(me.key, 'push_subscribe', { sub: pushSub.toJSON(), lang: LANG }).catch(() => { });
}

/* The evening in a few lines: once per evening, and whenever asked. "Got
   it" remembers which lines were read, so the card comes back by itself
   only when a new one turns up — joining a cup that takes scores, say.
   A line going away (the queue closing for a knockout) needs nobody's
   attention. */
const GUIDE_KEY = () => 'ttt_guide_' + ((S && S.event && S.event.id) || '');
function guideSteps() {
  const v = PV();
  const r = (v && v.rules) || {};
  // a bracket the desk scores still has something to say: report the result
  if (!v || !(r.queue || r.scores || r.entered)) return [];
  const push = SHELL === 'web' && P && P.push_key;
  // [key, [headline, detail], section]: the key is what "Got it" remembers
  // breaks are theirs only where they check themselves in
  const own = r.queue && (!r.breaks || r.breaks.length);
  // open play: the break goes with the line, first thing; elsewhere it waits below
  const first = r.open_play ? (own ? ['g1op', L.g1op] : ['g1opDesk', L.g1opDesk]) : ['g1', L.g1];
  return [r.queue && [...first, 'gsPlay'], r.balanced && ['gBal', L.gBal, 'gsPlay'],
          (v.challenges || []).length && ['gCh', L.gCh, 'gsPlay'],
          ['g2', L.g2(push), 'gsPlay'],
          r.scores ? ['g3:' + (r.auto_min || 0), L.g3(r.auto_min), 'gsAfter'] : ['g3desk', L.g3desk, 'gsAfter'],
          r.scores && ['g6', L.g6, 'gsAfter'],
          own && !r.open_play && ['g4', L.g4, 'gsIf'],
          r.queue && r.scores && ['g5', L.g5, 'gsIf']].filter(Boolean);
}
function guideSeen() {
  const seen = store.get(GUIDE_KEY());
  return Array.isArray(seen) ? seen : seen ? null : [];   // null: read before lines were kept
}
function guide() {
  const steps = guideSteps();
  if (!steps.length) return '';
  const seen = guideSeen();
  // the full guide is behind the ? only; a first visit gets intro() instead
  if (!ui.guide) return '';
  const part = sec => {
    const xs = steps.filter(x => x[2] === sec);
    // the headlines are the guide; each one's detail opens under it on a tap
    return xs.length ? `<h5>${esc(L[sec])}</h5><ul>${xs.map(([, [t, d]]) => d
      ? `<li><details><summary><b>${esc(t)}</b><i aria-hidden="true">+</i></summary><span>${esc(d)}</span></details></li>`
      : `<li><b>${esc(t)}</b></li>`).join('')}</ul>` : '';
  };
  return `<div class="card2 guide" id="guide"><h4>${esc(L.guideH)}</h4>${part('gsPlay') + part('gsAfter') + part('gsIf')}
    <div class="acts flush"><button class="btn ghost small" data-act="guide-ok">${esc(L.gotIt)}</button></div></div>`;
}
function howLink() {
  return guideSteps().length ? `<p class="howlink"><button class="link" data-act="guide-open">${esc(L.howLink)}</button></p>` : '';
}

function actions(H) {
  const v = PV();
  const offer = SHELL === 'web' ? callCard() : '';
  if (H && H.wl && SHELL === 'web' && me && me.key)
    return `<div class="acts"><button class="btn ghost small" data-act="unwait" data-id="${esc(H.wl.id)}">${esc(L.unwait)}</button></div>` + offer;
  if (!v || !H || !H.x) return offer;
  const x = H.x;
  return flow(x, v) + actionButtons(v, x, offer);
}

/* The evening as three steps — Warten, Spielen, Ergebnis — with the one
   they are on lit and one sentence for it. It follows them, so there is
   nothing to read ahead and nothing to close. */
function flow(x, v) {
  // after open play's cut: say where they stand, once, above anything else
  const ko = (v.ko || {})[x.eid];
  if (ko === 'free' && x.state !== 'playing') {
    const me = (S.entrants || []).find(e => e.id === x.eid), pl = !!me && me.player_ids.length > 1;
    return `<div class="brk"><b>${esc(L.koOutH)}</b><span>${esc(ko === 'free' ? L.koFree(pl) : L.koDone(pl))}</span></div>`;
  }
  const r = v.rules || {};
  const own = ownBreaks(v, x.eid);
  const mine = (v.reported || []).some(c => !c.fix), theirs = (v.confirm || []).some(c => !c.fix);
  let at = -1, line = '';
  if (x.state === 'playing') {
    if (mine || theirs) { at = 2; line = theirs ? L.fTheirs : L.fMine(v.auto_min); }
    else { at = 1; line = L.fPlay(v.scores); }
  } else if (x.state === 'resting') { at = 0; line = L.fRest(own); }
  else if (x.state === 'waiting' || x.state === 'drawn') { at = 0; line = x.on_deck ? L.fNext(own) : L.fWait(own); }
  if (at < 0 || (!r.queue && x.state !== 'playing')) return '';
  return `<div class="flow${x.state === 'resting' ? ' quiet' : ''}"><ol>${L.fSteps.map((t, i) =>
    `<li class="${i < at ? 'done' : i === at ? 'on' : ''}"${i === at ? ' aria-current="step"' : ''}>${esc(t)}</li>`).join('')}</ol>${
    line ? `<p>${esc(line)}</p>` : ''}</div>`;
}

/* First visit only: the three rules that count. Gone with Verstanden, or
   on its own once they have been called to a table and it has been up for
   at least five minutes — and never back by itself (round 2). */
const INTRO_KEY = () => 'ttt_intro_' + ((S && S.event && S.event.id) || '');
const INTRO_MIN = 5 * 60 * 1000;
const INTRO_READ = 4000;
let introShown = false;   // fade in once per page, not on every repaint
function intro() {
  const v = PV();
  if (!v || !(v.rules || {}).entered) return '';
  let st = store.get(INTRO_KEY()) || {};
  if (st.done) return '';
  const now = Date.now();
  if (!st.t) st.t = now;
  if (tonight().some(x => x.state === 'playing')) st.called = true;
  if (st.called && now - st.t >= INTRO_MIN) st.done = true;
  store.set(INTRO_KEY(), st);
  if (st.done) return '';
  const r = v.rules || {};
  // Fordern only where a cup of theirs takes challenges: there is a button to press
  const ch = (v.challenges || [])[0];
  const che = ch && (S.entrants || []).find(e => e.id === ch.eid);
  const lines = [L.iCalled, L.iResult(r.scores), (r.breaks || []).length ? L.iBreak : ''].filter(Boolean).map(esc)
    .concat(ch ? [L.iCh(!!che && che.player_ids.length > 1)] : []);
  // shown on its own over a blurred page; Verstanden sits under the text and
  // only takes a tap once there has been time to read it (counted from the
  // first showing, so a re-render does not restart the wait)
  const left = Math.max(0, st.t + INTRO_READ - now);
  if (left) setTimeout(() => { if (!document.querySelector('.intro-veil .btn[disabled]')) return; render(); }, left + 50);
  const fresh = !introShown; introShown = true;
  return `<div class="intro-veil${fresh ? ' fresh' : ''}" role="dialog" aria-modal="true"><div class="card2 intro"><h4>${esc(L.iH)}</h4><ol>${lines.map(t => `<li><span>${t}</span></li>`).join('')}</ol>
    <button class="btn red intro-ok${left ? ' wait' : ''}" data-act="intro-ok"${left ? ` disabled style="--read:${INTRO_READ}ms;--gone:-${INTRO_READ - left}ms"` : ''}><span>${esc(L.iOk)}</span></button></div></div>`;
}

/* Whether this entry's breaks and going home are the player's own: on the
   web page only in cups where players check themselves in (rules.breaks);
   the Mini App has always had them. */
const ownBreaks = (v, eid) => !(v && v.rules && v.rules.breaks) || v.rules.breaks.includes(eid);

/* At a table, where players take their own breaks (round 2): a break that
   starts once this match is over, and — asked once more — leaving now,
   which gives the table back and puts the other side first in line. */
function away(v, x, entered) {
  if (!ownBreaks(v, x.eid)) return '';
  const me = (S.entrants || []).find(e => e.id === x.eid);
  const pl = !!me && me.player_ids.length > 1;
  if (ui.leaveAsk === x.eid) return `<div class="leaveq"><b>${esc(L.lvH(pl))}</b>
      <p>${esc(L.lvQ(nice(x.opponent), pl))}</p>
      <div class="acts"><button class="btn red wide" data-act="leave-now">${esc(L.lvYes(pl))}</button>
        <button class="btn ghost" data-act="leave-ask" data-eid="">${esc(L.lvNo)}</button></div></div>`;
  const resting = !!me && me.resting;
  return `<div class="away">${resting
      ? `<span class="note">${esc(L.paAfterOn(pl))}</span><button class="link" data-act="rest" data-eid="${esc(x.eid)}" data-on="">${esc(L.lvNo)}</button>`
      : `<button class="link" data-act="rest" data-eid="${esc(x.eid)}" data-on="1">${esc(L.paAfter)}</button>`}${
    entered ? '' : `<button class="link" data-act="leave-ask" data-eid="${esc(x.eid)}">${esc(L.lvGo(pl))}</button>`}</div>`;
}

/* The clock only asks (round 2). A match that has run long with nothing
   entered: its players are asked whether they are done; the entry next up
   may free a table of their cup that looks empty. Nothing happens unless
   somebody answers. */
const SNOOZE = 10 * 60;
const longFor = (b, r) => !!(b && b.overdue_after && r && r.started_ts && !r.entered
  && Date.now() / 1000 + skew - r.started_ts > b.overdue_after);
function doneQ(x) {
  const b = boardFor(x.cup_id);
  const r = b && (b.playing || []).find(p => p.id === x.match);
  if (!longFor(b, r)) return '';
  const until = +(store.get('ttt_snooze_' + x.match) || 0);
  if (until > Date.now() / 1000) return '';
  const me = (S.entrants || []).find(e => e.id === x.eid);
  const pl = !!me && me.player_ids.length > 1;
  const min = Math.round((Date.now() / 1000 + skew - r.started_ts) / 60);
  if (ui.npAsk === x.match) return `<div class="leaveq"><b>${esc(L.npH)}</b><p>${esc(L.npQ(pl))}</p>
      <div class="acts"><button class="btn red wide" data-act="not-played">${esc(L.npYes)}</button>
        <button class="btn ghost" data-act="np-ask" data-m="">${esc(L.lvNo)}</button></div></div>`;
  return `<div class="leaveq done"><b>${esc(L.dqH(pl))}</b><p>${esc(L.dqP(min))}</p>
      <div class="acts"><button class="btn red wide" data-act="pad">${esc(L.report)}</button></div>
      <div class="away"><button class="link" data-act="snooze" data-m="${esc(x.match)}">${esc(L.dqStill(pl))}</button>
        <button class="link" data-act="np-ask" data-m="${esc(x.match)}">${esc(L.npGo)}</button></div></div>`;
}
function emptyQ(x) {
  if (!x.on_deck && x.position !== 1) return '';
  const b = boardFor(x.cup_id);
  const r = b && (b.playing || []).find(p => longFor(b, p));
  if (!r) return '';
  const t = S.tables.find(t => t.number === r.table);
  const name = t ? tableName(t) : L.table1(r.table);
  const min = Math.round((Date.now() / 1000 + skew - r.started_ts) / 60);
  const me = (S.entrants || []).find(e => e.id === x.eid);
  const pl = !!me && me.player_ids.length > 1;
  if (ui.tfAsk === r.table) return `<div class="leaveq"><b>${esc(L.tfSure)}</b><p>${esc(L.tfQ)}</p>
      <div class="acts"><button class="btn red wide" data-act="table-free" data-t="${r.table}">${esc(L.tfYes(name))}</button>
        <button class="btn ghost" data-act="tf-ask" data-t="">${esc(L.lvNo)}</button></div></div>`;
  return `<div class="leaveq done"><b>${esc(L.tfH(name))}</b><p>${esc(L.tfP(min, pl))}</p>
      <div class="acts"><button class="btn ghost" data-act="tf-ask" data-t="${r.table}">${esc(L.tfGo(name))}</button></div></div>`;
}

function actionButtons(v, x, offer) {
  if (x.state === 'playing' && v.scores) {
    const q = doneQ(x);
    if (q) return q + offer;
  }
  if ((x.state === 'waiting' || x.state === 'drawn') && (v.rules || {}).scores) offer = emptyQ(x) + offer;
  if (x.state === 'playing') {
    // the other side never came: offered once they have had time to
    const after = (v.no_show_after || 180), now = Date.now() / 1000 + skew;
    const noShow = x.since && now - x.since > after
      ? `<button class="btn ghost small" data-act="no-show" data-opp="${esc(nice(x.opponent))}">${esc(L.noShow)}</button>` : '';
    if (!v.scores) return (noShow ? `<div class="acts">${noShow}</div>` : '') + away(v, x, false) + offer;
    const mine = (v.reported || []).find(c => !c.fix);
    const line = mine && (mine.counts_at ? L.reportedAuto(scoreLine(mine.games), hhmm(mine.counts_at))
      : SHELL === 'tg' ? L.reported(scoreLine(mine.games), nice(x.opponent)) : L.reportedWait(scoreLine(mine.games)));
    // the last report was disputed: both sides see it until one enters again
    const dsp = !mine && v.disputed;
    const de = dsp && (S.entrants || []).find(z => z.id === x.eid);
    const dpl = !!de && de.player_ids.length > 1;
    const dwon = dsp && setsOf(v.disputed.games)[0] > setsOf(v.disputed.games)[1];
    const dline = dsp ? `<div class="disputed"><b>${esc((v.disputed.mine ? L.dMine : L.dTheirs)(
        nice(x.opponent), dwon, scoreLine(v.disputed.games), dpl))}</b><span>${esc(L.dAgain)}</span></div>` : '';
    return dline + (mine
      ? `<div class="acts"><p class="note">${esc(line)}</p>
          <button class="btn ghost small" data-act="withdraw" data-id="${esc(mine.id)}">${esc(L.withdraw)}</button></div>`
      : `<div class="acts"><button class="btn red wide" data-act="pad">${esc(L.report)}</button>${noShow}</div>`) + away(v, x, !!mine) + offer;
  }
  // the place went to the waiting list: say why, and the way back (round 2)
  if (x.state === 'withdrawn' && (v.break_out || []).includes(x.eid)) {
    const lim = (v.break_limit || []).includes(x.cup_id);
    const m2 = (S.entrants || []).find(e => e.id === x.eid);
    const p2 = !!m2 && m2.player_ids.length > 1;
    return `<div class="brk"><b>${esc(L.brkLostH)}</b><span>${esc(L.brkLost(p2))}</span></div><div class="acts">
      <button class="btn wide" data-act="leave" data-eid="${esc(x.eid)}" data-on="">${esc(lim ? L.brkBack : L.back)}</button></div>` + offer;
  }
  if ((v.ko || {})[x.eid] === 'done' && x.state !== 'playing') return offer;   // nothing left to do tonight
  if (!ownBreaks(v, x.eid)) return offer;
  // somebody waits for a place in this cup: a break is ten minutes at most
  // (round 2), and usually not needed — say how long until they are up
  const limited = (v.break_limit || []).includes(x.cup_id);
  const me = (S.entrants || []).find(e => e.id === x.eid);
  const pl = !!me && me.player_ids.length > 1;
  if (x.state === 'waiting' || x.state === 'drawn' || x.state === 'entered') {
    if (limited && ui.restAsk === x.eid) {
      // the advice follows the time they have: up next — a break is what
      // keeps the wall from calling them in vain; otherwise only the facts,
      // and how long they need is theirs to judge
      const soon = x.on_deck || (x.eta_min != null && x.eta_min <= 3);
      const pause = `<button class="btn ${soon ? 'red wide' : 'ghost'}" data-act="rest" data-eid="${esc(x.eid)}" data-on="1">${esc(L.pause)}</button>`;
      const stay = `<button class="btn ghost" data-act="rest-ask" data-eid="">${esc(soon ? L.lvNo : L.rsNo(pl))}</button>`;
      const text = soon ? L.rsSoon(pl) : L.rsQ(x.eta_min, x.position, pl);
      return `<div class="leaveq"><b>${esc(L.rsH(pl))}</b><p>${esc(text)}</p>
        <div class="acts">${soon ? pause + stay : stay + pause}</div></div>` + offer;
    }
    return `<div class="acts"><button class="btn ghost small" data-act="${limited ? 'rest-ask' : 'rest'}" data-eid="${esc(x.eid)}" data-on="1">${esc(L.pause)}</button></div>` + offer;
  }
  if (x.state === 'resting') {
    const until = (v.breaks || {})[x.eid];
    const soon = until && until - (Date.now() / 1000 + skew) < 120;
    return (until ? `<div class="brk${soon ? ' soon' : ''}"><b>${esc(L.brkUntil(hhmm(until)))}</b><span>${esc(L.brkWhy(pl))}</span></div>` : '') + `<div class="acts">
      <button class="btn wide" data-act="rest" data-eid="${esc(x.eid)}" data-on="">${esc(L.back)}</button>
      <button class="btn ghost" data-act="leave" data-eid="${esc(x.eid)}" data-on="1">${esc(L.leave)}</button></div>`;
  }
  if (x.state === 'withdrawn') {
    const lost = (v.break_out || []).includes(x.eid);
    return (lost ? `<div class="brk"><b>${esc(L.brkLostH)}</b><span>${esc(L.brkLost(pl))}</span></div>` : '') + `<div class="acts">
      <button class="btn wide" data-act="leave" data-eid="${esc(x.eid)}" data-on="">${esc(lost ? (limited ? L.brkBack : L.back) : L.stay)}</button></div>`;
  }
  return offer;
}

/* A score the other side reported, waiting for this person: it needs them,
   so it goes first. */
function claims() {
  const v = PV();
  if (!v) return '';
  // a challenge waiting for this side's answer comes first: it expires
  const inc = (v.challenges || []).map(x => x.mine).filter(c => c && c.incoming && c.state === 'open');
  return unconfirmedCard(v) + inc.map(c => `<div class="ask">
    <div class="micro">⚔️ ${esc(L.chH)}</div>
    <div class="sc" style="font-size:22px">${esc(L.chInBy(nice(c.other)))}</div>
    <div>${esc(L.chInQ)}</div>
    <div class="row">
      <button class="btn" data-act="ch-answer" data-id="${c.id}" data-yes="1">${esc(L.chYes)}</button>
      <button class="btn no" data-act="ch-answer" data-id="${c.id}" data-yes="">${esc(L.chNo)}</button>
    </div></div>`).join('') + (v.confirm || []).map(c => {
    if (c.fix) {
      // a correction asked for: what it would become, said as an outcome
      // for this side, and what is entered now, underneath
      const fpl = myPair(), was = setsOf(c.was || []);
      return `<div class="ask verdict-card${c.sets[0] > c.sets[1] ? '' : ' lost'}">
    <div class="micro">${esc(L.fxBy(nice(c.by)))}</div>
    <div class="sc">${wlc(L.fxNow(c.sets[0] > c.sets[1], scoreLine(c.games), fpl))}</div>
    <div class="note">${esc(L.fxWas(was[0] > was[1], scoreLine(c.was || []), fpl, c.done_ts ? hhmm(c.done_ts) : ''))}</div>
    <div class="stack">
      <button class="btn" data-act="confirm" data-id="${c.id}" data-yes="1">${esc(L.yes)}</button>
      <button class="btn no" data-act="confirm" data-id="${c.id}" data-yes="">${esc(L.cNo)}</button>
    </div></div>`;
    }
    // the other side's result, said as what it means for this side — lost
    // or won — so the side it went against cannot miss it, with the one-tap
    // yes and an obvious way to say it is wrong
    const x = playingNow(), e = x && (S.entrants || []).find(z => z.id === x.eid);
    const pl = !!e && e.player_ids.length > 1, by = nice(c.by), won = c.sets[0] > c.sets[1];
    return `<div class="ask verdict-card${won ? '' : ' lost'}">
    <div class="micro">${esc(L.cBy(by, / & /.test(by)))}</div>
    <div class="sc">${wlc((won ? L.cWon : L.cLost)(c.sets[0], c.sets[1], pl))}</div>
    ${isSets(c.games) ? '' : `<div class="micro">${esc(scoreLine(c.games))}</div>`}
    ${c.counts_at ? `<div class="note">${esc(L.cAt(hhmm(c.counts_at), pl))}</div>` : ''}
    <div class="stack">
      <button class="btn" data-act="confirm" data-id="${c.id}" data-yes="1">${esc(L.yes)}</button>
      <button class="btn no" data-act="confirm" data-id="${c.id}" data-yes="">${esc(won ? L.cNo : L.cNoWon(pl))}</button>
    </div></div>`;
  }).join('');
}

/* A result that just landed is a moment, not a screen: six seconds, then
   the page goes back to the line on its own. */
const MOMENT_MS = 6000;
function noticeResults() {
  if (!S || !known()) { ui.seen = null; return; }
  const ids = myIds();
  const mine = (S.recent || []).filter(m => isMine(m, ids));
  const seen = new Set(mine.map(m => m.id));
  if (ui.seen) {
    const fresh = mine.find(m => !ui.seen.has(m.id) && !(m.meta || {}).walkover && !(m.meta || {}).bye);
    if (fresh) {
      const e = myEntrants().find(z => z.id === fresh.entrant_a || z.id === fresh.entrant_b
        || ((fresh.meta || {}).queued || []).includes(z.id));
      const p = SHELL === 'web' ? (myPlayer() || {}).name : (V.me.name || '');
      const side = e ? sideOf(fresh, e, p) : 'a';
      const games = side === 'a' ? fresh.games : fresh.games.map(([a, b]) => [b, a]);
      const was = e ? ui.rank[e.id] : null, now = e ? rankOf(e.id) : null;
      const rankLine = !now ? [] : !was || was.rank === now.rank ? [L.stillRank(now.rank, now.group)]
        : [L.nowRank(now.rank, now.group), now.rank < was.rank ? L.upFrom(was.rank) : L.downFrom(was.rank)];
      ui.moment = { id: fresh.id, until: Date.now() + MOMENT_MS, won: fresh.winner === side,
        sets: setsOf(games), games, opponent: side === 'a' ? fresh.b : fresh.a, rankLine };
      buzz(fresh.winner === side ? 'ok' : 'light');
      clearTimeout(ui.momentT);
      ui.momentT = setTimeout(() => { ui.moment = null; render(); }, MOMENT_MS);
    }
  }
  ui.seen = seen;
  for (const e of myEntrants()) { const r = rankOf(e.id); if (r) ui.rank[e.id] = r; }
}

/* ------------------------------------------------------------ the room */

function inView(cupId) { const c = selectedCup(); return !c || cupId == null || cupId === '' || cupId === c; }
function selectedCup() {
  if (!multiCup()) return '';
  if (ui.cup !== null) return ui.cup;
  const saved = store.get(CUP_KEY);
  if (saved !== null && (saved === '' || cupOf(saved))) return saved;
  // somebody in exactly one cup starts on their cup; everyone else on all
  const cups = [...new Set(myEntrants().map(e => e.cup_id))];
  return cups.length === 1 && cupOf(cups[0]) ? cups[0] : '';
}
function setCup(id) { ui.cup = id || ''; store.set(CUP_KEY, ui.cup); renderRoom(); }

/* How far along each cup is. A draw that knows its matches is a fraction;
   open play is a count — nobody knows its total. */
function progress(cupId) {
  const f = fmtOf(cupId);
  const b = boardFor(cupId);
  const done = (S.recent || []).filter(m => m.cup_id === cupId && !(m.meta || {}).bye).length;
  const playing = S.tables.filter(t => t.match && t.match.cup_id === cupId).length;
  if (!f || f.uses_queue || f.kind === 'open_play') return { done, total: null, playing };
  const left = b ? b.fixtures : 0;
  return { done, total: done + playing + left, playing };
}

/* The cup switch: the cup's name, centred, nothing else. The counts
   that used to sit here each have their place below, in the tables, Up
   next and the standings — the same switch as the console's. Your own cup
   has its name in red. */
const LIST_ROWS = 5;               // every list: five rows, then "+ N more"
const TABLE_ROWS = 10;             // a standings table: ten, then the rest
function strip() {
  if (!multiCup()) return '';
  const sel = selectedCup();
  const mine = new Set(myEntrants().map(e => e.cup_id));
  const tile = (id, name, bar, cls, tip) => `<button type="button" class="${cls || ''}${sel === id ? ' on' : ''}" data-act="cup" data-cup="${esc(id)}" aria-pressed="${sel === id}"${tip ? ` title="${esc(tip)}"` : ''}>
      <span class="t"><span>${esc(name)}</span></span></button>`;
  return `<nav class="strip" aria-label="${esc(L.everyone)}">${
    tile('', L.everyone, null, 'all')}${
    S.cups.map(c => {
      const p = progress(c.id);
      return tile(c.id, c.name, p.total ? p.done / p.total : null, mine.has(c.id) ? 'mine' : '',
        p.total ? `${p.done}/${p.total}` : L.playedN(p.done));
    }).join('')}</nav>`;
}

function head(title, note) {
  return `<div class="h"><b>${esc(title)}</b>${note ? `<span class="micro">${esc(note)}</span>` : ''}</div>`;
}

/* The tables. A table belongs to the cup of the match on it, not only to
   its tag (app.js renderTables): a busy table follows its match, a free one
   follows its tag, and a table reserved for this cup that is still
   finishing another cup's match shows as exactly that. */
function tablesSection() {
  const all = S.tables || [];
  if (!all.length) return head(L.onTables) + `<p class="sub">${esc(L.noTables)}</p>`;
  if (S.phase === 'done' && !all.some(t => t.match)) return '';
  const vis = all.filter(t => t.match ? inView(t.match.cup_id) || (t.cup_id != null && inView(t.cup_id)) : inView(t.cup_id));
  if (!vis.length) return '';
  const ids = myIds();
  const someone = known() && ids.size > 0;
  const showCup = multiCup() && !selectedCup();
  const busyN = vis.filter(t => t.match && inView(t.match.cup_id)).length;
  const freeN = vis.filter(t => !t.match && !t.paused).length;
  const pausedN = vis.filter(t => !t.match && t.paused).length;
  const note = [busyN ? L.playing(busyN) : '', freeN ? L.freeN(freeN) : '', pausedN ? L.pausedN(pausedN) : ''].filter(Boolean).join(' · ');
  const n = vis.length;
  // up to six tables in two columns; more than that in three, smaller —
  // every table the same size, an odd last row centred under the others
  const cols = n === 1 ? 1 : n > 6 ? 3 : 2;
  const rem = n % cols;
  const tiles = vis.map((t, k) => {
    const m = t.match;
    const tail = cols > 1 && rem && k >= n - rem ? ` o${rem}${rem === 2 ? (k === n - 2 ? 'a' : 'b') : ''}` : '';
    let cls = 'tb', body, aria;
    if (!m) {
      cls += t.paused ? ' paused' : ' free';
      body = `<div class="side a"><span>${esc(t.paused ? L.tablePaused : L.free)}</span></div>`;
      aria = `${tableName(t)}: ${t.paused ? L.tablePaused : L.free}`;
    } else if (!inView(m.cup_id)) {
      cls += ' other';
      body = `<div class="side a"><span class="amp">${esc(L.finishing(cupName(m.cup_id) || L.otherCup))}</span></div>`;
      aria = `${tableName(t)}: ${L.finishing(cupName(m.cup_id) || L.otherCup)}`;
    } else {
      if (isMine(m, ids)) cls += ' mine';
      const lbl = showCup ? cupName(m.cup_id) : labelL(m.label);
      body = (lbl ? `<div class="lbl">${esc(lbl)}</div>` : '') + side(m.a, 'a', cols === 3) + side(m.b, 'b', cols === 3);
      aria = `${tableName(t)}: ${m.a} – ${m.b}`;
    }
    return `<div class="slot${tail}"><div class="${cls}" role="img" aria-label="${esc(aria)}">
      <div class="skin"></div><div class="edge"></div><div class="cl"></div>${body}
      <div class="net"><span class="no">${t.number}</span></div></div></div>`;
  }).join('');
  return head(L.onTables, note) + `<div class="grid n${n === 1 ? 1 : ''} c${cols}${someone ? ' someone' : ''}">${tiles}</div>`;
}
function side(name, cls, compact) {
  const p = sides(name);
  // one person: first name over last name, as a pair stacks its two
  if (p.length === 1 && !compact) {
    const w = p[0].trim().split(/\s+/);
    if (w.length > 1) return `<div class="side ${cls}"><span>${esc(w[0])}</span><span>${esc(w.slice(1).join(' '))}</span></div>`;
  }
  return `<div class="side ${cls}">${p.map(x => `<span>${esc(compact ? short(x) : x)}</span>`).join('<span class="amp">&amp;</span>')}</div>`;
}

/* Who plays next. Order, never place, and no clock (board.py): the times
   are an estimate the wall can afford and a phone in a hand cannot. */
function upNextSection() {
  const bs = (S.board || []).filter(b => inView(b.cup_id));
  if (!bs.length) return '';
  const ids = myIds();
  const grouped = multiCup() && !selectedCup();
  const row = r => {
    const me = (r.entrants || []).some(id => ids.has(id));
    const right = r.on_deck ? `<span class="ready">${esc(L.getReady)}</span>`
      : r.kind === 'pairing' ? `<span class="chip">${esc(L.nextChip)}</span>`
      : r.deferred > 0 ? `<span class="chip">${esc(L.putBack)}</span>` : '<span></span>';
    const nm = r.kind === 'waiting'
      ? `${esc(nice(r.a))}<span class="v">${esc(L.waitsMatch)}</span>`
      : `${esc(nice(r.a))}<span class="v">${esc((LANG === 'de' ? 'gegen ' : 'vs ') + nice(r.b))}</span>`;
    return `<div class="r${me ? ' me' : ''}"><span class="i">${String(r.position).padStart(2, '0')}</span><span class="nm">${nm}</span>${right}</div>`;
  };
  if (!grouped) {
    return bs.map(b => {
      const note = [b.fixtures ? L.toPlay(b.fixtures) : '', b.waiting ? L.waitingN(b.waiting) : '', tablesLabel(b)].filter(Boolean).join(' · ');
      const shown = ui.upAll ? b.up : b.up.slice(0, LIST_ROWS);
      const mineAt = b.up.findIndex(r => (r.entrants || []).some(id => ids.has(id)));
      const extra = !ui.upAll && mineAt >= LIST_ROWS ? [b.up[mineAt]] : [];
      const hidden = b.up.length - shown.length - extra.length;
      return head(L.upNext + (bs.length > 1 ? ' · ' + cupName(b.cup_id) : ''), note)
        + `<div class="list">${shown.map(row).join('') || `<p class="sub">${esc(L.nothingQueued)}</p>`}${
          extra.length ? `<div class="gap" aria-hidden="true">···</div>${extra.map(row).join('')}` : ''}</div>`
        + (hidden > 0 ? `<button type="button" class="more" data-act="up-all">+ ${esc(L.more(hidden))}</button>`
          : ui.upAll && b.up.length > LIST_ROWS ? `<button type="button" class="more" data-act="up-all">${esc(L.showLess)}</button>`
          : b.total > b.up.length ? `<p class="more">${esc(L.andMore(b.total - b.up.length))}</p>` : '');
    }).join('');
  }
  // everyone, several cups: three rows a cup so the cups line up, your row
  // kept if it is further down, the rest one tap away
  const ROWS = 3;                  // per cup, so the cups line up; one cup gets LIST_ROWS
  return head(L.upNext) + bs.map(b => {
    const shown = b.up.slice(0, ROWS);
    const mineAt = b.up.findIndex(r => (r.entrants || []).some(id => ids.has(id)));
    const extra = mineAt >= ROWS ? [b.up[mineAt]] : [];
    const rest = b.total - shown.length - extra.length;
    return `<div class="cuphead"><b>${esc(cupName(b.cup_id))}</b><span>${esc(tablesLabel(b))}</span></div>
      <div class="list">${shown.map(row).join('') || `<p class="sub">${esc(L.nothingQueued)}</p>`}${
        extra.length ? `<div class="gap" aria-hidden="true">···</div>${extra.map(row).join('')}` : ''}</div>${
      rest > 0 ? `<button type="button" class="more" data-act="cup" data-cup="${esc(b.cup_id)}">+ ${esc(L.more(rest))}</button>` : ''}`;
  }).join('');
}

/* Standings, as each kind of draw has them. */
function standingsBlock(f, ids) {
  const out = [];
  const groups = (f.standings || []).filter(g => g.rows.length);
  const bracket = f.view && f.view.bracket;
  if (bracket) out.push(koBlock(bracket, ids));
  if (groups.length && groups.some(g => g.rows.some(r => r.played))) {
    const swiss = f.kind === 'swiss';
    const open = f.kind === 'open_play';
    const adv = f.kind === 'groups' && f.config && f.config.then_ko ? +(f.config.advance_per_group || 2) : 0;
    const many = groups.length > 1;
    const hd = `<div class="st head${swiss ? ' swiss' : ''}"><span></span><span></span><span>${esc(L.colW)}</span><span>${esc(swiss ? L.colBh : L.colL)}</span><span>${esc(L.colDiff)}</span></div>`;
    out.push(groups.map(g => {
      const rows = open ? g.rows.slice().sort((a, b) => b.won - a.won || a.lost - b.lost) : g.rows;
      const key = f.id + '|' + g.group, open2 = ui.stAll[key];
      const cutAt = open2 ? rows.length : TABLE_ROWS;
      const more = rows.length > TABLE_ROWS
        ? `<button type="button" class="more" data-act="st-all" data-k="${esc(key)}">${esc(open2 ? L.showLess : '+ ' + L.more(rows.length - TABLE_ROWS))}</button>` : '';
      return `${many || adv ? `<div class="grp micro">${esc(labelL(g.group))}${adv ? ' · ' + esc(L.goThrough(adv)) : ''}</div>` : ''}${hd}${
        rows.slice(0, cutAt).map((r, i) => {
          const rank = open ? i + 1 : r.rank;
          const q = adv && rank <= adv;
          const cut = adv && rank === adv;
          return `<div class="st${swiss ? ' swiss' : ''}${q ? ' q' : ''}${cut ? ' cut' : ''}${ids.has(r.entrant_id) ? ' me' : ''}">
            <span class="pos">${rank}</span><span>${esc(nice(r.name))}</span><span>${r.won}</span>
            <span>${swiss ? (r.buchholz ?? 0) : r.lost}</span><span>${r.point_diff > 0 ? '+' : ''}${r.point_diff ?? ''}</span></div>`;
        }).join('')}${more}`;
    }).join(''));
  }
  return out.join('');
}
/* The knockout as a tree: rounds left to right, each match centred between
   the two it is fed by, lines joining them. Your road through it is red;
   the match being played carries its table. Rounds that do not halve the
   one before (the match for third) sit under the tree. Wider than the
   phone (16 and up) it scrolls sideways, opened at the round being played. */
const KO = { mh: 50, gap: 12, cg: 18, top: 22 };
function koBlock(rounds, ids) {
  const names = new Set((S.entrants || []).filter(e => ids.has(e.id)).map(e => e.name));
  // the tree runs up to the final (the first round with one match); a round
  // after it is the match for third
  const fi = rounds.findIndex(rd => rd.matches.length === 1);
  const tree = fi < 0 ? rounds : rounds.slice(0, fi + 1), extra = fi < 0 ? [] : rounds.slice(fi + 1);
  const R = tree.length;
  const avail = Math.min(innerWidth, 460) - 40;
  let cw = Math.floor((avail - (R - 1) * KO.cg) / R);
  const wide = cw < 112;
  if (wide) cw = 128;
  const { mh, gap, cg, top } = KO;
  // Place by bracket slot (slot i feeds slot i>>1 of the next round). A bye
  // is not a match, so the tree is laid out from the final down: a match
  // sits level with the matches that feed it, and one fed by nothing takes
  // the next free row — no empty rows where the byes were.
  const slotOf = (m, i) => m.slot ?? i;                          // PROPOSED: bracket_view slot
  const bySlot = tree.map(rd => new Map(rd.matches.map((m, i) => [slotOf(m, i), m])));
  const Y = tree.map(() => new Map());
  let rows = 0;
  const place = (r, sl) => {
    if (!bySlot[r].has(sl)) return null;
    const kids = r > 0 ? [place(r - 1, 2 * sl), place(r - 1, 2 * sl + 1)].filter(v => v != null) : [];
    const y = kids.length ? kids.reduce((a, b) => a + b, 0) / kids.length : top + (rows++) * (mh + gap) + mh / 2;
    Y[r].set(sl, y);
    return y;
  };
  tree[R - 1].matches.forEach((m, i) => place(R - 1, slotOf(m, i)));
  // anything the walk did not reach (a draw still being wired) goes underneath
  tree.forEach((rd, r) => rd.matches.forEach((m, i) => { if (!Y[r].has(slotOf(m, i))) Y[r].set(slotOf(m, i), top + (rows++) * (mh + gap) + mh / 2); }));
  const ys = tree.map((rd, r) => rd.matches.map((m, i) => Y[r].get(slotOf(m, i))));
  const n0 = rows;
  const fin = tree[R - 1].matches.length === 1 ? tree[R - 1].matches[0] : null;
  const champ = fin && fin.winner ? (fin.winner === 'a' ? fin.a : fin.b) : null;
  let H = top + n0 * (mh + gap) - gap;
  if (champ) H = Math.max(H, ys[R - 1][0] + mh / 2 + 58);
  const Wt = R * cw + (R - 1) * cg;
  const x = r => r * (cw + cg);
  const won = m => m.winner ? (m.winner === 'a' ? m.a : m.b) : null;

  const lines = [];
  for (let r = 1; r < R; r++) tree[r].matches.forEach((m, i) => {
    const sl = slotOf(m, i);
    [2 * sl, 2 * sl + 1].forEach(k => {
      const f = bySlot[r - 1].get(k);
      if (!f) return;                                    // a bye: nothing to join
      const x1 = x(r - 1) + cw, xm = x1 + cg / 2;
      lines.push(`<path class="${names.has(won(f)) ? 'me' : ''}" d="M${x1} ${Y[r - 1].get(k)}H${xm}V${ys[r][i]}H${x(r)}"/>`);
    });
  });
  const card = (m, style) => {
    const live = m.table && !m.winner;
    const open = !m.a || !m.b;
    const sd = (nm, which) => {
      if (!nm) return `<div class="s tbd"><span>${m.winner ? esc(L.bye) : '—'}</span><b></b></div>`;
      const cls = m.winner ? (m.winner === which ? ' w' : ' l') : '';
      const g = m.games && m.games.length ? setsOf(m.games)[which === 'a' ? 0 : 1] : '';
      return `<div class="s${cls}${names.has(nm) ? ' me' : ''}"><span>${esc(nice(nm))}</span><b>${g}</b></div>`;
    };
    return `<div class="kc${live ? ' live' : ''}${open && !m.winner ? ' tbd' : ''}"${style ? ` style="${style}"` : ''}>${sd(m.a, 'a')}${sd(m.b, 'b')}${
      live ? `<i class="kl">${esc(L.liveAt(m.table))}</i>` : ''}</div>`;
  };
  const at = Math.max(0, tree.findIndex(rd => rd.matches.some(m => !m.winner)));
  const html = `<div class="kt" style="width:${Wt}px;height:${H}px">
    <svg width="${Wt}" height="${H}" aria-hidden="true">${lines.join('')}</svg>
    ${tree.map((rd, r) => `<span class="kh micro" style="left:${x(r)}px;width:${cw}px">${esc(labelL(rd.name))}</span>`).join('')}
    ${tree.map((rd, r) => rd.matches.map((m, i) => card(m, `left:${x(r)}px;top:${ys[r][i] - mh / 2}px;width:${cw}px`)).join('')).join('')}
    ${champ ? `<div class="kw" style="left:${x(R - 1)}px;top:${ys[R - 1][0] + mh / 2 + 12}px;width:${cw}px">
      <span class="micro">${esc(L.champion)}</span><b class="${names.has(champ) ? 'me' : ''}">${esc(nice(champ))}</b></div>` : ''}
  </div>`;
  return `<div class="ko${wide ? ' wide' : ''}" data-at="${at * (cw + cg)}">${html}</div>${extra.map(rd => `<div class="ko-x">
    <div class="micro">${esc(labelL(rd.name))}</div>${rd.matches.map(m => card(m, `width:${cw}px`)).join('')}</div>`).join('')}`;
}
function standingsSummary(f, ids) {
  for (const g of (f.standings || [])) {
    const r = g.rows.find(r => ids.has(r.entrant_id));
    if (r) return L.youAre(r.rank);
  }
  const top = (f.standings || [])[0];
  return top && top.rows[0] && top.rows[0].played ? L.leads(nice(top.rows[0].name)) : '';
}

function standingsSection() {
  const ids = myIds();
  const fs = (S.formats || []).filter(f => f.status !== 'setup' && inView(f.cup_id));
  const blocks = fs.map(f => ({ f, html: standingsBlock(f, ids) })).filter(x => x.html);
  if (!blocks.length) return '';
  const title = f => f.kind === 'open_play' ? L.winsTonight : (f.view && f.view.bracket ? L.knockout : L.standings);
  if (multiCup() && !selectedCup()) {
    // everyone: one fold per cup, each saying the one thing worth knowing
    return head(L.standings) + blocks.map(({ f, html }) => `<details class="fold"${blocks.length === 1 ? ' open' : ''}>
      <summary><b>${esc(cupName(f.cup_id) || f.name)}</b><span><span class="micro">${esc(standingsSummary(f, ids))}</span><i>+</i></span></summary>
      <div class="in">${html}</div></details>`).join('');
  }
  return blocks.map(({ f, html }) => head(title(f), blocks.length > 1 ? cupName(f.cup_id) || f.name : '') + `<div class="list">${html}</div>`).join('');
}

const RESULTS_SHOWN = LIST_ROWS;   // the latest five; the rest is one tap away
function resultsSection() {
  const all = (S.recent || []).filter(m => inView(m.cup_id));
  if (!all.length) return head(L.results) + `<p class="sub">${esc(L.nothingPlayed)}</p>`;
  const ids = myIds();
  const q = ui.q.trim().toLowerCase();
  const hits = q ? all.filter(m => [m.a, m.b, m.label].some(x => x && String(x).toLowerCase().includes(q))) : all;
  const shown = q || ui.all ? hits : hits.slice(0, RESULTS_SHOWN);
  const showCup = multiCup() && !selectedCup();
  const rows = shown.map(m => {
    const meta = m.meta || {};
    if (meta.bye) return `<div class="res"><span><span class="w">${esc(nice(m.a))}</span><span class="meta">${esc(labelL(m.label) || L.bye)}</span></span><span class="s"></span></div>`;
    const aW = m.winner === 'a';
    const [sa, sb] = setsOf(m.games);
    // the winner is named first, so the games read from the winner's side
    const sc = meta.walkover ? L.walkover : scoreLine((m.games || []).map(g => aW ? g : [g[1], g[0]])).replace(/ · /g, ' ');
    const lb = labelL(m.label);
    const where = [showCup ? cupName(m.cup_id) : '', lb.toLowerCase() === cupName(m.cup_id).toLowerCase() ? '' : lb, sc].filter(Boolean).join(' · ');
    return `<div class="res${isMine(m, ids) ? ' me' : ''}"><span><span class="w">${esc(nice(aW ? m.a : m.b))}</span> <span class="l">${esc(L.beat(nice(aW ? m.b : m.a)))}</span>
      <span class="meta">${esc(where)}</span></span><span class="s">${meta.walkover ? '' : (aW ? `${sa}:${sb}` : `${sb}:${sa}`)}</span></div>`;
  }).join('');
  const more = hits.length > shown.length ? `<button type="button" class="more" data-act="results-all">${esc(L.showAll(hits.length))}</button>`
    : ui.all && !q && all.length > RESULTS_SHOWN ? `<button type="button" class="more" data-act="results-all">${esc(L.showLess)}</button>` : '';
  // the count lives in "Show all N"; the search only once the list is open
  return head(L.results)
    + ((ui.all || q) && all.length > RESULTS_SHOWN ? `<label class="find2"><span class="micro">⌕</span><input id="res-q" type="search" placeholder="${esc(L.findP)}" value="${esc(ui.q)}" autocomplete="off"></label>` : '')
    + `<div class="list">${rows || `<p class="sub">${esc(L.noResult)}</p>`}</div>${more}`;
}

/* ------------------------------------------------------------ Mini App only */

/* Fordern (plan 2): your challenge, if there is one, and otherwise who you
   could challenge — folded, a tap away. Only in an open-play cup that
   takes challenges; the server says which (App.challenge_view). */
/* "lisa", "lang", "lisa l", "dana" all find "Lisa Lang & Dana Dorn":
   every word typed starts a word of the name, accents and case aside */
const fold = t => (t || '').normalize('NFD').replace(/[\u0300-\u036f]/g, '').toLowerCase();
function chHit(name, q) {
  const ws = fold(name).split(/[^a-z0-9ß]+/).filter(Boolean);
  return fold(q).split(/\s+/).filter(Boolean).every(w => ws.some(x => x.startsWith(w)));
}
/* A verdict headline with its won / lost word in colour (green / red) */
const WL = /\b(gewonnen|gewinnt|gewinnst|won|win|verloren|verliert|verlierst|lost|lose)\b/g;
const wlc = t => esc(t).replace(WL, w => `<span class="${/^(gew|w)/.test(w) ? 'v-won' : 'v-lost'}">${w}</span>`);
/* Fordern over the whole screen, as the referee has it (#68): your side
   fixed on the left, the opponent's slot on the right, every team of the
   cup in a grid, the ones you can't pick greyed with why, and one button. */
let chs = null;                          // { eid, pick, q }
function openChs(eid) {
  chs = { eid, pick: null, q: '' };
  const el = document.createElement('div');
  el.id = 'chs'; el.className = 'chs';
  el.innerHTML = `<div class="chs-in" role="dialog" aria-modal="true" aria-labelledby="chs-t">
    <div class="chs-head"><b id="chs-t">${esc(L.chH)}</b><button class="link" data-act="chs-close">${esc(L.chClose)}</button></div>
    <div class="chs-top"><div class="slots"></div>
      <label class="chq"><input type="search" id="chs-q" autocomplete="off" autocorrect="off" spellcheck="false" enterkeyhint="search"></label></div>
    <div class="chs-body"><div class="chs-grid"></div></div>
    <div class="chs-foot"></div></div>`;
  el.querySelector('#chs-q').addEventListener('input', e => { if (chs) { chs.q = e.target.value; drawChs(); } });
  document.body.appendChild(el);
  document.body.classList.add('chs-open');
  drawChs();
}
function closeChs() {
  chs = null;
  const el = $('chs'); if (el) el.remove();
  document.body.classList.remove('chs-open');
}
function drawChs() {
  const el = $('chs');
  if (!chs || !el) return;
  const x = ((PV() || {}).challenges || []).find(c => c.eid === chs.eid);
  if (!x || x.mine || !x.teams) return closeChs();
  const me = (S.entrants || []).find(e => e.id === chs.eid);
  const pl = !!me && me.player_ids.length > 1;
  const pick = x.teams.find(t => t.eid === chs.pick && !t.why);
  if (!pick) chs.pick = null;
  el.querySelector('#chs-q').placeholder = pl ? L.chFindT : L.chFindP;
  el.querySelector('.slots').innerHTML = `<div class="slot on"><span class="lbl">${esc(pl ? L.chUs : L.chMe)}</span><b>${esc(nice(me ? me.name : ''))}</b></div>
    <span class="vs">vs</span>
    <button class="slot${pick ? ' on' : ' next'}" data-act="chs-clear"><span class="lbl">${esc(L.chThem)}</span><b>${esc(pick ? nice(pick.name) : L.chTap(pl))}</b>${pick ? '<i aria-hidden="true">×</i>' : ''}</button>`;
  const teams = x.teams.slice().sort((a, b) => nice(a.name).localeCompare(nice(b.name), 'de')).filter(t => chHit(t.name, chs.q));
  el.querySelector('.chs-grid').innerHTML = teams.map(t => {
    const on = t.eid === chs.pick;
    return `<button class="team${on ? ' on' : ''}" data-act="chs-team" data-to="${esc(t.eid)}"${t.why ? ' disabled' : ''}>
      <b>${esc(nice(t.name))}</b>${t.why ? `<span>${esc(L.chWhy[t.why](pl))}</span>` : ''}</button>`;
  }).join('') || `<p class="note">${esc(L.chNone)}</p>`;
  el.querySelector('.chs-foot').innerHTML = `<button class="btn red wide${pick ? '' : ' off'}" data-act="chs-go"${pick ? '' : ' disabled'}>${
    esc(pick ? L.chSend(nice(me ? me.name : ''), nice(pick.name), pl) : L.chPickOne(pl))}${pick ? ' <span class="ar">→</span>' : ''}</button>
    <p class="note">${esc(L.chKeep(pl))}</p>`;
}
function challengeBlock() {
  const v = PV();
  const xs = (v && v.challenges) || [];
  if (!xs.length) return '';
  return xs.map(x => {
    const c = x.mine;
    const title = head(L.chH, xs.length > 1 ? x.cup : '');
    if (c && !(c.incoming && c.state === 'open')) {
      const line = c.state === 'open' ? L.chOut(nice(c.other), c.expires ? hhmm(c.expires) : '')
        : c.state === 'on' ? L.chPlaying(nice(c.other)) : L.chOn(nice(c.other));
      return title + `<div class="acts"><p class="note">⚔️ ${esc(line)}</p>${c.state === 'on' ? ''
        : `<button class="btn ghost small" data-act="ch-off" data-id="${c.id}">${esc(L.chOff)}</button>`}</div>`;
    }
    if (!c && x.next) {
      // shown as the next match: that one first (server.App._shown_next)
      const me = (S.entrants || []).find(e => e.id === x.eid);
      return `<p class="note chnext">${esc(L.chNext(!!me && me.player_ids.length > 1))}</p>`;
    }
    if (c || !x.targets.length) return '';
    // one button; the picker opens over the page (the referee's design, #68)
    return `<button class="chgo2" data-act="chs-open" data-eid="${esc(x.eid)}"><span class="chb">${esc(L.chH)}${xs.length > 1 ? ` <em>${esc(x.cup)}</em>` : ''}</span></button>`;
  }).join('');
}

/* Their results tonight, newest first, each with "Stimmt nicht?" while it
   can be corrected — all evening (play.correctable). A result that counted
   on the clock, without their side saying anything, says so. */
function myGames() {
  const v = PV();
  const xs = (v && v.mine_results) || [];
  if (!xs.length) return '';
  const pl = myPair();
  const w = xs.filter(r => r.won).length;
  return head(L.mH, `${w}:${xs.length - w}`) + `<div class="list mine">${xs.map(r => {
    const meta = [multiCup() ? r.cup : '', r.walkover ? L.walkover : '', r.unconfirmed ? L.mUnconf(pl) : ''].filter(Boolean).join(' · ');
    const act = r.fix_sent
      ? `<span class="fx">${esc(L.mFix(scoreLine(r.fix_sent.games)))} · <button class="link" data-act="withdraw" data-id="${esc(r.fix_sent.id)}">${esc(L.withdraw)}</button></span>`
      : r.appeal ? `<button class="link" data-act="appeal" data-m="${esc(r.match_id)}">${esc(L.mAppeal)}</button>` : '';
    return `<div class="res${r.unconfirmed ? ' unconf' : ''}"><span><span class="w">${esc(L.mVs(nice(r.opponent)))}</span>
      ${meta ? `<span class="meta">${esc(meta)}</span>` : ''}${act ? `<span class="ap">${act}</span>` : ''}</span>
      <span class="s"><span class="wl${r.won ? ' won' : ''}">${esc(r.won ? L.w : L.l)}</span> ${r.walkover ? '' : esc(scoreLine(r.games).replace(/ · /g, ' '))}</span></div>`;
  }).join('')}</div>`;
}
const myPair = () => { const e = myEntrants()[0]; return !!e && (e.player_ids || []).length > 1; };
const SEEN_KEY = () => 'ttt_unconf_' + ((S && S.event && S.event.id) || '');
/* A result that counted against them without their side ever answering:
   pinned at the top until they say it is right, or open the correction. */
function unconfirmedCard(v) {
  const seen = store.get(SEEN_KEY()) || [];
  // a correction the other side asked for on it says more: that card alone
  const asked = new Set(((v && v.confirm) || []).filter(c => c.fix).map(c => c.match_id));
  const r = ((v && v.mine_results) || []).find(x => x.unconfirmed && !x.won && x.appeal && !x.fix_sent
    && !asked.has(x.match_id) && !seen.includes(x.match_id));
  if (!r) return '';
  const pl = myPair();
  return `<div class="ask verdict-card lost">
    <div class="micro">${esc(L.pH(pl))}</div>
    <div class="sc">${wlc(L.pLost(nice(r.opponent), scoreLine(r.games), pl))}</div>
    <div class="stack">
      <button class="btn" data-act="unconf-ok" data-m="${esc(r.match_id)}">${esc(L.pOk)}</button>
      <button class="btn no" data-act="appeal" data-m="${esc(r.match_id)}">${esc(L.pNo)}</button>
    </div></div>`;
}

function evening() {
  if (SHELL !== 'tg' || !V) return '';
  // their results are in myGames (with the appeal); this keeps what is left to play
  const ms = V.mine_results ? [] : (V.matches || []), up = V.upcoming || [];
  if (!ms.length && !up.length) return '';
  const w = ms.filter(m => m.won).length;
  const shown = ui.eveAll || ms.length <= LIST_ROWS ? ms : ms.slice(-LIST_ROWS);
  const more = ms.length > LIST_ROWS ? `<button type="button" class="more" data-act="eve-all">${esc(ui.eveAll ? L.showLess : L.showAll(ms.length))}</button>` : '';
  return head(L.evening, `${w}:${ms.length - w}`) + `<div class="list">${shown.map(m => {
    const [a, b] = setsOf(m.games);
    return `<div class="res"><span><span class="w">${esc(nice(m.opponent))}</span>
      <span class="meta">${esc([m.cup, m.label, m.walkover ? L.walkover : scoreLine(m.games)].filter(Boolean).join(' · '))}</span></span>
      <span class="s"><span class="wl${m.won ? ' won' : ''}">${esc(m.won ? L.w : L.l)}</span> ${m.walkover ? '' : `${a}:${b}`}</span></div>`;
  }).join('')}${up.length ? `<div class="res"><span><span class="w">${esc(L.stillToPlay)}</span>
      <span class="meta">${esc(up.map(u => nice(u.opponent)).join(', '))}</span></span><span></span></div>` : ''}</div>${more}`;
}

function orga() {
  if (SHELL !== 'tg' || !V) return '';
  return head(L.orga) + `<div class="card2">
    <textarea id="msg" data-ui="msg" rows="3" placeholder="${esc(L.orgaPh)}">${esc(ui.msg)}</textarea>
    <div class="acts flush"><button class="btn wide" data-act="message" ${ui.msg.trim() ? '' : 'disabled'}>${esc(L.send)}</button></div></div>`;
}

function settings() {
  if (SHELL !== 'tg' || !V) return '';
  const m = V.me;
  return `<div class="settings">
    <div class="set"><span><b>${esc(L.news)}</b><span class="muted">${esc(L.newsSub)}</span></span>
      <button class="tog${m.news ? ' on' : ''}" data-act="news" aria-pressed="${!!m.news}" aria-label="${esc(L.news)}"></button></div>
    ${m.linked ? `<div class="set"><span><b>${esc(m.name || m.first)}</b><span class="muted">${esc(L.linkedSub(m.known))}</span></span>
      <button class="link" data-act="unlink">${esc(L.unlink)}</button></div>` : ''}
    <div class="foot micro">TTT${V.bot ? ` · @${esc(V.bot)}` : ''}</div></div>`;
}

/* Before the night: what they are in, and what they could be in. */
const soonTs = () => V.event.starts_ts && V.event.starts_ts - (Date.now() / 1000 + skew) < 26 * 3600;
function signup() {
  if (SHELL !== 'tg' || !V) return '';
  if (V.phase === 'announced' || V.phase === 'registration') {
    const mine = V.entries || [], open = V.open || [];
    if (!mine.length && !open.length) return head(L.signup) + `<div class="card2"><p class="note">${esc(L.regClosed)}</p></div>`;
    const name = ui.name ?? V.me.name ?? '';
    const needName = !V.me.known && open.length && !mine.length;
    return head(L.signup) + `<div class="cards">${mine.map(entered).join('')}${needName ? `<div class="card2">
        <label class="micro" for="nm">${esc(L.yourName)}</label>
        <input class="in1" id="nm" data-ui="name" value="${esc(name)}" autocomplete="name" autocapitalize="words" placeholder="${esc(L.namePh)}">
        <p class="note">${esc(L.nameNote)}</p></div>` : ''}${open.map(openCup).join('')}</div>`;
  }
  // on the night, already checked into something: the other cups still
  // taking themselves in (open play and the like) — join with one tap
  if ((V.phase === 'doors' || V.phase === 'live') && (V.open || []).length) {
    return head(L.alsoPlay) + `<div class="cards">${V.open.map(openCup).join('')}</div>`;
  }
  return '';
}
/* The same, for the web page: once a phone has checked in once (its key is
   good), the other self-checkin cups it has not joined yet. */
function joinable() {
  if (SHELL !== 'web' || !PV()) return '';
  const open = (P.joinable || []).map(c => ({ ...c, live: true }));
  if (!open.length) return '';
  return head(L.alsoPlay) + `<div class="cards">${open.map(openCup).join('')}</div>`;
}
function entered(e) {
  const detail = e.kind === 'pair' ? L.pairWith(e.partner) : e.kind === 'seeking' ? (e.partner ? L.drawn(e.partner) : L.lookingFor) : '';
  const rsvp = e.status === 'pending' && soonTs() && !e.rsvp;
  return `<div class="card2 entry">
    <div class="t"><b>${esc(e.cup)}</b><span class="tag">${esc(e.status === 'confirmed' ? L.confirmed
      : e.status === 'prewait' || e.status === 'waitlist' ? L.listTag(e.place) : L.youreIn)}</span></div>
    <p class="note">${esc([detail, e.rsvp === 'yes' ? L.comes : '', e.status === 'prewait' ? L.prewaitNote : ''].filter(Boolean).join(' · '))}</p>
    ${rsvp ? `<p class="q">${esc(L.comingQ)}</p><div class="acts flush">
      <button class="btn wide" data-act="rsvp" data-id="${esc(e.id)}" data-yes="1">${esc(L.yesSee)}</button>
      <button class="btn ghost" data-act="rsvp" data-id="${esc(e.id)}" data-yes="">${esc(L.cant)}</button></div>` : ''}
    ${e.status === 'pending' || e.status === 'prewait' ? `<button class="link" data-act="drop" data-id="${esc(e.id)}" data-cup="${esc(e.cup)}">${esc(L.drop)}</button>` : ''}
  </div>`;
}
function openCup(c) {
  const pair = c.entry === 'pair';
  const kind = ui.kind[c.id] || (pair ? 'p' : 's');
  return `<div class="card2 entry">
    <div class="t"><b>${esc(c.name)}</b><span class="micro muted">${esc([
      // "Doppel · Doppel" says nothing: the kind only when the name doesn't
      c.name.toLowerCase().includes((pair ? L.pair : L.single).toLowerCase()) ? '' : (pair ? L.pair : L.single), c.about].filter(Boolean).join(' · '))}</span></div>
    ${c.blurb ? `<p class="note">${esc(c.blurb)}</p>` : ''}
    ${pair ? `<div class="seg"><button class="${kind === 'p' ? 'on' : ''}" data-act="kind" data-cup="${esc(c.id)}" data-k="p">${esc(L.withPartner)}</button>
      <button class="${kind === 'k' ? 'on' : ''}" data-act="kind" data-cup="${esc(c.id)}" data-k="k">${esc(L.seeking)}</button></div>` : ''}
    ${pair && kind === 'p' ? `<input class="in1" id="pt-${esc(c.id)}" data-ui="partner" data-cup="${esc(c.id)}" value="${esc(ui.partner[c.id] || '')}" placeholder="${esc(L.partnerPh)}" autocapitalize="words">` : ''}
    ${pair && kind === 'k' ? `<p class="note">${esc(L.seekNote)}</p>` : ''}
    <div class="acts flush"><button class="btn red wide" data-act="${c.live ? 'join' : 'enter'}" data-cup="${esc(c.id)}">${esc(c.live ? L.alsoIn : L.imIn)}</button></div></div>`;
}

/* ------------------------------------------------------------ the score pad */

const playingNow = () => tonight().find(x => x.state === 'playing');
function openPad(fix) {
  if (fix) {
    // a correction to one of their results tonight (Deine Spiele)
    const r = ((PV() || {}).mine_results || []).find(x => x.match_id === fix && x.appeal);
    if (!r) return;
    const f = { match_id: r.match_id, opponent: r.opponent, games: r.games, bo: r.bo, need: r.need, pts: r.pts, sets: r.sets };
    const games = Array.from({ length: f.bo }, (_, i) => f.games[i] ? f.games[i].map(String) : ['', '']);
    const rm = (S.recent || []).find(m => m.id === f.match_id), ids = myIds();
    const e = rm && (S.entrants || []).find(z => ids.has(z.id) && [rm.entrant_a, rm.entrant_b].includes(z.id)) || myEntrants()[0] || null;
    ui.pad = { fix: f.match_id, games: isSets(f.games) ? games.map(() => ['', '']) : games,
               opp: f.opponent, need: f.need, bo: f.bo, pts: f.pts,
               best: L.bestOf(f.bo, f.pts), sets: !!f.sets, step: 'who',
               me: e ? e.name : '', pair: !!e && e.player_ids.length > 1, table: '' };
  } else {
    const x = playingNow();
    if (!x) return;
    const e = (S && S.entrants || []).find(z => z.id === x.eid);
    ui.pad = { games: Array.from({ length: x.bo || 3 }, () => ['', '']), opp: x.opponent, need: x.need || 2, bo: x.bo || 3, pts: x.pts || 11, best: x.best_of,
               // a cup that asks for sets: three steps — who won, the
               // losers' sets, one sentence to check — points a link away
               sets: !!x.sets, step: 'who', me: e ? e.name : '', pair: !!e && e.player_ids.length > 1,
               table: x.table_no ? L.table1(x.table_no) : x.table || '' };
  }
  renderPad();
  $('scrim').classList.add('on');
  requestAnimationFrame(() => $('pad').classList.add('on'));
  if (tg && tg.BackButton) { try { tg.BackButton.show(); tg.BackButton.onClick(closePad); } catch (e) { } }
  setTimeout(() => { const i = $('g0a'); if (i) i.focus(); }, 300);
}
function padSend() {
  const st = padState();
  if (!st.decided) return;
  const fix = ui.pad.fix;
  act(fix ? 'fix' : 'score', fix ? { match_id: fix, games: st.done } : { games: st.done }, closePad);
}
/* One tap: the result, from this side. Sent straight away — it can be
   taken back until the other side answers, like any report. */
function padSets(w, l) {
  if (!ui.pad) return;
  const fix = ui.pad.fix;
  act(fix ? 'fix' : 'score', fix ? { match_id: fix, sets: [w, l] } : { sets: [w, l] }, closePad);
}
function reportNow() {
  const v = PV();
  if (v && v.scores && playingNow() && !(v.reported || []).some(c => !c.fix) && !ui.pad) openPad();
}
function closePad() {
  ui.pad = null;
  $('pad').classList.remove('on');
  $('scrim').classList.remove('on');
  if (tg && tg.BackButton) { try { tg.BackButton.offClick(closePad); tg.BackButton.hide(); } catch (e) { } }
}
function padState() {
  const p = ui.pad, done = [];
  for (const [a, b] of p.games) { if (a === '' || b === '' || +a === +b) break; done.push([+a, +b]); }
  const [w, l] = setsOf(done);
  const decided = w >= p.need || l >= p.need;
  return { done, w, l, decided, shown: decided ? done.length : Math.min(p.bo, Math.max(p.need, done.length + 1)) };
}
/* Every result a best-of-n can end in, from the reporter's side, wins
   first: 2:0 · 2:1 · 1:2 · 0:2 for best of 3. */
function setResults(need) {
  const out = [];
  for (let l = 0; l < need; l++) out.push([need, l]);
  for (let w = need - 1; w >= 0; w--) out.push([w, need]);
  return out;
}
function renderPad() {
  const p = ui.pad;
  if (!p) return;
  if (p.sets && !p.points) {
    // three steps, each one question with big answers: who won (by name, so
    // nobody has to work out which side "2:1" is), the losers' sets, then
    // one sentence to check before anything is sent
    const me = nice(p.me) || L.you, opp = nice(p.opp);
    const oppPair = / & /.test(opp);
    const steps = ['who', 'sets', 'check'];
    const bar = `<div class="steps">${steps.map((k, i) => `<i class="${i <= steps.indexOf(p.step) ? 'on' : ''}"></i>`).join('')}</div>`;
    const kick = t => `<p class="kick">${esc(t)}</p>`;
    let body = '';
    if (p.step === 'who') {
      body = kick(p.fix ? L.fixH : L.rTable(p.table, p.bo)) + `<h3>${esc(L.rWho)}</h3>
        <div class="big2">
          <button class="pick" data-act="pad-who" data-won="1"><b>${esc(me)}</b><small>${esc(L.rYou(p.pair))}</small></button>
          <button class="pick" data-act="pad-who" data-won=""><b>${esc(opp)}</b></button></div>
        <p class="hint"><button class="link" data-act="pad-cancel">${esc(L.rCancel)}</button></p>`;
    } else if (p.step === 'sets') {
      const [w, l] = p.won ? [me, opp] : [opp, me];
      body = kick(L.rWon(w, p.won ? p.pair : oppPair)) + `<h3>${esc(L.rLost(l))}</h3>
        <div class="big2 row">${Array.from({ length: p.need }, (_, k) => `<button class="pick" data-act="pad-lost" data-n="${k}">
          <b class="n">${k}</b><small>${p.need}:${k}</small></button>`).join('')}</div>
        <p class="hint"><button class="link" data-act="pad-points">${esc(L.addPoints)}</button> · <button class="link" data-act="pad-back">${esc(L.rBack)}</button></p>`;
    } else {
      const [w, l] = p.won ? [me, opp] : [opp, me];
      const auto = (PV() || {}).auto_min;
      body = kick(L.rCheck) + `<p class="sentence"><em>${esc(w)}</em> ${esc(L.rWins(p.won ? p.pair : oppPair))}
          <em class="sc2">${p.need}:${p.lost}</em> ${esc(L.rAgainst)} ${esc(l)}</p>
        <p class="note">${esc(p.fix ? L.fixNote(opp) : auto ? L.rNoteAuto(opp, auto, oppPair) : L.rNote(opp, oppPair))}</p>
        <div class="stack"><button class="btn red" data-act="pad-send-sets">${esc(L.rSend)}</button>
          <button class="btn ghost" data-act="pad-back">${esc(L.rBack)}</button></div>`;
    }
    $('pad').innerHTML = `<div class="grab"></div>${bar}${body}`;
    return;
  }
  const st = padState();
  const f = document.activeElement, fid = f && f.id;
  $('pad').innerHTML = `<div class="grab"></div><h3>${esc(p.fix ? L.fixH : L.result)}</h3>
    <p class="note">${esc([(LANG === 'de' ? 'gegen ' : 'against ') + nice(p.opp), p.best].filter(Boolean).join(' · '))}</p>
    <div class="sheet" style="--g:2">
      <span></span><span class="gh">${esc(L.you)}</span><span class="gh">${esc(first(nice(p.opp)))}</span>
      ${p.games.slice(0, st.shown).map((g, i) => `<span class="nm">${esc(L.game(i + 1))}</span>
        <input id="g${i}a" data-g="${i}:0" value="${esc(g[0])}" inputmode="numeric" maxlength="2" autocomplete="off" aria-label="${esc(L.game(i + 1))}, ${esc(L.you)}">
        <input id="g${i}b" data-g="${i}:1" value="${esc(g[1])}" inputmode="numeric" maxlength="2" autocomplete="off" aria-label="${esc(L.game(i + 1))}, ${esc(nice(p.opp))}">`).join('')}
    </div>
    <p class="verdict${st.decided && st.w > st.l ? ' win' : ''}">${st.decided ? esc(st.w > st.l ? L.youWin(st.w, st.l) : L.youLose(st.w, st.l)) : '&nbsp;'}</p>
    <button class="btn red wide" data-act="pad-send" ${st.decided ? '' : 'disabled'}>${esc(L.send)}</button>
    <p class="hint">${esc(p.fix ? L.fixNote(nice(p.opp)) : (PV() || {}).auto_min ? L.padNoteAuto(nice(p.opp), PV().auto_min) : L.padNote(nice(p.opp)))}</p>`;
  if (fid) { const back = $(fid); if (back) back.focus(); }
}
function updatePad() {
  const st = padState();
  if (document.querySelectorAll('#pad input').length !== st.shown * 2) return renderPad();
  const v = document.querySelector('#pad .verdict');
  v.className = 'verdict' + (st.decided && st.w > st.l ? ' win' : '');
  v.innerHTML = st.decided ? esc(st.w > st.l ? L.youWin(st.w, st.l) : L.youLose(st.w, st.l)) : '&nbsp;';
  document.querySelector('[data-act="pad-send"]').disabled = !st.decided;
}

/* ------------------------------------------------------------ the name picker (web) */

function pickerRows(q) {
  const qq = q.trim().toLowerCase();
  const ents = S.entrants || [];
  const rows = (S.players || []).map(p => {
    const es = ents.filter(e => e.player_ids.includes(p.id));
    if (!es.length) return null;
    const xs = es.map(e => stateOf(e, p.name)).sort(byUrgency);
    const pair = es.find(e => e.player_ids.length === 2);
    const mate = pair ? (S.players.find(z => z.id === pair.player_ids.find(i => i !== p.id)) || {}).name : '';
    return { p, xs, mate, cups: multiCup() ? es.map(e => cupName(e.cup_id)).filter(Boolean).join(' · ') : '' };
  }).filter(Boolean).filter(r => !qq || r.p.name.toLowerCase().includes(qq) || (r.mate || '').toLowerCase().includes(qq));
  const ci = checkinBlock(qq);
  if (!rows.length) return ci.regs + `<p class="note">${esc(L.noName)}</p>` + ci.form;
  return ci.regs + rows.map(r => {
    const x = r.xs[0];
    const live = x.state === 'playing' || x.on_deck;
    return `<button class="nm-row" type="button" data-act="pick" data-p="${esc(r.p.id)}">
      <b>${esc(r.p.name)}<small>${esc([r.mate ? L.pairWith(first(r.mate)) : '', r.cups].filter(Boolean).join(' · '))}</small></b>
      ${shortState(x).replace('<span', `<span class="s micro${live ? ' red' : ''}"`).replace(' class="red"', '')}</button>`;
  }).join('') + ci.form;
}

/* Checking yourself in (tt/server.py op_checkin), on a phone holding
   tonight's code: the entries this phone made, one tap each; an entry made
   ahead, found once you type the start of a name — a list of everyone who
   signed up is nobody's business; or a walk-in, with their whole name. */
function checkinBlock(qq) {
  const cups = (P && P.checkin) || [];
  if (!cups.length) return { regs: '', form: P && P.self_run && !P.venue ? `<p class="note">${esc(L.scanHint)}</p>` : '' };
  // still to check in: expected, on the pre list, or lapsed (then the live list)
  const mine = savedRegs().filter(x => ['pending', 'prewait', 'lapsed'].includes((ui.ciMine || {})[x.token]));
  const found = qq.length >= 2 && ui.ciQ === qq ? (ui.ciFound || []) : [];
  const cupSel = ui.ciCup && cups.find(c => c.id === ui.ciCup) ? ui.ciCup : cups[0].id;
  // came from that cup's own poster: no choosing, its form straight away
  const locked = ui.ciLock && cupSel === ui.ciCup;
  const pair = (cups.find(c => c.id === cupSel) || {}).entry === 'pair';
  const kind = ui.ciKind === 'seeking' ? 'seeking' : 'pair';
  return {
    regs: mine.map(x => `<button class="nm-row" type="button" data-act="checkin-mine" data-token="${esc(x.token)}">
      <b>${esc(x.name)}<small>${esc(L.ciRegRow(x.cup || ''))}</small></b>
      <span class="s micro red">${esc(L.ciTap)}</span></button>`).join('') +
      found.map(r => `<button class="nm-row" type="button" data-act="checkin-reg" data-id="${esc(r.id)}">
      <b>${esc(r.name)}<small>${esc(L.ciRegRow(r.cup))}</small></b>
      <span class="s micro red">${esc(L.ciTap)}</span></button>`).join(''),
    form: `<div class="ci"><h4>${esc(L.ciH)}</h4><p class="note">${esc(L.ciP)} ${esc(L.ciReg)}</p>
      ${cups.length > 1 && !locked ? `<div class="seg" style="grid-template-columns:repeat(${cups.length},1fr)">${cups.map(c =>
        `<button type="button" class="${c.id === cupSel ? 'on' : ''}" data-act="ci-cup" data-cup="${esc(c.id)}">${esc(c.name)}</button>`).join('')}</div>` : ''}
      <input class="in1" id="ci-name" data-ui="ci-name" value="${esc(ui.ciName || '')}" placeholder="${esc(L.ciName)}" autocomplete="name" autocapitalize="words">
      ${pair ? `<div class="seg"><button type="button" class="${kind === 'pair' ? 'on' : ''}" data-act="ci-kind" data-kind="pair">${esc(L.ciPairK)}</button>
        <button type="button" class="${kind === 'seeking' ? 'on' : ''}" data-act="ci-kind" data-kind="seeking">${esc(L.ciSeekK)}</button></div>
        ${kind === 'pair' ? `<input class="in1" id="ci-partner" data-ui="ci-partner" value="${esc(ui.ciPartner || '')}" placeholder="${esc(L.ciPartner)}" autocapitalize="words">` : ''}` : ''}
      <div class="acts flush"><button class="btn red wide" type="button" data-act="checkin" data-cup="${esc(cupSel)}" data-pair="${pair ? 1 : ''}">${esc(L.ciGo)}</button></div></div>`,
  };
}

/* What the landing page saved on this phone for tonight (site.js tt_regs). */
function savedRegs() {
  if (sim()) return [];               // the landing page's entries are the real evening's
  try {
    const ev = (S && S.event && S.event.id) || '';
    return (JSON.parse(localStorage.getItem('tt_regs') || '[]') || [])
      .filter(x => x && x.token && (!x.event || x.event === ev)).slice(-8);
  } catch (e) { return []; }
}

/* Asked once the picker opens: which of this phone's entries are still to
   check in. And, as a name is typed, who is expected under it. */
async function ciLookup(qq) {
  if (!IO.playerAct || !P || !(P.checkin || []).length) return;
  const repaint = () => {
    if (!$('picker').classList.contains('on')) return;
    if (ui.ciMode) return updateCheckin();
    $('names').innerHTML = pickerRows($('find').value);
  };
  if (qq == null) {
    const tokens = savedRegs().map(x => x.token);
    if (!tokens.length) return;
    const r = await IO.playerAct(null, 'mine', { tokens }).catch(() => null);
    if (r && r.ok) { ui.ciMine = r.body.mine || {}; repaint(); }
    return;
  }
  clearTimeout(ciLookup.t);
  if (qq.length < 2) return;
  ciLookup.t = setTimeout(async () => {
    const r = await IO.playerAct(null, 'find', { q: qq }).catch(() => null);
    const now = ui.ciMode ? (ui.ciName || '').trim().toLowerCase() : $('find').value.trim().toLowerCase();
    if (r && r.ok && now === qq) { ui.ciQ = qq; ui.ciFound = r.body.found || []; repaint(); }
  }, 200);
}

/* The key that lets this phone act for the name it picked. Asked for
   quietly: without it the page still shows everything, it just cannot
   act. */
async function claimKey(pid) {
  if (!IO.playerAct) return;
  try {
    const r = await IO.playerAct(null, 'claim_name', { player_id: pid });
    if (r.ok && r.body.key && me && me.player === pid) {
      me.key = r.body.key; P = r.body.view || P; store.set(ME_KEY, me); render();
    }
  } catch (e) { }
}

async function checkin(data) {
  if (busy) return;
  busy = true;
  try {
    const r = await IO.playerAct(null, 'checkin', data);
    if (!r.ok) { toast(r.body.error || (LANG === 'de' ? 'Das hat nicht geklappt.' : 'That didn’t work.'), true); buzz('bad'); return; }
    ui.ciName = ui.ciPartner = '';
    P = r.body.view || P;
    const c = r.body.checkin || {};
    if (r.body.key && !r.body.player_id) {
      // on the live waiting list: the phone is theirs now, its hero says
      // where they stand, and the call comes here when a place frees
      me = { event: (S.event || {}).id || '', player: null, key: r.body.key };
      store.set(ME_KEY, me);
      closePicker();
      toast(toastText('waitlist'));
      buzz('ok');
      await load();
      scrollTo({ top: 0 });
      return;
    }
    if (!r.body.key) {
      // on the list, waiting for a partner, or in already from the desk
      toast(c.waiting ? L.ciWaiting : c.waitlist ? (c.desk ? L.wlDesk : toastText('waitlist')) : L.ciAlready);
      ui.ciMine = { ...(ui.ciMine || {}), [data.token || '']: 'confirmed' };
      if (ui.ciMode) { ui.ciPick = null; renderCheckin(); } else $('names').innerHTML = pickerRows($('find').value);
      return;
    }
    me = { event: (S.event || {}).id || '', player: r.body.player_id, key: r.body.key };
    store.set(ME_KEY, me);
    closePicker();
    toast(c.already ? L.ciAlready : toastText('in'));
    buzz('ok');
    await load();
    scrollTo({ top: 0 });
  } finally { busy = false; }
}
/* ------------------------------------------------------------ check-in after the scan

   Opens by itself the first time a phone arrives from the poster and is
   nobody yet (round 2), and from the pill after that. Name first: most
   people coming in signed up ahead, so the first thing is one field that
   finds their entry in any cup — one tap. Whoever is not found goes on to
   the walk-in form (the cup, the name or two names, one button), their
   name carried over; the form still finds an entry as a name is typed.
   Somebody already here turns up as a card too. */
function ciCups() { return (P && P.checkin) || []; }
function ciCupSel() {
  const cups = ciCups();
  return cups.find(c => c.id === ui.ciCup) || (cups.length === 1 ? cups[0] : null);
}
/* Whether there is anybody to find: somebody signed up ahead and not in
   yet, in the cups this phone is checking into. On an evening nobody
   signed up for, searching would only be a step in the way. */
function ciSearching() {
  const cup = ciCupSel();
  return (ui.ciLock && cup ? [cup] : ciCups()).some(c => c.expecting) || savedRegs().length > 0;
}
function openCheckin() {
  if (!ciCups().length) return openPicker();
  ui.ciMode = true; ui.ciPick = null;
  ui.ciStep = ciSearching() ? 'find' : 'new';
  $('picker').classList.add('ci2');
  renderCheckin();
  $('scrim').classList.add('on');
  $('picker').classList.add('on');
  ciLookup();
}
function renderCheckin() {
  const cup = ciCupSel(), cups = ciCups();
  const kick = `<p class="kick">${esc(L.c2Kick)}</p>`;
  const watch = `<button class="link" data-act="ci-close">${esc(L.c2Watch)}</button>`;
  if (ui.ciStep !== 'new') {
    $('names').innerHTML = kick + `<h3>${esc(L.c2FindH)}</h3>
      <input class="c2in" id="c2-name" data-ui="c2-name" value="${esc(ui.ciName || '')}" placeholder="${esc(L.c2NameP)}" autocomplete="name" autocapitalize="words" enterkeyhint="search" aria-describedby="c2-hint">
      <p class="c2hint" id="c2-hint"></p>
      <div id="c2-hits"></div>
      <button class="btn red c2go" id="c2-go" data-act="ci-go"></button>
      <button class="btn ghost c2go" id="c2-new" data-act="ci-new"></button>
      <div class="c2links end">${watch}</div>`;
    return updateCheckin();
  }
  const foot = ciSearching() ? `<div class="c2links"><button class="link" data-act="ci-find">${esc(L.c2Back)}</button>${watch}</div>`
    : `<div class="c2links end">${watch}</div>`;
  if (!cup) {
    $('names').innerHTML = kick + `<h3>${esc(L.c2Where)}</h3><div class="c2cups">${cups.map(c =>
      `<button class="c2card" data-act="ci-cup2" data-cup="${esc(c.id)}"><b>${esc(c.name)}</b>${c.full ? `<span>${esc(L.c2Full)}</span>` : ''}</button>`).join('')}</div>` + foot;
    return;
  }
  const pair = cup.entry === 'pair', seek = pair && ui.ciKind === 'seeking';
  $('names').innerHTML = kick + `<h3>${esc(cup.name)}${cups.length > 1 && !ui.ciLock
      ? ` <button class="link c2chg" data-act="ci-cup2" data-cup="">${esc(L.c2Change)}</button>` : ''}</h3>
    <label class="c2l" for="c2-name">${esc(L.c2Name)}</label>
    <input class="c2in" id="c2-name" data-ui="c2-name" value="${esc(ui.ciName || '')}" placeholder="${esc(L.c2NameP)}" autocomplete="name" autocapitalize="words" enterkeyhint="next">
    <div id="c2-hits"></div>
    <div id="c2-more">${pair ? `
      <label class="c2l" for="c2-mate"${seek ? ' hidden' : ''}>${esc(L.c2Mate)}</label>
      <input class="c2in" id="c2-mate" data-ui="c2-mate" value="${esc(ui.ciPartner || '')}" placeholder="${esc(L.c2MateP)}" autocapitalize="words"${seek ? ' hidden' : ''}>
      <button class="c2chk${seek ? ' on' : ''}" data-act="ci-seek"><i></i>${esc(L.c2Seek)}</button>
      ${seek ? `<p class="note">${esc(L.c2SeekNote)}</p>` : ''}` : ''}</div>
    <button class="btn red c2go" id="c2-go" data-act="ci-go"></button>` + foot;
  updateCheckin();
}
/* What typing changes without redrawing the fields: the cards that match,
   and what the buttons say and whether they can be pressed. Searching
   looks in every cup this phone can check into (only the poster's, when it
   named one); the walk-in form only in the cup it is for. */
function updateCheckin() {
  if (!ui.ciMode || !$('c2-go')) return;
  const find = ui.ciStep !== 'new', cup = ciCupSel();
  if (!find && !cup) return;
  const scope = find ? (ui.ciLock && cup ? [cup] : ciCups()) : [cup];
  const names = new Set(scope.map(c => c.name)), ids = new Set(scope.map(c => c.id));
  const where = n => find && scope.length > 1 && n ? ' · ' + n : '';
  const qq = (ui.ciName || '').trim().toLowerCase();
  const mine = savedRegs().filter(x => ['pending', 'prewait', 'lapsed'].includes((ui.ciMine || {})[x.token]) && (!x.cup || names.has(x.cup)));
  const found = qq.length >= 2 && ui.ciQ === qq ? (ui.ciFound || []).filter(r => names.has(r.cup)) : [];
  const here = qq.length >= 2 ? (S.players || []).filter(p => p.name.toLowerCase().startsWith(qq.split(/\s+/)[0]) &&
      (S.entrants || []).some(e => ids.has(e.cup_id) && e.player_ids.includes(p.id))).slice(0, 3) : [];
  const card = (key, top, name, sel) => `<button class="c2card${sel ? ' on' : ''}" data-act="ci-hit" data-k="${esc(key)}" data-two="${/ & /.test(name) ? 1 : ''}"><span>${esc(top)}</span><b>${esc(name)}</b></button>`;
  const pk = ui.ciPick;
  $('c2-hits').innerHTML = mine.map(x => card('t:' + x.token, L.c2OnPhone + where(x.cup), x.name, pk === 't:' + x.token)).join('')
    + found.map(r => card('r:' + r.id, (r.listed ? L.c2Listed : L.c2Signed) + where(r.cup), r.name, pk === 'r:' + r.id)).join('')
    + here.map(p => {
      const e = (S.entrants || []).find(e => ids.has(e.cup_id) && e.player_ids.includes(p.id));
      return card('p:' + p.id, L.c2Here + where(e && cupName(e.cup_id)), nice(e ? e.name : p.name), pk === 'p:' + p.id);
    }).join('');
  const go = $('c2-go');
  const picked = pk && document.querySelector(`#c2-hits [data-k="${CSS.escape(pk)}"]`);
  const usLabel = () => pk.startsWith('p:') ? L.c2MeHere : picked && picked.dataset.two ? L.c2UsPair : L.c2UsOne;
  if (find) {
    // looked up and nobody by that name: the walk-in is the way on
    const none = qq.length >= 2 && ui.ciQ === qq && !mine.length && !found.length && !here.length;
    const hits = mine.length + found.length + here.length;
    $('c2-hint').textContent = none ? L.c2None((ui.ciName || '').trim()) : hits && !pk ? L.c2TapHit
      : hits ? '' : L.c2FindHint;
    go.hidden = !pk;
    if (pk) go.textContent = usLabel();
    const nw = $('c2-new');
    nw.hidden = !!pk;
    nw.className = 'btn c2go ' + (none ? 'red' : 'ghost');
    nw.textContent = none ? L.c2NewGo : L.c2New;
    return;
  }
  const pair = cup.entry === 'pair', seek = pair && ui.ciKind === 'seeking';
  const more = $('c2-more');
  if (more) more.hidden = !!pk;
  const whole = n => n.trim().split(/\s+/).length > 1;
  if (pk) {
    go.textContent = usLabel();
    go.disabled = false;
  } else {
    go.textContent = seek ? L.c2GoSeek : pair ? L.c2GoPair : L.c2GoOne;
    go.disabled = !(whole(ui.ciName || '') && (!pair || seek || whole(ui.ciPartner || '')));
  }
}
function openPicker() {
  ui.ciMode = false;
  $('picker').classList.remove('ci2');
  if (SHELL === 'web' && IO.player && !P) IO.player(null).then(r => { if (r.ok) { P = r.body; $('names').innerHTML = pickerRows($('find').value); } }).catch(() => { });
  $('find').value = '';
  $('find').placeholder = L.find;
  $('pick-h').textContent = L.whoH;
  $('pick-p').textContent = L.whoP;
  $('names').innerHTML = pickerRows('');
  $('scrim').classList.add('on');
  $('picker').classList.add('on');
  ciLookup();
}
function closePicker() { $('scrim').classList.remove('on'); $('picker').classList.remove('on'); ui.ciMode = false; }

/* Choosing a name is a focus pull: the room goes soft, the hero comes in. */
function pick(pid, row) {
  if (row) row.classList.add('picked');
  setTimeout(() => {
    closePicker();
    const room = $('room');
    room.classList.add('out');
    setTimeout(() => {
      me = { event: (S.event || {}).id || '', player: pid };
      store.set(ME_KEY, me);
      claimKey(pid);
      ui.seen = null; ui.cup = null;
      render(true);
      scrollTo({ top: 0 });
      requestAnimationFrame(() => requestAnimationFrame(() => room.classList.remove('out')));
    }, reduced() ? 0 : 450);
  }, 220);
}
function forget() {
  const room = $('room');
  const o = $('obj');
  o.style.setProperty('--b', '60px');
  room.classList.add('out');
  $('hero').classList.add('out');
  pushOff(true);
  setTimeout(() => {
    me = null; store.del(ME_KEY); ui.seen = null; ui.moment = null; ui.cup = null;
    $('hero').classList.remove('out');
    render();
    requestAnimationFrame(() => requestAnimationFrame(() => room.classList.remove('out')));
    setTimeout(openPicker, 250);
  }, reduced() ? 0 : 450);
}

/* ------------------------------------------------------------ render */

function bar() {
  // the mark alone: the evening's name stays out of sight, read out with the mark
  const ev = SHELL === 'tg' && V ? V.event.name : (S && S.event && S.event.name) || '';
  // the guide, always one tap away wherever there is one
  const help = guideSteps().length
    ? `<button class="help" data-act="guide-open" aria-label="${esc(L.guideH)}" title="${esc(L.guideH)}">?</button>` : '';
  // the sandbox says so on every screen, like the console's stripe
  const tag = sim() ? `<span class="sim-tag micro">${esc(L.simTag)}</span>` : '';
  return `<span class="tt" role="img" aria-label="${esc(ev ? 'TTT · ' + ev : 'TTT')}">TTT</span>${tag}${help}`;
}

function render(entering) {
  if (!S && !V) return;
  noticeResults();
  put($('bar'), bar());
  put($('asks'), claims());
  // a phone that holds a key but whose person is not in anything yet: on a
  // waiting list (its hero says where), nothing to pick a name for
  const listed = SHELL === 'web' && !known() && !!heroWait();
  const H = known() ? heroData() : listed ? heroWait() : null;
  paintHero(H, entering);
  put($('under'), also(H) + actions(H));
  const pill = $('pill');
  pill.hidden = SHELL !== 'web' || known() || listed;
  if (!pill.hidden) put(pill, `<b>${esc(L.pillQ)}</b><span>${esc(P && (P.checkin || []).length ? L.pillCi : L.pillA)}</span>`);
  drawChs();
  put($('mine'), intro() + guide() + signup() + joinable() + challengeBlock() + myGames() + evening());
  renderRoom();
  put($('tail'), howLink() + orga() + settings());
  if (ui.pad && !ui.pad.fix && !playingNow()) closePad();          // the referee got there first
  const dot = $('dot');
  if (dot) { dot.classList.add('on'); setTimeout(() => dot.classList.remove('on'), 500); }
}

function renderRoom() {
  const room = $('room');
  const before = SHELL === 'tg' && V && (V.phase === 'announced' || V.phase === 'registration');
  if (!S || before) { put(room, ''); return; }
  const had = document.activeElement && document.activeElement.id === 'res-q';
  const caret = had ? document.activeElement.selectionStart : 0;
  const openFolds = new Set([...room.querySelectorAll('details.fold[open] summary b')].map(b => b.textContent));
  if (!put(room, strip() + tablesSection() + upNextSection() + standingsSection() + resultsSection())) return;
  room.querySelectorAll('details.fold summary b').forEach(b => { if (openFolds.has(b.textContent)) b.closest('details').open = true; });
  // a bracket wider than the phone opens at the round being played
  room.querySelectorAll('.ko.wide').forEach(k => { k.scrollLeft = +k.dataset.at || 0; });
  if (had) { const back = $('res-q'); if (back) { back.focus(); try { back.setSelectionRange(caret, caret); } catch (e) { } } }
}

/* The sandbox page with no sandbox behind it: stopped, or never built. */
function simGone() {
  S = null;
  $('hero').hidden = true;
  $('pill').hidden = true;
  put($('room'), `<div class="empty"><h1>${esc(L.simGoneH)}</h1><p>${esc(L.simGoneP)}</p></div>`);
}

function outside() {
  $('hero').hidden = true;
  put($('room'), `<div class="empty"><h1>${esc(L.outsideH)}</h1><p>${esc(L.outsideP)}</p></div>`);
}

/* ------------------------------------------------------------ small things */

function buzz(kind) {
  try {
    if (tg && tg.HapticFeedback) {
      const h = tg.HapticFeedback;
      if (kind === 'ok' || kind === 'bad') h.notificationOccurred(kind === 'ok' ? 'success' : 'error');
      else if (kind === 'call') h.notificationOccurred('warning');
      else h.impactOccurred(kind || 'light');
    } else if (kind === 'call' && navigator.vibrate) navigator.vibrate([30, 60, 30]);
  } catch (e) { }
}
function ask(message) {
  return new Promise(res => {
    if (tg && tg.showConfirm && tg.isVersionAtLeast && tg.isVersionAtLeast('6.2')) {
      try { return tg.showConfirm(message, ok => res(!!ok)); } catch (e) { }
    }
    res(confirm(message));
  });
}
function toast(msg, bad) {
  const t = $('toast');
  t.textContent = msg;
  t.className = 'toast on' + (bad ? ' bad' : '');
  clearTimeout(t._h);
  t._h = setTimeout(() => { t.className = 'toast' + (bad ? ' bad' : ''); }, 3200);
}

/* ------------------------------------------------------------ events */

// what is typed is not in the written copy any more: the next render rewrites that block
const typed = e => { for (let n = e.target; n && n !== document; n = n.parentNode) if ('_html' in n) { n._html = null; return; } };
document.addEventListener('change', typed, true);
document.addEventListener('input', e => {
  typed(e);
  const k = e.target.dataset.ui;
  if (e.target.id === 'res-q') { ui.q = e.target.value; return renderRoom(); }
  if (e.target.id === 'find') { $('names').innerHTML = pickerRows(e.target.value); ciLookup(e.target.value.trim().toLowerCase()); return; }
  if (k === 'ci-name') { ui.ciName = e.target.value; return; }
  if (k === 'c2-name') { ui.ciName = e.target.value; ui.ciPick = null; updateCheckin(); ciLookup(e.target.value.trim().toLowerCase()); return; }
  if (k === 'c2-mate') { ui.ciPartner = e.target.value; updateCheckin(); return; }
  if (k === 'ci-partner') { ui.ciPartner = e.target.value; return; }
  if (k === 'name') ui.name = e.target.value;
  else if (k === 'partner') ui.partner[e.target.dataset.cup] = e.target.value;
  else if (k === 'msg') {
    ui.msg = e.target.value;
    const b = document.querySelector('[data-act="message"]');
    if (b) b.disabled = !ui.msg.trim();
  }
  const g = e.target.dataset.g;
  if (g && ui.pad) {
    const [i, sd] = g.split(':').map(Number);
    const v = e.target.value.replace(/[^0-9]/g, '').slice(0, 2);
    e.target.value = v;
    ui.pad.games[i][sd] = v;
    updatePad();
    // a digit that cannot begin a two-digit score moves on at once (anything
    // but 1 when games go to 11); 1 waits for its second digit — as the console
    const pts = ui.pad.pts || 11;
    const done = /^insert/.test(e.inputType || 'insert') && (v.length === 2 || (v.length === 1 && +v * 10 > pts + 8));
    if (done) { const el = $(sd === 0 ? `g${i}b` : `g${i + 1}a`); if (el) { el.focus(); try { el.select(); } catch (x) { } } }
  }
});

document.addEventListener('click', async e => {
  const b = e.target.closest('[data-act]');
  if (!b) {
    if (e.target.id === 'scrim') { if (ui.ciMode) store.set(CI_SEEN(), 1); closePicker(); closePad(); }
    return;
  }
  const a = b.dataset.act, d = b.dataset;
  if (a === 'cup') { buzz('light'); setCup(d.cup); return; }
  if (a === 'results-all') { ui.all = !ui.all; return renderRoom(); }
  if (a === 'up-all') { ui.upAll = !ui.upAll; return renderRoom(); }
  if (a === 'st-all') { ui.stAll[d.k] = !ui.stAll[d.k]; return renderRoom(); }
  if (a === 'eve-all') { ui.eveAll = !ui.eveAll; return render(); }
  if (a === 'me') return openPicker();
  if (a === 'pick') return pick(d.p, b);
  if (a === 'not-me') return forget();
  if (a === 'ci-cup') { ui.ciCup = d.cup; ui.ciLock = false; $('names').innerHTML = pickerRows($('find').value); return; }
  if (a === 'ci-cup2') {
    ui.ciCup = d.cup; ui.ciLock = false; ui.ciPick = null; buzz('light'); renderCheckin();
    // the name came over from searching: on to the partner
    const f = $((ui.ciName || '').trim().split(/\s+/).length > 1 ? 'c2-mate' : 'c2-name');
    if (d.cup && f && !f.hidden) f.focus();
    return;
  }
  if (a === 'ci-seek') { ui.ciKind = ui.ciKind === 'seeking' ? 'pair' : 'seeking'; return renderCheckin(); }
  if (a === 'ci-hit') { ui.ciPick = ui.ciPick === d.k ? null : d.k; buzz('light'); return updateCheckin(); }
  if (a === 'ci-here') return openPicker();
  if (a === 'ci-close') { store.set(CI_SEEN(), 1); return closePicker(); }
  if (a === 'ci-new' || a === 'ci-find') {
    // on to the walk-in form with the name typed so far, or back to searching
    ui.ciStep = a === 'ci-new' ? 'new' : 'find'; ui.ciPick = null; buzz('light'); renderCheckin();
    const f = $(a === 'ci-new' && ciCupSel() && (ui.ciName || '').trim().split(/\s+/).length > 1 ? 'c2-mate' : 'c2-name');
    if (f && !f.hidden) f.focus();
    return;
  }
  if (a === 'ci-go') {
    const pk = ui.ciPick;
    if (pk && pk.startsWith('t:')) return void checkin({ token: pk.slice(2) });
    if (pk && pk.startsWith('r:')) return void checkin({ registration_id: pk.slice(2) });
    if (pk && pk.startsWith('p:')) return pick(pk.slice(2));
    const cup = ciCupSel();
    if (!cup) return;
    const pair = cup.entry === 'pair', kind = pair ? (ui.ciKind === 'seeking' ? 'seeking' : 'pair') : 'single';
    return void checkin({ cup_id: cup.id, kind, name: (ui.ciName || '').trim(), partner_name: kind === 'pair' ? (ui.ciPartner || '').trim() : '' });
  }
  if (a === 'checkin-reg') return void checkin({ registration_id: d.id });
  if (a === 'checkin-mine') return void checkin({ token: d.token });
  if (a === 'ci-kind') { ui.ciKind = d.kind; $('names').innerHTML = pickerRows($('find').value); return; }
  if (a === 'checkin') {
    const name = (ui.ciName || '').trim(), partner = (ui.ciPartner || '').trim();
    const kind = d.pair ? (ui.ciKind === 'seeking' ? 'seeking' : 'pair') : 'single';
    const whole = n => n.split(/\s+/).length > 1;
    if (!name) { toast(L.needName, true); const n = $('ci-name'); if (n) n.focus(); return; }
    if (!whole(name) || (kind === 'pair' && partner && !whole(partner))) {
      toast(L.ciWhole, true); const n = $(whole(name) ? 'ci-partner' : 'ci-name'); if (n) n.focus(); return;
    }
    return void checkin({ cup_id: d.cup, kind, name, partner_name: kind === 'pair' ? partner : '' });
  }
  if (a === 'intro-ok') { store.set(INTRO_KEY(), { ...(store.get(INTRO_KEY()) || {}), done: true }); return render(); }
  if (a === 'guide-ok') { ui.guide = false; store.set(GUIDE_KEY(), [...new Set([...(guideSeen() || []), ...guideSteps().map(([k]) => k)])]); return render(); }
  if (a === 'guide-open') { ui.guide = true; render(); const g = $('guide'); if (g) g.scrollIntoView({ behavior: reduced() ? 'auto' : 'smooth', block: 'center' }); return; }
  if (a === 'push-on') return void pushOn();
  if (a === 'push-off') return void pushOff();
  if (a === 'no-show') { if (!(await ask(L.noShowQ(d.opp)))) return; return void act('no_show', {}); }
  if (a === 'kind') { ui.kind[d.cup] = d.k; buzz('light'); return render(); }
  if (a === 'appeal') { buzz('light'); return openPad(d.m); }
  if (a === 'unconf-ok') { store.set(SEEN_KEY(), [...new Set([...(store.get(SEEN_KEY()) || []), d.m])]); return render(); }
  if (a === 'ch-to') return void act('challenge', { to: d.to });
  if (a === 'snooze') { store.set('ttt_snooze_' + d.m, Date.now() / 1000 + SNOOZE); return render(); }
  if (a === 'np-ask') { ui.npAsk = d.m || null; return render(); }
  if (a === 'not-played') { ui.npAsk = null; return void act('not_played', {}); }
  if (a === 'tf-ask') { ui.tfAsk = d.t ? +d.t : null; return render(); }
  if (a === 'table-free') { ui.tfAsk = null; return void act('table_free', { table: +d.t }); }
  if (a === 'leave-ask') { ui.leaveAsk = d.eid || null; return render(); }
  if (a === 'leave-now') { ui.leaveAsk = null; return void act('leave_now', {}); }
  if (a === 'chs-open') return void openChs(d.eid);
  if (a === 'chs-close') return void closeChs();
  if (a === 'chs-clear') { if (chs) { chs.pick = null; drawChs(); } return; }
  if (a === 'chs-team') { if (chs) { chs.pick = chs.pick === d.to ? null : d.to; chs.q = ''; const q = $('chs-q'); if (q) q.value = ''; drawChs(); } return; }
  if (a === 'chs-go') { if (chs && chs.pick) { const to = chs.pick; closeChs(); act('challenge', { to }); } return; }
  if (a === 'ch-answer') return void act('challenge_answer', { id: +d.id, yes: !!d.yes });
  if (a === 'ch-off') return void act('challenge_answer', { id: +d.id, withdraw: true });
  if (SHELL !== 'tg') {
    if (a === 'join') {
      const c = ((P && P.joinable) || []).find(x => x.id === d.cup);
      const k = ui.kind[d.cup] || (c && c.entry === 'pair' ? 'p' : 's');
      const kind = { p: 'pair', k: 'seeking' }[k] || 'single';
      return void act('join', { cup_id: d.cup, kind, partner_name: ui.partner[d.cup] || '' });
    }
    if (a === 'unwait') { if (!(await ask(L.unwaitQ))) return; return void act('unwait', { id: d.id }); }
    if (!PV()) return;
    if (a === 'rest-ask') { ui.restAsk = d.eid || null; return render(); }
    if (a === 'rest') { ui.restAsk = null; return void act('rest', { eid: d.eid, on: !!d.on }); }
    if (a === 'leave') { if (d.on && !(await ask(L.leaveQ))) return; return void act('leave', { eid: d.eid, on: !!d.on }); }
    if (a === 'confirm') return void act('confirm', { id: +d.id, yes: !!d.yes });
    if (a === 'withdraw') return void act('withdraw_claim', { id: +d.id });
    if (a === 'pad') { buzz('light'); return openPad(); }
    if (a === 'pad-send') return void padSend();
    if (a === 'pad-sets') return void padSets(+d.w, +d.l);
    if (a === 'pad-points') { ui.pad.points = true; return renderPad(); }
    if (a === 'pad-who') { ui.pad.won = !!d.won; ui.pad.step = 'sets'; buzz('light'); return renderPad(); }
    if (a === 'pad-lost') { ui.pad.lost = +d.n; ui.pad.step = 'check'; buzz('light'); return renderPad(); }
    if (a === 'pad-back') { ui.pad.step = ui.pad.step === 'check' ? 'sets' : 'who'; return renderPad(); }
    if (a === 'pad-cancel') return closePad();
    if (a === 'pad-send-sets') { const p = ui.pad; return void padSets(p.won ? p.need : p.lost, p.won ? p.lost : p.need); }
    return;
  }
  if (a === 'enter') {
    const c = (V.open || []).find(x => x.id === d.cup);
    const kind = ui.kind[d.cup] || (c && c.entry === 'pair' ? 'p' : 's');
    const name = (ui.name ?? V.me.name ?? '').trim();
    if (!V.me.known && !name) { toast(L.needName, true); const n = $('nm'); if (n) n.focus(); return; }
    return void act('enter', { cup_id: d.cup, kind, name, partner: ui.partner[d.cup] || '' });
  }
  if (a === 'join') {
    const c = (V.open || []).find(x => x.id === d.cup);
    const kind = ui.kind[d.cup] || (c && c.entry === 'pair' ? 'p' : 's');
    return void act('join', { cup_id: d.cup, kind, partner: ui.partner[d.cup] || '' });
  }
  if (a === 'drop') { if (!(await ask(L.dropQ(d.cup)))) return; return void act('drop', { id: d.id }); }
  if (a === 'rsvp') return void act('rsvp', { id: d.id, yes: !!d.yes });
  if (a === 'rest') return void act('rest', { eid: d.eid, on: !!d.on });
  if (a === 'leave') { if (d.on && !(await ask(L.leaveQ))) return; return void act('leave', { eid: d.eid, on: !!d.on }); }
  if (a === 'confirm') return void act('confirm', { id: +d.id, yes: !!d.yes });
  if (a === 'withdraw') return void act('withdraw', { id: +d.id });
  if (a === 'pad') { buzz('light'); return openPad(); }
  if (a === 'pad-send') return void padSend();
  if (a === 'pad-sets') return void padSets(+d.w, +d.l);
  if (a === 'pad-points') { ui.pad.points = true; return renderPad(); }
  if (a === 'pad-who') { ui.pad.won = !!d.won; ui.pad.step = 'sets'; buzz('light'); return renderPad(); }
  if (a === 'pad-lost') { ui.pad.lost = +d.n; ui.pad.step = 'check'; buzz('light'); return renderPad(); }
  if (a === 'pad-back') { ui.pad.step = ui.pad.step === 'check' ? 'sets' : 'who'; return renderPad(); }
  if (a === 'pad-cancel') return closePad();
  if (a === 'pad-send-sets') { const p = ui.pad; return void padSets(p.won ? p.need : p.lost, p.won ? p.lost : p.need); }
  if (a === 'message') { const text = ui.msg.trim(); if (!text) return; return void act('message', { text }, () => { ui.msg = ''; }); }
  if (a === 'news') return void act('news', { on: !V.me.news });
  if (a === 'unlink') { if (!(await ask(L.unlinkQ))) return; return void act('unlink', {}); }
});

/* ------------------------------------------------------------ start */

function start() {
  if (SHELL === 'tg' && tg) {
    try { tg.ready(); tg.expand(); } catch (e) { }
    try { if (tg.disableVerticalSwipes) tg.disableVerticalSwipes(); } catch (e) { }
    // the page is bone in every theme: tell Telegram so its bars match
    try { tg.setHeaderColor('#EDE6DB'); tg.setBackgroundColor('#EDE6DB'); if (tg.setBottomBarColor) tg.setBottomBarColor('#EDE6DB'); } catch (e) { }
  }
  if (SHELL === 'web') me = store.get(ME_KEY);
  load().then(() => {
    // a name from another evening is not this evening's
    if (SHELL === 'web' && me && S && S.event && me.event && me.event !== (S.event.id || '')) { me = null; store.del(ME_KEY); render(); }
    else if (SHELL === 'web' && me && !me.key && myPlayer()) claimKey(me.player);
    // arrived from a poster and nobody here yet: the check-in screen, open,
    // on the poster's cup if it named one — once; after that the pill
    if (SHELL === 'web' && !(me && me.key) && P && (P.checkin || []).length
        && (posterCup || venueFresh) && !store.get(CI_SEEN())) {
      if ((P.checkin || []).some(c => c.id === posterCup)) { ui.ciCup = posterCup; ui.ciLock = true; }
      openCheckin();
    }
    posterCup = '';
    // opened from the "how did it go?" call (tt/push.py, plan 3.3):
    // straight onto the score pad for the match on their table
    if (location.hash === '#report') { history.replaceState(null, '', location.pathname + location.search); reportNow(); }
  });
  if (SHELL === 'web' && 'serviceWorker' in navigator) {
    navigator.serviceWorker.addEventListener('message', e => {
      if (e.data && e.data.open === '/#report') load().then(reportNow);
    });
  }
  IO.listen(load);
  pushInit();
  setInterval(load, 30000);
  setInterval(() => {                       // the countdown, without fighting anyone typing
    const f = document.activeElement;
    if ((S || V) && !(f && /INPUT|TEXTAREA/.test(f.tagName))) render();
  }, 60000);
  let rw = innerWidth;
  addEventListener('resize', () => {          // a rotation moves the table; it does not replay the number
    if (innerWidth === rw) return;
    rw = innerWidth;
    render();
    const n = $('num'); n.style.removeProperty('font-size'); fit(n, $('hero').clientWidth);
  });
  $('pill').addEventListener('click', () => (P && (P.checkin || []).length ? openCheckin() : openPicker()));
  // the challenge list stays open across redraws once opened
  document.addEventListener('toggle', e => {
    const el = e.target;
    if (el && el.dataset && el.dataset.ch) ui.chOpen = el.open ? el.dataset.ch : (ui.chOpen === el.dataset.ch ? null : ui.chOpen);
  }, true);
}

/* for the mockup's controls and for tests */
window.TTTM = {
  load, render, stateOf, slots, tablesLabel, labelL, nice, byUrgency,
  derive(s2, fn) { const keep = S; S = s2; try { return fn(); } finally { S = keep; } },
  setLang(l) { LANG = l; L = STR[l]; lastKey = null; render(); },
  setShell(sh) { SHELL = sh; document.documentElement.dataset.shell = sh; V = null; ui.seen = null; ui.moment = null; ui.cup = null; lastKey = null; closePad(); closePicker(); },
  pick(pid) { me = pid ? { event: (S && S.event && S.event.id) || '', player: pid } : null; if (me) store.set(ME_KEY, me); else store.del(ME_KEY); ui.seen = null; ui.moment = null; ui.cup = null; lastKey = null; },
  get lang() { return LANG; },
};

start();
})();
