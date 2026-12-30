'use strict';
$('#rescanBtn').addEventListener('click', () => rescanMonth());
$('#showHidden').addEventListener('change', (e) => setSetting('showHidden', e.target.checked));
$('#cullBtn').addEventListener('click', () => (S.cull ? closeCull() : openCull()));
$('#pfCull').addEventListener('click', openCull);

// ------------------------------------------------------------------ keyboard
function appKey(e) {
  // WebKit treats an unhandled Backspace as Back, even while a dialog covers the page.
  if (e.key === 'Backspace' && (S.opening || anyModal()) && !document.activeElement?.matches('input, textarea, [contenteditable]')) e.preventDefault();
  if (e.key !== 'Escape' && anyModal()) {
    if (e.key === 'Tab' && !$('#helpModal').hidden) {
      e.preventDefault();
      $('#helpModal [data-close]').focus();
    }
    return;
  }
  if ((S.skim || SK.pending) && !['Shift', 'Meta', 'Alt', 'Control'].includes(e.key)) endSkim();   // keys act on the real selection
  if ((e.key === 'Enter' || e.key === ' ') && focusedByKey('button, input[type="checkbox"]')) return;   // tabbed to: let the browser activate the control
  if (e.target?.type === 'range' && focusedByKey('input') && (e.key.startsWith('Arrow') || e.key === 'Home' || e.key === 'End')) return;
  if (LC.open) { if (!anyModal()) lcKey(e); else if (e.key === 'Escape') closeModals(); return; }   // the long clips editor has its own keys
  if (YR.open) { if (!anyModal()) yrKey(e); else if (e.key === 'Escape') closeModals(); return; }   // so has the full video's editor
  const typing = ['INPUT', 'TEXTAREA', 'SELECT'].includes(document.activeElement?.tagName) && /** @type {HTMLInputElement} */ (document.activeElement).type !== 'range';
  if (e.key === 'Escape') {
    if (!$('#projMenu').hidden) { closeProjMenu(true); return; }
    if (!$('#frameMenu').hidden) { closeFrameMenu(true); return; }
    if (anyModal()) { closeModals(); return; }
    if (popOpen()) { closePop(); return; }
    if (typing) { /** @type {HTMLElement} */ (document.activeElement).blur(); return; }
    if (S.cull) { closeCull(); return; }
    if (draftJob) { cancelDraft(); return; }
    if (S.sel.size) { clearChosen(); return; }
    if (S.edits && !S.opening) select(null);
    return;
  }
  if (S.opening || (S.conflict && e.key.toLowerCase() !== 'y')) return;
  if (typing || setOpen() || !$('#projectModal').hidden || !$('#projMenu').hidden || !$('#frameMenu').hidden || $('#ovPop').contains(document.activeElement)) return;   // no shortcuts while typing, in Settings or in a popover
  const mod = e.metaKey || e.ctrlKey;
  if (mod && e.key.toLowerCase() === 'z') { e.preventDefault(); e.shiftKey ? doRedo() : doUndo(); return; }
  if (mod) return;
  if (S.cull) { cullKey(e); return; }
  if (!S.project && e.key !== '?' && e.key !== ',') return;   // no project open: only help and Settings
  const p = selPick();
  const T = target();
  switch (e.key) {
    case '?': $('#helpModal').hidden = false; break;
    case ',': openSettings(); break;
    case ' ': e.preventDefault(); if (T) play(!S.playing); break;
    case 'Enter': case 'p': case 'P': if (T && T.mode !== 'pick') { e.preventDefault(); pickCurrent(); } break;
    case 'z': case 'Z': if (T) toggleZoom(T.clip.name); break;
    case 'd': case 'D': if (!e.repeat) draftMonth(); break;
    case 'x': case 'X': openCull(); break;
    case 'l': case 'L': lcOpen(); break;
    case 'y': case 'Y': location.hash = 'year'; break;
    case 'n': case 'N': e.preventDefault(); jumpToTodo(e.shiftKey ? -1 : 1); break;
    case 'r': case 'R': rescanMonth(); break;
    case 'ArrowLeft': case 'ArrowRight': {
      if (!T) return; e.preventDefault();
      const dir = e.key === 'ArrowLeft' ? -1 : 1;
      if (e.altKey) { if (p) moveCrop('x', dir * 0.02); } else nudge(dir * (e.shiftKey ? 8 : 1));
      break;
    }
    case 'ArrowUp': case 'ArrowDown': case 'k': case 'j': {
      e.preventDefault();
      if (e.altKey && e.key.startsWith('Arrow')) { if (p) moveCrop('y', e.key === 'ArrowUp' ? -0.02 : 0.02); break; }
      const ps = S.edits?.picks; if (!ps?.length) return;
      const i = ps.findIndex((q) => q.id === S.selectedId);
      const up = e.key === 'ArrowUp' || e.key === 'k';
      const ni = i < 0 ? 0 : Math.max(0, Math.min(ps.length - 1, i + (up ? -1 : 1)));
      select(ps[ni].id, { restart: true, scroll: true });
      break;
    }
    case '1': setFrames(30); break;
    case '2': setFrames(60); break;
    case '3': setFrames(45); break;
    case '[': if (p) setZoom(p.crop.zoom - 0.05); break;
    case ']': if (p) setZoom(p.crop.zoom + 0.05); break;
    case 'c': case 'C': centerCrop(); break;
    case 'w': case 'W': toggleFit(); break;
    case 'o': case 'O': S.outputView = !S.outputView; refresh(); break;
    case 'm': case 'M': toggleMute(); break;
    case 'f': case 'F': scrollToSelected(); break;
    case 'Delete': case 'Backspace': if (realSel()) { e.preventDefault(); removePick(p.id); } break;
  }
}

