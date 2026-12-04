/* The registration desk — see docs/registration-desk.md.

   Its own page and its own payload (/api/desk), so it redraws when somebody
   is checked in and not every time a point is scored. Everything about who
   is in the event happens here: checking in, walk-ins, no-shows, names and
   partners, sitting out, going home, the directory.

   Every action goes through the same ops the console uses, and every one
   that can be taken back offers Undo instead of asking "are you sure"
   first. The one exception is Gone home, which gives matches away and so
   asks, in the panel, before it happens. */

const PATH = location.pathname.match(/^\/([ad])\/([^/]+)(?:\/desk)?\/?$/) || [];
const TOKEN = PATH[2] || '';
// the admin gets their console; the door key has none, so it gets the live view
const CONSOLE = PATH[1] === 'a' ? { href: `/a/${TOKEN}`, label: 'Console ↗' }
  : { href: '/', label: 'Live view ↗' };
// the sandbox tab is the same desk pointed at a throwaway event
const SIMQ = (v => v ? '?sim=' + v : '')((v => v === '1' || v === 'live' ? v : '')(new URLSearchParams(location.search).get('sim')));
// framed inside the console's Door mode: no header of its own
const EMBED = new URLSearchParams(location.search).get('embed') === '1';
if (EMBED) document.documentElement.classList.add('embed');

let D = null;              // last payload
let etag = '';
const V = {                // what this viewer is looking at; never sent anywhere
  view: 'desk', cup: '', q: '', filter: 'all', sel: null, phone: 'exp', list: 'exp', wcup: '',
  kb: -1, dirQ: '', dirAdd: '', confirm: '', stale: false, pick: {}, tgLink: null,
  walk: { name: '', partner: '', team: '', seek: false },
  more: {},                // side lists opened past their first five
};
try { V.cup = localStorage.getItem('tt_desk_cup') || ''; } catch (e) { }

const $ = id => document.getElementById(id);
const esc = s => String(s ?? '').replace(/[&<>"']/g, c =>
  ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
// the server's Store.name_key: case and stray spaces never make two people
const nk = s => String(s || '').trim().split(/\s+/).join(' ').toLowerCase();
const cap = s => { s = String(s || ''); return s.charAt(0).toUpperCase() + s.slice(1); };

/* ------------------------------------------------------------------ data */

async function load() {
  try {
    const r = await fetch('/api/desk' + SIMQ, {
      headers: { 'X-Key': TOKEN, ...(etag ? { 'If-None-Match': etag } : {}) },
    });
    if (r.status === 304) return;
    if (r.status === 403) return fatal('This link does not open the desk. Use the admin or the door link.');
    if (r.status === 404) return fatal('This sim has been stopped from the real console. Close the tab.');
    if (!r.ok) return;
    etag = r.headers.get('ETag') || '';
    D = await r.json();
    // Everyone ('') once there is more than one cup; a single cup is the view
    if (V.cup && !D.cups.some(c => c.id === V.cup)) V.cup = '';
    if (!V.cup && D.cups.length === 1) V.cup = D.cups[0].id;
    if (!D.cups.some(c => c.id === V.wcup)) V.wcup = V.cup || (D.cups[0] || {}).id || '';
    // never redraw under somebody typing: the walk-in form keeps its draft in
    // V, but a half-typed rename would be lost. Catch up when they leave it.
    if (editing()) { V.stale = true; return; }
    render();
  } catch (e) { /* offline for a moment; the next nudge tries again */ }
}

// the detail panel's fields save on leaving them, so a redraw would take the
// half-typed value; the walk-in form and the filters keep their drafts in V
const editing = () => {
  const a = document.activeElement;
  return !!(a && a.dataset && a.dataset.edit && $('app').contains(a));
};
document.addEventListener('focusout', () => setTimeout(() => {
  if (V.stale && !editing()) { V.stale = false; render(); }
}, 0));

function fatal(msg) {
  D = null;
  $('app').innerHTML = `<p class="fatal"><b>${esc(msg)}</b></p>`;
  if (stream) stream.close();
}

let stream = null;
function listen() {
  // the stream says "something changed"; the ETag makes asking cheap when
  // what changed was only a score
  try {
    stream = new EventSource('/api/stream' + SIMQ);
    stream.onmessage = () => { pulse(true); load(); };
    stream.onerror = () => pulse(false);
  } catch (e) { }
  setInterval(load, 15000);
}
function pulse(on) { const p = $('pulse'); if (p) p.classList.toggle('on', on); }

/* Do one thing on the server. Errors come back as a toast in the server's
   own words, which are written for exactly this. */
async function api(op, data) {
  try {
    const r = await fetch('/api/action' + SIMQ, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'X-Key': TOKEN },
      body: JSON.stringify({ op, data }),
    });
    const j = await r.json().catch(() => ({}));
    if (!r.ok) { toast(j.error ? cap(j.error) + '.' : 'That did not go through. Try again.'); return null; }
    if (j.ask) {
      // nothing was written: a question only the desk can answer
      const again = await answerAsk(op, data, j);
      return again ? api(op, again) : null;
    }
    return j;
  } catch (e) {
    toast('No connection to the server just now. Try again.');
    return null;
  } finally { load(); }
}

/* ------------------------------------------------------------------ toast */

let toastTimer = 0, toastUndo = null;
function toast(msg, undo) {
  let el = $('toast');
  if (!el) { el = document.createElement('div'); el.id = 'toast'; el.className = 'toast'; document.body.appendChild(el); }
  toastUndo = undo || null;
  el.innerHTML = `<span>${esc(msg)}</span>${undo ? '<button data-undo="1">Undo</button>' : ''}`;
  el.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { el.hidden = true; toastUndo = null; }, undo ? 8000 : 5000);
}

/* --------------------------------------------------------------- helpers */

const cupById = id => D.cups.find(c => c.id === id);
const cupName = id => (cupById(id) || {}).name || '';
const regById = id => D.registrations.find(r => r.id === id);
const entById = id => D.entrants.find(e => e.id === id);
const regNames = r => [r.name, r.partner_name].filter(Boolean);
const label = names => names.filter(Boolean).join(' & ');
const entNames = e => e.players.length ? e.players : [e.name];
/* Before the doors open only the words change — "Registered", "Remove" for a
   no-show. Checking in works whenever somebody is standing there: a helper
   who comes early, a regular who hands over their entry the day before. */
const beforeDoors = () => D.phase === 'announced' || D.phase === 'registration';
const noShow = () => beforeDoors() ? 'Remove' : 'No show';
const personNamed = n => D.people.find(p => nk(p.name) === nk(n));
// a team name somebody chose, as opposed to the two names joined up
const teamName = e => e.players.length > 1 && ![label(e.players), e.players.join(' / '), (e.labels || []).join(' / ')]
  .some(n => nk(n) === nk(e.name)) ? e.name : '';

const DAYS = ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat'];
function when(ts) {
  if (!ts) return '';
  const d = new Date(ts * 1000), now = new Date();
  const hm = `${d.getHours()}:${String(d.getMinutes()).padStart(2, '0')}`;
  const day = x => new Date(x.getFullYear(), x.getMonth(), x.getDate()).getTime();
  const ago = Math.round((day(now) - day(d)) / 86400000);
  if (ago === 0) return 'today ' + hm;
  if (ago === 1) return 'yesterday ' + hm;
  if (ago > 1 && ago < 7) return DAYS[d.getDay()] + ' ' + hm;
  return `${d.getDate()}.${d.getMonth() + 1}. ${hm}`;
}
const clock = ts => { if (!ts) return ''; const d = new Date(ts * 1000);
  return `${d.getHours()}:${String(d.getMinutes()).padStart(2, '0')}`; };

/* The console's words for where somebody is (App.entrant_status), and the
   sentence each one carries. */
const STATUS = {
  playing: ['playing', 'hot', 'On a table now.'],
  waiting: ['waiting', '', 'In line for a table.'],
  resting: ['sitting out', 'dim', 'Sat out — nobody will pair them until they are back.'],
  entered: ['in the draw', '', 'In the draw, which has not started yet.'],
  drawn: ['in the draw', '', 'In the draw, between matches.'],
  outside: ['no draw', 'warn', 'In this cup, but no draw is taking them: none is set up yet, or it started without them.'],
  withdrawn: ['gone home', 'dim', 'Gone for the night. Every match they still owed went to their opponent.'],
};
const FILTERS = [
  ['all', 'All', e => e.status !== 'withdrawn'],
  ['playing', 'Playing', e => e.status === 'playing'],
  ['waiting', 'Waiting', e => e.status === 'waiting'],
  ['resting', 'Sitting out', e => e.status === 'resting'],
  ['outside', 'No draw', e => e.status === 'outside'],
  ['withdrawn', 'Gone home', e => e.status === 'withdrawn'],
];

/* While filtering, both lists search every cup and each row names its cup,
   so "is Jana here?" has one answer whichever tab is open. */
const filtering = () => !!nk(V.q);
const matchQ = names => !filtering() || names.some(n => nk(n).includes(nk(V.q)));
const cupChip = id => filtering() && D.cups.length > 1
  ? `<span class="chip dark">${esc(cupName(id))}</span>` : '';

/* The same name somewhere in another cup: a hint, never a block. Being in
   singles and doubles is normal. */
function alsoIn(names, cup) {
  if (filtering()) return '';
  const keys = names.map(nk);
  const other = D.cups.filter(c => c.id !== cup && (
    D.registrations.some(r => r.cup_id === c.id && r.status === 'pending' && regNames(r).some(n => keys.includes(nk(n))))
    || D.entrants.some(e => e.cup_id === c.id && entNames(e).some(n => keys.includes(nk(n))))));
  return other.map(c => `<span class="chip dim">also in ${esc(c.name)}</span>`).join('');
}

/* Who is already in this cup under one of these names — the mirror of the
   server's refusal, so the desk can offer the way round before the server
   says no. Nobody plays one cup twice. The same name in another cup is not
   a clash: the server asks whether it is the same person
   (docs/player-identity.md). */
/* "playing in Open singles · T3": somebody of this entry is on a table for
   another of their cups. Named for a pair, where it is only one of them. */
