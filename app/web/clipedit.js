// Long clips editor: one source clip, trimmed, with picture fades from/to black, a title and sound fades.
// Loaded after app.js and uses its helpers ($, h, api, toast, cropRect, placeFramed, isFit, ...).
// All times are frames at 30 fps counted from the start of the source clip (see osad/longclips.py).
'use strict';

const LC = {
  open: false, visit: 0, doc: null, info: {}, renders: {}, defaults: null, cur: null, playing: false, muted: false,
  view: 'trim', dragRange: null, undo: [], redo: [], lastTag: null, lastAt: 0,
  ...editorWriteState(), modalId: null, modalProgress: false, retryTimer: null,
  syncers: [], src: null, sprite: null, tileKey: null, audio: null, titleUrl: null, titleTimer: null,
  raf: null, loadTok: 0, minLen: 20, memo: {},
};
const lcv = $('#lcVideo');
watchFitVideo(lcv, $('#lcStage'));   // the blurred background of a clip shown whole follows the picture
const lcCur = () => LC.doc?.clips.find((c) => c.id === LC.cur) || null;
const lcInfo = (c) => (c ? LC.info[c.source] : null);
const lcEnd = (c) => c.inFrame + c.frames;
const LC_MAX_FRAMES = FPS * 60 * 20;   // as MAX_FRAMES in osad/longclips.py
const lcMaxF = (c) => Math.max(1, Math.floor((lcInfo(c)?.duration || 0) * FPS + 1e-6));
const clampN = (v, lo, hi) => Math.min(hi, Math.max(lo, v));
// The full video shows a selected clip's controls in its own side panel and trims it on its own timeline (yearedit.js):
// the clips, their undo steps and the save are still this file's, but what is on screen is the full video's.
const lcHost = () => YR.open && !LC.open;
const lcFrame = () => (lcHost() ? yrClipFrame() ?? -1 : Math.floor((lcv.currentTime || 0) * FPS + 1e-3));   // the source frame under the playhead
const lcHasTitle = (c) => !!(c.title && c.title.text.trim());
const fmtSec = (f) => (f / FPS).toFixed(1);

// ------------------------------------------------------------------ load / save
// Long and Full replace entire documents. Keep the version with the live document,
// never in undo snapshots or in the render and catalog metadata refreshed by polling.
function editorWriteState() {
  return { revision: null, conflict: false, uncertainWrite: null, loadVersion: 0, loading: false,
    dragCancel: null, saveState: null, saveTimer: null, saveP: null, saving: false, dirty: false };
}
function editorRead(s, data) {
  if (!data.revision) throw new Error('Restart the editor server and reload this tab before editing.');
  if ((s.revision && s.revision !== data.revision) || s.conflict) {
    s.undo = []; s.redo = []; s.lastTag = null;
    if (s === LC) { yrDropClipSteps(); YR.inspKey = null; }
  }
  s.revision = data.revision;
}
const editorUrl = (s) => pUrl(s === LC ? '/api/longclips' : '/api/year');
const editorBody = (s) => JSON.stringify({ ...s.doc, revision: s.revision });
const editorHeaders = { 'Content-Type': 'application/json' };

function editorControls() {
  const long = LC.loading || LC.conflict, full = YR.loading || YR.conflict || long;
  for (const el of $$('#lc > .lc-body, #lc .lc-head > :not(#lcBack)')) el.inert = long;
  for (const el of $$('#yr > .yr-body, #yr .lc-head > :not(#yrBack)')) el.inert = full;
  $('#longConflict').hidden = !LC.conflict || !(LC.open || YR.open);
  $('#yearConflict').hidden = !YR.conflict || !YR.open || LC.open;
  $('#editorConflicts').inert = anyModal();
  document.body.classList.toggle('long-conflict', LC.conflict);
  document.body.classList.toggle('year-conflict', YR.conflict);
}
function editorConflict(s) {
  clearTimeout(s.saveTimer);
  s.dirty = s.conflict = true;
  s.uncertainWrite = null;
  (s === LC ? lcSaveState : yrSaveState)('error');
  LC.dragCancel?.(); YR.dragCancel?.();
  if (!$('#lcAddModal').hidden) closeModals();
  editorControls();
  if (!YR.open && !LC.open) toast('Open ' + (s === LC ? 'Long clips' : 'Full') + ' to load changes from another tab.');
}
async function editorRecover(s, button) {
  if (!s.conflict || button.disabled) return;
  button.disabled = true;
  try {
    const d = await api(editorUrl(s));
    if (s === LC) {
      lcTake(d);
      if (LC.open) lcSelect(LC.cur);
      if (YR.open && !LC.open) { yrClipHost(); yrRefresh(); }
    } else yrTake(d, false);
    s.dirty = s.conflict = false;
    (s === LC ? lcSaveState : yrSaveState)('saved');
    editorControls();
  } catch (e) { toast('Could not load the latest version. Try again. ' + e.message); }
  finally { button.disabled = false; }
}
$('#longConflict button').onclick = (e) => editorRecover(LC, e.currentTarget);
$('#yearConflict button').onclick = (e) => editorRecover(YR, e.currentTarget);

// Confirm the exact earlier submission, even if typing continued during the request.
// A check never writes. A new edit still has to compare its revision under lock.
async function editorCheck(s, take) {
  const body = s.uncertainWrite;
  const d = await api(editorUrl(s) + '/check', { method: 'POST', headers: editorHeaders, body });
  if (!d.revision) throw new Error('Missing revision');
  s.uncertainWrite = null;
  if (!d.matched) {
    if (d.revision !== s.revision) editorConflict(s);
    return false;
  }
  s.dirty = editorBody(s) !== body;
  s.revision = d.revision;
  take(d, true);
  return true;
}
async function editorWrite(s, take, status) {
  try {
    if (!s.revision) throw new Error('Missing revision');
    let pending = s.uncertainWrite;
    if (pending && await editorCheck(s, take)) pending = null;
    while (s.dirty && !s.conflict && !splitSave) {
      clearTimeout(s.saveTimer);
      s.dirty = false;
      const body = s.uncertainWrite = editorBody(s);
      let d;
      try {
        const r = await editorFetch(editorUrl(s), { method: 'PUT', headers: editorHeaders, body, keepalive: new Blob([body]).size <= 60000 });
        if (r.status === 409) {
          // After a cancelled close, the beacon can land between the check
          // and this retry. Only accept the exact earlier submission.
          if (!pending) return editorConflict(s);
          s.uncertainWrite = pending;
          pending = null;
          if (await editorCheck(s, take)) continue;
          return editorConflict(s);
        }
        if (!r.ok) throw new Error(String(r.status));
        d = await r.json();
        if (!d.revision) throw new Error('Missing revision');
      } catch (e) {
        if (await editorCheck(s, take)) continue;
        throw e;
      }
      s.uncertainWrite = null;
      s.revision = d.revision;
      take(d, true);
    }
    if (!s.conflict && !splitSave) status('saved');
  } catch {
    s.dirty = true;
    status('error');
  } finally {
    s.saving = false;
    if (s === LC) {
      lcSyncRender(); lcSyncList();
      if (lcHost()) yrRefresh();
    }
  }
}
// A split (and its undo or redo) changes both files. Finish older writes first.
// While the pair is pending neither editor may send its own snapshot or beacon.
let splitSave = null;
function scheduleSplit() {
  splitSave ??= { promise: null, uncertain: null };
  lcSchedSave();
  yrSchedSave();
}
const splitBody = () => JSON.stringify({ ...YR.doc, revision: YR.revision,
  pairedLong: { clips: LC.doc.clips, revision: LC.revision } });
