"use strict";
// A new choice shows its list at once. Empty fields stay out of the address, so that a saved address is short.
const form = document.getElementById('filters');
if (form) {
  const go = () => { const p = new URLSearchParams(); for (const [k, v] of new FormData(form)) if (v) p.set(k, v); location.href = form.getAttribute('action') + (p.size ? '?' + p : '') + (form.dataset.hash || ''); };
  form.addEventListener('submit', e => { e.preventDefault(); go(); });
  for (const f of form.querySelectorAll('select, [type=checkbox]')) f.addEventListener('change', go);
  // Back in the browser brings the old page, and its fields have to say the same as its address
  addEventListener('pageshow', e => { if (e.persisted) form.reset(); });
}
// A small box next to the mouse says what a dot is and how many points a week had. The keyboard gets it too
const tip = document.getElementById('tip');
if (tip) for (const a of document.querySelectorAll('.chart svg a, .chart .week')) {
  const show = () => {
    const b = document.createElement('b'); b.textContent = a.dataset.say;
    tip.replaceChildren(b, a.dataset.more); tip.hidden = false;
    const all = tip.parentElement.getBoundingClientRect(), at = a.querySelector('circle:last-of-type').getBoundingClientRect(), x = at.left + at.width / 2 - all.left;
    tip.style.left = Math.max(0, Math.min(x + 14 + tip.offsetWidth > all.width ? x - 14 - tip.offsetWidth : x + 14, all.width - tip.offsetWidth)) + 'px';
    tip.style.top = at.bottom - all.top + 14 + 'px';
  };
  for (const on of ['mouseenter', 'focus']) a.addEventListener(on, show);
  for (const off of ['mouseleave', 'blur']) a.addEventListener(off, () => { tip.hidden = true; });
}
// A search takes a while: the button says so, and a second click does nothing
for (const f of document.querySelectorAll('form[data-wait]')) f.addEventListener('submit', e => {
  if (f.dataset.on) return e.preventDefault();
  f.dataset.on = 1;
  const b = f.querySelector('button'); b.dataset.say = b.textContent; b.textContent = f.dataset.wait + '…'; b.setAttribute('aria-busy', 'true');
});
addEventListener('pageshow', e => { if (e.persisted) for (const f of document.querySelectorAll('form[data-on]')) { delete f.dataset.on; const b = f.querySelector('button'); b.textContent = b.dataset.say; b.removeAttribute('aria-busy'); } });
// Photos that are looked for right now: each one takes its place when it is there
for (const f of document.querySelectorAll('[data-late]')) for (const s of [6, 14]) setTimeout(() => {
  if (f.querySelector('img')) return;
  const i = new Image(56, 56); i.alt = ''; i.onload = () => { if (!f.querySelector('img')) f.replaceChildren(i); }; i.src = f.dataset.late + '&t=' + s;
}, s * 1000);
// What our emails said is being read right now: the part of the page that shows it is loaded again, unless somebody is reading in it
const soon = document.querySelector('[data-soon]');
if (soon) for (const s of [4, 9, 18]) setTimeout(async () => {
  if (!soon.dataset.soon || soon.querySelector('details[open]')) return;
  try {
    const r = await fetch(location.href, {headers: {'x-again': '1'}}), next = r.ok && new DOMParser().parseFromString(await r.text(), 'text/html').getElementById(soon.id);
    if (next) { soon.replaceChildren(...next.childNodes); if (!next.dataset.soon) delete soon.dataset.soon; }
    if (s === 18) soon.querySelector('[role=status]')?.remove();
  } catch {}
}, s * 1000);
// Tree or list: the browser remembers which one, for every company
const views = document.querySelector('.views');
if (views) {
  const show = v => { for (const b of views.children) { const on = b.dataset.view === v; b.setAttribute('aria-pressed', on); document.getElementById('view-' + b.dataset.view).hidden = !on; } };
  views.hidden = false;
  try { if (localStorage.getItem('committee') === 'list') show('list'); } catch {}
  views.addEventListener('click', e => { const v = e.target.dataset.view; if (v) { show(v); try { localStorage.setItem('committee', v); } catch {} } });
}
