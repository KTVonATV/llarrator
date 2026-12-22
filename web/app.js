const $ = id => document.getElementById(id);
const audio = new Audio(), sample = new Audio();
const AHEAD = 6;
let home = { books: [], voices: [], settings: { favorites: [] }, stats: null, export: {} };
let book = null, id = null, ch = 0, s = 0, voice = 'ryan', expression = 'lively';
let playing = false, turn = 0, view = 'library', filter = 'All', sleepAt = 0, scrolled = 0;
let ready = new Map(), pump = null;   // sentences already turned into speech

/* Helpers */
async function api(path, opts = {}) {
  if (opts.json) opts = { method: 'POST', body: JSON.stringify(opts.json), ...opts };
  let r;
  try { r = await fetch(path, { ...opts, headers: { 'X-Reader': '1', ...opts.headers } }); }
  catch (e) { if (e.name === 'AbortError') throw e; throw new Error("Can't reach Llarrator. Is it still running?"); }
  if (r.status === 401) { signIn(); throw new Error('Please sign in.'); }
  if (!r.ok) throw new Error((await r.json().catch(() => ({}))).error || 'Something went wrong.');
  return r;
}
const post = (path, json) => api(path, { json });
function el(tag, props = {}, ...kids) {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(props)) {
    if (k === 'class') e.className = v; else if (k.startsWith('aria-') || k === 'list') e.setAttribute(k, v); else e[k] = v;
  }
  e.append(...kids.filter(k => k !== null && k !== undefined)); return e;
}
function icon(name) {
  const NS = 'http://www.w3.org/2000/svg', v = document.createElementNS(NS, 'svg'), u = document.createElementNS(NS, 'use');
  v.setAttribute('class', 'i'); u.setAttribute('href', '#i-' + name); v.append(u); return v;
}
let toastTimer;
function toast(text, bad) {
  $('toast').textContent = text; $('toast').className = bad ? 'bad' : ''; $('toast').hidden = false;
  clearTimeout(toastTimer); toastTimer = setTimeout(() => { $('toast').hidden = true; }, bad ? 7000 : 3500);
}
const fail = e => toast(e.message, true);
const guard = f => (...a) => Promise.resolve(f(...a)).catch(fail);
function time(sec) {
  const m = Math.round(sec / 60); return m < 1 ? (sec > 0 ? '<1m' : '0m') : m < 60 ? m + 'm' : `${Math.floor(m / 60)}h ${m % 60}m`;
}
function coverOf(b) {
  const c = el('div', { class: 'cover' });
  if (b.cover) c.append(el('img', { src: `/api/books/${b.id}/cover?v=${b.cover}`, alt: '', loading: 'lazy' }));
  else { const v = icon('llama'); v.setAttribute('class', ''); c.append(el('div', { class: 'none' }, v, el('span', { textContent: b.title }))); }
  return c;
}
const bar = f => { const i = el('i'); i.style.width = Math.max(0, Math.min(100, f * 100)) + '%'; return el('div', { class: 'bar' }, i); };
const press = (box, value) => { for (const b of box.children) b.setAttribute('aria-pressed', b.dataset.v === value); };

/* Signing in */
let gate = 0;
async function signIn() {
  if (!$('login').hidden) return;
  if (book) unload(); sample.pause();
  for (const d of document.querySelectorAll('dialog[open]')) d.close();
  $('side').hidden = $('main').hidden = true; $('login').hidden = false; offer();
}
async function offer() {
  const me = ++gate; $('again').hidden = true; $('qr').hidden = true; $('plexLink').removeAttribute('href'); $('loginMsg').textContent = 'Getting a code from Plex...';
  const stop = text => { if (me === gate) { $('loginMsg').textContent = text; $('again').hidden = false; $('qr').hidden = true; $('plexLink').removeAttribute('href'); } };
  try {
    const x = await (await post('/api/auth/start', {})).json(); if (me !== gate) return;
    $('plexLink').href = x.url; $('qr').src = '/api/auth/qr?' + Date.now(); $('qr').hidden = false;
    $('loginMsg').textContent = 'Waiting for you to approve it in Plex. This screen signs in by itself.';
    const until = Date.now() + x.expires * 1000;
    while (me === gate) {
      await new Promise(r => setTimeout(r, 2000));
      if (Date.now() > until - 5000) return stop('That code expired.');
      if ((await (await post('/api/auth/check', {})).json()).done) { gate++; $('login').hidden = true; $('side').hidden = $('main').hidden = false; return begin(); }
    }
  } catch (e) { stop(e.message); }
}
$('again').onclick = offer;
$('out').onclick = $('out2').onclick = () => guard(async () => { await post('/api/auth/out', {}); location.reload(); })();