function splitConflict() {
  splitSave = null;
  editorConflict(LC);
  editorConflict(YR);
}
async function writeSplit() {
  try {
    await Promise.all([LC.saveP, YR.saveP]);
    if (LC.uncertainWrite) await editorCheck(LC, lcTake);
    if (YR.uncertainWrite) await editorCheck(YR, yrTake);
    if (LC.conflict || YR.conflict) return splitConflict();
    if (!LC.revision || !YR.revision) throw new Error('Missing revision');
    for (const s of [LC, YR]) {
      s.loadVersion++;
      s.saving = s.dirty = true;
    }
    while (splitSave) {
      const body = splitSave.uncertain || splitBody();
      let d;
      if (!splitSave.uncertain) {
        splitSave.uncertain = body;
        try {
          const r = await editorFetch(editorUrl(YR), { method: 'PUT', headers: editorHeaders, body, keepalive: new Blob([body]).size <= 60000 });
          if (r.status === 409) return splitConflict();
          if (r.ok) d = await r.json();
        } catch {}   // The reply may have been lost after both files were written.
      }
      if (!d?.revision || !d.pairedLong?.revision) {
        d = await api(editorUrl(YR) + '/check', { method: 'POST', headers: editorHeaders, body });
        if (!d.matched) {
          if (d.revision !== YR.revision || d.pairedLong?.revision !== LC.revision) return splitConflict();
          splitSave.uncertain = null;
          throw new Error('Could not save split');
        }
      }
      if (!d.revision || !d.pairedLong?.revision) throw new Error('Missing revision');
      splitSave.uncertain = null;
      const current = body === splitBody();
      YR.revision = d.revision;
      LC.revision = d.pairedLong.revision;
      lcTake(d.pairedLong, true);
      yrTake(d, true);
      if (current) {
        splitSave = null;
        LC.dirty = YR.dirty = false;
        lcSaveState('saved'); yrSaveState('saved');
      }
    }
  } catch {
    LC.dirty = YR.dirty = true;
    lcSaveState('error'); yrSaveState('error');
  } finally {
    if (splitSave) splitSave.promise = null;
    LC.saving = YR.saving = false;
  }
}
function editorFlush(s, take, status) {
  if (splitSave) {
    clearTimeout(LC.saveTimer); clearTimeout(YR.saveTimer);
    return splitSave.promise ??= writeSplit();
  }
  clearTimeout(s.saveTimer);
  if (s.saving) return s.saveP;
  if (!s.dirty || !s.doc || s.conflict) return Promise.resolve();
  s.loadVersion++;
  s.saving = true; status('saving');
  s.saveP = editorWrite(s, take, status);
  return s.saveP;
}
function editorClosing(s, e) {
  if (s.dirty || s.saving || splitSave) e.preventDefault();
  if (splitSave) {
    if (s === YR && !splitSave.promise && !splitSave.uncertain && !LC.saving && !YR.saving &&
        !LC.conflict && !YR.conflict && !LC.uncertainWrite && !YR.uncertainWrite) {
      const body = splitBody();
      if (navigator.sendBeacon?.(sessionUrl(editorUrl(YR)), editorBeacon(body))) splitSave.uncertain = body;
    }
    return;
  }
  if (!s.dirty || s.conflict || s.uncertainWrite || !s.revision) return;
  const body = editorBody(s);
  // If closing is cancelled, check whether the beacon succeeded before saving again.
  if (navigator.sendBeacon?.(sessionUrl(editorUrl(s)), editorBeacon(body))) s.uncertainWrite = body;
}

function lcTake(d, keepDoc = false) {
  if (!keepDoc) { editorRead(LC, d); LC.doc = { clips: d.clips }; }
  LC.info = d.info; LC.renders = d.renders; LC.defaults = d.titleDefaults;
  $('#longCount').textContent = LC.doc.clips.length || ''; markLongClips();
}
async function lcLoad() {
  if (LC.dirty || LC.saving) return;
  const version = ++LC.loadVersion;
  const data = await api(pUrl('/api/longclips'));
  if (version === LC.loadVersion && !LC.dirty && !LC.saving) lcTake(data);
}
function lcSaveState(state) {
  LC.saveState = state;
  showSave($('#lcSave'), state);
  if (YR.open) yrSyncSave();
}
function lcSchedSave() {
  LC.dirty = true; lcSaveState('saving');
  clearTimeout(LC.saveTimer); LC.saveTimer = setTimeout(lcFlush, 500);
}
const lcFlush = () => editorFlush(LC, lcTake, lcSaveState);

// ------------------------------------------------------------------ edits, undo
function lcClamp(c) {
  if (!lcInfo(c)) return;   // source not available: leave the numbers alone
  const maxF = lcMaxF(c);
  c.inFrame = clampN(Math.round(c.inFrame), 0, maxF - 1);
  c.frames = clampN(Math.round(c.frames), 1, Math.min(LC_MAX_FRAMES, maxF - c.inFrame));
  const end = lcEnd(c);
  for (const k of ['fadeIn', 'audioFadeIn']) c[k] = clampN(Math.round(c[k] || 0), 0, c.frames);
  c.audioFadeOut = clampN(Math.round(c.audioFadeOut || 0), 0, c.frames - c.audioFadeIn);   // the two sound fades never overlap
  if (c.fadeOut) { c.fadeOut.start = clampN(Math.round(c.fadeOut.start), c.inFrame, end - 1); c.fadeOut.frames = Math.max(1, Math.round(c.fadeOut.frames)); }
  if (c.title) {
    const t = c.title;
    t.start = clampN(Math.round(t.start), c.inFrame, end - 1);
    if (t.end != null) t.end = clampN(Math.round(t.end), t.start + 1, end);
    t.fade = clampN(Math.round(t.fade), 0, 10 * FPS);
  }
}
// true when this made a new undo step (false: it went into the step before, same tag; '!' tags are one drag, however slow)
function lcSnap(tag) {
  const now = Date.now(), fresh = !(tag && tag === LC.lastTag && (tag[0] === '!' || now - LC.lastAt < 900));
  if (fresh) {
    LC.undo.push(JSON.stringify(LC.doc.clips)); if (LC.undo.length > 200) LC.undo.shift();
    LC.redo = [];
  }
  LC.lastTag = tag; LC.lastAt = now;
  return fresh;
}
function lcMut(tag, fn) {
  if (LC.conflict || (lcHost() && YR.conflict)) return;
  const c = lcCur(); if (!c) return;
  const fresh = lcSnap(tag);
  fn(c); lcClamp(c);
  if (lcHost()) yrClipEdited(fresh); else lcSync();
  lcSchedSave();
}
function lcHistory(from, to) {
  if (LC.conflict || !from.length) return;
  to.push(JSON.stringify(LC.doc.clips));
  lcReplace(JSON.parse(from.pop()));
}
function lcReplace(clips) {
  LC.doc.clips = clips;
  LC.lastTag = null;
  $('#longCount').textContent = LC.doc.clips.length || ''; markLongClips();
  const known = LC.doc.clips.every((c) => c.source in LC.info);
  lcSelect(LC.cur);
  LC.dirty = true;
  lcFlush().then(() => { if (!known) lcSelect(LC.cur); });   // the save brings back what the editor needs about a restored clip's source
}

