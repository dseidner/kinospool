'use strict';
// ------------------------------------------------------------------ preview
const video = $('#video');
let previewSrc = null;
let previewLoaded = false;   // previewSrc's first frame is in and the video was put at its spot
let loadTok = 0;

function select(id, { restart = false, scroll = false } = {}) {
  const prev = S.selectedId;
  const wasFull = !!S.full;
  S.selectedId = id;
  S.full = null;
  if (id !== 'cue') S.cue = null;
  refresh({ reloadPreview: prev !== id || restart || wasFull });
  if (scroll && id) scrollToSelected();
}
function scrollToSelected() {
  const T = target(); if (!T) return;
  cardOf(T.clip.name)?.scrollIntoView({ behavior: 'smooth', block: 'center' });
}
const loopUrl = (p) => `/api/loop/${encodeURIComponent(p.source)}?f=${p.inFrame}&n=${p.frames}&z=${p.crop.zoom}${isSmooth(p, clipOf(p)) ? '&s=1' : ''}`;
// A rescan can replace the source while the previous preview is still playing.
const proxyUrl = (c) => `/api/proxy/${encodeURIComponent(c.name)}` + (c.cacheVersion ? `?v=${c.cacheVersion}` : '');
// What the preview <video> shows right now: the skimmed clip while hover-skimming, else target().
function previewTarget() {
  if (S.skim && S.clips.has(S.skim.name)) return { clip: S.clips.get(S.skim.name), pick: null, mode: 'skim' };
  return target();
}

function renderPreview({ reloadPreview = false } = {}) {
  const T = previewTarget();
  $('#previewEmpty').hidden = !!T;
  $('#previewBody').hidden = !T;
  if (!T) { video.pause(); video.removeAttribute('src'); previewSrc = null; S.foldFromEmpty = true; return; }
  const { clip: c, pick: p, mode } = T;
  $('#previewBody').dataset.mode = mode;
  if (mode !== 'skim') S.foldFromEmpty = false;
  layoutStage(c, p);
  $('#stage').classList.toggle('output', S.outputView && (mode === 'pick' || mode === 'cue'));
  $('#frameMode').classList.toggle('on', S.outputView); $('#frameMode').setAttribute('aria-checked', String(S.outputView));
  styleWho($('#pWho'), c.who);
  $('#pWhen').replaceChildren(`${S.view.label} ${+c.date.slice(8)} · ${c.time.slice(0, 5)}`, dateOv(c) ? h('span', { class: 'ovmark' }, ' ✎') : '',
    dateUnsure(c) ? h('span', { class: 'badge unsure' }, 'DATE?') : '');
  $('#pWhen').title = mode === 'skim' ? '' : whenTitle(c);
  $('#pBadges').replaceChildren(c.live ? h('span', { class: 'badge live' }, 'LIVE') : '', c.hdr ? h('span', { class: 'badge hdr' }, 'HDR') : '');
  const others = picksOf(c.name);
  $('#pPos').replaceChildren(mode === 'pick' ? `#${p.order} of ${S.edits.picks.length}`
    : h('span', { class: 'modechip ' + mode }, mode === 'skim' ? `Skimming · ${S.skim.t.toFixed(1)}s` : mode === 'full' ? 'Whole clip' : p.sug ? '✦ Suggested · not picked' : 'Previewing · not picked'));
  // action row
  $('#pickBtn').hidden = mode === 'pick';
  $('#pickBtn').textContent = mode === 'full' ? '+ Pick from here' : '+ Pick this second';
  $('#moveBtns').replaceChildren(...(mode === 'cue' ? others.map((q) => h('button', {
    class: 'btn small ghost', title: `Move pick #${q.order} to this second`, onclick: () => moveToCue(q.id),
  }, `Move #${q.order} here`)) : []));
  if (p) {
    $('#inpoint').innerHTML = `in <b>${fmtT(p.in)}</b> · f${p.inFrame}`;
    $$('#lenCtl button').forEach((b) => b.classList.toggle('on', +b.dataset.frames === p.frames));
    if (document.activeElement !== $('#lenFrames')) $('#lenFrames').value = p.frames;
    const fit = isFit(p);   // shown whole: there is no crop to zoom or move (it is kept for when this is switched off)
    $('#zoom').value = p.crop.zoom; $('#zoomVal').textContent = fit ? '' : p.crop.zoom.toFixed(2) + '×';
    $('#zoom').disabled = $('#centerBtn').disabled = $('#frameMode').disabled = fit;
    $('#fitBtn').classList.toggle('on', fit); $('#fitBtn').setAttribute('aria-checked', String(fit));
    $('#smoothBtn').hidden = !canSmooth(c) || isCue();   // a second not picked yet has nothing to render
    $('#smoothBtn').classList.toggle('on', isSmooth(p, c)); $('#smoothBtn').setAttribute('aria-checked', String(isSmooth(p, c)));
    // the menu's button says what is switched on, so that shows without opening it
    $('#frameBtnLabel').textContent = fit ? 'Whole frame' : S.outputView ? 'Output only' : 'Framing';
    $('#frameBtn').classList.toggle('on', fit || S.outputView);
    const short = c.duration < p.frames / FPS;
    $('#pWarn').textContent = short ? `Clip is only ${c.duration.toFixed(2)} s, last frame will be held` : '';
    layoutCrop();
  } else {
    $('#pWarn').textContent = '';
    $('#inpoint').innerHTML = `<b>${fmtT(video.currentTime || 0)}</b> / ${fmtT(c.duration)}`;
  }
  layoutRail();
  const src = proxyUrl(c);
  if (S.cull) { video.pause(); }
  if (src !== previewSrc) {
    previewSrc = src; previewLoaded = false;
    $('#stageMsg').hidden = c.proxyReady;
    $('#stageMsg').textContent = 'Preparing preview…';
    video.src = src;
    video.muted = S.muted || !!S.skim;
    const tok = ++loadTok;   // only the newest source's handler acts (older ones can still be attached)
    video.addEventListener('loadeddata', () => {
      if (tok !== loadTok) return;
      $('#stageMsg').hidden = true; c.proxyReady = true; previewLoaded = true;
      if (S.skim) { if (SK.want != null) video.currentTime = SK.want; return; }
      const rt = SK.restoreT; SK.restoreT = null;   // coming back from a skim: same spot as before
      seekPreviewBack(rt);
      if (S.playing) play(true);
    }, { once: true });
  } else if (reloadPreview && !S.skim) {
    if (mode === 'full') video.currentTime = 0; else seekPreviewToIn();
    if (S.playing) play(true);
  }
}

