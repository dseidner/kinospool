'use strict';
// ------------------------------------------------------------------ proxies progress
let proxyTimer = null;
async function pollProxies() {
  clearTimeout(proxyTimer);
  if (!S.project || !S.month) return;
  const pid = S.project.id, month = S.month;   // the server keeps a batch per (project, month): ask for this tab's own
  try {
    const s = await api(`/api/proxies?project=${encodeURIComponent(pid)}&month=${encodeURIComponent(month)}`);
    if (S.project?.id !== pid || S.month !== month) return;   // moved on while asking: openMonth polls again
    const pill = $('#proxyPill');
    if (s.total && s.done < s.total) {
      pill.hidden = false;
      $('.bar i', pill).style.width = `${(100 * s.done) / s.total}%`;
      $('.num', pill).textContent = `${s.done}/${s.total}`;
      pill.title = s.active.length ? `Making preview for ${s.active.join(', ')}` : '';
      proxyTimer = setTimeout(pollProxies, 1500);
      return;
    }
    pill.hidden = true;
    if (!s.total) return;
    const failed = s.failed || {};
    for (const c of S.clips.values()) if (!c.proxyReady && !(c.name in failed)) c.proxyReady = true;
  } catch {
    if (S.project?.id === pid && S.month === month) proxyTimer = setTimeout(pollProxies, 4000);
  }
}

