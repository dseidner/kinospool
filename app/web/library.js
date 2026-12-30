'use strict';
// ------------------------------------------------------------------ month grid
let stripObserver;
const SVGNS = 'http://www.w3.org/2000/svg';
function svgIcon(paths) {
  const svg = document.createElementNS(SVGNS, 'svg');
  svg.setAttribute('viewBox', '0 0 24 24'); svg.setAttribute('width', '14'); svg.setAttribute('height', '14'); svg.setAttribute('aria-hidden', 'true'); svg.setAttribute('class', 'ic');
  for (const d of paths) { const q = document.createElementNS(SVGNS, 'path'); q.setAttribute('d', d); svg.append(q); }
  return svg;
}
const trashIcon = () => svgIcon(['M4 7h16', 'M10 11v6', 'M14 11v6', 'M6 7l1 12a2 2 0 0 0 2 2h6a2 2 0 0 0 2-2l1-12', 'M9 7V4h6v3']);
const scissorsIcon = () => svgIcon(['M9 6a3 3 0 1 1-6 0a3 3 0 0 1 6 0z', 'M9 18a3 3 0 1 1-6 0a3 3 0 0 1 6 0z', 'M20 4L8.12 15.88', 'M14.47 14.48L20 20', 'M8.12 8.12L12 12']);
const speakerIcon = (muted) => svgIcon(['M11 5L6 9H2v6h4l5 4V5z', ...(muted ? ['M22 9l-6 6', 'M16 9l6 6'] : ['M15.54 8.46a5 5 0 0 1 0 7.07', 'M19.07 4.93a10 10 0 0 1 0 14.14'])]);
const expandIcon = () => svgIcon(['M15 3h6v6', 'M9 21H3v-6', 'M21 3l-7 7', 'M3 21l7-7']);
const shrinkIcon = () => svgIcon(['M4 14h6v6', 'M20 10h-6V4', 'M14 10l7-7', 'M3 21l7-7']);
// clips that already have a long clip keep their scissors lit (LC lives in clipedit.js, loaded after this file)
const LONG_TITLE = ['Edit as a long clip: trim it, add fades and a title', 'Open the long clip made from this clip'];
function markLongClips() {
  const doc = typeof LC !== 'undefined' ? LC.doc : null;
  const have = new Set(doc ? doc.clips.map((c) => c.source) : []);
  for (const card of $$('#days .clip')) {
    const on = have.has(card.dataset.name);
    if (card.classList.contains('haslong') === on) continue;
    card.classList.toggle('haslong', on);
    const b = $('.longbtn', card); if (b) { b.title = LONG_TITLE[+on]; b.setAttribute('aria-label', on ? 'Open its long clip' : 'Long clip'); }
  }
}
const restoreIcon = () => svgIcon(['M4 12a8 8 0 1 0 2.4-5.7', 'M4 4v5h5']);
const isHidden = (name) => S.edits.hidden.includes(name);

// Trash a clip from this month's timeline (the file itself is never touched).
// Its picks go with it; one undo brings both back.
function hideClip(name) {
  const n = picksOf(name).length;
  if (S.cue?.source === name) { S.cue = null; if (isCue()) S.selectedId = null; }
  if (S.full === name) S.full = null;
  const selGone = realSel()?.source === name;
  listMutate('hide', () => {
    if (!S.edits.hidden.includes(name)) S.edits.hidden.push(name);
    S.edits.picks = S.edits.picks.filter((p) => p.source !== name);
  }, { reloadPreview: true });
  if (selGone || !selPick()) select(null);
  toast(`Clip removed from timeline${n ? ` (and its ${n === 1 ? 'pick' : n + ' picks'})` : ''}`, 'Undo', doUndo);
}
function unhideClip(name) {
  listMutate('unhide', () => { S.edits.hidden = S.edits.hidden.filter((x) => x !== name); });
  toast('Clip restored', 'Undo', doUndo);
}

