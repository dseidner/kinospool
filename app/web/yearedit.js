// The full video's editor (the code still calls it the year: YR, yr…, /api/year). The months that have picks (and any long clips) joined in order, with a soundtrack.
// Loaded after app.js and clipedit.js and uses their helpers ($, h, api, toast, clampN, fmtClock, fmtDb, ...).
// Times are seconds of the finished video unless a name says otherwise (see osad/year.py).
'use strict';

const YR = {
  open: false, visit: 0, d: null, doc: null, t: 0, playing: false, muted: false, sel: null, zoom: 1, layout: null,
  undo: [], redo: [], lastTag: null, lastAt: 0, ...editorWriteState(), fileAt: null, titleTimer: null,
  syncers: [], audio: null, tracks: new Map(), blocks: new Map(), peaks: new Map(), v: null, shown: undefined,
  last: 0, raf: null, pollTimer: null, musicKey: null, adding: 0, modal: null, jobSeen: null, stalled: false, trim: null,
  seq: [], item: null, drag: null, bringing: 0, clipsKey: null,
  vblocks: new Map(), dense: new Map(), inspKey: null, edge: null, live: null, liveKey: null, liveTitle: null, liveTok: 0, liveTimer: null,
};
const yrC = $('#yrC');   // plays a clip's own preview file, framed and faded as the clip says: a clip needs no render to be seen
const yrA = $('#yrA'), yrB = $('#yrB');
const yrTotal = () => (YR.seq.length ? (YR.seq.at(-1).start + YR.seq.at(-1).frames) / FPS : 0);
const yrFileInfo = (f) => YR.d?.musicFiles.find((x) => x.file === f) || null;
const dbLin = (d) => Math.pow(10, (d || 0) / 20);
const qsin = (x) => Math.sin(clampN(x, 0, 1) * Math.PI / 2);   // equal-power fade, as ffmpeg's afade curve=qsin
const yrBusy = () => ['queued', 'rendering'].includes(YR.d?.job?.state);
const yrTrackName = (t) => t.file.replace(/\.[^.]+$/, '');
const yrSecs = (s) => (s >= 60 ? fmtClock(s) : `${s.toFixed(1)} s`);

// Where each music track sits in the video. The same sums as music_layout() in osad/year.py: keep the two alike.
function yrMusicLayout() {
  const doc = YR.doc, T = yrTotal(), out = [];
  if (!doc) return out;
  const tr = doc.music.filter((t) => yrFileInfo(t.file));
  let at = doc.musicStart, prevX = 0;
  tr.forEach((t, i) => {
    const len = t.out - t.in, nx = tr[i + 1];
    const x = nx ? Math.min(t.xfade, len / 2, (nx.out - nx.in) / 2) : 0;
    out.push({ t, id: t.id, start: at, full: len, len: Math.max(0, Math.min(len, T - at)), src: t.in, gain: t.gain, lane: i % 2,
      fin: i ? prevX : Math.min(doc.musicFadeIn, len / 2), fout: nx ? x : Math.min(doc.musicFadeOut, len / 2), last: !nx });
    at += len - x; prevX = x;
  });
  return out;
}
// how loud a track is `loc` seconds into its kept part, at video time t (0..1, before its own and the music volume)
function yrEnv(L, loc, t) {
  let g = 1;
  if (L.fin > 0) g *= qsin(loc / L.fin);
  if (L.fout > 0) g *= qsin((L.full - loc) / L.fout);
  const T = yrTotal(), fo = Math.min(YR.doc.musicFadeOut, T);
  if (fo > 0) g *= qsin((T - t) / fo);
  return g;
}
const yrViewSpan = () => Math.max(yrTotal(), ...yrMusicLayout().map((L) => L.start + L.full), 1);

// ------------------------------------------------------------------ the play order
// Every month of the project and every included clip, in play order: [[kind, id], ...]. Months without picks and
// skipped months are in it too: they have a place, they are just not played. A document without "sequence" plays in
// calendar order with each clip where its "after" says; "sequence" is written the first time something is dragged.
// The same as order() in osad/year.py: keep the two alike.
function yrOrder(months, doc) {
  const clips = doc.longClips.map((x) => x.id), after = new Map(doc.longClips.map((x) => [x.id, x.after]));
  const longs = (slot) => clips.filter((c) => after.get(c) === slot).map((c) => ['long', c]);
  if (!doc.sequence) return [...longs('start'), ...months.flatMap((m) => [['month', m], ...longs(m)]), ...longs('end')];
  const out = [], at = (k, i) => out.findIndex((x) => x[0] === k && x[1] === i);
  for (const x of doc.sequence) {
    const it = 'month' in x ? ['month', x.month] : ['long', x.clip];
    if (at(...it) < 0 && (it[0] === 'month' ? months.includes(it[1]) : after.has(it[1]))) out.push(it);
  }
  for (const m of months) {   // a month the stored order does not know: after the nearest earlier month, else before the nearest later one
    if (at('month', m) >= 0) continue;
    const there = out.filter((x) => x[0] === 'month').map((x) => x[1]).sort();
    const earlier = there.filter((x) => x < m).at(-1), later = there.find((x) => x > m);
    if (earlier) out.splice(at('month', earlier) + 1, 0, ['month', m]);
    else if (later) out.splice(at('month', later), 0, ['month', m]);
    else out.push(['month', m]);
  }
  for (const c of clips) {    // a clip that was included without being placed: where its "after" says, behind the clips already there
    if (at('long', c) >= 0) continue;
    const a = after.get(c);
    if (a === 'end' || (a !== 'start' && at('month', a) < 0)) { out.push(['long', c]); continue; }
    let i = a === 'start' ? 0 : at('month', a) + 1;
    while (i < out.length && out[i][0] === 'long') i++;
    out.splice(i, 0, ['long', c]);
  }
  return out;
}
const yrMonthIds = () => YR.d.months.map((m) => m.month);
const yrStoreOrder = (doc, order) => { doc.sequence = order.map(([k, i]) => (k === 'month' ? { month: i } : { clip: i })); };
// A long clip as the long clips editor holds it (clipedit.js: LC.doc), which is what this editor changes when a clip is
// trimmed or edited here; null until that list is loaded.
const yrLc = (id) => LC.doc?.clips.find((c) => c.id === id) || null;
const yrIsClip = (id) => !!id && !!(yrLc(id) || YR.d?.longClips.some((c) => c.id === id));
// Every long clip of the project as this editor shows it: [{id, name, frames, inFrame, source, available, aspect, render,
// url}]. The clip's own values are the ones in the page (they change as it is edited); how its render stands is the server's.
function yrClipList() {
  const d = YR.d; if (!d) return [];
  if (!LC.doc) return d.longClips;
  const sv = new Map(d.longClips.map((c) => [c.id, c]));
  return LC.doc.clips.map((c) => {
    const info = lcInfo(c), s = sv.get(c.id);
    return { id: c.id, name: c.name || 'Long clip', frames: c.frames, inFrame: c.inFrame, source: c.source, available: !!info,
      aspect: info ? +(info.upright_w / info.upright_h).toFixed(4) : 1,
      render: s?.render || { exists: false, current: false, mtime: null }, url: s?.url || pUrl(`/renders/clips/${c.id}.mp4`) };
  });
}
// What plays, in order, worked out here from the document as it is now (so a drag or a switch shows at once, not
// after the save comes back): [{kind, id, label, frames, start, render, url}], as "sequence" in the server's answer.
function yrBuildSeq() {
  const d = YR.d, doc = YR.doc, out = [];
  if (!d || !doc) { YR.seq = out; return; }
  const ms = new Map(d.months.map((m) => [m.month, m])), cs = new Map(yrClipList().map((c) => [c.id, c]));
  for (const [kind, id] of yrOrder(yrMonthIds(), doc)) {
    if (kind === 'month') {
      const m = ms.get(id);
      if (m && m.picks && !doc.skip.includes(id)) out.push({ kind, id, label: m.label, frames: m.frames, render: m.render, url: pUrl(`/renders/${id}.mp4`) });
    } else {
      const c = cs.get(id);
      if (c && c.available) out.push({ kind, id, label: c.name, frames: c.frames, inFrame: c.inFrame, render: c.render, url: c.url });
    }
  }
  let at = 0;
  for (const it of out) { it.start = at; at += it.frames; }
  YR.seq = out;
  if (YR.t > at / FPS) YR.t = at / FPS;
}
// Put a month or a clip at boundary `bi` of what plays now (0 = before the first block ... n = after the last).
// Dropped at either end it goes to the very start or end of the order; anywhere else, right after the block before it.
function yrPlace(doc, kind, id, bi) {
  const same = (x) => x[0] === kind && x[1] === id;
  const k = YR.seq.findIndex((it) => it.kind === kind && it.id === id);
  const vis = YR.seq.filter((it) => !(it.kind === kind && it.id === id)), j = k >= 0 && bi > k ? bi - 1 : bi;
  const order = yrOrder(yrMonthIds(), doc).filter((x) => !same(x));
  const pos = j <= 0 ? 0 : j >= vis.length ? order.length : order.findIndex((x) => x[0] === vis[j - 1].kind && x[1] === vis[j - 1].id) + 1;
  order.splice(pos, 0, [kind, id]);
  yrStoreOrder(doc, order);
}
// the months of the order, as they play
const yrMonthOrder = (doc = YR.doc) => yrOrder(yrMonthIds(), doc).filter((x) => x[0] === 'month').map((x) => x[1]);
const yrCustomOrder = () => !!YR.doc?.sequence && yrMonthOrder().some((m, i, a) => i && m < a[i - 1]);
// Months back in calendar order; every clip stays behind the month it follows now (those before the first month stay first)
function yrCalendarOrder() {
  yrMut(null, (doc) => {
    const lead = [], groups = [];
    for (const x of yrOrder(yrMonthIds(), doc)) { if (x[0] === 'month') groups.push([x]); else (groups.at(-1) || lead).push(x); }
    groups.sort((a, b) => (a[0][1] < b[0][1] ? -1 : 1));
    yrStoreOrder(doc, [...lead, ...groups.flat()]);
  }, true);
  toast('The months are back in calendar order', 'Undo', () => yrHistory(YR.undo, YR.redo));
}

// ------------------------------------------------------------------ load / save
function yrTake(d, keepDoc) {
  if (!keepDoc) { editorRead(YR, d); YR.doc = JSON.parse(JSON.stringify(d.doc)); }
  YR.d = d;
  if (YR.item && yrLc(YR.item) && !LC.open) LC.cur = YR.item;   // not under the close-up: there the clip on show is its own choice
  if (YR.sel && !YR.doc.music.some((t) => t.id === YR.sel)) YR.sel = null;
  yrBuildSeq();
  yrJobWatch();
  yrBuildMonths(); yrBuildMusic(); yrSync();
}
// Full edits two documents. A successful write to one cannot clear an error on the other.
function yrSyncSave() {
  const states = [YR.saveState, LC.saveState];
  const state = ['error', 'saving', 'saved'].find((s) => states.includes(s));
  if (state) showSave($('#yrSave'), state);
}
function yrSaveState(state) { YR.saveState = state; yrSyncSave(); }
function yrSchedSave() { YR.dirty = true; yrSaveState('saving'); clearTimeout(YR.saveTimer); YR.saveTimer = setTimeout(yrFlush, 400); }
const yrFlush = () => editorFlush(YR, yrTake, yrSaveState);
async function yrPoll() {
  clearTimeout(YR.pollTimer);
  if (!YR.open) return;
  try { const d = await api(pUrl('/api/year')); if (YR.open) yrTake(d, true); } catch {}
  if (YR.open && (yrBusy() || YR.d?.months.some((m) => ['queued', 'rendering'].includes(m.job?.state)))) YR.pollTimer = setTimeout(yrPoll, 800);
}
async function yrRefresh() { try { const d = await api(pUrl('/api/year')); if (YR.open) yrTake(d, true); } catch {} }   // once, now (yrPoll goes on while something renders)

