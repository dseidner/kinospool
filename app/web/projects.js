'use strict';
// ------------------------------------------------------------------ projects: switch, new, duplicate
// The open project's name under the title is a button; its menu lists the projects, with New and Duplicate below.
// Switching loads the page again in the other project: every piece of state in these three files belongs to the open
// project, and a fresh page is the one way to be sure none of it is carried into another. This tab's unsaved edits are
// saved first. The server is only told so that a fresh browser opens the same project (POST /api/p/<id>/open).
const fmtRange = (p) => `${fmtDay(p.start)} to ${fmtDay(p.end)}`;
// The page title: "Jan · <project>" with a month open, else the project's name.
function setTitle() {
  const m = S.month && S.months.find((x) => x.month === S.month);
  document.title = S.project ? `${m ? m.tab + ' · ' : ''}${S.project.name} · ${S.app}` : S.app;
}
function renderProjBtn() {
  $('#projName').textContent = S.project ? S.project.name : S.dataFolder ? 'No project' : '';
  $('#projBtn').disabled = !S.dataFolder || S.sample;
  $('#sampleNote').hidden = !S.sample;
  $('#lcAddFile').hidden = S.sample;
  document.body.classList.toggle('no-project', !S.project);
  setTitle();
}
function closeProjMenu(refocus = false) {
  $('#projMenu').hidden = true; $('#projBtn').setAttribute('aria-expanded', 'false');
  if (refocus) $('#projBtn').focus();
}
let projMenuLoading = false;   // a second click while the list is being fetched must not open and close it
async function openProjMenu() {
  if (projMenuLoading) return;
  let d;
  projMenuLoading = true;
  try { d = await api('/api/projects'); } catch (e) { toast('Could not list the projects: ' + e.message); return; }
  finally { projMenuLoading = false; }
  if (anyModal() || LC.open || YR.open) return;   // something was opened over the page while the list was on its way
  const item = (kids, onclick, attrs = {}) => h('button', { role: 'menuitem', type: 'button', ...attrs, onclick: () => { closeProjMenu(); onclick(); } }, kids);
  const menu = $('#projMenu');
  menu.replaceChildren(...[   // replaceChildren does not skip null as h() does
    ...d.projects.map((p) => item([h('span', { class: 'pm-check', 'aria-hidden': 'true' }, p.id === S.project?.id ? '✓' : ''), h('span', { class: 'pm-name' }, p.name), h('span', { class: 'pm-range' }, fmtRange(p))],
      () => switchProject(p.id), { 'aria-current': p.id === S.project?.id ? 'true' : null, title: p.folder })),
    ...d.broken.map((b) => h('div', { class: 'pm-broken' }, `${b.id}: invalid project.json (${b.error})`)),
    d.projects.length || d.broken.length ? h('div', { class: 'pm-sep' }) : null,
    item([h('span', {}), h('span', { class: 'pm-name' }, 'New project…')], () => projectDialog(null, d.projects)),
    S.project ? item([h('span', {}), h('span', { class: 'pm-name' }, `Duplicate “${S.project.name}”…`)], () => projectDialog(S.project, d.projects)) : null,
    S.project ? item([h('span', {}), h('span', { class: 'pm-name' }, 'Delete project…')], deleteDialog) : null].filter(Boolean));
  menu.hidden = false; $('#projBtn').setAttribute('aria-expanded', 'true');
  ($('[aria-current]', menu) || $('button', menu)).focus();
}
$('#projBtn').addEventListener('click', () => ($('#projMenu').hidden ? openProjMenu() : closeProjMenu()));
document.addEventListener('pointerdown', (e) => { if (!$('#projMenu').hidden && !/** @type {Element} */ (e.target).closest?.('#projMenu, #projBtn')) closeProjMenu(); });
$('#projMenu').addEventListener('focusout', (e) => { if (e.relatedTarget && !e.relatedTarget.closest?.('#projMenu, #projBtn')) closeProjMenu(); });   // Tab leaves it
$('#projMenu').addEventListener('keydown', (e) => {
  if (e.key !== 'ArrowDown' && e.key !== 'ArrowUp') return;
  e.preventDefault(); e.stopPropagation();
  const items = $$('button', e.currentTarget), i = items.indexOf(document.activeElement);
  items[(i + (e.key === 'ArrowDown' ? 1 : items.length - 1)) % items.length].focus();
});
// Everything this tab has not saved yet, in the project it belongs to. Throws when something could not be saved.
async function flushAll() {
  leaveDraftMonth();
  if (!S.project) return;
  if (OV.busy) throw new Error('a date change is still being saved, try again in a moment');
  if (S.month) await flushSave();
  await lcFlush(); await yrFlush();
  if (LC.conflict || YR.conflict) throw new Error('open ' + (LC.conflict ? 'Long clips' : 'Full') + ' and load the latest version first');
  if (LC.dirty || YR.dirty) throw new Error('your latest edits could not be saved yet, try again');
}
async function switchProject(id) {
  if (id === S.project?.id) return;
  try { await flushAll(); } catch (e) { toast('Still in this project: ' + e.message); return; }
  try { await apiJson(`/api/p/${id}/open`, { method: 'POST' }); } catch (e) { toast('Could not open that project: ' + e.message); return; }
  enterProject(id);
}
// Load the page in a project. Everything of this tab's must be saved by now (flushAll).
function enterProject(id) {
  try { localStorage.setItem('osad.project', id); localStorage.removeItem('osad.month'); } catch {}
  history.replaceState(null, '', location.pathname);   // the month in the address is this project's
  location.reload();
}
// Shared Web Locks signal other tabs in this browser. Server-side checks also
// cover active work and reserve the old URL against writes by sleeping tabs.
const projectLock = () => 'osad.project.' + S.project.id;
function registerProjectTab() {
  if (!S.project || !navigator.locks) return;
  navigator.locks.request(projectLock(), { mode: 'shared' }, () => new Promise((resolve) => {
    window.addEventListener('pagehide', () => resolve(null), { once: true });
  }));
}
window.addEventListener('pageshow', (e) => { if (e.persisted) registerProjectTab(); });

