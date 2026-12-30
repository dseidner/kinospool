'use strict';
// ------------------------------------------------------------------ settings
// One declarative list. Each entry is rendered in the Settings modal (unless
// hidden), stored under one localStorage key and applied at once on change.
// To add one: push {key, label, desc, type: 'bool' | 'choice', options?, def, apply?}.
const SETTINGS = [
  { key: 'hoverSkim', label: 'Hover to skim', type: 'bool', def: true,
    desc: "Moving the mouse across a clip's frames (or the thin bar under them) shows that moment in the preview, paused and muted. Clicking previews that second until you move on; leaving the frames goes back to what was playing.",
    apply: (on) => { if (!on) endSkim(); } },
  { key: 'showSug', label: '✦ Show suggestions', type: 'bool', def: true, legacy: /** @type {const} */ (['osad.showSug', (v) => v !== '0']),
    desc: 'Show the ✦ suggested seconds on clips in months that have been analysed. Same as the switch above the clips.',
    apply: (on) => { S.showSug = on; $('#showSug').checked = on; hideSugPop(); if (S.edits) { renderSuggestUI(); refresh(); } } },
  { key: 'showHidden', label: 'Show removed clips', type: 'bool', def: false, legacy: /** @type {const} */ (['osad.showHidden', (v) => !!v]),
    desc: 'Show clips you removed from the timeline, dimmed, with a restore button. Same as the switch above the clips.',
    apply: (on) => { S.showHidden = on; $('#showHidden').checked = on; document.body.classList.toggle('show-hidden', on); if (S.edits) refresh(); } },
  { key: 'cullLoop', type: 'bool', def: true, hidden: true,   // culling center: each pick plays on a loop in the grid
    apply: (on) => { $('#cullLoop').checked = on; if (S.cull) cullLoopSync(); } },   // only the open culling center has loops to start or stop
  { key: 'levelsOpen', type: 'bool', def: true, hidden: true,   // culling center: audio levels panel expanded
    apply: (on) => { $('#levels').classList.toggle('open', on); } },
];
const SETTINGS_KEY = 'osad.settings';
const settingVals = {};
const settingDef = (k) => SETTINGS.find((d) => d.key === k);
const settingOk = (d, v) => (d.type === 'bool' ? typeof v === 'boolean' : (d.options || []).some((o) => o.value === v));
const setting = (k) => settingVals[k];
function storeSettings() { try { localStorage.setItem(SETTINGS_KEY, JSON.stringify(settingVals)); } catch {} }
function loadSettings() {
  let saved = {};
  try { saved = JSON.parse(localStorage.getItem(SETTINGS_KEY) || '{}') || {}; } catch {}
  let migrated = false;
  for (const d of SETTINGS) {
    if (!(d.key in saved) && d.legacy) {   // one-time move of an older standalone key
      try { const v = localStorage.getItem(d.legacy[0]); if (v != null) { saved[d.key] = d.legacy[1](v); migrated = true; localStorage.removeItem(d.legacy[0]); } } catch {}
    }
    settingVals[d.key] = settingOk(d, saved[d.key]) ? saved[d.key] : d.def;
  }
  if (migrated) storeSettings();
  for (const d of SETTINGS) d.apply?.(settingVals[d.key]);
}
function setSetting(k, v) {
  const d = settingDef(k);
  if (!d || !settingOk(d, v)) return;
  settingVals[k] = v;
  storeSettings();
  d.apply?.(v);
  if (!$('#settingsModal').hidden) renderSettings();
}
function renderSettings() {
  $('#settingsList').replaceChildren(...SETTINGS.filter((d) => !d.hidden).map((d) => {
    const v = setting(d.key);
    const txt = h('div', { class: 'set-txt' }, h('div', { class: 'set-label' }, d.label), d.desc ? h('div', { class: 'set-desc' }, d.desc) : null);
    if (d.type === 'bool') {
      return h('label', { class: 'set-row' }, txt, h('span', { class: 'toggle' },
        h('input', { type: 'checkbox', checked: v, onchange: (e) => setSetting(d.key, e.target.checked) }), h('span', { class: 'sw' })));
    }
    return h('div', { class: 'set-row' }, txt, h('select', { onchange: (e) => setSetting(d.key, d.options[e.target.selectedIndex].value) },
      d.options.map((o) => h('option', { selected: o.value === v }, o.label))));
  }));
}

// ------------------------------------------------------------------ settings modal: library, people, cameras, timeline
// These live on the server: the library's in library/settings.json (GET/PUT /api/settings, partial PUT), and the two that
// belong to the project (which clips to show, video quality) in its project.json (PUT /api/p/<id>/project). Every control saves on
// change; a 400 {error} shows next to the control that caused it. Preferences are the browser-only SETTINGS above.
const SM = { tab: 'library', cfg: null, cat: null, scan: null, err: {}, draft: {}, confirm: null, picking: false, noPicker: false,
  watching: /** @type {Promise<void> | null} */ (null), own: false, loadErr: null };
