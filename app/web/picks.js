'use strict';
// ------------------------------------------------------------------ refresh (cheap, idempotent)
function refresh(opts = {}) {
  const picks = S.edits.picks;
  const byClip = new Map();
  for (const p of picks) { if (!byClip.has(p.source)) byClip.set(p.source, []); byClip.get(p.source).push(p); }
  const T = target();
  const sel = T && T.mode !== 'full' ? T.pick : null;
  // clip cards. Nothing in this loop may ask the browser for a size: it would lay the page out again for every card.
  // What needs one is measured further down, for all of them at once.
  const sugCards = [];
  markLongClips();
  for (const card of $$('.clip')) {
    const name = card.dataset.name;
    const c = S.clips.get(name);
    const ps = byClip.get(name) || [];
    const cued = !!sel && isCue() && sel.source === name;
    const playingFull = !!T && T.mode === 'full' && T.clip.name === name;
    const hid = isHidden(name);
    card.classList.toggle('trashed', hid);
    const tb = $('.trashbtn', card);
    if (tb.dataset.state !== String(hid)) {
      tb.dataset.state = String(hid);
      tb.replaceChildren(hid ? restoreIcon() : trashIcon(), hid ? ' Restore' : '');
      tb.title = hid ? 'Put this clip back on the timeline' : 'Remove this clip from the timeline (its file is kept)';
    }
    card.classList.toggle('picked', ps.length > 0);
    card.classList.toggle('selected', !!sel && !isCue() && sel.source === name);
    card.classList.toggle('cued', cued);
    card.classList.toggle('fullplay', playingFull);
    $('.playfull', card).textContent = playingFull && S.playing ? '❚❚' : '▶';
    const pb = $('.pickbtn', card);
    pb.classList.toggle('primary', cued || playingFull);
    pb.textContent = cued ? `+ Pick ${fmtT(sel.in)}` : playingFull ? '+ Pick here' : ps.length ? '+ Pick again' : '+ Pick';
    $('.pickinfo', card).textContent = ps.map((p) => `#${p.order} @ ${fmtT(p.in)}${p.frames !== defFrames() ? ` · ${(p.frames / FPS).toFixed(2).replace(/0$/, '')}s` : ''}`).join('  ');
    const times = card._meta.times;
    const focus = (sel && sel.source === name) ? sel : ps[0];
    $$('.tile', card).forEach((tile, i) => {
      const t = times[i];
      const nextT = times[i + 1] ?? c.duration;
      tile.classList.toggle('in', !!focus && focus.in >= t - 1e-6 && focus.in < nextT - 1e-6);
      tile.classList.toggle('inseg', ps.some((p) => t < p.in + p.frames / FPS && nextT > p.in));
      tile.classList.toggle('cueseg', cued && t < sel.in + sel.frames / FPS && nextT > sel.in);
    });
    const mini = $('.mini', card);
    $$('.mseg', mini).forEach((x) => x.remove());
    const segs = cued ? [...ps, sel] : ps;
    for (const p of segs) mini.append(h('div', { class: 'mseg' + (p.id === 'cue' ? ' cue' : '') + (sel && p.id === sel.id ? ' sel' : ''),
      style: { left: `${tFrac(card, c, p.in) * 100}%`, width: `${(tFrac(card, c, p.in + p.frames / FPS) - tFrac(card, c, p.in)) * 100}%` } }));
    $('.mplay', mini).style.display = playingFull ? 'block' : 'none';
    const sugs = sugsOf(name);
    card.classList.toggle('has-sug', sugs.length > 0);
    sugCards.push({ card, c, sugs, cue: cued ? sel : null, W: 0 });
  }
  // day headers + strip
  const dayPicks = new Map();
  for (const p of picks) { const d = clipOf(p).date; dayPicks.set(d, (dayPicks.get(d) || 0) + 1); }
  for (const sec of $$('.day')) {
    const d = sec.dataset.date; const n = dayPicks.get(d) || 0;
    const meta = $('.dmeta', sec);
    if (meta) {
      const all = S.view.days.find((x) => x.date === d).clips;
      const hidden = all.filter((c) => isHidden(c.name)).length;
      const cnt = all.length - hidden;
      meta.replaceChildren(cnt ? `${cnt} clip${cnt > 1 ? 's' : ''}` : 'All clips removed', hidden && cnt ? h('span', { class: 'hd' }, ` · ${hidden} removed`) : '',
        n ? h('span', { class: 'pk' }, ` · ${n} picked`) : '');
      sec.classList.toggle('allhidden', all.length > 0 && cnt === 0);
    }
  }
  // Only now: a day that just got a clip back is shown again by the loop above, and until then its rows have no width.
  for (const x of sugCards) if (x.sugs.length) x.W = $('.sugrow', x.card).clientWidth;
  for (const x of sugCards) renderCardSuggestions(x.card, x.c, x.sugs, x.cue, x.W);
  const nh = S.edits.hidden.filter((x) => S.clips.has(x)).length;
  const hc = $('#hiddenCount');
  if (hc) hc.textContent = nh ? `${nh} clip${nh > 1 ? 's' : ''} removed from the timeline` : 'No clips removed';
  for (const b of $$('.ds')) {
    const day = S.view.days.find((x) => x.date === b.dataset.date);
    const live = day.clips.filter((c) => !isHidden(c.name)).length;
    const n = dayPicks.get(b.dataset.date) || 0;
    b.classList.toggle('has', live > 0);
    b.classList.toggle('picked', n > 0);
    b.classList.toggle('todo', live > 0 && n === 0);
    b.title = `${day.weekday} ${+day.date.slice(8)}: ` + (!live ? 'no footage'
      : n ? `${n} pick${n > 1 ? 's' : ''} · ${live} clip${live > 1 ? 's' : ''}` : `${live} clip${live > 1 ? 's' : ''}, no pick yet (N jumps to the next one)`);
    $('.n', b)?.remove();
    if (n > 1) b.append(h('span', { class: 'n' }, n));
  }
  renderRing(dayPicks);
  // counter
  const good = S.target > 0 && picks.length >= S.target - 3 && picks.length <= S.target + 3;   // no target: just the count
  $('#counter').replaceChildren(h('span', { class: good ? 'good' : '' }, h('b', {}, picks.length), ' picked'), S.target ? ` · target ~${S.target}` : '');
  $('#cullCount').classList.toggle('good', good);   // the count on the Cull button stands in for the counter when the bar is compact
  $('#cullBtn').title = `Culling center: review, play through and cut picks (X)\n${plural(picks.length, 'pick')}${S.target ? ` · target ~${S.target}` : ''}`;
  const m = S.months.find((x) => x.month === S.month);
  if (m && (m.picks !== picks.length || (m.setAside || 0) !== S.orphans.length)) {
    m.picks = picks.length;
    m.setAside = S.orphans.length;
    renderMonthNav();
    // Removing the last set-aside pick can empty the project. Keep this edit list for Undo.
    if (!S.months.some(monthAvailable)) showEmptyLibrary();
    else if (document.body.classList.contains('empty-project')) {
      document.body.classList.remove('empty-project');
      buildDays();
    }
  }
  $('#cullCount').textContent = picks.length ? picks.length : '';
  renderPickList();
  renderDrafts();
  renderPreview(opts);
  renderSel();
  if (S.cull) renderCull();
}

