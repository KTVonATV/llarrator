const $ = id => document.getElementById(id);
const audio = new Audio(), sample = new Audio();
let home = { books: [], voices: [], settings: { favorites: [] }, stats: null, export: {} };
let book = null, id = null, ch = 0, s = 0, voice = 'pocket_michael', expression = 'lively';
let playing = false, turn = 0, view = 'library', filter = 'All', sleepAt = 0, scrolled = 0;
let tape = null;   // the speech being played
// Which page this is, the last save of this book it knows about, and a newer place from another device
const device = [...crypto.getRandomValues(new Uint8Array(8))].map(x => x.toString(16).padStart(2, '0')).join('');
let rev = 0, other = null, jumping = false, playedAt = 0, pausedAt = 0;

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
  const me = ++gate; $('again').hidden = true; $('qr').hidden = $('link').hidden = true; $('plexLink').removeAttribute('href'); $('loginMsg').textContent = 'Getting a code from Plex...';
  const stop = text => { if (me === gate) { $('loginMsg').textContent = text; $('again').hidden = false; $('qr').hidden = $('link').hidden = true; $('plexLink').removeAttribute('href'); } };
  try {
    const x = await (await post('/api/auth/start', {})).json(); if (me !== gate) return;
    $('plexLink').href = x.url; $('qr').src = '/api/auth/qr?' + Date.now(); $('qr').hidden = false;
    $('code').replaceChildren(...x.code.split('').map(c => el('span', { textContent: c }))); $('link').hidden = !x.code;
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
  for (const d of document.querySelectorAll('dialog[open]:not(#elsewhere)')) d.close();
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
      el('div', { class: 'field' }, el('span', { class: 'label', textContent: 'Audiobook File' }), el('span', { class: 'dim small', textContent: `Saves the whole book as a chaptered .m4b in the ${voiceName} voice. This can take many hours for a long book, and you can keep listening.` }), out),
      el('hr'),
      el('div', { class: 'row' }, el('button', { class: 'btn', textContent: b.finished ? 'Mark as Unfinished' : 'Mark as Finished', onclick: act({ finished: !b.finished }, 'Updated.') }),
        el('button', { class: 'btn', textContent: 'Start Over', onclick: act({ restart: true }, 'Back to the beginning.') }),
        el('button', { class: 'btn btn-text danger', textContent: 'Remove', hidden: !owner, onclick: guard(async () => {
          if (!confirm(`Remove "${b.title}" along with your place and bookmarks? Your original file and any exported audiobook stay.`)) return;
          await api('/api/books/' + bid, { method: 'DELETE' }); if (bid === id) unload(); await refresh(); d.close(); toast('Removed.'); }) }))));
  d.showModal(); exportState().catch(fail);
}