async function deleteDialog() {
  const form = $('#pmForm'), modal = $('#projectModal');
  const cancel = h('button', { class: 'btn ghost', type: 'button', 'data-close': true }, 'Cancel');
  const go = h('button', { class: 'btn danger', type: 'submit', disabled: true }, 'Move to Trash');
  const err = h('p', { class: 'set-err', role: 'alert' });
  const url = pUrl('/api/trash');
  $('#pmTitle').textContent = 'Delete “' + S.project.name + '”?';
  form.replaceChildren(
    h('p', {}, 'Move the whole project folder to Trash, including picks, history, long clips, music copies, renders and exports?'),
    h('p', {}, 'Source clips, shared previews and other projects stay where they are. Close this project in other tabs first.'),
    err, h('div', { class: 'pm-btns' }, cancel, go));
  const visible = () => !modal.hidden && form.contains(go);
  modal.hidden = false; syncEditorFocus(); cancel.focus();
  let confirmation;
  form.onsubmit = async (event) => {
    event.preventDefault();
    if (go.disabled || !confirmation) return;
    go.disabled = true; err.textContent = '';
    try {
      if (navigator.locks && (await navigator.locks.query()).held.filter((l) => l.name === projectLock()).length > 1)
        throw new Error('This project is open in another tab. Close it and try again.');
      await flushAll();
      if (!visible()) return;
      await apiJson(url, jsonReq('POST', confirmation));
      enterProject('');
    } catch (e) {
      err.textContent = e.message;
      // If the project changed meanwhile, asking again must be about the project as it is now.
      try {
        const now = await apiJson(url, {});
        if (now.name === S.project.name) confirmation = now;
      } catch {}
      go.disabled = false;
    }
  };
  try {
    await flushAll();
    confirmation = await apiJson(url, {});
    if (confirmation.name !== S.project.name) throw new Error('The project name changed. Reload first.');
    go.disabled = false;
  } catch (e) { err.textContent = e.message; }
}