// ------------------------------------------------------------------ picks list
let dragId = null;
function thumbStyle(p) {
  const c = clipOf(p); const st = c.strip; const n = st.times.length;
  let i = 0; for (let k = 0; k < n; k++) if (st.times[k] <= p.in + 1e-6) i = k;
  return { backgroundImage: `url("/api/strip/${encodeURIComponent(c.name)}")`, backgroundSize: `${n * 100}% 100%`,
    backgroundPosition: `${n > 1 ? (i / (n - 1)) * 100 : 0}% 50%`, width: `calc(var(--pth, 48px) * ${(st.tileW / st.tileH).toFixed(4)})` };
}
function renderPickList() {
  const list = $('#pickList');
  const picks = S.edits.picks;
  $('#picksCount').textContent = picks.length ? `(${picks.length})` : '';
  const total = picks.reduce((a, p) => a + p.frames, 0);
  $('#picksDur').textContent = picks.length ? `${total} frames · ${fmtClock(total / FPS)}` : '';
  $('#chronoBtn').hidden = !S.edits.customOrder;
  renderOrphans();
  if (!picks.length) { list.replaceChildren(h('li', { class: 'empty-picks' }, 'No picks yet. Tap a frame in any clip.')); return; }
  // Days that have footage and no pick. Each is listed right after the pick of the closest
  // earlier day, wherever you dragged that pick to (days before every pick go on top).
  const pickedDays = new Set(picks.map((p) => clipOf(p).date));
  const todo = S.view.days.filter((d) => liveClipsOn(d).length && !pickedDays.has(d.date));
  const after = new Map();   // pick id ('' = top of the list) -> days
  for (const d of todo) {
    let pred = null;
    for (const p of picks) { const pd = clipOf(p).date; if (pd < d.date && (!pred || pd >= clipOf(pred).date)) pred = p; }
    const k = pred ? pred.id : '';
    if (!after.has(k)) after.set(k, []);
    after.get(k).push(d);
  }
  const gapRow = (k) => {
    const ds = after.get(k);
    if (!ds) return null;
    return h('li', { class: 'gap' }, 'No pick:', ds.map((d) => { const n = liveClipsOn(d).length; return h('button', { class: 'gap-day',
      title: `${d.weekday} ${+d.date.slice(8)}: ${n} clip${n > 1 ? 's' : ''}, no pick yet. Click to go there`, onclick: () => cueDay(d) }, +d.date.slice(8)); }));
  };
  const rows = [gapRow('')];
  for (const p of picks) rows.push(pickRow(p), gapRow(p.id));
  list.replaceChildren(...rows.filter(Boolean));
  $('.pick-list li.sel')?.scrollIntoView({ block: 'nearest' });
  function pickRow(p) {
    const c = clipOf(p);
    const li = h('li', {
      class: (p.id === S.selectedId ? 'sel' : '') + (p.draft ? ' draft' : ''), draggable: 'true', dataset: { id: p.id },
      onclick: () => { select(p.id, { restart: true, scroll: true }); },
    },
    h('span', { class: 'ord' }, p.order),
    h('span', { class: 'thumb', style: thumbStyle(p) }),
    h('div', { class: 'pl-main' },
      h('div', { class: 'pl-1' }, whoBadge(c.who), `${S.view.label} ${+c.date.slice(8)}`, h('span', { style: { color: 'var(--muted)', fontWeight: 400 } }, c.time.slice(0, 5)),
        p.draft ? h('span', { class: 'badge draft-label', title: 'Picked for you and already in the video. Keep it or change it in Cull' }, 'Auto') : null,
        c.live ? h('span', { class: 'badge live' }, 'LIVE') : null),
      h('div', { class: 'pl-2' }, `@ ${fmtT(p.in)} · `, h('span', { class: p.frames !== defFrames() ? 'len2' : '' }, `${p.frames}f`),
        isFit(p) ? ' · whole frame' : cropChanged(p.crop) ? ' · crop' : '', canSmooth(c) && !isSmooth(p, c) ? ' · not smoothed' : '')),
    h('button', { class: 'ptrash', title: 'Remove this pick (Delete)', onclick: (e) => { e.stopPropagation(); removePick(p.id); } }, trashIcon()),
    h('span', { class: 'grip', title: 'Drag to reorder' }, '⋮⋮'));
    li.addEventListener('dragstart', (e) => { dragId = p.id; li.classList.add('drag'); e.dataTransfer.effectAllowed = 'move'; e.dataTransfer.setData('text/plain', p.id); });
    li.addEventListener('dragend', () => { dragId = null; $$('.pick-list li').forEach((x) => x.classList.remove('drag', 'over-top', 'over-bot')); });
    li.addEventListener('dragover', (e) => {
      if (!dragId || dragId === p.id) return; e.preventDefault();
      const r = li.getBoundingClientRect(); const top = e.clientY < r.top + r.height / 2;
      li.classList.toggle('over-top', top); li.classList.toggle('over-bot', !top);
    });
    li.addEventListener('dragleave', () => li.classList.remove('over-top', 'over-bot'));
    li.addEventListener('drop', (e) => {
      e.preventDefault();
      const r = li.getBoundingClientRect(); const top = e.clientY < r.top + r.height / 2;
      const from = S.edits.picks.findIndex((q) => q.id === dragId);
      if (from < 0) return;
      listMutate('reorder', () => {
        const [moved] = S.edits.picks.splice(from, 1);
        let to = S.edits.picks.findIndex((q) => q.id === p.id);
        if (!top) to += 1;
        if (to !== from) delete moved.draft;
        S.edits.picks.splice(to, 0, moved);
        S.edits.customOrder = true;
      });
    });
    return li;
  }
}
// Picks whose clip isn't shown right now: one quiet line; open it to see each one and why, and remove it (undoable).
const WHY = { missing: 'file missing', forgotten: 'clip forgotten from the library', moved: 'clip now dated in another month',
  outside: "clip's day is outside the project's date range", unreadable: "file can't be read" };
