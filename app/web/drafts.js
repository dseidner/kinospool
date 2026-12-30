'use strict';
// Auto-picks. In the code and the saved file each one is a `draft`: a pick the user has not kept or changed yet.
// Each draft belongs to one visit, even if the user leaves and returns to the same month.
let draftJob = null;
let skippedDraftDays = [];
let lastFill = null;   // {step, ids}: the undo step taken for the newest fill, and the picks it added
let gapNote = '';   // the days with nothing suitable, while the line above the clips lists them
let draftsSeen = new Set();   // drafts shown in Cull since it opened, to tell "all reviewed" from "taken back"

function draftOptions(day) {
  const options = [];
  for (const c of liveClipsOn(day)) {
    if (S.sug?.failed?.[c.name]) continue;
    for (const sg of S.sug?.results?.[c.name] || []) {
      // A key photo has no overall score. Treat it as a neutral candidate.
      const score = sg.kind === 'live' ? 0 : sg.scores?.overall;
      if (sg.error || sg.scores?.utility || !Number.isFinite(score) || score < 0 ||
          !Number.isInteger(sg.inFrame) || sg.inFrame < 0 || sg.frames !== FPS ||
          sg.inFrame + sg.frames > c.duration * FPS + 1e-6 || !sg.crop) continue;
      options.push({ source: c.name, sg, score });
    }
  }
  return options.sort((a, b) => b.score - a.score);
}

function asDraft({ source, sg }) {
  return { id: 'p_' + crypto.randomUUID(), source, inFrame: sg.inFrame, frames: sg.frames,
    crop: { ...sg.crop }, note: '', draft: true };
}

function daysToDraft() {
  const taken = new Set(S.edits.picks.map((p) => clipOf(p).date));
  // A disconnected drive doesn't make the day of a known pick empty.
  for (const p of S.orphans) taken.add(S.view.setAsideDays?.[p.source]);
  return S.view.days.filter((d) => liveClipsOn(d).length && !taken.has(d.date));
}
// Of those, the days worth trying: not the ones whose clips are all analysed with nothing usable. A failed clip is tried again.
const daysToFill = () => daysToDraft().filter((d) => draftOptions(d).length
  || liveClipsOn(d).some((c) => !S.sug?.results?.[c.name] || S.sug.failed?.[c.name]));
const draftPicks = () => S.edits.picks.filter((p) => p.draft);
const autoPicks = (n) => plural(n, 'auto-pick');
// The newest fill, while it is still the last thing done: then taking it back is a plain undo of all of it.
// A redo saves the same step with whatever pick Cull is on by then, so that part is not compared.
const stepEdits = (step) => step?.slice(0, step.lastIndexOf(',"cullId"'));
const freshFill = () => (lastFill && stepEdits(S.undo.at(-1)) === stepEdits(lastFill.step)
  && lastFill.ids.every((id) => S.edits.picks.some((p) => p.id === id && p.draft)) ? lastFill : null);
function draftStatus(text = '', cancellable = false) {
  $('#draftProgress').hidden = !text;
  $('#draftStatus').textContent = text;
  $('#draftCancel').hidden = !cancellable;
  $('#draftMonth').disabled = !!draftJob;
  $('#suggestBtn').disabled = !!draftJob;
}

function leaveDraftMonth() {
  draftJob = null;
  skippedDraftDays = [];
  gapNote = '';
  draftStatus();
}

function cancelDraft() {
  const job = draftJob;
  if (!job || job.applied) return;
  draftJob = null;
  draftStatus('Cancelled. Nothing was added.');
  // Only undo an opt-in we started. An existing suggestion batch belongs to the month.
  if (job.started && !job.optedIn) {
    job.started.then(async () => {
      if (draftJob || S.view !== job.view) return;
      const off = await api(job.url, jsonReq('POST', { on: false, draftId: job.id }));
      if (draftJob || S.view !== job.view) return;
      S.sug = off;
      renderSuggestUI(); refresh();
      if (off.running) pollSuggest();
    }).catch(() => { if (!draftJob && S.view === job.view) draftStatus('Cancelled. Nothing was added. Analysis may still finish.'); });
  } else if (S.sug?.running) pollSuggest();
}
function draftGaps() {
  const open = new Set(daysToDraft().map((d) => +d.date.slice(8)));   // some may have a pick by now
  const days = skippedDraftDays.filter((d) => open.has(d));
  return days.length ? `Nothing suitable found for ${monthName(S.month)} ${days.join(', ')}. Pick ${days.length > 1 ? 'those days' : 'that day'} yourself.` : '';
}
// The save indicator can be scrolled out of sight, so a fill that is not saved yet says so until it is.
async function draftSaveNote(view) {
  const note = 'Auto-picks added but not saved yet. Still trying…';
  draftStatus(note);
  while (S.view === view && (S.dirty || S.saving) && !S.conflict) await sleep(300);
  if (S.view === view && !draftJob && $('#draftStatus').textContent === note) draftStatus();
}

