'use strict';
// ------------------------------------------------------------------ people
// Badge colours come from the people in the library settings; a clip with no person gets no badge.
async function loadPeople() {
  try {
    const cfg = await api('/api/settings');
    S.people = new Map(cfg.people.map((p) => [p.id, p])); S.homeTz = cfg.homeTimezone;
  } catch { S.people ||= new Map(); }
}
function styleWho(el, who) {
  const p = who ? S.people?.get(who) : null;
  el.className = 'who'; el.hidden = !who;
  el.textContent = who ? p?.name || who : '';
  el.title = who && p ? p.name : '';
  el.style.color = p?.color || ''; el.style.background = p ? p.color + '1f' : '';
  return el;
}
const whoBadge = (who) => (who ? styleWho(h('span'), who) : null);

// ------------------------------------------------------------------ edits model
const clipOf = (p) => S.clips.get(p.source);
const picksOf = (name) => S.edits.picks.filter((p) => p.source === name);
const isCue = () => S.selectedId === 'cue';
const selPick = () => (isCue() ? S.cue : S.edits?.picks.find((p) => p.id === S.selectedId) || null);
const realSel = () => (isCue() ? null : selPick());
// What the preview shows: a whole clip (full), a cued second (cue) or a pick.
function target() {
  if (S.full && S.clips.has(S.full)) return { clip: S.clips.get(S.full), pick: null, mode: 'full' };
  const p = selPick();
  return p ? { clip: clipOf(p), pick: p, mode: isCue() ? 'cue' : 'pick' } : null;
}
const persist = () => { if (!isCue()) scheduleSave(); };
// Filming order exactly as the server sorts (edits.normalise): sortKey by code point (as Python compares strings;
// plain < compares UTF-16 units, which differs past U+FFFF), then inFrame.
function cpCmp(a, b) {
  if (a === b) return 0;
  const x = [...a], y = [...b];
  for (let i = 0; i < x.length && i < y.length; i++) if (x[i] !== y[i]) return x[i].codePointAt(0) - y[i].codePointAt(0);
  return x.length - y.length;
}
const chronoCmp = (a, b) => cpCmp(S.clips.get(a.source)?.sortKey ?? a.source, S.clips.get(b.source)?.sortKey ?? b.source) || a.inFrame - b.inFrame;
const maxInFrame = (clip, frames) => Math.max(0, Math.floor(clip.duration * FPS + 1e-6) - frames);

// An undo step is the edit list plus the set-aside picks (removing one of those is undoable too).
const histState = (cullId = S.cull ? MP.cur : null) => JSON.stringify({ edits: S.edits, orphans: S.orphans || [], cullId });
function setHist(json) {
  const previous = S.cull && S.edits.picks.find((p) => p.id === MP.cur);
  const o = JSON.parse(json);
  // Cuts and their redos have their own selection. Swaps still follow the draft's day.
  const cut = S.cull && o.edits.picks.length !== S.edits.picks.length;
  // Keep moves on to the next draft, so its undo goes back to the one that is a draft again.
  const marks = new Map(S.edits.picks.map((p) => [p.id, !!p.draft]));
  const kept = S.cull && !cut && o.edits.picks.some((p) => marks.has(p.id) && marks.get(p.id) !== !!p.draft);
  if ((cut || kept) && o.cullId) MP.cur = o.cullId;
  S.edits = o.edits; S.orphans = o.orphans;
  S.lastUndoTag = null;
  afterHistory(previous);
  if (cut || kept) cullCards.get(MP.cur)?.scrollIntoView({ block: 'nearest' });
}
// A message's Undo takes back the last step, so it goes once that is no longer the step it is about.
function dropUndoToast() { if (toastAction === doUndo) $('#toast').hidden = true; }
function snapshot(tag, force = false, cullId = undefined) {
  if (isCue() && !force) return;   // the cue is not part of the edit list
  dropUndoToast();
  const now = Date.now();
  if (tag && tag === S.lastUndoTag && now - S.lastUndoAt < 900) { S.lastUndoAt = now; return; }
  S.undo.push(histState(cullId));
  if (S.undo.length > 200) S.undo.shift();
  S.redo = [];
  S.lastUndoTag = tag; S.lastUndoAt = now;
}