function elsewhereText(e) {
  const x = (e.elsewhere || [])[0];
  if (!x || e.status === 'playing') return '';
  return `${e.players.length > 1 ? x.name + ' ' : ''}playing in ${x.cup || 'another cup'} · T${x.table}`;
}

/* The people of this entry who are also in another cup tonight, and in how
   many: what "gone home from all cups" can reach. */
function elsewhere(e) {
  return (e.people || []).map(p => ({ id: p.id, name: p.name,
    n: D.entrants.filter(x => x.id !== e.id && x.status !== 'withdrawn'
      && (x.people || []).some(q => q.id === p.id)).length })).filter(x => x.n);
}
function clashFor(cup, names) {
  const keys = names.filter(Boolean).map(nk);
  return D.entrants.find(e => e.cup_id === cup && e.status !== 'withdrawn'
    && entNames(e).some(n => keys.includes(nk(n))));
}
function freeName(n) {
  const taken = new Set(D.entrants.flatMap(e => e.players.map(nk)));
  let i = 2;
  while (taken.has(nk(`${n} (${i})`))) i++;
  return `${n} (${i})`;
}

/* ------------------------------------------------------------- Expected */

/* A matched pair of people looking for a partner is one team and one card.
   Anybody still looking has their own section.

   Entries with the same names in the same cup are grouped behind one card:
   shown together, never merged. Checking in uses one of them, and the rest
   stay, marked, until somebody at the desk says whether they are the same
   team or another one — so no entry disappears as a side effect. An entry
   somebody said is a different team is never grouped. */
function cardsFor(cup) {
  const pend = D.registrations.filter(r => r.cup_id === cup && r.status === 'pending');
  const seen = new Set(), groups = new Map(), cards = [], seekers = [];
  for (const r of pend) {
    if (seen.has(r.id)) continue;
    seen.add(r.id);
    const mate = r.matched_with && pend.find(x => x.id === r.matched_with);
    if (mate) { seen.add(mate.id); cards.push({ key: r.id, cup, regs: [r, mate], names: [r.name, mate.name], matched: true }); }
    else if (r.kind === 'seeking') seekers.push({ key: r.id, cup, regs: [r], names: [r.name], seeking: true });
    else {
      const k = r.distinct ? 'x:' + r.id : regNames(r).map(nk).sort().join('|');
      if (groups.has(k)) { groups.get(k).regs.push(r); continue; }
      const card = { key: r.id, cup, regs: [r], names: regNames(r), distinct: !!r.distinct };
      groups.set(k, card);
      cards.push(card);
    }
  }
  for (const c of cards) {
    c.stack = !c.matched && c.regs.length > 1;
    if (c.stack) c.names = regNames(c.regs[c.regs.length - 1]);
    c.here = clashFor(cup, c.names) || null;
    c.leftover = !!c.here && !c.distinct;
  }
  // what needs a decision comes first
  cards.sort((a, b) => b.leftover - a.leftover);
  return { cards, seekers };
}

/* Which entry of a card a check-in uses: the one picked in the panel, else
   the newest, since a second entry is usually the correction. */
function pickedReg(card) {
  if (card.matched) return card.regs[0];
  return card.regs.find(r => r.id === V.pick[card.key]) || card.regs[card.regs.length - 1];
}
const allCards = () => D.cups.flatMap(c => { const p = cardsFor(c.id); return p.cards.concat(p.seekers); });
const cardByKey = k => allCards().find(c => c.key === k);

/* What "Check in all" takes: one of each name, and nobody already here.
   Two entries for the same person are left for somebody to look at. */
function readyCards(cup) {
  const seen = new Set();
  return cardsFor(cup).cards.filter(c => {
    const k = c.names.map(nk).sort().join('|');
    if (clashFor(c.cup, c.names) || seen.has(k)) return false;
    seen.add(k);
    return true;
  });
}

/* ------------------------------------------------------------- Telegram

   An optional layer (docs/telegram.md): with no bot connected nothing here
   shows. The door's part in it is witnessing — confirming an entry made on
   Telegram links that account, and for anybody else the door shows a code
   they scan. Nobody is ever linked by name. */

function tgChip(regs) {
  const tg = regs.filter(r => r.tg);
  if (!tg.length) return '';
  const known = tg.some(r => r.person_id);
  return `<span class="chip tg" title="${known ? 'Entered on Telegram by somebody the club already knows'
    : 'Entered on Telegram — checking in links the account to this person'}">Telegram</span>`;
}

function tgBlock(e) {
  if (!D.telegram || !(e.people || []).length) return '';
  const link = V.tgLink && V.tgLink.ent === e.id ? V.tgLink : null;
  if (link) return `<div class="tglink">
      <div class="qr"><img src="/api/qr.svg?u=${encodeURIComponent(link.url)}" alt="QR code"
        onerror="this.parentNode.hidden=true"></div>
      <p class="small" style="margin:0">${esc(link.name)} scans this with their phone camera, Telegram
        opens, they tap Start — from then on their table calls come to their phone. Works once, tonight.</p>
      <div class="key">${esc(link.url)}</div>
      <div class="actions"><button class="btn tiny" data-act="tg-done">Done</button></div>
    </div>`;
  const night = D.phase === 'doors' || D.phase === 'live';
  return `<div class="tgrow">${e.people.map(p => p.tg
    ? `<span class="small"><span class="chip tg">✈︎</span> ${esc(p.name)} gets table calls on Telegram</span>`
    : night ? `<button class="btn ghost tiny" data-act="tg-link" data-e="${e.id}" data-p="${esc(p.id)}"
        title="Show ${esc(p.name)} a code to scan">Link ${esc(p.name)}’s Telegram</button>` : '').join('')}</div>`;
}

/* Near matches get a hint and nothing else: somebody looking for a partner
   who is already named in a team's entry, or an entry kept apart from
   another with the same names. */
function hintsFor(card) {
  const out = [];
  if (card.seeking) {
    const other = D.registrations.find(x => x.cup_id === card.cup && x.status === 'pending'
      && x.kind === 'pair' && regNames(x).some(n => nk(n) === nk(card.names[0])));
    if (other) out.push(`Also named in ${label(regNames(other))}`);
  }
  if (card.distinct && !card.here) {
    const want = card.names.map(nk).sort().join('|');
    if (D.registrations.some(x => x.id !== card.key && x.cup_id === card.cup && x.status === 'pending'
        && regNames(x).map(nk).sort().join('|') === want))
      out.push(card.names.length > 1 ? 'Same names as another entry — kept as a separate team.'
        : 'Same name as another entry — kept as a separate person.');
  }
  return out;
}

/* ------------------------------------------------------------- the list

   Built for the loop at the entrance: somebody says a name, you type two
   letters, Enter, next. One alphabetical list of who is still expected with
   the button on every row; while you type, the top match is red and Enter
   takes it, and a name that is nobody's hands straight over to the walk-in.
   Everything that is an exception — an entry sent twice, somebody looking
   for a partner, a walk-in — sits to the side, never in a panel you have to
   go and look for. Who is here is the other half of the same list. */

const inView = cup => !V.cup || cup === V.cup;
const viewCups = () => (filtering() || !V.cup) ? D.cups.map(c => c.id) : [V.cup];
const showCupName = () => D.cups.length > 1 && (!V.cup || filtering());
function mark(txt) {
  const q = V.q.trim();
  if (!q) return esc(txt);
  const i = String(txt).toLowerCase().indexOf(q.toLowerCase());
  return i < 0 ? esc(txt) : esc(txt.slice(0, i)) + '<mark>' + esc(txt.slice(i, i + q.length)) + '</mark>' + esc(txt.slice(i + q.length));
}

function rowHTML(card, top) {
  const team = card.regs.map(x => x.team_name).filter(Boolean).pop();
  const note = card.regs.map(x => x.note).filter(Boolean).pop();
  const k = esc(card.key);
  const meta = [
    card.matched ? 'two who came alone, matched' : '',
    card.seeking ? 'looking for a partner' : '',
    card.leftover ? '<span class="warn2">already here — same?</span>'
      : card.stack ? `<span class="warn2">registered ${card.regs.length}×</span>` : '',
    card.distinct ? `said: a different ${card.names.length > 1 ? 'team' : 'person'}` : '',
    card.regs.some(r => r.rsvp === 'yes') ? '<span class="dot"></span>said they’re coming' : '',
    card.regs.some(r => r.tg) ? 'via Telegram' : '',
    alsoIn(card.names, card.cup),
    note ? `“${esc(note)}”` : '',
    esc(card.regs.map(r => when(r.created_ts)).join(' · ')),
  ].filter(Boolean);
  const sel = V.sel && V.sel.key === card.key ? ' sel' : '';
  // anything that needs deciding is decided in the panel, where all of it shows
  const look = card.seeking || card.leftover || (card.distinct && card.here);
  const go = look ? `<button class="ci ghost" data-sel-reg="${k}">${card.seeking ? 'Details' : 'Look'}</button>`
    : `<button class="ci" data-act="checkin" data-k="${k}">Check in${card.matched ? ' both' : ''}</button>`;
  const drop = !look && !card.matched && !card.stack
    ? `<button class="link on-hover" data-act="drop" data-k="${k}">${noShow()}</button>` : '';
  return `<div class="xr${top ? ' top' : ''}${sel}" data-sel-reg="${k}">
    <div class="who"><div class="nm">${mark(label(card.names))}${team ? `<span class="team">${esc(team)}</span>` : ''}</div>
      ${meta.length ? `<div class="meta">${meta.join('<i>·</i>')}</div>` : ''}
      ${hintsFor(card).map(h => `<div class="hint">${esc(h)}</div>`).join('')}</div>
    <span class="cupn">${showCupName() ? esc(cupName(card.cup)) : ''}</span>
    <span class="go">${drop}${go}</span>
  </div>`;
}