// ------------------------------------------------------------------ date / time / person overrides
// Stored in the catalog (POST /api/p/<id>/overrides), never in the file. They are not part of the edit-list undo:
// each change gets its own toast with Undo, which puts back the previous overrides of exactly those clips
// (the server moves picks / removed entries between months both ways, in every project).
// The date in the editor is the project day (the column the clip is under), the time is the real time: the server
// turns the day into the wall-clock date it stores ({set: {day}}), so nothing here knows the day-start rule.
const OV = { busy: false, anchor: null, kind: null };
const SRC_TEXT = { creationdate: "phone's local time", filetime: "file's modified date: no capture date in the file" };
const srcText = (src) => SRC_TEXT[src] || `recorded time (UTC), shown in ${(S.homeTz || 'home time').replace(/_/g, ' ')}`;
const fmtDay = (ds, year = true) => `${+ds.slice(8)} ${MONTH_NAMES[+ds.slice(5, 7) - 1].slice(0, 3)}${year ? ' ' + ds.slice(0, 4) : ''}`;
// "March", or "March 2027" when the project's range has two Marches, or the month is not in the range at all
const monthName = (m) => { const n = +m.slice(5), ms = S.months || []; return MONTH_NAMES[n - 1] + (ms.some((x) => x.month === m) && ms.filter((x) => +x.month.slice(5) === n).length === 1 ? '' : ' ' + m.slice(0, 4)); };
// What the date editors say about a chosen project day: where the clips go, and whether that day is in the project.
const dayNote = (d, what, aside) => {
  if (!d) return '';
  const m = d.slice(0, 7), out = d < S.project.start || d > S.project.end;
  const moves = m !== S.month ? `Moves ${what} to ${monthName(m)}.` : '';
  return out ? `${moves ? moves + ' ' : ''}That day is outside this project's range (${fmtDay(S.project.start)} to ${fmtDay(S.project.end)}): ${aside}.` : moves;
};
const dateOv = (c) => c.overridden.includes('date') || c.overridden.includes('time');
const dateUnsure = (c) => c.dateSource === 'filetime' && !dateOv(c);
const personName = (id) => (id ? S.people?.get(id)?.name || id : 'Nobody');
const fromFile = (c) => `${fmtDay(c.orig.date)}, ${c.orig.time} (${srcText(c.dateSource)})`;
const whenTitle = (c) => (dateOv(c) ? `Date/time set by you. From the file: ${fromFile(c)}` : `From the file: ${fromFile(c)}`) + '\nClick to change the date, time or person';
const whoTitle = (c) => `${personName(c.who)}${c.overridden.includes('who') ? ` (set by you; camera says ${personName(c.orig.who)})` : ' (from the camera)'}\nClick to change`;
const normTime = (v) => (/^\d\d:\d\d$/.test(v) ? v + ':00' : v);
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

// person choice: '' = from the camera, 'none' = nobody, else a person id
function whoSelect(value, camWho) {
  return h('select', { class: 'set-sel' },
    h('option', { value: '', selected: value === '' }, `From camera (${personName(camWho)})`),
    h('option', { value: 'none', selected: value === 'none' }, 'Nobody'),
    [...(S.people?.values() || [])].map((p) => h('option', { value: p.id, selected: value === p.id }, p.name)));
}
const whoPatch = (v) => (v === '' ? { clear: ['who'] } : { set: { who: v === 'none' ? null : v } });

// ---- the popover (one at a time): a clip's editor or a bulk action's options
const popOpen = () => !$('#ovPop').hidden;
function closePop() { $('#ovPop').hidden = true; OV.anchor = null; OV.kind = null; }
function showPop(anchor, kind, kids, above = false) {
  endSkim();
  const pop = $('#ovPop');
  pop.replaceChildren(...kids.filter((x) => x));
  pop.hidden = false;
  OV.anchor = anchor; OV.kind = kind; OV.above = above;
  placePop();
  $('input, select', pop)?.focus();
}
function placePop() {
  const pop = $('#ovPop'), a = OV.anchor;
  if (!a?.isConnected) { closePop(); return; }
  const r = a.getBoundingClientRect(), pw = pop.offsetWidth, ph = pop.offsetHeight;
  const x = Math.min(window.innerWidth - pw - 8, Math.max(8, r.left + r.width / 2 - pw / 2));
  let y = OV.above ? r.top - ph - 8 : r.bottom + 6;
  if (!OV.above && y + ph > window.innerHeight - 8) y = r.top - ph - 6;
  pop.style.left = `${x}px`; pop.style.top = `${Math.max(66, y)}px`;
}
window.addEventListener('scroll', () => { if (popOpen()) placePop(); }, { passive: true });
document.addEventListener('pointerdown', (e) => {
  if (popOpen() && !$('#ovPop').contains(e.target) && !OV.anchor?.contains(e.target)) closePop();
}, true);
const popHead = (title, sub) => h('div', { class: 'ovp-h' }, h('b', {}, title), sub ? h('span', { class: 'mono' }, sub) : null);
const popBtns = (apply, label = 'Save', extra = null) => h('div', { class: 'ovp-btns' }, extra, h('span', { class: 'spacer' }),
  h('button', { class: 'btn small ghost', onclick: closePop }, 'Cancel'), h('button', { class: 'btn small primary', onclick: apply }, label));
const onEnter = (fn) => (e) => { if (e.key === 'Enter') { e.preventDefault(); fn(); } };