// ------------------------------------------------------------------ edits, undo
function yrClamp() {
  const doc = YR.doc;
  for (const t of doc.music) {
    const dur = yrFileInfo(t.file)?.duration;
    if (dur == null) continue;
    t.in = +clampN(t.in, 0, Math.max(0, dur - 0.5)).toFixed(3);
    t.out = +clampN(t.out, Math.min(dur, t.in + 0.5), dur).toFixed(3);
    t.xfade = +clampN(t.xfade, 0, 30).toFixed(2);
    t.gain = +clampN(t.gain, -24, 12).toFixed(1);
  }
  doc.musicStart = +clampN(doc.musicStart, 0, 3600).toFixed(3);
  for (const k of ['musicFadeIn', 'musicFadeOut']) doc[k] = +clampN(doc[k], 0, 30).toFixed(2);
}
function yrSnap(tag) {
  const now = Date.now();
  // one undo step per drag (tags starting with '!'), however slowly it goes; sliders and the like merge while they keep moving
  if (!(tag && tag === YR.lastTag && (tag[0] === '!' || now - YR.lastAt < 900))) {
    YR.undo.push(JSON.stringify(YR.doc)); if (YR.undo.length > 200) YR.undo.shift();
    YR.redo = [];
  }
  YR.lastTag = tag; YR.lastAt = now;
}
function yrMut(tag, fn, rebuild = false) {
  if (!YR.doc || YR.conflict) return;
  yrSnap(tag);
  fn(YR.doc); yrClamp();
  yrBuildSeq();
  if (rebuild) { yrBuildMonths(); yrBuildMusic(); }
  yrSync(); yrSchedSave();
}
// A step is the document as it was (a string), or {lc: true, doc?}: an edit of a clip made here, which is a step of the
// long clips' own undo list (and of the document too when it has `doc`, as a split has).
function yrHistory(from, to) {
  if (YR.conflict || LC.conflict || !from.length) return;
  const e = from.pop(), undo = from === YR.undo;
  if (typeof e === 'string') { to.push(JSON.stringify(YR.doc)); YR.doc = JSON.parse(e); }
  else {
    const lf = undo ? LC.undo : LC.redo, lt = undo ? LC.redo : LC.undo;
    if (!lf.length || !LC.doc) return;
    const back = { lc: true };
    if (e.doc) { back.doc = JSON.stringify(YR.doc); YR.doc = JSON.parse(e.doc); }
    const f = yrClipFrame();
    lt.push(JSON.stringify(LC.doc.clips));
    LC.doc.clips = JSON.parse(lf.pop());
    LC.lastTag = null;
    $('#longCount').textContent = LC.doc.clips.length || ''; markLongClips();
    if (e.doc) scheduleSplit(); else lcSchedSave();
    to.push(back);
    if (YR.item && !YR.d.months.some((m) => m.month === YR.item) && !yrLc(YR.item)) YR.item = null;
    yrBuildSeq();
    if (f != null) yrSeekFrame(YR.item, f);
    YR.inspKey = null;
  }
  yrAfterHistory(typeof e === 'string');
}
function yrAfterHistory(saveDoc) {
  YR.lastTag = null;
  if (YR.sel && !YR.doc.music.some((t) => t.id === YR.sel)) YR.sel = null;
  yrBuildSeq();
  yrBuildMonths(); yrBuildMusic(); yrSync();
  if (saveDoc) yrSchedSave();
}
// ------------------------------------------------------------------ a clip edited here
// The source frame of the selected clip that the playhead is on, or null when the playhead is not on that clip
function yrClipFrame() {
  const it = YR.seq.find((x) => x.kind === 'long' && x.id === YR.item); if (!it) return null;
  const f = Math.floor(YR.t * FPS + 1e-3) - it.start;
  return f >= 0 && f < it.frames ? it.inFrame + f : null;
}
// put the playhead on source frame f of a clip (the nearest frame it still has)
function yrSeekFrame(id, f) {
  const it = YR.seq.find((x) => x.kind === 'long' && x.id === id); if (!it) return;
  YR.t = (it.start + clampN(f - it.inFrame, 0, it.frames - 1)) / FPS;
}
// lcMut (clipedit.js) changed the selected clip: show it. The playhead stays on the frame it was showing, or follows
// the edge that is being dragged. `fresh`: it was a new undo step of the long clips, so ⌘Z here has to know of it.
function yrClipEdited(fresh) {
  if (fresh) { YR.undo.push({ lc: true }); if (YR.undo.length > 200) YR.undo.shift(); YR.redo = []; }
  YR.lastTag = null;
  const c = lcCur(), f = yrClipFrame();
  yrBuildSeq();
  if (c && YR.edge) yrSeekFrame(c.id, YR.edge === 'l' ? c.inFrame : lcEnd(c) - 1);
  else if (c && f != null) yrSeekFrame(c.id, f);
  if (c) for (const fn of LC.syncers) fn(c);
  yrBuildMonths(); yrSync();
}
// The clip steps of ⌘Z are only good while the long clips' own undo list is not used from anywhere else
function yrDropClipSteps() { for (const k of ['undo', 'redo']) YR[k] = YR[k].filter((e) => typeof e === 'string'); }
// back from the long clips editor: the selected clip's controls are this editor's again
function yrClipHost() { if (YR.item && yrLc(YR.item)) LC.cur = YR.item; YR.inspKey = null; YR.clipsKey = null; yrBuildSeq(); yrBuildMonths(); yrSync(); }
function yrClipTrimHere(which) {
  const c = yrLc(YR.item);
  if (!c || !lcInfo(c)) { toast('Click a clip on the Video lane first'); return; }
  if (yrClipFrame() == null) { toast('The playhead is not on this clip'); return; }
  LC.cur = c.id;
  if (which === 'in') lcSetIn(); else lcSetOut();
}

// ------------------------------------------------------------------ open / close
async function yrOpen() {
  if (YR.open || !S.project) return;
  finishPreviewDrag?.();   // include the last movement in flushSave below
  endSkim(false); video.pause(); closePop();
  if (S.cull) closeCull();
  if (LC.open) lcClose();
  try { await flushSave(); }
  catch (e) {
    if (location.hash === '#year') history.replaceState(null, '', '#' + (S.month || ''));
    toast('Cannot open Full: ' + e.message);
    return;
  }
  if (location.hash !== '#year') return;
  const visit = ++YR.visit;
  YR.open = YR.loading = true; editorControls();
  $('#yr').hidden = false;
  yrSyncSave();
  $('#yrTitle').textContent = `${S.project.name} · full video`;
  yrAudioInit(); yrSetLayout(YR.layout);
  yrDropClipSteps();
  try {
    await lcLoad();
    if (visit !== YR.visit) return;
    const version = YR.loadVersion, pending = YR.dirty || YR.saving;
    const data = await api(pUrl('/api/year'));
    if (visit !== YR.visit) return;
    yrTake(data, pending || YR.dirty || YR.saving || version !== YR.loadVersion);
    YR.loading = false; editorControls();
  } catch (e) {
    if (visit !== YR.visit) return;
    toast('Could not load the full video: ' + e.message); location.hash = S.month || ''; return;
  }
  if (!YR.open) return;
  yrPoll();
  YR.last = performance.now();
  cancelAnimationFrame(YR.raf); YR.raf = requestAnimationFrame(yrTick);
}
function yrClose() {
  if (!YR.open) return;
  YR.dragCancel?.();   // also cancel a pointerdown that has not yet moved five pixels
  yrPlaySet(false); yrFlush(); lcFlush();
  YR.visit++; YR.open = YR.loading = false; editorControls();
  $('#yr').hidden = true;
  cancelAnimationFrame(YR.raf); clearTimeout(YR.pollTimer);
  for (const el of [yrA, yrB, yrC]) el.pause();
  for (const a of YR.tracks.values()) a.el.pause();
  loadMonths().catch(() => {});   // the dots under the months: some may have been rendered from here
  if (S.playing && target() && !S.cull) video.play().catch(() => {});
}
function yrSetLayout(l) {
  if (l !== 'vertical' && l !== 'landscape') {
    try { l = localStorage.getItem('osad.yearLayout'); } catch {}
    if (l !== 'vertical' && l !== 'landscape') l = !YR.d || YR.d.height >= YR.d.width ? 'vertical' : 'landscape';   // follows the video's shape until chosen
  }
  YR.layout = l;
  $('#yr').classList.toggle('vert', l === 'vertical'); $('#yr').classList.toggle('land', l === 'landscape');
  $$('#yrLayout button').forEach((b) => b.classList.toggle('on', b.dataset.layout === l));
  yrFitStage(); yrLayoutTl(true);
}
// the preview is as large as its box allows, in the video's own shape
function yrFitStage() {
  if (!YR.open) return;
  const box = $('#yrStageBox'), st = $('#yrStage'), body = $('#yrBody');
  const ar = YR.d ? YR.d.width / YR.d.height : outputAspect(), pad = 14;
  if (YR.layout === 'vertical') {
    const hh = body.clientHeight - 2 * pad;
    const w = Math.min(hh * ar, body.clientWidth * 0.62 - 2 * pad);
    box.style.width = `${Math.round(w + 2 * pad)}px`;
    st.style.width = `${Math.round(w)}px`; st.style.height = `${Math.round(w / ar)}px`;
  } else {
    box.style.width = '';
    const bw = box.clientWidth - 2 * pad, bh = box.clientHeight - 2 * pad;
    const hh = Math.max(60, Math.min(bh, bw / ar));
    st.style.height = `${Math.round(hh)}px`; st.style.width = `${Math.round(hh * ar)}px`;
  }
}
new ResizeObserver(() => { yrFitStage(); yrLayoutTl(true); }).observe($('#yrBody'));
new ResizeObserver(() => { if (YR.layout === 'landscape') yrFitStage(); }).observe($('#yrStageBox'));

// ------------------------------------------------------------------ months panel
const yrFill = (el, ...kids) => el.replaceChildren(...kids.flat(3).filter((k) => k != null && k !== false));
const yrPanelHead = (title, ...kids) => h('h4', {}, title, h('span', { class: 'spacer' }), ...kids.flat(3).filter(Boolean));
function yrMonthState(m, it) {
  const j = m.job;
  if (j && ['queued', 'rendering'].includes(j.state)) return ['busy', `Rendering ${Math.round(100 * (j.progress || 0))}%`];
  if (j?.state === 'error' && !m.render.current) return ['bad', 'Render failed'];
  if (!m.files) return ['none', 'no clips'];
  if (!m.picks) return ['none', 'no picks yet'];
  if (m.render.current) return ['ok', 'Rendered ✓'];
  return m.render.exists ? ['stale', 'Changed since its render'] : ['stale', 'Not rendered yet'];
}
function yrBuildMonths() {
  const d = YR.d, doc = YR.doc, box = $('#yrMonths');
  if (!d) return;
  const todo = YR.seq.filter((it) => !it.render.current), busy = yrBusy(), job = d.job;
  const inSeq = new Set(YR.seq.map((it) => it.id));
  const rows = d.months.map((m) => {
    const [cls, txt] = yrMonthState(m);
    const on = m.picks > 0 && !doc.skip.includes(m.month);
    const cb = h('input', { type: 'checkbox', checked: on, disabled: !m.picks,
      onchange: (e) => yrMut(null, (dd) => { dd.skip = dd.skip.filter((x) => x !== m.month); if (!e.target.checked) dd.skip.push(m.month); }, true) });
    const running = ['queued', 'rendering'].includes(m.job?.state);
    return h('div', { class: 'yr-mrow' + (on ? '' : ' off') + (m.picks ? '' : ' empty'), title: m.job?.state === 'error' ? m.job.message : '' },
      h('label', { class: 'toggle', title: m.picks ? 'Include this month in the full video' : 'Nothing picked in this month yet' }, cb, h('span', { class: 'sw' })),
      h('button', { class: 'yr-mname', title: 'Go to this month in the video', disabled: !inSeq.has(m.month), onclick: () => yrSeekItem(m.month) }, monthName(m.month)),
      h('span', { class: 'yr-mmeta' }, m.picks ? `${plural(m.picks, 'pick')} · ${(m.frames / FPS).toFixed(1)} s` : ''),
      h('span', { class: 'yr-chip ' + cls }, txt),
      m.picks && !m.render.current && !running ? h('button', { class: 'btn small', title: 'Render this month now', disabled: busy, onclick: () => yrRenderMonth(m.month) }, m.render.exists ? 'Re-render' : 'Render') : null,
      m.files ? h('button', { class: 'btn small ghost', title: 'Open this month to pick or change clips', onclick: () => { location.hash = m.month; } }, 'Open') : null);
  });
  const nIn = YR.seq.filter((it) => it.kind === 'month').length;
  yrFill(box,
    yrPanelHead(`Months · ${nIn} of ${d.months.length} in the video`,
      todo.length && !busy ? h('button', { class: 'btn small', title: 'Render every included month that is missing or was changed since its render', onclick: () => yrStartJob('months') }, `Render ${plural(todo.length, todo.every((x) => x.kind === 'month') ? 'month' : 'part')}`) : null),
    busy ? h('div', { class: 'yr-job' }, h('div', { class: 'rm-bar' }, h('i', { style: { width: `${Math.round(100 * job.progress)}%` } })), h('span', {}, `${job.message || 'Starting…'} · ${Math.round(100 * job.progress)}%`)) : null,
    h('div', { class: 'yr-mlist' }, rows),
    h('div', { class: 'lc-note' }, nIn ? 'Months without picks are simply left out, so the video can be exported at any point. A month only needs rendering again after its picks change. To change the order, drag a month on the Video lane.'
      : 'No month has picks yet. Pick some clips in a month, then come back here.'));
  $('#yrSum').textContent = YR.seq.length ? `${nIn} of ${d.months.length} months · ${fmtClock(yrTotal())}` : '';
  yrBuildClips();
}