function hereRow(e) {
  const [lab, cls] = STATUS[e.status] || [e.status, ''];
  const team = teamName(e);
  return `<div class="xr here${V.sel && V.sel.ent === e.id ? ' sel' : ''}${['resting', 'withdrawn'].includes(e.status) ? ' faded' : ''}" data-sel-ent="${e.id}">
    <div class="who"><div class="nm">${mark(label(entNames(e)))}${team ? `<span class="team">${esc(team)}</span>` : ''}</div>
      <div class="meta">${e.added_ts ? `in at ${esc(clock(e.added_ts))}` : 'here'}${e.registration_id ? '' : '<i>·</i>walk-in'}${
        e.status === 'playing' && e.vs ? `<i>·</i>vs ${esc(e.vs)}` : ''}${
        (e.people || []).some(p => p.tg) ? '<i>·</i>table calls on Telegram' : ''}${alsoIn(entNames(e), e.cup_id)}</div></div>
    <span class="cupn">${showCupName() ? esc(cupName(e.cup_id)) : ''}</span>
    <span class="go"><span class="chip ${elsewhereText(e) ? 'hot' : cls}">${elsewhereText(e) ? esc(elsewhereText(e))
      : esc(lab) + (e.status === 'playing' && e.table ? ' · T' + e.table : '')}</span></span>
  </div>`;
}

function renderList() {
  const cups = viewCups();
  const parts = cups.map(cardsFor);
  const hit = c => matchQ(c.regs.flatMap(regNames).concat(c.regs.map(r => r.team_name)));
  // teams to check in; somebody still looking for a partner is not one
  // yet, and is counted under Looking for a partner until matched
  const exp = parts.reduce((n, p) => n + p.cards.length, 0);
  const pool = D.entrants.filter(e => filtering() || inView(e.cup_id));
  const hereN = pool.filter(FILTERS[0][2]).length;
  const tabs = `<div class="lt" role="tablist">
      <button class="${V.list === 'exp' ? 'on' : ''}" data-list="exp">${beforeDoors() ? 'Registered' : 'Expected'} <b>${exp}</b></button>
      <button class="${V.list === 'here' ? 'on' : ''}" data-list="here">Here <b>${hereN}</b></button></div>`;

  if (V.list === 'here') {
    const shown = FILTERS.filter(([k, , f]) => k === 'all' || k === V.filter || pool.some(f));
    const test = (FILTERS.find(f => f[0] === V.filter) || FILTERS[0])[2];
    const list = pool.filter(test).filter(e => matchQ(entNames(e).concat(e.name)))
      .sort((x, y) => label(entNames(x)).localeCompare(label(entNames(y))));
    return `<div class="lhead">${tabs}<span class="lc">${filtering() ? `${list.length} found · every cup` : ''}</span></div>
      <div class="filters">${shown.map(([k, l, f]) =>
        `<button class="${V.filter === k ? 'on' : ''}${k === 'outside' ? ' warn' : ''}" data-filter="${k}">${l} <b>${pool.filter(f).length}</b></button>`).join('')}</div>
      <div class="xlist">${list.map(hereRow).join('') || `<div class="none"><p>${filtering() ? 'Nobody here by that name.' : 'Nobody in this group.'}</p></div>`}</div>`;
  }

  // the decisions wait in Needs a look; searching finds them anyway
  let cards = parts.flatMap(p => p.cards).filter(c => filtering() || !c.leftover).filter(hit);
  if (filtering()) cards = cards.concat(parts.flatMap(p => p.seekers).filter(hit));
  cards.sort((x, y) => label(x.names).localeCompare(label(y.names), undefined, { sensitivity: 'base' }));
  V._cards = cards.filter(c => !c.seeking);
  const topKey = filtering() && V._cards.length && !V._cards[0].leftover && !(V._cards[0].distinct && V._cards[0].here)
    ? V._cards[0].key : '';
  const ready = !filtering() && V.cup ? readyCards(V.cup) : [];
  const all = V.confirm === 'all:' + V.cup;
  let html = '', L = '';
  cards.forEach(c => {
    const first = label(c.names).charAt(0).toUpperCase();
    if (!filtering() && first !== L) { L = first; html += `<div class="letter">${esc(L)}</div>`; }
    html += rowHTML(c, c.key === topKey);
  });
  if (filtering() && !cards.length) html += `<div class="none"><p>Nobody called “${esc(V.q.trim())}” is on the list.</p>
      <button class="btn red" data-act="to-walk">Add “${esc(V.q.trim())}” as a walk-in →</button></div>`;
  if (!filtering() && !cards.length) html += `<div class="none"><p>${beforeDoors() ? 'No entries yet.' : 'Nobody left to expect.'}</p></div>`;
  if (filtering()) {
    const here = D.entrants.filter(e => matchQ(entNames(e).concat(e.name)));
    if (here.length) html += `<div class="letter">Already here</div>` + here.map(hereRow).join('');
  }
  return `<div class="lhead">${tabs}<span class="lc">${filtering() ? `${cards.length} ${cards.length === 1 ? 'match' : 'matches'} · every cup` : ''}</span>
      ${ready.length > 1 && !all ? `<button class="btn ghost tiny" data-act="all-ask">Check in all ${ready.length}</button>` : ''}</div>
    ${all ? `<div class="confirm"><span>Check in all ${ready.length} expected in ${esc(cupName(V.cup))}?
        ${ready.length < cardsFor(V.cup).cards.length ? 'Entries whose name is already here are left for you to look at.' : ''}
        You can undo it straight after.</span>
      <div class="actions"><button class="btn primary tiny" data-act="all-go">Check in ${ready.length}</button>
        <button class="btn ghost tiny" data-act="unconfirm">Cancel</button></div></div>` : ''}
    <div class="xlist">${html}</div>`;
}

/* ----------------------------------------------------------------- side */

/* A walk-in whose name is already on a list is told so, with a way out in
   either direction. Nothing is blocked. */
function walkState() {
  const w = V.walk, cup = cupById(V.wcup) || {};
  const pair = cup.entry === 'pair' && !w.seek;
  const names = pair ? [w.name, w.partner] : [w.name];
  if (!nk(w.name) || (pair && !nk(w.partner))) return { names };
  const want = names.map(nk).sort().join('|');
  const reg = D.registrations.find(r => r.cup_id === V.wcup && r.status === 'pending'
    && (w.seek ? nk(r.name) === nk(w.name) : regNames(r).map(nk).sort().join('|') === want));
  if (reg) return { names, reg };
  const here = !w.seek && clashFor(V.wcup, names);
  return { names, here, as: here ? freeName(names[0]) : '' };
}
function walkMsg(st) {
  const cup = cupById(V.wcup) || {};
  if (st.reg) {
    const card = allCards().find(c => c.regs.some(r => r.id === st.reg.id));
    return `<b>${esc(label(regNames(st.reg)))}</b> registered ${esc(when(st.reg.created_ts))}.
      ${card && !card.seeking ? `<button type="button" class="link" data-act="checkin" data-k="${esc(card.key)}">Check that in instead</button>` : ''}`;
  }
  if (walkFull())
    return `<b>${esc(cup.name)}</b> is full at ${cup.max_entrants}${cup.waiting ? `, ${cup.waiting} waiting` : ''}.
      Put them on the waiting list, or take them in anyway.
      <button type="button" class="link" data-act="walk-force">Trotzdem rein</button>`;
  if (st.here) return `<b>${esc(label(st.names))}</b> ${st.here.players.length > 1 ? 'are' : 'is'} already here, in at ${esc(clock(st.here.added_ts))}.
    <button type="button" class="link" data-sel-ent="${st.here.id}">Show</button> Adding again enters them as “${esc(st.as)}”.`;
  const w = V.walk;
  if (!nk(w.name)) return cup.entry === 'pair' ? `${esc(cup.name || '')}: two names for a team, or tick below for somebody on their own.`
    : `${esc(cup.name || '')}: on your own.`;
  if (w.seek) return `<b>${esc(w.name.trim())}</b> → ${esc(cup.name)}, matched with the next person looking`;
  return `<b>${esc(label(st.names.filter(n => nk(n))))}</b> → ${esc(cup.name)}`;
}
/* A walk-in to a cup with no place for them, or with people waiting
   ahead of them: the waiting list, unless the desk says otherwise. */
function walkFull() {
  const cup = cupById(V.wcup) || {};
  return !!cup.max_entrants && !beforeDoors() && (cup.taken >= cup.max_entrants || cup.waiting > 0);
}
function walkButton(st) {
  if (walkFull() && !st.reg) return 'Put on the waiting list';
  if (V.walk.seek) return 'Put down as looking';
  if (st.here) return `Add as “${esc(st.as)}”`;
  return nk(V.walk.name) ? `Check in ${esc(V.walk.partner && (cupById(V.wcup) || {}).entry === 'pair' ? 'team' : V.walk.name.trim())}` : 'Check in walk-in';
}

function walkForm() {
  const cup = cupById(V.wcup) || {};
  const pair = cup.entry === 'pair';
  const w = V.walk, st = walkState();
  const n = D.cups.length;
  return `<form class="wk" id="walkform" autocomplete="off">
    <h3>Walk-in <span class="kbd">n</span></h3>
    ${n > 1 ? `<div class="segc" style="--n:${Math.min(n, 3)}">${D.cups.map(c =>
      `<button type="button" class="${V.wcup === c.id ? 'on' : ''}" data-wcup="${c.id}" title="${esc(c.name)} · ${c.entry === 'pair' ? 'teams of two' : 'on your own'}">${esc(c.name)}</button>`).join('')}</div>` : ''}
    <input type="text" id="w-name" list="dirlist" value="${esc(w.name)}" placeholder="${pair ? 'Name' : 'Name'}" aria-label="Walk-in name">
    ${pair ? `<input type="text" id="w-partner" list="dirlist" value="${esc(w.seek ? '' : w.partner)}" aria-label="Partner"
      ${w.seek ? 'disabled placeholder="matched with the next person looking"' : 'placeholder="Partner"'}>
      <label class="chk"><input type="checkbox" id="w-seek" ${w.seek ? 'checked' : ''}> No partner yet — match them</label>
      ${w.seek ? '' : `<input type="text" id="w-team" class="opt" value="${esc(w.team || '')}" maxlength="60"
        placeholder="Team name (optional)" aria-label="Team name, optional — otherwise both names">`}` : ''}
    <div class="hint2" id="w-msg">${walkMsg(st)}</div>
    <button class="go2${nk(w.name) ? ' ready' : ''}" type="submit" id="w-add">${walkButton(st)}</button>
    <datalist id="dirlist">${D.people.map(p => `<option value="${esc(p.name)}">`).join('')}</datalist>
  </form>`;
}