function segBounds() {
  const T = target();
  if (!T) return [0, 0];
  if (T.mode === 'full') return [0, T.clip.duration];
  return [T.pick.inFrame / FPS, (T.pick.inFrame + T.pick.frames) / FPS];
}
function seekPreviewToIn() {
  if (target()?.mode === 'full') return;
  const [a] = segBounds();
  if (video.readyState >= 1) video.currentTime = a + 0.5 / FPS / 2;   // land inside frame a
}
// Back to where the preview was before a skim (t; null when it had not loaded yet), or its start if t is not in it.
function seekPreviewBack(t) {
  if (target()?.mode === 'full') { video.currentTime = t ?? 0; return; }
  const [a, b] = segBounds();
  if (t != null && t >= a && t < b) video.currentTime = t; else seekPreviewToIn();
}
// Whole-clip mode. A time that sits exactly on a frame boundary reads back a hair early and can show either
// neighbour, so a step of currentTime ± 1/FPS sometimes did nothing and then jumped two frames. Count in frames
// instead: the frame on screen is the one currentTime falls in, and every seek lands a quarter into its frame.
// While the clip is still loading back after a skim of another one, that is the frame it will come back to.
const shownFrame = () => Math.floor(((previewLoaded ? video.currentTime : SK.restoreT) || 0) * FPS);
function seekFullFrame(clip, frame) {
  const f = Math.max(0, Math.min(Math.round(clip.duration * FPS) - 1, Math.floor(frame)));
  if (video.readyState >= 1) video.currentTime = (f + 0.25) / FPS;
}
function play(on) {
  S.playing = on;
  $('#playBtn').textContent = on ? '❚❚' : '▶';
  if (S.full) { const b = cardOf(S.full)?.querySelector('.playfull'); if (b) b.textContent = on ? '❚❚' : '▶'; }
  if (on && (S.cull || LC.open || YR.open)) { video.pause(); return; }   // the culling player / the long clips editor owns the sound
  if (on) {
    const T = target();
    if (T?.mode === 'full') { if (video.ended || video.currentTime >= T.clip.duration - 0.05) video.currentTime = 0; }
    else { const [a, b] = segBounds(); if (video.currentTime < a - 0.02 || video.currentTime >= b) seekPreviewToIn(); }
    video.play().catch(() => {});
  } else video.pause();
}
function loopTick() {
  const T = previewTarget();
  if (T && (T.mode === 'pick' || T.mode === 'cue') && !video.paused) {
    const [a, b] = segBounds();
    if (video.currentTime >= b - 0.25 / FPS || video.currentTime < a - 0.1) video.currentTime = a + 0.25 / FPS;
  }
  if (T && (T.mode === 'full' || T.mode === 'skim')) $('#inpoint').innerHTML = `<b>${fmtT(video.currentTime || 0)}</b> / ${fmtT(T.clip.duration)}`;
  updateHead();
  requestAnimationFrame(loopTick);
}
requestAnimationFrame(loopTick);
video.addEventListener('ended', () => {
  if (S.skim) return;
  if (target()?.mode === 'full') { play(false); return; }
  if (S.playing) { seekPreviewToIn(); video.play().catch(() => {}); }
});
let previewFails = { src: null, n: 0 };   // in a row, for one clip
video.addEventListener('error', () => {
  if (!previewSrc) return;
  const src = previewSrc;
  previewFails = { src, n: previewFails.src === src ? previewFails.n + 1 : 1 };
  $('#stageMsg').hidden = false;
  $('#stageMsg').textContent = previewFails.n < 3 ? 'Preview not available yet, retrying…'
    : 'This clip cannot be shown. Its file may be damaged, blocked by macOS or on a drive that is not connected.';
  setTimeout(() => { if (previewSrc !== src) return; previewSrc = null; if (previewTarget()) renderPreview({}); }, retryWait(previewFails.n));
});

// ------------------------------------------------------------------ hover to skim
// Moving the pointer across a clip's tiles (or its .mini bar) shows that moment in
// the preview, paused and muted. It is a transient overlay (S.skim): no undo, no
// save, no change to the selection / cue / picks. Leaving the tiles and the bar restores
// the preview as it was. A click hands over to the normal click behaviour.
const SK = { timer: null, endTimer: null, pending: null, prev: null, want: null, restoreT: null, hold: null, line: null, movedAt: -1e9 };
const SKIM_HOLD = 8;   // px the pointer may stray from a click while the clicked second plays on

const anyModal = () => $$('.modal').some((m) => !m.hidden);
const skimAllowed = () => !!setting('hoverSkim') && !S.cull && !anyModal() && !!S.edits;

// Pointer x inside a tile maps between that tile's time and the next tile's,
// so skimming is continuous across the strip; on .mini it spans the whole clip.
function skimHit(card, e) {
  const el = e.target.closest('.tile, .mini');
  if (!el || !card.contains(el)) return null;
  const c = S.clips.get(card.dataset.name);
  const r = el.getBoundingClientRect();
  const f = Math.max(0, Math.min(1, (e.clientX - r.left) / (r.width || 1)));
  let t;
  if (el.classList.contains('mini')) t = fracT(card, c, f);
  else {
    const times = card._meta.times; const i = +el.dataset.i;
    const t0 = times[i]; const t1 = times[i + 1] ?? c.duration;
    t = t0 + f * (t1 - t0);
  }
  return { el, x: e.clientX - r.left, t: Math.max(0, Math.min(c.duration - 0.5 / FPS, t)) };
}

// The thin gaps between a clip's frames, and between them and the bar: not on a frame, but not off the frames either.
function skimGap(card, e) {
  if (e.target.classList.contains('strip')) return true;
  if (e.target !== card) return false;
  const s = $('.strip', card).getBoundingClientRect(), m = $('.mini', card).getBoundingClientRect();
  return e.clientX >= s.left && e.clientX <= s.right && e.clientY >= s.bottom && e.clientY <= m.top;
}

function skimRequest(name, t) {
  clearTimeout(SK.endTimer); SK.endTimer = null;
  if (S.skim && S.skim.name === name && !SK.pending) { skimTo(t); return; }
  if (SK.pending && SK.pending.name === name) { SK.pending.t = t; return; }
  // Wait until the pointer has been on the clip for ~100 ms: another clip loads another proxy, so sweeping down
  // the page does not thrash, and crossing the frames on the way to + Pick does not stop what is playing.
  clearTimeout(SK.timer);
  SK.pending = { name, t };
  SK.timer = setTimeout(() => {
    const q = SK.pending; SK.pending = null;
    if (q && skimAllowed()) startSkim(q.name, q.t);
  }, 100);
}