// The New project dialog (src null) or the Duplicate dialog (src: the open project). On success the new project is opened.
// A new project starts from a preset. A preset only fills in what POST /api/projects is sent (the range, the label's
// pattern, picks per day, the length of a new pick): nothing records which one was used, and the project is an
// ordinary project afterwards, with all of it in Settings.
const PROJECT_PRESETS = [['year', 'A year'], ['trip', 'A trip'], ['custom', 'Custom']];
const isoDay = (d) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
function projectDialog(src, projects) {
  const form = $('#pmForm');
  $('#pmTitle').textContent = src ? `Duplicate “${src.name}”` : 'New project';
  // a year project is this calendar year by default, or the one after the open project when that covers today
  const today = new Date(), iso = isoDay(today);
  const y = S.project && S.project.start <= iso && iso <= S.project.end ? +S.project.end.slice(0, 4) + 1 : today.getFullYear();
  const taken = new Set(projects.map((p) => p.name));
  let copyName = src && `${src.name} copy`;
  for (let n = 2; src && taken.has(copyName); n++) copyName = `${src.name} copy ${n}`;
  const st = { preset: 'year', named: false, dated: false };
  const name = h('input', { type: 'text', class: 'set-in', id: 'pmName', maxlength: 80, required: true, autocomplete: 'off', value: src ? copyName : String(y),
    oninput: () => { st.named = name.value.trim() !== ''; } });
  const year = h('input', { type: 'number', class: 'set-in', id: 'pmYear', min: 1, max: 9999, step: 1, required: true, value: y, style: { width: '110px' },
    oninput: () => { if (!st.named) name.value = year.value; } });
  const start = h('input', { type: 'date', class: 'set-in', id: 'pmStart', 'aria-label': 'First day', required: true, oninput: () => { st.dated = true; } });
  const end = h('input', { type: 'date', class: 'set-in', 'aria-label': 'Last day', required: true, oninput: () => { st.dated = true; } });
  const seg = (group, options, value, onpick = (_value) => {}) => {
    const el = h('div', { class: 'seg-choice', role: 'radiogroup' }, options.map(([v, text]) => h('label', { class: v === value ? 'on' : '' },
      h('input', { type: 'radio', name: group, value: v, checked: v === value, onchange: () => { $$('label', el).forEach((l) => l.classList.toggle('on', $('input', l).checked)); onpick(v); } }), text)));
    return el;
  };
  const shape = seg('pmShape', [['9:16', 'Portrait'], ['16:9', 'Landscape']], S.project?.video.aspect || '9:16');
  const label = h('select', { class: 'set-sel', id: 'pmLabel' }, LABEL_PRESETS.map(([v, text]) => h('option', { value: v, selected: v === '{MMM}' }, text)));
  const ppd = numChoice({ options: PICKS_PER_DAY, value: 1, min: 0, max: 20, unit: 'a day (0 to 20)', label: 'Picks per day' });
  const len = numChoice({ options: PICK_LENGTHS, value: FPS, min: 1, max: 300, unit: 'frames (30 a second)', label: 'New picks are' });
  const yearBox = h('div', {}, h('label', { for: 'pmYear' }, 'Year'), year);
  const dateBox = h('div', {}, h('label', { for: 'pmStart' }, 'Dates'), h('div', { class: 'set-rowline' }, start, h('span', { class: 'dim' }, ' to '), end));
  const customBox = h('div', {}, h('label', { for: 'pmLabel' }, 'Label in the corner'), label, h('label', {}, 'Picks per day'), ppd.el, h('label', {}, 'New picks are'), len.el);
  const note = h('div', { class: 'set-desc', style: { marginTop: '12px' } });
  const NOTES = { year: 'The whole year, with a target of one pick a day. Picks are one second long and carry the month in the corner (Jan).',
    trip: 'Any dates, with no target: pick as much or as little of each day as you like. Picks are one second long and carry the date in the corner (Jan 14).',
    custom: 'Any dates, with the label, the target and the length of a pick chosen here.' };
  const setPreset = (v) => {
    st.preset = v;
    yearBox.hidden = v !== 'year'; dateBox.hidden = v === 'year'; customBox.hidden = v !== 'custom';
    // a field of another preset is not checked and not sent. By the preset, not by what is hidden: the dialog itself is
    // still hidden the first time this runs
    year.disabled = v !== 'year'; start.disabled = end.disabled = v === 'year';
    for (const el of $$('input, select', customBox)) el.disabled = v !== 'custom';
    if (!st.named) name.value = v === 'year' ? year.value : '';
    name.placeholder = v === 'trip' ? 'Italy trip' : '';
    if (!st.dated) {   // a trip starts as the week from today, a custom project as the year
      const week = new Date(today); week.setDate(week.getDate() + 6);
      [start.value, end.value] = v === 'trip' ? [iso, isoDay(week)] : [`${year.value}-01-01`, `${year.value}-12-31`];
    }
    note.textContent = `${NOTES[v]} It starts empty, uses the same library of clips, and everything here except its folder's name can be changed later in Settings.`;
  };
  const err = h('div', { class: 'set-err', role: 'alert', hidden: true });
  const go = h('button', { class: 'btn primary', type: 'submit' }, src ? 'Duplicate and open' : 'Create and open');
  form.replaceChildren(...[   // replaceChildren does not flatten arrays as h() does
    src ? null : seg('pmPreset', PROJECT_PRESETS, st.preset, setPreset),
    h('label', { for: 'pmName' }, 'Name'), name,
    src ? h('div', { class: 'set-desc', style: { marginTop: '12px' } }, `The copy has the same settings (${fmtRange(src)}), picks, long clips, full video and music, and shares the library. `
        + 'From then on the two are separate: changing one never changes the other. Renders are not copied; rendering the copy again reuses what is already cut.')
      : [yearBox, dateBox, h('label', {}, 'Shape'), shape, customBox, note],
    err,
    h('div', { class: 'pm-btns' }, h('button', { class: 'btn ghost', type: 'button', 'data-close': true }, 'Cancel'), go)].flat().filter(Boolean));
  if (!src) setPreset(st.preset);
  // what the preset comes to: the body of POST /api/projects
  const newBody = () => {
    const yr = String(Math.round(+year.value)).padStart(4, '0'), custom = st.preset === 'custom';
    return { name: name.value,
      ...(st.preset === 'year' ? { start: `${yr}-01-01`, end: `${yr}-12-31` } : { start: start.value, end: end.value }),
      picksPerDay: custom ? ppd.get() : st.preset === 'trip' ? 0 : 1,
      video: { aspect: $('input:checked', shape).value, defaultFrames: custom ? len.get() : FPS,
        label: { pattern: custom ? label.value : st.preset === 'trip' ? '{MMM} {d}' : '{MMM}' } } };
  };
  form.onsubmit = async (e) => {
    e.preventDefault();
    if (go.disabled) return;
    go.disabled = true; err.hidden = true;
    let made;
    try {
      // before anything is made: a copy is of what is on disk, and the page is left for the new project either way
      await flushAll();
      made = await apiJson('/api/projects', jsonReq('POST', src ? { name: name.value, from: src.id } : newBody()));
    } catch (ex) { err.textContent = ex.message; err.hidden = false; go.disabled = false; return; }
    // it exists now: from here the dialog must not be able to make it a second time, whatever else fails
    try { await apiJson(`/api/p/${made.id}/open`, { method: 'POST' }); } catch {}   // only what a fresh browser opens
    enterProject(made.id);
  };
  $('#projectModal').hidden = false;
  syncEditorFocus();   // remember how the menu was activated before focusing the form
  name.focus(); name.select();
}