function openClipEditor(name, anchor) {
  const c = S.clips.get(name);
  if (!c || OV.busy) return;
  if (popOpen() && OV.anchor === anchor) { closePop(); return; }
  const curWho = c.overridden.includes('who') ? (c.who ?? 'none') : '';
  const date = h('input', { type: 'date', class: 'set-in', value: c.date, required: true });
  const time = h('input', { type: 'time', class: 'set-in', step: 1, value: c.time, required: true });
  const who = whoSelect(curWho, c.orig.who);
  const note = h('div', { class: 'ovp-note' });
  const upd = () => { note.textContent = dayNote(date.value, picksOf(name).length ? 'this clip and its picks' : 'this clip', picksOf(name).length ? 'it is not shown and its picks are set aside' : 'it is not shown'); };
  [date, time].forEach((el) => el.addEventListener('input', upd));
  const apply = () => {
    const d = date.value, t = normTime(time.value);
    if (!d || !/^\d\d:\d\d:\d\d$/.test(t)) { note.textContent = 'Enter a date and a time.'; return; }
    const set = {}, clear = [];
    // a new day or a new time: the day is sent either way, because the wall-clock date depends on both (the
    // server drops whatever ends up equal to the file's own date or time)
    if (d !== c.date || t !== c.time) { set.day = d; if (t !== c.time) set.time = t; }
    if (who.value !== curWho) { const w = whoPatch(who.value); Object.assign(set, w.set); clear.push(...(w.clear || [])); }
    if (!Object.keys(set).length && !clear.length) { closePop(); return; }
    changeOverrides({ ids: [name], set, clear }, 'Clip updated');
  };
  [date, time].forEach((el) => el.addEventListener('keydown', onEnter(apply)));
  showPop(anchor, 'clip:' + name, [
    popHead('Date, time and person', name),
    h('div', { class: 'ovp-file' }, h('span', { class: 'dim' }, 'From the file: '), `${fmtDay(c.orig.date)}, ${c.orig.time}`,
      h('span', { class: c.dateSource === 'filetime' ? 'warn' : 'dim' }, ` · ${srcText(c.dateSource)}`)),
    h('div', { class: 'ovp-grid' },
      h('label', {}, 'Date'), date, h('label', {}, 'Time'), time,
      h('label', {}, 'Person'), who),
    S.project.dayStartsAt ? h('div', { class: 'ovp-file dim' }, `The date is the day it counts for: this project's day starts at ${S.project.dayStartsAt} am.`) : null,
    c.camera ? h('div', { class: 'ovp-file dim' }, `Camera: ${c.camera}`) : h('div', { class: 'ovp-file dim' }, 'The file does not say which camera filmed it.'),
    note,
    popBtns(apply, 'Save', h('button', { class: 'btn small ghost', disabled: !dateOv(c), title: 'Clear the date and time you set; use what the file says',
      onclick: () => changeOverrides({ ids: [name], clear: ['date', 'time'] }, "Date reset to the file's") }, "Reset to file's date")),
  ]);
  upd();
}

async function flushSave() {
  clearTimeout(S.saveTimer);
  for (let i = 0; S.saving && i < 400; i++) await sleep(25);
  if (S.dirty) await save(true);
  if (S.conflict) throw new Error('load the latest version of this month first');
  if (S.dirty || S.saving) throw new Error('your latest edits could not be saved yet, try again');
  clearTimeout(S.saveTimer);   // a pending write could have rescheduled itself while we waited
}

// One override change: save pending edits first, then the server changes the catalog (and moves picks /
// removed entries if a clip changes month), then this month is reloaded from the server.
async function changeOverrides(body, label, undoing = false) {
  if (OV.busy) return;
  closePop();
  OV.busy = true;
  setSaveState('saving');
  let r;
  try {
    await flushSave();
    r = await apiJson(pUrl('/api/overrides'), jsonReq('POST', body));
    r.moved = r.moved.filter((m) => m.project === S.project.id);   // other projects' picks moved too; this tab shows its own
    const touches = r.moved.some((m) => m.from === S.month || m.to === S.month);
    await loadMonths();
    const opts = { rescan: true, markNew: false, fresh: true, resetUndo: touches };
    if (S.month && S.months.some(monthAvailable)) await openMonth(S.opening?.month || S.month, opts);
    else await openOrFirst(opts);
  } catch (e) { if (!S.conflict) setSaveState(''); toast('Could not change: ' + e.message); return; }
  finally { OV.busy = false; }
  const byTo = new Map();
  for (const m of r.moved) { const x = byTo.get(m.to) || { n: 0, picks: 0 }; x.n++; x.picks += m.picks; byTo.set(m.to, x); }
  const msg = [...byTo].map(([to, x]) => `Moved ${plural(x.n, 'clip')} to ${monthName(to)}${x.picks ? `; ${plural(x.picks, 'pick')} moved with ${x.n === 1 ? 'it' : 'them'}` : ''}`);
  const canon = (o) => JSON.stringify(Object.entries(o || {}).sort());
  const changed = r.clips.filter((x) => canon(x.overrides) !== canon(r.previous[x.id])).length;
  if (undoing) { toast([`Undone: ${plural(changed, 'clip')} put back`, ...msg].join(' · ')); return; }
  if (!r.moved.length) msg.push(changed ? (r.clips.length > 1 ? `${label}: ${plural(changed, 'clip')} changed` : label) : 'Nothing changed');
  if (changed) toast(msg.join(' · '), 'Undo', () => changeOverrides({ restore: r.previous }, label, true), 9000);
  else toast(msg.join(' · '));
}