// ------------------------------------------------------------------ open / close / select
async function lcOpen(id) {
  if (!S.project) return;   // no project open (no data folder, or no projects in it)
  endSkim(false); video.pause(); closePop();
  if (S.dirty) save();
  const visit = ++LC.visit;
  LC.open = LC.loading = true; editorControls();
  $('#lc').hidden = false;
  $('#lc').classList.toggle('over', YR.open);   // opened from the full video: it lies over it, and closing it goes back there
  if (YR.open) yrDropClipSteps();               // from here on this editor's own ⌘Z undoes the clip edits
  $('#lcBack').textContent = YR.open ? '← Full video' : '← Months';
  $('#lcBack').title = YR.open ? 'Back to the full video (Esc)' : 'Back to the months (Esc)';
  lcAudioInit();
  try { await lcLoad(); }   // a scan or a date change may have happened since
  catch (e) {
    if (visit !== LC.visit) return;
    toast('Could not load the long clips: ' + e.message); lcClose(); return;
  }
  if (visit !== LC.visit || !LC.doc) return;
  lcSelect(id || LC.cur);
  LC.loading = false; editorControls();
  cancelAnimationFrame(LC.raf); LC.raf = requestAnimationFrame(lcTick);
}
function lcClose() {
  LC.dragCancel?.();
  lcPlaySet(false);
  const saved = lcFlush();
  LC.visit++; LC.loadVersion++;
  LC.open = LC.loading = false; editorControls();
  $('#lc').hidden = true;
  cancelAnimationFrame(LC.raf);
  if (YR.open) { yrClipHost(); saved.then(() => yrRefresh()); return; }   // the full video shows the clip as it is now
  if (S.playing && target() && !S.cull) video.play().catch(() => {});
}
function lcSelect(id) {
  LC.cur = LC.doc.clips.some((c) => c.id === id) ? id : LC.doc.clips[0]?.id || null;
  lcPlaySet(false);
  lcBuild();
}
function lcBuild() {
  const c = lcCur(), info = lcInfo(c);
  $('#lcEmpty').hidden = !!c;
  $('.lc-body').classList.toggle('none', !c);
  lcRenderList();
  for (const id of ['lcName', 'lcRender']) $('#' + id).hidden = !c;
  if (!c) { lcv.pause(); lcv.removeAttribute('src'); LC.src = null; $('#lcInsp').replaceChildren(); lcSyncRender(); return; }
  lcBuildInsp();
  const msg = $('#lcMsg');
  if (!info) {
    lcv.pause(); lcv.removeAttribute('src'); LC.src = null;
    msg.hidden = false; msg.textContent = 'The source file is not available';
  } else {
    const src = proxyUrl(info);
    if (src !== LC.src) {
      LC.src = src;
      msg.hidden = false; msg.textContent = 'Preparing preview…';
      const tok = ++LC.loadTok;
      lcv.src = src;
      lcv.addEventListener('loadeddata', () => { if (tok !== LC.loadTok) return; msg.hidden = true; info.proxyReady = true; lcSeek(lcCur()?.inFrame || 0); lcLayoutStage(); }, { once: true });
    } else { if (lcv.readyState >= 2) msg.hidden = true; lcSeek(c.inFrame); }
    // filmstrip for the timeline: the 12-tile strip now, the detailed one as soon as it is ready
    LC.sprite = { url: `/api/strip/${encodeURIComponent(info.name)}`, meta: info.strip }; LC.tileKey = null;
    const dense = `/api/strip/${encodeURIComponent(info.name)}?dense=1`, img = new Image(), name = info.name;
    img.onload = () => { if (lcInfo(lcCur())?.name === name) { LC.sprite = { url: dense, meta: info.dense }; LC.tileKey = null; lcLayoutTl(); } };
    img.src = dense;
  }
  lcSync();
}
lcv.addEventListener('error', () => {
  if (!LC.src || !LC.open) return;
  $('#lcMsg').hidden = false; $('#lcMsg').textContent = 'Preview not available yet, retrying…';
  const tok = LC.loadTok;   // only retry the load that failed, not whatever is open 4 s later
  clearTimeout(LC.retryTimer);
  LC.retryTimer = setTimeout(() => { if (LC.open && tok === LC.loadTok) { LC.src = null; lcBuild(); } }, 4000);
});

function lcRenderList() {
  $('#lcItems').replaceChildren(...LC.doc.clips.map((c) => {
    const info = lcInfo(c);
    return h('button', { class: 'lc-item' + (c.id === LC.cur ? ' on' : ''), dataset: { id: c.id }, onclick: () => { if (c.id !== LC.cur) lcSelect(c.id); } },
      h('span', { class: 'th', style: info ? { '--source-aspect': info.upright_w / info.upright_h, backgroundImage: `url("/api/frame/${encodeURIComponent(c.source)}?f=${c.inFrame}")` } : {} }),
      h('span', {}, h('span', { class: 'nm' }), h('span', { class: 'mt' })));
  }));
  lcSyncList();
}
function lcSyncList() {
  if (!LC.doc) return;
  for (const el of $$('#lcItems .lc-item')) {
    const c = LC.doc.clips.find((x) => x.id === el.dataset.id); if (!c) continue;
    const info = lcInfo(c);
    $('.nm', el).textContent = c.name || 'Untitled clip';
    const mt = $('.mt', el);
    mt.textContent = info ? `${fmtSec(c.frames)} s · ${fmtDay(info.date, false)}` : 'file missing';
    mt.classList.toggle('bad', !info);
  }
}
function lcSyncRender() {
  const c = lcCur(), r = c ? LC.renders[c.id] : null, el = $('#lcRState');
  $('#lcPlayRender').hidden = !r?.exists;
  el.className = 'lc-rstate' + (r?.exists ? (r.current ? ' ok' : ' stale') : '');
  el.textContent = !r?.exists || LC.dirty ? '' : r.current ? 'Rendered ✓' : 'Changed since the last render';
}

// ------------------------------------------------------------------ sync: everything that depends on the clip's values
function lcSync() {
  const c = lcCur(); if (!c) return;
  if (document.activeElement !== $('#lcName')) $('#lcName').value = c.name;
  for (const fn of LC.syncers) fn(c);
  lcLayoutStage(); lcLayoutTl(); lcSyncTitleImg(); lcSyncList(); lcSyncRender(); lcPaint();
  $$('#lcView button').forEach((b) => b.classList.toggle('on', b.dataset.view === LC.view));
}
function lcLayoutStage() {
  const c = lcCur(), info = lcInfo(c); if (!info) return;
  const stage = $('#lcStage'), wrap = stage.parentElement;
  const w = Math.min(wrap.clientWidth, wrap.clientHeight * outputAspect());
  stage.style.width = `${w}px`; stage.style.height = `${w / outputAspect()}px`;
  placeFramed(lcv, stage, info, c);   // cropped, or the whole frame over the project's fit background
  setLabelImg($('#lcLabel'), c.label.trim().replace(/\s+/g, ' ').slice(0, 40), w * devicePixelRatio);   // as the server saves it   // the server's picture, in the project's label style
}
// The picture of a clip's title. The shape and the label's style key (it covers the font the title is drawn in) vary
// the browser cache URL; the server always uses the project's settings.
function lcTitleUrl(c) {
  const t = c.title;
  return pUrl(`/api/title.png?text=${encodeURIComponent(t.text)}&size=${t.size}&y=${t.y}&shadow=${t.shadow ? 1 : 0}&w=720`) + `&aspect=${encodeURIComponent(S.project.video.aspect)}&v=${S.project.video.labelKey}`;
}
function lcSyncTitleImg() {
  const c = lcCur(), img = $('#lcTitleImg');
  if (!c || !lcHasTitle(c)) { img.hidden = true; LC.titleUrl = null; clearTimeout(LC.titleTimer); return; }
  const url = lcTitleUrl(c);
  if (url === LC.titleUrl) return;
  LC.titleUrl = url;
  clearTimeout(LC.titleTimer);
  LC.titleTimer = setTimeout(() => { if (LC.titleUrl === url) { img.src = url; img.hidden = false; } }, img.hidden ? 0 : 200);
}
new ResizeObserver(() => { if (LC.open) { lcLayoutStage(); LC.tileKey = null; lcLayoutTl(); } }).observe($('#lcCenter'));

// What the output looks and sounds like at source frame f: picture brightness, title opacity, sound level (each 0..1).
function lcEnv(c, timeFrame) {
  // Seeks land inside a frame. Picture and title use that frame's index, audio stays continuous.
  const f = Math.floor(timeFrame + 1e-3);
  let pic = 1, ttl = 0, snd = 1;
  if (c.fadeIn > 0) pic *= clampN((f - c.inFrame) / c.fadeIn, 0, 1);
  if (c.fadeOut) pic *= 1 - clampN((f - c.fadeOut.start) / Math.max(1, c.fadeOut.frames - 1), 0, 1);
  if (lcHasTitle(c)) {
    const t = c.title, te = t.end ?? lcEnd(c);
    if (f >= t.start && f < te) {
      const fd = t.end != null ? Math.min(t.fade, (te - t.start) / 2) : t.fade;
      ttl = fd > 0 ? clampN((f - t.start) / fd, 0, 1) : 1;
      if (t.end != null && fd > 0) ttl *= clampN((te - f) / fd, 0, 1);
    }
  }
  const r = timeFrame - c.inFrame;
  if (c.audioFadeIn > 0) snd *= clampN(r / c.audioFadeIn, 0, 1);
  if (c.audioFadeOut > 0) snd *= clampN((c.frames - r) / c.audioFadeOut, 0, 1);
  return { pic, ttl, snd };
}