// ------------------------------------------------------------------ first run
// Three steps, each a screen that exists anyway: make the data folder (below), make a project (the New project dialog,
// opened by loadProject when there is none), add the folder with the clips (Settings → Library folders, opened by
// boot when the library has none).
// d: what GET /api/projects answered with no data folder. Resolves with its answer once there is one.
function firstRun(d) {
  return new Promise((done) => {
    const FR = { path: d.looked || d.suggested || '', err: '', busy: '', picking: false, noPicker: false };
    const create = async (trial = false) => {
      if (FR.busy || FR.picking) return;
      FR.busy = trial ? 'sample' : 'data'; FR.err = ''; draw();
      let r;
      try { r = trial ? await apiJson('/api/sample', jsonReq('POST', {})) : await apiJson('/api/data', jsonReq('POST', { path: FR.path })); }
      catch (e) {
        // made meanwhile (another tab, or this one's request answered late): go on with what is there
        const now = await api('/api/projects').catch(() => null);
        if (now?.dataFolder && !!now.sample === trial) return done(now);
        if (now?.dataFolder) {
          FR.busy = ''; FR.err = 'Setup finished in another tab. Reload to see what it opened.'; draw(); return;
        }
        FR.busy = ''; FR.err = e.message; draw('frPath'); return;
      }
      if (r.warning) toast(r.warning, null, null, 15000);
      done(r);
    };
    const choose = async () => {
      if (FR.busy || FR.picking) return;
      FR.picking = true; FR.err = ''; draw();
      try {
        const r = await api('/api/choose-folder?for=data', { method: 'POST' });
        if (r.status === 'ok') FR.path = r.path;
        else if (r.status !== 'cancelled') {
          if (r.status === 'unavailable') FR.noPicker = true;
          FR.err = r.error || 'The folder picker did not work. Type the path instead.';
        }
      } catch (e) { FR.err = e.message; }
      FR.picking = false; draw('frCreate');
    };
    function draw(focus) {
      const input = h('input', { class: 'set-in grow', type: 'text', id: 'frPath', 'aria-label': 'Data folder', autocomplete: 'off', spellcheck: 'false',
        value: FR.path, disabled: FR.busy || FR.picking, oninput: (e) => { FR.path = e.target.value; } });
      $('#days').replaceChildren(h('form', { class: 'first-run', onsubmit: (e) => { e.preventDefault(); create(); } },
        h('h2', {}, 'Choose where the app keeps its data'),
        h('p', {}, 'Everything the app writes goes into one data folder: your projects with their picks and settings, the finished videos, and the previews it makes of your clips. '
          + 'Your own video files stay where they are and are only read, never moved or changed.'),
        h('p', {}, 'The previews take space, so choose a disk with room. It can be a new folder, an empty one, or a data folder this app made before.'),
        d.looked ? h('p', { class: 'dim' }, `The app was started with ${d.looked}, which is not a data folder yet.`) : null,
        h('div', { class: 'set-rowline' }, input,
          FR.noPicker ? null : h('button', { class: 'btn', type: 'button', disabled: FR.busy || FR.picking, onclick: choose }, FR.picking ? 'Choosing…' : 'Choose…'),
          h('button', { class: 'btn primary', type: 'submit', id: 'frCreate', disabled: FR.busy || FR.picking }, FR.busy === 'data' ? 'Creating…' : 'Create')),
        FR.err ? h('div', { class: 'set-err', role: 'alert' }, FR.err) : null,
        h('p', { class: 'dim' }, 'Next: name your first project, then point the app at the folder with your clips.'),
        h('div', { class: 'trial' },
          h('p', {}, 'Explore a six-day trip first. The sample and all its edits disappear when you stop the server.'),
          h('button', { type: 'button', class: 'btn', disabled: FR.busy || FR.picking, onclick: () => create(true) },
            FR.busy === 'sample' ? 'Making sample clips…' : 'Try it with sample clips'))));
      if (focus) $('#' + focus)?.focus();
    }
    draw('frPath');
    $('#frPath').select();
  });
}