/* Views */
function show(v) {
  view = v;
  for (const x of ['library', 'read', 'voices']) $(x).hidden = x !== v;
  for (const n of document.querySelectorAll('.nav[data-view]')) n.dataset.view === v ? n.setAttribute('aria-current', 'page') : n.removeAttribute('aria-current');
  for (const d of document.querySelectorAll('dialog[open]')) d.close();
  if (v === 'library') { scrollTo(0, 0); refresh().catch(fail); }
  if (v === 'voices') { scrollTo(0, 0); drawVoices(); }
  if (v === 'read' && book) { scrolled = 0; mark('auto'); }
}
for (const b of document.querySelectorAll('[data-view]')) b.onclick = () => show(b.dataset.view);
for (const b of document.querySelectorAll('[data-close]')) b.onclick = () => b.closest('dialog').close();
for (const d of document.querySelectorAll('dialog')) d.addEventListener('click', e => { if (e.target === d) { const r = d.getBoundingClientRect(); if (e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom) d.close(); } });

/* Library */
async function refresh() { home = await (await api('/api/home')).json(); $('myName').textContent = home.me.name; $('face').textContent = home.me.name[0].toUpperCase(); drawLibrary(); }
const kind = b => b.finished ? 'Finished' : b.played ? 'In Progress' : 'New';
function drawLibrary() {
  const all = home.books, st = home.stats;
  $('empty').hidden = all.length > 0; $('full').hidden = !all.length;
  const top = Math.max(60, ...st.week.map(d => d.seconds));
  $('stats').replaceChildren(
    el('div', { class: 'stat week' }, el('div', {}, el('span', { class: 'dim small', textContent: 'This Week' }), el('b', { textContent: time(st.week.reduce((a, d) => a + d.seconds, 0)) })),
      el('div', { class: 'days', 'aria-hidden': 'true' }, ...st.week.map(d => { const i = el('i', { class: d.seconds ? 'on' : '' }); i.style.height = Math.round(d.seconds / top * 40) + 'px'; return el('div', { title: `${d.day}: ${time(d.seconds)}` }, i, d.day[0]); }))),
    el('div', { class: 'stat' }, el('span', { class: 'dim small', textContent: 'Streak' }), el('b', { textContent: st.streak + (st.streak === 1 ? ' Day' : ' Days') })),
    el('div', { class: 'stat' }, el('span', { class: 'dim small', textContent: 'Finished' }), el('b', { textContent: st.finished })));
  const going = all.filter(b => kind(b) === 'In Progress').sort((a, b) => b.played - a.played).slice(0, 4);
  $('contWrap').hidden = !going.length;
  $('cont').replaceChildren(...going.map(b => el('div', { class: 'go' }, coverOf(b), el('div', { class: 'info' },
    el('div', { class: 'title', textContent: b.title }), el('div', { class: 'by', textContent: b.author }), bar(b.done),
    el('div', { class: 'foot' }, el('span', { class: 'mono dim', textContent: time(b.left) + ' left' }),
      el('button', { class: 'round', 'aria-label': 'Play ' + b.title, onclick: guard(() => start(b.id)) }, icon('play')))))));
  const count = k => k === 'All' ? all.length : all.filter(b => kind(b) === k).length;
  $('filter').replaceChildren(...['All', 'New', 'In Progress', 'Finished'].map(k => { const b = el('button', { textContent: `${k} ${count(k)}`, onclick: () => { filter = k; drawLibrary(); } }); b.dataset.v = k; return b; }));
  press($('filter'), filter);
  const q = $('search').value.trim().toLowerCase(), by = $('sort').value;
  const name = x => x.toLowerCase().replace(/^(the|an?) /, '');
  const list = all.filter(b => (filter === 'All' || kind(b) === filter) && (b.title + ' ' + b.author).toLowerCase().includes(q))
    .sort((a, b) => by === 'title' || by === 'author' ? name(a[by]).localeCompare(name(b[by])) : b[by] - a[by] || b.added - a.added);
  $('none').hidden = list.length > 0;
  $('grid').replaceChildren(...list.map(b => {
    const c = coverOf(b); if (kind(b) === 'In Progress') c.append(bar(b.done));
    return el('div', { class: 'card' }, el('button', { class: 'open', 'aria-label': 'Open ' + b.title, onclick: guard(async () => { await load(b.id); show('read'); }) }, c),
      kind(b) === 'In Progress' ? null : el('span', { class: 'pill' + (b.finished ? ' ok' : ''), textContent: kind(b) }),
      el('div', { class: 'meta' }, el('div', {}, el('div', { class: 'title', textContent: b.title }), el('div', { class: 'by', textContent: b.author }), el('div', { class: 'mono dim', textContent: time(b.length) })),
        el('button', { class: 'icon-btn', 'aria-label': 'Details for ' + b.title, onclick: () => details(b.id) }, icon('more'))));
  }));
}
$('search').oninput = $('sort').onchange = drawLibrary;