function renumber() {
  if (!S.edits.customOrder) S.edits.picks.sort(chronoCmp);
  S.edits.picks.forEach((p, i) => { p.order = i + 1; p.in = +(p.inFrame / FPS).toFixed(4); });
}

function dateChangePending() {
  if (OV.busy) toast('One moment: saving the date change…');
  return OV.busy;
}

function mutate(tag, fn, opts = {}) {
  if (dateChangePending()) return;
  if (isCue()) {   // adjusting a cued second: nothing to save or undo yet
    fn();
    if (S.cue) S.cue.in = +(S.cue.inFrame / FPS).toFixed(4);
    refresh(opts);
    return;
  }
  snapshot(tag);
  // One command can adjust several gains. Accept only the drafts it actually changes,
  // before renumbering also touches neighbouring picks. Levelling the month reviews none of them (keepDrafts).
  const drafts = new Map();
  for (const p of S.edits.picks) if (p.draft) drafts.set(p, JSON.stringify(p));
  fn();
  if (!opts.keepDrafts) for (const [p, before] of drafts) if (JSON.stringify(p) !== before) delete p.draft;
  renumber();
  scheduleSave();
  refresh(opts);
}

// Like mutate(), but always saved and undoable, also while an unpicked cue is in the preview
// (removing / restoring clips changes the edit list whatever the preview shows).
function listMutate(tag, fn, opts = {}) {
  if (dateChangePending()) return;
  snapshot(tag, true, opts.cutId);
  fn();
  renumber();
  scheduleSave();
  refresh(opts);
}

// Tapping a frame only cues that second in the preview; Pick adds it.
function cueAt(clip, t, { crop = null, sug = null } = {}) {
  const same = S.cue && S.cue.source === clip.name ? S.cue : null;
  const frames = same ? same.frames : defFrames();
  const inFrame = Math.max(0, Math.min(Math.round(t * FPS), maxInFrame(clip, frames)));
  S.cue = { id: 'cue', source: clip.name, in: inFrame / FPS, inFrame, frames,
    crop: crop ? { ...crop } : same ? { ...same.crop } : { x: 0.5, y: 0.5, zoom: 1 }, order: 0, note: same ? same.note : '', sug };
  if (isFit(same) && !crop) S.cue.fit = 'fit';   // still the same clip, shown whole; a suggestion comes with a crop
  S.full = null;
  S.selectedId = 'cue';
  S.playing = true;
  refresh({ reloadPreview: true });
}

function pickCue() {
  if (dateChangePending()) return;
  const c = S.cue;
  if (!c) return;
  const clip = S.clips.get(c.source);
  S.cue = null;
  S.selectedId = null;
  addPick(clip, c.inFrame / FPS, { frames: c.frames, crop: { ...c.crop }, note: c.note, fit: c.fit });
  const p = selPick();
  toast(`Picked #${p.order} · ${S.view.label} ${+clip.date.slice(8)} ${clip.time.slice(0, 5)}`, 'Undo', doUndo);
}

// Tile "Pick" button: picks the cued second, or the playhead while playing the
// whole clip, or (with nothing chosen) the clip's first second.
function pickFromCard(clip) {
  if (S.cue && S.cue.source === clip.name && isCue() && S.full !== clip.name) return pickCue();   // a cue stays set under ▶, which has its own playhead
  let t = 0;
  if (S.full === clip.name) t = shownFrame() / FPS;   // the frame on screen, not the nearest one
  cueAt(clip, t);
  pickCue();
}

// Move an existing pick of the cued clip to the cued second.
function moveToCue(id) {
  const p = S.edits.picks.find((q) => q.id === id);
  const c = S.cue;
  if (!p || !c) return;
  S.cue = null;
  S.selectedId = p.id;
  mutate('move', () => { p.inFrame = c.inFrame; p.frames = c.frames; p.crop = { ...c.crop }; setFit(p, isFit(c)); }, { reloadPreview: true });
  toast(`Moved #${p.order} to ${fmtT(p.inFrame / FPS)}`, 'Undo', doUndo);
}

function playFull(clip) {
  S.full = clip.name;
  S.playing = true;
  refresh({ reloadPreview: true });
  if (video.readyState >= 1 && previewSrc === proxyUrl(clip)) { video.currentTime = 0; play(true); }
}