// ------------------------------------------------------------------ multi-select
// ⌘/Ctrl-click (anywhere on a clip) toggles it, the checkbox in the left margin too; ⇧-click adds the range
// from the last one in timeline order (only once something is selected: before that ⇧-click is a normal click).
// Plain clicks keep previewing / picking as always. Esc clears.
const shownCards = () => $$('#days .clip').filter((el) => el.offsetParent);
const selName = (n) => S.clips.has(n) && (S.showHidden || !isHidden(n));
function renderSel() {
  for (const n of [...S.sel]) if (!selName(n)) S.sel.delete(n);
  const any = S.sel.size > 0;
  document.body.classList.toggle('selecting', any);
  for (const card of $$('#days .clip')) {
    const on = S.sel.has(card.dataset.name);
    card.classList.toggle('chosen', on);
    $('.selbox', card).setAttribute('aria-checked', String(on));
  }
  // Which clips show is read for every day before any button changes, so the page is laid out once.
  const days = $$('#days .day').map((sec) => ({ b: $('.daysel', sec), names: $$('.clip', sec).filter((el) => el.offsetParent).map((el) => el.dataset.name) }));
  for (const { b, names } of days) {
    if (!b) continue;
    const all = names.length > 0 && names.every((n) => S.sel.has(n));
    b.textContent = all ? 'Deselect day' : 'Select day';
    b.hidden = !names.length;
  }
  renderSelBar();
}
function toggleChosen(name, range) {
  if (range && S.selAnchor && S.sel.size) {
    const names = shownCards().map((el) => el.dataset.name);
    const a = names.indexOf(S.selAnchor), b = names.indexOf(name);
    if (a >= 0 && b >= 0) for (const n of names.slice(Math.min(a, b), Math.max(a, b) + 1)) S.sel.add(n);
    else S.sel.add(name);
  } else if (S.sel.has(name)) S.sel.delete(name);
  else S.sel.add(name);
  S.selAnchor = name;
  renderSel();
}
function selectDay(date) {
  const names = $$(`#d-${date} .clip`).filter((el) => el.offsetParent).map((el) => el.dataset.name);
  const all = names.every((n) => S.sel.has(n));
  for (const n of names) if (all) S.sel.delete(n); else S.sel.add(n);
  if (!all) S.selAnchor = names[names.length - 1];
  renderSel();
}
function clearChosen() { S.sel.clear(); S.selAnchor = null; closePop(); renderSel(); }

(function selEvents() {
  let ctxAt = 0;
  const cardOf = (e) => e.target.closest?.('#days .clip');
  document.addEventListener('click', (e) => {
    const card = cardOf(e);
    if (!card) return;
    const box = /** @type {Element} */ (e.target).closest('.selbox');
    if (!box && !e.metaKey && !e.ctrlKey && !(e.shiftKey && S.sel.size)) return;   // a normal click
    e.preventDefault(); e.stopPropagation();   // capture phase: tiles, buttons and hover-skim never see it
    if (Date.now() - ctxAt < 500) return;      // macOS ctrl-click already toggled via contextmenu
    toggleChosen(card.dataset.name, e.shiftKey);
  }, true);
  document.addEventListener('contextmenu', (e) => {   // macOS turns ctrl-click into a context-menu click
    const card = cardOf(e);
    if (!card || !e.ctrlKey || e.metaKey) return;
    e.preventDefault(); ctxAt = Date.now();
    toggleChosen(card.dataset.name, e.shiftKey);
  }, true);
  document.addEventListener('mousedown', (e) => { if (e.shiftKey && S.sel.size && cardOf(e)) e.preventDefault(); }, true);   // no text selection
})();

// ---- the floating action bar
const chosen = () => [...S.sel].filter(selName);
function renderSelBar() {
  const bar = $('#selBar');
  const names = chosen();
  bar.hidden = !names.length;
  if (!names.length) { if (OV.kind?.startsWith('bulk')) closePop(); return; }
  const nHidden = names.filter(isHidden).length;
  $('#sbCount').textContent = `${names.length} selected`;
  $('#sbRemove').hidden = nHidden === names.length;
  $('#sbRestore').hidden = !nHidden;
  $('#sbReset').disabled = !names.some((n) => dateOv(S.clips.get(n)));
}

function hideClips(names) {
  names = names.filter((n) => !isHidden(n));
  if (!names.length) return;
  const set = new Set(names);
  const np = S.edits.picks.filter((p) => set.has(p.source)).length;
  if (S.cue && set.has(S.cue.source)) { S.cue = null; if (isCue()) S.selectedId = null; }
  if (S.full && set.has(S.full)) S.full = null;
  const selGone = set.has(realSel()?.source);
  listMutate('hide-' + Date.now(), () => {
    S.edits.hidden.push(...names);
    S.edits.picks = S.edits.picks.filter((p) => !set.has(p.source));
  }, { reloadPreview: true });
  if (selGone || !selPick()) select(null);
  toast(`Removed ${plural(names.length, 'clip')} from the timeline${np ? ` (and ${plural(np, 'pick')})` : ''}`, 'Undo', doUndo);
}
function unhideClips(names) {
  const set = new Set(names.filter(isHidden));
  if (!set.size) return;
  listMutate('unhide-' + Date.now(), () => { S.edits.hidden = S.edits.hidden.filter((x) => !set.has(x)); });
  toast(`Restored ${plural(set.size, 'clip')}`, 'Undo', doUndo);
}