// ------------------------------------------------------------------ playback
function lcAudioInit() {
  if (LC.audio) { if (LC.audio.ctx.state !== 'running') LC.audio.ctx.resume().catch(() => {}); return; }
  try {
    const ctx = new (window.AudioContext || /** @type {AudioWindow} */ (window).webkitAudioContext)();
    const g = ctx.createGain(), lim = ctx.createDynamicsCompressor();
    lim.threshold.value = -1; lim.knee.value = 0; lim.ratio.value = 20; lim.attack.value = 0.002; lim.release.value = 0.12;
    ctx.createMediaElementSource(lcv).connect(g); g.connect(lim); lim.connect(ctx.destination);
    LC.audio = { ctx, g };
  } catch (e) { console.warn('Web Audio unavailable: the long clip preview plays without gain above 0 dB', e); }
}
['pointerdown', 'keydown'].forEach((ev) => document.addEventListener(ev, () => { if (LC.audio && LC.audio.ctx.state === 'suspended') LC.audio.ctx.resume().catch(() => {}); }, true));
function lcSeek(frame) {
  const c = lcCur(), info = lcInfo(c); if (!info) return;
  if (lcv.readyState >= 1) lcv.currentTime = clampN((frame + 0.5) / FPS, 0, Math.max(0, info.duration - 0.5 / FPS));
}
function lcPlaySet(on) {
  const c = lcCur();
  LC.playing = !!(on && c && lcInfo(c));
  $('#lcPlay').textContent = LC.playing ? '❚❚' : '▶';
  if (!LC.playing) { lcv.pause(); return; }
  const f = lcFrame();
  if (f < c.inFrame || f >= lcEnd(c) - 1) lcSeek(c.inFrame);
  lcv.play().catch(() => {});
}
function lcStep(df) { const c = lcCur(); if (!c) return; lcPlaySet(false); lcSeek(clampN(lcFrame() + df, 0, lcMaxF(c) - 1)); }
function lcTick() {
  if (!LC.open) return;
  lcPaint();
  LC.raf = requestAnimationFrame(lcTick);
}
// the picture, title, sound level and playhead for the frame the video is on
function lcPaint() {
  const c = lcCur();
  if (c && lcInfo(c)) {
    let f = (lcv.currentTime || 0) * FPS;
    const end = lcEnd(c);
    if (LC.playing && (f >= end - 0.5 || lcv.ended)) { lcPlaySet(false); lcSeek(end - 1); f = end - 0.5; }
    const e = lcEnv(c, f);
    $('#lcBlack').style.opacity = (1 - e.pic).toFixed(3);
    $('#lcTitleImg').style.opacity = e.ttl.toFixed(3);
    const lin = Math.pow(10, (c.gain || 0) / 20) * e.snd;
    if (LC.audio) LC.audio.g.gain.value = lin; else lcv.volume = Math.min(1, lin);
    const [a, b] = lcRange(c), pc = ((f - a) / (b - a)) * 100, ph = $('#lcPlayhead');
    ph.hidden = pc < 0 || pc > 100; ph.style.left = `${pc}%`;
    $('#lcTime').innerHTML = `<b>${fmtSec(clampN(f - c.inFrame, 0, c.frames))}</b> / ${fmtSec(c.frames)} s`;
  }
}

// ------------------------------------------------------------------ timeline
function lcRange(c) {
  if (LC.dragRange) return LC.dragRange;
  const maxF = lcMaxF(c);
  if (LC.view === 'all') return [0, maxF];
  const pad = Math.max(15, c.frames * 0.06);
  return [Math.max(0, c.inFrame - pad), Math.min(maxF, lcEnd(c) + pad)];
}
function lcLayoutTl() {
  const c = lcCur(), info = lcInfo(c); if (!info) return;
  const [a, b] = lcRange(c), end = lcEnd(c);
  const pc = (f) => clampN(((f - a) / (b - a)) * 100, 0, 100);
  const span = (el, f0, f1, show = true) => { const l = pc(f0), r = pc(f1); el.hidden = !show || r - l <= 0; el.style.left = `${l}%`; el.style.width = `${r - l}%`; };
  const at = (el, f, show = true) => { const p = ((f - a) / (b - a)) * 100; el.hidden = !show || p < -0.5 || p > 100.5; el.style.left = `${p}%`; };
  span($('#lcDimL'), a, c.inFrame); span($('#lcDimR'), end, b);
  at($('#lcTrimL'), c.inFrame); at($('#lcTrimR'), end);
  span($('#lcBarPic'), c.inFrame, end);
  span($('#lcBarFin'), c.inFrame, c.inFrame + c.fadeIn, c.fadeIn > 0);
  const fo = c.fadeOut, bf = $('#lcBarFout');
  if (fo) {
    const fe = Math.min(fo.start + fo.frames, end);
    span(bf, fo.start, fe);
    bf.style.background = `linear-gradient(90deg, rgba(0,0,0,0), rgba(0,0,0,${((fe - fo.start) / fo.frames).toFixed(3)}))`;
    span($('#lcBarBlk'), fo.start + fo.frames, end, fo.start + fo.frames < end);
  } else { bf.hidden = true; $('#lcBarBlk').hidden = true; }
  const t = c.title, bt = $('#lcBarTtl');
  if (lcHasTitle(c)) {
    const te = t.end ?? end;
    span(bt, t.start, te);
    bt.style.setProperty('--fin', `${clampN((t.fade / Math.max(1, te - t.start)) * 100, 0, 100)}%`);
    $('span', bt).textContent = t.text.replace(/\n/g, ' ');
  } else bt.hidden = true;
  const bs = $('#lcBarSnd');
  span(bs, c.inFrame, end);
  // the wedge is drawn on the visible part of the bar; with the whole clip in view that is the whole clip
  bs.style.setProperty('--ain', `${(c.audioFadeIn / c.frames) * 100}%`); bs.style.setProperty('--aout', `${(c.audioFadeOut / c.frames) * 100}%`);
  at($('#lcKnobAin'), c.inFrame + c.audioFadeIn); at($('#lcKnobAout'), end - c.audioFadeOut);
  $('#lcTlInfo').textContent = `${fmtSec(c.frames)} s kept of ${info.duration.toFixed(1)} s · from ${fmtSec(c.inFrame)} s to ${fmtSec(end)} s of the source`;
  lcLayoutTiles(c, a, b);
}
function lcLayoutTiles(c, a, b) {
  const box = $('#lcTiles'), sp = LC.sprite, W = box.clientWidth, H = box.clientHeight;
  if (!sp || !W) return;
  const key = `${W}|${a}|${b}|${sp.url}`;
  if (key === LC.tileKey) return;
  LC.tileKey = key;
  box.replaceChildren(...lcTileKids(sp, a, b, W, H));
}
// A filmstrip W x H pixels showing source frames a to b, cut from a strip picture (sp: {url, meta: {times, tileW, tileH}})
function lcTileKids(sp, a, b, W, H) {
  const { times, tileW, tileH } = sp.meta, n = times.length;
  const K = clampN(Math.round(W / Math.max(34, (H * tileW) / tileH)), 4, 60), slotW = W / K;
  const s = Math.max(slotW / tileW, H / tileH), sw = tileW * s, sh = tileH * s;
  const kids = [];
  for (let i = 0; i < K; i++) {
    const tc = (a + ((i + 0.5) / K) * (b - a)) / FPS;
    let idx = 0, best = Infinity;
    for (let j = 0; j < n; j++) { const d = Math.abs(times[j] - tc); if (d < best) { best = d; idx = j; } }
    kids.push(h('i', { style: { backgroundImage: `url("${sp.url}")`, backgroundSize: `${n * sw}px ${sh}px`,
      backgroundPosition: `${-(idx * sw + (sw - slotW) / 2)}px ${-(sh - H) / 2}px` } }));
  }
  return kids;
}

