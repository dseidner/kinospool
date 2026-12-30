'use strict';
// ------------------------------------------------------------------ months
async function loadMonths() {
  const d = await api(pUrl('/api/months'));
  S.months = d.months;
  S.libraryRange = d.libraryRange;
  S.target = S.months.find((m) => m.month === S.month)?.target ?? S.target;   // the month's days in the range times the project's picks per day; 0 = no target
  renderMonthNav();
}
// Keep a month with missing or out-of-range picks reachable, even without footage.
const monthAvailable = (m) => !!(m.files || m.setAside);
const firstMonth = () => (S.months.find((m) => m.files) || S.months.find(monthAvailable))?.month;

function renderMonthNav() {
  const nav = $('#months');
  // Closing Full refreshes the render dots, replacing the just-focused button.
  const fullFocused = document.activeElement === $('.yearbtn', nav), byKey = fullFocused && !!keyFocus;
  nav.replaceChildren(...S.months.map((m) => h('button', {
    class: m.month === (S.opening?.month || S.month) ? 'on' : '', disabled: !monthAvailable(m), title: `${monthName(m.month)}: ${m.files} files${m.picks ? `, ${m.picks} picks` : ''}`,
    onclick: () => { location.hash = m.month; },
  }, m.tab, m.picks ? h('span', { class: 'dot' + (m.rendered ? ' done' : '') }) : null)),
  h('span', { class: 'msep' }),
  h('button', { class: 'yearbtn', title: 'The full video: join the months that have picks, add music, export (Y)', onclick: () => { location.hash = 'year'; } }, 'Full'));
  if (fullFocused) returnFocus($('.yearbtn', nav), byKey);
  fitTopBar();
  showOpenTab();
}
// The tabs scroll when there are more than fit: bring the open one in. Only the tabs move (scrollIntoView would
// scroll the page up to the bar as well, and this runs whenever the number of picks changes).
function showOpenTab() {
  const nav = $('#months'), on = $('.on', nav);
  if (on) {
    const n = nav.getBoundingClientRect(), o = on.getBoundingClientRect(), pad = 30;   // clear of the faded edge
    if (o.left < n.left + pad) nav.scrollLeft -= n.left + pad - o.left;
    else if (o.right > n.right - pad) nav.scrollLeft += o.right - (n.right - pad);
  }
  navFade();
}

// ------------------------------------------------------------------ top bar fit
// The bar is measured, not given breakpoints: what is in it changes (a project's name, how many tabs its range has,
// "Mar 26" tabs, the previews pill, the play-render button). Take the least compact step at which the tabs fit;
// styles.css says what each step gives up. Past the last step the tabs scroll, and their cut edge fades.
const TOP_FITS = 3;
function fitTopBar() {
  const top = $('#top'), nav = $('#months');
  for (let lv = 0; lv <= TOP_FITS; lv++) {
    for (let i = 1; i <= TOP_FITS; i++) top.classList.toggle(`fit${i}`, lv >= i);
    if (nav.scrollWidth <= nav.clientWidth && top.scrollWidth <= top.clientWidth) break;
  }
  // the save indicator's word is laid over the gap left of it: without a gap it would cover the tabs, so the icon speaks alone
  top.classList.toggle('tight', $('.top-right').getBoundingClientRect().left - nav.getBoundingClientRect().right < 90);
  navFade();
}
function navFade() {
  const nav = $('#months');
  nav.classList.toggle('more-l', nav.scrollLeft > 1);
  nav.classList.toggle('more-r', nav.scrollLeft + nav.clientWidth < nav.scrollWidth - 1);
}
$('#months').addEventListener('scroll', navFade, { passive: true });
{ // the window's width, or anything in the bar that changed its own (the brand and the right side keep their size)
  let raf = 0, width = 0;
  const ro = new ResizeObserver(() => { raf ||= requestAnimationFrame(() => {
    raf = 0;
    fitTopBar();
    // less room for the tabs (the controls come back once a project has clips) can push the open one out of sight
    const nav = $('#months'), was = width;
    width = nav.clientWidth;
    if (width < was && !nav.matches(':hover')) showOpenTab();
  }); });
  for (const el of [$('#top'), $('.brand'), $('.top-right')]) ro.observe(el);
}

// fresh: the server changed this month's edit list (an override moved clips): take it as it is now, never
// save the local copy over it, and drop undo steps that could bring the old state back (resetUndo).
async function openMonth(month, { rescan = false, markNew = rescan, fresh = false, resetUndo = false, recover = false, shape = false } = {}) {
  if (S.conflict && !recover) {
    history.replaceState(null, '', '#' + S.month);
    toast('Load the latest version before leaving this month.');
    return;
  }
  // A second visit to the same month must also supersede the earlier request.
  leaveDraftMonth();
  const request = S.opening = { month, recover };
  syncEditorFocus();
  try {
    return await loadMonth(request, rescan, markNew, fresh, resetUndo, shape);
  } finally {
    if (S.opening === request) {
      S.opening = null;
      syncEditorFocus();
    }
  }
}