function startSkim(name, t) {
  if (!S.skim) { SK.prev = { src: previewSrc, time: previewLoaded ? video.currentTime : SK.restoreT }; SK.restoreT = null; }
  S.skim = { name, t };
  SK.want = t;
  video.pause();
  video.muted = true;
  renderPreview({});
  skimTo(t);
}

// Seek only when the video is free; the latest wanted time is applied on 'seeked'.
function skimTo(t) {
  S.skim.t = t;
  SK.want = t;
  if (video.readyState >= 1 && !video.seeking && previewSrc === proxyUrl(S.clips.get(S.skim.name))) video.currentTime = t;
  const chip = $('#pPos .modechip.skim');
  if (chip) chip.textContent = `Skimming · ${t.toFixed(1)}s`;
}
video.addEventListener('seeked', () => {
  if (S.skim && SK.want != null && Math.abs(video.currentTime - SK.want) > 0.25 / FPS) video.currentTime = SK.want;
});

// resume = false: a click is taking over the preview, so do not restore.
function endSkim(resume = true) {
  clearTimeout(SK.timer); clearTimeout(SK.endTimer); SK.endTimer = null;
  SK.pending = null;
  hideSkimLine();
  if (!S.skim) return;
  S.skim = null; SK.want = null;
  video.muted = S.muted;
  const prev = SK.prev; SK.prev = null;
  if (!resume) return;
  if (prev?.src && prev.src === previewSrc && previewLoaded) {
    renderPreview({});
    seekPreviewBack(prev.time);
    if (S.playing) play(true);
  } else {
    SK.restoreT = prev?.src ? prev.time : null;
    renderPreview({});
  }
}
// A short grace period so crossing the gap between two clips does not bounce back. It counts from leaving
// the frames: more moves outside them do not start it again.
function endSkimSoon() {
  if (!S.skim && !SK.pending) { hideSkimLine(); return; }
  clearTimeout(SK.timer); SK.pending = null;
  if (S.skim && !SK.endTimer) SK.endTimer = setTimeout(() => endSkim(), 150);
}

// The line under the pointer carries the moment it stands for (the one a click starts at), and the frame's own
// tooltip says the same while the pointer is on it; it goes back to the frame's start when the line leaves.
function showSkimLine(el, x, t) {
  if (el.classList.contains('mini')) { hideSkimLine(); return; }   // .mini has its own .mhover line
  if (!SK.line) SK.line = h('div', { class: 'skimline' }, h('span', { class: 'skimt' }));
  if (SK.line.parentElement !== el) { skimTitle(); el.append(SK.line); }
  SK.line.style.left = `${x}px`;
  const at = fmtT(Math.round(t * FPS) / FPS);
  SK.line.firstChild.textContent = at;
  // The time sits to the line's right; where the frame ends too soon for that, to its left; in a frame too narrow for either, at the frame's edge.
  const lab = SK.line.firstChild, w = el.clientWidth, lw = lab.offsetWidth;
  let left = x + 5;
  if (left + lw > w - 2) left = x - 5 - lw;
  if (left < 2) left = Math.max(2, w - lw - 2);
  lab.style.left = `${left - x}px`;
  SK.titled = el; el.title = `Preview from ${at}`;
}
function skimTitle() { if (SK.titled) SK.titled.title = `Preview from ${fmtT(+SK.titled.dataset.t)}`; SK.titled = null; }
function hideSkimLine() { skimTitle(); SK.line?.remove(); }

(function skimEvents() {
  const days = $('#days');
  days.addEventListener('pointermove', (e) => {
    const card = e.target.closest('.clip');
    if (card !== SK.hold?.card) SK.hold = null;   // left the card that was clicked
    if (!card) { endSkimSoon(); return; }
    if (e.buttons && S.skim?.name === card.dataset.name && skimGap(card, e)) return;   // a click in a gap whose mouse slipped a little
    if (e.buttons || e.pointerType === 'touch' || !skimAllowed()) { endSkim(); return; }
    if (SK.hold) {
      if (SK.hold.full ? S.full === card.dataset.name : Math.hypot(e.clientX - SK.hold.x, e.clientY - SK.hold.y) < SKIM_HOLD) return;
      SK.hold = null;
    }
    // A ✦ badge lies on a frame but is a button: a skim passes over it, none starts on it.
    const hit = !S.skim && e.target.closest('.sgb') ? null : skimHit(card, e);
    // Resting in a gap keeps the moment (and the line) of the frame the pointer just left.
    if (!hit && (SK.pending || S.skim)?.name === card.dataset.name && skimGap(card, e)) { clearTimeout(SK.endTimer); SK.endTimer = null; return; }
    if (!hit) { hideSkimLine(); endSkimSoon(); return; }   // over the clip's buttons or ✦ row
    if (e.movementX || e.movementY) SK.movedAt = performance.now();   // not the page scrolling under a still pointer
    showSkimLine(hit.el, hit.x, hit.t);
    skimRequest(card.dataset.name, hit.t);
  });
  days.addEventListener('pointerleave', () => { SK.hold = null; endSkimSoon(); });
  $('#panel').addEventListener('pointerenter', () => { if (S.skim || SK.pending) endSkim(); });   // its controls are folded away while skimming
  // A click on a frame starts at the skimmed moment (onTile); the others do what they always did. Ones that set the preview themselves
  // (a frame, the bar, + Pick, ▶, ✦) take over without a restore, except where
  // the whole clip's playhead is what is picked or paused. The clicked second then plays until the pointer moves off
  // that spot (SKIM_HOLD); after ▶ the card is not skimmed until the pointer leaves it.
  days.addEventListener('click', (e) => {
    const card = e.target.closest('.clip');
    if (!card) return;
    const gapT = S.skim?.name === card.dataset.name && e.detail > 0 && skimGap(card, e) ? S.skim.t : null;   // a click in a gap: the moment it kept
    const takeover = gapT != null || e.target.closest('.tile, .mini, .pickbtn, .playfull, .sgb, .sgchip');
    const playfull = !!e.target.closest('.playfull');
    const playhead = S.full === card.dataset.name && (playfull ? S.playing : !!e.target.closest('.pickbtn'));
    if (S.skim || SK.pending) endSkim(!takeover || playhead);
    if (!takeover) return;
    if (!playhead) SK.restoreT = null;
    // a key press has no pointer position (detail 0), a touch no hover
    SK.hold = playfull || (e.detail > 0 && e.pointerType !== 'touch') ? { card, x: e.clientX, y: e.clientY, full: playfull } : null;
    if (gapT != null) cueAt(S.clips.get(card.dataset.name), gapT);
  }, true);
})();