async function addFiles(files) {
  const good = [], bad = []; let last;
  for (const f of files) {
    toast(`Adding ${f.name}...`);
    try { const r = await (await api('/api/books', { method: 'POST', body: f, headers: { 'X-Name': encodeURIComponent(f.name) } })).json(); good.push(r); last = r; }
    catch (e) { bad.push(`${f.name}: ${e.message}`); }
  }
  $('file').value = ''; await refresh();
  if (bad.length) toast(bad.join(' '), true);
  else if (good.length === 1) toast(last.new ? `Added ${last.title}.` : `${last.title} is already in your library.`);
  else if (good.length) toast(`Added ${good.filter(g => g.new).length} books.`);
}
$('add').onclick = $('add2').onclick = () => $('file').click();
$('file').onchange = e => guard(addFiles)([...e.target.files]);
let drags = 0;
document.addEventListener('dragenter', e => { if (e.dataTransfer?.types.includes('Files')) { drags++; $('dropzone').hidden = false; } });
document.addEventListener('dragleave', () => { drags = Math.max(0, drags - 1); if (!drags) $('dropzone').hidden = true; });
document.addEventListener('dragover', e => e.preventDefault());
document.addEventListener('drop', e => { e.preventDefault(); drags = 0; $('dropzone').hidden = true; if (e.dataTransfer.files.length) { show('library'); guard(addFiles)([...e.dataTransfer.files]); } });