// ------------------------------------------------------------------ clips panel: every long clip of the project, in the video or not
function yrBuildClips() {
  const d = YR.d, doc = YR.doc, box = $('#yrClipsList');
  if (!d || !doc) return;
  yrBuildInsp();
  const inVid = new Set(doc.longClips.map((x) => x.id)), all = yrClipList();
  const key = JSON.stringify([all.map((c) => [c.id, c.name, c.frames, c.available, c.inFrame, c.render?.current]), [...inVid], YR.item, YR.bringing]);
  if (key === YR.clipsKey) return;
  YR.clipsKey = key;
  const cards = all.map((c) => {
    const on = inVid.has(c.id);
    const card = h('div', { class: 'yr-ccard' + (on ? ' in' : '') + (YR.item === c.id ? ' on' : '') + (c.available ? '' : ' bad'), dataset: { id: c.id },
      title: !c.available ? 'Its source file is not available' : on ? 'In the video. Drag it onto the Video lane to move it · click to go to it' : 'Drag it onto the Video lane to put it in the video' },
      h('span', { class: 'th', style: c.available ? { '--source-aspect': c.aspect, backgroundImage: `url("/api/frame/${encodeURIComponent(c.source)}?f=${c.inFrame}")` } : {} }),
      h('span', { class: 'cx' }, h('span', { class: 'nm' }, c.name),
        h('span', { class: 'mt' + (c.available ? '' : ' bad') }, !c.available ? 'file missing' : `${yrSecs(c.frames / FPS)}${on ? ' · in the video' : ''}`)),
      c.available || on ? h('button', { class: 'btn small ghost', title: on ? 'Take it out of the video (it stays here)' : 'Put it at the end of the video', onclick: () => (on ? yrTakeOut(c.id) : yrPutIn(c.id)) }, on ? 'Take out' : 'Add') : null,
      h('button', { class: 'btn small ghost', title: 'Open it in the close-up editor, with a large picture to reframe it', onclick: () => yrEditClip(c.id) }, 'Close-up'));
    if (!c.available) card.addEventListener('click', (e) => { if (!e.target.closest('button')) yrSelectItem(c.id); });   // nothing to drag, but it can be looked at
    else card.addEventListener('pointerdown', (e) => {
      if (e.button || e.target.closest('button')) return;
      e.preventDefault();
      yrDragStart(e, { kind: 'long', id: c.id, label: c.name, from: 'bin', click: () => { yrSelectItem(c.id); if (YR.seq.some((it) => it.id === c.id)) yrSeekItem(c.id); } });
    });
    return card;
  });
  const btn = (text, title, fn, cls = 'btn small') => h('button', { class: cls, title, onclick: fn }, text);
  const addLib = () => btn('+ Add clip', 'Choose one of the library’s clips', yrAddFromLibrary);
  const addFile = () => S.sample ? null : btn('Add a file…', 'Choose a video anywhere on this computer. It is used where it is: nothing is copied, and the file is never changed.', () => yrChooseVideos(), 'btn small ghost');
  yrFill(box,
    yrPanelHead(all.length ? `Clips · ${all.filter((c) => inVid.has(c.id) && c.available).length} of ${all.length} in the video` : 'Clips',
      YR.bringing ? h('span', { class: 'yr-adding' }, 'Looking…') : null, cards.length ? [addFile(), addLib()] : null),
    cards.length ? [h('div', { class: 'yr-clist' }, cards),
      h('div', { class: 'lc-note' }, S.sample ? 'Drag a clip onto the Video lane.' : 'Drag a clip onto the Video lane to put it where it should play, and click it to trim it or change it here. A video file dropped on this page is used where it is, not copied.')]
      : h('div', { class: 'yr-noclips' }, h('b', {}, 'No clips yet'),
        S.sample ? 'Choose a longer moment from a sample clip.' : 'For a clip that runs longer than a second or two, like a toast or a speech. Take one from the library, choose a video file anywhere on this computer, or drop one on this page: it is used where it is, never copied or changed.',
        h('div', { class: 'yr-noclips-btns' }, addLib(), addFile())));
}
// The selected clip's controls, under the list: what the long clips editor's side panel has (it builds them), changing
// the same clip. Only built again when another clip is selected: a slider being dragged must not be replaced under the hand.
function yrBuildInsp() {
  const box = $('#yrClipInsp'), c = yrLc(YR.item), info = c && lcInfo(c);
  const key = c ? `${c.id}|${info ? 1 : 0}|${S.project.video.aspect}` : '';
  if (LC.open) return;   // while the close-up is open the controls are its own
  const inVid = !!c && YR.seq.some((it) => it.id === c.id), note = $('#yrClipOut');
  if (note) note.hidden = inVid;
  if (key === YR.inspKey) return;
  YR.inspKey = key;
  if (!c) { LC.syncers = []; box.hidden = true; box.replaceChildren(); return; }
  LC.cur = c.id;
  const insp = h('div', { class: 'lc-insp yr-cinsp' });
  if (info) lcBuildInsp(insp, true); else LC.syncers = [];
  box.hidden = false;
  yrFill(box,
    h('div', { class: 'yr-tedhead' }, h('b', {}, 'This clip'), h('span', { class: 'spacer' }),
      h('button', { class: 'btn small ghost', title: 'Open it in the close-up editor: a large picture to reframe it, and its fades and title on a timeline of its own (Enter, or double-click the clip)', onclick: () => yrEditClip(c.id) }, 'Close-up')),
    info ? insp : h('div', { class: 'lc-note' }, `Its source file (${c.source}) is not available, so it cannot be played or changed.`),
    info ? h('div', { class: 'lc-note', id: 'yrClipOut', hidden: inVid }, 'It is not in the video yet: drag it onto the Video lane, or use Add.') : null);
  for (const fn of LC.syncers) fn(c);
}
function yrPutIn(id) {
  yrMut(null, (doc) => { if (!doc.longClips.some((x) => x.id === id)) doc.longClips.push({ id, after: 'end' }); }, true);
  yrSelectItem(id); yrSeekItem(id);
}
// take a month or a clip out of the video (the month keeps its picks, the clip stays in Clips)
function yrTakeOut(id) {
  const it = YR.seq.find((x) => x.id === id), isMonth = it ? it.kind === 'month' : YR.d.months.some((m) => m.month === id);
  yrMut(null, (doc) => {
    if (isMonth) { if (!doc.skip.includes(id)) doc.skip.push(id); return; }
    doc.longClips = doc.longClips.filter((x) => x.id !== id);
    if (doc.sequence) doc.sequence = doc.sequence.filter((x) => x.clip !== id);
  }, true);
  if (isMonth && YR.item === id) yrSelectItem(null);
  toast(`Took ${isMonth ? monthName(id) : `“${it?.label || YR.d.longClips.find((c) => c.id === id)?.name || 'the clip'}”`} out of the video`, 'Undo', () => yrHistory(YR.undo, YR.redo));
}
function yrSelectItem(id) {
  if (YR.item === id && !(id && YR.sel)) return;
  const other = YR.item !== id;
  YR.item = id;
  if (id && YR.sel) { YR.sel = null; yrBuildMusic(); }
  yrBuildClips(); yrSync();
  if (other && yrLc(id)) $('#yrClipInsp').scrollIntoView({ block: 'nearest', behavior: 'smooth' });   // its controls, which may be further down the panels
}
// open what is selected for editing: a month in its month view, a clip in the long clips editor (which comes back here)
// A month opens at `pick` when one is given, else at the pick the playhead is on (when it is in that month).
function yrOpenItem(id, pick) {
  const m = YR.d.months.find((x) => x.month === id);
  if (m) { S.openPick = pick || yrPickAt(m)?.id || null; location.hash = id; return; }
  yrEditClip(id);
}
// the pick of a month that the playhead is on: {id, source, frame, frames, x, y} or null
function yrPickAt(m, t = YR.t) {
  const it = YR.seq.find((x) => x.kind === 'month' && x.id === m.month); if (!it) return null;
  let f = t * FPS - it.start;
  if (f < 0 || f >= it.frames) return null;
  for (const s of m.stills) { if (f < s.frames) return s; f -= s.frames; }
  return null;
}
async function yrEditClip(id) {
  yrPlaySet(false);
  await Promise.all([yrFlush(), lcFlush()]);
  if (YR.open && !YR.conflict && !LC.conflict) lcOpen(id);
}
function yrAddFromLibrary() { yrPlaySet(false); lcOpenAdd(); }
// long clips were just made (from the library list, the file picker or a drop): show them, and put them at boundary `at` when one was given
async function yrClipsAdded(clips, at) {
  await yrRefresh();
  const ok = clips.filter((c) => YR.d.longClips.some((x) => x.id === c.id && x.available));
  if (!ok.length) return;
  if (at != null) {
    const tag = '!add' + Date.now();
    ok.forEach((c, i) => yrMut(tag, (doc) => { if (!doc.longClips.some((x) => x.id === c.id)) doc.longClips.push({ id: c.id, after: 'end' }); yrPlace(doc, 'long', c.id, Math.min(at + i, YR.seq.length)); }, true));
    yrSelectItem(ok[0].id); yrSeekItem(ok[0].id);
    return;
  }
  yrSelectItem(ok.at(-1).id);
  $(`#yrClips .yr-ccard[data-id="${ok.at(-1).id}"]`)?.scrollIntoView({ block: 'nearest' });
  toast(ok.length === 1 ? `“${ok[0].name || 'The clip'}” is in Clips. Drag it onto the Video lane to put it in the video.` : `${ok.length} clips are in Clips. Drag them onto the Video lane to put them in the video.`,
    'Add at the end', () => ok.forEach((c) => yrPutIn(c.id)), 9000);
}

// ------------------------------------------------------------------ videos from the disk: a drop or the file picker (used where they are)
const YR_SOUND = /\.(mp3|m4a|aac|wav|aiff?|flac|ogg|opus)$/i, YR_VIDEO = /\.(mov|mp4|m4v|avi|mkv|mts|m2ts|3gp|mpg|mpeg|webm)$/i;
function yrDropFiles(files, at) {
  if (YR.conflict || LC.conflict || YR.loading) return;
  const list = [...files], snd = list.filter((f) => YR_SOUND.test(f.name)), vid = list.filter((f) => YR_VIDEO.test(f.name));
  if (!snd.length && !vid.length) { toast('Those are not sound or video files the editor knows (mp3, m4a, wav, … mov, mp4, …)'); return; }
  if (snd.length) yrUpload(snd);
  if (vid.length) yrBringVideos(vid.map((f) => ({ name: f.name, size: f.size })), at);
}
// A page is told a dropped file's name and size, not where it is: the server looks for it (the library, then Spotlight)
async function yrBringVideos(files, at) {
  YR.bringing++; yrBuildClips();
  let r = null;
  try { r = await apiJson('/api/videos/find', jsonReq('POST', { files })); } catch (e) { toast('Could not look for the video: ' + e.message); }
  YR.bringing--; yrBuildClips();
  if (!r) return;
  await yrTakeVideos(r.found, at);
  if (r.notFound.length) {
    const what = r.notFound.length === 1 ? `“${r.notFound[0]}”` : `${r.notFound.length} of the videos`;
    toast(`Could not tell where ${what} is kept (a web page is not told where a dropped file comes from). Choose it instead:`, 'Choose…', () => yrChooseVideos(at), 20000);
  }
}
async function yrChooseVideos(at) {
  yrPlaySet(false);
  const found = await lcPickVideos();
  if (found.length) await yrTakeVideos(found, at);
}
async function yrTakeVideos(found, at) {
  const made = [];
  for (const v of found) { try { made.push(await lcNewClip(v.name, v.date, v.duration, v.outside ? v.file.replace(/\.[^.]+$/, '') : null)); } catch (e) { toast('Could not make a clip: ' + e.message); } }
  if (made.length && !LC.conflict) await yrClipsAdded(made, at);
}
async function yrRenderMonth(month) {
  const visit = YR.visit;
  await Promise.all([yrFlush(), lcFlush()]);
  if (visit !== YR.visit) return;
  if (YR.dirty || YR.saving || LC.dirty || LC.saving) { toast('Cannot render: changes could not be saved. Try again.'); return; }
  try { await api(pUrl(`/api/render/${month}`), { method: 'POST' }); } catch (e) { toast('Could not start the render: ' + e.message); }
  yrPoll();
}
function yrSeekItem(id) { const it = YR.seq.find((x) => x.id === id); if (it) yrSeek(it.start / FPS); }

