// Shows the pages in Polish. It comes first on the page and only when somebody chose PL in the bar. engine/polish.py puts the words of config/polish/ in here.
// It changes only what stands on the screen, before it is drawn. What is saved, sent or written to somebody stays as it is, and a text without Polish words stays English.
(root => {
  const MONTHS = 'January February March April May June July August September October November December'.split(' '), OF = 'stycznia lutego marca kwietnia maja czerwca lipca sierpnia września października listopada grudnia'.split(' '), NAMED = 'styczeń luty marzec kwiecień maj czerwiec lipiec sierpień wrzesień październik listopad grudzień'.split(' '), DAYS = {Monday: 'poniedziałek', Tuesday: 'wtorek', Wednesday: 'środa', Thursday: 'czwartek', Friday: 'piątek', Saturday: 'sobota', Sunday: 'niedziela'}, CUT = 'sty lut mar kwi maj cze lip sie wrz paź lis gru'.split(' ');
  const at = m => MONTHS.findIndex(x => x === m || x.slice(0, 3) === m || (m === 'Sept' && x === 'September'));
  // 1,234.5 -> 1 234,5
  const number = s => s.replace(/,(?=\d{3})/g, '\u00a0').replace('.', ',');
  // 1 punkt, 2 punkty, 5 punktów, 2,5 punktu
  const plural = (s, [one, few, many, part = few]) => { const n = +s.replace(/[^\d.]/g, ''); return n === 1 ? one : !Number.isInteger(n) ? part : n % 10 > 1 && n % 10 < 5 && (n % 100 < 12 || n % 100 > 14) ? few : many; };
  const date = s => {
    if (/^\d\d:\d\d$/.test(s)) return s;
    const w = /^([A-Z][a-z]+day) (?=\d)/.exec(s); if (w) { const d = date(s.slice(w[0].length)); return d && DAYS[w[1]] ? `${DAYS[w[1]]}, ${d}` : null; }
    let m = /^(\d{1,2}) ([A-Z][a-z]+)( \d{4})?(,? \d\d:\d\d)?( UTC)?$/.exec(s), i = m ? at(m[2]) : -1;
    if (i >= 0) return `${m[1]} ${m[2] === MONTHS[i] ? OF[i] : CUT[i]}${m[3] || ''}${m[4] || ''}${m[5] || ''}`;
    m = /^([A-Z][a-z]+)( \d{4})?$/.exec(s); i = m ? at(m[1]) : -1;
    return i >= 0 ? (m[1] === MONTHS[i] ? NAMED : CUT)[i] + (m[2] || '') : null;
  };
  // [person waits|people wait] stands for both
  const forms = s => { const m = /\[([^[\]]*\|[^[\]]*)\]/.exec(s); return m ? m[1].split('|').flatMap(x => forms(s.slice(0, m.index) + x + s.slice(m.index + m[0].length))) : [s]; };
  // {n} is a number. {t} is one of our texts: without Polish for it the whole text stays as it is. {y} is translated when we can, else it stays. {d} is a date. {x} is a name or the words of somebody else. {n:osoba|osoby|osób} chooses the form
  const make = words => {
    const exact = new Map(), first = new Map(), open = [], digits = [], known = new Map();
    for (const [en, pl] of Object.entries(words).flatMap(([en, pl]) => forms(en).map(f => [f, pl]))) {
      const names = [...en.matchAll(/\{(\w+)\}/g)].map(m => m[1]);
      if (!names.length) { exact.set(en, pl); continue; }
      const plain = en.split(/\{\w+\}/), is = new RegExp('^' + plain.map((p, i) => p.replace(/[.*+?^${}()|[\]\\]/g, '\\$&') + (i < names.length ? names[i][0] === 'n' ? '(\\d[\\d,.]*\\d\\+?|\\d\\+?)' : '(.+?)' : '')).join('') + '$', 's');
      const one = {is, names, pl, size: plain.join('').length}, k = plain[0].slice(0, 2);
      (k.length ? k.length < 2 ? open : first.get(k) || first.set(k, []).get(k) : names[0][0] === 'n' ? digits : open).push(one);
    }
    for (const l of [open, digits, ...first.values()]) l.sort((a, b) => b.size - a.size);        // the one with the most words of its own counts
    const whole = s => {
      if (exact.has(s)) return exact.get(s);
      if (/^\d{1,3}(,\d{3})+$|^\d+\.\d+$/.test(s)) return number(s);
      const d = date(s); if (d) return d;
      for (const l of [/^\d/.test(s) ? digits : [], first.get(s.slice(0, 2)) || [], open]) for (const p of l) {
        const m = p.is.exec(s); if (!m) continue;
        const got = {}, texts = {}; p.names.forEach((n, i) => { got[n] = m[i + 1]; if ('tyd'.includes(n[0])) texts[n] = n[0] === 'd' ? date(got[n]) : say(got[n]); });
        if (Object.entries(texts).some(([n, x]) => x == null && n[0] !== 'y')) continue;
        return p.pl.replace(/\{(\w+)(?::([^}]*))?\}/g, (_, n, forms) => forms != null ? plural(got[n], forms.split('|')) : n[0] === 'n' ? number(got[n]) : texts[n] ?? got[n]);
      }
      return null;
    };
    // sentences one after the other, or a short list with commas: each part by itself. All sentences have to be ours, or it is somebody else's text
    const parts = s => {
      const lines = s.split(/(?<=[.?!:]) (?=[A-Z0-9“])/);
      // two or three can stand in the words as one
      const from = i => { if (i === lines.length) return []; for (let to = i + 1; to <= Math.min(lines.length, i + 6); to++) { const got = near(lines.slice(i, to).join(' ')) ?? (to === i + 1 ? list(lines[i]) : null), rest = got == null ? null : from(to); if (rest) return [got, ...rest]; } return null; };
      const all = lines.length > 1 && from(0); if (all) return all.join(' ');
      const dots = s.split(' · ').map(l => near(l) ?? list(l) ?? (/^\p{Lu}\S*$/u.test(l) ? l : null));
      return dots.length > 1 && dots.every(x => x != null) ? dots.join(' · ') : list(s);
    };
    // the same words with a small first letter, with a full stop, or with a comma or bracket around them
    const near = s => {
      let r = whole(s), m; if (r != null) return r;
      if (/^[a-z]/.test(s) && s.length > 4 && (r = whole(s[0].toUpperCase() + s.slice(1))) != null) return r[0].toLowerCase() + r.slice(1);
      if (s.endsWith('.') && (r = near(s.slice(0, -1))) != null) return r + '.';
      if ((m = /^([,.(] ?)?(.*?)([,:)]?)$/s.exec(s)) && (m[1] || m[3]) && (r = near(m[2]) ?? parts(m[2])) != null) return (m[1] || '') + r + m[3];
      return null;
    };
    const list = s => {
      if (s.length > 200 || !s.includes(', ')) return null;
      const dot = s.endsWith('.') ? '.' : '', all = s.slice(0, s.length - dot.length).split(', '), said = all.map(near);
      const kept = all.filter((x, i) => said[i] == null);                                       // a name and a job may stand between them
      return kept.length <= (dot ? 0 : 2) && kept.every(x => /^[^a-z]/.test(x)) && kept.length < all.length ? said.map((x, i) => x ?? all[i]).join(', ') + dot : null;
    };
    const say = s => { if (known.has(s)) return known.get(s); known.set(s, null); const r = exact.get(s) ?? parts(s) ?? near(s); if (known.size > 20000) known.clear(); known.set(s, r); return r; };
    return say;
  };
  if (typeof module === 'object') { module.exports = {make}; return; }                                          // the tests ask it without a page

  // LEAVE: names of companies, quotes, and the emails and messages themselves. They are shown exactly as they go out or came in
  const WORDS = /*WORDS*/{}, say = make(WORDS), done = new Set(), LEAVE = 'script,style,textarea,blockquote,[contenteditable],[translate=no],.firm,.in2>p,.subj b,.txt,.body5,.chat5,.bub', SAID = ['title', 'aria-label', 'placeholder', 'alt', 'data-say', 'data-more', 'data-wait'];
  const turn = (s, button) => {
    if (!s || done.has(s) || !/[A-Za-z]|\d[,.]\d/.test(s)) return null;
    const bare = s.replace(/\s+/g, ' ').trim(), pl = (button && WORDS[`${location.pathname} button ${bare}`]) ?? say(bare);             // a word can mean something else on one button
    if (pl == null || pl === bare) return null;
    const out = /^\s*/.exec(s)[0] + pl + /\s*$/.exec(s)[0];
    done.add(out); return out;
  };
  const text = t => { const p = t.parentElement; if (!p || p.closest(LEAVE)) return; const pl = turn(t.data, p.closest('button')); if (pl == null) return; if (p.tagName === 'OPTION' && !p.hasAttribute('value')) p.setAttribute('value', p.value); t.data = pl; };
  const signs = e => { if (e.closest('[translate=no]')) return; for (const a of SAID) if (e.hasAttribute(a)) { const pl = turn(e.getAttribute(a)); if (pl != null) e.setAttribute(a, pl); } };
  const all = n => {
    if (n.nodeType === 3) return text(n);
    if (n.nodeType !== 1) return;
    signs(n);
    const w = document.createTreeWalker(n, 5); while (w.nextNode()) w.currentNode.nodeType === 3 ? text(w.currentNode) : signs(w.currentNode);
  };
  new MutationObserver(l => { for (const m of l) m.type === 'childList' ? m.addedNodes.forEach(all) : m.type === 'attributes' ? signs(m.target) : text(m.target); }).observe(document, {subtree: true, childList: true, characterData: true, attributes: true, attributeFilter: SAID});
})(this);