/* Book details */
let poll;
function details(bid) {
  const b = home.books.find(x => x.id === bid), d = $('details'); if (!b) return;
  const url = `/api/books/${bid}/edit`, owner = home.me.owner;
  const title = el('input', { class: 'input', value: b.title, readOnly: !owner }), author = el('input', { class: 'input', value: b.author, readOnly: !owner });
  const rows = el('div', { class: 'stack' }), out = el('div', { class: 'row' });
  const addRow = (w = '', y = '') => { const r = el('div', { class: 'fix' }, el('input', { class: 'input', value: w, placeholder: 'Hermione', 'aria-label': 'Word in the book' }), el('input', { class: 'input', value: y, placeholder: 'Her-my-oh-nee', 'aria-label': 'Say it like' }), el('button', { class: 'icon-btn', 'aria-label': 'Remove', onclick: () => r.remove() }, icon('x'))); rows.append(r); };
  Object.entries(b.fixes).forEach(f => addRow(...f)); addRow();
  const act = (json, msg, to = url) => guard(async () => { await post(to, json); if (bid === id) await load(id, true); await refresh(); d.close(); toast(msg); });
  const voiceName = home.voices.find(v => v.id === b.voice)?.label || b.voice;
  async function exportState() {
    const x = await (await api('/api/export')).json(); clearTimeout(poll);
    if (x.state === 'working' && x.book === bid) {
      out.replaceChildren(el('span', { class: 'mono', textContent: `Exporting ${Math.floor(x.progress * 100)}%` }), el('button', { class: 'btn btn-text', textContent: 'Cancel', hidden: !owner, onclick: guard(async () => { await api('/api/export', { method: 'DELETE' }); await exportState(); }) }));
      poll = setTimeout(() => d.open && exportState().catch(fail), 2000); return;
    }
    if (x.book === bid && x.state === 'done') b.export = true;
    out.replaceChildren(...[el('button', { class: 'btn', textContent: b.export ? 'Export Again' : 'Export Audiobook', disabled: x.state === 'working', hidden: !owner, onclick: guard(async () => { await post(`/api/books/${bid}/export`, {}); await exportState(); }) }),
      !owner && !b.export ? el('span', { class: 'dim small', textContent: 'The server owner can make one.' }) : null,
      b.export ? el('a', { class: 'btn', href: `/api/books/${bid}/download`, textContent: 'Download .m4b' }) : null,
      x.state === 'working' ? el('span', { class: 'dim small', textContent: 'Another book is exporting.' }) : x.state === 'failed' && x.book === bid ? el('span', { class: 'small', textContent: 'The last export failed. Details are in the terminal.' }) : null].filter(Boolean));
  }
  const art = el('div', { class: 'art' }, coverOf(b)), found = el('div', { class: 'found', hidden: true }), note = el('span', { class: 'dim small', textContent: 'Looks in Apple Books, Open Library and other catalogs.' });
  const pick = json => guard(async () => { note.textContent = 'Getting the cover...'; try { await post(`/api/books/${bid}/cover`, json); } catch (e) { note.textContent = 'Pick another one.'; throw e; }
    if (bid === id) await load(id, true); await refresh(); d.close(); toast('Cover changed.'); });
  const look = el('button', { class: 'btn', textContent: 'Find a Cover', onclick: guard(async () => {
    look.disabled = true; note.textContent = 'Looking for covers...';
    try {
      const r = await (await api(`/api/books/${bid}/covers`)).json();
      found.replaceChildren(...r.covers.map((c, n) => { const x = el('button', { class: 'cover', title: c.source, 'aria-label': `Cover ${n + 1}, from ${c.source}`, onclick: pick({ n }) }); x.append(el('img', { src: `/api/books/${bid}/covers?n=${n}&t=${Date.now()}`, alt: '', onerror: () => x.remove() })); return x; }));
      found.hidden = !r.covers.length; note.textContent = r.covers.length ? 'Pick the one you like.' : 'Nothing found. Check the title and author, save, and try again.';
      if (r.changed) note.append(' ', el('button', { class: 'btn btn-text', textContent: 'Use the Original', onclick: pick({ original: true }) }));
    } catch (e) { note.textContent = ''; throw e; } finally { look.disabled = false; }
  }) });
  d.replaceChildren(el('div', { class: 'head' }, el('h2', { textContent: 'Book Details' }), el('button', { class: 'icon-btn', 'aria-label': 'Close', onclick: () => d.close() }, icon('x'))),
    el('div', { class: 'stack' },
      el('div', { class: 'art-row', hidden: !owner }, art, el('div', { class: 'field' }, el('span', { class: 'label', textContent: 'Cover' }), note, el('div', {}, look))), found,
      el('label', { class: 'field' }, el('span', { class: 'label', textContent: 'Title' }), title),
      el('label', { class: 'field' }, el('span', { class: 'label', textContent: 'Author' }), author),
      el('div', { class: 'field', hidden: !owner }, el('span', { class: 'label', textContent: 'Pronunciation' }), el('span', { class: 'dim small', textContent: 'Type a word from the book, then how it should sound.' }), rows, el('div', {}, el('button', { class: 'btn btn-text', textContent: 'Add Another', onclick: () => addRow() }))),
      el('div', { class: 'row', hidden: !owner }, el('button', { class: 'btn btn-primary', textContent: 'Save Changes', onclick: () => {
        const fixes = {}; for (const r of rows.children) { const [w, y] = r.querySelectorAll('input'); if (w.value.trim() && y.value.trim()) fixes[w.value.trim()] = y.value.trim(); }
        act({ title: title.value, author: author.value, fixes }, 'Saved.', `/api/books/${bid}/details`)(); } })),
      el('hr'),
      el('div', { class: 'field' }, el('span', { class: 'label', textContent: 'Audiobook File' }), el('span', { class: 'dim small', textContent: `Saves the whole book as a chaptered .m4b in the ${voiceName} voice. This can take an hour or more, and you can keep listening.` }), out),
      el('hr'),
      el('div', { class: 'row' }, el('button', { class: 'btn', textContent: b.finished ? 'Mark as Unfinished' : 'Mark as Finished', onclick: act({ finished: !b.finished }, 'Updated.') }),
        el('button', { class: 'btn', textContent: 'Start Over', onclick: act({ restart: true }, 'Back to the beginning.') }),
        el('button', { class: 'btn btn-text danger', textContent: 'Remove', hidden: !owner, onclick: guard(async () => {
          if (!confirm(`Remove "${b.title}" along with your place and bookmarks? Your original file and any exported audiobook stay.`)) return;
          await api('/api/books/' + bid, { method: 'DELETE' }); if (bid === id) unload(); await refresh(); d.close(); toast('Removed.'); }) }))));
  d.showModal(); exportState().catch(fail);
}