/* Opening a book */
function unload() { pause(); stopTape(); book = id = null; $('player').hidden = $('page').hidden = true; $('noBook').hidden = false; document.title = 'Llarrator'; }
async function load(bid, again) {
  if (bid === id && !again) return checkPlace().catch(() => {});
  const b = await (await api('/api/books/' + bid)).json();
  if (book) pause();
  stopTape();
  rev = b.place.rev; other = null; $('elsewhere').close(); pausedAt = b.place.ch || b.place.s ? Date.now() - b.idle * 1000 : 0;
  book = b; id = bid; ch = b.place.ch; s = b.place.s; voice = b.place.voice; expression = b.place.expression;
  $('speed').value = b.place.speed;
  $('rTitle').textContent = $('pTitle').textContent = b.title; document.title = b.title + ' · Llarrator';
  $('pCover').replaceChildren(...coverOf({ ...b, id: bid }).childNodes);
  $('player').hidden = $('page').hidden = false; $('noBook').hidden = true;
  showVoice(); draw(); newTape();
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

/* The tape: one unbroken stretch of sound, so nothing gets cut off between sentences.
   Speech arrives in pieces of a few sentences, is kept here, and is joined onto the tape shortly before it's needed. */
const MP4 = 'audio/mp4; codecs="mp4a.40.2"';
const Source = [window.ManagedMediaSource, window.MediaSource].find(S => S?.isTypeSupported(MP4));   // without it, pieces play one after another
const READ = 300, READ_PAUSED = 90, JOIN = 60, KEEP = 60;   // seconds to read ahead, to read ahead while paused, to join ahead, to keep behind
const nudge = () => dispatchEvent(new Event('nudge'));
function stopTape() {
  if (!tape) return;
  tape.stop.abort(); if (tape.url) URL.revokeObjectURL(tape.url);
  tape = null; nudge(); audio.removeAttribute('src'); audio.load();
}
function newTape(fails = 0) {
  stopTape();
  const t = tape = { bid: id, next: [ch, s], pieces: [], made: 0, stop: new AbortController(), dry: 3, dries: 0, last: 0, fails, sb: null };
  if (Source) {
    const ms = t.ms = new Source();
    ms.addEventListener('sourceopen', () => {
      if (t !== tape || t.sb) return;
      t.sb = ms.addSourceBuffer(MP4); t.sb.addEventListener('updateend', () => join(t)); join(t);
    });
    audio.disableRemotePlayback = true;   // iPhones ask for this before they allow a tape
    cue(t, ms);
  }
  read(t).catch(e => { if (t === tape) { if (playing) pause(); stopTape(); fail(e); } });
}
function cue(t, blob) {
  if (t.url) URL.revokeObjectURL(t.url);
  audio.src = t.url = URL.createObjectURL(blob); audio.defaultPlaybackRate = audio.playbackRate = +$('speed').value;
}
const ahead = t => t.made - (Source ? audio.currentTime : t.pieces.slice(0, t.at ?? 0).reduce((a, p) => a + p.seconds, 0) + audio.currentTime);
async function read(t) {
  while (t.next) {
    while (ahead(t) > (playing ? READ * $('speed').value : READ_PAUSED)) { await new Promise(r => addEventListener('nudge', r, { once: true })); if (t !== tape) return; }
    const p = { c: t.next[0], s: t.next[1], n: 1, marks: [0], sound: [], seconds: 0, done: false, start: null };
    t.pieces.push(p); if (Source && t.pieces.length > 60) t.pieces.splice(0, t.pieces.findIndex(x => x.start === null || x.start > audio.currentTime - KEEP * 2));
    try { await fetchPiece(t, p); t.fails = 0; }
    catch (e) {
      if (t !== tape) return;
      if (e.final || ++t.fails > 4) throw e;
      await new Promise(r => setTimeout(r, 1000 * 2 ** t.fails)); if (t !== tape) return;
      if (p.start !== null) { const f = t.fails; newTape(f); if (playing) roll(); return; }   // part of it already played: start again from here
      t.pieces.pop(); continue;
    }
    if (t !== tape) return;
    t.made += p.seconds; t.next = after([p.c, p.s + p.n - 1]); join(t);
  }
}
async function fetchPiece(t, p) {
  let r;
  try { r = await api(`/api/speech/${t.bid}/${p.c}/${p.s}?${how()}`, { signal: t.stop.signal }); }
  catch (e) { e.final = !/reach/.test(e.message); throw e; }
  const from = r.body.getReader(); let have = new Uint8Array(0);
  while (!p.done) {
    const { value, done } = await from.read();
    if (done) throw new Error("Can't reach Llarrator. Is it still running?");
    const all = new Uint8Array(have.length + value.length); all.set(have); all.set(value, have.length); have = all;
    // Each frame is a letter, a length and the data
    while (have.length >= 5) {
      const size = new DataView(have.buffer, have.byteOffset).getUint32(1); if (have.length < 5 + size) break;
      const data = have.slice(5, 5 + size);
      if (have[0] === 97) p.sound.push(data); else Object.assign(p, JSON.parse(new TextDecoder().decode(data)));
      have = have.subarray(5 + size);
    }
    join(t);
  }
}
const edge = () => audio.buffered.length ? audio.buffered.end(audio.buffered.length - 1) : 0;
const bytes = p => p.sound.reduce((a, x) => a + x.length, 0);
function join(t) {
  if (t !== tape) return;
  if (!Source) return t.at === undefined && t.pieces[0]?.done ? splice(t, 0) : undefined;
  const { ms, sb } = t, now = audio.currentTime;
  if (!sb || sb.updating || ms.readyState === 'closed') return;
  if (audio.buffered.length && now - audio.buffered.start(0) > KEEP * 2) return sb.remove(0, now - KEEP);
  const p = t.pieces.find(p => p.sound.length || !p.done);
  if (!p) { if (!t.next && ms.readyState === 'open') ms.endOfStream(); return; }
  if (!p.sound.length || edge() - now > JOIN * Math.max(1, $('speed').value)) return;
  // After running dry, wait for a few seconds of speech instead of stuttering along
  if (t.dry && (t.next || !p.done) && t.pieces.reduce((a, x) => a + bytes(x), 0) < t.dry * 8000) return;
  const parts = p.sound;
  try {
    if (p.start === null) { sb.timestampOffset = edge(); p.start = edge(); }
    sb.appendBuffer(glue(parts)); p.sound = []; t.dry = 0;
  } catch (e) {
    if (e.name !== 'QuotaExceededError') throw e;
    if (now > 10) sb.remove(0, now - 5);
  }
}
function glue(parts) { const out = new Uint8Array(parts.reduce((a, x) => a + x.length, 0)); let i = 0; for (const x of parts) { out.set(x, i); i += x.length; } return out; }
function splice(t, i) {
  const p = t.pieces[i]; if (!p?.done) { t.at = undefined; t.pieces.splice(0, i); t.made = t.pieces.reduce((a, x) => a + x.seconds, 0); return; }
  for (const x of t.pieces) x.start = null;
  t.at = i; p.start = 0; t.last = 0; cue(t, new Blob(p.sound, { type: 'audio/mp4' })); if (playing) roll();
}
// Which sentence is at this moment, and which moment a sentence is at
function whereIs(time) {
  const p = tape.pieces.findLast(p => p.start !== null && p.start <= time + .01); if (!p) return null;
  let i = 0; while (i + 1 < p.marks.length && p.start + p.marks[i + 1] <= time + .01) i++;
  return { at: [p.c, p.s + i], start: p.start + p.marks[i] };
}
function whenIs(c, i) {
  const p = tape?.pieces.find(p => p.start !== null && p.c === c && i >= p.s && i < p.s + p.marks.length); if (!p) return null;
  const time = p.start + p.marks[i - p.s], b = audio.buffered;
  for (let k = 0; k < b.length; k++) if (time >= b.start(k) - .05 && time < b.end(k) - .3) return Math.max(time, b.start(k));
  return null;
}
async function roll() {
  const me = ++turn;
  if (audio.readyState < 3) status('Clearing its throat...');
  try { await audio.play(); }
  catch (e) { if (me === turn && playing && e.name !== 'AbortError') { pause(); toast('Press Play to start.'); } }
}
let heard = 0;
const lap = () => { const x = heard; heard = 0; return { listened: Math.min(120, x) }; };
audio.ontimeupdate = () => {
  const t = tape; if (!t || !book) return;
  const now = audio.currentTime, d = now - t.last; t.last = now;
  if (playing && d > 0 && d < 3) heard += d / audio.playbackRate;
  join(t); nudge();
  const x = playing && whereIs(now); if (!x || (x.at[0] === ch && x.at[1] === s)) return;
  const moved = x.at[0] !== ch; [ch, s] = x.at;
  if (sleepAt === 'chapter' ? moved : sleepAt && Date.now() >= sleepAt) { pause(); audio.currentTime = t.last = x.start; sleepAt = 0; $('sleep').value = ''; toast('Good night. Your place is saved.'); }
  moved ? draw() : mark(); save(lap());
};
audio.onwaiting = () => { if (tape && playing) { if (!tape.dry && tape.last) tape.dry = Math.min(30, 6 * 2 ** tape.dries++); status('Clearing its throat...'); join(tape); } };
audio.onplaying = () => { if (book) status(); };
// Phones may throw away sound they were given, or stop just short of the next stretch
setInterval(() => {
  const t = tape; if (!t?.sb || !playing || audio.paused || audio.readyState > 2) return;
  const b = audio.buffered, now = audio.currentTime; join(t);
  for (let k = 0; k < b.length; k++) {
    if (now >= b.start(k) && now < b.end(k) - .3) return;
    if (b.start(k) > now && b.start(k) - now < 1) { audio.currentTime = b.start(k) + .01; return; }
  }
  const p = t.pieces.findLast(p => p.start !== null);
  if (p && now < p.start - 1) { newTape(); roll(); }
}, 1000);
function save(extra = {}) {
  const bid = id;
  post(`/api/books/${bid}/progress`, { ch, s, voice, expression, speed: +$('speed').value, device, rev, ...extra }).then(r => r.json())
    .then(r => { if (bid !== id) return; if (r.other) moved(r.other); else rev = Math.max(rev, r.rev); }).catch(() => toast("Couldn't save your place. Is Llarrator still running?", true));
}

/* Another device: the server won't overwrite a newer place, so ask which one to keep */
function moved(o) {
  if (jumping || o.rev <= rev) return;
  if (o.ch === ch && o.s === s) { rev = o.rev; return; }
  const resume = playing || other?.resume; other = { ...o, resume };
  // With the screen off nobody can answer: pressing Play means carry on from the newest place
  if (document.hidden && playing && Date.now() - playedAt < 10000) return guard(jump)();
  if (playing) pause();
  offerPlace();
}
function offerPlace() {
  const c = book.chapters[other.ch], ago = other.idle < 90 ? 'just now' : other.idle < 86400 ? time(other.idle) + ' ago' : other.idle < 172800 ? 'yesterday' : Math.floor(other.idle / 86400) + ' days ago';
  $('elsewhereAt').textContent = `${other.finished ? 'It finished the book' : 'It was at ' + c.title}, ${ago}.`;
  $('elsewhereText').textContent = c.sents[other.s].t;
  if (!$('elsewhere').open) $('elsewhere').showModal();
}
async function jump() {
  const { resume } = other; jumping = true;
  try { await load(id, true); } finally { jumping = false; }
  if (resume) play();
}
function stay() {
  const { resume } = other; rev = other.rev; other = null; $('elsewhere').close();
  resume ? play() : save();
}
$('jump').onclick = () => guard(jump)(); $('stay').onclick = stay;
async function checkPlace() {
  if (!book || playing || jumping) return;   // while playing, every save checks
  const bid = id, r = await (await api(`/api/books/${bid}/place?` + new URLSearchParams({ device, rev }))).json();
  if (bid === id && r.other) moved(r.other);
}
document.addEventListener('visibilitychange', () => { if (!document.hidden) checkPlace().catch(() => {}); });
addEventListener('focus', () => { checkPlace().catch(() => {}); });

function go(c, i, time = whenIs(c, i)) {
  const moved = c !== ch; ch = c; s = i; if (!playing) pausedAt = 0;   // a place picked by hand is where to start
  moved ? draw() : mark(); save(lap());
  if (time !== null) { audio.currentTime = tape.last = time; if (playing) roll(); return; }
  newTape(); if (playing) roll();
}
function playButton() {
  $('play').replaceChildren(icon(playing ? 'pause' : 'play')); $('play').setAttribute('aria-label', playing ? 'Pause' : 'Play');
}
function play() {
  if (!book || jumping) return;
  if (other) { other.resume = true; return document.hidden ? guard(jump)() : offerPlace(); }
  sample.pause(); playing = true; playedAt = Date.now(); playButton();
  if (!after([ch, s]) && book.place.finished) { book.place.finished = false; return go(0, 0); }
  if (rewind()) return;
  save();
  if (!tape) newTape();
  nudge(); roll();
}
function pause() { if (playing) pausedAt = Date.now(); playing = false; turn++; audio.pause(); playButton(); if (book) status(); }
const step = f => { const p = book && f([ch, s]); if (p) go(...p); };
// Where some seconds from now is: exact when that sound is at hand, otherwise judged by the length of the sentences
function spot(sec) {
  const now = audio.currentTime, to = now + sec, b = audio.buffered, here = tape && whereIs(now);
  for (let k = 0; here && k < b.length; k++) if (to >= b.start(k) && to < b.end(k) - .3) { const x = whereIs(to); if (x) return [...x.at, to]; }
  const long = ([c, i]) => book.chapters[c].sents[i].t.length / book.pace;
  let p = [ch, s], left = sec + (here ? now - here.start : 0), q;
  if (sec > 0) while (left > 0 && (q = after(p))) { left -= long(p); p = q; }
  else while (left < 0 && (q = before(p))) { p = q; left += long(p); }
  return p;
}
function skip(sec) {
  if (!book) return;
  const p = spot(sec); if (sec < 0 || p.length > 2 || p[0] !== ch || p[1] !== s) go(...p);
}
// After a break, go back a little to pick up the thread, but never into the chapter before
function rewind() {
  const away = pausedAt ? (Date.now() - pausedAt) / 1000 : 0, sec = away > 1800 ? 30 : away > 300 ? 15 : away > 30 ? 5 : 0; pausedAt = 0;
  if (!sec || !(ch || s)) return false;
  let p = spot(-sec); if (p[0] !== ch) p = [ch, 0];
  if (p.length < 3 && p[1] === s) return false;
  go(...p); return true;
}
const moves = {
  back: () => step(before), ahead: () => step(after), skipBack: () => skip(-15), skipAhead: () => skip(30),
  chapterBack: () => { if (book) go(s > 2 || !ch ? ch : ch - 1, 0); },
  chapterAhead: () => { if (book && ch + 1 < book.chapters.length) go(ch + 1, 0); },
};
for (const b of document.querySelectorAll('[data-move]')) b.onclick = moves[b.dataset.move];
audio.onended = () => {
  const t = tape; if (!playing || !t) return;
  if (!Source && (t.next || t.at + 1 < t.pieces.length)) { splice(t, t.at + 1); if (t.at === undefined) status('Clearing its throat...'); return; }
  pause(); stopTape(); book.place.finished = true; save({ ...lap(), done: true }); toast('The end. Nicely done!');
};
$('play').onclick = () => playing ? pause() : play();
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
function changed() { showVoice(); drawVoices(); if (book) { stopTape(); go(ch, s); } }
function drawVoices() {
  const expr = el('div', { class: 'seg', role: 'group', 'aria-label': 'Expression' }, ...['natural', 'lively', 'dramatic'].map(k => { const b = el('button', { textContent: k[0].toUpperCase() + k.slice(1), onclick: guard(async () => { expression = k; await post('/api/settings', { expression }); changed(); }) }); b.dataset.v = k; return b; }));
  press(expr, expression);
  const fav = home.settings.favorites;
  const card = v => el('div', { class: 'voice' + (v.id === voice ? ' on' : '') },
    el('button', { class: 'icon-btn', 'aria-label': 'Preview ' + v.label, title: 'Preview', onclick: () => { pause(); toast(`${v.label} is warming up...`); sample.src = '/api/preview?' + how(v.id); sample.play().then(() => { $('toast').hidden = true; }).catch(e => { if (e.name !== 'AbortError') toast("Couldn't play that preview.", true); }); } }, icon('play')),
    el('button', { class: 'pick', 'aria-pressed': v.id === voice, onclick: guard(async () => { voice = v.id; await post('/api/settings', { voice }); changed(); toast(`${v.label} is reading now.`); }) }, v.label, el('span', { class: 'dim small', textContent: v.source })),
    el('button', { class: 'icon-btn', 'aria-label': 'Favorite ' + v.label, 'aria-pressed': fav.includes(v.id), onclick: guard(async () => { home.settings.favorites = fav.includes(v.id) ? fav.filter(x => x !== v.id) : [...fav, v.id]; await post('/api/settings', { favorites: home.settings.favorites }); drawVoices(); }) }, icon('star')));
  const about = { 'Pocket TTS': 'The most natural voices, made by Kyutai.', Piper: 'Lighter voices from the Open Home Foundation. Quicker to start when the server is busy.' };
  const groups = [['Favorites', home.voices.filter(v => fav.includes(v.id))], ...[...new Set(home.voices.map(v => v.group))].map(g => [g, home.voices.filter(v => v.group === g)])];
  // Only Piper takes direction, so the choice sits with its voices.
  const extra = { Piper: el('div', { class: 'expr' }, el('div', {}, el('b', { textContent: 'Expression' }), el('p', { class: 'dim small', textContent: 'How much these voices rise and fall.' })), expr) };
  $('voiceList').replaceChildren(...groups.filter(g => g[1].length).map(([g, vs]) => el('section', {}, el('h2', { textContent: g }), about[g] ? el('p', { class: 'dim small about', textContent: about[g] }) : '', extra[g] || '', el('div', { class: 'voices' }, ...vs.map(card)))));
}

/* Keys and media buttons */
document.addEventListener('keydown', e => {
  if (!book || e.ctrlKey || e.metaKey || e.altKey || document.querySelector('dialog[open]') || /SELECT|BUTTON|INPUT|^A$/.test(e.target.tagName)) return;
  const f = { ' ': () => $('play').click(), ArrowLeft: moves.back, ArrowRight: moves.ahead, j: moves.skipBack, l: moves.skipAhead, '[': moves.chapterBack, ']': moves.chapterAhead, b: () => $('mark').click() }[e.key];
  if (f) { e.preventDefault(); f(); }
});
if (navigator.mediaSession) {
  const m = navigator.mediaSession;
  m.setActionHandler('play', play); m.setActionHandler('pause', pause);
  // Cars and headphones often only have track buttons, so those skip too
  m.setActionHandler('previoustrack', moves.skipBack); m.setActionHandler('nexttrack', moves.skipAhead);
  try { m.setActionHandler('seekbackward', d => skip(-(d.seekOffset || 15))); m.setActionHandler('seekforward', d => skip(d.seekOffset || 30)); } catch { /* older browsers */ }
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