async function loadMonth(request, rescan, markNew, fresh, resetUndo, shape) {
  const { month } = request;
  endSkim(false);
  if (fresh) { clearTimeout(S.saveTimer); S.dirty = false; }
  else if (S.month && !request.recover) {
    try { await flushSave(); }
    catch (e) {
      if (S.opening !== request) return;
      history.replaceState(null, '', '#' + S.month);
      toast('Still in ' + monthName(S.month) + ': ' + e.message);
      return;
    }
  }
  if (S.opening !== request) return;
  const keep = rescan && S.month === month
    ? { sel: S.selectedId, cue: S.cue, full: S.full, zoomed: new Set(S.zoomed), scroll: window.scrollY,
        names: new Set(S.clips.keys()), orphans: (S.orphans || []).map((p) => p.id).join(), undo: S.undo, redo: S.redo }
    : null;
  renderMonthNav();
  if (!keep) {
    $('#days').replaceChildren(h('div', { class: 'loading-big' }, `Scanning ${monthName(month)}…`));
    $('#daystrip').replaceChildren();
    $('#panelFoot').inert = true;   // it still tells of the month being left
  }
  let v;
  try {
    v = await api(pUrl(`/api/month/${month}`));
    if (!v.revision) throw new Error('Restart the editor server and reload this page to enable safe saving.');
  }
  catch (e) {
    if (S.opening !== request) return;
    request.month = S.month;
    if (S.month && !keep) {
      history.replaceState(null, '', '#' + S.month);
      renderMonthNav(); buildDays(); refresh();
      $('#panelFoot').inert = false;
    }
    throw e;
  }
  if (S.opening !== request) return;
  // A rescan may have picked up another tab's edits. Old history would undo them.
  if (S.revision !== v.revision) resetUndo = true;
  S.revision = v.revision; S.uncertainWrite = null;
  S.conflict = S.dirty = false;
  $('#monthConflict').hidden = true;
  S.month = month; S.selectedId = null; S.undo = []; S.redo = []; S.lastUndoTag = null;
  S.cue = null; S.full = null; S.zoomed = new Set();
  const vNames = new Set(v.days.flatMap((d) => d.clips.map((c) => c.name)));
  if (keep) {
    if (markNew) S.rescanNew = new Set([...vNames].filter((n) => !keep.names.has(n)));
    else S.rescanNew = new Set([...(S.rescanNew || [])].filter((n) => vNames.has(n)));
  } else { S.rescanNew = new Set(); S.sel.clear(); S.selAnchor = null; }
  document.body.classList.remove('empty-project');
  S.view = v; S.target = v.target;
  S.sug = v.suggest || null;
  S.ringMonth = null;
  S.clips = new Map();
  for (const d of v.days) for (const c of d.clips) S.clips.set(c.name, c);
  takeMonthEdits(v.edits);
  S.orphanWhy = v.setAside || {};
  // undo steps are only valid for the same clips and the same set-aside picks: one taken before a clip came back
  // lacks its picks, so undoing it would delete them
  // (shape: only which unpicked clips are shown changed. The steps hold as long as every clip they pick is shown.)
  const sameClips = () => keep.names.size === vNames.size && [...keep.names].every((n) => vNames.has(n));
  const pickedShown = () => [...keep.undo, ...keep.redo].every((s) => JSON.parse(s).edits.picks.every((p) => vNames.has(p.source)));
  if (keep && !resetUndo && (shape ? pickedShown() : sameClips())
      && keep.orphans === S.orphans.map((p) => p.id).join()) { S.undo = keep.undo; S.redo = keep.redo; }
  // A pick notification belongs to its undo stack. Date corrections have their own cross-month Undo.
  if (!S.undo.length && toastAction === doUndo) $('#toast').hidden = true;
  cullCards.clear();
  setTitle();
  if (keep) {
    for (const n of keep.zoomed) if (S.clips.has(n)) S.zoomed.add(n);
    if (keep.cue && S.clips.has(keep.cue.source)) S.cue = keep.cue;
    if (keep.full && S.clips.has(keep.full)) S.full = keep.full;
  }
  buildDays();
  $('#showHidden').checked = !!S.showHidden;
  if (keep && (keep.sel === 'cue' ? S.cue : S.edits.picks.some((p) => p.id === keep.sel))) S.selectedId = keep.sel;
  else S.selectedId = S.edits.picks[0]?.id || null;
  refresh({ reloadPreview: true });
  if (keep) { window.scrollTo(0, keep.scroll); pageJumped(); }
  updateRenderButtons(v.render); $('#panelFoot').inert = false;
  setSaveState(S.edits.picks.length ? 'saved' : '', { quiet: true });
  pollProxies();
  renderSuggestUI();
  if (S.sug?.running) pollSuggest();
  noticeHidden();
  const hidden = !scanBusy && takeHiddenNew();   // a scan says it in its own message
  if (hidden) toast(hidden.text, 'Show', hidden.show, 12000);
  return v;
}