/* Opening a book */
function unload() { pause(); clearReady(); book = id = null; $('player').hidden = $('page').hidden = true; $('noBook').hidden = false; document.title = 'Llarrator'; }
async function load(bid, again) {
  if (bid === id && !again) return;
  const b = await (await api('/api/books/' + bid)).json();
  if (book) { pause(); clearReady(); }
  audio.removeAttribute('src');
  book = b; id = bid; ch = b.place.ch; s = b.place.s; voice = b.place.voice; expression = b.place.expression;
  $('speed').value = b.place.speed;
  $('rTitle').textContent = $('pTitle').textContent = b.title; document.title = b.title + ' · Llarrator';
  $('pCover').replaceChildren(...coverOf({ ...b, id: bid }).childNodes);
  $('player').hidden = $('page').hidden = false; $('noBook').hidden = true;
  showVoice(); draw(); prefetch();
  if (navigator.mediaSession) navigator.mediaSession.metadata = new MediaMetadata({ title: b.title, artist: b.author, album: 'Llarrator', artwork: [{ src: b.cover ? `/api/books/${bid}/cover?v=${b.cover}` : '/icon-512.png' }] });
}
async function start(bid) { await load(bid); play(); }
function draw() {
  const frag = document.createDocumentFragment(); let p;
  const marks = new Set(book.place.bookmarks.filter(m => m[0] === ch).map(m => m[1]));
  book.chapters[ch].sents.forEach((x, i) => {
    if (x.p || !p) frag.append(p = el('p'));
    const span = el('span', { textContent: x.t, class: marks.has(i) ? 'marked' : '' }); span.dataset.i = i; p.append(span, ' ');
  });
  $('text').replaceChildren(frag); $('rChap').textContent = book.chapters[ch].title; mark('auto');
}
const at = i => $('text').querySelector(`[data-i="${i}"]`);
function mark(behavior = 'smooth') {
  $('text').querySelector('.now')?.classList.remove('now');
  const n = at(s); n.classList.add('now');
  if (view === 'read' && Date.now() - scrolled > 6000) n.scrollIntoView({ block: 'center', behavior });
  $('mark').setAttribute('aria-pressed', book.place.bookmarks.some(m => m[0] === ch && m[1] === s)); status();
}
// Don't fight someone who is scrolling around the page
for (const t of ['wheel', 'touchmove']) addEventListener(t, () => { scrolled = Date.now(); }, { passive: true });
function status(t) {
  const size = c => c.sents.reduce((a, x) => a + x.t.length, 0);
  book.sizes ??= book.chapters.map(size); book.total ??= book.sizes.reduce((a, b) => a + b, 0);
  let rest = book.chapters[ch].sents.slice(s).reduce((a, x) => a + x.t.length, 0); for (let i = ch + 1; i < book.sizes.length; i++) rest += book.sizes[i];
  $('pBar').style.width = (1 - rest / book.total) * 100 + '%';
  $('pSub').textContent = t || book.chapters[ch].title;
  const nap = sleepAt === 'chapter' ? 'Sleeping at chapter end' : sleepAt ? `Sleeping in ${Math.max(1, Math.ceil((sleepAt - Date.now()) / 60000))}m` : '';
  $('left').textContent = nap || time(rest / book.pace / $('speed').value) + ' left';
}
$('text').onclick = e => { const i = e.target.dataset?.i; if (i !== undefined && !String(getSelection())) go(ch, +i); };

