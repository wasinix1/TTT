/* The phone page's service worker: it is only here for Web Push (tt/push.py).
   It caches nothing — the page is live or it is wrong — and does one thing
   with a push: show it, so a locked phone still hears "Table 2 — you're on".
   A later call carries the same tag and replaces the earlier one.

   A call can carry buttons (docs/plan-door-challenge-friction.md 3.3):
   "Stimmt" under the other side's result, "Pause" under "get ready",
   "Annehmen" / "Nein" under a challenge. Android
   shows it; tapping it sends what the page would have sent, with the key
   this phone holds (in the push, which is encrypted to this phone alone).
   iPhones show no buttons, so there the tap opens the page instead. */

self.addEventListener('install', () => self.skipWaiting());
self.addEventListener('activate', e => e.waitUntil(self.clients.claim()));

self.addEventListener('push', e => {
  let d = {};
  try { d = e.data ? e.data.json() : {}; } catch (x) { d = { body: e.data ? e.data.text() : '' }; }
  const acts = d.key && Array.isArray(d.acts) ? d.acts.slice(0, 2) : [];
  e.waitUntil(self.registration.showNotification(d.title || 'TTT', {
    body: d.body || '',
    tag: d.tag || 'ttt',
    renotify: true,
    requireInteraction: !!d.sticky,
    vibrate: [220, 90, 220, 90, 220],
    icon: '/static/icon-192.png',
    badge: '/static/icon-192.png',
    actions: acts.map((a, i) => ({ action: 'a' + i, title: a.title })),
    data: { url: d.url || '/', acts, key: acts.length ? d.key : '' },
  }));
});

self.addEventListener('notificationclick', e => {
  e.notification.close();
  const d = e.notification.data || {};
  const act = /^a\d$/.test(e.action || '') && d.key ? (d.acts || [])[+e.action.slice(1)] : null;
  if (act) {
    e.waitUntil(fetch('/api/player', {
      method: 'POST', cache: 'no-store',
      headers: { 'Content-Type': 'application/json', 'X-Player': d.key },
      body: JSON.stringify({ op: act.op, data: act.data || {} }),
    }).then(async r => {
      if (r.ok) return;
      // it did not go through (settled meanwhile, or offline): say so, and
      // let a tap open the page where it can be done by hand
      const j = await r.json().catch(() => ({}));
      return self.registration.showNotification('TTT', {
        body: j.error || 'Das hat nicht geklappt — öffne die Seite.', tag: 'ttt-act', data: { url: '/' },
      });
    }).catch(() => { }));
    return;
  }
  const url = d.url || '/';
  e.waitUntil(self.clients.matchAll({ type: 'window', includeUncontrolled: true }).then(ws => {
    for (const w of ws) if ('focus' in w) {
      // the page is open already: tell it where to go (the score pad)
      if (url !== '/') w.postMessage({ open: url });
      return w.focus();
    }
    return self.clients.openWindow(url);
  }));
});