function insertPick(p) {
  const picks = S.edits.picks;
  const idx = S.edits.customOrder ? picks.findIndex((q) => chronoCmp(q, p) > 0) : -1;
  if (idx < 0) picks.push(p); else picks.splice(idx, 0, p);
}

function addPick(clip, t, extra = {}) {
  const frames = extra.frames || defFrames();
  const inFrame = Math.min(Math.round(t * FPS), maxInFrame(clip, frames));
  const p = { id: 'p_' + Math.random().toString(36).slice(2, 10), source: clip.name, in: inFrame / FPS, inFrame, frames,
    crop: extra.crop || { x: 0.5, y: 0.5, zoom: 1 }, order: 0, note: extra.note || '' };
  setFit(p, extra.fit === 'fit');
  // Chosen in the same step, so the page is refreshed once and the preview keeps the video it has loaded.
  // No tag: two quick picks are two undo steps, as each one's message offers to undo that pick.
  mutate(null, () => { insertPick(p); S.selectedId = p.id; S.full = null; }, { reloadPreview: true });
}

function setIn(p, frame, tag = 'nudge') {
  const clip = clipOf(p);
  const f = Math.max(0, Math.min(Math.round(frame), maxInFrame(clip, p.frames)));
  if (f === p.inFrame) { seekPreviewToIn(); return; }
  mutate(tag, () => { p.inFrame = f; });
  seekPreviewToIn();
}

function removePick(id) {
  const p = S.edits.picks.find((q) => q.id === id);
  if (!p) return;
  const idx = S.edits.picks.indexOf(p);
  listMutate('remove', () => { S.edits.picks.splice(idx, 1); });
  const next = S.edits.picks[Math.min(idx, S.edits.picks.length - 1)];
  select(next ? next.id : null, { restart: true });
  toast('Pick removed', 'Undo', doUndo);
}

function doUndo() {
  if (!S.undo.length) return;
  dropUndoToast();
  S.redo.push(histState());
  setHist(S.undo.pop());
}
function doRedo() {
  if (!S.redo.length) return;
  dropUndoToast();
  S.undo.push(histState());
  setHist(S.redo.pop());
}
function afterHistory(previous = null) {
  if (!selPick()) S.selectedId = S.edits.picks[0]?.id || null;
  scheduleSave();
  refresh({ reloadPreview: true });
  if (!S.cull) return;
  const current = S.edits.picks.find((p) => p.id === MP.cur);
  if (current && current.source === previous?.source && current.inFrame === previous.inFrame) return;
  // A swapped draft has a new id. Stay on that day when undoing or redoing the swap.
  const sameDay = previous?.draft && S.edits.picks.find((p) => p.draft && clipOf(p).date === clipOf(previous).date);
  mpStop();
  cullSelect((current || sameDay || S.edits.picks[0])?.id || null);
}