// drag something on the timeline: move(clip, valuesAtStart, frames dragged)
function lcDragger(el, start, move, after) {
  el.addEventListener('pointerdown', (e) => {
    const c = lcCur(); if (!c || !lcInfo(c) || e.button) return;
    e.preventDefault(); e.stopPropagation();
    el.setPointerCapture(e.pointerId);
    const [a, b] = LC.dragRange = lcRange(c);
    const fpp = (b - a) / ($('#lcLanes').clientWidth || 1), st = start(c), x0 = e.clientX, tag = '!drag' + Date.now(), base = JSON.stringify(c);
    lcPlaySet(false);
    // every move starts again from the clip as it was at pointerdown: dragging over a fade or the title and back leaves them alone
    const mv = (ev) => {
      if (!LC.open || lcCur() !== c) return up();
      const df = Math.round((ev.clientX - x0) * fpp);
      lcMut(tag, (cc) => { Object.assign(cc, JSON.parse(base)); move(cc, st, df); });
      if (after) after(lcCur());
    };
    const up = () => { LC.dragCancel = null; el.removeEventListener('pointermove', mv); el.removeEventListener('pointerup', up); el.removeEventListener('pointercancel', up); LC.dragRange = null; LC.tileKey = null; lcSync(); };
    LC.dragCancel = up;
    el.addEventListener('pointermove', mv); el.addEventListener('pointerup', up); el.addEventListener('pointercancel', up);
  });
}
lcDragger($('#lcTrimL'), (c) => ({ end: lcEnd(c), v: c.inFrame }),
  (c, st, df) => { c.inFrame = clampN(st.v + df, 0, st.end - 1); c.frames = st.end - c.inFrame; }, (c) => lcSeek(c.inFrame));
lcDragger($('#lcTrimR'), (c) => ({ v: lcEnd(c) }),
  (c, st, df) => { c.frames = clampN(st.v + df - c.inFrame, 1, lcMaxF(c) - c.inFrame); }, (c) => lcSeek(lcEnd(c) - 1));
lcDragger($('#lcBarFout'), (c) => ({ v: c.fadeOut.start }), (c, st, df) => { c.fadeOut.start = st.v + df; });
lcDragger($('.lc-grip', $('#lcBarFout')), (c) => ({ v: Math.min(c.fadeOut.frames, lcEnd(c) - c.fadeOut.start) }), (c, st, df) => { c.fadeOut.frames = Math.max(1, st.v + df); });
lcDragger($('.lc-grip', $('#lcBarFin')), (c) => ({ v: c.fadeIn }), (c, st, df) => { c.fadeIn = Math.max(0, st.v + df); });
lcDragger($('#lcBarTtl'), (c) => ({ v: c.title.start, e: c.title.end }),
  (c, st, df) => { const d = clampN(df, c.inFrame - st.v, st.e != null ? Math.max(0, lcEnd(c) - st.e) : Infinity); c.title.start = st.v + d; if (st.e != null) c.title.end = st.e + d; });
lcDragger($('.lc-grip', $('#lcBarTtl')), (c) => ({ e: c.title.end ?? lcEnd(c) }),
  (c, st, df) => { const e = st.e + df; c.title.end = e >= lcEnd(c) ? null : Math.max(c.title.start + 1, e); });
lcDragger($('#lcKnobAin'), (c) => ({ v: c.audioFadeIn }), (c, st, df) => { c.audioFadeIn = Math.max(0, st.v + df); });
lcDragger($('#lcKnobAout'), (c) => ({ v: c.audioFadeOut }), (c, st, df) => { c.audioFadeOut = Math.max(0, st.v - df); });

// click or drag on the filmstrip: move the playhead
(function lcScrub() {
  const lane = $('#lcStrip');
  let on = false;
  const to = (e) => {
    const c = lcCur(); if (!c || !lcInfo(c)) return;
    const r = lane.getBoundingClientRect(), [a, b] = lcRange(c);
    lcSeek(clampN(Math.round(a + ((e.clientX - r.left) / r.width) * (b - a)), 0, lcMaxF(c) - 1));
  };
  lane.addEventListener('pointerdown', (e) => { if (e.button) return; on = true; lane.setPointerCapture(e.pointerId); lcPlaySet(false); to(e); });
  lane.addEventListener('pointermove', (e) => { if (on) to(e); });
  const end = () => { on = false; };
  lane.addEventListener('pointerup', end); lane.addEventListener('pointercancel', end);
})();

// drag the picture to reframe, scroll to zoom
(function lcReframe() {
  const stage = $('#lcStage');
  let st = null;
  stage.addEventListener('pointerdown', (e) => {
    const c = lcCur(), info = lcInfo(c); if (!info || e.button || isFit(c)) return;   // shown whole: nothing to reframe
    const r = cropRect(info, c.crop);
    LC.dragCancel = end;
    stage.setPointerCapture(e.pointerId); stage.classList.add('dragging');
    st = { clip: c, x: e.clientX, y: e.clientY, cx: c.crop.x, cy: c.crop.y, sc: stage.clientWidth / r.w, r, tag: '!reframe' + Date.now() };
  });
  stage.addEventListener('pointermove', (e) => {
    if (!st) return;
    if (!LC.open || lcCur() !== st.clip) return end();
    const dx = (e.clientX - st.x) / st.sc, dy = (e.clientY - st.y) / st.sc;
    lcMut(st.tag, (c) => {
      if (st.r.freeX >= 1) c.crop.x = +clampN(st.cx - dx / st.r.freeX, 0, 1).toFixed(4);
      if (st.r.freeY >= 1) c.crop.y = +clampN(st.cy - dy / st.r.freeY, 0, 1).toFixed(4);
    });
  });
  const end = () => { LC.dragCancel = null; st = null; stage.classList.remove('dragging'); };
  stage.addEventListener('pointerup', end); stage.addEventListener('pointercancel', end);
  stage.addEventListener('wheel', (e) => { if (!lcCur()) return; e.preventDefault(); if (isFit(lcCur())) return; lcMut('zoom', (c) => { c.crop.zoom = +clampN(c.crop.zoom * (e.deltaY < 0 ? 1.03 : 1 / 1.03), 1, 3).toFixed(3); }); }, { passive: false });
})();