function renderSide() {
  const cups = D.cups.filter(c => inView(c.id));
  const parts = cups.map(c => cardsFor(c.id));
  // entries that need somebody to decide: sent twice, or the same names as somebody here
  const attn = parts.flatMap(p => p.cards).filter(c => c.leftover || (c.distinct && c.here));
  const outside = D.entrants.filter(e => inView(e.cup_id) && e.status === 'outside');
  const attnHTML = attn.length || outside.length ? `<div class="blk2 attn"><h3>Needs a look <span>${attn.length + outside.length}</span></h3>
    ${attn.map(c => {
      const same = c.names.length > 1 ? 'team' : 'person';
      return `<div class="r2"><div><b>${esc(label(c.names))}</b><small>${c.leftover
          ? `Already here${c.here ? ', in at ' + esc(clock(c.here.added_ts)) : ''}. Is this entry the same ${same}, sent twice?`
          : `Another ${esc(label(c.names))} is here. This entry was kept as a separate ${same}.`}${D.cups.length > 1 ? ' · ' + esc(cupName(c.cup)) : ''}</small>
        <div class="two">${c.leftover
          ? `<button class="btn tiny" data-act="dup" data-k="${esc(c.key)}">Same — clear it</button>
             <button class="btn ghost tiny" data-act="distinct" data-k="${esc(c.key)}">Different ${same}</button>`
          : `<button class="btn tiny" data-act="checkin-as" data-k="${esc(c.key)}">Check in as “${esc(freeName(c.names[0]))}”</button>`}
          <button class="link" data-sel-reg="${esc(c.key)}">Look</button></div></div></div>`;
    }).join('')}
    ${outside.map(e => `<div class="r2"><div><b>${esc(label(entNames(e)))}</b><small>In ${esc(cupName(e.cup_id))}, but no draw is taking them.</small>
      <div class="two"><button class="link" data-sel-ent="${e.id}">Look</button></div></div></div>`).join('')}</div>` : '';

  const mine = D.entrants.filter(e => inView(e.cup_id) && e.status !== 'withdrawn')
    .sort((x, y) => (y.added_ts || 0) - (x.added_ts || 0));
  const justIn = `<div class="blk2"><h3>Just checked in <span>${mine.length} here</span></h3>
    ${mine.slice(0, 5).map(e => `<button class="r2 rb" data-sel-ent="${e.id}"><span><b>${esc(label(entNames(e)))}</b>
      <small>${D.cups.length > 1 ? esc(cupName(e.cup_id)) + ' · ' : ''}in at ${esc(clock(e.added_ts))}${e.registration_id ? '' : ' · walk-in'}</small></span></button>`).join('')
      || '<div class="empty2">Nobody yet.</div>'}
    ${mine.length > 5 ? `<button class="more2" data-list="here">All ${mine.length} here →</button>` : ''}</div>`;

  // every side list shows five, then "+ N more" in place (Needs a look
  // shows all: each of those is something to decide, not something to read)
  const five = (key, xs) => V.more[key] ? xs : xs.slice(0, 5);
  const moreBtn = (key, xs) => xs.length > 5
    ? `<button class="more2" data-more="${key}">${V.more[key] ? 'Show fewer' : `+ ${xs.length - 5} more`}</button>` : '';
  const pairCups = cups.filter(c => c.entry === 'pair');
  const seek = pairCups.flatMap(c => cardsFor(c.id).seekers);
  const looking = pairCups.length ? `<div class="blk2"><h3>Looking for a partner <span>${seek.length}</span></h3>
    ${five('seek', seek).map(c => `<button class="r2 rb" data-sel-reg="${esc(c.key)}"><span><b>${esc(label(c.names))}</b>
      <small>${pairCups.length > 1 ? esc(cupName(c.cup)) + ' · ' : ''}matched with the next person who comes alone</small></span></button>`).join('')
      || '<div class="empty2">Nobody.</div>'}${moreBtn('seek', seek)}</div>` : '';

  // The waiting lists (docs/plan-door-challenge-friction.md 1b): in the
  // hall, in order — the list moves up by itself as places free; Reinnehmen
  // takes somebody in now, over the limit. Before the doors (and for whoever
  // has not come yet) the pre list. And the button that frees the places of
  // entries that never came.
  const byWait = (a, b) => (a.wait_seq || 0) - (b.wait_seq || 0);
  const live = D.registrations.filter(r => inView(r.cup_id) && r.status === 'waitlist').sort(byWait);
  const pre = D.registrations.filter(r => inView(r.cup_id)
    && (r.status === 'prewait' || (!beforeDoors() && r.status === 'lapsed'))).sort(byWait);
  const place = r => D.registrations.filter(x => x.cup_id === r.cup_id && x.status === r.status
    && (x.wait_seq || 0) <= (r.wait_seq || 0)).length;
  const noShows = beforeDoors() ? [] : cups.filter(c => c.max_entrants && D.registrations.some(r =>
    r.cup_id === c.id && r.status === 'pending' && !r.present));
  // shown for every cup with a limit, so the list is somewhere to look
  // before anybody is on it; before the doors the list is the one from home
  const capped = cups.some(c => c.max_entrants);
  const preRow = r => `<div class="r2"><div><b>${r.status === 'prewait' ? place(r) + '. ' : ''}${esc(label(regNames(r)))}</b><small>${
      D.cups.length > 1 ? esc(cupName(r.cup_id)) + ' · ' : ''}${r.status === 'lapsed' ? 'lapsed: not here by the hold time'
      : beforeDoors() ? 'moves up when a place frees' : 'on the pre list — keeps its place once here'}</small>
    ${beforeDoors() ? '' : `<div class="two"><button class="btn tiny" data-act="to-wl" data-r="${r.id}">Here → waiting list</button></div>`}</div></div>`;
  const releaseHTML = noShows.map(c => `<div class="two" style="margin-top:8px">${V.confirm === 'release:' + c.id
      ? `<span>Free every place in ${esc(c.name)} held by an entry nobody checked in?</span>
         <button class="btn tiny" data-act="release" data-c="${c.id}">Free them</button>
         <button class="link" data-act="unconfirm">Cancel</button>`
      : `<button class="btn ghost tiny" data-act="release-ask" data-c="${c.id}">Nicht Erschienene freigeben${
          D.cups.length > 1 ? ' · ' + esc(c.name) : ''}</button>${c.hold_ts
          ? `<small>by itself at ${esc(clock(c.hold_ts))}</small>` : ''}`}</div>`).join('');
  const waitHTML = !(capped || live.length || pre.length) ? '' : beforeDoors()
    ? `<div class="blk2 wl"><h3>Waiting list <span>${pre.length}</span></h3>
      ${five('pre', pre).map(preRow).join('')
        || '<div class="empty2">Nobody yet. Entries for a full cup wait here and move up as places free.</div>'}${moreBtn('pre', pre)}</div>`
    : `<div class="blk2 wl"><h3>Waiting list <span>${live.length}</span></h3>
    ${five('wl', live).map(r => `<div class="r2"><div><b>${place(r)}. ${esc(label(regNames(r)))}</b><small>${
        D.cups.length > 1 ? esc(cupName(r.cup_id)) + ' · ' : ''}${r.desk ? 'needs you: who is who? · '
        : ''}${r.rejoin ? 'came back after going home' : r.kind === 'seeking' ? 'looking for a partner' : 'in the hall'}</small>
      <div class="two"><button class="btn tiny" data-act="take-in" data-r="${r.id}">Reinnehmen</button>
        <button class="link" data-act="drop-one" data-r="${r.id}">Off the list</button></div></div></div>`).join('')
      || '<div class="empty2">Nobody waiting in the hall.</div>'}${moreBtn('wl', live)}
    ${pre.length ? `<h3 style="margin-top:10px">Not here yet <span>${pre.length}</span></h3>
      ${five('pre', pre).map(preRow).join('')}${moreBtn('pre', pre)}` : ''}
    ${releaseHTML}</div>`;

  const gone = D.registrations.filter(r => (filtering() || inView(r.cup_id))
    && ['dropped', 'duplicate', 'cancelled'].concat(beforeDoors() ? ['lapsed'] : []).includes(r.status) && matchQ(regNames(r)));
  const off = `<details class="blk2" id="resolved"${V.openRes ? ' open' : ''}><summary><h3>Taken off the list <span>${gone.length}</span></h3></summary>
    ${five('gone', gone).map(r => `<div class="r2"><div><span class="muted">${esc(label(regNames(r)))}</span><small>${D.cups.length > 1 ? esc(cupName(r.cup_id)) + ' · ' : ''}${
      r.status === 'duplicate' ? 'duplicate, cleared' : r.status === 'cancelled' ? 'cancelled it themselves'
        : beforeDoors() ? 'removed' : 'no show'} · sent ${esc(when(r.created_ts))}</small></div>
      <button class="link" data-act="putback" data-r="${r.id}">Put back</button></div>`).join('')
      || '<div class="empty2">Nothing yet. No-shows, cleared duplicates and cancellations land here, and can be put back.</div>'}${moreBtn('gone', gone)}</details>`;

  const act = `<details class="blk2" id="activity"${V.openAct ? ' open' : ''}><summary><h3>Activity <span>${D.activity.length}</span></h3></summary>
    ${D.activity.length ? `<ul class="log">${five('act', D.activity).map(l =>
      `<li><span>${esc(clock(l.ts))}</span><b>${esc(l.by || '')}</b><span>${esc(l.text)}</span></li>`).join('')}</ul>${moreBtn('act', D.activity)}` : '<div class="empty2">Nothing yet.</div>'}</details>`;
  const keys = `<div class="keys2"><span><span class="kbd">/</span>find</span><span><span class="kbd">↵</span>check in the top match</span>
    <span><span class="kbd">↑ ↓</span>move</span><span><span class="kbd">n</span>walk-in</span><span><span class="kbd">Esc</span>clear</span></div>`;
  return `<aside class="side2">${walkForm()}${attnHTML}${waitHTML}${justIn}${looking}${off}${act}${keys}</aside>`;
}