async function draftMonth() {
  if (draftJob || !S.edits || S.opening || S.conflict || document.body.classList.contains('empty-project') || dateChangePending()) return;
  const days = new Set(daysToDraft().map((d) => d.date));
  if (!daysToFill().length && draftPicks().length) { reviewDrafts(); return; }
  if (!days.size) { toast('Every day with clips already has a pick.'); return; }
  const job = draftJob = { id: crypto.randomUUID(), url: pUrl('/api/suggest/' + S.month), view: S.view, optedIn: S.sug?.optedIn, started: null, applied: false };
  // What they are working on, to leave them to it if that has changed by the end.
  const work = () => JSON.stringify([S.cue, S.full, S.selectedId, popOpen(), !$('#frameMenu').hidden, !$('#projMenu').hidden]);
  const before = work(), step = S.undo.at(-1), byKey = !!keyFocus;
  const looking = `Finding the best second for ${plural(daysToFill().length || days.size, 'day')}`;
  skippedDraftDays = [];
  clearTimeout(sugTimer);
  draftStatus(looking + '… Nothing is added yet.', true);
  try {
    await flushSave();
    if (draftJob !== job) return;
    job.started = api(job.url, jsonReq('POST', { on: true, draftId: job.id }));
    let s = await job.started;
    while (draftJob === job && s.running) {
      draftStatus(`${looking}: ${s.done} of ${s.total} clips analysed. Nothing is added yet.`, true);
      await sleep(650);
      if (draftJob !== job) return;
      s = await api(job.url);
    }
    if (draftJob !== job) return;
    if (!s.optedIn || S.opening || S.conflict || OV.busy || LC.open || YR.open || anyModal()) {
      draftStatus('Stopped. Nothing was added. Try again in the month.');
      return;
    }
    if (s.days && [...S.clips.values()].some((c) => s.days[c.name] !== c.date)) {
      draftStatus('Clips or dates changed. Scan again before auto-picking.');
      return;
    }
    S.sug = s;
    renderSuggestUI();
    // Recheck the current picks, including manual changes made during analysis. A day that only came open
    // since the click (its pick was removed) was not asked for.
    const added = [];
    for (const d of daysToDraft().filter((x) => days.has(x.date))) {
      const best = draftOptions(d)[0];
      if (best) added.push(asDraft(best));
      else skippedDraftDays.push(+d.date.slice(8));
    }
    if (!added.length) {
      refresh();
      draftStatus(gapNote = draftGaps());
      if (!gapNote) toast('Every day with clips already has a pick.');
      return;
    }
    job.applied = true;
    const edited = S.undo.at(-1) !== step;
    draftStatus('Saving…');
    listMutate(null, () => added.forEach(insertPick));
    lastFill = { step: S.undo.at(-1), ids: added.map((p) => p.id) };
    renderDrafts();
    await flushSave();
    if (draftJob !== job) return;
    draftStatus();
    const first = S.edits.picks.find((p) => added.includes(p));
    if (first && !edited && freshFill() && work() === before && !S.cull && !LC.open && !YR.open && !anyModal()) {
      draftJob = null;
      showDraft(first, byKey);
    }
  } catch (e) {
    if (draftJob !== job) return;
    if (!job.applied) draftStatus('Could not auto-pick. Nothing was added. ' + e.message);
    else if (S.conflict || $('#saveState').dataset.state !== 'error') draftStatus();   // the banner says it, or a newer edit is on its way
    else draftSaveNote(job.view);
  } finally {
    if (draftJob === job) draftJob = null;
    if (!draftJob && S.view === job.view) {
      $('#draftMonth').disabled = $('#suggestBtn').disabled = false;
      renderSuggestUI();
    }
  }
}