const outputAspect = () => S.project.width / S.project.height;
function applyOutputSize() {
  document.documentElement.style.setProperty('--output-aspect', String(outputAspect()));
}

// The label over a preview is the picture the render overlays, drawn by the server for the whole output frame and
// stretched over the frame's box (.label-img). The browser knows no label position, size or margin. `text` is what the
// label reads there: a clip's own (clip.label, from the project's pattern and the clip's day) or a long clip's.
// The style's key and the shape are in the URL, so a picture kept by the browser is never a stale one.
const LABEL_WIDTHS = [240, 480, 960];   // the few sizes asked for, so the pictures are shared between views
function labelUrl(text, w = 480) {
  const width = LABEL_WIDTHS.find((x) => x >= w) || LABEL_WIDTHS[LABEL_WIDTHS.length - 1];
  return pUrl(`/api/label.png?text=${encodeURIComponent(text)}&w=${width}&v=${S.project.video.labelKey}-${S.project.video.aspect}`);
}
function setLabelImg(img, text, w) {
  if (!img) return;
  const url = text ? labelUrl(text, w) : '';
  img.hidden = !text;
  if (img.dataset.url === url) return;
  img.dataset.url = url;
  if (url) img.src = url; else img.removeAttribute('src');
}
const pickLabel = (p) => (p && clipOf(p)?.label) || '';

// crop overlay
function cropRect(c, crop, aspect = outputAspect()) {
  const uw = c.upright_w, uh = c.upright_h;
  let bw, bh; if (uw / uh > aspect) { bh = uh; bw = uh * aspect; } else { bw = uw; bh = uw / aspect; }
  const cw = bw / crop.zoom, ch = bh / crop.zoom;
  return { x: (uw - cw) * crop.x, y: (uh - ch) * crop.y, w: cw, h: ch, freeX: uw - cw, freeY: uh - ch };
}
// Fit mode: a pick or long clip with fit: 'fit' shows its whole upright frame, scaled to fit inside the output
// and centred; its crop is kept but not used. fitRect is media.fit_rect: where the frame sits in a W x H output, in
// output pixels, all even (the parity test runs both on one table). What stands behind it is the project's
// video.fitBackground; the preview only imitates the blurred one (fitBackground below).
const isFit = (item) => item?.fit === 'fit';
function setFit(item, on) { if (on) item.fit = 'fit'; else delete item.fit; }
// Smooth Live Photos (video.smoothLive): the render makes up the frames a Live Photo skipped. A pick or long clip with
// smooth: 'off' is left as filmed. As media.is_smooth(); the page only asks for the right loop and shows the switch.
const canSmooth = (clip) => !!(S.project?.video.smoothLive && clip?.live);
const isSmooth = (item, clip) => canSmooth(clip) && item?.smooth !== 'off';
function setSmooth(item, on) { if (on) delete item.smooth; else item.smooth = 'off'; }
function fitRect(uw, uh, W, H) {
  const even = (x) => Math.floor(x / 2 + 0.5) * 2;   // nearest even, a tie going up (as Python's _even_half_up)
  const s = Math.min(W / uw, H / uh);
  const w = Math.min(W, Math.max(2, even(uw * s))), hh = Math.min(H, Math.max(2, even(uh * s)));
  return { w, h: hh, x: Math.floor((W - w) / 4) * 2, y: Math.floor((H - hh) / 4) * 2 };
}
// Put an element showing the whole upright frame (img / video) at the fit rectangle of a box that has the output's
// shape. In fractions of the box, so it needs no new layout when the box changes size.
function placeFit(el, c) {
  const W = S.project.width, H = S.project.height, r = fitRect(c.upright_w, c.upright_h, W, H);
  const pct = (v, of) => `${(v / of * 100).toFixed(4)}%`;
  Object.assign(el.style, { width: pct(r.w, W), height: pct(r.h, H), left: pct(r.x, W), top: pct(r.y, H) });
}
// The element inside its output-shaped box as the pick or long clip frames it: cropped, or whole. bg false leaves the
// box's background alone (the month player's two videos share one box; the one on show decides).
function placeFramed(el, box, c, item, bg = true) {
  if (isFit(item)) placeFit(el, c); else placeCropped(el, box, c, item.crop);
  if (bg) fitBackground(box, isFit(item) ? el : null);
}
// The blurred background of a whole frame, roughly as the render makes it: a small canvas copy of the frame that `src`
// (the box's img or video) shows, stretched to cover the box, blurred and darkened with CSS. Never a second <video>.
// src null, or a black background, hides it: the box itself is black.
function fitBackground(box, src) {
  let cv = box._fitBg;
  if (!src || S.project.video.fitBackground !== 'blur') { if (cv) cv.hidden = true; box._fitSrc = null; return; }
  if (!cv) { cv = box._fitBg = document.createElement('canvas'); cv.className = 'fit-bg'; cv.width = cv.height = 2; box.prepend(cv); }
  cv.hidden = false; box._fitSrc = src;
  const look = S.project.video.fitLook, blur = Math.min(box.clientWidth, box.clientHeight) * look.blur, over = 2 * blur;   // over: the blur's soft edge stays outside the box
  Object.assign(cv.style, { filter: `blur(${blur.toFixed(1)}px) brightness(${look.dim})`, left: `${-over}px`, top: `${-over}px`,
    width: `calc(100% + ${2 * over}px)`, height: `calc(100% + ${2 * over}px)` });
  paintFitBg(box);
}
function paintFitBg(box) {
  const cv = box._fitBg, src = box._fitSrc; if (!cv || !src) return;
  const sw = src.videoWidth || src.naturalWidth, sh = src.videoHeight || src.naturalHeight;
  if (!sw || !sh) { cv.width = cv.width; return; }   // nothing to show yet: empty, not the frame of whatever was here before
  const w = 64, hh = Math.max(2, Math.round(w * sh / sw));
  if (cv.width !== w || cv.height !== hh) { cv.width = w; cv.height = hh; }
  try { cv.getContext('2d').drawImage(src, 0, 0, w, hh); } catch {}
}
// Keep a box's background on the frame its video shows: on every frame presented where the browser says so, else on
// the events that change the picture.
function watchFitVideo(v, box) {
  const paint = () => { if (box._fitSrc === v) paintFitBg(box); };
  for (const ev of ['loadeddata', 'seeked', 'timeupdate']) v.addEventListener(ev, paint);
  if (v.requestVideoFrameCallback) { const loop = () => { paint(); v.requestVideoFrameCallback(loop); }; v.requestVideoFrameCallback(loop); }
}
// The editor's stage shows the whole source frame with the crop window on it; for a pick shown whole it is the
// output frame instead, with the picture at its fit rectangle.
function layoutStage(c, p) {
  const stage = $('#stage'), fit = isFit(p);
  stage.style.setProperty('--sar', fit ? `${S.project.width}/${S.project.height}` : `${c.upright_w}/${c.upright_h}`);
  stage.classList.toggle('fit', fit);
  if (fit) placeFit(video, c); else Object.assign(video.style, { width: '', height: '', left: '', top: '' });
  fitBackground(stage, fit ? video : null);
}
function layoutCrop() {
  const p = selPick(); if (!p) return;
  const c = clipOf(p);
  const stage = $('#stage');
  const win = $('#cropWin');
  const g = $('#labelGhost');
  if (g.parentElement !== win) win.append(g);   // the crop window is the output frame: the label's picture covers it
  let frameW = stage.clientWidth;   // how wide the output frame is on screen
  if (isFit(p)) {   // the stage is the output frame
    Object.assign(win.style, { left: '0', top: '0', width: '100%', height: '100%' });
    win.classList.add('locked');
    fitBackground(stage, video);   // the blur follows the stage's size
  } else {
    const sc = stage.clientWidth / c.upright_w;
    const r = cropRect(c, p.crop);
    Object.assign(win.style, { left: `${r.x * sc}px`, top: `${r.y * sc}px`, width: `${r.w * sc}px`, height: `${r.h * sc}px` });
    win.classList.toggle('locked', r.freeX < 1 && r.freeY < 1);
    frameW = r.w * sc;
  }
  setLabelImg(g, pickLabel(p), frameW * devicePixelRatio);
}
window.addEventListener('resize', () => { layoutCrop(); layoutRail(); });