/* -------------------------------------------------------- Same person?

   The fix for a wrong answer at the door (docs/player-identity.md). Merge:
   this player is the same human as somebody in another cup. Split: the
   other cup's namesake is somebody else, under a name that tells them
   apart. Both are ordinary logged changes, so the toast can undo them. */

function personOf(e, i) { return (e.persons || [])[i] || ''; }

function identityBlock(e) {
  const open = V.ident === e.id;
  const rows = e.player_ids.map((pid, i) => {
    const me = personOf(e, i), nm = e.players[i];
    const theirs = D.entrants.filter(x => x.id !== e.id && x.status !== 'withdrawn'
      && (x.persons || []).includes(me));
    // who else tonight could be this person: in another cup, not already one of us
    const mine = new Set(D.entrants.filter(x => x.cup_id === e.cup_id).flatMap(x => x.persons || []));
    const seen = new Set([me]);
    const could = [];
    for (const x of D.entrants) {
      if (x.status === 'withdrawn' || x.cup_id === e.cup_id) continue;
      (x.persons || []).forEach((p, j) => {
        if (!p || seen.has(p) || mine.has(p)) return;
        seen.add(p);
        could.push({ pid: x.player_ids[j], name: x.players[j], cup: cupName(x.cup_id) });
      });
    }
    could.sort((a, b) => (nk(b.name).startsWith(nk(nm).slice(0, 3)) - nk(a.name).startsWith(nk(nm).slice(0, 3)))
      || a.name.localeCompare(b.name));
    const split = theirs.length ? `<div class="identrow">
        <span class="small">${esc(nm)} is the same person in ${esc(theirs.map(x => cupName(x.cup_id)).join(', '))}.
          Not the same? Give this one a name that tells them apart:</span>
        <div class="actions"><input type="text" id="split-${pid}" value="${esc(nm)} (2)" aria-label="New name">
          <button class="btn tiny" data-act="split" data-p="${pid}" data-e="${e.id}">Split</button></div></div>` : '';
    const merge = could.length ? `<div class="identrow">
        <label class="small" for="merge-${pid}">${esc(nm)} is the same person as</label>
        <div class="actions"><select id="merge-${pid}">${could.map(c =>
          `<option value="${c.pid}">${esc(c.name)} · ${esc(c.cup)}</option>`).join('')}</select>
          <button class="btn tiny" data-act="merge" data-p="${pid}" data-e="${e.id}">Merge</button></div></div>` : '';
    return split + merge;
  }).join('');
  if (!rows) return '';
  return `<details class="ident" ${open ? 'open' : ''} data-ident="${e.id}">
      <summary class="small">Same person in another cup?</summary>${rows}</details>`;
}

// keep "Same person in another cup?" open across the refresh that redraws it
document.addEventListener('toggle', ev => {
  const el = ev.target;
  if (el && el.dataset && el.dataset.ident) V.ident = el.open ? el.dataset.ident : (V.ident === el.dataset.ident ? '' : V.ident);
}, true);

function playerById(pid) {
  for (const x of D.entrants) {
    const i = x.player_ids.indexOf(pid);
    if (i >= 0) return x.players[i];
  }
  return '';
}

/* --------------------------------------------------------------- Detail */

function field(id, lab, value, attrs = '') {
  return `<div><label class="l" for="${id}">${lab}</label>
    <input type="text" id="${id}" value="${esc(value)}" ${attrs}></div>`;
}

function entrantDetail(e, close) {
  const [lab, chip, tip] = STATUS[e.status] || [e.status, '', ''];
  const r = e.registration_id && regById(e.registration_id);
  const pair = e.players.length > 1;
  const cup = cupById(e.cup_id) || {};
  const moves = D.cups.filter(c => c.entry === cup.entry);
  const gone = e.status === 'withdrawn';
  const asking = V.confirm === 'gone:' + e.id;
  return `<div class="top"><h3>${esc(label(entNames(e)))}</h3>${close}</div>
    <div><span class="chip ${chip}">${esc(lab)}${e.status === 'playing' && e.table ? ' · table ' + e.table : ''}</span>
      <span class="small muted"> ${esc(tip)}${e.status === 'playing' && e.vs ? ' Against ' + esc(e.vs) + '.' : ''}</span>
      ${elsewhereText(e) ? `<span class="chip hot">${esc(elsewhereText(e))}</span>
        <span class="small muted"> Called here once that match is over.</span>` : ''}</div>
    <div class="fields">
      ${e.player_ids.map((pid, i) => field(`e-p-${pid}`, pair ? `Player ${i + 1}` : 'Name', e.players[i],
        `data-edit="player" data-e="${e.id}" data-p="${pid}"`)).join('')}
      ${pair ? field(`e-team-${e.id}`, 'Team name', teamName(e),
        `data-edit="team" data-e="${e.id}" placeholder="optional — otherwise both names"`) : ''}
      ${moves.length > 1 ? `<div><label class="l" for="e-cup-${e.id}">Cup</label>
        <select id="e-cup-${e.id}" data-edit="cup" data-e="${e.id}" ${e.removable ? '' : 'disabled'}>
          ${moves.map(c => `<option value="${c.id}" ${c.id === e.cup_id ? 'selected' : ''}>${esc(c.name)}</option>`).join('')}
        </select></div>` : ''}
    </div>
    ${pair ? '<p class="small muted" style="margin:0">A substitute partner: change the name. Results so far stay with the team.</p>' : ''}
    ${moves.length > 1 && !e.removable ? '<p class="small muted" style="margin:0">Moving cup only works before their first match.</p>' : ''}
    ${asking ? `<div class="confirm"><b>${esc(label(entNames(e)))} ${pair ? 'have' : 'has'} gone home?</b>
        <span>Every match they still owe goes to their opponent${e.status === 'playing' && e.table
          ? `, and table ${e.table} is freed` : ''}. Bring back puts them in the pool again.</span>
        <div class="actions"><button class="btn primary tiny" data-act="gone" data-e="${e.id}">Yes, gone home${elsewhere(e).length ? ' from this cup' : ''}</button>
          ${elsewhere(e).map(x => `<button class="btn tiny" data-act="gone-all" data-e="${e.id}" data-p="${esc(x.id)}">${
            pair ? esc(x.name) + ' gone' : 'Gone'} home from all ${x.n + 1} cups</button>`).join('')}
          <button class="btn ghost tiny" data-act="unconfirm">Cancel</button></div></div>`
      : `<div class="actions">
        ${gone ? `<button class="btn tiny" data-act="back" data-e="${e.id}">Bring back</button>`
          : e.status === 'resting' ? `<button class="btn tiny" data-act="unrest" data-e="${e.id}">Back in</button>`
          : `<button class="btn tiny" data-act="rest" data-e="${e.id}">Sit out</button>`}
        ${gone ? '' : e.removable
          ? `<button class="btn ghost tiny" data-act="remove" data-e="${e.id}">${r ? 'Undo check-in' : 'Remove'}</button>`
          : `<button class="btn ghost tiny" data-act="gone-ask" data-e="${e.id}">Gone home…</button>`}
      </div>`}
    ${gone ? '' : tgBlock(e)}
    ${gone ? '' : identityBlock(e)}
    <dl class="facts">
      <dt>In</dt><dd>${e.added_ts ? 'at ' + esc(clock(e.added_ts)) + ' · ' : ''}${r
        ? 'registered ' + esc(when(r.created_ts)) : 'walk-in'}</dd>
      ${r && r.note ? `<dt>Note</dt><dd>“${esc(r.note)}”</dd>` : ''}
    </dl>
    <p class="small muted" style="margin:0">${gone ? '' : e.removable
      ? (r ? 'Not drawn into a match yet. Undoing the check-in puts their entry back in Expected.'
           : 'Not drawn into a match yet, so removing them leaves no trace.')
      : 'Already drawn into a match, so leaving is “Gone home”, never a silent removal.'}</p>`;
}

function cardDetail(card, close) {
  const here = card.here;
  const k = esc(card.key);
  const doors = true;          // check-in is open in every phase
  const who = esc(label(card.names)), same = card.names.length > 1 ? 'team' : 'person';
  const n = card.regs.length;
  const where = here ? `in at ${esc(clock(here.added_ts))}${D.cups.length > 1 ? ' · ' + esc(cupName(here.cup_id)) : ''}` : '';
  const pick = card.stack && !card.leftover;
  const chosen = pickedReg(card);
  return `<div class="top"><h3>${who}</h3>${close}</div>
    <div class="kv">${esc(cupName(card.cup))} · ${card.matched
      ? 'two people who were looking for a partner, matched automatically'
      : card.seeking ? 'looking for a partner — matched with the next person who is'
      : n > 1 ? `${n} entries with these names` : card.regs[0].kind === 'pair' ? 'a team' : 'one entry'}</div>
    ${card.leftover ? `<div class="confirm warn"><span><b>${who}</b> ${here.players.length > 1 ? 'are' : 'is'} already here, ${where}.
        Is ${n > 1 ? 'what is left here' : 'this entry'} the same ${same}, sent twice, or another ${same} with the same names?</span>
      <div class="actions">
        <button class="btn tiny" data-act="dup" data-k="${k}">Same ${same} — clear it</button>
        <button class="btn tiny" data-act="distinct" data-k="${k}">Different ${same} — keep it</button>
        <button class="btn ghost tiny" data-sel-ent="${here.id}">Show</button>
      </div></div>` : ''}
    ${card.distinct && here && doors ? `<div class="confirm warn"><span>Another <b>${who}</b> is already here, ${where}.
        This entry was kept as a separate ${same}, so it goes in under a name that tells them apart.</span>
      <div class="actions">
        <button class="btn primary tiny" data-act="checkin-as" data-k="${k}">Check in as “${esc(freeName(card.names[0]))}”</button>
        <button class="btn tiny" data-act="dup" data-k="${k}">Same ${same} after all — clear it</button>
        <button class="btn ghost tiny" data-sel-ent="${here.id}">Show</button>
      </div></div>` : ''}
    <div class="entries">${card.regs.map(r => `<div class="entry${pick && r.id === chosen.id ? ' chosen' : ''}">
      ${pick ? `<label class="pick"><input type="radio" name="pick-${k}" data-pick="${k}" value="${r.id}"
        ${r.id === chosen.id ? 'checked' : ''}> Use this entry</label>` : ''}
      <div class="fields">
        ${field(`r-n-${r.id}`, r.kind === 'pair' ? 'Player 1' : 'Name', r.name, `data-edit="reg" data-f="name" data-r="${r.id}"`)}
        ${r.kind === 'pair' ? field(`r-p-${r.id}`, 'Partner', r.partner_name, `data-edit="reg" data-f="partner_name" data-r="${r.id}"`)
          + field(`r-t-${r.id}`, 'Team name', r.team_name, `data-edit="reg" data-f="team_name" data-r="${r.id}" placeholder="optional"`) : ''}
      </div>
      <div class="erow"><span class="t">sent ${esc(when(r.created_ts))}${r.kind === 'seeking' ? ' · looking for a partner' : ''}</span>
        <button class="btn ghost tiny" data-act="drop-one" data-r="${r.id}">${noShow()}</button></div>
      ${r.note ? `<span class="nt">“${esc(r.note)}”</span>` : ''}
    </div>`).join('')}</div>
    ${pick ? `<p class="small muted" style="margin:0">Checking in uses the entry picked above — the newest
      unless you choose another, because a second entry is usually the correction. The other${n > 2 ? 's stay' : ' stays'}
      here, marked, until you say whether ${n > 2 ? 'they are' : 'it is'} the same ${same}.</p>` : ''}
    ${hintsFor(card).map(h => `<p class="small muted" style="margin:0">${esc(h)}</p>`).join('')}
    ${card.regs.some(r => r.tg) ? `<p class="small muted" style="margin:0">${card.regs.some(r => r.tg && r.person_id)
      ? 'Entered on Telegram by somebody the club already knows.'
      : 'Entered on Telegram. Checking in links that account to this person, so their table calls go to their phone.'}</p>` : ''}
    ${card.seeking ? '<p class="small muted" style="margin:0">The next person looking for a partner in this cup is matched with them automatically. Then they check in together as one team.</p>' : ''}
    ${doors && !card.seeking && !here ? `<div class="actions"><button class="btn primary" data-act="checkin" data-k="${k}">Check in${card.matched ? ' as a team' : ''}</button></div>` : ''}
`;
}