// ------------------------------------------------------------------ inspector
function lcRow(label, ...kids) { return h('div', { class: 'lc-row' }, h('label', {}, label), kids); }
function lcNum(label, get, set, o = {}) {   // a number box, in seconds unless o.unit says otherwise
  const inp = h('input', { type: 'number', step: o.step ?? 0.1, min: o.min ?? 0 });
  // on change (Enter, leaving the box, the arrows), never per keystroke: "2" on the way to "25" must not trim the clip to 2 s
  inp.addEventListener('change', () => { const v = parseFloat(inp.value); if (Number.isFinite(v)) lcMut(null, (c) => set(c, v)); else lcSync(); });
  inp.addEventListener('keydown', enterBlurs);
  inp.addEventListener('blur', () => lcSync());
  LC.syncers.push((c) => { if (document.activeElement !== inp) { const v = get(c); inp.value = v == null ? '' : +v.toFixed(2); } });
  return lcRow(label, inp, h('span', { class: 'unit' }, o.unit ?? 's'), o.extra);
}
function lcSlider(label, get, set, o) {
  const inp = h('input', { type: 'range', min: o.min, max: o.max, step: o.step }), val = h('span', { class: 'val' });
  inp.addEventListener('input', () => lcMut('sl-' + label, (c) => set(c, +inp.value)));
  LC.syncers.push((c) => { const v = get(c); inp.value = v; val.textContent = o.fmt(v); });
  return lcRow(label, inp, val, o.extra);
}
function lcToggle(text, get, set) {
  const cb = h('input', { type: 'checkbox' });
  cb.addEventListener('change', () => lcMut(null, (c) => set(c, cb.checked)));
  LC.syncers.push((c) => { cb.checked = !!get(c); });
  return h('label', { class: 'toggle' }, cb, h('span', { class: 'sw' }), text);
}
function lcGroup(on, ...kids) {   // rows that only apply while something is switched on
  const el = h('div', {}, kids);
  LC.syncers.push((c) => el.classList.toggle('lc-off', !on(c)));
  return el;
}
const lcSecEl = (title, toggle, ...kids) => h('section', { class: 'lc-sec' }, h('h4', {}, title, toggle), kids);
const lcHere = (c) => { const f = lcFrame(); return f > c.inFrame && f < lcEnd(c) - 1 ? f : null; };   // the playhead, when it is inside the clip
function lcNewFade(c, at) { const start = at ?? lcHere(c) ?? Math.round(c.inFrame + c.frames / 2); return LC.memo.fade?.[c.id] && at == null ? LC.memo.fade[c.id] : { start, frames: Math.max(1, lcEnd(c) - start) }; }
function lcNewTitle(c, at) {
  const d = LC.defaults, keep = LC.memo.title?.[c.id];
  if (keep && at == null) return keep;
  return { text: keep?.text || d.text, start: at ?? lcHere(c) ?? Math.round(c.inFrame + c.frames / 4), end: null, fade: keep?.fade ?? d.fade, size: keep?.size ?? d.size, y: keep?.y ?? d.y, shadow: keep?.shadow ?? d.shadow };
}
// `host`: built into the full video's side panel instead (its name is a row there, the picture is not dragged, and a
// clip is removed in this editor only)
function lcBuildInsp(box = $('#lcInsp'), host = false) {
  LC.syncers = [];
  const c0 = lcCur(), info = lcInfo(c0);
  const btn = (text, title, fn) => h('button', { class: 'btn small ghost', title, onclick: fn }, text);
  const text = h('textarea', { rows: 2, maxlength: 240, spellcheck: 'false', placeholder: 'Title text' });
  text.addEventListener('input', () => lcMut('title-text', (c) => { if (c.title) c.title.text = text.value; }));
  LC.syncers.push((c) => { if (document.activeElement !== text) text.value = c.title?.text ?? ''; });
  const label = h('input', { type: 'text', maxlength: 40, spellcheck: 'false', placeholder: 'None', list: 'lcLabelNames', 'aria-label': 'Label' });
  const labelNames = h('datalist', { id: 'lcLabelNames' }, MONTH_NAMES.map((m) => h('option', { value: m.slice(0, 3) })));
  label.addEventListener('input', () => lcMut('label-text', (c) => { c.label = label.value; }));
  LC.syncers.push((c) => { if (document.activeElement !== label) label.value = c.label; });
  const setIn = (c, v) => { const end = lcEnd(c); c.inFrame = clampN(Math.round(v * FPS), 0, end - 1); c.frames = end - c.inFrame; };
  let name = null;
  if (host) {
    name = h('input', { type: 'text', class: 'lc-name', maxlength: 80, spellcheck: 'false', autocomplete: 'off', placeholder: 'Name this clip', 'aria-label': 'Name' });
    name.addEventListener('input', () => lcMut('name', (c) => { c.name = name.value; }));
    name.addEventListener('keydown', enterBlurs);
    LC.syncers.push((c) => { if (document.activeElement !== name) name.value = c.name; });
  }
  const here = (text, title, fn) => h('button', { class: 'btn small ghost', title, onclick: fn }, text);
  box.replaceChildren(...[
    host ? lcRow('Name', name) : null,
    lcSecEl('Trim', null,
      lcNum('Starts at', (c) => c.inFrame / FPS, setIn),
      lcNum('Ends at', (c) => lcEnd(c) / FPS, (c, v) => { c.frames = Math.max(1, Math.round(v * FPS) - c.inFrame); }),
      lcNum('Length', (c) => c.frames / FPS, (c, v) => { c.frames = Math.max(1, Math.round(v * FPS)); }),
      host ? h('div', { class: 'lc-row yr-here' }, here('Start here', 'Cut off everything before the playhead (I)', () => yrClipTrimHere('in')), here('End here', 'Cut off everything after the playhead (O)', () => yrClipTrimHere('out')),
        here('Split here', 'Cut the clip in two at the playhead (S)', () => yrSplit())) : null,
      h('div', { class: 'lc-note' }, host ? 'On the Video lane, drag an edge of the clip to trim it. ' : '', info ? `Source: ${info.name} · ${info.duration.toFixed(1)} s · ${fmtDay(info.date)}. The file itself is never changed.`
        + (info.outside ? ` It is not in a library folder: it is used where it is, in ${info.folder}, and only in the full video.` : '') : `Source: ${c0.source} (not available)`)),
    lcSecEl('Framing', null,
      h('div', { class: 'lc-row' }, lcToggle('Whole frame', (c) => isFit(c), (c, on) => setFit(c, on))),
      canSmooth(info) ? h('div', { class: 'lc-row' }, lcToggle('Smooth Live Photo', (c) => isSmooth(c, info), (c, on) => setSmooth(c, on))) : null,
      lcGroup((c) => !isFit(c),
        lcSlider('Zoom', (c) => c.crop.zoom, (c, v) => { c.crop.zoom = v; }, { min: 1, max: 3, step: 0.01, fmt: (v) => v.toFixed(2) + '×',
          extra: btn('Center', 'Center the picture', () => lcMut(null, (c) => { c.crop.x = 0.5; c.crop.y = 0.5; })) }),
        h('div', { class: 'lc-note' }, host ? 'To move the picture inside the frame, open the close-up and drag it there.' : `Drag the picture to move it inside the ${S.project.video.aspect} frame.`)),
      h('div', { class: 'lc-note' }, 'Whole frame shows the picture uncropped, scaled to fit inside the video. What fills the rest is in Settings → Rendering.')),
    lcSecEl('Picture', null,
      lcNum('Fade in', (c) => c.fadeIn / FPS, (c, v) => { c.fadeIn = Math.round(v * FPS); }, { extra: h('span', { class: 'unit' }, 'from black') }),
      h('div', { class: 'lc-row' }, lcToggle('Fade to black', (c) => c.fadeOut, (c, on) => { if (on) c.fadeOut = lcNewFade(c); else { (LC.memo.fade ??= {})[c.id] = c.fadeOut; c.fadeOut = null; } })),
      lcGroup((c) => c.fadeOut,
        lcNum('Starts', (c) => (c.fadeOut ? (c.fadeOut.start - c.inFrame) / FPS : null), (c, v) => { if (c.fadeOut) c.fadeOut.start = c.inFrame + Math.round(v * FPS); }, { extra: h('span', { class: 'unit' }, 'into the clip') }),
        lcNum('Lasts', (c) => (c.fadeOut ? c.fadeOut.frames / FPS : null), (c, v) => { if (c.fadeOut) c.fadeOut.frames = Math.max(1, Math.round(v * FPS)); },
          { extra: btn('To the end', 'Reach full black exactly at the end of the clip', () => lcMut(null, (c) => { if (c.fadeOut) c.fadeOut.frames = Math.max(1, lcEnd(c) - c.fadeOut.start); })) }),
        h('div', { class: 'lc-note' }, 'The picture stays black after the fade. The sound keeps playing: it has its own fades below.'))),
    lcSecEl('Title', lcToggle('', (c) => c.title, (c, on) => { if (on) c.title = lcNewTitle(c); else { (LC.memo.title ??= {})[c.id] = c.title; c.title = null; } }),
      lcGroup((c) => c.title,
        text,
        lcNum('Appears', (c) => (c.title ? (c.title.start - c.inFrame) / FPS : null), (c, v) => { if (c.title) lcMoveTitle(c, c.inFrame + Math.round(v * FPS)); }, { extra: h('span', { class: 'unit' }, 'into the clip') }),
        lcNum('Fades in over', (c) => (c.title ? c.title.fade / FPS : null), (c, v) => { if (c.title) c.title.fade = Math.round(v * FPS); }),
        h('div', { class: 'lc-row' }, lcToggle('Stays until the end', (c) => c.title && c.title.end == null, (c, on) => { if (c.title) c.title.end = on ? null : Math.min(lcEnd(c), c.title.start + 4 * FPS); })),
        lcGroup((c) => c.title && c.title.end != null,
          lcNum('Disappears', (c) => (c.title?.end != null ? (c.title.end - c.inFrame) / FPS : null), (c, v) => { if (c.title) c.title.end = c.inFrame + Math.round(v * FPS); }, { extra: h('span', { class: 'unit' }, 'into the clip') })),
        lcSlider('Size', (c) => c.title?.size ?? LC.defaults.size, (c, v) => { if (c.title) c.title.size = v; }, { min: 80, max: 520, step: 2, fmt: (v) => String(v) }),
        lcSlider('Height', (c) => 1 - (c.title?.y ?? LC.defaults.y), (c, v) => { if (c.title) c.title.y = +(1 - v).toFixed(4); }, { min: 0.05, max: 0.95, step: 0.005, fmt: (v) => Math.round(v * 100) + '%' }),
        h('div', { class: 'lc-row' }, lcToggle('Soft shadow', (c) => c.title?.shadow, (c, on) => { if (c.title) c.title.shadow = on; })))),
    lcSecEl('Sound', null,
      lcSlider('Volume', (c) => c.gain, (c, v) => { c.gain = v; }, { min: -24, max: 24, step: 0.5, fmt: (v) => fmtDb(v),
        extra: btn('0 dB', 'Back to the original level', () => lcMut(null, (c) => { c.gain = 0; })) }),
      lcNum('Fade in', (c) => c.audioFadeIn / FPS, (c, v) => { c.audioFadeIn = Math.round(v * FPS); }),
      lcNum('Fade out', (c) => c.audioFadeOut / FPS, (c, v) => { c.audioFadeOut = Math.round(v * FPS); }, { extra: h('span', { class: 'unit' }, 'at the end') })),
    lcSecEl('Label', null, lcRow('Text', label, labelNames), h('div', { class: 'lc-note' }, 'A month name or any short text in the corner, drawn like the label on the one-second clips (Settings → Label). It fades with the picture.')),
    host ? null : lcSecEl('This clip', null, h('button', { class: 'btn danger small', onclick: lcRemove }, 'Remove this long clip'),
      h('div', { class: 'lc-note' }, 'Only removes it from this list (⌘Z brings it back). The source file and any rendered file stay.')),
  ].filter(Boolean));
}