// ------------------------------------------------------------------ soundtrack panel
function yrRow(label, ...kids) { return h('div', { class: 'lc-row' }, h('label', {}, label), kids); }
function yrNum(label, get, set, o = {}) {
  const inp = h('input', { type: 'number', step: o.step ?? 0.1, min: o.min ?? 0 });
  inp.addEventListener('change', () => { const v = parseFloat(inp.value); if (Number.isFinite(v)) yrMut(null, (d) => set(d, v)); else yrSync(); });
  inp.addEventListener('keydown', enterBlurs);
  inp.addEventListener('blur', () => yrSync());
  YR.syncers.push((d) => { if (document.activeElement !== inp) { const v = get(d); inp.value = v == null ? '' : +v.toFixed(2); } });
  return yrRow(label, inp, h('span', { class: 'unit' }, o.unit ?? 's'), o.extra);
}
function yrSlider(label, get, set, o) {
  const inp = h('input', { type: 'range', min: o.min, max: o.max, step: o.step }), val = h('span', { class: 'val' });
  inp.addEventListener('input', () => yrMut('sl-' + label, (d) => set(d, +inp.value)));
  YR.syncers.push((d) => { const v = get(d); if (v == null) return; inp.value = v; val.textContent = o.fmt(v); });
  return yrRow(label, inp, val, o.extra);
}
const yrSel = (d = YR.doc) => d?.music.find((t) => t.id === YR.sel) || null;
function yrBuildMusic() {
  const d = YR.d, doc = YR.doc;
  if (!d) return;
  const key = JSON.stringify([doc.music.map((t) => [t.id, t.file]), YR.sel, d.musicFiles.map((f) => f.file), YR.adding]);
  if (key === YR.musicKey) return;
  YR.musicKey = key; YR.syncers = []; YR.trim = null;
  const btn = (text, title, fn, cls = 'btn small ghost') => h('button', { class: cls, title, onclick: fn }, text);
  const used = new Set(doc.music.map((t) => t.file));
  const spare = d.musicFiles.filter((f) => !used.has(f.file));
  const rows = doc.music.map((t, i) => {
    const info = yrFileInfo(t.file);
    const meta = h('span', { class: 'yr-tmeta' });
    YR.syncers.push((dd) => { const x = dd.music.find((y) => y.id === t.id); if (x) meta.textContent = info ? yrSecs(x.out - x.in) : 'file missing'; });
    return h('div', { class: 'yr-trow' + (t.id === YR.sel ? ' on' : '') + (info ? '' : ' bad'), onclick: () => yrSelect(t.id) },
      h('span', { class: 'yr-tn' }, String(i + 1)), h('span', { class: 'yr-tname', title: t.file }, yrTrackName(t)), meta,
      h('button', { class: 'btn small ghost icon', title: 'Play earlier in the soundtrack', disabled: i === 0, onclick: (e) => { e.stopPropagation(); yrMove(t.id, -1); } }, '↑'),
      h('button', { class: 'btn small ghost icon', title: 'Play later in the soundtrack', disabled: i === doc.music.length - 1, onclick: (e) => { e.stopPropagation(); yrMove(t.id, 1); } }, '↓'));
  });
  const cur = yrSel(), curInfo = cur && yrFileInfo(cur.file);
  let editor = null;
  if (cur && curInfo) {
    const T = (fn) => (dd) => { const x = yrSel(dd); return x ? fn(x) : null; };
    const M = (fn) => (dd, v) => { const x = yrSel(dd); if (x) fn(x, v); };
    const isLast = doc.music.filter((t) => yrFileInfo(t.file)).at(-1)?.id === cur.id;
    const canvas = h('canvas', { class: 'yr-wave' });
    const hl = h('div', { class: 'lc-trim l', title: 'Drag to cut off the start' }), hr = h('div', { class: 'lc-trim r', title: 'Drag to cut off the end' });
    const dl = h('div', { class: 'lc-dim l' }), dr = h('div', { class: 'lc-dim r' }), head = h('div', { class: 'lc-head-line' });
    const trim = h('div', { class: 'yr-trim', title: 'The whole file. Click to play from there · drag the orange handles to cut off the start or the end' }, canvas, dl, dr, head, hl, hr);
    YR.trim = { el: trim, canvas, hl, hr, dl, dr, head, id: cur.id, dur: curInfo.duration, drawn: null };
    yrTrimWire();
    editor = h('div', { class: 'yr-ted' },
      h('div', { class: 'yr-tedhead' }, h('b', { title: cur.file }, yrTrackName(cur)), h('span', { class: 'spacer' }),
        btn('Remove', 'Take this track out of the soundtrack (the file stays in the music folder)', () => yrRemoveTrack(cur.id), 'btn small danger')),
      trim,
      h('div', { class: 'yr-tedgrid' },
        yrNum('Starts at', T((x) => x.in), M((x, v) => { x.in = Math.min(v, x.out - 0.5); }), { extra: btn('Playhead', 'Cut off everything before the playhead (I)', () => yrTrimAtPlayhead('in')) }),
        yrNum('Ends at', T((x) => x.out), M((x, v) => { x.out = Math.max(v, x.in + 0.5); }), { extra: btn('Playhead', 'Cut off everything after the playhead (O)', () => yrTrimAtPlayhead('out')) }),
        yrSlider('Volume', T((x) => x.gain), M((x, v) => { x.gain = v; }), { min: -24, max: 12, step: 0.5, fmt: fmtDb }),
        isLast ? null : yrNum('Crossfade', T((x) => x.xfade), M((x, v) => { x.xfade = v; }), { step: 0.5, extra: h('span', { class: 'unit' }, 'into the next track') })),
      h('div', { class: 'lc-note' }, `${cur.file} · ${fmtClock(curInfo.duration)} long. The file itself is never changed.`));
  } else if (cur) editor = h('div', { class: 'lc-note' }, `${cur.file} is no longer in the music folder (${d.musicFolder}). Put it back, or remove the track.`, ' ',
    btn('Remove', '', () => yrRemoveTrack(cur.id), 'btn small danger'));
  yrFill($('#yrMusic'),
    yrPanelHead('Soundtrack', YR.adding ? h('span', { class: 'yr-adding' }, 'Adding…') : null,
      h('button', { class: 'btn small', title: 'Choose MP3s (or other sound files) from your computer. You can also drop them anywhere on this page.', onclick: () => $('#yrFile').click() }, '+ Add music')),
    rows.length ? h('div', { class: 'yr-tlist' }, rows)
      : h('div', { class: 'yr-nomusic', onclick: () => $('#yrFile').click() }, h('b', {}, 'No music yet'), 'Add MP3s, or drop them here. They play one after another under the clips’ own sound.'),
    editor || (rows.length ? h('div', { class: 'lc-note' }, 'Click a track to trim it, set its volume and its crossfade into the next one.') : null),
    spare.length ? h('div', { class: 'yr-spare' }, h('span', {}, `Also in ${d.musicFolder}:`), spare.map((f) => h('button', { class: 'btn small ghost', title: `Add ${f.file} to the soundtrack`, onclick: () => yrAddTrack(f) }, '+ ' + f.file.replace(/\.[^.]+$/, '')))) : null);
  yrFill($('#yrMix'),
    yrPanelHead('Mix'),
    yrSlider('Music', (dd) => dd.musicGain, (dd, v) => { dd.musicGain = v; }, { min: -40, max: 6, step: 0.5, fmt: fmtDb }),
    yrSlider('Clips’ sound', (dd) => dd.clipGain, (dd, v) => { dd.clipGain = v; }, { min: -40, max: 6, step: 0.5, fmt: fmtDb }),
    h('div', { class: 'lc-note' }, 'Both are always in the mix. A limiter keeps the sum from clipping.'),
    yrNum('Music starts', (dd) => dd.musicStart, (dd, v) => { dd.musicStart = v; }, { extra: h('span', { class: 'unit' }, 'into the video') }),
    yrNum('Fade in', (dd) => dd.musicFadeIn, (dd, v) => { dd.musicFadeIn = v; }, { step: 0.5, extra: h('span', { class: 'unit' }, 'at the start') }),
    yrNum('Fade out', (dd) => dd.musicFadeOut, (dd, v) => { dd.musicFadeOut = v; }, { step: 0.5, extra: h('span', { class: 'unit' }, 'at the end') }),
    h('div', { class: 'lc-note', id: 'yrMixNote' }));
}
function yrSelect(id) { YR.sel = YR.sel === id ? null : id; if (YR.sel && YR.item) { YR.item = null; yrBuildClips(); } yrBuildMusic(); yrSync(); }
function yrMove(id, dir) {
  yrMut(null, (d) => { const i = d.music.findIndex((t) => t.id === id), j = i + dir; if (i < 0 || j < 0 || j >= d.music.length) return; [d.music[i], d.music[j]] = [d.music[j], d.music[i]]; }, true);
}
function yrRemoveTrack(id) {
  const t = YR.doc.music.find((x) => x.id === id); if (!t) return;
  yrMut(null, (d) => { d.music = d.music.filter((x) => x.id !== id); }, true);
  if (YR.sel === id) { YR.sel = null; yrBuildMusic(); yrSync(); }
  toast(`Took “${yrTrackName(t)}” out of the soundtrack`, 'Undo', () => yrHistory(YR.undo, YR.redo));
}
function yrAddTrack(f) {
  const id = 'm_' + Math.random().toString(36).slice(2, 10);
  yrMut(null, (d) => { d.music.push({ id, file: f.file, in: 0, out: f.duration, gain: 0, xfade: 3 }); }, true);
  YR.sel = id; yrBuildMusic(); yrSync();
}
async function yrUpload(files) {
  const list = [...files].filter((f) => YR_SOUND.test(f.name));
  if (!list.length) { toast('Those are not sound files the editor knows (mp3, m4a, wav, …)'); return; }
  for (const f of list) {
    YR.adding++; yrBuildMusic();
    try {
      const info = await apiJson(pUrl(`/api/year/music?name=${encodeURIComponent(f.name)}`), { method: 'POST', body: f });
      if (!yrFileInfo(info.file)) YR.d.musicFiles.push(info);
      YR.adding--;
      yrAddTrack(info);
    } catch (e) { YR.adding--; yrBuildMusic(); toast(`Could not add ${f.name}: ${e.message}`); }
  }
}
function yrTrimAtPlayhead(which) {
  const t = yrSel(), L = t && yrMusicLayout().find((x) => x.id === t.id);
  if (!L) { toast('Click a music track first'); return; }
  const src = L.src + (YR.t - L.start);
  if (src <= t.in - 1e-6 && which === 'in' || src >= t.out + 1e-6 && which === 'out' || src < 0 || src > yrFileInfo(t.file).duration) { toast('The playhead is not on this track'); return; }
  if (which === 'in') { yrMut(null, (d) => { const x = yrSel(d); x.in = Math.min(src, x.out - 0.5); }); yrSeek(L.start); }
  else yrMut(null, (d) => { const x = yrSel(d); x.out = Math.max(src, x.in + 0.5); });
}