// ------------------------------------------------------------------ render
function updateRenderButtons(r) {
  S.renderGen = (S.renderGen || 0) + 1;   // what is shown from here on is newer than any answer syncRenderState still waits for
  const what = S.view.tab || S.view.label, play = $('#playRenderBtn');   // the tab's name: says the year when the range has two of this month
  $('#renderBtn .rb-what').textContent = ` ${what}`;
  $('#renderBtn').title = $('#pfRender').textContent = $('#pfRender').title = `Render ${what}`.trim();
  S.renderCurrent = !!r?.current;
  play.hidden = !r?.exists;
  play.classList.toggle('stale', !S.renderCurrent);   // a dot on the button: what it plays is not what a render would make now
  play.title = S.renderCurrent ? `Play the render of ${what}` : `Play the previous render of ${what}. It predates the current picks or project settings: render again to update it.`;
  play.setAttribute('aria-label', S.renderCurrent ? 'Play render' : 'Play previous render');
  S.renderMtime = r?.mtime;
}
$('#renderBtn').addEventListener('click', async () => {
  if (!S.project || !S.edits) return;
  if (!S.edits.picks.length) { toast('Pick some clips first'); return; }
  const month = S.month;
  try { await flushSave(); }
  catch (e) { toast('Cannot render: ' + e.message); return; }
  if (S.month !== month || S.opening) return;
  S.renderGen = (S.renderGen || 0) + 1;   // a render starts: an answer from before it is about the old file
  const request = ++renderRequest;
  openRenderModal(true);
  try { await api(pUrl(`/api/render/${month}`), { method: 'POST' }); } catch (e) { if (request === renderRequest) showRenderError(String(e)); return; }
  pollRender(month, request);
});
$('#pfRender').addEventListener('click', () => $('#renderBtn').click());
$('#playRenderBtn').addEventListener('click', () => { openRenderModal(false); showRenderedVideo(); });
function openRenderModal(progress) {
  $('#renderModal').hidden = false;
  $('#rmTitle').textContent = `${MONTH_NAMES[+S.month.slice(5) - 1]} ${S.month.slice(0, 4)}`;
  $('#rmProgress').hidden = !progress;
  $('#renderVideo').hidden = progress;
  $('#rmFoot').textContent = '';
  $('#rmBar').style.width = '0%';
  $('#rmMsg').className = 'rm-msg'; $('#rmMsg').textContent = 'Starting…';
}
let renderTimer = null, renderRequest = 0;
async function pollRender(month, request) {
  if (month !== S.month || request !== renderRequest) return;
  clearTimeout(renderTimer);
  const s = await api(pUrl(`/api/render/${month}`));
  if (month !== S.month || request !== renderRequest) return;
  $('#rmBar').style.width = `${Math.round(100 * (s.progress || 0))}%`;
  if (s.state === 'rendering' || s.state === 'queued') {
    $('#rmMsg').textContent = `${s.message || 'Rendering'} · ${s.segmentsDone}/${s.segmentsTotal} clips · ${Math.round(100 * (s.progress || 0))}% · ${Math.round(s.elapsed)} s`;
    renderTimer = setTimeout(pollRender, 700, month, request);
  } else if (s.state === 'done') {
    updateRenderButtons(s);
    const m = S.months.find((x) => x.month === S.month); if (m) { m.rendered = !!s.current; renderMonthNav(); }
    if (!$('#renderModal').hidden && !YR.open && !LC.open) showRenderedVideo(`${s.message} · Rendering took ${Math.round(s.elapsed)} s`);
  } else if (s.state === 'error') showRenderError(s.message);
}
function showRenderError(msg) { $('#rmMsg').className = 'rm-msg err'; $('#rmMsg').textContent = 'Render failed:\n' + msg; }
function showRenderedVideo(note) {
  video.pause();
  $('#rmProgress').hidden = true;
  const rv = $('#renderVideo'); rv.hidden = false;
  rv.src = pUrl(`/renders/${S.month}.mp4?t=${Date.now()}`);
  rv.play().catch(() => {});
  const stale = S.renderCurrent ? '' : 'Previous render — picks or project settings have changed. Render again to update. · ';
  $('#rmFoot').textContent = stale + (note ? note + ' · ' : '') + `${S.project.rendersFolder}/${S.month}.mp4`;
}
// Tab and native button activation must stay out of editors covered by a dialog or another editor.
// Each layer can itself open another one (Full → Long → Help). Remember
// keyboard activation separately: Escape makes even a clicked button :focus-visible.
const focusReturns = new Map();
function returnFocus(el, byKey) {
  if (!el?.isConnected || el.closest('[inert], [hidden]') || el.matches(':disabled') || !el.getClientRects().length) return;
  el.focus({ preventScroll: true });
  if (document.activeElement === el) keyFocus = byKey ? el : null;
}
function syncEditorFocus() {
  const modal = anyModal(), long = !$('#lc').hidden, full = !$('#yr').hidden, cull = !$('#cull').hidden;
  const covered = modal || long || full || cull;
  const layer = $('.modal:not([hidden])') || (long && $('#lc')) || (full && $('#yr')) || (cull && $('#cull'));
  if (layer && !focusReturns.has(layer)) {
    const el = layer.id === 'projectModal' ? $('#projBtn') : document.activeElement;
    focusReturns.set(layer, { el, byKey: layer.id === 'projectModal' ? !!keyFocus : el === keyFocus });
  }
  if (covered || S.opening || S.conflict) finishPreviewDrag?.();
  $('#editorConflicts').inert = modal;
  $('#monthConflict').inert = modal || long || full || !!S.opening;
  if (long || full) dropUndoToast();   // it is about the month, which they cover
  if (long && modal) LC.dragCancel?.();
  if (full && (long || modal)) YR.dragCancel?.();
  $('#top').inert = covered;
  for (const el of $$('main, #daystrip, #selBar, #ovPop, #frameMenu, #sugPop')) el.inert = covered || !!S.opening || S.conflict;
  $('.top-right').inert = !!S.opening;
  $('#toast').inert = modal || !!S.opening || S.conflict;
  $('#cull').inert = modal || long || full || !!S.opening || S.conflict;
  $('#yr').inert = modal || long;
  $('#lc').inert = modal;
  $('#settingsModal').inert = !$('#rejectedModal').hidden;   // it can open over Settings
  for (const [closed, { el, byKey }] of focusReturns) {
    if (!closed.hidden) continue;
    focusReturns.delete(closed);
    if (el !== document.body && (!layer || layer.contains(el))) returnFocus(el, byKey);
  }
  if (document.activeElement?.closest('[inert]')) /** @type {HTMLElement} */ (document.activeElement).blur();
}
const editorVisibility = new MutationObserver(syncEditorFocus);
for (const el of $$('.modal, #lc, #yr, #cull')) editorVisibility.observe(el, { attributes: true, attributeFilter: ['hidden'] });

function closeModals() {
  if (!$('#rejectedModal').hidden && setOpen()) {   // back to Settings
    $('#rejectedModal').hidden = true;
    syncEditorFocus();
    if (document.activeElement === document.body) $('#settingsModal [data-close]').focus();   // Review… was drawn again meanwhile
    return;
  }
  $$('.modal').forEach((m) => { m.hidden = true; });
  syncEditorFocus();
  const rv = $('#renderVideo'); rv.pause();
  if (S.playing && target() && !S.cull && !LC.open && !YR.open) video.play().catch(() => {});
}
$$('.modal').forEach((m) => m.addEventListener('click', (e) => { if (e.target === m || e.target.closest('[data-close]')) closeModals(); }));