/* Playback */
function after([c, i]) { return i + 1 < book.chapters[c].sents.length ? [c, i + 1] : c + 1 < book.chapters.length ? [c + 1, 0] : null; }
function before([c, i]) { return i ? [c, i - 1] : c ? [c - 1, book.chapters[c - 1].sents.length - 1] : null; }
const how = (v = voice) => new URLSearchParams({ voice: v, expression });
function clearReady() { pump?.abort(); pump = null; for (const u of ready.values()) URL.revokeObjectURL(u); ready.clear(); }
// Fetch the current sentence and the next few, one at a time and in order
async function prefetch() {
  pump?.abort(); const me = pump = new AbortController(), bid = id;
  const want = []; for (let p = [ch, s]; p && want.length < AHEAD; p = after(p)) want.push(p.join('/'));
  for (const [k, u] of ready) if (!want.includes(k)) { URL.revokeObjectURL(u); ready.delete(k); }
  try {
    for (const k of want) {
      if (ready.has(k)) continue;
      const blob = await (await api(`/api/audio/${bid}/${k}?${how()}`, { signal: me.signal })).blob();
      if (me.signal.aborted) return;
      ready.set(k, URL.createObjectURL(blob)); dispatchEvent(new Event('ready'));
    }
  } catch (e) { if (!me.signal.aborted) { if (playing) pause(); fail(e); } }
}
async function speak() {
  const me = ++turn, k = ch + '/' + s;
  prefetch();
  while (!ready.has(k)) {
    status('Clearing its throat...');
    await new Promise(r => addEventListener('ready', r, { once: true }));
    if (me !== turn) return;
  }
  status(); audio.src = ready.get(k);
  audio.defaultPlaybackRate = audio.playbackRate = +$('speed').value;
  try { await audio.play(); } catch (e) { if (me === turn) { pause(); toast('Press Play to start.'); } }
}
function save(extra = {}) {
  post(`/api/books/${id}/progress`, { ch, s, voice, expression, speed: +$('speed').value, ...extra }).catch(() => toast("Couldn't save your place. Is Llarrator still running?", true));
}
function go(c, i, extra) {
  const moved = c !== ch; audio.pause(); turn++; ch = c; s = i;
  moved ? draw() : mark(); save(extra);
  if (playing) speak(); else { audio.removeAttribute('src'); prefetch(); }
}
function playButton() {
  $('play').replaceChildren(icon(playing ? 'pause' : 'play')); $('play').setAttribute('aria-label', playing ? 'Pause' : 'Play');
}
function play() {
  if (!book) return;
  sample.pause(); playing = true; playButton();
  if (!after([ch, s]) && book.place.finished) { book.place.finished = false; return go(0, 0); }
  save();
  if (audio.getAttribute('src') && !audio.ended) audio.play().catch(() => speak()); else speak();
}
function pause() { playing = false; turn++; audio.pause(); playButton(); if (book) status(); }
const step = f => { const p = book && f([ch, s]); if (p) go(...p); };
audio.onended = () => {
  if (!playing) return;
  const listened = audio.duration / audio.playbackRate, p = after([ch, s]);
  if (!p) { pause(); audio.removeAttribute('src'); book.place.finished = true; save({ listened, done: true }); return toast('The end. Nicely done!'); }
  if (sleepAt === 'chapter' ? p[0] !== ch : sleepAt && Date.now() >= sleepAt) { pause(); sleepAt = 0; $('sleep').value = ''; toast('Good night. Your place is saved.'); }
  go(...p, { listened });
};
$('play').onclick = () => playing ? pause() : play();
$('prev').onclick = () => step(before);
$('next').onclick = () => step(after);
for (const v of [.75, .9, 1, 1.1, 1.25, 1.5, 1.75, 2, 2.5]) $('speed').add(new Option(v + '×', v));
$('speed').onchange = e => { audio.defaultPlaybackRate = audio.playbackRate = +e.target.value; status(); save(); post('/api/settings', { speed: +e.target.value }).catch(fail); e.target.blur(); };
$('sleep').onchange = e => { const v = e.target.value; sleepAt = v === 'chapter' ? v : v ? Date.now() + v * 60000 : 0; status(); e.target.blur(); };
$('more').onclick = () => { $('phoneSlot').append($('speed'), $('sleep'), $('voiceBtn')); $('phoneOpts').showModal(); };
$('phoneOpts').addEventListener('close', () => $('opts').append($('speed'), $('sleep'), $('voiceBtn')));

