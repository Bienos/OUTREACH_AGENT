"use strict";
// A new choice shows its list at once. Empty fields stay out of the address, so that a saved address is short.
const form = document.getElementById('filters');
const go = () => { const p = new URLSearchParams(); for (const [k, v] of new FormData(form)) if (v) p.set(k, v); location.href = '/companies' + (p.size ? '?' + p : ''); };
form.addEventListener('submit', e => { e.preventDefault(); go(); });
for (const f of form.querySelectorAll('select, [type=checkbox]')) f.addEventListener('change', go);
// Back in the browser brings the old page, and its fields have to say the same as its address
addEventListener('pageshow', e => { if (e.persisted) form.reset(); });