function bulkDay(anchor) {
  const names = chosen(), first = S.clips.get(names[0]);
  const date = h('input', { type: 'date', class: 'set-in', value: first.date });
  const note = h('div', { class: 'ovp-note' });
  const upd = () => { note.textContent = dayNote(date.value, 'them (and their picks)', 'they are not shown and their picks are set aside'); };
  date.addEventListener('input', upd);
  const apply = () => { if (date.value) changeOverrides({ ids: names, set: { day: date.value } }, `Day set to ${fmtDay(date.value, false)}`); };
  date.addEventListener('keydown', onEnter(apply));
  showPop(anchor, 'bulk-day', [popHead(`Set the day of ${plural(names.length, 'clip')}`),
    h('div', { class: 'ovp-grid' }, h('label', {}, 'Day'), date),
    h('div', { class: 'ovp-file dim' }, 'Each clip keeps its own time of day.' + (S.project.dayStartsAt ? ` The day is the one it counts for: this project's day starts at ${S.project.dayStartsAt} am.` : '')),
    note, popBtns(apply, 'Set day')], true);
  upd();
}
function bulkShift(anchor) {
  const names = chosen(), first = S.clips.get(names[0]);
  const dir = h('select', { class: 'set-sel' }, h('option', { value: '1' }, 'Later'), h('option', { value: '-1' }, 'Earlier'));
  const hh = h('input', { type: 'number', class: 'set-in num', min: 0, max: 9999, step: 1, value: 0 });
  const mm = h('input', { type: 'number', class: 'set-in num', min: 0, max: 59, step: 1, value: 0 });
  const note = h('div', { class: 'ovp-note' });
  const mins = () => +dir.value * (Math.round(+hh.value || 0) * 60 + Math.round(+mm.value || 0));
  const upd = () => {
    const [y, mo, d] = first.wallDate.split('-').map(Number), [a, b, c] = first.time.split(':').map(Number);
    const t = new Date(Date.UTC(y, mo - 1, d, a, b, c) + mins() * 60000).toISOString();
    note.textContent = mins() ? `e.g. ${fmtDay(first.wallDate, false)} ${first.time.slice(0, 5)} → ${fmtDay(t.slice(0, 10), false)} ${t.slice(11, 16)}` : '';
  };
  [dir, hh, mm].forEach((el) => el.addEventListener('input', upd));
  const apply = () => { const m = mins(); if (m) changeOverrides({ ids: names, shift: m }, `Moved ${m > 0 ? 'later' : 'earlier'} by ${Math.floor(Math.abs(m) / 60)} h ${Math.abs(m) % 60} min`); };
  [hh, mm].forEach((el) => el.addEventListener('keydown', onEnter(apply)));
  showPop(anchor, 'bulk-shift', [popHead(`Shift the time of ${plural(names.length, 'clip')}`),
    h('div', { class: 'ovp-shift' }, dir, 'by', hh, 'h', mm, 'min'),
    h('div', { class: 'ovp-file dim' }, 'From each clip\'s current date and time; crossing midnight changes the day.'), note, popBtns(apply, 'Shift')], true);
}
function bulkWho(anchor) {
  const names = chosen();
  const who = whoSelect('', null);
  who.options[0].textContent = 'From camera (each clip\'s own)';
  const apply = () => changeOverrides({ ids: names, ...whoPatch(who.value) }, `Person set to ${who.value === '' ? 'the camera\'s' : personName(who.value === 'none' ? null : who.value)}`);
  showPop(anchor, 'bulk-who', [popHead(`Who filmed ${plural(names.length, 'clip')}`), h('div', { class: 'ovp-grid' }, h('label', {}, 'Person'), who), popBtns(apply, 'Set person')], true);
}
const bulkToggle = (kind, fn) => (e) => { if (OV.kind === kind) closePop(); else fn(e.currentTarget); };
$('#sbRemove').addEventListener('click', () => hideClips(chosen()));
$('#sbRestore').addEventListener('click', () => unhideClips(chosen()));
$('#sbDay').addEventListener('click', bulkToggle('bulk-day', bulkDay));
$('#sbShift').addEventListener('click', bulkToggle('bulk-shift', bulkShift));
$('#sbWho').addEventListener('click', bulkToggle('bulk-who', bulkWho));
$('#sbReset').addEventListener('click', () => changeOverrides({ ids: chosen(), clear: ['date', 'time'] }, "Dates reset to the files'"));
$('#sbClear').addEventListener('click', clearChosen);
$('#pWhen').addEventListener('click', (e) => { const T = target(); if (T && !S.skim) openClipEditor(T.clip.name, e.currentTarget); });

// ---- the clips of the shape the project does not show
const autoShape = () => (S.project.video.aspect === '16:9' ? 'horizontal' : 'vertical');
const otherShape = (shape) => (shape === 'vertical' ? 'horizontal' : 'vertical');
let shownShape = null;   // {project, shape}: what the switch goes back to
const mainShape = () => (S.view.orientation !== 'all' ? S.view.orientation
  : shownShape?.project === S.project.id ? shownShape.shape : autoShape());