/* Chapters and bookmarks */
let tab = 'chapters';
function drawer() {
  for (const b of $('tabs').children) b.setAttribute('aria-pressed', b.dataset.tab === tab);
  const jump = (c, i) => () => { $('drawer').close(); scrolled = 0; go(c, i); };
  const item = (text, side, on, f, x) => el('div', { class: 'item' }, el('button', { 'aria-current': on, onclick: f }, el('span', { class: 'title', textContent: text }), el('span', { class: 'mono dim', textContent: side })), x);
  $('list').replaceChildren(...(tab === 'chapters'
    ? book.chapters.map((c, i) => item(c.title, time(book.sizes[i] / book.pace / $('speed').value), i === ch, jump(i, 0)))
    : book.place.bookmarks.map(m => item(book.chapters[m[0]].sents[m[1]].t, 'Ch ' + (m[0] + 1), false, jump(...m), el('button', { class: 'icon-btn', 'aria-label': 'Remove Bookmark', onclick: guard(async () => { await toggleMark(...m); drawer(); }) }, icon('x'))))));
  if (!$('list').children.length) $('list').append(el('p', { class: 'dim empty', textContent: 'No bookmarks yet. Press B while listening to add one.' }));
}
$('contents').onclick = () => { drawer(); $('drawer').showModal(); $('list').querySelector('[aria-current="true"]')?.scrollIntoView({ block: 'center' }); };
for (const b of $('tabs').children) b.onclick = () => { tab = b.dataset.tab; drawer(); };
async function toggleMark(c = ch, i = s) {
  const had = book.place.bookmarks.some(m => m[0] === c && m[1] === i);
  const next = had ? book.place.bookmarks.filter(m => m[0] !== c || m[1] !== i) : [...book.place.bookmarks, [c, i]].sort((a, b) => a[0] - b[0] || a[1] - b[1]);
  await post(`/api/books/${id}/edit`, { bookmarks: next }); book.place.bookmarks = next;
  if (c === ch) { at(i)?.classList.toggle('marked', !had); mark(); } toast(had ? 'Bookmark removed.' : 'Bookmarked.');
}
$('mark').onclick = () => guard(toggleMark)();