/* The detail slides in from the right over the desk, so the list never
   reflows under whoever is reading it; it stays put while the list updates. */
function renderDetail() {
  const close = '<button class="btn ghost tiny closeD" data-close="1">Close</button>';
  let inner = '';
  if (V.sel && V.sel.ent) { const e = entById(V.sel.ent); if (e) inner = entrantDetail(e, close); }
  if (V.sel && V.sel.key) { const c = cardByKey(V.sel.key); if (c) inner = cardDetail(c, close); }
  if (!inner) { V.sel = null; return ''; }
  return `<div class="scrim" data-close="1"></div><aside class="drawer" role="dialog" aria-modal="true"><div class="detail">${inner}</div></aside>`;
}

/* ------------------------------------------------------------ directory */

function renderDir() {
  const q = nk(V.dirQ);
  const list = D.people.filter(p => !q || nk(p.name).includes(q));
  const admin = D.role === 'admin';
  const row = p => {
    let add = '';
    if (!p.playing) add = V.dirAdd === p.id
      ? D.cups.map(c => `<button class="btn tiny" data-act="dir-add" data-p="${p.id}" data-c="${c.id}">${esc(c.name)}</button>`).join(' ')
        + ' <button class="btn ghost tiny" data-act="dir-cancel">Cancel</button>'
      : `<button class="btn tiny" data-act="dir-pick" data-p="${p.id}">Add to tonight…</button>`;
    const forget = !admin ? '' : V.confirm === 'forget:' + p.id
      ? `<span class="small">Forget ${esc(p.name)}? Tonight is untouched.</span>
         <button class="btn primary tiny" data-act="forget" data-p="${p.id}">Forget</button>
         <button class="btn ghost tiny" data-act="unconfirm">Cancel</button>`
      : `<button class="btn ghost tiny" data-act="forget-ask" data-p="${p.id}">Forget</button>`;
    return `<div class="r"><b>${esc(p.name)}</b>${p.playing ? '<span class="chip hot">here tonight</span>' : ''}
      <span class="push"></span>${add}${forget}</div>`;
  };
  return `<div class="dir"><div class="panel">
    <div style="display:flex;gap:12px;align-items:flex-end;flex-wrap:wrap">
      <div style="flex:1 1 240px;max-width:340px"><input type="search" id="dir-q" value="${esc(V.dirQ)}"
        placeholder="Search by name" aria-label="Search the directory" autocomplete="off"></div>
      <p class="small muted" style="margin:0;flex:1 1 260px">Everyone the club has seen. This outlives
        the event: a new event clears tonight, never this list.${admin ? '' : ' The door link can add people from here but not remove them.'}</p>
    </div>
    <div class="rows">${list.slice(0, 200).map(row).join('')
      || `<div class="empty">${D.people.length ? 'Nobody by that name.' : 'Empty until somebody is checked in — everyone who is gets remembered.'}</div>`}</div>
    ${list.length > 200 ? `<p class="small muted" style="margin:0">…and ${list.length - 200} more. Narrow the search.</p>` : ''}
  </div></div>`;
}

/* A cup with a limit says how full it is, and once it is full, that it is
   and who waits for a place: before the doors the list from home, after
   them whoever is waiting in the hall. */
function capLine(c) {
  if (!c.max_entrants) return '';
  const wait = beforeDoors() ? c.prewait : c.waiting;
  if (c.taken < c.max_entrants && !wait) return `${c.taken} of ${c.max_entrants} places taken`;
  return `${c.taken >= c.max_entrants ? 'Full · ' : ''}${c.taken} of ${c.max_entrants} places${wait ? ` · ${wait} waiting` : ''}`;
}

/* --------------------------------------------------------------- render */

function render() {
  if (!D) return;
  const act = document.activeElement && document.activeElement.id;
  const caret = act && document.activeElement.selectionStart;
  const pending = D.registrations.filter(r => r.status === 'pending').length;
  const here = D.entrants.filter(e => e.status !== 'withdrawn').length;
  const playing = D.entrants.filter(e => e.status === 'playing').length;
  const phaseLine = {
    announced: 'Announced', registration: 'Sign-ups open', doors: 'Doors open', live: 'Running', done: 'Finished',
  }[D.phase] || D.phase;
  document.title = `Desk · ${D.event.name || 'Table tennis'}`;
  // framed inside the console (?embed=1) the console's own bar says all this
  const head = EMBED ? '' : `<header class="bar"><div class="wrap">
      <span class="word">TTT</span>
      <div class="ev"><h1>${esc(D.event.name || 'Table tennis')}</h1><small>${esc(phaseLine)}</small></div>
      <div class="tally"><span><b>${pending}</b> expected</span><span><b>${here}</b> here</span>${
        playing ? `<span><b>${playing}</b> playing</span>` : ''}</div>
      <span class="role ${D.role}">${D.role === 'door' ? 'Door' : 'Admin'}</span>
      <a class="link" href="${CONSOLE.href}${SIMQ}" target="_blank">${CONSOLE.label}</a>
    </div></header>`;
  // the strip: every cup's progress, and the filter, in one
  const n = D.cups.length;
  const tot = cid => {
    const h = D.entrants.filter(e => (!cid || e.cup_id === cid) && e.status !== 'withdrawn').length;
    const ex = D.cups.filter(c => !cid || c.id === cid).reduce((k, c) => k + cardsFor(c.id).cards.length, 0);
    return [h, h + ex];
  };
  const tile = (id, name, e, on, cls) => {
    const [h, t] = tot(id);
    return `<button type="button" class="${cls || ''}${on ? ' on' : ''}" data-cup="${id || '*'}" aria-pressed="${on}">
      <span class="t"><span>${esc(name)}</span><b>${h}<small> / ${t} here</small></b></span>${e ? `<span class="e">${esc(e)}</span>` : ''}</button>`;
  };
  const strip = !n ? '' : `<div class="strip${n === 1 ? ' one' : n > 4 ? ' many' : ''}" style="--n:${n}">${
    n > 1 ? tile('', 'Everyone', '', V.view === 'desk' && !V.cup, 'all') : ''}${
    D.cups.map(c => tile(c.id, c.name, capLine(c),
      V.view === 'desk' && (V.cup === c.id || n === 1))).join('')}</div>`;
  const top = `<div class="dtop">
      <label class="find"><input type="search" id="q" value="${esc(V.q)}" placeholder="Type a name…" autocomplete="off"
        aria-label="Find who is at the door"><span class="kbd">/</span></label>
      ${strip}
      <div class="dirl"><button class="link${V.view === 'dir' ? ' on' : ''}" data-dir="1">Club directory · ${D.people.length}</button>${
        D.self_checkin && !SIMQ ? ` <a class="link" target="_blank" title="Players scan it to check in, take breaks and enter results"
          href="/print?mode=checkin&token=${encodeURIComponent(TOKEN)}&base=${encodeURIComponent(location.origin + '/')}">Poster for the hall ↗</a>` : ''}${
        SIMQ ? '' : (D.poster_cups || []).map(c => ` <a class="link" target="_blank" title="Opens the phone straight on ${esc(c.name)}"
          href="/print?mode=checkin&cup=${encodeURIComponent(c.id)}&token=${encodeURIComponent(TOKEN)}&base=${encodeURIComponent(location.origin + '/')}">Poster: ${esc(c.name)} ↗</a>`).join('')}</div>
    </div>`;
  let body;
  if (!n) body = `<p class="fatal">No cups yet. Set the event up in the console first.</p>`;
  else if (V.view === 'dir') body = `<div class="wrap"><div class="dtop"><div class="dirback"><button class="link" data-cup="${V.cup || '*'}">← Back to the desk</button></div></div>${renderDir()}</div>`;
  else body = `<div class="wrap">${top}<div class="desk2"><section class="main">${renderList()}</section>${renderSide()}</div></div>`;
  $('app').innerHTML = head + body + (V.view === 'desk' ? renderDetail() : '');
  document.body.classList.toggle('drawn', !!V.sel);
  if (act && $(act) && !$(act).disabled) {
    $(act).focus();
    try { $(act).setSelectionRange(caret, caret); } catch (e) { }
  }
}