// ------------------------------------------------------------------ saving
function scheduleSave() {
  if (!S.month || !S.edits || S.conflict) return;
  S.dirty = true;
  setSaveState('saving');
  clearTimeout(S.saveTimer);
  S.saveTimer = setTimeout(save, 250);
}
function monthConflict() {
  clearTimeout(S.saveTimer);
  S.conflict = S.dirty = true;
  setSaveState('error');
  $('#monthConflict').hidden = false;
  renderDrafts();
  syncEditorFocus();
}
$('#loadLatest').addEventListener('click', async () => {
  if (!S.conflict || S.opening) return;
  if (S.cull) closeCull();
  closePop();
  try { await openMonth(S.month, { recover: true }); }
  catch (e) { toast('Could not load the latest version. Try again. ' + e.message); }
});
async function save(force = false) {
  if (!S.dirty || S.conflict || !S.month || !S.edits) return;
  clearTimeout(S.saveTimer);
  if (S.saving || (OV.busy && force !== true)) { S.saveTimer = setTimeout(save, 200); return; }
  S.saving = true; S.dirty = false;
  const month = S.month, url = pUrl(`/api/edits/${month}`);
  const headers = { 'Content-Type': 'application/json' };
  const acknowledge = () => {
    S.uncertainWrite = null;
    if (!S.dirty) setSaveState('saved');
    if (!$('#playRenderBtn').hidden) syncRenderState(month);
  };
  try {
    // If a reply was lost, check the exact body sent, even after further typing.
    // Adopt a revision only for our own content. The next PUT still compares under lock.
    if (S.uncertainWrite) {
      const check = await api(url + '/check', { method: 'POST', headers, body: S.uncertainWrite });
      const submission = JSON.stringify({ ...editsToSave(), revision: S.revision });
      if (check.matched) S.revision = check.revision;
      if (check.matched && submission === S.uncertainWrite) return acknowledge();
      S.uncertainWrite = null;
    }
    if (!S.revision) throw new Error('Missing month revision');
    const body = S.uncertainWrite = JSON.stringify({ ...editsToSave(), revision: S.revision });
    const response = await editorFetch(url, { method: 'PUT', keepalive: new Blob([body]).size <= 60000, headers, body });
    if (response.status === 409) return monthConflict();
    if (!response.ok) throw new Error(String(response.status));
    const { revision } = await response.json();
    if (!revision) throw new Error('Missing save revision');
    S.revision = revision;
    acknowledge();
  } catch {
    setSaveState('error', { text: 'Not saved, retrying' });
    S.dirty = true;
    clearTimeout(S.saveTimer);
    S.saveTimer = setTimeout(save, 2000);
  } finally { S.saving = false; }
}
// A save can leave the month's render behind the picks (or, undone, level with them again): the dot on the play
// button and the tab's dot follow, without waiting for the month to be opened again.
// An answer counts only while nothing newer has said what the render is (S.renderGen: a later save's question, a
// render that started or finished, another month): answers can come back in any order.
async function syncRenderState(month) {
  const gen = S.renderGen = (S.renderGen || 0) + 1;
  try {
    const s = await api(pUrl(`/api/render/${month}`));
    if (gen !== S.renderGen || S.month !== month || s.state === 'rendering' || s.state === 'queued') return;
    updateRenderButtons(s);
    const m = S.months.find((x) => x.month === month);
    if (m && m.rendered !== !!s.current) { m.rendered = !!s.current; renderMonthNav(); }
  } catch { /* the next save, or opening the month, asks again */ }
}
// The edit list as saved: the shown picks plus the set-aside ones, each put back right after the nearest pick that
// preceded it when the month was opened (so a custom order keeps its place; filming order is re-sorted anyway).
function editsToSave() {
  if (!S.orphans?.length) return S.edits;
  const picks = [...S.edits.picks];
  for (const { _prev, ...p } of S.orphans) {
    let at = 0;
    for (const id of _prev || []) { const k = picks.findIndex((q) => q.id === id); if (k >= 0) { at = k + 1; break; } }
    picks.splice(at, 0, p);
  }
  return { ...S.edits, picks: picks.map((p, i) => ({ ...p, order: i + 1 })) };
}
// The save indicator, the same in the three editors (#saveState here, #lcSave, #yrSave). state: 'saving' (a spinner),
// 'saved' (a check), 'error', or '' (nothing to say). The word is a label that shows for a moment and then leaves the
// icon alone; an error keeps it. quiet: only the icon (a month that opens saved has nothing to announce).
const SAVE_WORDS = { saving: 'Saving…', saved: 'Saved', error: 'Not saved' };
function showSave(el, state, { text = SAVE_WORDS[state] || '', quiet = false } = {}) {
  clearTimeout(el._sayTimer);
  if (!el.firstChild) el.append(h('span', { class: 'ss-label' }), h('i', { class: 'ss-ic' }));
  el.dataset.state = state;
  el.title = text; el.setAttribute('aria-label', text);
  if (text) $('.ss-label', el).textContent = text;   // '' keeps the old word while the label fades
  el.classList.toggle('say', !!text && !quiet);
  if (state === 'saved') el._sayTimer = setTimeout(() => el.classList.remove('say'), 1400);
}
const setSaveState = (state, opts) => showSave($('#saveState'), state, opts);
window.addEventListener('beforeunload', (e) => {
  if (!S.dirty && !S.saving) return;
  e.preventDefault();
  // A keepalive write can finish on its own. Verification needs this page
  // to process the reply, so leave that retry scheduled in case they cancel.
  if (S.dirty && !S.uncertainWrite && !S.conflict) save();
});