/* Text size */
let size = +localStorage.getItem('llarrator-size') || 20;
function resize(d) { size = Math.max(14, Math.min(34, size + d)); document.documentElement.style.setProperty('--read-size', size + 'px'); localStorage.setItem('llarrator-size', size); }
$('smaller').onclick = () => resize(-2); $('bigger').onclick = () => resize(2); resize(0);

/* Voices */
function showVoice() { $('voiceBtn').textContent = home.voices.find(v => v.id === voice)?.label || 'Voice'; }
function changed() { showVoice(); drawVoices(); if (book) { clearReady(); go(ch, s); } }
function drawVoices() {
  $('expr').replaceChildren(...['natural', 'lively', 'dramatic'].map(k => { const b = el('button', { textContent: k[0].toUpperCase() + k.slice(1), onclick: guard(async () => { expression = k; await post('/api/settings', { expression }); changed(); }) }); b.dataset.v = k; return b; }));
  press($('expr'), expression);
  const fav = home.settings.favorites;
  const card = v => el('div', { class: 'voice' + (v.id === voice ? ' on' : '') },
    el('button', { class: 'icon-btn', 'aria-label': 'Preview ' + v.label, title: 'Preview', onclick: () => { pause(); toast(`${v.label} is warming up...`); sample.src = '/api/preview?' + how(v.id); sample.play().then(() => { $('toast').hidden = true; }).catch(e => { if (e.name !== 'AbortError') toast("Couldn't play that preview.", true); }); } }, icon('play')),
    el('button', { class: 'pick', 'aria-pressed': v.id === voice, onclick: guard(async () => { voice = v.id; await post('/api/settings', { voice }); changed(); toast(`${v.label} is reading now.`); }) }, v.label),
    el('button', { class: 'icon-btn', 'aria-label': 'Favorite ' + v.label, 'aria-pressed': fav.includes(v.id), onclick: guard(async () => { home.settings.favorites = fav.includes(v.id) ? fav.filter(x => x !== v.id) : [...fav, v.id]; await post('/api/settings', { favorites: home.settings.favorites }); drawVoices(); }) }, icon('star')));
  const groups = [['Favorites', home.voices.filter(v => fav.includes(v.id))], ...[...new Set(home.voices.map(v => v.group))].map(g => [g, home.voices.filter(v => v.group === g)])];
  $('voiceList').replaceChildren(...groups.filter(g => g[1].length).map(([g, vs]) => el('section', {}, el('h2', { textContent: g }), el('div', { class: 'voices' }, ...vs.map(card)))));
}

/* Keys and media buttons */
document.addEventListener('keydown', e => {
  if (!book || e.ctrlKey || e.metaKey || e.altKey || document.querySelector('dialog[open]') || /SELECT|BUTTON|INPUT|^A$/.test(e.target.tagName)) return;
  const f = { ' ': () => $('play').click(), ArrowLeft: () => step(before), ArrowRight: () => step(after), b: () => $('mark').click() }[e.key];
  if (f) { e.preventDefault(); f(); }
});
if (navigator.mediaSession) {
  const m = navigator.mediaSession;
  m.setActionHandler('play', play); m.setActionHandler('pause', pause);
  m.setActionHandler('previoustrack', () => step(before)); m.setActionHandler('nexttrack', () => step(after));
}
setInterval(() => { if (book && sleepAt) status(playing ? undefined : $('pSub').textContent); }, 20000);

const begin = guard(async () => {
  await refresh(); voice = home.settings.voice; expression = home.settings.expression;
  show('library');
  const last = home.books.filter(b => b.played).sort((a, b) => b.played - a.played)[0];
  if (last) await load(last.id);
});
$('side').hidden = $('main').hidden = true;
api('/api/home').then(() => { $('side').hidden = $('main').hidden = false; begin(); }, e => { if ($('login').hidden) fail(e); });