const SET_TABS = ['library', 'people', 'cameras', 'timeline', 'label', 'render', 'storage', 'prefs'];
const PALETTE = ['#6aa8ff', '#ff7eb6', '#64d6a8', '#ffb547', '#b18cff', '#ff8a5c', '#5fd3e0', '#e6d75a', '#c3c8d2'];
try { const t = localStorage.getItem('osad.settingsTab'); if (SET_TABS.includes(t)) SM.tab = t; } catch {}
const plural = (n, w, ws = w + 's') => `${(n ?? 0).toLocaleString()} ${n === 1 ? w : ws}`;
const jsonReq = (method, body) => ({ method, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
const setOpen = () => !$('#settingsModal').hidden;
async function apiJson(url, opts) {   // like api(), but a 400 {error} becomes just its message
  const r = await editorFetch(url, opts);
  const txt = await r.text();
  let d = null; try { d = JSON.parse(txt); } catch {}
  if (!r.ok) throw new Error(d?.error || `${r.status} ${txt}`);
  return d;
}
const ago = (t) => {
  const s = Date.now() / 1000 - t;
  return s < 60 ? 'just now' : s < 3600 ? `${Math.round(s / 60)} min ago` : s < 86400 ? `${Math.round(s / 3600)} h ago` : new Date(t * 1000).toLocaleString();
};
const errEl = (k) => (SM.err[k] ? h('div', { class: 'set-err', role: 'alert' }, SM.err[k]) : null);
const enterBlurs = (e) => { if (e.key === 'Enter') e.target.blur(); };
const draftInput = (k, attrs = {}) => h('input', { class: 'set-in', type: 'text', 'data-k': k, autocomplete: 'off', spellcheck: 'false', ...attrs,
  value: SM.draft[k] ?? attrs.value ?? '', oninput: (e) => { SM.draft[k] = e.target.value; } });

function openSettings(tab) {
  if (!S.dataFolder) { toast('Settings live in the data folder: make it first'); return; }
  endSkim();
  SM.err = {}; SM.confirm = null; SM.draft = {};
  $('#settingsModal').hidden = false;
  showSetTab(SET_TABS.includes(tab) ? tab : SM.tab);
  loadSettingsData();
}
function showSetTab(t) {
  SM.tab = t; SM.confirm = null;
  try { localStorage.setItem('osad.settingsTab', t); } catch {}
  $$('#setNav button').forEach((b) => b.classList.toggle('on', b.dataset.tab === t));
  $$('#setMain .set-sec').forEach((sec) => { sec.hidden = sec.dataset.sec !== t; });
  $('#setMain').scrollTop = 0;
  if (t === 'storage') loadStorage();
  renderSet();
}
$$('#setNav button').forEach((b) => b.addEventListener('click', () => showSetTab(b.dataset.tab)));
$('#settingsBtn').addEventListener('click', () => openSettings());

async function loadSettingsData() {
  try {
    const [cfg, cat, scan] = await Promise.all([api('/api/settings'), api('/api/catalog'), api('/api/scan')]);
    Object.assign(SM, { cfg, cat, scan, loadErr: null });
  } catch (e) { SM.loadErr = e.message; }
  renderSet();
  if (SM.scan?.state === 'scanning') watchScan(SM.scan, false);
}
async function loadCatalog() { try { SM.cat = await api('/api/catalog'); } catch {} }

// Re-render the open section; a focused text field (data-k) keeps its focus and caret.
function renderSet() {
  if (!setOpen()) return;
  if (SM.tab === 'prefs') { renderSettings(); return; }
  const el = $(`#setMain [data-sec="${SM.tab}"]`);
  const a = /** @type {HTMLInputElement} */ (document.activeElement), k = el.contains(a) ? a.dataset.k : null;
  if (k && a.type === 'date' && k in SM.draft) return;   // half typed: a new field would start again at its first part. Leaving it renders
  const sel = k && a.selectionStart != null ? [a.selectionStart, a.selectionEnd] : null;
  const top = $('#setMain').scrollTop;
  SM.rendering = true;   // a field being replaced is not a field being left: no blur-save
  if (!SM.cfg) el.replaceChildren(h('div', { class: 'sec-intro' }, SM.loadErr ? 'Could not load settings: ' + SM.loadErr : 'Loading…'));
  else el.replaceChildren(...{ library: secLibrary, people: secPeople, cameras: secCameras, timeline: secTimeline, label: secLabel, render: secRender, storage: secStorage }[SM.tab]().filter((x) => x));
  SM.rendering = false;
  $('#setMain').scrollTop = top;
  const n = k && el.querySelector(`[data-k="${CSS.escape(k)}"]`);
  if (n) { n.focus(); if (sel) try { n.setSelectionRange(...sel); } catch {} }
}

// Save a partial settings change. Returns true when saved; on a 400 the message shows at errKey.
async function putSettings(patch, errKey, { reload = true } = {}) {
  delete SM.err[errKey];
  try {
    if (patch.homeTimezone || patch.folders) await flushSave();
    SM.cfg = await apiJson('/api/settings', jsonReq('PUT', patch));
  } catch (e) { SM.err[errKey] = e.message; renderSet(); return false; }
  await loadCatalog();
  renderSet();
  if (reload) reloadView();
  return true;
}
// The same for the open project's own settings: {start, end}, {dayStartsAt}, {video: {show}} or {video: {renderQuality}}.
// A new day-start hour moves clips (and their picks) between months on the server: the open month is then taken
// fresh from it, and the undo steps that could bring the old lists back are dropped.
async function putProject(patch, errKey) {
  delete SM.err[errKey];
  // the range and the day start decide which months and days exist: the open month's pending edits (and the full
  // video's) are saved first, while the month they belong to is still certainly a month of the project
  const remaps = ['start', 'end', 'dayStartsAt'].some((k) => k in patch);
  let moved;
  try {
    if (patch.video?.aspect) await flushAll();
    if (remaps) { if (S.month) await flushSave(); if (YR.open) await yrFlush(); }
    ({ moved, ...S.project } = await apiJson(pUrl('/api/project'), jsonReq('PUT', patch)));
  } catch (e) { SM.err[errKey] = e.message; renderSet(); return false; }
  if (patch.video?.aspect) { location.reload(); return true; }
  renderSet(); renderProjBtn();
  if (patch.video?.defaultFrames) renderLenCtl();
  if ((patch.video?.label || patch.video?.fitBackground) && LC.open) { lcLayoutStage(); lcSyncTitleImg(); }   // the long clip's label and fit background are the project's
  if (!remaps) { reloadView(); return true; }
  try { await loadMonths(); await openOrFirst({ rescan: true, markNew: false, fresh: true, resetUndo: true }); }
  catch (e) { toast('Could not refresh the timeline: ' + e.message); }
  if (YR.open) yrPoll();   // the full video's editor lists the project's months
  const clips = (moved || []).filter((m) => m.picks), picks = clips.reduce((n, m) => n + m.picks, 0);
  if (picks) toast(`${plural(picks, 'pick')} moved to another month with ${clips.length === 1 ? 'its clip' : 'their clips'}`);
  return true;
}
// Open the month that is open, or, when the project no longer has it or it has no clips left (the range or the day
// start changed), the first month that has some. The month being left was saved by whoever changed the project
// (putProject) or has nothing unsaved; from here nothing of it may be saved any more, it may not exist.
async function openOrFirst(opts) {
  if (S.conflict) return;
  const has = (m) => S.months.some((x) => x.month === m && monthAvailable(x));
  if (S.month && has(S.month)) return openMonth(S.month, opts);
  const m = firstMonth();
  if (!S.month && !m) { showEmptyLibrary(); return null; }   // the folders or the library dates may have changed
  S.dirty = false; clearTimeout(S.saveTimer);
  if (S.cull) closeCull();                        // it shows the month being left
  const hash = (v) => { if (!YR.open) history.replaceState(null, '', '#' + v); };   // the full video's editor keeps its own (#year)
  if (m) { hash(m); return openMonth(m); }
  // no month of the project has clips: back to the state before any month was opened, with nothing left on screen
  leaveDraftMonth();
  clearTimeout(sugTimer);
  clearTimeout(proxyTimer);
  $('#proxyPill').hidden = true;
  endSkim(false); closePop(); video.pause();
  S.month = null; S.view = { days: [], label: '', orientation: S.project.orientation }; S.target = 0;
  S.edits = { picks: [], hidden: [], customOrder: false }; S.clips = new Map(); S.orphans = []; S.orphanWhy = {};
  S.selectedId = null; S.cue = null; S.full = null; S.zoomed = new Set(); S.undo = []; S.redo = []; S.sel.clear(); S.selAnchor = null; S.sug = null;
  hash('');
  renderMonthNav();
  showEmptyLibrary();
  $('#daystrip').replaceChildren();
  refresh({ reloadPreview: true });
  updateRenderButtons(null); $('#panelFoot').inert = true;
  setSaveState('');
  S.edits = null; S.view = null;                  // as at start-up with no clips: nothing to edit, nothing to save
  return null;
}
function showEmptyLibrary(none = false) {
  document.body.classList.add('empty-project');
  $('#days').replaceChildren(emptyLibraryNotice(none));
}
function emptyLibraryNotice(none = false) {
  const range = none ? null : S.libraryRange;
  const dates = (r) => r.start === r.end ? fmtDay(r.start) : fmtRange(r);
  const message = none ? 'The app does not know where your clips are yet. Add the folder you keep them in.'
    : range ? `${plural(range.count, 'clip')} in the library (${dates(range)}). None in this project’s dates (${dates(S.project)}).`
      : `No clips from ${fmtRange(S.project)} found in the library folders.`;
  return h('div', { class: 'loading-big' }, message,
    h('div', { style: { marginTop: '16px' } },
      h('button', { class: 'btn primary', onclick: () => openSettings(range ? 'timeline' : 'library') },
        range ? 'Change the project’s dates' : none ? 'Add a folder' : 'Open Settings')));
}

// Bring the app behind the modal up to date (people, month list, current month) without losing the edit state:
// the same path the Scan button uses. Bursts of changes are coalesced into one reload.
const VR = { timer: null, running: false, again: false, markNew: false };
function reloadView(markNew = false) {
  VR.markNew ||= markNew;
  clearTimeout(VR.timer);
  VR.timer = setTimeout(runReloadView, 200);
}
async function runReloadView() {
  if (!S.project) return;   // no project open: no month view to bring up to date
  if (VR.running) { VR.again = true; return; }
  VR.running = true;
  const markNew = VR.markNew; VR.markNew = false;
  try {
    await loadPeople();
    await loadMonths();
    await openOrFirst({ rescan: true, markNew });   // nothing open (no clips before), or the month left the range: the first with clips
  } catch (e) { toast('Could not refresh the timeline: ' + e.message); }
  finally { VR.running = false; if (VR.again) { VR.again = false; runReloadView(); } }
}

// ---- library folders + scan
async function settingsScan() {
  delete SM.err.scan;
  if (S.project && !S.month) $('#days').replaceChildren(h('div', { class: 'loading-big' }, 'Scanning the library folders for clips…'));
  try {
    await flushSave();
    await watchScan(await api('/api/scan', { method: 'POST' }), true);
    reportRejected(true);
  } catch (e) { SM.err.scan = e.message; renderSet(); }
  if (SM.err.scan && S.project && !S.month) {
    showEmptyLibrary();
    toast('Scan failed: ' + SM.err.scan);
  }
}
async function watchScan(s, own) {
  SM.scan = s;
  if (own) SM.own = true;
  if (SM.watching) {   // wait for that one, then for what was asked here (the server may run it as a second pass)
    await SM.watching;
    if (own) await watchScan(await api('/api/scan'), true);
    return;
  }
  SM.watching = followScan(s);
  await SM.watching;
}
async function followScan(s) {
  renderSet();
  try {
    const r = await waitForScan(s, (x) => { SM.scan = x; if (SM.tab === 'library') renderSet(); });   // only that tab shows it
    SM.scan = r.s;
    await loadCatalog();
    if (SM.own || !scanBusy) reloadView(true);   // unless the main view's own scan (↻ Scan, startup) reloads it
  } catch (e) { SM.err.scan = e.message; }
  finally { SM.watching = null; SM.own = false; renderSet(); }
}
async function addFolder(path) {
  path = (path || '').trim();
  delete SM.err.folderAdd;
  if (!path) { SM.err.folderAdd = 'Type the full path of a folder, or use Choose…'; renderSet(); return; }
  const before = SM.cfg.folders.length;
  if (!await putSettings({ folders: [...SM.cfg.folders, path] }, 'folderAdd', { reload: false })) return;
  if (SM.cfg.folders.length === before) { SM.err.folderAdd = 'That folder is already in the list.'; renderSet(); return; }
  SM.draft.folderPath = '';
  renderSet();
  settingsScan();
}
async function removeFolder(f) {
  SM.confirm = null;
  if (await putSettings({ folders: SM.cfg.folders.filter((x) => x !== f) }, 'folders', { reload: false })) settingsScan();
}
async function chooseFolder() {
  SM.picking = true; delete SM.err.folderAdd; renderSet();
  try {
    const r = await api('/api/choose-folder', { method: 'POST' });
    if (r.status === 'ok') await addFolder(r.path);
    else if (r.status !== 'cancelled') {
      if (r.status === 'unavailable') SM.noPicker = true;
      SM.err.folderAdd = r.error || 'The folder picker did not work. Type the path instead.';
    }
  } catch (e) { SM.err.folderAdd = e.message; }
  finally { SM.picking = false; renderSet(); }
}
async function forgetMissing() {
  delete SM.err.forget;
  try {
    const r = await apiJson('/api/catalog/forget-missing', jsonReq('POST', { outside: true }));
    toast(`Forgot ${plural(r.forgotten, 'missing clip')}`);
    await loadCatalog();
    reloadView();
  } catch (e) { SM.err.forget = e.message; }
  renderSet();
}

// ---- files a scan could not add
const RJ = { busy: false, err: null };
const rejectedFiles = () => (SM.cat?.unreadable || []).filter((u) => !u.ignored);
const canShowRejected = () => !!rejectedFiles().length && (setOpen() || (!anyModal() && !LC.open && !YR.open && !S.cull));
// After a scan: open the list if the person started it and nothing is in the way, else say so in the message.
function reportRejected(open) {
  const n = rejectedFiles().length;
  if (!n) return;
  if (open && canShowRejected()) showRejected();
  else toast(`${plural(n, 'file')} could not be added`, 'Show', showRejected);
}
function showRejected() {
  RJ.err = null;
  endSkim();
  video.pause();
  $('#rejectedModal').hidden = false;
  syncEditorFocus();   // remembers where the focus was
  $('#rjBody').replaceChildren();
  renderRejected();
  $('#rejectedModal [data-close]').focus();
}
async function rejectedAction(action, files) {
  if (RJ.busy) return;
  RJ.busy = true; RJ.err = null; renderRejected();
  const paths = files.map((u) => u.path);
  let added = 0;
  try {
    const r = await apiJson('/api/rejected', jsonReq('POST', { action, paths }));
    if (action === 'ignore') SM.cat = r;
    else if (action === 'reveal') { if (r.status !== 'ok') throw new Error(r.error); }
    else {
      delete SM.err.scan;
      await watchScan(r, true);
      if (SM.err.scan) throw new Error(SM.err.scan);
      const left = new Set((SM.cat?.unreadable || []).map((u) => u.path));
      const { new: fresh = 0, changed = 0, reattached = 0 } = SM.scan;
      added = Math.min(paths.filter((p) => !left.has(p)).length, fresh + changed + reattached);   // a deleted file leaves the list too
    }
  } catch (e) { RJ.err = e.message; }
  RJ.busy = false;
  renderSet();
  if ($('#rejectedModal').hidden) return;
  if (!RJ.err && action !== 'reveal' && !rejectedFiles().length) closeModals(); else renderRejected();
  if (!$('#rejectedModal').hidden && document.activeElement === document.body) $('#rejectedModal [data-close]').focus();
  if (added) toast(`Added ${plural(added, 'file')}`);
}
function renderRejected() {
  const files = rejectedFiles(), ignored = (SM.cat?.unreadable || []).filter((u) => u.ignored);
  const btn = (text, action, list, cls = '') => h('button', { class: 'btn small ' + cls, disabled: RJ.busy, onclick: () => rejectedAction(action, list) }, text);
  const again = (u) => (u.convertible ? 'Convert' : 'Try again');
  const row = (u) => h('div', { class: 'lrow', dataset: { path: u.path } },
    h('div', { class: 'lmain' }, h('div', { class: 'strong' }, u.path.split('/').pop()), h('div', { class: 'lmeta mono' }, u.path.replace(/\/[^/]*$/, '')),
      u.ignored ? null : h('div', { class: 'rj-why' }, u.error)),
    h('div', { class: 'cf-btns' }, btn('Show in Finder', 'reveal', [u], 'ghost'), u.ignored ? null : btn('Ignore', 'ignore', [u], 'ghost'), btn(again(u), 'retry', [u])));
  const open = $('#rjBody .rj-ignored')?.open || !files.length;
  $('#rjTitle').textContent = files.length ? `${plural(files.length, 'file')} could not be added` : 'Ignored files';
  $('#rjBody').replaceChildren(...[
    files.length ? h('div', { class: 'lbox' }, files.map(row)) : null,
    files.length > 1 ? h('div', { class: 'cf-btns rj-all' }, btn(files.every((u) => u.convertible) ? 'Convert all' : 'Try all again', 'retry', files, 'primary'), btn('Ignore all', 'ignore', files)) : null,
    RJ.busy ? h('p', { class: 'set-desc', role: 'status' }, 'Working…') : null,
    RJ.err ? h('p', { class: 'set-err', role: 'alert' }, RJ.err) : null,
    ignored.length ? h('details', { class: 'rj-ignored', open }, h('summary', {}, `${plural(ignored.length, 'ignored file')}`), h('div', { class: 'lbox' }, ignored.map(row))) : null,
  ].filter(Boolean));
}

function scanBlock() {
  const sc = SM.scan || {}, cat = SM.cat;
  const scanning = sc.state === 'scanning';
  let body;
  if (scanning) {
    const frac = sc.phase === 'probing' && sc.toProbe ? sc.probed / sc.toProbe : sc.phase === 'saving' ? 1 : 0;
    const msg = sc.converting?.length ? `Converting ${sc.converting.join(' and ')}. A long video can take a while…`
      : sc.phase === 'probing' ? (sc.toProbe ? `Reading ${sc.probed} of ${plural(sc.toProbe, 'new or changed file')}…` : `Checking ${plural(sc.total, 'file')}…`)
      : sc.phase === 'saving' ? 'Saving the catalog…' : 'Looking for videos…';
    body = [h('div', { class: 'rm-bar' }, h('i', { style: { width: `${Math.round(frac * 100)}%` } })), h('div', { class: 'scan-msg' }, msg)];
  } else {
    const last = sc.lastFinished
      ? `Last scan ${ago(sc.lastFinished)}: ${plural(sc.total, 'video file')}, ${sc.new} new${sc.reattached ? `, ${sc.reattached} moved` : ''}${sc.changed ? `, ${sc.changed} changed` : ''}${sc.duplicates ? `, ${plural(sc.duplicates, 'duplicate')} skipped` : ''}.`
      : sc.state === 'error' ? 'The last scan failed.' : 'No scan since the app started.';
    const unr = rejectedFiles().length, ignored = (cat?.unreadable || []).length - unr;
    const problems = [...(sc.errors || []).filter((e) => !e.folder || !SM.cfg.folders.includes(e.folder))];
    body = [
      h('div', { class: 'scan-msg' }, cat ? h('b', {}, `${plural(cat.clips, 'clip')} in the library`) : null,
        cat?.missing ? ` · ${cat.missing} missing (hidden from the timeline)` : '', cat?.filetimeDates ? ` · ${cat.filetimeDates} dated by file time (no capture date in the file)` : ''),
      h('div', { class: 'scan-msg dim' }, last),
      problems.length ? h('div', { class: 'set-err' }, problems.map((e) => h('div', {}, (e.folder ? e.folder + ': ' : '') + e.error))) : null,
      unr || ignored ? h('div', { class: 'unreadable' },
        h('span', { class: unr ? 'bad' : '' }, [unr && `${plural(unr, 'file')} could not be added`, ignored && `${plural(ignored, 'file')} ignored`].filter(Boolean).join(' · ')),
        h('button', { class: 'btn small', onclick: () => showRejected() }, 'Review…')) : null,
    ];
  }
  return h('div', { class: 'scan-box' },
    h('div', { class: 'scan-head' }, h('b', {}, 'Scan'),
      h('button', { class: 'btn small', disabled: scanning, onclick: settingsScan }, scanning ? 'Scanning…' : '↻ Scan now')),
    ...body, errEl('scan'));
}

async function setConvert(on) {
  if (await putSettings({ convertVideos: on }, 'convert', { reload: false }) && on && SM.cat?.unreadable.some((u) => u.convertible)) settingsScan();
}
function secLibrary() {
  if (S.sample) return [h('p', { class: 'sec-intro' }, 'Sample clips only. Stop the server to remove the sample, then restart to use your own clips.')];
  const cfg = SM.cfg, cat = SM.cat, sc = SM.scan || {};
  const fst = new Map((cat?.folders || []).map((f) => [f.path, f]));
  const ferr = new Map();   // folder -> what went wrong in it: the first few
  for (const e of sc.errors || []) if (e.folder) ferr.set(e.folder, [...(ferr.get(e.folder) || []), e.error]);
  for (const [f, all] of ferr) ferr.set(f, all.slice(0, 3).join(' · ') + (all.length > 3 ? ` · and ${all.length - 3} more` : ''));
  const out = cat?.missingOutside || 0;
  const rows = cfg.folders.map((f) => {
    const st = fst.get(f);
    const err = ferr.get(f) || (st && !st.exists ? 'folder not found' + (f.startsWith('/Volumes/') ? ' (is the drive connected?)' : '') : null);
    const confirming = SM.confirm?.folder === f;
    return h('div', { class: 'lrow' },
      h('div', { class: 'lmain' },
        h('div', { class: 'mono strong', title: f }, f),
        h('div', { class: 'lmeta' }, st ? plural(st.clips, 'clip') : '…', st?.missing ? h('span', { class: 'warn' }, ` · ${st.missing} missing`) : null,
          err ? h('span', { class: 'bad' }, ' · ' + err) : null)),
      confirming ? null : h('button', { class: 'btn small ghost', onclick: () => { SM.confirm = { folder: f }; renderSet(); } }, 'Remove'),
      confirming ? h('div', { class: 'set-confirm' },
        h('p', {}, `Stop using this folder? Its ${st ? plural(st.clips, 'clip') : 'clips'} disappear from the timeline. Nothing on disk is changed, and the picks you made from them stay in your edit lists: add the folder again and they come back.`),
        h('div', { class: 'cf-btns' }, h('button', { class: 'btn small danger', onclick: () => removeFolder(f) }, 'Remove folder'),
          h('button', { class: 'btn small ghost', onclick: () => { SM.confirm = null; renderSet(); } }, 'Cancel'))) : null);
  });
  return [
    h('h3', {}, 'Library folders'),
    h('p', { class: 'sec-intro' }, 'The app finds every video in these folders and their subfolders, wherever you keep them. Files are only read: never renamed, moved or changed.'),
    h('div', { class: 'lbox' }, rows.length ? rows : h('div', { class: 'lrow dim' }, 'No folders yet. Add the folder where you keep your clips.')),
    errEl('folders'),
    h('div', { class: 'add-row' },
      draftInput('folderPath', { class: 'set-in grow', placeholder: '/Users/you/Movies/Clips', 'aria-label': 'Folder path',
        onkeydown: (e) => { if (e.key === 'Enter') addFolder(e.target.value); } }),
      h('button', { class: 'btn small', onclick: () => addFolder(SM.draft.folderPath) }, 'Add'),
      SM.noPicker ? null : h('button', { class: 'btn small', disabled: SM.picking, onclick: chooseFolder }, SM.picking ? 'Waiting for the picker…' : 'Choose…')),
    errEl('folderAdd'),
    out && sc.state !== 'scanning' ? h('div', { class: 'set-note' },
      h('p', {}, h('b', {}, `${plural(out, 'clip is', 'clips are')} no longer in any library folder`), ' (from a removed folder, or the files were moved or deleted). '
        + 'They are hidden. Forgetting them drops them from the catalog together with any date or person set on them; if the folder comes back, its clips are scanned in again as new.'),
      h('button', { class: 'btn small', onclick: forgetMissing }, `Forget ${plural(out, 'missing clip')}`), errEl('forget')) : null,
    h('label', { class: 'set-row', style: { marginTop: '18px' } }, h('div', { class: 'set-txt' }, h('div', { class: 'set-label' }, 'Convert videos macOS can’t play'),
      h('div', { class: 'set-desc' }, 'Makes a playable copy in the app’s cache, so these videos work like any other. Your files are not changed. When this is off, a scan lists them and you choose which to convert.')),
      h('span', { class: 'toggle' }, h('input', { type: 'checkbox', checked: cfg.convertVideos, onchange: (e) => setConvert(e.target.checked) }), h('span', { class: 'sw' }))),
    errEl('convert'),
    scanBlock(),
  ];
}

// ---- people
const camsOf = (id) => Object.entries(SM.cfg.cameras).filter(([, v]) => v === id).map(([k]) => k);
const pBadge = (p) => h('span', { class: 'who', style: { color: p.color, background: p.color + '1f' } }, p.name);
async function savePerson(id, patch) {
  if ('name' in patch && !patch.name.trim()) { SM.err['person-' + id] = "The name can't be empty."; delete SM.draft['pname-' + id]; renderSet(); return; }
  if (await putSettings({ people: SM.cfg.people.map((p) => (p.id === id ? { ...p, ...patch } : p)) }, 'person-' + id)) delete SM.draft['pname-' + id];
  renderSet();
}
async function deletePerson(id) {
  SM.confirm = null;
  await putSettings({ people: SM.cfg.people.filter((p) => p.id !== id) }, 'person-' + id);
}
async function addPerson() {
  const name = (SM.draft.newName || '').trim();
  delete SM.err.personAdd;
  if (!name) { SM.err.personAdd = 'Type a name first.'; renderSet(); return; }
  if (await putSettings({ people: [...SM.cfg.people, { name, color: SM.draft.newColor || nextColor() }] }, 'personAdd')) {
    SM.draft.newName = ''; SM.draft.newColor = null; renderSet();
  }
}
const nextColor = () => PALETTE.find((c) => !SM.cfg.people.some((p) => p.color === c)) || PALETTE[SM.cfg.people.length % PALETTE.length];

function secPeople() {
  const cfg = SM.cfg, pc = SM.cat?.people || {};
  const rows = cfg.people.map((p) => {
    const cams = camsOf(p.id), n = pc[p.id]?.clips ?? 0, ov = pc[p.id]?.overrides ?? 0;
    const confirming = SM.confirm?.person === p.id;
    return h('div', { class: 'lrow' },
      h('input', { type: 'color', class: 'swatch', value: p.color, title: 'Badge colour', 'aria-label': `${p.name}'s colour`, onchange: (e) => savePerson(p.id, { color: e.target.value }) }),
      h('input', { class: 'set-in pname', type: 'text', 'data-k': 'pname-' + p.id, value: SM.draft['pname-' + p.id] ?? p.name, maxlength: 40, 'aria-label': 'Name',
        oninput: (e) => { SM.draft['pname-' + p.id] = e.target.value; }, onkeydown: enterBlurs,
        onblur: (e) => { if (!SM.rendering && e.target.value !== p.name) savePerson(p.id, { name: e.target.value }); } }),
      pBadge(p),
      h('div', { class: 'lmeta grow' }, `${plural(n, 'clip')} · ${plural(cams.length, 'camera')}`, h('span', { class: 'dim', title: 'Internal id, used in the catalog. It never changes.' }, ` · id ${p.id}`)),
      confirming ? null : h('button', { class: 'btn small ghost', onclick: () => { SM.confirm = { person: p.id }; renderSet(); } }, 'Delete'),
      errEl('person-' + p.id),
      confirming ? h('div', { class: 'set-confirm' },
        h('p', {}, `Delete ${p.name}? `
          + (cams.length ? `${plural(cams.length, 'camera')} (${cams.join(', ')}) will be set to Nobody. ` : 'No cameras are assigned to them. ')
          + (n ? `${plural(n, 'clip')} lose${n === 1 ? 's' : ''} the ${p.name} badge` + (ov ? ` (${ov} of them set to ${p.name} by hand: that is cleared too).` : '.') : 'No clips show their badge.')
          + ' Files and picks are not affected.'),
        h('div', { class: 'cf-btns' }, h('button', { class: 'btn small danger', onclick: () => deletePerson(p.id) }, `Delete ${p.name}`),
          h('button', { class: 'btn small ghost', onclick: () => { SM.confirm = null; renderSet(); } }, 'Cancel'))) : null);
  });
  SM.draft.newColor ||= nextColor();
  return [
    h('h3', {}, 'People'),
    h('p', { class: 'sec-intro' }, "Who filmed a clip is shown as a coloured badge. It comes from the clip's camera (see Cameras). This is optional: without people, clips simply have no badge."),
    h('div', { class: 'lbox' }, rows.length ? rows : h('div', { class: 'lrow dim' }, 'Nobody yet.')),
    h('div', { class: 'add-row' },
      h('input', { type: 'color', class: 'swatch', value: SM.draft.newColor, title: 'Badge colour', 'aria-label': 'New person colour', oninput: (e) => { SM.draft.newColor = e.target.value; } }),
      draftInput('newName', { class: 'set-in grow', placeholder: 'Name', maxlength: 40, 'aria-label': 'New person name', onkeydown: (e) => { if (e.key === 'Enter') addPerson(); } }),
      h('button', { class: 'btn small', onclick: addPerson }, '+ Add person')),
    errEl('personAdd'),
  ];
}

// ---- cameras
async function setCamera(key, who) { await putSettings({ cameras: { ...SM.cfg.cameras, [key]: who || null } }, 'cam-' + key); }
async function forgetCamera(key) {
  const cams = { ...SM.cfg.cameras }; delete cams[key];
  await putSettings({ cameras: cams }, 'cam-' + key);
}
function secCameras() {
  const cfg = SM.cfg, seen = SM.cat?.cameras || [];
  const keys = new Set(seen.map((c) => c.key));
  const row = (key, clips, gone) => h('div', { class: 'lrow' + (gone ? ' gone' : '') },
    h('div', { class: 'lmain' }, h('div', { class: 'strong' }, key),
      h('div', { class: 'lmeta' }, gone ? 'No clips from this camera in the library now' : plural(clips, 'clip'))),
    h('select', { class: 'set-sel', 'aria-label': `Who filmed with ${key}`, onchange: (e) => setCamera(key, e.target.value) },
      h('option', { value: '', selected: !cfg.cameras[key] }, 'Nobody'),
      cfg.people.map((p) => h('option', { value: p.id, selected: cfg.cameras[key] === p.id }, p.name))),
    gone ? h('button', { class: 'btn small ghost', title: 'Remove this camera from the list. It comes back if a scan finds it again.', onclick: () => forgetCamera(key) }, 'Remove') : null,
    errEl('cam-' + key));
  const rows = [
    ...seen.filter((c) => c.key).map((c) => row(c.key, c.clips, false)),
    ...Object.keys(cfg.cameras).filter((k) => !keys.has(k)).sort().map((k) => row(k, 0, true)),
  ];
  const none = seen.find((c) => c.key == null);
  return [
    h('h3', {}, 'Cameras'),
    h('p', { class: 'sec-intro' }, 'Every camera found in your library folders. Optional: choose who filmed with a camera to give its clips that person\'s badge. "Nobody" just means no badge. Changes apply at once.'),
    cfg.people.length ? null : h('div', { class: 'set-note' }, h('p', {}, 'Add people first to assign cameras to them.'),
      h('button', { class: 'btn small', onclick: () => showSetTab('people') }, 'Go to People')),
    h('div', { class: 'lbox' }, rows.length ? rows : h('div', { class: 'lrow dim' }, 'No cameras found yet. Add a library folder and scan.'),
      none ? h('div', { class: 'lrow gone' }, h('div', { class: 'lmain' }, h('div', { class: 'strong' }, 'No camera info'),
        h('div', { class: 'lmeta' }, `${plural(none.clips, 'clip')}: the files don't say which camera filmed them, so they can't be assigned here and show no badge.`))) : null),
  ];
}

// A choice among a few numbers, or any whole number from min to max: a select whose last option, "Other…", shows a
// number field. onchange(n) for every valid choice; onother() when the field is opened. {el, get()}.
const PICKS_PER_DAY = [[0, 'None'], [1, '1 a day'], [2, '2 a day'], [3, '3 a day'], [5, '5 a day']];
const PICK_LENGTHS = [[30, '1 s'], [45, '1.5 s'], [60, '2 s'], [90, '3 s'], [150, '5 s']];
function numChoice({ options, value, min, max, unit, label, other = false, onchange = (_n) => {}, onother = () => {} }) {
  const st = { value, other: other || !options.some(([v]) => v === value) };
  const el = h('div', { class: 'set-rowline num-choice' });
  const draw = () => {
    const num = h('input', { type: 'number', class: 'set-in', min, max, step: 1, required: true, value: st.value, 'aria-label': `${label}, ${unit}`, style: { width: '84px', flex: 'none' },
      onkeydown: (e) => { if (e.key === 'Enter' && !num.form) num.blur(); },
      onchange: () => {
        const n = Math.round(+num.value);
        if (num.value.trim() !== '' && n >= min && n <= max) { st.value = n; num.value = n; onchange(n); } else num.value = st.value;
      } });
    const sel = h('select', { class: 'set-sel', 'aria-label': label, onchange: () => {
      if (sel.value === 'other') { st.other = true; onother(); draw().focus(); return; }
      st.other = false; st.value = +sel.value; draw(); onchange(st.value);
    } }, options.map(([v, text]) => h('option', { value: v, selected: !st.other && v === st.value }, text)), h('option', { value: 'other', selected: st.other }, 'Other…'));
    el.replaceChildren(sel, ...(st.other ? [num, h('span', { class: 'dim' }, unit)] : []));
    return num;
  };
  draw();
  return { el, get: () => st.value };
}
const isPreset = (options, n) => options.some(([v]) => v === n);

// A project setting while no project is open (a data folder with no projects yet).
const noProjectField = (label) => h('div', { class: 'set-field' }, h('div', { class: 'set-label' }, label),
  h('div', { class: 'set-desc' }, 'This is a setting of each project. Open a project to change it.'));

// ---- timeline
const ORIENTS = [['vertical', 'Vertical only'], ['horizontal', 'Horizontal only'], ['all', 'All clips']];
let tzList;
function secTimeline() {
  const cfg = SM.cfg;
  const def = S.project?.video.aspect === '16:9' ? 'horizontal' : 'vertical';
  tzList ||= (() => { try { return Intl.supportedValuesOf('timeZone'); } catch { return []; } })();
  const zones = tzList.includes(cfg.homeTimezone) ? tzList : [cfg.homeTimezone, ...tzList];
  const p = S.project;
  // A date field changes with every digit typed, and 0002 is a year too: a typed date is saved on Enter or on leaving
  // the field, one chosen in the calendar at once.
  const range = (k) => {
    const key = 'range-' + k;
    let typed = false;
    const save = (e) => {
      const v = e.target.value;
      delete SM.draft[key];
      if (v && v !== p[k]) putProject({ [k]: v }, 'range'); else renderSet();
    };
    return draftInput(key, { type: 'date', 'aria-label': k === 'start' ? 'First day' : 'Last day', value: p[k], required: true,
      onkeydown: (e) => { typed = true; enterBlurs(e); },
      onpointerdown: () => { typed = false; },   // and not on saving: Safari sends the change after the blur that saved it
      onchange: (e) => { if (!typed) save(e); },
      onblur: (e) => { if (!SM.rendering && key in SM.draft) save(e); } });
  };
  return [
    h('h3', {}, 'Timeline'),
    !p ? noProjectField('Project name') : h('div', { class: 'set-field' },
      h('div', { class: 'set-label' }, 'Project name'),
      h('div', { class: 'set-desc' }, 'What this project is called in the top bar and in titles. Its folder keeps the name it was made with: ', h('span', { class: 'mono' }, p.folder), '.'),
      // a draft field (data-k): a re-render of the section while typing (a scan ending) keeps the text, focus and caret
      draftInput('projName', { 'aria-label': 'Project name', value: p.name, maxlength: 80, style: { width: '280px' }, onkeydown: enterBlurs,
        onblur: (e) => {
          if (SM.rendering) return;   // replaced, not left
          const v = e.target.value.trim();
          delete SM.draft.projName;
          if (v && v !== p.name) putProject({ name: v }, 'pname'); else e.target.value = p.name;
        } }),
      errEl('pname')),
    !p ? noProjectField('Date range') : h('div', { class: 'set-field' },
      h('div', { class: 'set-label' }, 'Date range'),
      h('div', { class: 'set-desc' }, 'The first and last day of this project, at most 36 calendar months. A month that is only partly inside shows only its days inside. '
        + 'Nothing is deleted when you change it: picks from clips outside the range are set aside and come back when the range covers them again.'),
      h('div', { class: 'set-rowline' }, range('start'), h('span', { class: 'dim' }, ' to '), range('end')),
      errEl('range')),
    !p ? noProjectField('Day starts at') : h('div', { class: 'set-field' },
      h('div', { class: 'set-label' }, 'Day starts at'),
      h('div', { class: 'set-desc' }, 'A clip filmed before this hour belongs to the day before: with 4 am, a clip from 1:10 on the 15th is shown and counted under the 14th. '
        + 'Clips keep their real time. Changing it moves the clips it affects, and their picks, to the day (and month) they then belong to.'),
      h('select', { class: 'set-sel', 'aria-label': 'Day starts at', onchange: (e) => putProject({ dayStartsAt: +e.target.value }, 'daystart') },
        Array.from({ length: 12 }, (_, i) => h('option', { value: i, selected: i === p.dayStartsAt }, i ? `${i} am` : 'Midnight'))),
      errEl('daystart')),
    !p ? noProjectField('Picks per day') : h('div', { class: 'set-field' },
      h('div', { class: 'set-label' }, 'Picks per day'),
      h('div', { class: 'set-desc' }, "What a month's target counts on: its days in the project times this. With None there is no target and the month only says how many picks it has. "
        + 'The ring and the day strip do not follow it: a day counts as done as soon as it has one pick.'),
      numChoice({ options: PICKS_PER_DAY, value: p.picksPerDay, min: 0, max: 20, unit: 'a day (0 to 20)', label: 'Picks per day', other: SM.otherPpd,
        onchange: (n) => { SM.otherPpd = !isPreset(PICKS_PER_DAY, n); if (n !== p.picksPerDay) putProject({ picksPerDay: n }, 'ppd'); },
        onother: () => { SM.otherPpd = true; } }).el,
      errEl('ppd')),
    !p ? noProjectField('New picks are') : h('div', { class: 'set-field' },
      h('div', { class: 'set-label' }, 'New picks are'),
      h('div', { class: 'set-desc' }, 'How long a pick is when you make it. The picks you already have keep their length, and the length of any pick can still be changed. '
        + '✦ Suggestions look for the best single second, whatever this says.'),
      numChoice({ options: PICK_LENGTHS, value: p.video.defaultFrames, min: 1, max: 300, unit: 'frames (30 a second)', label: 'New picks are', other: SM.otherLen,
        onchange: (n) => { SM.otherLen = !isPreset(PICK_LENGTHS, n); if (n !== p.video.defaultFrames) putProject({ video: { defaultFrames: n } }, 'deflen'); },
        onother: () => { SM.otherLen = true; } }).el,
      errEl('deflen')),
    !S.project ? noProjectField('Which clips to show') : h('div', { class: 'set-field' },
      h('div', { class: 'set-label' }, 'Which clips to show'),
      h('div', { class: 'set-desc' }, 'Clips of the other shape stay in the library and any picks from them are kept; they are just not shown in the month.'),
      h('div', { class: 'seg-choice', role: 'radiogroup' }, ORIENTS.map(([v, label]) => h('label', { class: S.project.orientation === v ? 'on' : '' },
        h('input', { type: 'radio', name: 'orient', value: v, checked: S.project.orientation === v, onchange: () => putProject({ video: { show: v === def ? 'auto' : v } }, 'orientation') }),
        label, v === def ? h('span', { class: 'dim' }, ' (default)') : null))),
      errEl('orientation')),
    h('div', { class: 'set-field' },
      h('div', { class: 'set-label' }, 'Home time zone'),
      h('div', { class: 'set-desc' }, "Only used for cameras that record UTC without the local time (most non-iPhone cameras); iPhone clips keep the time where they were filmed. Changing it re-works out those clips' dates and times."),
      h('select', { class: 'set-sel', 'aria-label': 'Home time zone', onchange: (e) => putSettings({ homeTimezone: e.target.value }, 'tz') },
        zones.map((z) => h('option', { value: z, selected: z === cfg.homeTimezone }, z.replace(/_/g, ' ')))),
      errEl('tz')),
  ];
}

// ---- label
// What the label reads is a pattern the server applies to each clip's day; how it looks is drawn only by the server.
// This screen holds no label geometry: the preview is the same picture the render overlays (label.png).
const LABEL_PRESETS = [['', 'Off'], ['{MMM}', 'Jan'], ['{MMM} {d}', 'Jan 14'], ['{MMMM} {d}', 'January 14'], ['{d} {MMM}', '14 Jan'],
  ['{M}/{d}', '1/14'], ['{EEE} {MMM} {d}', 'Tue Jan 14'], ['Day {n}', 'Day 14']];
const LABEL_POSITIONS = [['bottom-left', 'Bottom left'], ['bottom-center', 'Bottom centre'], ['bottom-right', 'Bottom right'], ['top-left', 'Top left'], ['top-right', 'Top right']];
const putLabel = (change) => putProject({ video: { label: change } }, 'label');
// The picture of the label for a day of the project; draft = label settings not saved yet (the size while its slider moves).
function labelPreviewUrl(day, w, draft) {
  // the pattern and the first day are in the URL too: with day= they decide the text, which the style's key does not cover
  const what = encodeURIComponent(`${S.project.video.label.pattern}|${S.project.start}`);
  return pUrl(`/api/label.png?day=${day}&w=${w}&v=${S.project.video.labelKey}-${S.project.video.aspect}&p=${what}`)
    + (draft ? `&style=${encodeURIComponent(JSON.stringify(draft))}` : '');
}
function secLabel() {
  if (!S.project) return [h('h3', {}, 'Label'), noProjectField('Label')];
  const L = S.project.video.label, font = S.project.video.labelFont;
  const custom = SM.labelCustom || !LABEL_PRESETS.some(([p]) => p === L.pattern);
  const day = S.view?.days?.find((d) => d.clips.length)?.date || S.view?.days?.[0]?.date || S.project.start;
  const wide = S.project.width > S.project.height;
  const img = h('img', { class: 'label-img', alt: '', hidden: !L.pattern, onerror: () => { img.hidden = true; } });
  if (L.pattern) img.src = labelPreviewUrl(day, wide ? 840 : 480);
  const sizeVal = h('span', { class: 'dim', style: { minWidth: '52px' } }, `${L.size} px`);
  let timer;
  const size = h('input', { type: 'range', min: 40, max: 600, step: 2, value: L.size, 'aria-label': 'Label size',
    oninput: () => {   // while it moves, the preview is drawn with the size as a draft; it is saved when the slider is let go
      sizeVal.textContent = `${size.value} px`;
      clearTimeout(timer);
      timer = setTimeout(() => { if (L.pattern) { img.hidden = false; img.src = labelPreviewUrl(day, wide ? 840 : 480, { size: +size.value }); } }, 120);
    },
    onchange: () => { clearTimeout(timer); putLabel({ size: +size.value }); } });
  const toggle = (k, text) => h('label', { class: 'toggle' }, h('input', { type: 'checkbox', checked: L[k], onchange: (e) => putLabel({ [k]: e.target.checked }) }), h('span', { class: 'sw' }), ' ' + text);
  return [
    h('h3', {}, 'Label'),
    h('p', { class: 'sec-intro' }, 'The text in the corner of every one-second clip. It is made from each clip\'s day in this project, so with "Day starts at" 4 am a clip from 1:10 carries the day before. '
      + 'Changing anything here marks every month as changed: each renders again the next time you render or export.'),
    h('div', { class: 'set-field' },
      h('div', { class: 'label-grid' },
        h('span', {}, 'Text'),
        h('div', { class: 'set-rowline' },
          h('select', { class: 'set-sel', 'aria-label': 'Label text', onchange: (e) => {
            const v = e.target.value;
            SM.labelCustom = v === 'custom';
            if (v === 'custom') renderSet(); else putLabel({ pattern: v });
          } },
            LABEL_PRESETS.map(([p, eg]) => h('option', { value: p, selected: !custom && p === L.pattern }, eg)),
            h('option', { value: 'custom', selected: custom }, 'Custom…'))),
        custom ? h('span', {}, 'Pattern') : null,
        custom ? h('div', {},
          draftInput('labelPattern', { 'aria-label': 'Label pattern', value: L.pattern, maxlength: 60, style: { width: '100%' }, onkeydown: enterBlurs,
            onblur: (e) => {
              if (SM.rendering) return;   // replaced, not left
              const v = e.target.value.trim();
              delete SM.draft.labelPattern;
              if (v !== L.pattern) putLabel({ pattern: v });
            } }),
          h('div', { class: 'set-desc', style: { margin: '6px 0 0' } }, 'Any text, with {MMM} Jan · {MMMM} January · {M} 1 · {d} 14 · {dd} 04 · {EEE} Tue · {EEEE} Tuesday · {yyyy} 2026 · {yy} 26 · {n} the day\'s number in the project.')) : null,
        h('span', {}, 'Position'),
        h('div', {}, h('select', { class: 'set-sel', 'aria-label': 'Label position', onchange: (e) => putLabel({ position: e.target.value }) },
          LABEL_POSITIONS.map(([v, t]) => h('option', { value: v, selected: v === L.position }, t)))),
        h('span', {}, 'Size'),
        h('div', { class: 'set-rowline' }, size, sizeVal),
        h('span', {}, 'Colour'),
        h('div', { class: 'set-rowline' },
          h('input', { type: 'color', class: 'swatch', value: L.color, 'aria-label': 'Label colour', onchange: (e) => putLabel({ color: e.target.value }) }),
          L.color !== '#ffffff' ? h('button', { class: 'btn small ghost', onclick: () => putLabel({ color: '#ffffff' }) }, 'White') : null),
        h('span', {}, 'Edge'),
        h('div', { class: 'set-rowline', style: { gap: '18px' } }, toggle('shadow', 'Soft shadow'), toggle('outline', 'Dark outline'))),
      errEl('label'),
      font.exact ? null : h('div', { class: 'set-err', role: 'status' }, `The font ${L.font.family} ${L.font.style} is not installed on this Mac: the label is drawn in ${`${font.family} ${font.style}`.trim()}.`),
      h('div', { class: 'label-preview' + (wide ? ' wide' : '') }, img),
      h('div', { class: 'set-desc', style: { marginTop: '8px' } }, L.pattern ? `As it will be on ${fmtDay(day)}, at its real place and size in the frame.` : 'No label is drawn.')),
  ];
}

// ---- rendering
const QUALITIES = [[80, 'High', 'default'], [75, 'Smaller files']];
const FIT_BACKGROUNDS = [['blur', 'The same picture, blurred'], ['black', 'Black']];
function secRender() {
  if (!S.project) return [h('h3', {}, 'Rendering'), noProjectField('Video quality')];
  return [
    h('h3', {}, 'Rendering'),
    h('div', { class: 'set-field' },
      h('div', { class: 'set-label' }, 'Video shape'),
      h('div', { class: 'set-desc' }, 'Changing shape keeps your crop positions, but every framing needs a check and every segment renders again. Duplicate the project first to try another shape.'),
      h('div', { class: 'seg-choice', role: 'radiogroup' }, [['9:16', 'Portrait'], ['16:9', 'Landscape']].map(([v, label]) => h('label', { class: S.project.video.aspect === v ? 'on' : '' },
        h('input', { type: 'radio', name: 'aspect', value: v, checked: S.project.video.aspect === v, onchange: () => putProject({ video: { aspect: v } }, 'aspect') }), label))),
      errEl('aspect')),
    h('div', { class: 'set-field' },
      h('div', { class: 'set-label' }, 'Behind a whole frame'),
      h('div', { class: 'set-desc' }, 'A pick set to Whole frame is shown uncropped, scaled to fit inside the video. This is what fills the rest of the frame. '
        + 'Changing it renders those picks again; cropped picks are not affected.'),
      h('div', { class: 'seg-choice', role: 'radiogroup' }, FIT_BACKGROUNDS.map(([v, label]) => h('label', { class: S.project.video.fitBackground === v ? 'on' : '' },
        h('input', { type: 'radio', name: 'fitbg', value: v, checked: S.project.video.fitBackground === v, onchange: () => putProject({ video: { fitBackground: v } }, 'fitbg') }), label))),
      errEl('fitbg')),
    h('div', { class: 'set-field' },
      h('div', { class: 'set-label' }, 'Smooth Live Photos'),
      h('div', { class: 'set-desc' }, 'Live Photos skip frames, which looks like a stutter. Smoothing makes up the missing frames from the real ones on both sides. Other clips, 24 fps ones included, are never changed. '
        + 'You see it in renders and in the culling grid; the preview and the month player still show the clip as filmed. '
        + 'If one looks wrong, switch it off for that pick under Framing. Changing this renders the picks from Live Photos again, a few seconds each.'),
      h('div', { class: 'seg-choice', role: 'radiogroup', 'aria-label': 'Smooth Live Photos' }, [[false, 'Off'], [true, 'On']].map(([v, label]) => h('label', { class: S.project.video.smoothLive === v ? 'on' : '' },
        h('input', { type: 'radio', name: 'smoothlive', value: v ? 'on' : 'off', checked: S.project.video.smoothLive === v, onchange: () => putProject({ video: { smoothLive: v } }, 'smoothlive') }), label))),
      errEl('smoothlive')),
    h('div', { class: 'set-field' },
      h('div', { class: 'set-label' }, 'Video quality'),
      h('div', { class: 'set-desc' }, "Months, long clips and the full video are encoded by the Mac's hardware H.265 encoder, about ten times faster than the software encoder used before. "
        + 'High is slightly above the old quality with files about 30% larger; Smaller files is slightly below it with files about 15% smaller. The difference is hard to see. '
        + 'Changing this marks every month as changed, so each renders again (about 10 seconds a month) the next time you render or export.'),
      h('div', { class: 'seg-choice', role: 'radiogroup' }, QUALITIES.map(([v, label, note]) => h('label', { class: S.project.video.renderQuality === v ? 'on' : '' },
        h('input', { type: 'radio', name: 'rquality', value: v, checked: S.project.video.renderQuality === v, onchange: () => putProject({ video: { renderQuality: v } }, 'rquality') }),
        label, h('span', { class: 'dim' }, ` (q${v}${note ? ', ' + note : ''})`)))),
      errEl('rquality')),
  ];
}


// Disk use across the whole library. A later visit supersedes a delayed measurement.
let storageData = null, storageVisit = 0, clearing = false;
async function loadStorage() {
  const visit = ++storageVisit;
  storageData = null;
  delete SM.err.storage;
  try {
    const data = await apiJson('/api/storage', {});
    if (visit === storageVisit) storageData = data;
  } catch (e) { if (visit === storageVisit) SM.err.storage = e.message; }
  if (visit === storageVisit) renderSet();
}
async function clearStorage(kind) {
  if (clearing) return;
  clearing = true; SM.confirm = null; delete SM.err.storage; renderSet();
  try {
    storageData = await apiJson('/api/storage', jsonReq('POST', { kind }));
  } catch (e) { SM.err.storage = e.message; }
  finally { clearing = false; renderSet(); }
}
function secStorage() {
  const size = (n) => n < 1000 ? plural(n, 'byte') : n < 1e6 ? (n / 1000).toFixed(1) + ' KB'
    : n < 1e9 ? (n / 1e6).toFixed(1) + ' MB' : (n / 1e9).toFixed(1) + ' GB';
  const row = (kind, label, cost = '') => {
    const n = storageData[kind], confirm = SM.confirm?.kind === kind;
    return h('div', { class: 'lrow', dataset: { kind } },
      h('div', { class: 'lmain' }, h('b', {}, label), h('div', { class: 'lmeta', title: n + ' bytes' }, size(n))),
      cost && !confirm ? h('button', { class: 'btn small', disabled: clearing || !n,
        onclick: () => { SM.confirm = { kind }; renderSet(); } }, kind === 'segments' ? 'Clear trimmed copies' : 'Clear previews') : null,
      confirm ? h('div', { class: 'set-confirm' }, h('p', {}, cost + ' You’ll need the originals connected.'),
        h('div', { class: 'cf-btns' }, h('button', { class: 'btn small danger', onclick: () => clearStorage(kind) }, 'Clear now'),
          h('button', { class: 'btn small ghost', onclick: () => { SM.confirm = null; renderSet(); } }, 'Cancel'))) : null);
  };
  return [h('h3', {}, 'Storage'), h('p', { class: 'sec-intro' }, 'Across all projects. Clearing leaves your clips, edits and finished videos alone.'),
    errEl('storage'), storageData ? h('div', { class: 'lbox' },
      row('previews', 'Previews', 'Strips, stills, loops, playback copies and converted videos will take time to rebuild as you browse.'),
      row('segments', 'Trimmed copies for rendering', 'The next render will take longer to make these copies again.'),
      row('renders', 'Renders'), row('exports', 'Exports')) : SM.err.storage ? null : h('p', {}, 'Measuring…'),
    h('button', { class: 'btn small ghost', style: { marginTop: '12px' }, disabled: clearing, onclick: loadStorage }, clearing ? 'Clearing…' : 'Refresh')];
}