function renderShapeToggle() {
  const v = S.view, all = v.orientation === 'all', shape = mainShape();
  const n = all ? [...S.clips.values()].filter((c) => c.vertical !== (shape === 'vertical')).length : v.hiddenOrientation;
  $('#shapeToggle').hidden = !n;
  $('#showShape').checked = all;
  $('#shapeLabel').textContent = `Show ${otherShape(shape)}` + (all ? '' : ` (${n})`);
}
// Show or hide them, keeping the day on screen where it is. names: new ones to mark and go to.
let shapeBusy = false;
async function showOtherShape(on, names = []) {
  if (shapeBusy || S.opening || S.conflict || !S.month) { renderShapeToggle(); return; }
  shapeBusy = true;
  try {
    const shape = mainShape(), month = S.month;
    const top = $$('#days .day').find((d) => d.getBoundingClientRect().bottom > 140), at = top?.getBoundingClientRect().top;
    if (on) shownShape = { project: S.project.id, shape };
    if (on !== (S.view.orientation === 'all')) {
      S.project = await apiJson(pUrl('/api/project'), jsonReq('PUT', { video: { show: on ? 'all' : shape === autoShape() ? 'auto' : shape } }));
      for (const n of names) S.rescanNew.add(n);
      await openMonth(month, { rescan: true, markNew: false, shape: true });
      renderSet();
    }
    const card = names.map(cardOf).find(Boolean);
    if (card) card.scrollIntoView({ behavior: 'smooth', block: 'center' });
    else if (top && S.month === month) window.scrollBy(0, document.getElementById(top.id).getBoundingClientRect().top - at);
  } catch (e) { toast('Could not change which clips are shown: ' + e.message); }
  finally { shapeBusy = false; if (S.view) renderShapeToggle(); }
}
$('#showShape').addEventListener('change', (e) => showOtherShape(e.target.checked));

// Which clips of a month this browser has seen, shown or hidden, so that one that arrives hidden can be pointed out
// however it got there: a scan started here, the one at start-up, or one in another tab.
function noticeHidden() {
  const v = S.view, key = `osad.seen.${S.project.id}.${S.month}`, names = [...S.clips.keys(), ...v.hiddenNames];
  let seen = null;
  try { seen = JSON.parse(localStorage.getItem(key)); } catch {}
  try { localStorage.setItem(key, JSON.stringify(names)); } catch {}
  if (S.hiddenNew?.month !== S.month) S.hiddenNew = { month: S.month, names: [] };
  const known = new Set(Array.isArray(seen) ? seen : names);   // the first visit has nothing to compare with
  const hidden = new Set(v.hiddenNames);
  S.hiddenNew.names = [...new Set([...S.hiddenNew.names, ...v.hiddenNames.filter((n) => !known.has(n))])].filter((n) => hidden.has(n));
}
// {text, show} about the new clips that are hidden, once; null when there are none.
function takeHiddenNew() {
  const names = S.hiddenNew?.month === S.month ? S.hiddenNew.names : [];
  if (!names.length) return null;
  S.hiddenNew = null;
  const one = names.length === 1;
  return { text: `${plural(names.length, 'new clip')} ${one ? 'is' : 'are'} hidden because ${one ? 'it is' : 'they are'} ${otherShape(mainShape())}`,
    show: () => { if (S.cull) closeCull(); showOtherShape(true, names); } };
}

function buildDays() {
  const v = S.view;
  hideSugPop();   // its anchor is about to be replaced (mouseleave would never come)
  stripObserver?.disconnect();
  // Load a filmstrip once its card has been near the viewport for 150 ms, so
  // fast scrolls / day-jumps do not queue strips for everything scrolled past.
  stripObserver = new IntersectionObserver((entries) => {
    for (const e of entries) {
      const el = /** @type {Element & {_stripTimer?: number}} */ (e.target);
      if (e.isIntersecting) {
        el._stripTimer = setTimeout(() => { loadStrip(el); stripObserver.unobserve(el); }, 150);
      } else clearTimeout(el._stripTimer);
    }
  }, { rootMargin: '600px 0px' });
  const frag = document.createDocumentFragment();
  // Losing the last library folder still needs an explanation alongside the set-aside picks.
  if (S.orphans.length && !S.libraryRange && !S.months.some((m) => m.files)) frag.append(emptyLibraryNotice());
  for (const d of v.days) {
    const dn = +d.date.slice(8);
    const sec = h('section', { class: 'day' + (d.clips.length ? '' : ' empty'), id: 'd-' + d.date, dataset: { date: d.date } },
      h('div', { class: 'day-head' }, h('span', { class: 'dnum' }, dn), h('span', { class: 'dow' }, d.weekday),
        d.clips.length ? h('span', { class: 'dmeta' }) : h('span', { class: 'nothing' }, v.orientation === 'all' ? 'No clips' : `No ${v.orientation} clips`),
        d.clips.length ? h('button', { class: 'daysel', title: 'Select every clip of this day', onclick: () => selectDay(d.date) }, 'Select day') : null));
    if (d.clips.length) sec.append(h('div', { class: 'clips' }, d.clips.map(clipCard)));
    frag.append(sec);
  }
  if (v.hiddenOrientation && !v.shown) {
    frag.prepend(h('div', { class: 'loading-big hidden-shape' },
      `This month has ${plural(v.hiddenOrientation, 'clip')}, all ${v.orientation === 'vertical' ? 'horizontal' : 'vertical'}. The project shows only ${v.orientation} ones.`,
      h('div', {}, h('button', { class: 'btn', onclick: () => showOtherShape(true) }, 'Show all clips'))));
  } else if (v.hiddenOrientation) {
    const other = v.orientation === 'vertical' ? 'horizontal' : 'vertical';
    frag.append(h('div', { class: 'loading-big', style: { padding: '24px 0', fontSize: '12px' } },
      `${v.shown} ${v.orientation} clip${v.shown === 1 ? '' : 's'} shown · ${v.hiddenOrientation} ${other} clip${v.hiddenOrientation > 1 ? 's' : ''} hidden `,
      h('button', { class: 'btn small', onclick: () => showOtherShape(true) }, 'Show')));
  }
  $('#days').replaceChildren(frag);
  renderShapeToggle();
  $$('.clip').forEach((el) => stripObserver.observe(el));
  // day strip
  $('#daystrip').replaceChildren(...v.days.map((d) => h('button', {
    class: 'ds' + (d.clips.length ? ' has' : ''), dataset: { date: d.date }, title: `${d.weekday} ${+d.date.slice(8)}: ${d.clips.length} clips`,
    onclick: () => { stripHold = Date.now() + 1500; document.getElementById('d-' + d.date).scrollIntoView({ behavior: 'smooth', block: 'start' }); },
  }, +d.date.slice(8))));
  watchCurrentDay();
}

