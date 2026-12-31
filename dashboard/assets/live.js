// Keeps an open page up to date: asks /now every half minute while somebody looks at it. The same file runs on the dashboard and on the company pages.
(() => {
  // on a phone the filters wait behind one button, and the open tab is moved into sight
  for (const f of document.querySelectorAll('form.filters')) {
    const on = [...f.elements].filter(x => x.name && x.type !== 'hidden' && (x.type === 'checkbox' ? x.checked : x.type !== 'search' && x.value)).length, b = document.createElement('button');
    b.type = 'button'; b.className = 'fold'; b.textContent = 'Filters' + (on ? ` (${on} on)` : ''); b.setAttribute('aria-expanded', 'false');
    b.addEventListener('click', () => b.setAttribute('aria-expanded', String(f.classList.toggle('show'))));
    const s = f.querySelector('.ask'); if (s) s.after(b); else f.before(b);
  }
  // the key / goes to the search of the page, as in many tools
  document.addEventListener('keydown', e => {
    if (e.key !== '/' || e.ctrlKey || e.metaKey || e.altKey || e.target.closest('input, textarea, select, [contenteditable], dialog')) return;
    const i = document.querySelector('.ask input') || document.querySelector('.find input');
    if (i) { e.preventDefault(); i.focus(); i.select(); }
  });
  for (const t of document.querySelectorAll('.tabs')) { const a = t.querySelector('[aria-current], [aria-selected=true]'); if (a && t.scrollWidth > t.clientWidth) t.scrollLeft = a.offsetLeft - 60; }
  const box = document.getElementById('live'), D = window.PAGE || {}, SAY = {searcher: 'Searcher', scout: 'Scout', filler: 'Company look-up', matcher: 'Matcher', reader: 'AI Reader', checker: 'Checker', guard: 'Guard', closer: 'Closer', writer: 'Writer', lemlist: 'lemlist', crm: 'Pipedrive log'};
  if (!box) return;
  let touched = false, wait = 0;
  const fmt = n => n.toLocaleString('en-GB'), clock = s => { const d = new Date(s.replace(' ', 'T').slice(0, 19) + 'Z'); return isNaN(d) ? '' : (Date.now() - d > 72e6 ? d.toLocaleDateString('en-GB', {day: 'numeric', month: 'short'}) + ', ' : '') + d.toLocaleTimeString('en-GB', {hour: '2-digit', minute: '2-digit'}); };
  const marks = c => { for (const [id, n] of Object.entries({find: c.find + (c.auto ? 0 : c.choose), send: c.send, talk: (c.talk || 0) + (c.due || 0)})) { const a = document.querySelector(`.path [data-step="${id}"]`); if (!a) continue; let b = a.querySelector('em'); if (!n) { if (b) b.remove(); continue; } if (!b) a.append(b = document.createElement('em')); b.textContent = n > 99 ? '99+' : n; b.title = `${fmt(n)} new or waiting`; } };
  const say = (words, tone) => { box.className = 'live ' + tone; box.textContent = words; };
  // somebody is in the middle of something: never take the page away from them
  const busy = () => touched || document.querySelector('[data-open="yes"], dialog[open]') || /^(INPUT|TEXTAREA|SELECT)$/.test(document.activeElement?.tagName || '');
  document.addEventListener('input', e => { if (e.target.closest('form') || e.target.form) touched = true; });
  const ask = async () => {
    clearTimeout(wait);
    if (document.hidden) return;
    try {
      const r = await fetch('/now', {cache: 'no-store'});
      if (r.status === 401) return say('Logged out. Load the page again', 'look');
      if (!r.ok) throw 0;
      const n = await r.json();
      if (n.stamp) {
        marks(n.counts);
        if (D.stamp && n.stamp !== D.stamp) {
          if (!busy()) return location.reload();
          const a = document.createElement('a'); a.href = ''; a.textContent = 'New numbers are in. Show them'; a.addEventListener('click', e => { e.preventDefault(); location.reload(); });
          box.className = 'live now'; box.replaceChildren(a);
        } else say(n.working ? `${SAY[n.working] || 'The engine'} is working now` : n.last ? `Up to date. The engine last ran at ${clock(n.last)}` : 'Up to date', n.working ? 'now' : 'good');
      }
      wait = setTimeout(ask, n.stamp && !n.counting ? 30000 : 5000);
    } catch { say('No connection. Trying again', 'look'); wait = setTimeout(ask, 60000); }
  };
  document.addEventListener('visibilitychange', () => { if (!document.hidden) ask(); });
  D.marks = marks;                                                                    // a page that changes a number by itself says so here
  if (D.counts) marks(D.counts);
  ask();
  // after a button the list stays where it was
  const key = 'at ' + location.pathname;
  document.addEventListener('submit', e => { if (e.target.method === 'post') sessionStorage.setItem(key, scrollY); });
  const y = sessionStorage.getItem(key);
  if (y !== null) { sessionStorage.removeItem(key); addEventListener('load', () => setTimeout(() => scrollTo({top: +y, behavior: 'instant'}))); }
})();