const currentDraft = () => S.edits.picks.find((p) => p.id === MP.cur && p.draft);
function draftChoices(p) {
  const options = draftOptions(S.view.days.find((d) => d.date === clipOf(p).date));
  return { options, index: options.findIndex((o) => o.source === p.source && o.sg.inFrame === p.inFrame) };
}
function nextSuggestion(p) {
  const { options, index } = draftChoices(p);
  if (index >= 0 && options.length === 1) return null;
  return options[index + 1] || options[0];
}

// What to do with the auto-picks, wherever they are: the same bar at the top of Cull and in the month's side panel.
function renderDrafts() {
  const n = S.conflict ? 0 : draftPicks().length, fresh = freshFill(), k = fresh?.ids.length;
  const bar = (cull = false) => [
    h('span', { class: 'db-text' }, h('b', {}, !fresh ? `${autoPicks(n)} to review.` : `Added ${autoPicks(k)}${k < n ? `, ${n} to review` : ''}.`),
      cull ? ` ${n > 1 ? 'They are' : 'It is'} already in your video, so reviewing is optional.` : ' Already in your video.'),
    h('span', { class: 'db-acts' },
      cull ? null : h('button', { class: 'btn small', dataset: { act: 'review' }, title: 'Look through them in Cull. Optional: they are in your video either way', onclick: reviewDrafts }, 'Review'),
      h('button', { class: 'btn small', dataset: { act: 'keep' }, title: 'Accept every auto-pick you have not reviewed. You can undo this', onclick: keepAllDrafts }, n > 1 ? `Keep all ${n}` : 'Keep it'),
      h('button', { class: 'btn small', dataset: { act: 'remove' }, onclick: () => removeDrafts(fresh),
        title: fresh ? 'Take back what was just added. Your own picks stay' : 'Your own picks, and the auto-picks you kept or changed, stay. You can undo this' },
      fresh ? (k < n ? `Undo the last ${k}` : 'Undo auto-pick') : `Remove ${autoPicks(n)}`)),
  ];
  // Rebuilt only when it says something new, so a button keeps the focus and a click is never lost.
  // Replacing the button that was pressed leaves the focus on the bar, where the next Tab finds what is there now.
  const show = (el, key, kids) => {
    el.hidden = !key;
    if (el.dataset.key === key) return;
    const inside = el.contains(document.activeElement);
    el.dataset.key = key;
    el.replaceChildren(...(key ? kids() : []));
    if (inside) (key ? el : $(S.cull ? '#cullFromStart' : '#draftMonth')).focus({ preventScroll: true });
  };
  const key = n ? `${n}|${fresh ? fresh.ids.join() : ''}` : '';
  show($('#draftBar'), key, () => bar());
  document.body.classList.toggle('has-drafts', !!key);   // lifts the toast above it. Not body:has(): that restyles every clip on each change
  const fill = daysToFill().length;
  $('#draftMonth').hidden = $('#peAuto').hidden = !fill;
  $('#draftMonth').textContent = `Auto-pick ${plural(fill, 'day')}`;
  if (gapNote && $('#draftStatus').textContent === gapNote) draftStatus(gapNote = draftGaps());   // a day in it may have a pick by now
  if (S.cull) renderDraftReview(key, bar, show);
}
function renderDraftReview(key, bar, show) {
  const p = currentDraft(), left = draftPicks();
  for (const q of left) draftsSeen.add(q.id);
  const reviewed = !left.length && S.edits.picks.some((q) => draftsSeen.has(q.id));
  const gaps = left.length || reviewed ? draftGaps() : '', open = daysToDraft().length;
  show($('#draftSummary'), key || reviewed ? [key, reviewed, gaps, open].join('|') : '', () => [
    ...(key ? bar(true) : [h('span', { class: 'db-text' }, h('b', { class: 'ok' }, '✓ No auto-picks left to review.'),
      open ? ` ${plural(open, 'day')} still ${open > 1 ? 'have' : 'has'} no pick.` : ` ${monthName(S.month)} is ready.`),
    // The top bar can't be used from here.
    open ? '' : h('span', { class: 'db-acts' }, h('button', { class: 'btn small', onclick: () => { closeCull(); $('#renderBtn').click(); } }, `Render ${monthName(S.month)}`))]),
    gaps ? h('span', { class: 'db-gaps' }, gaps) : '']);
  $('#draftKeys').hidden = !left.length;
  $('#draftReview').hidden = !left.length;
  $('#draftKeep').hidden = $('#draftSwap').hidden = !p;
  $('#draftNext').hidden = !!p;
  if (!p) return;
  const { options, index } = draftChoices(p), swap = $('#draftSwap');
  swap.disabled = !nextSuggestion(p);
  swap.title = swap.disabled ? 'There is no other suggestion for this day. Remove it, or open it in the editor' : 'Use the next suggestion for this day (S)';
  $('span', swap).textContent = swap.disabled ? 'Only suggestion' : 'Try another' + (index >= 0 ? ` (${index + 1} of ${options.length})` : '');
  $('kbd', swap).hidden = swap.disabled;
}