function clipCard(c) {
  const dense = S.zoomed.has(c.name);
  const st = dense ? c.dense : c.strip;
  const n = st.times.length;
  const tiles = st.times.map((t, i) => h('button', {
    class: 'tile', title: `Preview from ${fmtT(t)}`, dataset: { t, i },
    style: { '--ar': `${st.tileW}/${st.tileH}`, backgroundSize: `${n * 100}% 100%`, backgroundPosition: `${n > 1 ? (i / (n - 1)) * 100 : 0}% 0` },
    onclick: (e) => onTile(c, t, e),
  }, h('span', { class: 'tl' }, fmtT(t))));
  const mini = h('div', { class: 'mini', title: 'Click to preview from here' }, h('div', { class: 'mhover' }), h('div', { class: 'mplay' }));
  mini.addEventListener('mousemove', (e) => { const r = mini.getBoundingClientRect(); mini.firstChild.style.left = `${e.clientX - r.left}px`; });
  mini.addEventListener('click', (e) => { const r = mini.getBoundingClientRect(); onTile(c, fracT(card, c, (e.clientX - r.left) / r.width), e); });
  const stripW = `${n * (st.tileW / 2 + 3)}px`;   // the one row of tiles stops here; the rows under it stop with it, so a time is at the same x in all three
  const stripStyle = dense
    ? { gridTemplateColumns: `repeat(auto-fill, minmax(${Math.round(st.tileW / 2.6)}px, 1fr))` }
    : { gridTemplateColumns: `repeat(${n}, minmax(0, 1fr))`, maxWidth: stripW };
  if (!dense) mini.style.maxWidth = stripW;
  const edit = (e) => openClipEditor(c.name, e.currentTarget);
  const wb = whoBadge(c.who);
  if (wb) Object.assign(wb, { onclick: edit, title: whoTitle(c) }).classList.toggle('ov', c.overridden.includes('who'));
  const card = h('div', { class: 'clip' + (dense ? ' zoomed' : ''), dataset: { name: c.name } },
    h('button', { class: 'selbox', role: 'checkbox', 'aria-checked': 'false', 'aria-label': 'Select clip', title: 'Select (⌘-click a clip; ⇧-click for a range)' }),
    h('div', { class: 'clip-meta' },
      h('button', { class: 'btn small playfull', title: 'Play the whole clip in the preview', onclick: () => (S.full === c.name && S.playing ? play(false) : playFull(c)) }, '▶'),
      wb, h('button', { class: 'time' + (dateOv(c) ? ' ov' : ''), title: whenTitle(c), onclick: edit }, c.time.slice(0, 5), dateOv(c) ? h('span', { class: 'ovmark' }, '✎') : null),
      dateUnsure(c) ? h('button', { class: 'badge unsure', onclick: edit, title: "Date uncertain: this file has no capture date, so the file's modified date is used. Click to set the right date and time." }, 'DATE?') : null,
      c.live ? h('span', { class: 'badge live' }, 'LIVE') : null,
      c.audio_unsupported ? h('span', { class: 'badge nosound', title: `Its sound (${c.audio_unsupported}) cannot be read, so it will be silent in the video. Convert the clip to one with AAC sound to keep it` }, 'NO SOUND') : null, c.hdr ? h('span', { class: 'badge hdr' }, 'HDR') : null,
      h('span', { class: 'dur' }, c.duration.toFixed(1) + ' s'),
      S.rescanNew?.has(c.name) ? h('span', { class: 'badge new' }, 'NEW') : null,
      h('span', { class: 'spacer' }), h('span', { class: 'pickinfo' }),
      h('button', { class: 'btn small ghost trashbtn', title: 'Remove this clip from the timeline (its file is kept)', onclick: () => (isHidden(c.name) ? unhideClip(c.name) : hideClip(c.name)) }, trashIcon()),
      h('button', { class: 'btn small ghost longbtn', title: LONG_TITLE[0], 'aria-label': 'Long clip', onclick: () => lcOpenSource(c) }, scissorsIcon()),
      h('button', { class: 'btn small ghost zoombtn', title: dense ? 'Collapse (Z)' : 'Zoom in: detailed contact sheet (Z)', onclick: () => toggleZoom(c.name) }, dense ? shrinkIcon() : expandIcon(), dense ? 'Less' : 'Zoom'),
      h('button', { class: 'btn small pickbtn', title: 'Add the previewed second as a pick (Enter)', onclick: () => pickFromCard(c) }, '+ Pick')),
    h('div', { class: 'strip loading' + (dense ? ' dense' : ''), style: stripStyle }, tiles),
    h('div', { class: 'sugrow', style: dense ? {} : { maxWidth: stripW } }),
    mini);
  card._meta = st;
  card._dense = dense;
  return card;
}
// Where a time sits across a card's suggestion row and .mini bar (0..1), and back. In the normal view those rows
// are as wide as the one row of tiles and tile i spans times[i]..times[i+1], so a time lands under its own tile.
// The zoomed contact sheet wraps over several rows, so there it is the plain fraction of the clip.
function tFrac(card, c, t) {
  if (card._dense) return Math.max(0, Math.min(1, t / c.duration));
  const times = card._meta.times, n = times.length;
  let i = 0; while (i + 1 < n && times[i + 1] <= t + 1e-6) i++;
  const t0 = times[i], t1 = times[i + 1] ?? c.duration;
  return Math.max(0, Math.min(1, (i + (t1 > t0 ? (t - t0) / (t1 - t0) : 0)) / n));
}
function fracT(card, c, f) {
  f = Math.max(0, Math.min(1, f));
  if (card._dense) return f * c.duration;
  const times = card._meta.times, n = times.length;
  const i = Math.min(n - 1, Math.floor(f * n));
  const t0 = times[i], t1 = times[i + 1] ?? c.duration;
  return t0 + (f * n - i) * (t1 - t0);
}
// A clip's card. Clip ids are file names (any characters), so look it up by data-name, never by a derived id.
const cardOf = (name) => (name ? $(`#days .clip[data-name="${CSS.escape(name)}"]`) : null);