// ------------------------------------------------------------------ culling center
// A big grid of every pick (its first frame, cropped as it will render) plus a
// month player that plays straight through the picks from the preview files.
const MP = { cur: null, playing: false, vids: [$('#mpA'), $('#mpB')], active: 0, token: 0, loaded: [null, null] };
const cullCards = new Map();

function openCull() {
  if (!S.edits || S.conflict || document.body.classList.contains('empty-project')) return;
  if (draftJob) cancelDraft();
  endSkim(false);
  audioInit();
  S.cull = true;
  video.pause();
  $('#cull').hidden = false;
  document.body.classList.add('culling'); $('#cullBtn').setAttribute('aria-pressed', 'true');
  if (!MP.cur || !S.edits.picks.some((p) => p.id === MP.cur)) MP.cur = realSel()?.id || S.edits.picks[0]?.id || null;
  renderCull();
  mpShow(MP.cur);
  $(`.ccard[data-id="${MP.cur}"]`)?.scrollIntoView({ block: 'center' });
}
function closeCull() {
  mpStop();
  S.cull = false;
  draftsSeen.clear();
  $('#cull').hidden = true;
  document.body.classList.remove('culling'); $('#cullBtn').setAttribute('aria-pressed', 'false');
  cullLoopSync();
  if (MP.cur && S.edits.picks.some((p) => p.id === MP.cur)) select(MP.cur, { restart: true, scroll: true });
  else refresh({ reloadPreview: true });
}
$('#cullClose').addEventListener('click', closeCull);
$('#mpPlay').addEventListener('click', () => (MP.playing ? mpStop() : mpPlayFrom(MP.cur)));
$('#mpPrev').addEventListener('click', () => mpStep(-1));
$('#mpNext').addEventListener('click', () => mpStep(1));
$('#mpRemove').addEventListener('click', () => MP.cur && cullRemove(MP.cur));
$('#mpEdit').addEventListener('click', () => MP.cur && cullEdit(MP.cur));
$('#cullFromStart').addEventListener('click', () => { const f = S.edits.picks[0]; if (f) mpPlayFrom(f.id, true); });