// ------------------------------------------------------------------ waveforms
function yrPeaks(file) {
  const mtime = yrFileInfo(file)?.mtime;
  const key = mtime != null ? `${file}|${mtime}` : file;
  let p = YR.peaks.get(key);
  if (!p) {
    p = { data: null };
    YR.peaks.set(key, p);
    const q = mtime != null ? `?t=${mtime}` : '';
    api(pUrl(`/api/year/peaks/${encodeURIComponent(file)}${q}`)).then((d) => { p.data = d; YR.blocks.forEach((b) => { b.drawn = null; }); if (YR.trim) YR.trim.drawn = null; yrLayoutTl(true); }).catch(() => {});
  }
  return p.data;
}
// the part [t0, t1] (seconds of the file) across the whole canvas
function yrDrawWave(canvas, file, t0, t1, color) {
  const w = Math.max(1, Math.min(4000, Math.round(canvas.clientWidth))), hh = Math.max(1, canvas.clientHeight), dpr = Math.min(2, window.devicePixelRatio || 1);
  canvas.width = w * dpr; canvas.height = hh * dpr;
  const g = canvas.getContext('2d'), pk = yrPeaks(file);
  g.clearRect(0, 0, canvas.width, canvas.height);
  if (!pk) return false;
  g.fillStyle = color;
  const n = pk.peaks.length, mid = canvas.height / 2;
  for (let x = 0; x < canvas.width; x++) {
    const a = Math.floor((t0 + (x / canvas.width) * (t1 - t0)) * pk.perSec), b = Math.max(a + 1, Math.floor((t0 + ((x + 1) / canvas.width) * (t1 - t0)) * pk.perSec));
    let m = 0;
    for (let i = Math.max(0, a); i < Math.min(n, b); i++) if (pk.peaks[i] > m) m = pk.peaks[i];
    const y = Math.max(dpr * 0.5, m * mid * 0.96);
    g.fillRect(x, mid - y, 1, 2 * y);
  }
  return true;
}
function yrLayoutTrim() {
  const tr = YR.trim, t = yrSel(); if (!tr || !t || t.id !== tr.id) return;
  const pc = (s) => `${clampN((s / tr.dur) * 100, 0, 100)}%`;
  tr.hl.style.left = pc(t.in); tr.hr.style.left = pc(t.out);
  tr.dl.style.left = '0'; tr.dl.style.width = pc(t.in);
  tr.dr.style.left = pc(t.out); tr.dr.style.width = `${clampN(100 - (t.out / tr.dur) * 100, 0, 100)}%`;
  const key = `${tr.canvas.clientWidth}|${t.file}`;
  if (tr.drawn !== key && tr.canvas.clientWidth && yrDrawWave(tr.canvas, t.file, 0, tr.dur, '#58c79b')) tr.drawn = key;
}
function yrTrimWire() {
  const tr = YR.trim;
  const drag = (el, which) => el.addEventListener('pointerdown', (e) => {
    if (e.button) return;
    e.preventDefault(); e.stopPropagation();
    el.setPointerCapture(e.pointerId);
    const t0 = yrSel(); if (!t0) return;
    const x0 = e.clientX, v0 = t0[which], spp = tr.dur / (tr.el.clientWidth || 1), tag = '!trim' + Date.now();
    const visit = YR.visit;
    const mv = (ev) => visit === YR.visit && yrSel() === t0 && yrMut(tag, (d) => { const x = yrSel(d); if (!x) return; const v = v0 + (ev.clientX - x0) * spp; if (which === 'in') x.in = clampN(v, 0, x.out - 0.5); else x.out = clampN(v, x.in + 0.5, tr.dur); });
    const up = () => { YR.dragCancel = null; el.removeEventListener('pointermove', mv); el.removeEventListener('pointerup', up); el.removeEventListener('pointercancel', up); };
    YR.dragCancel = up;
    el.addEventListener('pointermove', mv); el.addEventListener('pointerup', up); el.addEventListener('pointercancel', up);
  });
  drag(tr.hl, 'in'); drag(tr.hr, 'out');
  tr.el.addEventListener('pointerdown', (e) => {   // click the waveform: play from there, when that part is in the video
    if (e.button) return;
    const r = tr.el.getBoundingClientRect(), src = ((e.clientX - r.left) / r.width) * tr.dur;
    const L = yrMusicLayout().find((x) => x.id === tr.id); if (!L) return;
    const at = L.start + (src - L.src);
    if (src < L.src || src > L.src + L.full) { toast('That part is cut off. Drag the orange handle to bring it back.'); return; }
    if (at >= yrTotal()) { toast('That part comes after the end of the video'); return; }
    yrSeek(at);
  });
}

// ------------------------------------------------------------------ sync: everything that depends on the document
function yrSync() {
  const d = YR.d, doc = YR.doc; if (!d || !doc) return;
  for (const fn of YR.syncers) fn(doc);
  $$('#yrRes button').length || $('#yrRes').replaceChildren(...d.exports.map((x) => h('button', { dataset: { res: x.resolution }, title: `${x.width}×${x.height}` }, x.name === '4k' ? '4K' : x.name)));
  $$('#yrRes button').forEach((b) => b.classList.toggle('on', +b.dataset.res === doc.resolution));
  const ex = d.exports.find((x) => x.resolution === doc.resolution), rs = $('#yrRState'), busy = yrBusy();
  $('#yrPlayExport').hidden = !ex?.exists;
  rs.className = 'lc-rstate' + (ex?.exists ? (ex.current && !YR.dirty ? ' ok' : ' stale') : '');
  rs.textContent = !ex?.exists ? '' : ex.current && !YR.dirty ? 'Exported ✓' : 'Changed since the last export';
  rs.title = ex?.exists ? `${S.project.rendersFolder}/${ex.file}` : '';
  $('#yrExport').disabled = busy || !YR.seq.length;
  $('#yrCal').hidden = !yrCustomOrder();
  if (YR.item && !YR.seq.some((it) => it.id === YR.item) && !yrIsClip(YR.item)) { YR.item = null; yrBuildInsp(); }
  $('#yrExport').textContent = busy && d.job.what === 'export' ? 'Exporting…' : `Export ${ex ? `${ex.width}×${ex.height}` : ''}`;
  const L = yrMusicLayout(), T = yrTotal(), note = $('#yrMixNote');
  if (note) {
    const end = L.length ? L.at(-1).start + L.at(-1).full : 0;
    note.textContent = !L.length || !T ? '' : end < T - 0.5 ? `The music ends ${yrSecs(T - end)} before the video does.`
      : end > T + 0.5 ? `The music runs ${yrSecs(end - T)} past the end of the video: it fades out with the video.` : 'The music ends with the video.';
    note.classList.toggle('warn', L.length > 0 && end < T - 0.5);
  }
  yrLayoutTl(); yrLayoutTrim(); yrPaint();
}