// ------------------------------------------------------------------ actions
function lcSetIn() {
  const f = lcFrame(), c0 = lcCur(); if (!c0) return;
  if (f >= lcEnd(c0) - 1) { toast('The playhead is at or after the end of the clip. Move the end first.'); return; }
  lcMut(null, (c) => { const end = lcEnd(c); c.inFrame = clampN(f, 0, end - 1); c.frames = end - c.inFrame; });
}
function lcSetOut() {
  const f = lcFrame(), c0 = lcCur(); if (!c0) return;
  if (f <= c0.inFrame) { toast('The playhead is at or before the start of the clip. Move the start first.'); return; }
  lcMut(null, (c) => { c.frames = Math.max(1, f + 1 - c.inFrame); });
}
function lcSetFade() { const f = lcFrame(); lcMut(null, (c) => { if (c.fadeOut) c.fadeOut.start = f; else c.fadeOut = lcNewFade(c, clampN(f, c.inFrame, lcEnd(c) - 1)); }); }
// move the title to start at frame f; one with an end keeps its length (and so stops where it would pass either end of the clip)
function lcMoveTitle(c, f) {
  const t = c.title;
  const d = clampN(f - t.start, c.inFrame - t.start, t.end != null ? Math.max(0, lcEnd(c) - t.end) : lcEnd(c) - 1 - t.start);
  t.start += d; if (t.end != null) t.end += d;
}
function lcSetTitle() { const f = lcFrame(); lcMut(null, (c) => { if (c.title) lcMoveTitle(c, f); else c.title = lcNewTitle(c, clampN(f, c.inFrame, lcEnd(c) - 1)); }); }
function lcRemove() {
  const c = lcCur(); if (!c) return;
  lcSnap(null);
  LC.doc.clips = LC.doc.clips.filter((x) => x.id !== c.id);
  $('#longCount').textContent = LC.doc.clips.length || ''; markLongClips();
  lcSchedSave(); lcSelect(null);
  toast(`Removed “${c.name || 'Untitled clip'}”`, 'Undo', () => lcHistory(LC.undo, LC.redo));
}
// a new long clip of the whole source clip, saved. Named after its day, or as `title` says.
async function lcNewClip(name, date, duration, title) {
  if (!LC.doc) await lcLoad();
  if (LC.conflict) return null;
  lcSnap(null);
  const c = { id: 'lc_' + Math.random().toString(36).slice(2, 10), name: (title || (date ? fmtDay(date) : '')).slice(0, 80), source: name, inFrame: 0,
    frames: clampN(Math.floor(duration * FPS + 1e-6), 1, LC_MAX_FRAMES), crop: { x: 0.5, y: 0.5, zoom: 1 }, gain: 0, label: '',
    fadeIn: 0, fadeOut: null, audioFadeIn: 0, audioFadeOut: 0, title: null };
  LC.doc.clips.push(c);
  $('#longCount').textContent = LC.doc.clips.length; markLongClips();
  LC.dirty = true;
  await lcFlush();     // the reply says what the editor needs about the source clip
  lcClamp(c);
  return c;
}
async function lcAddSource(name, date, duration, title) {
  $('#lcAddModal').hidden = true;
  const c = await lcNewClip(name, date, duration, title);
  if (!c) return;
  if (YR.open && !LC.open) { yrClipsAdded([c]); return; }   // chosen from the full video: it goes to its Clips, and the full video stays
  if (LC.open) lcSelect(c.id); else lcOpen(c.id);
}
// The native file picker: videos from anywhere on this computer, catalogued where they are (convert.py makes a copy to read when macOS cannot play one).
// Gives [{name (the clip's id), file, date, duration, outside}]; says itself what went wrong.
async function lcPickVideos() {
  let r;
  try { r = await api('/api/videos/choose', { method: 'POST' }); } catch (e) { toast('Could not open the file picker: ' + e.message); return []; }
  if (r.status !== 'ok') { if (r.status !== 'cancelled') toast(r.error || 'The file picker is not available'); return []; }
  if (r.failed.length) toast(r.failed.map((f) => f.error).join(' · ').slice(0, 300), null, null, 9000);
  return r.found;
}
async function lcAddFile() {
  const found = await lcPickVideos();
  if (!found.length) return;
  $('#lcAddModal').hidden = true;
  const made = [];
  for (const v of found) made.push(await lcNewClip(v.name, v.date, v.duration, v.outside ? v.file.replace(/\.[^.]+$/, '') : null));
  if (LC.conflict) return;
  if (YR.open && !LC.open) { yrClipsAdded(made); return; }
  if (LC.open) lcSelect(made.at(-1).id); else lcOpen(made.at(-1).id);
}
// from a clip's ✂ button in a month: its long clip if it has one, else a new one
async function lcOpenSource(clip) {
  if (LC.conflict) return lcOpen();
  try { await lcLoad(); } catch (e) { toast('Could not load the long clips: ' + e.message); return; }
  if (!LC.doc) return;
  const ex = LC.doc.clips.find((c) => c.source === clip.name);
  if (ex) lcOpen(ex.id); else lcAddSource(clip.name, clip.wallDate || clip.date, clip.duration);
}
async function lcOpenAdd() {
  lcPlaySet(false);
  $('#lcAddModal').hidden = false;
  $$('#lcMin button').forEach((b) => b.classList.toggle('on', +b.dataset.min === LC.minLen));
  const box = $('#lcCands');
  box.replaceChildren(h('div', { class: 'lc-note' }, 'Loading…'));
  let d;
  try { d = await api(pUrl(`/api/longclips/candidates?min=${LC.minLen}`)); } catch (e) { box.replaceChildren(h('div', { class: 'lc-note' }, 'Could not load: ' + e.message)); return; }
  $('#lcAddN').textContent = plural(d.clips.length, 'clip');
  box.replaceChildren(...d.clips.map((k) => h('button', { class: 'lc-cand', title: k.name, onclick: () => lcAddSource(k.name, k.date, k.duration) },
    h('span', { class: 'th' }, h('img', { loading: 'lazy', alt: '', src: `/api/frame/${encodeURIComponent(k.name)}?f=30` })),
    h('span', { class: 'cm' }, h('b', {}, fmtDay(k.date)), `${k.time.slice(0, 5)} · ${k.duration >= 60 ? fmtClock(k.duration).replace(/\.\d$/, '') : k.duration.toFixed(1) + ' s'}`,
      k.outside ? h('i', { title: 'Not in a library folder: it was brought in as a file, and is used where it is' }, 'not in the library') : null))));
  if (!d.clips.length) box.replaceChildren(h('div', { class: 'lc-note' }, 'No clips this long in the library folders.'));
}