/* -------------------------------------------------------------- actions */

async function checkIn(card, asName) {
  const r = pickedReg(card);
  const data = { registration_id: r.id };
  if (asName) data.name = asName;
  const out = await api('admit', data);
  if (!out) return;
  // a stack keeps its other entries, now marked: keep them in view. The card
  // is keyed by its oldest entry, which may be the one that just went in.
  if (V.sel && V.sel.key === card.key)
    V.sel = card.stack ? { key: card.regs.find(x => x.id !== r.id).id } : null;
  V.kb = -1;
  if (filtering()) { V.q = ''; render(); setTimeout(() => { const q = $('q'); if (q) q.focus(); }, 0); }
  const names = card.matched ? card.names : regNames(r);
  const who = asName ? label([asName, ...names.slice(1)]) : label(names);
  toast(out.where === 'roster' ? `${who} checked in, but ${out.why}.` : `${who} checked in`,
    () => api('remove_entrant', { id: out.entrant_id }));
}

async function dropRegs(regs, what, status = 'dropped', sameAs = '') {
  const done = [];
  for (const r of regs) {
    const data = { id: r.id, status };
    if (sameAs) data.same_as = sameAs;
    if (await api('update_registration', data)) done.push([r.id, r.status]);
  }
  if (!done.length) return;
  if (V.sel && regs.some(r => V.sel.key === r.id)) V.sel = null;
  // undo puts each back where it was: expected, or its place on a waiting list
  toast(`${what} the list`, async () => {
    for (const [id, was] of done) await api('update_registration', { id, status: was || 'pending' });
  });
}

async function checkInAll() {
  const cards = readyCards(V.cup);
  V.confirm = '';
  const ids = [];
  let roster = 0, why = '';
  for (const c of cards) {
    const out = await api('admit', { registration_id: pickedReg(c).id });
    if (out) { ids.push(out.entrant_id); if (out.where === 'roster') { roster++; why = out.why; } }
  }
  if (!ids.length) return;
  toast(`${ids.length} checked in${roster ? ` — ${roster} of them are not in a draw: ${why}` : ''}`,
    async () => { for (const id of ids) await api('remove_entrant', { id }); });
}

async function walkIn(force) {
  const w = V.walk, cup = cupById(V.wcup) || {};
  const st = walkState();
  if (!nk(w.name)) return toast('Who is it? Type a name first.');
  if (cup.entry === 'pair' && !w.seek && !nk(w.partner)) return toast('Who is the partner? Or tick “No partner yet”.');
  if (walkFull() && !force && !st.reg) {
    const names = st.names.map(n => n.trim());
    const out = await api('to_waitlist', {
      cup_id: V.wcup, kind: w.seek ? 'seeking' : names.length > 1 ? 'pair' : 'single',
      name: names[0], partner_name: w.seek ? '' : names[1] || '',
      team_name: names.length > 1 ? (w.team || '').trim() : '' });
    if (!out) return;
    toast(out.status === 'waitlist'
      ? `${label(names)} on the waiting list, ${out.place}.${out.desk ? ' Who is who needs you: see the list.' : ''}`
      : `${label(names)} — there was a place after all: check them in from Expected`,
      () => api('update_registration', { id: out.registration_id, status: 'dropped' }));
    V.walk = { name: '', partner: '', team: '', seek: false };
    render();
    return;
  }
  if (w.seek) {
    const out = await api('add_registration', { cup_id: V.wcup, name: w.name.trim(), waitlist: !!force });
    if (!out) return;
    toast(out.matched_with ? `${w.name.trim()} matched with ${out.matched_with} — check them in together from Expected`
      : `${w.name.trim()} is waiting for a partner`,
      () => api('update_registration', { id: out.registration_id, status: 'dropped' }));
  } else {
    const names = st.names.map(n => n.trim());
    if (st.here) names[0] = st.as;
    const p0 = personNamed(names[0]), p1 = names[1] && personNamed(names[1]);
    const out = await api('admit', {
      cup_id: V.wcup, kind: names.length > 1 ? 'pair' : 'single',
      name: names[0], partner_name: names[1] || '', force: !!force,
      // a name the team chose; left empty, the entry is the two names joined
      team_name: names.length > 1 ? (w.team || '').trim() : '',
      person_id: p0 ? p0.id : undefined, partner_person_id: p1 ? p1.id : undefined,
    });
    if (!out) return;
    const who = names.length > 1 && (w.team || '').trim() ? (w.team || '').trim() : label(out.names || names);
    toast(out.where === 'roster' ? `${who} added, but ${out.why}.` : `${who} added`,
      () => api('remove_entrant', { id: out.entrant_id }));
  }
  V.walk = { name: '', partner: '', team: '', seek: false };
  render();
  const n = $('w-name'); if (n) n.focus();
}

/* Taking somebody out who has not played. Undo brings them back the way
   they came: their entry checked in again, or the same walk-in re-added. */
async function removeEntrant(e) {
  const out = await api('remove_entrant', { id: e.id });
  if (!out) return;
  V.sel = null;
  const r = e.registration_id && regById(e.registration_id);
  toast(r ? `${label(entNames(e))} back in Expected` : `${label(entNames(e))} removed`, r
    ? () => api('admit', { registration_id: r.id })
    : () => api('admit', { cup_id: e.cup_id, kind: e.players.length > 1 ? 'pair' : 'single',
        name: e.players[0] || e.name, partner_name: e.players[1] || '', team_name: teamName(e) }));
}

async function edit(el) {
  const v = el.value.trim();
  const e = el.dataset.e && entById(el.dataset.e);
  if (el.dataset.edit === 'player' && e) {
    const i = e.player_ids.indexOf(el.dataset.p), old = e.players[i];
    if (!v || v === old) { el.value = old; return; }
    if (await api('update_player', { id: el.dataset.p, name: v }))
      toast(`Renamed ${old} → ${v}`, () => api('update_player', { id: el.dataset.p, name: old }));
  } else if (el.dataset.edit === 'team' && e) {
    const old = e.name, now = v || e.players.join(' / ');
    if (now === old) return;
    if (await api('update_entrant', { id: e.id, name: now }))
      toast(v ? `Team name: ${v}` : 'Team name cleared', () => api('update_entrant', { id: e.id, name: old }));
  } else if (el.dataset.edit === 'cup' && e) {
    const old = e.cup_id;
    if (await api('update_entrant', { id: e.id, cup_id: el.value })) {
      V.sel = null;
      toast(`${label(entNames(e))} moved to ${cupName(el.value)}`, () => api('update_entrant', { id: e.id, cup_id: old }));
    }
  } else if (el.dataset.edit === 'reg') {
    const r = regById(el.dataset.r), f = el.dataset.f, old = r ? r[f] || '' : '';
    if (!r || v === old || (f === 'name' && !v)) { el.value = old; return; }
    if (await api('update_registration', { id: r.id, [f]: v }))
      toast('Entry updated', () => api('update_registration', { id: r.id, [f]: old }));
  }
}

/* --------------------------------------------------------------- events */