// Size an element (img/video, showing the full upright frame) inside the output-aspect box
// so that exactly the pick's crop window fills the box.
function placeCropped(el, box, c, crop) {
  const r = cropRect(c, crop);
  const W = box.clientWidth || 1;
  const sc = W / r.w;
  Object.assign(el.style, { width: `${c.upright_w * sc}px`, height: `${c.upright_h * sc}px`, left: `${-r.x * sc}px`, top: `${-r.y * sc}px` });
}

function renderCull() {
  const picks = S.edits.picks;
  const total = picks.reduce((a, p) => a + p.frames, 0) / FPS;
  const over = picks.length - S.target;
  $('#cullStats').replaceChildren(
    h('b', {}, picks.length), ` picks · ${fmtClock(total)}${S.target ? ` · target ~${S.target}` : ''}`,
    picks.length && S.target ? h('span', { class: over > 3 ? 'over' : over < -3 ? 'under' : 'ok' },
      over > 3 ? ` · ${over} to cut` : over < -3 ? ` · ${-over} under target` : ' · on target') : '');
  const grid = $('#cullGrid');
  renderDrafts();
  if (!picks.length) { grid.replaceChildren(h('div', { class: 'loading-big' }, 'No picks yet. Go back to the month to choose some.')); cullCards.clear(); renderLevels(); return; }
  const seen = new Set();
  const els = picks.map((p) => {
    seen.add(p.id);
    let el = cullCards.get(p.id);
    const c = clipOf(p);
    const key = `${p.source}|${p.inFrame}|${p.crop.x}|${p.crop.y}|${p.crop.zoom}|${p.frames}|${p.fit || ''}|${isSmooth(p, c)}`;
    if (!el) {
      const img = h('img', { loading: 'lazy', draggable: 'false', alt: '' });
      const label = h('img', { class: 'label-img clabel', alt: '', hidden: true, draggable: 'false' });
      const box = h('div', { class: 'cthumb' }, img, label, h('span', { class: 'cgain', title: 'Audio gain for this pick' }));
      el = h('div', { class: 'ccard', dataset: { id: p.id }, onclick: () => cullSelect(p.id), ondblclick: () => cullEdit(p.id) },
        box,
        h('div', { class: 'cmeta' }, h('span', { class: 'cord' }), h('span', { class: 'cwhen' }), h('span', { class: 'clen' })),
        h('button', { class: 'cx', title: 'Remove this pick (Delete)', onclick: (e) => { e.stopPropagation(); cullRemove(p.id); } }, '✕'));
      el._img = img; el._box = box; el._label = label;
      cullCards.set(p.id, el);
    }
    if (el._key !== key) {
      el._key = key;
      el._img.onload = () => placeFramed(el._img, el._box, c, p);
      el._img.src = `/api/frame/${encodeURIComponent(p.source)}?f=${p.inFrame}`;
      if (el._img.complete) placeFramed(el._img, el._box, c, p);
    }
    setLabelImg(el._label, pickLabel(p), 240);
    $('.cord', el).textContent = p.order;
    $('.cwhen', el).textContent = `${+c.date.slice(8)} · ${c.time.slice(0, 5)}`;
    $('.clen', el).textContent = p.frames !== defFrames() ? `${(p.frames / FPS).toFixed(2).replace(/0$/, '')}s` : '';
    $('.cgain', el).textContent = gainOf(p) ? fmtDb(gainOf(p)) : '';
    el.classList.toggle('cur', p.id === MP.cur);
    el.classList.toggle('live', c.live);
    el.classList.toggle('draft', !!p.draft);
    return el;
  });
  for (const id of [...cullCards.keys()]) if (!seen.has(id)) cullCards.delete(id);
  grid.replaceChildren(...els);
  layoutCull();
  cullLoopSync();
  renderMpInfo();
  levelsCheck();
  mpApplyGains();
}
function layoutCull() {
  if (!S.cull) return;
  for (const p of S.edits.picks) {
    const el = cullCards.get(p.id); if (!el) continue;
    if (el._img.naturalWidth) placeFramed(el._img, el._box, clipOf(p), p);
    const lv = CL.vids.get(p.id); if (lv) placeFramed(lv.v, el._box, clipOf(p), p, false);
  }
  mpLayout();
}