// The top bar scrolls away with the page, so the side panel (and the culling
// center) start where it ends: --head-h is how much of it is still on screen.
// A long scroll up (BAR_PULL px without a pause) pins it back at the top, over the page; scrolling down lets it go.
const HEAD_H = 60, BAR_PULL = 150, BAR_PAUSE = 500;
let barOn = false, barUp = 0, barUpAt = 0, barY = window.scrollY, barTimer = null;
let handUntil = 0;   // the page is being scrolled by hand until then: jumps to a day or a clip, and a page that got shorter, do not count
function headSize() {
  const hh = barOn ? HEAD_H : Math.min(HEAD_H, Math.max(0, HEAD_H - window.scrollY));   // min: rubber-band overscroll gives a negative scrollY
  if (hh === headShown) return;   // not on every scroll event
  headShown = hh;
  const root = document.documentElement;
  root.style.setProperty('--head-h', `${hh}px`);
  const seen = hh > 14;   // some of its buttons show: the panel's foot leaves its own out
  root.classList.toggle('bar-seen', seen);
  const f = seen && document.activeElement?.closest('.pf-acts .btn');
  if (f) $(f.id === 'pfCull' ? '#cullBtn' : '#renderBtn').focus({ preventScroll: true });   // the focus goes along
}
function setBar(on, animate = true) {
  if (on === barOn) return;
  barOn = on; barUp = 0;
  const root = document.documentElement;
  root.classList.toggle('bar-move', animate);
  root.classList.toggle('bar-on', on);
  headSize();
  closeFrameMenu();   // its button moves with the panel
  clearTimeout(barTimer);
  barTimer = setTimeout(() => { root.classList.remove('bar-move'); if (popOpen()) placePop(); }, 240);
}
// What the keyboard moved the focus to. (:focus-visible will not do later on: any key press turns it on for a button that was clicked.)
let keyFocus = null;
document.addEventListener('focusin', (e) => { keyFocus = /** @type {Element} */ (e.target).matches(':focus-visible') ? e.target : null; }, true);
document.addEventListener('pointerdown', () => { keyFocus = null; }, true);
const focusedByKey = (sel) => !!keyFocus && keyFocus === document.activeElement && !!keyFocus.closest(sel);
const barHeld = () => focusedByKey('#top') || !$('#projMenu').hidden;
// The page (or a rebuilt month) was just moved by the app: carry on from where it is now.
function pageJumped() { handUntil = barUp = 0; barY = headY = window.scrollY; headSize(); }
window.addEventListener('wheel', (e) => {
  if (/** @type {Element} */ (e.target).closest?.('#panel, .modal, .cull, .lc, .yr')) return;   // they scroll or zoom something of their own
  if (e.deltaY) handUntil = e.deltaY < 0 ? performance.now() + BAR_PAUSE : 0;   // browsers glide on for a while after a notch
}, { passive: true, capture: true });
window.addEventListener('touchmove', () => { handUntil = performance.now() + 700; }, { passive: true, capture: true });
window.addEventListener('keydown', (e) => { handUntil = e.key === 'PageUp' ? performance.now() + 700 : 0; }, true);
// The page's scrollbar, held: a press on it names the page, or whatever is under it where it lies over the content.
window.addEventListener('pointerdown', (e) => { handUntil = e.target === document.documentElement || e.clientX >= window.innerWidth - 16 ? Infinity : 0; }, true);
const letGo = () => { if (handUntil === Infinity) handUntil = 0; };
for (const t of ['pointerup', 'pointercancel']) window.addEventListener(t, letGo, true);
window.addEventListener('blur', letGo);   // the window's own, not a field's
window.addEventListener('pointermove', (e) => { if (!e.buttons) letGo(); }, { passive: true, capture: true });   // released where no pointerup is told
$('#top').addEventListener('focusin', (e) => {   // tabbed to while out of sight
  if (barOn || window.scrollY <= 0 || !e.target.matches(':focus-visible')) return;
  const y = barY;   // the browser has already scrolled up to look for it: stay where the page was
  setBar(true);
  window.scrollTo(0, y); pageJumped();
});
// The day strip sticks to the top but slides away while you scroll down, and
// comes back as soon as you scroll up (or while the mouse is on it).
let headY = window.scrollY, headShown = -1, stripHold = 0;   // stripHold: a day was just clicked, keep the strip (and a pinned bar) while the page scrolls there
function syncHead() {
  const y = window.scrollY, now = performance.now();
  if (y <= 0) setBar(false, false);   // at the top the bar is in its own place, which looks the same
  else if (!barOn && barHeld()) setBar(true, false);   // its menu is open or the keyboard is in it: it does not scroll away
  headSize();
  const step = y - barY; barY = y;
  const skimming = now - SK.movedAt < 250;   // the pointer is moving along the frames: the bar and the strip stay as they are
  if (step > 0 || skimming || now - barUpAt > BAR_PAUSE) barUp = 0;
  if (step < 0 && !skimming && now < handUntil) { barUp -= step; barUpAt = now; }
  if (barUp >= BAR_PULL && y > HEAD_H) setBar(true);   // nearer the top it is coming back by itself
  const strip = $('#daystrip');
  if (y <= HEAD_H && !barOn) { strip.classList.remove('away'); headY = y; return; }
  if (skimming) { headY = y; return; }
  const dy = y - headY;
  if (Math.abs(dy) < 6) return;          // let slow scrolling add up
  headY = y;
  if (dy < 0) strip.classList.remove('away');
  else if (!strip.matches(':hover') && Date.now() > stripHold) {
    if (barOn) { if (barHeld() || $('#top').matches(':hover')) return; setBar(false); }
    if (y > HEAD_H) strip.classList.add('away');
  }
}
window.addEventListener('scroll', syncHead, { passive: true });
syncHead();