// Use the same set-aside ordering for a backup as for a month loaded from disk.
function takeMonthEdits(edits) {
  S.edits = edits;
  if (!Array.isArray(S.edits.hidden)) S.edits.hidden = [];
  // picks whose clip is not shown (folder removed, file missing, other orientation) are set aside, not dropped:
  // save() writes them back in place (_prev: the ids before each, nearest first), so they return with their clip
  const all = S.edits.picks;
  S.orphans = [];
  all.forEach((p, i) => { if (!S.clips.has(p.source)) S.orphans.push({ ...p, _prev: all.slice(0, i).reverse().map((q) => q.id) }); });
  S.edits.picks = all.filter((p) => S.clips.has(p.source));
}

// Scan every library folder for new, changed or moved clips (in place, read-only), then reload the month.
let scanBusy = false;
async function waitForScan(s, onTick) {
  const btn = $('#rescanBtn'), lbl = $('.rl', btn);
  btn.disabled = true; btn.classList.add('spinning');
  try {
    while (s.state === 'scanning') {
      onTick?.(s);
      lbl.textContent = s.converting?.length ? 'Converting…' : s.phase === 'probing' && s.toProbe ? `Scanning ${s.probed}/${s.toProbe}` : 'Scanning…';
      await new Promise((r) => setTimeout(r, 700));
      s = await api('/api/scan');
    }
  } finally { lbl.textContent = 'Scan'; btn.disabled = false; btn.classList.remove('spinning'); }
  const errs = [...(s.errors || []).map((e) => `${e.folder}: ${e.error}`), ...(s.failed || []).map((f) => `${f.path.split('/').pop()}: ${f.error}`)];
  if (errs.length) console.warn('Scan problems:\n' + errs.join('\n'));
  return { s, errs };
}
// follow = true: watch the scan already running (the startup one) instead of starting one.
async function rescanMonth(follow = false) {
  if (scanBusy || !S.project) return;
  if (!S.month || document.body.classList.contains('empty-project')) return settingsScan();   // a new clip may open the first month
  scanBusy = true;
  const btn = $('#rescanBtn');
  try {
    if (follow !== true) await flushSave();
    const { s } = await waitForScan(await (follow === true ? api('/api/scan') : api('/api/scan', { method: 'POST' })));
    btn.classList.add('spinning');
    const before = S.clips.size;
    await loadCatalog();
    await loadPeople();
    await loadMonths();
    if (!S.months.some(monthAvailable)) {
      await flushSave();
      await openOrFirst({ rescan: true });
      reportRejected(follow !== true);
      return;
    }
    await openMonth(S.opening?.month || S.month, { rescan: true });
    const added = S.rescanNew.size;
    const removed = Math.max(0, before + added - S.clips.size);
    const bad = rejectedFiles().length, problems = bad + (s.errors || []).length;
    const lib = s.state === 'error' ? 'Scan failed'
      : `Scanned ${s.total} file${s.total === 1 ? '' : 's'}: ${s.new} new${s.reattached ? `, ${s.reattached} moved` : ''}${s.missing ? `, ${s.missing} missing` : ''}`;
    const hidden = takeHiddenNew(), auto = follow !== true && canShowRejected();
    const action = hidden && (auto || !problems) ? hidden.show : problems ? () => (bad ? showRejected() : openSettings('library')) : null;
    toast(`${lib}${problems ? ` · ${plural(problems, 'problem')}` : ''} · ${monthName(S.month)}: `
      + [added || removed ? `${added} new clip${added === 1 ? '' : 's'}${removed ? `, ${removed} gone` : ''}` : hidden ? '' : 'no new clips', hidden?.text].filter(Boolean).join(', '),
      action && 'Show', action, hidden ? 12000 : 5000);
    if (auto) showRejected();
    const first = [...S.rescanNew][0];
    if (first) cardOf(first)?.scrollIntoView({ behavior: 'smooth', block: 'center' });
  } catch (e) { toast('Scan failed: ' + e.message); }
  finally { btn.disabled = false; btn.classList.remove('spinning'); scanBusy = false; }
}