// --- the grid on a loop: each pick on screen plays its own second (or however long it is) over its still, silently.
// Only the cards in view have a <video> (at most CL.MAX at once; the rest stay stills), and the loops hold still
// while the month player plays. What a card plays is a small file of just its pick (/api/loop), which holds the
// pick several times over and has a silent sound track, both so that no frame is lost where it starts again. The switch in the culling center's head turns it off (setting cullLoop).
const CL = { vids: new Map(), seen: new Set(), io: null, raf: 0, MAX: 36 };
function cullLoopSync() {
  const on = !!S.cull && !!S.edits && !!setting('cullLoop');
  if (on && !CL.io) CL.io = new IntersectionObserver((es) => {
    for (const e of es) {
      const id = /** @type {HTMLElement} */ (e.target).dataset.id;
      if (e.isIntersecting) CL.seen.add(id); else CL.seen.delete(id);
    }
    cullLoopSync();
  }, { root: $('#cullGrid'), rootMargin: '80px 0px' });
  const want = new Map();
  if (on) for (const p of S.edits.picks) {
    const el = cullCards.get(p.id); if (!el) continue;
    CL.io.observe(el);
    if (CL.seen.has(p.id) && want.size < CL.MAX) want.set(p.id, p);
  }
  for (const [id, lv] of CL.vids) {
    const p = want.get(id);
    if (p && lv.key === cullCards.get(id)._key && lv.v.isConnected) { lv.p = p; continue; }
    lv.v.pause(); lv.v.removeAttribute('src'); lv.v.load(); lv.v.remove();   // gives its decoder back
    CL.vids.delete(id);
  }
  for (const [id, p] of want) {
    if (CL.vids.has(id)) continue;
    const el = cullCards.get(id), c = clipOf(p);
    const v = h('video', { class: 'cvid', preload: 'auto' });
    v.muted = true; v.loop = true; v.playsInline = true; v.disablePictureInPicture = true;
    const lv = { v, p, key: el._key };
    v.addEventListener('loadedmetadata', () => { placeFramed(v, el._box, c, lv.p, false); }, { once: true });
    v.addEventListener('loadeddata', () => v.classList.add('on'), { once: true });   // shown once it has the pick's first frame
    v.src = loopUrl(p);
    el._img.after(v);
    CL.vids.set(id, lv);
  }
  if (!on) { CL.io?.disconnect(); CL.io = null; CL.seen.clear(); }
  if (CL.vids.size && !CL.raf) CL.raf = requestAnimationFrame(cullLoopTick);
}
function cullLoopTick() {
  CL.raf = 0;
  if (!CL.vids.size) return;
  for (const { v } of CL.vids.values()) {
    if (!v.classList.contains('on')) continue;
    if (MP.playing) { if (!v.paused) v.pause(); continue; }
    if (v.paused) v.play().catch(() => {});
  }
  CL.raf = requestAnimationFrame(cullLoopTick);
}
$('#cullLoop').addEventListener('change', (e) => { setSetting('cullLoop', e.target.checked); e.target.blur(); });   // so Space is play/pause again, not the switch
function observeCullLayout() {
  const observer = new ResizeObserver(layoutCull);
  observer.observe($('#cullGrid'));
  observer.observe($('#mpStage'));   // height can change independently of the grid's width
}
observeCullLayout();

function renderMpInfo() {
  const p = S.edits.picks.find((q) => q.id === MP.cur);
  renderDrafts();
  setLabelImg($('#mpLabel'), pickLabel(p), $('#mpStage').clientWidth * devicePixelRatio);   // the label of the pick on show
  if (!p) { $('#mpInfo').textContent = ''; return; }
  const c = clipOf(p);
  $('#mpInfo').replaceChildren(h('b', {}, `#${p.order}`), ` of ${S.edits.picks.length} · ${S.view.label} ${+c.date.slice(8)} · ${c.time.slice(0, 5)}`,
    c.live ? h('span', { class: 'badge live' }, 'LIVE') : '');
  $('#mpPlay').textContent = MP.playing ? '❚❚ Pause' : '▶ Play from here';
  $$('.ccard').forEach((el) => el.classList.toggle('cur', el.dataset.id === MP.cur));
  renderLevels();
}