// Drag the bar between the player and the picks to trade room between them.
// How tall the pick controls under the player are (--fold-h): while skimming they fold away and the player grows by this much.
// It is what they measured before the skim began (a pick shows fewer rows than a cue, the whole clip fewer still), so that the
// player takes exactly the room they gave up. Only a skim from the empty panel, which had no controls, measures them as it goes.
new ResizeObserver(() => {
  const body = $('#previewBody'), hgt = $('#skimFoldIn').offsetHeight;
  if (hgt && (body.dataset.mode !== 'skim' || S.foldFromEmpty !== false)) body.style.setProperty('--fold-h', `${hgt}px`);
}).observe($('#skimFoldIn'));
// --stage-h is the wanted player height; the CSS clamps it to what fits.
(function initSplit() {
  const KEY = 'osad.stageH', bar = $('#psplit'), tip = $('#psplitTip'), root = document.documentElement;
  const cur = () => $('.stage-wrap').getBoundingClientRect().height;
  const dflt = () => Math.min(window.innerHeight * 0.42, 520);                 // as the CSS fallback for --stage-h
  const set = (v) => root.style.setProperty('--stage-h', `${Math.round(v)}px`);
  const reset = () => { root.style.removeProperty('--stage-h'); try { localStorage.removeItem(KEY); } catch {} };
  const pin = () => { if (root.style.getPropertyValue('--stage-h')) set(cur()); };   // keep what fitted, so a later bigger window does not jump to what was asked for
  const store = () => {                                                       // what fitted, not what was asked for
    if (!root.style.getPropertyValue('--stage-h')) { try { localStorage.removeItem(KEY); } catch {} return; }
    try { localStorage.setItem(KEY, String(Math.round(cur()))); } catch {}
  };
  try { const v = +localStorage.getItem(KEY); if (v >= 100 && v <= 4000) set(v); } catch {}
  let start = null;
  bar.addEventListener('pointerdown', (e) => {
    if (e.button !== 0) return;
    e.preventDefault(); bar.setPointerCapture(e.pointerId);
    if ($('#previewBody').hidden) return;
    start = { y: e.clientY, h: cur(), moved: false };
    bar.classList.add('dragging'); document.body.classList.add('splitting');
  });
  bar.addEventListener('pointermove', (e) => {
    if (!start) return;
    start.moved = true;
    const want = Math.max(100, start.h + e.clientY - start.y);
    const snap = Math.abs(want - dflt()) < 10;                                // a little magnet at the default size
    if (snap) root.style.removeProperty('--stage-h'); else set(want);
    tip.hidden = false; tip.classList.toggle('snap', snap);
    tip.textContent = snap ? `${Math.round(cur())} px · default` : `${Math.round(cur())} px`;
  });
  const end = () => { if (!start) return; const moved = start.moved; start = null; tip.hidden = true; bar.classList.remove('dragging'); document.body.classList.remove('splitting'); if (moved) { pin(); store(); } };
  bar.addEventListener('pointerup', end); bar.addEventListener('pointercancel', end);
  bar.addEventListener('dblclick', reset);
  bar.addEventListener('keydown', (e) => {
    if (!e.key.startsWith('Arrow')) return;
    e.preventDefault(); e.stopPropagation();          // the editor's own arrow keys stay out of it
    if ((e.key !== 'ArrowUp' && e.key !== 'ArrowDown') || $('#previewBody').hidden) return;
    set(cur() + (e.key === 'ArrowDown' ? 24 : -24)); pin(); store();
  });
})();

// Drag the panel's left edge to change its width (--panel-w; the CSS keeps it between 380px and 60% of the window).
(function initPanelWidth() {
  const KEY = 'osad.panelW', bar = $('#pwsplit'), root = document.documentElement;
  const cur = () => $('#panel').getBoundingClientRect().width;
  const set = (v) => root.style.setProperty('--panel-w', `clamp(380px, ${Math.round(v)}px, 60vw)`);
  const store = () => { try { localStorage.setItem(KEY, String(Math.round(cur()))); } catch {} };
  const reset = () => { root.style.removeProperty('--panel-w'); try { localStorage.removeItem(KEY); } catch {} };
  try { const v = +localStorage.getItem(KEY); if (v >= 200 && v <= 4000) set(v); } catch {}
  let start = null;
  bar.addEventListener('pointerdown', (e) => {
    if (e.button !== 0) return;
    e.preventDefault(); bar.setPointerCapture(e.pointerId);
    start = { x: e.clientX, w: cur(), moved: false };
    bar.classList.add('dragging'); document.body.classList.add('splitting', 'col');
  });
  bar.addEventListener('pointermove', (e) => { if (start) { start.moved = true; set(start.w - (e.clientX - start.x)); } });
  const end = () => { if (!start) return; const moved = start.moved; start = null; bar.classList.remove('dragging'); document.body.classList.remove('splitting', 'col'); if (moved) store(); };
  bar.addEventListener('pointerup', end); bar.addEventListener('pointercancel', end);
  bar.addEventListener('dblclick', reset);
  bar.addEventListener('keydown', (e) => {
    if (!e.key.startsWith('Arrow')) return;
    e.preventDefault(); e.stopPropagation();
    if (e.key !== 'ArrowLeft' && e.key !== 'ArrowRight') return;
    set(cur() + (e.key === 'ArrowLeft' ? 24 : -24)); store();
  });
})();