// ------------------------------------------------------------------ timeline
function yrLayoutTl(force) {
  const d = YR.d; if (!d || !YR.open) return;
  const lanes = $('#yrLanes'), span = yrViewSpan(), T = yrTotal();
  lanes.style.width = `${YR.zoom * 100}%`;
  const W = lanes.clientWidth || 1, pc = (s) => `${(s / span) * 100}%`;
  // ruler: a tick every 1 s … 1 min, whatever leaves them at least ~64 px apart
  const step = [1, 2, 5, 10, 15, 30, 60, 120, 300].find((s) => (s / span) * W >= 64) || 600, ticks = [];
  for (let s = 0; s <= span + 1e-6; s += step) ticks.push(h('i', { style: { left: pc(s) } }, `${Math.floor(s / 60)}:${String(Math.round(s % 60)).padStart(2, '0')}`));
  $('#yrRuler').replaceChildren(...ticks);
  yrLayoutVid(span, W, force);
  yrDragLine();
  const over = $('#yrOver'); over.hidden = span <= T + 1e-6; over.style.left = pc(T); over.style.width = pc(span - T);
  const seen = new Set();
  for (const L of yrMusicLayout()) {
    seen.add(L.id);
    let b = YR.blocks.get(L.id);
    if (!b) { b = yrMakeBlock(L.id); YR.blocks.set(L.id, b); }
    const lane = $(L.lane ? '#yrLaneB' : '#yrLaneA');
    if (b.el.parentNode !== lane) lane.append(b.el);
    b.el.style.left = pc(L.start); b.el.style.width = pc(L.full);
    b.el.classList.toggle('on', L.id === YR.sel);
    b.fin.style.width = `${(L.fin / L.full) * 100}%`; b.fout.style.width = `${(L.fout / L.full) * 100}%`;
    b.name.textContent = yrTrackName(L.t);
    b.el.title = `${L.t.file} · ${yrSecs(L.full)} · drag to move it against the track before · drag an edge to trim`;
    const px = Math.round((L.full / span) * W), key = `${px}|${L.t.in}|${L.t.out}|${L.t.file}`;
    if ((force || b.drawn !== key) && px > 0) { b.canvas.style.width = `${Math.min(4000, px)}px`; if (yrDrawWave(b.canvas, L.t.file, L.t.in, L.t.out, 'rgba(142,224,185,.85)')) b.drawn = key; b.canvas.style.width = '100%'; }
  }
  for (const [id, b] of YR.blocks) if (!seen.has(id)) { b.el.remove(); YR.blocks.delete(id); }
  $('#yrTl').classList.toggle('nomusic', !seen.size);
}
// The Video lane: one block per month or clip, kept from one layout to the next (a block's pictures are only made
// again when its width or what it shows changes; a clip's edges are handles that are being dragged while it changes).
function yrLayoutVid(span, W, force) {
  const lane = $('#yrLaneVid'), H = lane.clientHeight || 44, seen = new Set(), pc = (s) => `${(s / span) * 100}%`;
  const months = new Map(YR.d.months.map((m) => [m.month, m]));
  let prev = null;
  for (const it of YR.seq) {
    seen.add(it.id);
    let b = YR.vblocks.get(it.id);
    if (!b) { b = yrMakeVid(it); YR.vblocks.set(it.id, b); }
    if (b.el.previousSibling !== prev || b.el.parentNode !== lane) lane.insertBefore(b.el, prev ? prev.nextSibling : lane.firstChild);
    prev = b.el;
    const state = it.render.current ? '' : it.render.exists ? ' stale' : ' missing';
    b.el.className = `yr-item ${it.kind}${state}` + (it.id === YR.item ? ' on' : '') + (YR.drag?.live && YR.drag.id === it.id ? ' moving' : '');
    b.el.style.left = pc(it.start / FPS); b.el.style.width = pc(it.frames / FPS);
    b.name.textContent = it.label;
    b.el.title = `${it.kind === 'month' ? monthName(it.id) : it.label} · ${(it.frames / FPS).toFixed(1)} s` + (it.render.current ? '' : it.render.exists ? ' · changed since its render' : ' · not rendered yet')
      + (it.kind === 'month' ? '\nDrag to move it · click to select (Delete takes it out of the video, Enter opens it) · double-click a picture to open that pick'
        : '\nDrag to move it · drag an edge to trim it · click to select and change it (S cuts it in two at the playhead, Delete takes it out of the video, Enter opens the close-up)');
    const px = Math.round((it.frames / FPS / span) * W);
    if (it.kind === 'month') {
      const m = months.get(it.id), key = `${px}|${H}|${m.stills.map((x) => `${x.source}:${x.frame}:${x.frames}:${x.x}:${x.y}`).join()}`;
      if (force || b.drawn !== key) { b.drawn = key; b.stills.replaceChildren(...yrMonthStills(m, it.frames, px, H)); }
    } else {
      const c = yrLc(it.id), info = c && lcInfo(c), sp = info && yrStrip(info), key = info ? `${px}|${H}|${sp.url}|${c.inFrame}|${c.frames}` : '';
      if (force || b.drawn !== key) { b.drawn = key; b.stills.replaceChildren(...(info && px >= 12 ? lcTileKids(sp, c.inFrame, lcEnd(c), px, H) : [])); }
    }
  }
  for (const [id, b] of YR.vblocks) if (!seen.has(id)) { b.el.remove(); YR.vblocks.delete(id); }
}
// What a month's block shows. Zoomed in far enough that every pick has room, each pick is a cell as wide as it lasts
// (data-pick: a double click opens that pick); otherwise as many stills as fit, each the pick playing at that point.
function yrMonthStills(m, frames, px, H) {
  const st = m.stills;
  if (!st.length || !frames || px < 10) return [];
  const still = (x, style, pick) => h('img', { class: pick ? 'pk' : '', alt: '', draggable: 'false', loading: 'lazy', decoding: 'async', dataset: pick ? { pick: x.id } : {},
    src: `/api/frame/${encodeURIComponent(x.source)}?f=${x.frame}`, style: { ...style, objectPosition: `${(x.x * 100).toFixed(1)}% ${(x.y * 100).toFixed(1)}%` } });
  if (st.every((x) => (x.frames / frames) * px >= 16)) {
    let at = 0;
    return st.map((x) => { const el = still(x, { left: `${(at / frames) * 100}%`, width: `${(x.frames / frames) * 100}%` }, true); at += x.frames; return el; });
  }
  const K = Math.max(1, Math.round(px / Math.max(14, H * (YR.d.width / YR.d.height)))), ends = [];
  let sum = 0;
  for (const x of st) { sum += x.frames; ends.push(sum); }
  return Array.from({ length: K }, (_, i) => {
    const f = ((i + 0.5) / K) * frames, j = Math.max(0, ends.findIndex((e) => f < e));
    return still(st[j], { left: `${(i / K) * 100}%`, width: `${100 / K}%` }, false);
  });
}
// A source clip's filmstrip picture: the 12 frames every clip has, then the detailed one once the server has made it
function yrStrip(info) {
  const base = `/api/strip/${encodeURIComponent(info.name)}`;
  if (!YR.dense.has(info.name)) {
    YR.dense.set(info.name, false);
    const img = new Image();
    img.onload = () => { YR.dense.set(info.name, true); if (YR.open) yrLayoutTl(); };
    img.src = base + '?dense=1';
  }
  return YR.dense.get(info.name) && info.dense ? { url: base + '?dense=1', meta: info.dense } : { url: base, meta: info.strip };
}
function yrMakeVid(it) {
  const stills = h('div', { class: 'yr-stills' + (it.kind === 'long' ? ' lc-tiles' : '') }), name = h('span', { class: 'nm' });
  const el = h('div', { class: 'yr-item', dataset: { id: it.id } }, stills, name);
  if (it.kind === 'long') for (const side of ['l', 'r']) {
    const g = h('i', { class: `lc-grip ${side}`, title: side === 'l' ? 'Drag to cut off the start' : 'Drag to cut off the end' });
    el.append(g);
    yrTrimGrip(g, it.id, side);
  }
  return { el, stills, name, drawn: null };
}
// An edge of a clip's block: drag it to trim the clip. Every move starts again from the clip as it was when the drag
// began, and the playhead shows the frame at that edge, so the picture says where the cut is.
function yrTrimGrip(handle, id, side) {
  handle.addEventListener('pointerdown', (e) => {
    if (e.button) return;
    e.preventDefault(); e.stopPropagation();
    const c = yrLc(id);
    if (!c || !lcInfo(c)) { toast('This clip cannot be trimmed: its source file is not available'); return; }
    handle.setPointerCapture(e.pointerId);
    yrPlaySet(false); yrSelectItem(id);
    LC.cur = id;
    const fpp = (yrViewSpan() * FPS) / ($('#yrLanes').clientWidth || 1), x0 = e.clientX, tag = '!vtrim' + Date.now(), base = JSON.stringify(c), in0 = c.inFrame, end0 = lcEnd(c);
    const visit = YR.visit;
    const mv = (ev) => {
      if (visit !== YR.visit || lcCur() !== c || LC.open) return up();
      const df = Math.round((ev.clientX - x0) * fpp);
      YR.edge = side;
      lcMut(tag, (cc) => {
        Object.assign(cc, JSON.parse(base));
        if (side === 'l') { cc.inFrame = clampN(in0 + df, 0, end0 - 1); cc.frames = end0 - cc.inFrame; }
        else cc.frames = clampN(end0 + df - in0, 1, lcMaxF(cc) - in0);
      });
      YR.edge = null;
    };
    const up = () => { YR.dragCancel = null; handle.removeEventListener('pointermove', mv); handle.removeEventListener('pointerup', up); handle.removeEventListener('pointercancel', up); LC.lastTag = null; };
    YR.dragCancel = up;
    handle.addEventListener('pointermove', mv); handle.addEventListener('pointerup', up); handle.addEventListener('pointercancel', up);
  });
}
// Cut the selected clip in two at the playhead: the part from there on becomes a clip of its own, from the same source,
// playing right after it. A fade or a title stays with the half it starts in (a title showing across the cut goes on in
// the second half); the sound fades in on the first half and out on the second. One step for ⌘Z.
function yrSplit() {
  if (!YR.d?.supportsPairedLong) { toast('Restart the editor server and reload this tab before splitting.'); return; }
  const it = YR.seq.find((x) => x.kind === 'long' && x.id === YR.item), c = it && yrLc(it.id);
  if (!c || !lcInfo(c)) { toast('To cut a clip in two, click it on the Video lane, then put the playhead where the cut goes'); return; }
  const f = yrClipFrame();
  if (f == null || f <= c.inFrame || f >= lcEnd(c)) { toast('Put the playhead inside the clip, where the cut goes'); return; }
  yrPlaySet(false);
  LC.undo.push(JSON.stringify(LC.doc.clips)); if (LC.undo.length > 200) LC.undo.shift();
  LC.redo = []; LC.lastTag = null;
  YR.undo.push({ lc: true, doc: JSON.stringify(YR.doc) }); if (YR.undo.length > 200) YR.undo.shift();
  YR.redo = []; YR.lastTag = null;
  const b = yrSplitClip(c, f, 'lc_' + Math.random().toString(36).slice(2, 10));
  LC.doc.clips.splice(LC.doc.clips.indexOf(c) + 1, 0, b);
  lcClamp(c); lcClamp(b);
  $('#longCount').textContent = LC.doc.clips.length; markLongClips();
  yrSplitDoc(YR.doc, c.id, b.id);
  scheduleSplit();
  yrBuildSeq();
  YR.item = b.id; LC.cur = b.id; YR.inspKey = null;
  yrSeekItem(b.id);
  yrBuildMonths(); yrSync();
  toast(`Cut “${c.name || 'the clip'}” in two. The second half is selected.`, 'Undo', () => yrHistory(YR.undo, YR.redo));
}
// The clip c becomes its part before source frame f; what is returned is the part from f on, a clip of its own with the id given.
function yrSplitClip(c, f, id) {
  const end = lcEnd(c), b = JSON.parse(JSON.stringify(c)), n = /^(.*) \((\d+)\)$/.exec(c.name);
  b.id = id;
  b.name = !c.name ? '' : (n ? `${n[1]} (${+n[2] + 1})` : `${c.name} (2)`).slice(0, 80);
  b.inFrame = f; b.frames = end - f; c.frames = f - c.inFrame;
  b.fadeIn = 0; b.audioFadeIn = 0; c.audioFadeOut = 0;
  c.fadeIn = Math.min(c.fadeIn, c.frames); c.audioFadeIn = Math.min(c.audioFadeIn, c.frames); b.audioFadeOut = Math.min(b.audioFadeOut, b.frames);
  if (c.fadeOut && c.fadeOut.start >= f) c.fadeOut = null; else b.fadeOut = null;
  const t = c.title;
  if (t && t.start >= f) c.title = null;
  else if (t && (t.end == null || t.end > f)) { c.title = { ...t, end: null }; b.title = { ...t, start: f, fade: 0 }; }   // it shows across the cut
  else b.title = null;
  return b;
}
// in the full video's document, the new half plays right behind the first: in the same place, and next in the stored order
function yrSplitDoc(doc, id, newId) {
  const i = doc.longClips.findIndex((x) => x.id === id);
  doc.longClips.splice(i + 1, 0, { id: newId, after: doc.longClips[i].after });
  if (doc.sequence) { const k = doc.sequence.findIndex((x) => x.clip === id); doc.sequence.splice(k < 0 ? doc.sequence.length : k + 1, 0, { clip: newId }); }
}
function yrMakeBlock(id) {
  const canvas = h('canvas'), name = h('span', { class: 'nm' }), fin = h('i', { class: 'fin' }), fout = h('i', { class: 'fout' });
  const gl = h('i', { class: 'lc-grip l', title: 'Drag to cut off the start' }), gr = h('i', { class: 'lc-grip r', title: 'Drag to cut off the end' });
  const el = h('div', { class: 'yr-clip' }, canvas, fin, fout, name, gl, gr);
  const dragger = (handle, start, move) => handle.addEventListener('pointerdown', (e) => {
    if (e.button) return;
    e.preventDefault(); e.stopPropagation();
    handle.setPointerCapture(e.pointerId);
    if (YR.sel !== id || YR.item) { YR.sel = id; YR.item = null; yrBuildClips(); yrBuildMusic(); yrSync(); }   // one thing is selected at a time: a track, or a block of the video
    const spp = yrViewSpan() / ($('#yrLanes').clientWidth || 1), x0 = e.clientX, tag = '!tl' + Date.now();
    const st = start(YR.doc);
    let moved = false;
    const visit = YR.visit;
    const mv = (ev) => {
      if (visit !== YR.visit || YR.sel !== id) return up();
      if (Math.abs(ev.clientX - x0) < 3 && !moved) return;
      moved = true; yrMut(tag, (d) => move(d, st, (ev.clientX - x0) * spp));
    };
    const up = () => { YR.dragCancel = null; handle.removeEventListener('pointermove', mv); handle.removeEventListener('pointerup', up); handle.removeEventListener('pointercancel', up); };
    YR.dragCancel = up;
    handle.addEventListener('pointermove', mv); handle.addEventListener('pointerup', up); handle.addEventListener('pointercancel', up);
  });
  const tr = (d) => d.music.find((t) => t.id === id);
  const playable = (d) => d.music.filter((t) => yrFileInfo(t.file));
  // the body: the first track moves where the music starts; any other moves against the one before, i.e. changes that crossfade
  dragger(el, (d) => { const p = playable(d), i = p.findIndex((t) => t.id === id); return { i, start: d.musicStart, x: i > 0 ? p[i - 1].xfade : 0, eff: yrMusicLayout()[i - 1]?.fout ?? 0 }; },
    (d, st, ds) => { if (st.i === 0) d.musicStart = Math.max(0, st.start + ds); else if (st.i > 0) playable(d)[st.i - 1].xfade = Math.max(0, st.eff - ds); });
  dragger(gl, (d) => ({ v: tr(d).in }), (d, st, ds) => { const t = tr(d); t.in = clampN(st.v + ds, 0, t.out - 0.5); });
  dragger(gr, (d) => ({ v: tr(d).out }), (d, st, ds) => { const t = tr(d); t.out = Math.max(t.in + 0.5, st.v + ds); });
  return { el, canvas, name, fin, fout, drawn: null };
}
// click or drag on the ruler, or on the video lane where there is no block: move the playhead.
// A block of the video lane is clicked to select it (the playhead goes there too) and dragged to move it in the order.
for (const lane of [$('#yrRuler'), $('#yrLaneVid')]) {
  let on = false;
  const to = (e) => { const r = $('#yrLanes').getBoundingClientRect(); yrSeek(((e.clientX - r.left) / r.width) * yrViewSpan(), true); };
  lane.addEventListener('pointerdown', (e) => {
    if (e.button) return;
    const it = lane.id === 'yrLaneVid' && YR.seq.find((x) => x.id === e.target.closest('.yr-item')?.dataset.id);
    if (it) { e.preventDefault(); yrDragStart(e, { kind: it.kind, id: it.id, label: it.label, from: 'lane', click: () => { yrSelectItem(it.id); to(e); } }); return; }
    if (lane.id === 'yrLaneVid') yrSelectItem(null);
    on = true; lane.setPointerCapture(e.pointerId); to(e);
  });
  lane.addEventListener('pointermove', (e) => { if (on) to(e); });
  const end = () => { on = false; };
  lane.addEventListener('pointerup', end); lane.addEventListener('pointercancel', end);
}
$('#yrLaneVid').addEventListener('dblclick', (e) => { const id = e.target.closest('.yr-item')?.dataset.id; if (id) yrOpenItem(id, e.target.dataset?.pick); });

// ------------------------------------------------------------------ dragging a month or a clip into place
// Where a pointer is, for a drop on the timeline: the boundary between blocks nearest to it (0 … n), or null when it
// is not over the timeline. The band is generous: the ruler, the video lane and the music lanes all count.
function yrBoundaryAt(x, y) {
  const tl = $('#yrTl').getBoundingClientRect(), sc = $('#yrScroll').getBoundingClientRect(), r = $('#yrLanes').getBoundingClientRect();
  if (y < tl.top - 28 || y > tl.bottom + 8 || x < sc.left - 40 || x > sc.right + 40) return null;
  const span = yrViewSpan(), edges = [0, ...YR.seq.map((it) => (it.start + it.frames) / FPS)];
  let best = 0;
  edges.forEach((t, i) => { if (Math.abs(r.left + (t / span) * r.width - x) < Math.abs(r.left + (edges[best] / span) * r.width - x)) best = i; });
  return best;
}
// the insertion line, where the drop would go
function yrDragLine() {
  const line = $('#yrIns'), at = YR.drag?.at ?? YR.fileAt;
  if (at == null) { line.hidden = true; return; }
  const t = at ? (YR.seq[at - 1].start + YR.seq[at - 1].frames) / FPS : 0;
  line.hidden = false; line.style.left = `${(t / yrViewSpan()) * 100}%`;
}
function yrDragMove(x, y) {
  const g = YR.drag; if (!g) return;
  g.x = x; g.y = y;
  g.at = yrBoundaryAt(x, y);
  g.out = g.at == null && g.from === 'lane';   // a block pulled off the timeline: let go and it is out of the video
  g.ghost.classList.toggle('out', g.out);
  g.ghost.textContent = g.out ? `Take ${g.label} out of the video` : g.label;
  g.ghost.style.left = `${Math.max(4, Math.min(x + 12, window.innerWidth - g.ghost.offsetWidth - 6))}px`; g.ghost.style.top = `${y + 10}px`;   // never off the right edge
  const sc = $('#yrScroll').getBoundingClientRect();   // near an end of a zoomed timeline: scroll that way (yrTick)
  g.scroll = g.at == null ? 0 : x < sc.left + 36 ? -14 : x > sc.right - 36 ? 14 : 0;
  yrDragLine();
}
function yrDragEnd(drop) {
  const g = YR.drag; if (!g) return;
  YR.drag = null;
  g.ghost.remove(); $('#yr').classList.remove('dragging');
  if (drop && g.at != null) {
    const k = YR.seq.findIndex((it) => it.id === g.id);
    if (!(k >= 0 && (g.at === k || g.at === k + 1))) {   // dropped where it already is: nothing changes
      yrMut(null, (doc) => { if (g.kind === 'long' && !doc.longClips.some((x) => x.id === g.id)) doc.longClips.push({ id: g.id, after: 'end' }); yrPlace(doc, g.kind, g.id, g.at); }, true);
    }
    yrSelectItem(g.id); yrSeekItem(g.id);
  } else if (drop && g.out) yrTakeOut(g.id);
  yrLayoutTl(true);
}
// pointerdown on a block or on a clip's card: a drag once the pointer has moved a little, else o.click()
function yrDragStart(e, o) {
  const x0 = e.clientX, y0 = e.clientY;
  const mv = (ev) => {
    if (!YR.drag) {
      if (Math.hypot(ev.clientX - x0, ev.clientY - y0) < 5) return;
      yrPlaySet(false);
      YR.drag = { ...o, live: true, ghost: h('div', { class: `yr-ghost ${o.kind}` }, o.label) };
      document.body.append(YR.drag.ghost); $('#yr').classList.add('dragging');
      yrLayoutTl(true);
    }
    yrDragMove(ev.clientX, ev.clientY);
  };
  const done = (drop) => { YR.dragCancel = null; window.removeEventListener('pointermove', mv); window.removeEventListener('pointerup', up); window.removeEventListener('pointercancel', cancel); if (YR.drag) yrDragEnd(drop); else if (drop) o.click?.(); };
  const up = () => done(true), cancel = () => done(false);
  window.addEventListener('pointermove', mv); window.addEventListener('pointerup', up); window.addEventListener('pointercancel', cancel);
  YR.dragCancel = cancel;
}
// move the selected block one place earlier or later ([ and ]): the keyboard's way to do what a drag does
function yrNudgeItem(dir) {
  const k = YR.seq.findIndex((it) => it.id === YR.item); if (k < 0) return;
  const at = dir < 0 ? k - 1 : k + 2;
  if (at < 0 || at > YR.seq.length) return;
  const it = YR.seq[k];
  yrMut('nudge' + it.id, (doc) => yrPlace(doc, it.kind, it.id, at), true);
  yrSeekItem(it.id);
}