function cullSelect(id) {
  MP.cur = id;
  if (MP.playing) mpPlayFrom(id); else mpShow(id);
  renderMpInfo();
}
function cullEdit(id) { MP.cur = id; closeCull(); }
function cullRemove(id) {
  const picks = S.edits.picks;
  const idx = picks.findIndex((p) => p.id === id);
  if (idx < 0) return;
  const wasCur = MP.cur === id;
  const next = picks[idx + 1] || picks[idx - 1] || null;
  const wasPlaying = MP.playing;
  if (wasCur) mpStop();
  // The card's × can cut a different pick from the one playing.
  listMutate(null, () => { picks.splice(idx, 1); }, { cutId: id });
  if (S.selectedId === id) S.selectedId = null;
  toast(`Cut 1 · ${S.edits.picks.length} left`, 'Undo', doUndo);
  if (wasCur) {
    MP.cur = next?.id || null;
    if (MP.cur && wasPlaying) mpPlayFrom(MP.cur); else mpShow(MP.cur);
  }
  renderMpInfo();
}
function mpStep(d) {
  const picks = S.edits.picks;
  const i = picks.findIndex((p) => p.id === MP.cur);
  const n = picks[Math.max(0, Math.min(picks.length - 1, i + d))];
  if (n) cullSelect(n.id);
  $(`.ccard[data-id="${MP.cur}"]`)?.scrollIntoView({ block: 'nearest' });
}