// ------------------------------------------------------------------ boot
async function loadProject() {
  let d = await api('/api/projects');
  S.app = d.app;   // the app's name is the server's to say (config.APP_NAME); the bar's short form is written into the page
  const needsProject = (off) => {   // what cannot work without an open project (Settings: without a data folder)
    for (const b of ['#renderBtn', '#pfRender', '#playRenderBtn', '#cullBtn', '#pfCull', '#longBtn', '#rescanBtn', '#suggestBtn']) $(b).disabled = off;
    $('#settingsBtn').disabled = !S.dataFolder;
  };
  const big = (...kids) => {   // no project to open: say why
    $('#days').replaceChildren(h('div', { class: 'loading-big' }, ...kids));
    needsProject(true);
  };
  if (d.startError) {
    needsProject(true);
    $('#days').replaceChildren(h('div', { class: 'first-run', role: 'alert' },
      h('h2', {}, 'Could not start the editor'), h('p', { class: 'problem' }, d.startError),
      h('p', {}, 'Stop the server with Ctrl-C, fix the problem and start it again.')));
    return false;
  }
  if (!d.dataFolder) {
    renderProjBtn(); needsProject(true);
    d = await firstRun(d);
    $('#days').replaceChildren(h('div', { class: 'loading-big' }, 'Loading…'));
  }
  S.sample = !!d.sample;
  S.sampleSession = d.sampleSession;
  S.dataFolder = d.dataFolder || null;
  renderProjBtn(); needsProject(false);   // a data folder that was adopted may have projects: on as on any start
  if (!d.projects.length) {
    big(`No projects in ${d.dataFolder} yet.`,
      d.broken.length ? h('div', { style: { marginTop: '16px' } }, d.broken.map((b) => `${b.id}: ${b.error}`).join(' · ')) : null,
      h('div', { style: { marginTop: '16px' } }, h('button', { class: 'btn primary', onclick: () => projectDialog(null, []) }, 'New project')));
    if (!d.broken.length) projectDialog(null, []);   // nothing to do here but make one
    return false;
  }
  S.brokenProjects = d.broken || [];
  if (S.brokenProjects.length) toast(`Invalid project.json in ${S.brokenProjects.map((b) => `${b.id} (${b.error})`).join(' · ')}`, null, null, 9000);
  let id = null;
  try { id = localStorage.getItem('osad.project'); } catch {}
  S.project = d.projects.find((p) => p.id === id) || d.projects.find((p) => p.id === d.lastProject) || d.projects[0];
  applyOutputSize();
  try { localStorage.setItem('osad.project', S.project.id); } catch {}
  renderProjBtn();
  renderLenCtl();
  registerProjectTab();
  projectReady();
  return true;
}
async function boot() {
  loadSettings();
  if (!await loadProject()) return;
  await loadPeople();
  const scan = await api('/api/scan').catch(() => ({}));
  await loadMonths();
  if (scan.state === 'scanning' && !S.months.some((x) => x.files)) {   // first run: nothing catalogued yet
    $('#days').replaceChildren(h('div', { class: 'loading-big' }, 'Scanning the library folders for clips…'));
    await waitForScan(scan);
    await loadCatalog();
    await loadMonths();
    reportRejected(false);
  } else if (scan.state === 'scanning') scanBusy = true;
  const fromHash = location.hash.slice(1);
  const valid = (m) => S.months.some((x) => x.month === m && monthAvailable(x));
  let m = valid(fromHash) ? fromHash : null;
  if (!m) { try { m = localStorage.getItem('osad.month'); } catch {} if (!valid(m)) m = firstMonth(); }
  if (!m) {
    // a library with no folders (a new data folder) shows nothing in any project: go straight to where one is added.
    // Adding it there scans, and the scan's end opens the first month with clips (reloadView).
    const cfg = await api('/api/settings').catch(() => null);
    const none = cfg && !cfg.folders.length;
    showEmptyLibrary(none);
    if (none && !anyModal()) openSettings('library');
    return;
  }
  if (location.hash.slice(1) !== m) history.replaceState(null, '', '#' + m);
  await openMonth(m);
  if (fromHash === 'year') location.hash = 'year';
  if (scanBusy) { scanBusy = false; rescanMonth(true); }   // a startup scan was running: show it, reload when done
}
window.addEventListener('hashchange', () => {
  const m = location.hash.slice(1);
  if (m === 'year') { leaveDraftMonth(); if (S.project) yrOpen(); return; }
  if (YR.open) yrClose();
  const pick = S.openPick; S.openPick = null;   // from the full video: open the month at this pick
  const show = () => { if (pick && S.month === m && S.edits?.picks.some((p) => p.id === pick)) select(pick, { scroll: true }); };
  if (m && (S.opening || m !== S.month) && S.months.some((x) => x.month === m && monthAvailable(x))) {
    openMonth(m).then((loaded) => {
      if (!loaded) return;
      try { localStorage.setItem('osad.month', m); } catch {}
      show();
    }, (e) => toast('Could not open month: ' + e.message));
  }
  else show();
});
document.addEventListener('keydown', appKey);
boot().catch((e) => { $('#days').replaceChildren(h('div', { class: 'loading-big' }, 'Could not load: ' + e.message)); });
