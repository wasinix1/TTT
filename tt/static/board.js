/* The wall display. Read-only, no controls, refreshes itself.
   It answers one question — when am I playing — and nothing else. */

const esc = s => String(s ?? '').replace(/[&<>"']/g, c =>
  ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const $ = id => document.getElementById(id);
// pairs read as people say them: "Anna & Max", with the same ampersand as everywhere
const nm = s => String(s ?? '').split(' / ').join(' & ');

/* Columns for the tables in play, so the blocks are always equal and never a
   full-width straggler: 3 tables are 3 across (or stacked when cups share the
   width), 4 are 2x2, and so on. A cup sharing the width stacks two tables
   too: side by side, the big table number leaves the names no room. */
function colsFor(n, multi) {
  if (multi) return n >= 4 && n % 2 === 0 ? 2 : 1;
  if (n <= 2) return Math.max(1, n);
  return n <= 3 ? n : n % 3 === 0 ? 3 : n % 2 === 0 ? 2 : 3;
}

// knockout rounds as the draw names them, in German on the wall
const roundDe = n => ({ 'Final': 'Finale', 'Semi-final': 'Halbfinale', 'Quarter-final': 'Viertelfinale',
  'Third place': 'Spiel um Platz 3', '3rd place': 'Spiel um Platz 3' })[n] || n.replace(/^Round of (\d+)$/, 'Runde der $1');
function when(r) {
  const x = (r.elsewhere || [])[0];
  if (x) return `${x.name} spielt gerade${x.cup ? ' im ' + x.cup : ' woanders'}`;
  if (r.after) return 'nach dem laufenden Spiel';
  if (r.blocked) return 'spielt noch';
  if (r.on_deck) return 'gleich';
  if (r.eta_min == null) return '';
  return 'ca. ' + r.eta_min + ' Min.';
}

/* v2: rows are bigger, so how many fit is measured after layout rather than
   estimated — a cut-off row is worse than a shorter list. Rows fill the
   first column top to bottom, then the next; rows that fit nowhere are
   removed and replaced by one "and N more" line. */
function fit() {
  document.querySelectorAll('#cups .list').forEach(list => {
    const total = +list.dataset.total || 0;
    const rows = [...list.querySelectorAll('.q[data-r]')];
    const cols = [...list.querySelectorAll('.col')];
    if (!rows.length || !cols.length) return;
    rows.forEach(r => r.remove());
    const bottom = list.getBoundingClientRect().bottom;
    const over = el => el.getBoundingClientRect().bottom > bottom + 1;
    let shown = 0, c = 0;
    while (shown < rows.length && c < cols.length) {
      cols[c].appendChild(rows[shown]);
      if (!over(rows[shown])) { shown++; continue; }
      rows[shown].remove();
      // a column that cannot take even one row is not going to take the next
      if (!cols[c].children.length) break;
      c++;
    }
    if (shown >= total) return;
    const more = document.createElement('div');
    more.className = 'q more';
    (cols[c] || cols[cols.length - 1]).appendChild(more);
    const label = () => { more.innerHTML = `<span class="n"></span><span class="w">und ${total - shown} weitere</span>`; };
    label();
    while (shown > 0 && more.getBoundingClientRect().bottom > bottom + 1) {
      rows[--shown].remove();
      label();
    }
  });
}

// the clock in the corner: 24-hour, and it keeps time between updates
function tick() { const d = new Date(); $('sub').textContent = d.getHours() + ':' + String(d.getMinutes()).padStart(2, '0'); }
setInterval(tick, 15000);

/* A wall for one room: /board?cup=<id> (or several, comma-separated) shows
   only those cups — two cups in two rooms, each with its own screen. The
   console's Links hand out one such link per cup. */
const ONLY = (new URLSearchParams(location.search).get('cup') || '').split(',').filter(Boolean);
const mine = id => !ONLY.length || ONLY.includes(id);

function render(S) {
  $('title').textContent = S.event.name || '';
  const bs = (S.board || []).filter(b => mine(b.cup_id));
  tick();
  if (!bs.length) {
    const only = ONLY.length === 1 && (S.cups || []).find(c => c.id === ONLY[0]);
    $('cups').innerHTML = `<div class="cup"><h2><b>${esc(only ? only.name : 'Noch läuft nichts')}</b></h2>${
      only ? '<div class="list"><div class="col"><div class="q"><span class="w" style="color:var(--ink-2)">Noch läuft nichts</span></div></div></div>' : ''}</div>`;
    $('note').textContent = '';
    return;
  }
  const wide = window.innerWidth > window.innerHeight;
  const shared = bs.length > 1 && wide;
  // a cup with the whole width of a landscape screen reads its queue in two columns
  const qcols = bs.length === 1 && wide ? 2 : 1;
  $('cups').classList.toggle('shared', shared);
  $('cups').innerHTML = bs.map(b => {
    const cup = S.cups.find(c => c.id === b.cup_id);
    // a match far past how long matches take tonight has most likely been
    // played with nobody entering it: on a night players enter their own,
    // the wall is where they will see the nudge
    const scores = cup && cup.player_scores != null ? cup.player_scores : S.event.player_scores;
    const late = m => scores && m.started_ts && b.overdue_after
      && Date.now() / 1000 - m.started_ts > b.overdue_after;
    const cols = colsFor(b.playing.length, shared);
    const now = b.playing.map(m => `<div class="now"><div class="s">
      <div class="t">${late(m) ? 'Ergebnis eintragen!' : m.last ? 'Letztes Spiel hier' : m.round ? roundDe(m.round) : m.challenge ? 'Forderung' : shared ? '' : 'Jetzt'}</div>
      <div class="p"><span>${esc(nm(m.a))}</span><span>${esc(nm(m.b))}</span></div></div>
      <div class="no" aria-label="Tisch ${m.table}">${m.table}</div></div>`).join('')
      || `<div class="now idle"><div class="t">&nbsp;</div><div class="p">Noch kein Spiel</div></div>`;
    const rows = b.up.map((r, i) => `${r.free && !(b.up[i - 1] || {}).free ? `<div class="qh">Freies Spiel · zählt nicht</div>` : ''}
      <div class="q ${r.on_deck ? 'ondeck' : ''}${r.free ? ' free' : ''}" data-r>
        <span class="n">${r.position}</span>
        <span class="w"><span class="t">${esc(nm(r.a))}</span>${r.b ? `<span class="t"><span class="vs">${r.challenge ? 'fordert' : 'vs'}</span>${esc(nm(r.b))}</span>` : ''}</span>
        ${when(r) ? `<span class="e when">${esc(when(r))}</span>` : ''}
      </div>`).join('');
    return `<div class="cup">
      <h2><b>${esc(cup ? cup.name : (S.event.name || 'Heute'))}</b>
        <span>${esc(b.tables_label)}</span></h2>
      <div class="live" data-cols="${cols}" style="--cols:${cols}">${now}</div>
      <div class="list" data-total="${b.total}" style="--qcols:${qcols}"><div class="col">${rows || '<div class="q"><span class="w" style="color:var(--ink-2)">Niemand wartet</span></div>'}</div>${'<div class="col"></div>'.repeat(qcols - 1)}</div>
    </div>`;
  }).join('');
  fit();
  if (document.fonts && document.fonts.status !== 'loaded') document.fonts.ready.then(() => { last = -1; poll(); });
  const waiting = bs.reduce((n, b) => n + b.waiting, 0);
  const left = bs.reduce((n, b) => n + b.total, 0);
  $('note').textContent = left ? `noch ${left} ${left === 1 ? 'Spiel' : 'Spiele'}` + (waiting ? ` · ${waiting} ${waiting === 1 ? 'wartet' : 'warten'}` : '') : '';
  howTo(S, bs);
}

/* What a player has to do, said where everybody looks — only on a night the
   cups on the wall let players check in or enter their own results. */
function howTo(S, bs) {
  const el = $('how');
  const rule = (c, k) => c && c[k] != null ? c[k] : k === 'player_scores' ? !!S.event.player_scores : false;
  const cups = bs.map(b => S.cups.find(c => c.id === b.cup_id)).filter(Boolean);
  const checkin = cups.some(c => rule(c, 'self_checkin'));
  const scores = cups.some(c => rule(c, 'player_scores'));
  if (!checkin && !scores) { el.hidden = true; return; }
  // tonight's code only reaches a wall opened from the console (?d=);
  // without it, the QR would open a page that can only look
  const code = S.checkin_code || '';
  const steps = [
    ['Handy', code ? (checkin ? 'Code scannen — einchecken oder Namen tippen' : 'Code scannen — Namen tippen')
      : 'Code am Eingang scannen — Namen tippen'],
    checkin ? ['Kurz weg?', 'Pause tippen, damit niemand auf dich wartet'] : null,
    scores ? ['Nach dem Spiel', 'Ergebnis eintragen — die andere Seite bestätigt'] : null,
  ].filter(Boolean);
  const qr = code ? `/api/qr.svg?u=${encodeURIComponent(location.origin + '/checkin?v=' + code)}` : '';
  // how full each cup with a limit is, once the doors are open: the part of
  // the door poster that cannot be printed ("Doppel: 14 von 16 · Warteliste 2")
  const counts = S.cups.filter(c => c.door && rule(c, 'self_checkin') && mine(c.id)).map(c =>
    `${c.name}: ${c.door.taken} von ${c.door.max}` + (c.door.waiting ? ` · Warteliste ${c.door.waiting}` : ''));
  // one line per cup, so a line never breaks in the middle of one
  if (counts.length) steps.push(['Plätze', counts.join('\n')]);
  const html = `${qr ? `<img src="${qr}" alt="" onerror="this.remove()">` : ''}
    <ol>${steps.map(([h, t]) => `<li><b>${esc(h)}</b>${esc(t)}</li>`).join('')}</ol>`;
  if (el.dataset.html !== html) { el.innerHTML = html; el.dataset.html = html; }
  el.hidden = false;
}

/* The wall display can be pointed at the sandbox too — see tt/simulate.py.
   Same flag on every request, for the same reason. */
const SIMV = (v => v === '1' || v === 'live' ? v : '')(new URLSearchParams(location.search).get('sim'));
const SIM = !!SIMV;
// the door key, when the console opened this wall: it carries tonight's
// code for the poster strip, and nothing else here uses it
const DOOR = new URLSearchParams(location.search).get('d') || '';
const simq = sep => (SIM ? sep + 'sim=' + SIMV : '');

let last = -1, etag = null, shown = null;
async function poll() {
  try {
    const h = {};
    if (etag && last >= 0) h['If-None-Match'] = etag;
    if (DOOR) h['X-Key'] = DOOR;
    const r = await fetch('/api/state' + simq('?'), { headers: h });
    if (r.status === 304) return;
    etag = r.headers.get('ETag');
    const s = await r.json();
    if (s.version !== last) { last = s.version; shown = s; render(s); }
  } catch (e) { /* the next tick will catch up */ }
}

/* Same push-then-poll arrangement the console uses: a result lands on the
   wall in about the time it takes the referee to look up. */
function stream() {
  let es;
  try { es = new EventSource('/api/stream' + simq('?')); } catch (e) { return; }
  es.onmessage = e => { if (+e.data !== last) poll(); };
  es.onerror = () => { es.close(); setTimeout(stream, 3000); };
}

if (SIM) { document.body.classList.add('sim'); document.title = 'SIM · ' + document.title; }

poll();
stream();
setInterval(poll, 15000);
// the clock moves on its own: a table running long is noticed without a result
setInterval(() => { if (last >= 0) poll(); if (shown) render(shown); }, 60000);
window.addEventListener('resize', () => { last = -1; poll(); });