// --- month player: two <video>s, the next pick preloads while one plays
function mpLayout() {
  const p = S.edits?.picks.find((q) => q.id === MP.cur);
  for (let k = 0; k < 2; k++) {
    const v = MP.vids[k]; const lp = MP.loaded[k] && S.edits.picks.find((q) => q.id === MP.loaded[k].id);
    if (lp) placeFramed(v, $('#mpStage'), clipOf(lp), lp, false);
  }
  mpFitBg();
  return p;
}
function mpLoad(k, p) {
  // Loads pick p into video k and seeks to its first frame. Resolves when ready.
  const v = MP.vids[k];
  const c = clipOf(p);
  MP.loaded[k] = { id: p.id, ready: false };
  mpApplyGain(k, p);
  const mine = MP.loaded[k];
  placeFramed(v, $('#mpStage'), c, p, false);
  return /** @type {Promise<void>} */ (new Promise((resolve) => {
    const seek = () => {
      if (MP.loaded[k] !== mine) { resolve(); return; }
      const onSeeked = () => { v.removeEventListener('seeked', onSeeked); mine.ready = true; resolve(); };
      v.addEventListener('seeked', onSeeked);
      v.currentTime = p.inFrame / FPS + 0.25 / FPS;
    };
    const url = proxyUrl(c);
    if (v.dataset.src !== url) {
      v.dataset.src = url;
      v.src = url;
      v.addEventListener('loadedmetadata', seek, { once: true });
    } else if (v.readyState >= 1) seek();
    else v.addEventListener('loadedmetadata', seek, { once: true });
  }));
}
function mpVisible(k) { MP.vids.forEach((v, i) => v.classList.toggle('on', i === k)); MP.active = k; mpFitBg(); }
// The stage's fit background belongs to the video on show (the other one is preloading the next pick).
function mpFitBg() {
  const k = MP.active, lp = MP.loaded[k] && S.edits?.picks.find((q) => q.id === MP.loaded[k].id);
  fitBackground($('#mpStage'), isFit(lp) ? MP.vids[k] : null);
}
MP.vids.forEach((v) => watchFitVideo(v, $('#mpStage')));
async function mpShow(id) {
  const p = S.edits.picks.find((q) => q.id === id);
  $('#mpEmpty').hidden = !!p;
  const t = ++MP.token;
  if (!p) {
    MP.vids.forEach((v) => v.classList.remove('on'));
    mpFitBg();
    return;
  }
  const k = MP.active;
  await mpLoad(k, p);
  if (t !== MP.token) return;
  MP.vids[k].pause();
  mpVisible(k);
}
async function mpPlayFrom(id, restart = false) {
  const picks = S.edits.picks;
  let p = picks.find((q) => q.id === id) || picks[0];
  if (!p) return;
  const t = ++MP.token;
  MP.playing = true;
  MP.cur = p.id;
  renderMpInfo();
  let k = MP.active;
  const finished = MP.vids[k].currentTime >= (p.inFrame + p.frames - 0.5) / FPS;
  if (restart || finished || MP.loaded[k]?.id !== p.id || !MP.loaded[k].ready) await mpLoad(k, p);
  while (t === MP.token) {
    const v = MP.vids[k];
    mpVisible(k);
    MP.vids[1 - k].pause();
    v.muted = S.muted;
    MP.cur = p.id;
    renderMpInfo();
    $(`.ccard[data-id="${p.id}"]`)?.scrollIntoView({ block: 'nearest', behavior: 'smooth' });
    v.play().catch(() => {});
    const i = S.edits.picks.findIndex((q) => q.id === p.id);
    const next = S.edits.picks[i + 1] || null;
    const preload = next ? mpLoad(1 - k, next) : Promise.resolve();
    const end = (p.inFrame + p.frames) / FPS;
    await /** @type {Promise<void>} */ (new Promise((resolve) => {
      const tick = () => {
        if (t !== MP.token) return resolve();
        // still-picked check: a pick cut while playing ends right away
        if (!S.edits.picks.some((q) => q.id === p.id) || v.currentTime >= end - 0.5 / FPS || v.ended) return resolve();
        requestAnimationFrame(tick);
      };
      requestAnimationFrame(tick);
    }));
    if (t !== MP.token) return;
    if (!next) { v.pause(); MP.playing = false; renderMpInfo(); return; }
    await preload;
    if (t !== MP.token) return;
    v.pause();
    p = S.edits.picks.find((q) => q.id === next.id) || next;
    k = 1 - k;
  }
}
function mpStop() {
  MP.token++;
  MP.playing = false;
  MP.vids.forEach((v) => v.pause());
  renderMpInfo();
}

function cullKey(e) {
  switch (e.key) {
    case ' ': e.preventDefault(); MP.playing ? mpStop() : mpPlayFrom(MP.cur); break;
    case 'ArrowRight': case 'ArrowDown': e.preventDefault(); mpStep(e.key === 'ArrowDown' ? cullCols() : 1); break;
    case 'ArrowLeft': case 'ArrowUp': e.preventDefault(); mpStep(e.key === 'ArrowUp' ? -cullCols() : -1); break;
    case 'k': case 'K': if (!e.repeat) keepDraft(); break;
    case 's': case 'S': if (!e.repeat) swapDraft(); break;
    case 'Delete': case 'Backspace': case 'x': e.preventDefault(); if (MP.cur) cullRemove(MP.cur); break;
    case 'Enter': case 'e': e.preventDefault(); if (MP.cur) cullEdit(MP.cur); break;
    case 'Home': e.preventDefault(); { const f = S.edits.picks[0]; if (f) cullSelect(f.id); } break;
    case 'm': case 'M': toggleMute(); MP.vids.forEach((v) => { v.muted = S.muted; }); break;
    case '?': $('#helpModal').hidden = false; break;
    case ',': openSettings(); break;
    case '-': case '_': e.preventDefault(); nudgeGain(-1); break;
    case '=': case '+': e.preventDefault(); nudgeGain(1); break;
  }
}
function cullCols() {
  const cards = $$('.ccard'); if (cards.length < 2) return 1;
  const top = cards[0].offsetTop; let n = 0;
  for (const c of cards) { if (c.offsetTop !== top) break; n++; }
  return Math.max(1, n);
}