// Size of the thumbnails in the picks list.
(function initThumbSize() {
  const KEY = 'osad.pickThumb', sl = $('#thumbSize'), root = document.documentElement;
  const set = (v) => root.style.setProperty('--pth', `${v}px`);
  try { const v = +localStorage.getItem(KEY); if (v >= +sl.min && v <= +sl.max) { sl.value = v; set(v); } } catch {}
  sl.addEventListener('input', () => { set(+sl.value); try { localStorage.setItem(KEY, sl.value); } catch {} });
  sl.addEventListener('keydown', (e) => { if (e.key.startsWith('Arrow')) e.stopPropagation(); });   // arrows move the slider, not the pick
  sl.addEventListener('pointerup', () => sl.blur());                                              // after the mouse, hand the arrow keys back to the editor
  sl.addEventListener('change', () => $('.pick-list li.sel')?.scrollIntoView({ block: 'nearest' }));
})();
new ResizeObserver(() => { layoutCrop(); layoutRail(); }).observe($('#stage'));

// Pointer capture can keep sending moves to a covered editor. Commit only the movement so far.
let finishPreviewDrag;
(function cropDrag() {
  const win = $('#cropWin');
  let start = null;
  win.addEventListener('pointerdown', (e) => {
    const p = selPick(); if (!p || isFit(p)) return;
    const c = clipOf(p); const r = cropRect(c, p.crop);
    if (r.freeX < 1 && r.freeY < 1) return;
    if (dateChangePending()) return;
    finishPreviewDrag = end;
    win.setPointerCapture(e.pointerId); win.classList.add('dragging');
    start = { pick: p, x: e.clientX, y: e.clientY, cx: p.crop.x, cy: p.crop.y, sc: $('#stage').clientWidth / c.upright_w, r, moved: false };
  });
  win.addEventListener('pointermove', (e) => {
    if (!start) return;
    if (selPick() !== start.pick) return end();
    if (!start.moved) {                    // a plain click (play / pause) is not an edit: no undo step, no save
      if (Math.hypot(e.clientX - start.x, e.clientY - start.y) <= 4) return;
      start.moved = true; snapshot('crop-drag-' + Date.now());
    }
    const p = selPick();
    const dx = (e.clientX - start.x) / start.sc, dy = (e.clientY - start.y) / start.sc;
    if (start.r.freeX >= 1) p.crop.x = +Math.min(1, Math.max(0, start.cx + dx / start.r.freeX)).toFixed(4);
    if (start.r.freeY >= 1) p.crop.y = +Math.min(1, Math.max(0, start.cy + dy / start.r.freeY)).toFixed(4);
    if (p.crop.x !== start.cx || p.crop.y !== start.cy) delete p.draft;
    layoutCrop();
  });
  const end = () => { if (!start) return; finishPreviewDrag = null; const moved = start.moved; start = null; win.classList.remove('dragging'); if (moved) { persist(); refresh(); } };
  win.addEventListener('pointerup', end); win.addEventListener('pointercancel', end);
  win.addEventListener('dblclick', () => centerCrop());
  $('#stage').addEventListener('wheel', (e) => { if (!selPick()) return; e.preventDefault(); setZoom(selPick().crop.zoom * (e.deltaY < 0 ? 1.03 : 1 / 1.03)); }, { passive: false });
})();
const cropChanged = (crop) => !!crop && (crop.x !== 0.5 || crop.y !== 0.5 || crop.zoom !== 1);
function setZoom(z) { const p = selPick(); if (!p || isFit(p)) return; z = +Math.min(3, Math.max(1, z)).toFixed(3); mutate('zoom', () => { p.crop.zoom = z; }); }
function moveCrop(axis, d) {
  const p = selPick(); if (!p || isFit(p)) return;
  const r = cropRect(clipOf(p), p.crop);
  if ((axis === 'x' ? r.freeX : r.freeY) < 1) return;
  mutate('crop' + axis, () => { p.crop[axis] = +Math.min(1, Math.max(0, p.crop[axis] + d)).toFixed(4); });
}
function centerCrop() { const p = selPick(); if (!p || isFit(p)) return; mutate('center', () => { p.crop = { x: 0.5, y: 0.5, zoom: p.crop.zoom }; }); }
$('#zoom').addEventListener('input', (e) => setZoom(+e.target.value));
$('#centerBtn').addEventListener('click', centerCrop);
function toggleFit() { const p = selPick(); if (!p) return; mutate('fit', () => setFit(p, !isFit(p))); }
$('#fitBtn').addEventListener('click', toggleFit);
$('#smoothBtn').addEventListener('click', () => { const p = selPick(); if (!p || isCue()) return; mutate('smooth', () => setSmooth(p, p.smooth === 'off')); });
watchFitVideo(video, $('#stage'));
$('#frameMode').addEventListener('click', () => { S.outputView = !S.outputView; refresh(); });
// The three live in a menu under the crop row's one button, so the row fits the panel at any width.
function closeFrameMenu(refocus = false) {
  if ($('#frameMenu').hidden) return;
  $('#frameMenu').hidden = true; $('#frameBtn').setAttribute('aria-expanded', 'false');
  if (refocus) $('#frameBtn').focus();
}
function openFrameMenu() {
  const menu = $('#frameMenu'), r = $('#frameBtn').getBoundingClientRect();
  menu.hidden = false; $('#frameBtn').setAttribute('aria-expanded', 'true');
  const mw = menu.offsetWidth, mh = menu.offsetHeight;
  menu.style.left = `${Math.max(8, Math.min(window.innerWidth - mw - 8, r.right - mw))}px`;
  menu.style.top = `${r.bottom + 6 + mh > window.innerHeight - 8 ? r.top - mh - 6 : r.bottom + 6}px`;   // above the button when there is no room under it
  ($('button:not(:disabled):not([hidden])', menu) || menu).focus();
}
$('#frameBtn').addEventListener('click', () => ($('#frameMenu').hidden ? openFrameMenu() : closeFrameMenu()));
$('#frameMenu').addEventListener('click', (e) => { if (e.target.closest('button')) closeFrameMenu(true); });
document.addEventListener('pointerdown', (e) => { if (!/** @type {Element} */ (e.target).closest?.('#frameMenu, #frameBtn')) closeFrameMenu(); });
$('#frameMenu').addEventListener('focusout', (e) => { if (e.relatedTarget && !e.relatedTarget.closest?.('#frameMenu, #frameBtn')) closeFrameMenu(); });
$('#frameMenu').addEventListener('keydown', (e) => {
  if (e.key !== 'ArrowDown' && e.key !== 'ArrowUp') return;
  e.preventDefault(); e.stopPropagation();
  const items = $$('button:not(:disabled):not([hidden])', e.currentTarget), i = items.indexOf(document.activeElement);
  if (items.length) items[(i + (e.key === 'ArrowDown' ? 1 : items.length - 1)) % items.length].focus();
});
window.addEventListener('resize', () => closeFrameMenu());
$('#panel').addEventListener('scroll', () => closeFrameMenu(), true);