// ------------------------------------------------------------------ render
let lcRenderTimer = null;
async function lcRender() {
  const c = lcCur(); if (!c) return;
  if (!lcInfo(c)) { toast('The source file is not available'); return; }
  lcPlaySet(false);
  const visit = LC.visit;
  await lcFlush();
  if (visit !== LC.visit || lcCur() !== c) return;
  if (LC.dirty || LC.saving) { toast('Cannot render: the clip could not be saved. Try again.'); return; }
  lcRenderModal(c, true);
  try { await api(pUrl(`/api/longclips/${c.id}/render`), { method: 'POST' }); } catch (e) { showRenderError(String(e)); return; }
  lcPollRender(c.id);
}
function lcRenderModal(c, progress) {
  LC.modalId = c.id; LC.modalProgress = progress;
  $('#renderModal').hidden = false;
  $('#rmTitle').textContent = c.name || 'Long clip';
  $('#rmProgress').hidden = !progress;
  $('#renderVideo').hidden = progress;
  $('#rmFoot').textContent = '';
  $('#rmBar').style.width = '0%';
  $('#rmMsg').className = 'rm-msg'; $('#rmMsg').textContent = 'Starting…';
}
async function lcPollRender(id) {
  clearTimeout(lcRenderTimer);
  let s;
  const mine = () => LC.modalId === id && LC.modalProgress && !$('#renderModal').hidden;   // the dialog still shows this clip's progress
  try { s = await api(pUrl(`/api/longclips/${id}/render`)); } catch (e) { if (mine()) showRenderError(String(e)); return; }
  if (s.state === 'rendering' || s.state === 'queued') {
    lcRenderTimer = setTimeout(() => lcPollRender(id), 700);
    if (!mine()) return;
    $('#rmBar').style.width = `${Math.round(100 * (s.progress || 0))}%`;
    const left = s.progress > 0.03 ? ` · about ${Math.max(1, Math.round((s.elapsed * (1 - s.progress)) / s.progress / 5) * 5)} s left` : '';
    $('#rmMsg').textContent = `${s.message || 'Rendering'} · ${Math.round(100 * (s.progress || 0))}% · ${Math.round(s.elapsed)} s${left}`;
  } else if (s.state === 'done') {
    LC.renders[id] = s.render; lcSyncRender();
    if (mine()) lcShowRender(id, `${s.message} in ${Math.round(s.elapsed)} s`);
    else toast(`Rendered “${LC.doc.clips.find((c) => c.id === id)?.name || 'long clip'}”`);
  } else if (s.state === 'error') { if (mine()) showRenderError(s.message); else toast('A long clip render failed: ' + String(s.message).slice(0, 120)); }
}
function lcShowRender(id, note) {
  LC.modalId = id; LC.modalProgress = false;
  lcPlaySet(false);
  $('#rmProgress').hidden = true;
  const rv = $('#renderVideo'); rv.hidden = false;
  rv.src = pUrl(`/renders/clips/${id}.mp4?t=${Date.now()}`);
  rv.play().catch(() => {});
  $('#rmFoot').textContent = (note ? note + ' · ' : '') + `${S.project.rendersFolder}/clips/${id}.mp4`;
}

// ------------------------------------------------------------------ wiring
$('#longBtn').addEventListener('click', () => lcOpen());
$('#lcBack').addEventListener('click', lcClose);
$('#lcAdd').addEventListener('click', lcOpenAdd);
$('#lcAdd2').addEventListener('click', lcOpenAdd);
$('#lcAddFile').addEventListener('click', lcAddFile);
$('#lcMin').addEventListener('click', (e) => { const b = e.target.closest('button'); if (b) { LC.minLen = +b.dataset.min; lcOpenAdd(); } });
$('#lcView').addEventListener('click', (e) => { const b = e.target.closest('button'); if (b) { LC.view = b.dataset.view; LC.tileKey = null; lcSync(); } });
$('#lcName').addEventListener('input', (e) => lcMut('name', (c) => { c.name = e.target.value; }));
$('#lcName').addEventListener('keydown', enterBlurs);
$('#lcPlay').addEventListener('click', () => lcPlaySet(!LC.playing));
$('#lcToStart').addEventListener('click', () => { const c = lcCur(); if (c) { lcPlaySet(false); lcSeek(c.inFrame); } });
$$('.lc-transport [data-step]').forEach((b) => b.addEventListener('click', () => lcStep(+b.dataset.step)));
$('#lcMute').addEventListener('click', lcToggleMute);
$('#lcSetIn').addEventListener('click', lcSetIn);
$('#lcSetOut').addEventListener('click', lcSetOut);
$('#lcSetFade').addEventListener('click', lcSetFade);
$('#lcSetTitle').addEventListener('click', lcSetTitle);
$('#lcRender').addEventListener('click', lcRender);
$('#lcPlayRender').addEventListener('click', () => { const c = lcCur(); if (c) { lcRenderModal(c, false); lcShowRender(c.id); } });
function lcToggleMute() { LC.muted = !LC.muted; lcv.muted = LC.muted; lcSyncMute(); }
function lcSyncMute() { const b = $('#lcMute'); b.replaceChildren(speakerIcon(LC.muted)); b.title = LC.muted ? 'Unmute (M)' : 'Mute (M)'; b.setAttribute('aria-label', LC.muted ? 'Unmute' : 'Mute'); }
lcSyncMute();

function lcKey(e) {
  const ae = /** @type {HTMLInputElement} */ (document.activeElement);
  const typing = ['INPUT', 'TEXTAREA', 'SELECT'].includes(ae?.tagName) && !['range', 'checkbox'].includes(ae.type);
  if (e.key === 'Escape') { if (typing) ae.blur(); else lcClose(); return; }
  if (typing || LC.loading || LC.conflict) return;
  const mod = e.metaKey || e.ctrlKey;
  if (mod && e.key.toLowerCase() === 'z') { e.preventDefault(); if (e.shiftKey) lcHistory(LC.redo, LC.undo); else lcHistory(LC.undo, LC.redo); return; }
  if (mod) return;
  const c = lcCur();
  if (e.key === '?') { $('#helpModal').hidden = false; return; }
  if (!c) return;
  switch (e.key) {
    case ' ': e.preventDefault(); lcPlaySet(!LC.playing); break;
    case 'ArrowLeft': case 'ArrowRight': e.preventDefault(); lcStep((e.key === 'ArrowLeft' ? -1 : 1) * (e.shiftKey ? FPS : 1)); break;
    case 'Home': e.preventDefault(); lcPlaySet(false); lcSeek(c.inFrame); break;
    case 'i': case 'I': lcSetIn(); break;
    case 'o': case 'O': lcSetOut(); break;
    case 'f': case 'F': lcSetFade(); break;
    case 't': case 'T': lcSetTitle(); break;
    case 'm': case 'M': lcToggleMute(); break;
  }
}
window.addEventListener('beforeunload', (e) => editorClosing(LC, e));
whenProject.then(() => { if (!LC.loadVersion) return lcLoad(); }).catch(() => {});   // count on the button