// ------------------------------------------------------------------ playback
function yrAudioInit() {
  if (YR.audio) { if (YR.audio.ctx.state !== 'running') YR.audio.ctx.resume().catch(() => {}); return; }
  try {
    const ctx = new (window.AudioContext || /** @type {AudioWindow} */ (window).webkitAudioContext)();
    const clips = ctx.createGain(), music = ctx.createGain(), master = ctx.createGain(), lim = ctx.createDynamicsCompressor();
    lim.threshold.value = -1; lim.knee.value = 0; lim.ratio.value = 20; lim.attack.value = 0.002; lim.release.value = 0.12;
    for (const el of [yrA, yrB]) ctx.createMediaElementSource(el).connect(clips);
    const live = ctx.createGain();   // a clip played from its preview file: its own volume and sound fades, then the clips' level
    ctx.createMediaElementSource(yrC).connect(live); live.connect(clips);
    clips.connect(master); music.connect(master); master.connect(lim); lim.connect(ctx.destination);
    YR.audio = { ctx, clips, music, master, live };
  } catch (e) { console.warn('Web Audio unavailable: the preview of the full video plays without its mix levels', e); }
}
['pointerdown', 'keydown'].forEach((ev) => document.addEventListener(ev, () => { if (YR.open && YR.audio && YR.audio.ctx.state === 'suspended') YR.audio.ctx.resume().catch(() => {}); }, true));
function yrTrackAudio(L) {
  let a = YR.tracks.get(L.id);
  if (!a) {
    const el = new Audio(); el.preload = 'auto'; el.src = pUrl(`/api/year/music/${encodeURIComponent(L.t.file)}`);
    let g = null;
    if (YR.audio) { g = YR.audio.ctx.createGain(); YR.audio.ctx.createMediaElementSource(el).connect(g); g.connect(YR.audio.music); }
    a = { el, g };
    YR.tracks.set(L.id, a);
  }
  return a;
}
function yrItemAt(t) {
  const seq = YR.seq;
  const frame = Math.floor(t * FPS + 1e-3);   // repeated 1/30 s steps can fall just short of a join
  for (const it of seq) if (frame < it.start + it.frames) return it;
  return seq.at(-1) || null;
}
const yrItemSrc = (it) => `${it.url}?t=${it.render.mtime}`;
// A clip plays from its preview file, with its framing, fades, title, label and volume drawn and mixed here as the long
// clips editor does: what is on screen is the clip as it is now, rendered or not. null when its source is not there.
const yrLiveOf = (it) => { const c = it?.kind === 'long' ? yrLc(it.id) : null, info = c && lcInfo(c); return info ? { c, info } : null; };
function yrLiveLoad(info) {
  const src = proxyUrl(info);
  if (yrC._src === src) return;
  yrC._src = src; yrC.src = src; yrC._want = null;
  const tok = ++YR.liveTok;
  yrC.addEventListener('loadeddata', () => { if (tok === YR.liveTok) { info.proxyReady = true; YR.liveKey = null; } }, { once: true });
}
yrC.addEventListener('error', () => {   // the preview file is still being made: ask again in a moment
  if (!yrC._src || !YR.open) return;
  const tok = YR.liveTok;
  clearTimeout(YR.liveTimer);
  YR.liveTimer = setTimeout(() => { if (YR.open && tok === YR.liveTok) { const src = yrC._src; yrC._src = null; if (YR.live) yrLiveLoad(YR.live.info); else yrC._src = src; } }, 4000);
});
watchFitVideo(yrC, $('#yrLive'));
function yrShow(it) {
  const lv = yrLiveOf(it);
  const key = it ? (lv ? `${it.id}|live|${lv.info.name}` : `${it.id}|${it.render.exists ? it.render.mtime : ''}|${it.render.current}`) : null;
  if (key === YR.shown) return;
  YR.shown = key;
  const slate = $('#yrSlate'), stale = $('#yrStale');
  YR.live = lv; YR.liveKey = null;
  $('#yrLive').hidden = !lv;
  if (lv) {
    for (const el of [yrA, yrB]) { el.pause(); el.classList.remove('on'); }
    YR.v = null; slate.hidden = true; stale.hidden = true;
    yrLiveLoad(lv.info);
    const nx = YR.seq[YR.seq.indexOf(it) + 1];   // have what follows ready: a month's file, or (below) nothing to do for another clip
    if (nx && !yrLiveOf(nx) && nx.render.exists && yrA._src !== yrItemSrc(nx)) { yrA._src = yrItemSrc(nx); yrA.src = yrA._src; }
    return;
  }
  if (!yrC.paused) yrC.pause();
  stale.hidden = !(it && it.render.exists && !it.render.current);
  if (!stale.hidden) stale.textContent = `${it.label} changed since its render: this is the old one`;
  if (!it || !it.render.exists) {
    for (const el of [yrA, yrB]) { el.pause(); el.classList.remove('on'); }
    YR.v = null;
    slate.hidden = false;
    slate.replaceChildren(...(it ? [h('b', {}, it.label), it.kind === 'long' ? 'its source file is not available' : 'not rendered yet', h('button', { class: 'btn small', onclick: (e) => { e.stopPropagation(); it.kind === 'month' ? yrRenderMonth(it.id) : yrStartJob('months'); } }, 'Render it')]
      : [h('b', {}, 'Nothing here yet'), 'Pick clips in a month and it shows up in the full video.']));
    return;
  }
  slate.hidden = true;
  const src = yrItemSrc(it);
  let el = [yrA, yrB].find((e) => e._src === src);
  if (!el) { el = YR.v === yrA ? yrB : yrA; el._src = src; el.src = src; }
  const other = el === yrA ? yrB : yrA;
  other.pause();
  el.classList.add('on'); other.classList.remove('on');
  YR.v = el;
  // have the next part ready in the other player, so the cut to it does not stall
  const seq = YR.seq, nx1 = seq[seq.indexOf(it) + 1], lv1 = yrLiveOf(nx1);
  if (lv1) {   // a clip comes next: its file, standing at the clip's first frame
    yrLiveLoad(lv1.info);
    const t0 = (lv1.c.inFrame + 0.5) / FPS, cue = () => { if (!YR.live && yrC.paused) yrC.currentTime = t0; };
    if (yrC.readyState >= 1) cue(); else yrC.addEventListener('loadedmetadata', cue, { once: true });
    return;
  }
  const nx = seq.slice(seq.indexOf(it) + 1).find((x) => x.render.exists && !yrLiveOf(x));
  if (nx && other._src !== yrItemSrc(nx)) { other._src = yrItemSrc(nx); other.src = other._src; }
}
// the clip on screen: where its picture sits, its label and title, and for the frame it is on, how dark and how loud
function yrLivePaint(it) {
  const { c, info } = YR.live, box = $('#yrLive'), w = box.clientWidth, msg = $('#yrMsg');
  const key = `${w}|${c.crop.x}|${c.crop.y}|${c.crop.zoom}|${c.fit || ''}|${c.label}|${lcHasTitle(c) ? lcTitleUrl(c) : ''}|${yrC.readyState >= 2}`;
  if (key !== YR.liveKey) {
    YR.liveKey = key;
    placeFramed(yrC, box, info, c);
    setLabelImg($('#yrLabel'), c.label.trim().replace(/\s+/g, ' ').slice(0, 40), w * devicePixelRatio);
    const img = $('#yrTitleImg'), url = lcHasTitle(c) ? lcTitleUrl(c) : null;
    if (!url) { img.hidden = true; YR.liveTitle = null; }
    else if (url !== YR.liveTitle) {   // while typing, the picture is asked for once the text has stood for a moment
      YR.liveTitle = url;
      clearTimeout(YR.titleTimer);
      YR.titleTimer = setTimeout(() => { if (YR.liveTitle === url) { img.src = url; img.hidden = false; } }, img.hidden ? 0 : 200);
    }
    msg.hidden = yrC.readyState >= 2; msg.textContent = yrC.error ? 'Preview not available yet, retrying…' : 'Preparing preview…';
  }
  const f = c.inFrame + (YR.t * FPS - it.start), e = lcEnv(c, f);
  $('#yrBlack').style.opacity = (1 - e.pic).toFixed(3);
  $('#yrTitleImg').style.opacity = e.ttl.toFixed(3);
  const lin = dbLin(c.gain) * e.snd;
  if (YR.audio) YR.audio.live.gain.value = lin; else yrC.volume = Math.min(1, lin * dbLin(YR.doc.clipGain));
}
function yrSyncMedia() {
  const T = yrTotal(), it = yrItemAt(YR.t);
  yrShow(it);
  let stalled = false;
  const lv = YR.live && it ? YR.live : null, el = lv ? yrC : YR.v;
  if (lv) { lv.c = yrLc(it.id) || lv.c; yrLivePaint(it); }   // the clip as it is now: an undo, or the close-up, puts another object in its place
  if (el && it && el.readyState >= 1 && !el.error) {
    const local = YR.t - it.start / FPS + (lv ? lv.c.inFrame / FPS : 0), dur = el.duration || 0, past = local >= dur - 0.03;   // an older, shorter render: hold its last frame
    // Seek inside the displayed frame, including the final frame of a trimmed source.
    const frame = clampN(Math.floor(YR.t * FPS + 1e-3) - it.start, 0, it.frames - 1);
    const want = !YR.playing ? clampN((frame + (lv ? lv.c.inFrame : 0) + 0.5) / FPS, 0, Math.max(0, dur - 0.5 / FPS))
      : clampN(local, 0, Math.max(0, dur - 0.04));
    if (YR.playing && !past) {
      if (el.paused) { if (Math.abs(el.currentTime - want) > 0.05) el.currentTime = want; el.play().catch(() => {}); }
      else if (Math.abs(el.currentTime - want) > 0.25 && !el.seeking) el.currentTime = want;
      stalled = el.readyState < 3 || el.seeking;
      el._want = null;
    } else {
      if (!el.paused) el.pause();
      if (lv) { if (el._want !== want && !el.seeking) { el._want = want; if (Math.abs(el.currentTime - want) > 0.002) el.currentTime = want; } }   // exactly that frame, asked for once
      else if (!el.seeking && Math.abs(el.currentTime - want) > 0.002) el.currentTime = want;
    }
  } else if (el && it && !el.error && YR.playing) stalled = true;   // still loading
  YR.stalled = stalled;
  const au = YR.audio, live = new Set();
  if (au) { au.clips.gain.value = dbLin(YR.doc.clipGain); au.music.gain.value = dbLin(YR.doc.musicGain); au.master.gain.value = YR.muted ? 0 : 1; }
  else for (const e of [yrA, yrB, yrC]) e.muted = YR.muted;
  for (const L of yrMusicLayout()) {
    const loc = YR.t - L.start;
    if (!(YR.playing && !stalled && loc >= 0 && loc < L.len && YR.t < T)) continue;
    const a = yrTrackAudio(L), want = L.src + loc;
    live.add(L.id);
    if (a.el.paused) { a.el.currentTime = want; a.el.play().catch(() => {}); }
    else if (Math.abs(a.el.currentTime - want) > 0.15 && !a.el.seeking) a.el.currentTime = want;
    const g = yrEnv(L, loc, YR.t) * dbLin(L.gain);
    if (a.g) a.g.gain.value = g; else { a.el.volume = Math.min(1, g * dbLin(YR.doc.musicGain)); a.el.muted = YR.muted; }
  }
  for (const [id, a] of YR.tracks) if (!live.has(id) && !a.el.paused) a.el.pause();
}
function yrPlaySet(on) {
  YR.playing = !!(on && YR.seq.length);
  $('#yrPlay').textContent = YR.playing ? '❚❚' : '▶';
  if (YR.playing && YR.t >= yrTotal() - 0.05) YR.t = 0;
  YR.last = performance.now();
}
function yrSeek(t, keep) {
  YR.t = clampN(t, 0, yrTotal());
  if (!keep && YR.zoom > 1) yrFollow(true);
}
function yrStepItem(dir) {
  const seq = YR.seq, it = yrItemAt(YR.t), i = seq.indexOf(it);
  if (i < 0) return;
  if (dir < 0) yrSeek((YR.t - it.start / FPS > 1 || i === 0 ? it.start : seq[i - 1].start) / FPS);
  else if (i + 1 < seq.length) yrSeek(seq[i + 1].start / FPS);
}
function yrFollow(force) {   // keep the playhead in sight on a zoomed timeline
  const sc = $('#yrScroll'), x = (YR.t / yrViewSpan()) * $('#yrLanes').clientWidth;
  if (x < sc.scrollLeft + 20 || x > sc.scrollLeft + sc.clientWidth - 20) sc.scrollLeft = Math.max(0, x - (force ? sc.clientWidth / 2 : 40));
}
function yrTick(now) {
  if (!YR.open) return;
  const dt = (now - YR.last) / 1000; YR.last = now;
  if (YR.playing && !YR.stalled && !anyModal()) {
    YR.t += Math.min(dt, 0.25);
    if (YR.t >= yrTotal()) { YR.t = yrTotal(); yrPlaySet(false); }
    if (YR.zoom > 1) yrFollow(false);
  }
  if (anyModal() && YR.playing) yrPlaySet(false);
  if (YR.drag?.scroll) { $('#yrScroll').scrollLeft += YR.drag.scroll; yrDragMove(YR.drag.x, YR.drag.y); }
  if (YR.d && YR.doc) { yrSyncMedia(); yrPaint(); }
  YR.raf = requestAnimationFrame(yrTick);
}
function yrPaint() {
  const T = yrTotal(), span = yrViewSpan();
  $('#yrPlayhead').style.left = `${(YR.t / span) * 100}%`;
  $('#yrTime').innerHTML = `<b>${fmtClock(YR.t)}</b> / ${fmtClock(T)}`;
  const it = yrItemAt(YR.t), L = yrMusicLayout().filter((x) => YR.t >= x.start && YR.t < x.start + x.len);
  $('#yrNow').textContent = [it ? (it.kind === 'month' ? monthName(it.id) : it.label) : '', L.map((x) => '♪ ' + yrTrackName(x.t)).join(' + ')].filter(Boolean).join(' · ');
  const tr = YR.trim;
  if (tr) { const x = yrMusicLayout().find((y) => y.id === tr.id), src = x ? x.src + (YR.t - x.start) : -1; tr.head.hidden = !(x && src >= x.src && src <= x.src + x.full); tr.head.style.left = `${(src / tr.dur) * 100}%`; }
}

