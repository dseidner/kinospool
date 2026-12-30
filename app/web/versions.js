'use strict';
// Preparing a restore keeps the current file first. Only the editor can replace it,
// as one normal undoable change, with the usual revision check on the final save.
function takeVersion(editor, { doc, setAside, setAsideDays, pickedClips }) {
  if (editor === LC) {
    lcSnap(null);
    lcReplace(doc.clips);
  } else if (editor === YR) {
    yrSnap(null);
    YR.doc = doc;
    yrAfterHistory(true);
  } else {
    revealPickedClips(pickedClips);
    snapshot(null, true);
    takeMonthEdits(doc);
    S.view.setAsideDays = { ...S.view.setAsideDays, ...setAsideDays };
    S.orphanWhy = { ...S.orphanWhy, ...setAside };   // undo can bring earlier set-aside picks back
    S.full = S.cue = null;
    S.selectedId = S.edits.picks[0]?.id || null;
    S.sel.clear(); S.selAnchor = null;
    afterHistory();
  }
}

// As on month load, any picked clip is visible regardless of shape. Keep
// already visible clips too, since undo can bring back their previous picks.
function revealPickedClips(clips) {
  const added = clips.filter((c) => !S.clips.has(c.name));
  if (!added.length) return;
  const view = S.view, days = new Map(view.days.map((d) => [d.date, d]));
  if (added.some((c) => !days.has(c.date))) throw new Error('The project dates changed. Reload this page.');
  for (const c of added) {
    S.clips.set(c.name, c);
    days.get(c.date).clips.push(c);
  }
  for (const d of view.days) d.clips.sort((a, b) => cpCmp(a.sortKey, b.sortKey));
  view.hiddenNames = view.hiddenNames.filter((name) => !S.clips.has(name));
  view.hiddenOrientation = view.hiddenNames.length;
  view.shown = S.clips.size;
  buildDays();
}

let versionsVisit = 0;
async function showVersions(editor) {
  if (anyModal() || S.opening || !S.project || (editor === S && !S.month)) return;
  const doc = editor === S ? S.month : editor === LC ? 'longclips' : 'year';
  const what = editor === S ? monthName(S.month) : editor === LC ? 'Long clips' : 'Full';
  const modal = $('#versionsModal'), list = $('#versionsList'), url = pUrl('/api/history/' + doc);
  const visit = ++versionsVisit;
  const visible = () => visit === versionsVisit && !modal.hidden;
  const view = S.view;
  const active = () => editor === S ? !S.opening && S.view === view && !YR.open && !LC.open
    : editor === LC ? LC.open : YR.open && !LC.open;
  const error = (message) => {
    if (visible()) list.replaceChildren(h('p', { class: 'set-err', role: 'alert' }, message));
  };
  const conflict = () => {
    if (!visible() || !active()) return;
    if (editor === S) monthConflict(); else editorConflict(editor);
    error('Another tab saved changes. Close this window and load the latest version.');
  };
  const check = (revision) => {
    if (!visible()) return false;
    if (!active() || editor.revision !== revision || editor.dirty || editor.saving || editor.conflict || OV.busy) {
      error('The editor changed. Reopen Earlier versions and try again.');
      return false;
    }
    return true;
  };

  endSkim(false);
  video.pause();
  if (LC.open) lcPlaySet(false);
  if (YR.open) yrPlaySet(false);
  $('#versionsTitle').textContent = 'Earlier versions · ' + what;
  list.textContent = 'Loading…';
  modal.hidden = false;
  syncEditorFocus();
  $('[data-close]', modal).focus();
  try {
    await flushAll();
    const revision = editor.revision;
    if (!check(revision)) return;
    const data = await api(url);
    if (!check(revision)) return;
    if (revision !== data.revision) return conflict();

    const restore = async (version) => {
      if (!check(revision)) return;
      list.textContent = 'Keeping the current version…';
      try {
        const r = await editorFetch(url, jsonReq('POST', { revision, id: version.id }));
        if (!check(revision)) return;
        if (r.status === 409) return conflict();
        const result = await r.json();
        if (!check(revision)) return;
        if (!r.ok || !result.doc) return error(result.error || 'Could not restore this version.');
        takeVersion(editor, result);
        closeModals();
      } catch (e) { error('Could not restore this version. ' + e.message); }
    };
    const confirmRestore = (version) => {
      const cancel = h('button', { class: 'btn ghost', onclick: draw }, 'Cancel');
      list.replaceChildren(
        h('p', {}, 'Restore ' + what + ' from ' + version.time + '?'),
        h('p', { class: 'set-desc' }, version.summary),
        h('p', {}, 'The current version will be kept. Press ⌘Z to undo.'),
        h('div', { class: 'cf-btns' }, cancel, h('button', { class: 'btn primary', onclick: () => restore(version) }, 'Restore')));
      cancel.focus();
    };
    function draw() {
      list.replaceChildren(...data.versions.map((version) => h('div', { class: 'version-row' },
        h('div', {}, version.time, h('div', { class: 'set-desc' }, version.summary)),
        h('span', { class: 'spacer' }),
        !version.same && h('button', { class: 'btn small', onclick: () => confirmRestore(version) }, 'Restore…'))));
      if (!data.versions.length) list.textContent = 'No earlier versions yet.';
      if (data.unreadable) list.prepend(h('p', { class: 'set-err', role: 'alert' }, 'Some earlier versions could not be read.'));
      $('button', list)?.focus();
    }
    draw();
  } catch (e) { error('Could not open earlier versions. ' + e.message); }
}
$('#monthVersions').onclick = () => showVersions(S);
$('#lcVersions').onclick = () => showVersions(LC);
$('#yrVersions').onclick = () => showVersions(YR);
window.addEventListener('hashchange', () => { if (!$('#versionsModal').hidden) closeModals(); });