document.addEventListener('click', async ev => {
  const t = ev.target;
  if (t.closest('[data-undo]')) {
    const u = toastUndo; $('toast').hidden = true; toastUndo = null;
    if (u) { await u(); toast('Undone'); }
    return;
  }
  const a = t.closest('[data-act]');
  if (a) {
    ev.stopPropagation();
    const d = a.dataset, act = d.act;
    const card = d.k && cardByKey(d.k), e = d.e && entById(d.e);
    if (act === 'checkin' && card) {
      // "check in the registration instead" from the walk-in form: the draft is done with
      if (a.closest('#w-msg')) V.walk = { name: '', partner: '', team: '', seek: false };
      if (clashFor(card.cup, card.names)) { V.sel = { key: card.key }; return render(); }
      return checkIn(card);
    }
    if (act === 'checkin-as' && card) return checkIn(card, freeName(card.names[0]));
    if (act === 'drop' && card) return dropRegs(card.regs, `${label(card.names)} taken off`);
    if (act === 'dup' && card)
      // same_as: whoever is already here — an entry from Telegram hands them its account
      return dropRegs(card.regs, `${label(card.names)} cleared as a duplicate — taken off`, 'duplicate',
        card.here ? card.here.id : '');
    if (act === 'tg-link') {
      const e = entById(d.e), who = e && (e.people || []).find(p => p.id === d.p);
      const out = await api('tg_door_link', { person_id: d.p, url: location.origin + '/' });
      if (out && out.url) { V.tgLink = { ent: d.e, name: who ? who.name : '', url: out.url }; render(); }
      return;
    }
    if (act === 'tg-done') { V.tgLink = null; return render(); }
    if (act === 'distinct' && card) {
      const done = [];
      for (const r of card.regs) if (await api('update_registration', { id: r.id, distinct: true })) done.push(r.id);
      if (done.length) toast(`${label(card.names)} kept as a separate ${card.names.length > 1 ? 'team' : 'person'}`,
        async () => { for (const id of done) await api('update_registration', { id, distinct: false }); });
      return;
    }
    if (act === 'drop-one') { const r = regById(d.r); return r && dropRegs([r], `${label(regNames(r))} taken off`); }
    if (act === 'take-in') {
      const r = regById(d.r);
      const out = r && await api('take_in', { registration_id: r.id });
      if (out) toast(`${label(regNames(r))} taken in`, () => api('remove_entrant', { id: out.entrant_id }));
      return;
    }
    if (act === 'to-wl') {
      const r = regById(d.r);
      const out = r && await api('to_waitlist', { registration_id: r.id });
      if (out) toast(out.status === 'confirmed' ? `${label(regNames(r))} — a place was free: in`
        : `${label(regNames(r))} on the waiting list, ${out.place}.`);
      return;
    }
    if (act === 'release-ask') { V.confirm = 'release:' + d.c; return render(); }
    if (act === 'release') {
      V.confirm = '';
      const out = await api('release_no_shows', { cup_id: d.c });
      if (out) toast(`${out.lapsed} ${out.lapsed === 1 ? 'place' : 'places'} freed`);
      return;
    }
    if (act === 'walk-force') return walkIn(true);
    if (act === 'putback') {
      const r = regById(d.r);
      if (r && await api('update_registration', { id: r.id, status: 'pending' }))
        toast(`${label(regNames(r))} is back in ${beforeDoors() ? 'Registered' : 'Expected'}`,
          () => api('update_registration', { id: r.id, status: 'dropped' }));
      return;
    }
    if (act === 'all-ask') { V.confirm = 'all:' + V.cup; return render(); }
    if (act === 'to-walk') return handToWalk();
    if (act === 'all-go') return checkInAll();
    if (act === 'unconfirm') { V.confirm = ''; return render(); }
    if (act === 'rest' && e) {
      if (await api('set_resting', { entrant_id: e.id, resting: true }))
        toast(`${label(entNames(e))} sits out`, () => api('set_resting', { entrant_id: e.id, resting: false }));
      return;
    }
    if (act === 'unrest' && e) {
      if (await api('set_resting', { entrant_id: e.id, resting: false }))
        toast(`${label(entNames(e))} back in`, () => api('set_resting', { entrant_id: e.id, resting: true }));
      return;
    }
    if (act === 'gone-ask' && e) { V.confirm = 'gone:' + e.id; return render(); }
    if (act === 'gone' && e) {
      V.confirm = '';
      const out = await api('withdraw', { entrant_id: e.id, withdrawn: true });
      if (out) toast(`${label(entNames(e))} gone home${out.walkovers ? ` · ${out.walkovers} match${out.walkovers === 1 ? '' : 'es'} given to the opponent` : ''}`);
      return;
    }
    if (act === 'gone-all' && e) {
      V.confirm = '';
      const out = await api('withdraw', { entrant_id: e.id, withdrawn: true, everywhere: true, person_id: d.p });
      if (out) toast(`Gone home from ${out.entrant_ids.length} cups${out.walkovers ? ` · ${out.walkovers} match${out.walkovers === 1 ? '' : 'es'} given to the opponent` : ''}`);
      return;
    }
    if (act === 'merge' && e) {
      const into = ($('merge-' + d.p) || {}).value;
      if (!into) return;
      const was = e.players[e.player_ids.indexOf(d.p)];
      V.ident = e.id;
      if (await api('merge_players', { id: d.p, into }))
        toast(`${was} is now the same person as ${playerById(into)}`,
              () => api('split_player', { id: d.p, name: was }));
      return;
    }
    if (act === 'split' && e) {
      const name = (($('split-' + d.p) || {}).value || '').trim();
      if (!name) return;
      const twin = D.entrants.find(x => x.id !== e.id && (x.persons || []).includes(personOf(e, e.player_ids.indexOf(d.p))));
      const was = twin && twin.player_ids[(twin.persons || []).indexOf(personOf(e, e.player_ids.indexOf(d.p)))];
      V.ident = e.id;
      if (await api('split_player', { id: d.p, name }))
        toast(`${name} is somebody else now`, was ? () => api('merge_players', { id: d.p, into: was }) : null);
      return;
    }
    if (act === 'back' && e) {
      if (await api('withdraw', { entrant_id: e.id, withdrawn: false })) toast(`${label(entNames(e))} is back`);
      return;
    }
    if (act === 'remove' && e) return removeEntrant(e);
    if (act === 'dir-pick') { V.dirAdd = d.p; return render(); }
    if (act === 'dir-cancel') { V.dirAdd = ''; return render(); }
    if (act === 'dir-add') {
      const p = D.people.find(x => x.id === d.p), cup = cupById(d.c);
      V.dirAdd = '';
      if (!p || !cup) return;
      if (cup.entry === 'pair') {
        // a team needs a partner: take them to that cup's walk-in with the name in
        V.view = 'desk'; V.wcup = cup.id; V.walk = { name: p.name, partner: '', team: '', seek: false };
        render(); const f = $('w-partner'); if (f) f.focus();
        return;
      }
      const out = await api('add_from_directory', { person_id: p.id, cup_id: cup.id });
      if (out) toast(out.where === 'roster' ? `${p.name} added to ${cup.name}, but ${out.why}.` : `${p.name} added to ${cup.name}`,
        () => api('remove_entrant', { id: out.entrant_id }));
      return;
    }
    if (act === 'forget-ask') { V.confirm = 'forget:' + d.p; return render(); }
    if (act === 'forget') {
      V.confirm = '';
      const p = D.people.find(x => x.id === d.p);
      if (await api('remove_person', { id: d.p })) toast(`Forgot ${p ? p.name : 'them'}`);
      return;
    }
    return;
  }
  const w = t.closest('[data-wcup]');
  if (w) { V.wcup = w.dataset.wcup; render(); const f = $('w-name'); if (f) f.focus(); return; }
  const l = t.closest('[data-list]');
  if (l) { V.list = l.dataset.list; V.sel = null; render(); return; }
  const mo = t.closest('[data-more]');
  if (mo) { V.more[mo.dataset.more] = !V.more[mo.dataset.more]; render(); return; }
  const b = t.closest('[data-cup],[data-dir],[data-phone],[data-filter],[data-close],[data-sel-reg],[data-sel-ent]');
  if (!b || t.closest('input,select,label')) return;
  if (b.dataset.cup) {
    V.view = 'desk'; V.cup = b.dataset.cup === '*' ? '' : b.dataset.cup; V.sel = null; V.kb = -1; V.confirm = '';
    if (V.cup) V.wcup = V.cup;
    try { localStorage.setItem('tt_desk_cup', V.cup); } catch (e) { }
  }
  else if (b.dataset.dir) { V.view = 'dir'; V.sel = null; }
  else if (b.dataset.phone) V.phone = b.dataset.phone;
  else if (b.dataset.filter) V.filter = b.dataset.filter;
  else if (b.dataset.close) V.sel = null;
  else if (b.dataset.selReg) {
    V.sel = { key: b.dataset.selReg }; V.confirm = '';
    V.kb = (V._cards || []).findIndex(c => c.key === b.dataset.selReg);
  }
  else if (b.dataset.selEnt) { V.sel = { ent: b.dataset.selEnt }; V.confirm = ''; }
  render();
});

document.addEventListener('toggle', ev => {
  if (ev.target.id === 'resolved') V.openRes = ev.target.open;
  if (ev.target.id === 'activity') V.openAct = ev.target.open;
}, true);

/* A name nobody is expecting goes to the walk-in, already typed. */
function handToWalk() {
  if (V.cup) V.wcup = V.cup;
  V.walk = { name: V.q.trim(), partner: '', team: '', seek: false };
  V.q = '';
  render();
  const pair = (cupById(V.wcup) || {}).entry === 'pair';
  const f = $(pair ? 'w-partner' : 'w-name');
  if (f) f.focus();
  const wk = $('walkform');
  if (wk) { wk.classList.remove('flash'); void wk.offsetWidth; wk.classList.add('flash'); }
}
document.addEventListener('input', ev => {
  const t = ev.target;
  if (t.id === 'q') { V.q = t.value; V.kb = -1; render(); }
  else if (t.id === 'dir-q') { V.dirQ = t.value; render(); }
  else if (t.id === 'w-team') V.walk.team = t.value;
  else if (t.id === 'w-name' || t.id === 'w-partner') {
    V.walk[t.id === 'w-name' ? 'name' : 'partner'] = t.value;
    // only the message and the button change; the inputs stay under the cursor
    const st = walkState();
    $('w-msg').innerHTML = walkMsg(st);
    $('w-add').innerHTML = walkButton(st);
    $('w-add').classList.toggle('ready', !!nk(V.walk.name));
  }
});
document.addEventListener('change', ev => {
  const t = ev.target;
  if (t.dataset.pick) { V.pick[t.dataset.pick] = t.value; render(); return; }
  if (t.id === 'w-seek') { V.walk.seek = t.checked; render(); const n = $('w-name'); if (n) n.focus(); return; }
  if (t.dataset.edit) edit(t);
});
document.addEventListener('submit', ev => {
  if (ev.target.id !== 'walkform') return;
  ev.preventDefault();
  walkIn();
});
document.addEventListener('keydown', ev => {
  if (!D || V.view !== 'desk') return;
  const el = document.activeElement || {};
  const typing = /INPUT|TEXTAREA|SELECT/.test(el.tagName || '');
  if (ev.key === 'Escape') {
    if (typing && el.id === 'q') V.q = '';
    if (typing) el.blur();
    V.sel = null; V.kb = -1; V.confirm = ''; render(); return;
  }
  if (typing) {
    // Enter in a detail field saves it, the way leaving the field does
    if (ev.key === 'Enter' && el.dataset && el.dataset.edit) { ev.preventDefault(); el.blur(); }
    // Enter in the search checks in the top match, or hands the name to the walk-in
    if (ev.key === 'Enter' && el.id === 'q' && filtering()) {
      ev.preventDefault();
      const top = document.querySelector('.xr.top [data-act="checkin"]');
      if (top) top.click();
      else if (!(V._cards || []).length) handToWalk();
    }
    return;
  }
  if (ev.key === '/') { ev.preventDefault(); const q = $('q'); if (q) q.focus(); }
  else if (ev.key === 'n') { ev.preventDefault(); const n = $('w-name'); if (n) n.focus(); }
  else if (ev.key === 'ArrowDown' || ev.key === 'ArrowUp') {
    const cards = V._cards || [];
    if (!cards.length) return;
    ev.preventDefault();
    V.kb = ev.key === 'ArrowDown' ? Math.min(cards.length - 1, V.kb + 1) : Math.max(0, V.kb - 1);
    V.sel = { key: cards[V.kb].key };
    render();
    const c = document.querySelector('.xr.sel');
    if (c) c.scrollIntoView({ block: 'nearest' });
  }
  else if (ev.key === 'Enter' && V.sel && V.sel.key) {
    const card = cardByKey(V.sel.key);
    if (!card || card.seeking) return;
    ev.preventDefault();
    if (clashFor(card.cup, card.names)) return;     // the panel is already asking
    const next = (V._cards || [])[V.kb + 1];
    checkIn(card).then(() => {
      if (!next) return;
      V.sel = { key: next.key }; render();
      V.kb = (V._cards || []).findIndex(c => c.key === next.key);
    });
  }
});

load().then(listen);