// rail (whole clip timeline with draggable segment)
function layoutRail() {
  const T = previewTarget(); if (!T) return;
  const c = T.clip; const p = T.pick; const w = $('#rail').clientWidth;
  $('#railSeg').hidden = !p;
  if (!p) return;
  const segW = Math.max(8, (p.frames / FPS / c.duration) * w);
  Object.assign($('#railSeg').style, { left: `${Math.min(w - segW, (p.in / c.duration) * w)}px`, width: `${segW}px` });
}
function updateHead() {
  const T = previewTarget(); if (!T) return;
  const w = $('#rail').clientWidth;
  $('#railHead').style.left = `${(video.currentTime / T.clip.duration) * w}px`;
}
(function railDrag() {
  const rail = $('#rail');
  let drag = null;
  let scrub = null;   // whole-clip mode: the rail is a plain scrubber
  const frameAt = (e) => { const c = target().clip; const r = rail.getBoundingClientRect(); return ((e.clientX - r.left) / r.width) * c.duration * FPS; };
  rail.addEventListener('pointerdown', (e) => {
    const T = target(); if (!T) return;
    if (T.mode !== 'full' && dateChangePending()) return;
    finishPreviewDrag = () => end(false);
    if (T.mode === 'full') {
      rail.setPointerCapture(e.pointerId);
      scrub = { clip: T.clip, wasPlaying: S.playing };
      video.pause();
      const seek = (ev) => seekFullFrame(T.clip, frameAt(ev));
      seek(e);
      scrub.seek = seek;
      return;
    }
    const p = selPick(); if (!p) return;
    rail.setPointerCapture(e.pointerId);
    const onSeg = e.target === $('#railSeg');
    drag = { pick: p, offset: onSeg ? frameAt(e) - p.inFrame : 0, wasPlaying: S.playing, moved: false };
    video.pause();
    move(e);
  });
  const move = (e) => {
    if (scrub) { if (target()?.clip === scrub.clip) scrub.seek(e); else scrub = null; return; }
    if (!drag) return;
    if (selPick() !== drag.pick) return end();
    const p = drag.pick; const c = clipOf(p);
    const f = Math.max(0, Math.min(maxInFrame(c, p.frames), Math.round(frameAt(e) - drag.offset)));
    if (f !== p.inFrame) {
      if (!drag.moved) { drag.moved = true; snapshot('rail-' + Date.now()); }   // a plain click on the segment is not an edit
      delete p.draft;
      p.inFrame = f; p.in = +(f / FPS).toFixed(4); layoutRail();
      $('#inpoint').innerHTML = `in <b>${fmtT(p.in)}</b> · f${p.inFrame}`;
    }
    if (video.readyState >= 1) video.currentTime = f / FPS + 0.25 / FPS;
  };
  rail.addEventListener('pointermove', move);
  const end = (resume = true) => {
    finishPreviewDrag = null;
    if (scrub) { const wp = resume && scrub.wasPlaying; scrub = null; if (wp) video.play().catch(() => {}); return; }
    if (!drag) return; const wp = resume && drag.wasPlaying && selPick() === drag.pick; drag = null;
    if (isCue()) { S.cue.in = +(S.cue.inFrame / FPS).toFixed(4); refresh(); } else { renumber(); scheduleSave(); refresh(); }
    if (wp) play(true);
  };
  rail.addEventListener('pointerup', () => end()); rail.addEventListener('pointercancel', () => end());
})();

// transport + fields
$$('[data-nudge]').forEach((b) => b.addEventListener('click', () => nudge(+b.dataset.nudge)));
function nudge(df) {
  const T = target(); if (!T) return;
  if (T.mode === 'full') { seekFullFrame(T.clip, shownFrame() + df); return; }
  const p = T.pick; setIn(p, p.inFrame + df); if (!S.playing) seekPreviewToIn();
}
function pickCurrent() {
  const T = target(); if (!T) return;
  if (T.mode === 'cue') pickCue();
  else if (T.mode === 'full') pickFromCard(T.clip);
}
$('#pickBtn').addEventListener('click', pickCurrent);
$('#playBtn').addEventListener('click', () => play(!S.playing));
$('#muteBtn').addEventListener('click', toggleMute);
function toggleMute() { S.muted = !S.muted; video.muted = S.muted; syncMuteBtn(); }
function syncMuteBtn() { const b = $('#muteBtn'); b.replaceChildren(speakerIcon(S.muted)); b.title = S.muted ? 'Unmute (M)' : 'Mute (M)'; b.setAttribute('aria-label', S.muted ? 'Unmute' : 'Mute'); }
syncMuteBtn();
// click the picture to play / pause (a drag of the crop window is not a click)
(function stageClick() {
  const stage = $('#stage'); let down = null;
  stage.addEventListener('pointerdown', (e) => { down = e.button === 0 ? { x: e.clientX, y: e.clientY } : null; }, true);
  stage.addEventListener('click', (e) => {
    const d = down; down = null;
    if (!d || Math.hypot(e.clientX - d.x, e.clientY - d.y) > 4) return;
    if (S.skim || !$('#stageMsg').hidden || !target()) return;
    play(!S.playing);
  });
})();
// The length buttons: 1 s, 1.5 s, 2 s and, when it is none of those, the project's length for a new pick.
function renderLenCtl() {
  const def = defFrames(), cur = selPick()?.frames;
  $$('#lenCtl button').forEach((b) => b.remove());
  $('#lenCtl .custom').before(...[...new Set([30, 45, 60, def])].sort((a, b) => a - b).map((f) => h('button', {
    'data-frames': f, class: f === cur ? 'on' : '', title: f === def ? "This project's length for a new pick (Settings → Timeline)" : null }, fmtLen(f))));
}
$('#lenCtl').addEventListener('click', (e) => { const b = e.target.closest('button'); if (b) setFrames(+b.dataset.frames); });
$('#lenFrames').addEventListener('change', (e) => setFrames(+e.target.value));
function setFrames(n) {
  const p = selPick(); if (!p || !n) return;
  n = Math.max(1, Math.min(300, Math.round(n)));
  mutate('len', () => { p.frames = n; p.inFrame = Math.min(p.inFrame, maxInFrame(clipOf(p), n)); });
}