function renderOrphans() {
  const box = $('#orphans'), o = S.orphans || [];
  box.hidden = !o.length;
  if (!o.length) { box.replaceChildren(); return; }
  box.replaceChildren(
    h('button', { class: 'orph-line', 'aria-expanded': String(!!S.showOrphans), title: 'Kept in the edit list but not rendered. They come back when their clip does.',
      onclick: () => { S.showOrphans = !S.showOrphans; renderOrphans(); } },
    `${plural(o.length, 'pick')} set aside: ${o.length === 1 ? "its clip isn't" : "their clips aren't"} shown right now`, h('span', { class: 'dim' }, S.showOrphans ? ' · hide' : ' · show')),
    S.showOrphans ? h('ul', {}, o.map((p) => h('li', {},
      h('span', { class: 'mono', title: p.source }, p.source),
      h('span', { class: 'why' }, WHY[S.orphanWhy?.[p.source]] || 'not shown'),
      h('button', { class: 'btn small ghost', title: 'Remove this pick from the edit list', onclick: () => removeOrphan(p.id) }, 'Remove')))) : '');
}
function removeOrphan(id) {
  listMutate('orphan', () => { S.orphans = S.orphans.filter((p) => p.id !== id); });
  toast('Set-aside pick removed', 'Undo', doUndo);
}
$('#chronoBtn').addEventListener('click', () => S.edits && listMutate('chrono', () => { S.edits.customOrder = false; }));