function toggleZoom(name) {
  if (S.zoomed.has(name)) S.zoomed.delete(name); else S.zoomed.add(name);
  const old = cardOf(name);
  if (!old) return;
  const card = clipCard(S.clips.get(name));
  old.replaceWith(card);
  if (popOpen()) placePop();   // closes a clip editor whose anchor was on the old card
  loadStrip(card);
  refresh();
  const top = card.getBoundingClientRect().top;
  if (top < (barOn ? 170 : 110) || top > window.innerHeight - 120) card.scrollIntoView({ behavior: 'smooth', block: 'start' });
}

const retryWait = (tries) => Math.min(60000, 3000 * 2 ** (tries - 1));
function loadStrip(card) {
  if (!card.isConnected) return;   // the month changed while the visibility timer was pending
  const c = S.clips.get(card.dataset.name);
  const url = `/api/strip/${encodeURIComponent(c.name)}${card._dense ? '?dense=1' : ''}`;
  const img = new Image();
  img.onload = () => {
    const strip = $('.strip', card);
    $$('.tile', strip).forEach((t) => { t.style.backgroundImage = `url("${url}")`; });
    strip.classList.remove('loading');
  };
  // Soon at first (it may still be being made), then ever more rarely: the clip may have become unreadable for good.
  img.onerror = () => { card._tries = (card._tries || 0) + 1; setTimeout(() => { if (card.isConnected) loadStrip(card); }, retryWait(card._tries)); };
  img.src = url;
}

// Tapping a frame previews a second from there (looping). Nothing is added until Pick.
// With hover-skim on, a mouse click on a frame starts at the moment under the pointer, the one the skim was
// showing, not at the start of that frame's stretch of the clip (many seconds wide on a long clip).
function onTile(c, t, e) {
  const card = e?.target?.closest?.('.clip');
  const hit = card && e.detail > 0 && e.pointerType !== 'touch' && skimAllowed() ? skimHit(card, e) : null;   // detail 0: pressed with the keyboard
  cueAt(c, hit ? hit.t : t);
}

function watchCurrentDay() {
  const io = new IntersectionObserver((entries) => {
    for (const e of entries) if (e.isIntersecting) {
      $$('.ds.cur').forEach((x) => x.classList.remove('cur'));
      $(`.ds[data-date="${/** @type {HTMLElement} */ (e.target).dataset.date}"]`)?.classList.add('cur');
    }
  }, { rootMargin: '-50px 0px -70% 0px' });
  $$('.day').forEach((d) => io.observe(d));
}