function reviewDrafts() {
  if (S.opening || S.conflict) return;
  const p = draftPicks()[0];
  if (!p) return;
  showDraft(p, !!keyFocus);
}
// Opens Cull at a draft. By keyboard, the next Tab starts at the bar and not at the far end of the screen.
function showDraft(p, byKey) {
  MP.cur = p.id;
  openCull();
  if (byKey) setTimeout(() => $('#draftSummary').focus({ preventScroll: true }));   // after Cull has noted where to return
}
// The next one in the month's order after `order`, then from the start again.
function nextDraft(order = S.edits.picks.find((p) => p.id === MP.cur)?.order || 0) {
  const drafts = draftPicks();
  const next = drafts.find((q) => q.order > order) || drafts[0];
  if (!next) return;
  cullSelect(next.id);
  cullCards.get(next.id)?.scrollIntoView({ block: 'nearest' });
}
function keepDraft() {
  if (S.opening || S.conflict || !draftPicks().length || dateChangePending()) return;
  mpStop();
  const p = currentDraft();
  if (p) listMutate(null, () => { delete p.draft; });
  nextDraft();
}
function keepAllDrafts() {
  const drafts = draftPicks();
  if (!drafts.length || S.opening || S.conflict || dateChangePending()) return;
  listMutate(null, () => { for (const p of drafts) delete p.draft; });
  const done = S.ringComplete ? ` ${monthName(S.month)} is complete 🎉` : '';
  toast(`Kept ${autoPicks(drafts.length)}.${done}`, 'Undo', doUndo);
}
// Takes back the fill just made (as its button said) or, once something else has been done, every pick still marked
// as a draft. A step of its own, so ⌘Z brings them back.
function removeDrafts(fresh) {
  if (S.opening || S.conflict || dateChangePending()) return;
  const gone = new Set(fresh ? fresh.ids : draftPicks().map((p) => p.id));
  if (!gone.size) return;
  const byKey = !!keyFocus;
  if (S.cull) mpStop();
  const at = S.edits.picks.findIndex((p) => p.id === MP.cur);
  const near = [...S.edits.picks.slice(Math.max(0, at)), ...S.edits.picks.slice(0, Math.max(0, at)).reverse()].find((p) => !gone.has(p.id));
  listMutate(null, () => {
    S.edits.picks = S.edits.picks.filter((p) => !gone.has(p.id));
    if (gone.has(S.selectedId)) S.selectedId = S.edits.picks[0]?.id || null;
  }, { reloadPreview: true });
  if (S.cull) {
    if (fresh || !near) {   // back where they pressed Auto-pick
      closeCull();
      if (byKey) setTimeout(() => $('#draftMonth').focus({ preventScroll: true }));   // once the month is no longer covered
    }
    else if (gone.has(MP.cur)) {
      cullSelect(near.id);
      cullCards.get(near.id)?.scrollIntoView({ block: 'nearest' });
    }
  }
  toast(`Removed ${autoPicks(gone.size)}.${S.edits.picks.length ? ' Your other picks are still there.' : ''}`, 'Undo', doUndo);
}
function swapDraft() {
  const p = currentDraft();
  if (!p || S.opening || S.conflict || dateChangePending()) return;
  const option = nextSuggestion(p);
  if (!option) return;
  mpStop();
  const next = asDraft(option);
  listMutate(null, () => {
    S.edits.picks[S.edits.picks.indexOf(p)] = next;
    if (S.selectedId === p.id) S.selectedId = next.id;
    MP.cur = next.id;
  }, { reloadPreview: true });
  cullSelect(next.id);
}
$('#draftMonth').addEventListener('click', draftMonth);
$('#draftCancel').addEventListener('click', cancelDraft);
$('#draftKeep').addEventListener('click', keepDraft);
$('#draftSwap').addEventListener('click', swapDraft);
$('#draftNext').addEventListener('click', keepDraft);   // on an ordinary pick it keeps nothing and moves on