// ------------------------------------------------------------------ render / export
async function yrStartJob(what) {
  yrPlaySet(false);
  const visit = YR.visit;
  await Promise.all([yrFlush(), lcFlush()]);   // a trim in Full is saved with the long clips
  if (visit !== YR.visit) return;
  if (YR.dirty || YR.saving || LC.dirty || LC.saving) { toast('Cannot render: changes could not be saved. Try again.'); return; }
  if (what === 'export') yrExportModal(true);
  try { await apiJson(pUrl('/api/year/render'), jsonReq('POST', { what, resolution: YR.doc.resolution })); }
  catch (e) { if (what === 'export') showRenderError(e.message); else toast('Could not start: ' + e.message); return; }
  YR.jobSeen = 'running';
  yrPoll();
}
function yrExportModal(progress) {
  YR.modal = progress ? 'export' : 'play';
  $('#renderModal').hidden = false;
  $('#rmTitle').textContent = `${S.project.name} · full video`;
  $('#rmProgress').hidden = !progress;
  $('#renderVideo').hidden = progress;
  $('#rmFoot').textContent = '';
  $('#rmBar').style.width = '0%';
  $('#rmMsg').className = 'rm-msg'; $('#rmMsg').textContent = 'Starting…';
}
function yrShowExport(res, note) {
  const ex = YR.d.exports.find((x) => x.resolution === res); if (!ex) return;
  YR.modal = 'play';
  yrPlaySet(false);
  $('#rmProgress').hidden = true;
  const rv = $('#renderVideo'); rv.hidden = false;
  rv.src = pUrl(`/renders/year/${ex.name}.mp4?t=${Date.now()}`);
  rv.play().catch(() => {});
  $('#rmFoot').replaceChildren((note ? note + ' · ' : '') + `${S.project.rendersFolder}/${ex.file} `,
    h('button', { class: 'btn small ghost', title: 'Show this file in the Finder', onclick: () => yrReveal(ex.name) }, 'Show in Finder'));
}
async function yrReveal(name) {
  try {
    const r = await api(pUrl(`/api/year/reveal/${name}`), { method: 'POST' });
    if (r.status !== 'ok') toast(r.error || 'Could not show the file in the Finder');
  } catch (e) { toast('Could not show the file in the Finder: ' + e.message); }
}
// called with every fresh payload: move the export dialog along, and say when a job ends
function yrJobWatch() {
  const j = YR.d.job, mine = YR.modal === 'export' && !$('#renderModal').hidden && j.what === 'export';
  if (['queued', 'rendering'].includes(j.state)) {
    YR.jobSeen = 'running';
    if (mine) {
      $('#rmBar').style.width = `${Math.round(100 * j.progress)}%`;
      const left = j.progress > 0.03 ? ` · about ${fmtClock(Math.max(5, Math.round((j.elapsed * (1 - j.progress)) / j.progress / 5) * 5)).replace(/\.\d$/, '')} left` : '';
      $('#rmMsg').textContent = `${j.message || 'Starting'} · ${Math.round(100 * j.progress)}% · ${Math.round(j.elapsed)} s${left}`;
    }
    return;
  }
  if (YR.jobSeen !== 'running') return;
  YR.jobSeen = null;
  YR.shown = undefined;   // a month's file may be new: load it again
  if (j.state === 'done') {
    if (j.what === 'export') { if (mine) yrShowExport(j.resolution, `${j.message} in ${Math.round(j.elapsed)} s`); else toast(`The full video is exported: ${j.output}`); }
    else toast(j.message);
  } else if (j.state === 'error') { if (mine) showRenderError(j.message); else toast('Rendering failed: ' + String(j.message).slice(0, 160), null, null, 9000); }
}

// ------------------------------------------------------------------ wiring
$('#yrBack').addEventListener('click', () => { location.hash = S.month || ''; if (!S.month) yrClose(); });
$('#yrLayout').addEventListener('click', (e) => { const b = e.target.closest('button'); if (!b) return; try { localStorage.setItem('osad.yearLayout', b.dataset.layout); } catch {} yrSetLayout(b.dataset.layout); });
$('#yrRes').addEventListener('click', (e) => { const b = e.target.closest('button'); if (b) yrMut(null, (d) => { d.resolution = +b.dataset.res; }); });
$('#yrExport').addEventListener('click', () => yrStartJob('export'));
$('#yrPlayExport').addEventListener('click', () => { yrExportModal(false); yrShowExport(YR.doc.resolution); });
$('#yrPlay').addEventListener('click', () => yrPlaySet(!YR.playing));
$('#yrStage').addEventListener('click', () => yrPlaySet(!YR.playing));
$('#yrToStart').addEventListener('click', () => yrSeek(0));
$('#yrPrev').addEventListener('click', () => yrStepItem(-1));
$('#yrNext').addEventListener('click', () => yrStepItem(1));
$('#yrZoom').addEventListener('input', (e) => { YR.zoom = +e.target.value; yrLayoutTl(true); yrFollow(true); });
$('#yrFile').addEventListener('change', (e) => { yrUpload(e.target.files); e.target.value = ''; });
function yrToggleMute() { YR.muted = !YR.muted; const b = $('#yrMute'); b.replaceChildren(speakerIcon(YR.muted)); b.title = YR.muted ? 'Unmute (M)' : 'Mute (M)'; }
$('#yrMute').addEventListener('click', yrToggleMute);
$('#yrMute').replaceChildren(speakerIcon(false));
$('#yrCal').addEventListener('click', yrCalendarOrder);
(function yrDropWire() {   // drop sound or video files anywhere on this editor; a video dropped on the timeline goes where the line shows
  const yr = $('#yr'), drop = $('#yrDrop');
  let depth = 0;
  const has = (e) => [...(e.dataTransfer?.types || [])].includes('Files');
  const end = () => { depth = 0; drop.hidden = true; YR.fileAt = null; yr.classList.remove('dropping'); yrDragLine(); };
  yr.addEventListener('dragenter', (e) => {
    if (!has(e)) return;
    e.preventDefault(); depth++; drop.hidden = false; yr.classList.add('dropping');
    drop.style.bottom = `${Math.max(0, yr.getBoundingClientRect().bottom - $('#yrTl').getBoundingClientRect().top + 30)}px`;   // the timeline stays in sight: a video can be dropped on it
  });
  yr.addEventListener('dragover', (e) => { if (!has(e)) return; e.preventDefault(); e.dataTransfer.dropEffect = 'copy'; YR.fileAt = yrBoundaryAt(e.clientX, e.clientY); yrDragLine(); });
  yr.addEventListener('dragleave', (e) => { if (has(e) && --depth <= 0) end(); });
  yr.addEventListener('drop', (e) => { if (!has(e)) return; e.preventDefault(); const at = yrBoundaryAt(e.clientX, e.clientY); end(); yrDropFiles(e.dataTransfer.files, at); });
})();

function yrKey(e) {
  if (YR.conflict || LC.conflict || YR.loading) {
    if (e.key === 'Escape') $('#yrBack').click();
    return;
  }
  const ae = e.target?.tagName ? e.target : document.activeElement;   // where the key was pressed: Enter in a number box leaves the box before this runs, and must not also open the clip
  const typing = ['INPUT', 'TEXTAREA', 'SELECT'].includes(ae?.tagName) && !['range', 'checkbox'].includes(ae.type);
  if (e.key === 'Escape') { if (typing) ae.blur(); else if (YR.drag) YR.dragCancel(); else if (YR.item) yrSelectItem(null); else if (YR.sel) yrSelect(YR.sel); else $('#yrBack').click(); return; }
  if (typing) return;
  const mod = e.metaKey || e.ctrlKey;
  if (mod && e.key.toLowerCase() === 'z') { e.preventDefault(); if (e.shiftKey) yrHistory(YR.redo, YR.undo); else yrHistory(YR.undo, YR.redo); return; }
  if (mod && e.key.toLowerCase() === 'b' && YR.d) { e.preventDefault(); yrSplit(); return; }
  if (mod || !YR.d) return;
  const clipSel = !!YR.item && yrIsClip(YR.item);
  switch (e.key) {
    case '?': $('#helpModal').hidden = false; break;
    case ' ': e.preventDefault(); yrPlaySet(!YR.playing); break;
    case 'ArrowLeft': case 'ArrowRight': e.preventDefault(); yrSeek(YR.t + (e.key === 'ArrowLeft' ? -1 : 1) * (e.altKey ? 1 / FPS : e.shiftKey ? 10 : 1)); break;
    case 'ArrowUp': e.preventDefault(); yrStepItem(-1); break;
    case 'ArrowDown': e.preventDefault(); yrStepItem(1); break;
    case 'Home': e.preventDefault(); yrSeek(0); break;
    case 'End': e.preventDefault(); yrPlaySet(false); yrSeek(yrTotal()); break;
    case 'i': case 'I': if (clipSel) yrClipTrimHere('in'); else yrTrimAtPlayhead('in'); break;
    case 'o': case 'O': if (clipSel) yrClipTrimHere('out'); else yrTrimAtPlayhead('out'); break;
    case 's': case 'S': yrSplit(); break;
    case 'm': case 'M': yrToggleMute(); break;
    case 'Delete': case 'Backspace':
      if (YR.item) { e.preventDefault(); if (YR.seq.some((it) => it.id === YR.item)) yrTakeOut(YR.item); }
      else if (YR.sel) { e.preventDefault(); yrRemoveTrack(YR.sel); }
      break;
    case 'Enter': if (YR.item && ae?.tagName !== 'BUTTON') { e.preventDefault(); yrOpenItem(YR.item); } break;
    case '[': yrNudgeItem(-1); break;
    case ']': yrNudgeItem(1); break;
  }
}
window.addEventListener('beforeunload', (e) => editorClosing(YR, e));
