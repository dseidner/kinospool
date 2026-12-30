'use strict';
// ------------------------------------------------------------------ day progress
// A day is "todo" when it has footage (not all removed) and no pick yet.
const liveClipsOn = (day) => day.clips.filter((c) => !isHidden(c.name));
function dayProgress(dayPicks) {
  const withFootage = S.view.days.filter((d) => liveClipsOn(d).length);
  const done = withFootage.filter((d) => dayPicks.get(d.date));
  return { total: withFootage.length, done: done.length, empty: S.view.days.length - withFootage.length };
}

function renderRing(dayPicks) {
  const pr = dayProgress(dayPicks);
  const ring = $('#ring');
  const frac = pr.total ? pr.done / pr.total : 0;
  const circ = 2 * Math.PI * 15.5;
  $('.rf', ring).style.strokeDasharray = `${circ * frac} ${circ}`;
  const complete = pr.total > 0 && pr.done === pr.total;
  ring.classList.toggle('complete', complete);
  $('#ringNum').replaceChildren(...(complete ? ['✓'] : [h('b', {}, pr.done), `/${pr.total}`, h('span', { class: 'rd' }, ' days')]));
  ring.title = complete
    ? `${S.view.tab || S.view.label}: every day with footage has a pick (${pr.total} days${pr.empty ? `, ${pr.empty} without footage` : ''})`
    : `${S.view.tab || S.view.label}: ${pr.done} of ${pr.total} days with footage have a pick${pr.empty ? ` · ${pr.empty} day${pr.empty > 1 ? 's' : ''} without footage` : ''}\nClick or press N for the next day without a pick`;
  const days = $('#pfDays');   // the same at the foot of the side panel, which stays on screen
  days.hidden = !pr.total;
  days.classList.toggle('complete', complete);
  days.replaceChildren(...(complete ? [`✓ All ${plural(pr.total, 'day')}`] : [h('b', {}, pr.done), `/${pr.total} days`]));
  days.title = ring.title;
  $('#pfRender').classList.toggle('primary', complete);   // quiet until the month is ready for it
  // celebrate only when it flips to complete while you're working in the month. Auto-picks count for the ring,
  // but the party waits until the last one is reviewed.
  const finished = complete && !draftPicks().length;
  if (S.ringMonth === S.month && S.ringFinished === false && finished) celebrate(pr);
  else if (!finished || S.ringMonth !== S.month) {   // no longer true, or about another month
    if (completeNote?.isConnected) $('#toast').hidden = true;
    completeNote = null;
  }
  S.ringMonth = S.month; S.ringComplete = complete; S.ringFinished = finished;
}

let completeNote = null;   // the message, while it is the one showing
function celebrate(pr) {
  toast(`🎉 ${monthName(S.month)} is complete: all ${pr.total} days with footage have a pick`);
  completeNote = $('#toast').firstChild;
  if (window.matchMedia('(prefers-reduced-motion: reduce)').matches) return;
  const foot = headShown < 40;   // the ring is out of sight: from the days at the foot of the panel, upward
  const r = $(foot ? '#pfDays' : '#ring').getBoundingClientRect();
  const colors = ['#ffb547', '#ffd28f', '#5fd39a', '#6aa8ff', '#ff7eb6', '#ffffff'];
  const layer = h('div', { class: 'confetti' });
  for (let i = 0; i < 90; i++) {
    const a = Math.PI * (0.15 + 0.7 * Math.random());          // mostly downward fan
    const v = 160 + Math.random() * 360;
    layer.append(h('i', { style: {
      left: `${r.left + r.width / 2}px`, top: `${r.top + r.height / 2}px`, background: colors[i % colors.length],
      '--dx': `${Math.cos(a) * v * (Math.random() < 0.5 ? -1 : 1)}px`, '--dy': `${(Math.sin(a) * v + 120) * (foot ? -1 : 1)}px`,
      '--rot': `${Math.random() * 900 - 450}deg`, animationDelay: `${Math.random() * 120}ms`,
      width: `${5 + Math.random() * 5}px`, height: `${7 + Math.random() * 7}px` } }));
  }
  document.body.append(layer);
  setTimeout(() => layer.remove(), 2200);
}

// N / Shift+N: jump to the next / previous day with footage and no pick, and cue
// its first clip (at its ✦ suggestion when there is one).
function jumpToTodo(dir = 1) {
  const days = S.view.days;
  const picked = new Set(S.edits.picks.map((p) => clipOf(p).date));
  const todo = (d) => liveClipsOn(d).length && !picked.has(d.date);
  const T = target();
  const ref = T ? T.clip.date : $('.ds.cur')?.dataset.date || days[0].date;
  const ri = Math.max(0, days.findIndex((d) => d.date === ref));
  let found = null;
  for (let k = T ? 1 : 0; k <= days.length; k++) {     // with nothing open, the day on screen counts
    const d = days[(ri + dir * k + days.length * 2) % days.length];
    if (todo(d)) { found = d; break; }
  }
  if (!found) {
    toast(days.some((d) => liveClipsOn(d).length) ? 'Every day with footage has a pick 🎉' : 'No footage this month');
    return;
  }
  const { clips, sg } = cueDay(found);
  const left = days.filter(todo).length;
  toast(`${S.view.label} ${+found.date.slice(8)} · ${clips.length} clip${clips.length > 1 ? 's' : ''}${sg ? ' · ✦ suggestion cued' : ''} · ${left} day${left > 1 ? 's' : ''} to go`);
}
// Cue a day's first clip (at its ✦ suggestion when there is one) and scroll to it.
function cueDay(day) {
  const clips = liveClipsOn(day);
  const c = clips.find((x) => sugsOf(x.name).length) || clips[0];
  const sg = sugsOf(c.name)[0];
  if (sg) cueAt(c, sg.inFrame / FPS, { crop: sg.crop, sug: sg.rank });
  else cueAt(c, 0);
  (cardOf(c.name) || document.getElementById('d-' + day.date))?.scrollIntoView({ behavior: 'smooth', block: 'center' });
  return { clips, sg };
}
for (const b of ['#ring', '#pfDays']) $(b).addEventListener('click', () => jumpToTodo(1));

// ------------------------------------------------------------------ suggestions
// Suggestions are exact start frames. They are drawn on a thin row under the
// filmstrip, each under its own second of it (tFrac), and as a badge on whichever
// tile contains the start. Clicking either cues the exact frame + crop.
const sugsOf = (name) => (S.sug && S.showSug ? (S.sug.results?.[name] || []).filter((x) => !x.error) : []);

function renderCardSuggestions(card, c, cue) {
  const SG_MIN = 24, SG_H = 16, SG_GAP = 3;   // a chip is never narrower than its ✦ label; lanes are SG_H tall
  const sugs = sugsOf(c.name);
  const row = $('.sugrow', card);
  card.classList.toggle('has-sug', sugs.length > 0);
  const W = sugs.length ? row.clientWidth : 0;
  const cueKey = cue && cue.sug ? `${cue.inFrame}` : '';
  const key = JSON.stringify(sugs) + '|' + card._dense + '|' + cueKey + '|' + W;
  if (card._sugKey === key) return;
  card._sugKey = key;
  $$('.sgb', card).forEach((x) => x.remove());
  row.replaceChildren(); row.style.height = '';
  if (!sugs.length) return;
  const times = card._meta.times;
  // Each chip sits at its second's place under the filmstrip, at its true width where that is wide enough to
  // click. Two that would touch (a long clip, or two suggestions close together) go on separate lanes.
  const lanes = [];
  const boxes = sugs.map((sg) => {
    const t = sg.inFrame / FPS, f0 = tFrac(card, c, t), f1 = tFrac(card, c, t + sg.frames / FPS);
    const w = Math.max(SG_MIN, (f1 - f0) * W);
    return { sg, t, w, x: Math.max(0, Math.min(W - w, f0 * W)) };
  }).sort((a, b) => a.x - b.x);
  for (const b of boxes) {
    let k = lanes.findIndex((end) => end + SG_GAP <= b.x);
    if (k < 0) k = lanes.push(0) - 1;
    lanes[k] = b.x + b.w; b.lane = k;
  }
  row.style.height = `${lanes.length * (SG_H + SG_GAP) - SG_GAP}px`;
  for (const { sg, t, w, x, lane } of boxes) {
    const on = !!cue && cue.sug && cue.inFrame === sg.inFrame;
    const go = (e) => { e.stopPropagation(); hideSugPop(); cueAt(c, t, { crop: sg.crop, sug: sg.rank }); };
    const chip = h('button', { class: 'sgchip' + (on ? ' on' : ''), style: { left: `${x}px`, width: `${w}px`, top: `${lane * (SG_H + SG_GAP)}px` },
      onclick: go, onmouseenter: (e) => showSugPop(e.currentTarget, c, sg), onmouseleave: hideSugPop }, h('span', {}, `✦${sugs.length > 1 ? sg.rank : ''}`));
    row.append(chip);
    let ti = 0; for (let k = 0; k < times.length; k++) if (times[k] <= t + 1e-6) ti = k;
    const tile = $$('.tile', card)[ti];
    if (tile) tile.append(h('span', { class: 'sgb' + (on ? ' on' : ''), onclick: go,
      onmouseenter: (e) => showSugPop(e.currentTarget, c, sg), onmouseleave: hideSugPop }, `✦${sugs.length > 1 ? sg.rank : ''} ${fmtT(+t.toFixed(2))}`));
  }
}

// The chips are placed in pixels, so they are laid out again when the clips' column changes width.
{ let raf = 0, lastW = 0;
  new ResizeObserver(([e]) => {
    const w = Math.round(e.contentRect.width);
    if (w === lastW) return;
    lastW = w; cancelAnimationFrame(raf);
    raf = requestAnimationFrame(() => { if (S.edits && S.sug && S.showSug) refresh(); });
  }).observe($('#days')); }

function showSugPop(anchor, c, sg) {
  const pop = $('#sugPop');
  const sc = sg.scores || {};
  const n = sugsOf(c.name).length;
  const row = (k, v, extra) => (v == null ? null : h('tr', {}, h('td', {}, k), h('td', {}, v), h('td', { class: 'x' }, extra || '')));
  const pct = (p) => (p == null ? '' : `top ${Math.max(1, 100 - p)}%`);
  pop.replaceChildren(
    h('div', { class: 'sp-h' }, sg.kind === 'live' ? '✦ Live Photo key frame' : `✦ Suggestion ${sg.rank} of ${n}`,
      h('span', {}, `starts ${fmtT(+(sg.inFrame / FPS).toFixed(2))} · f${sg.inFrame}`)),
    h('ul', {}, (sg.reasons || []).map((r) => h('li', {}, r))),
    h('table', {},
      row('Overall', sc.overall != null ? sc.overall.toFixed(2) : null, sc.rankInClip ? `#${sc.rankInClip} of ${sc.windows} possible starts` : ''),
      row('Aesthetics', sc.aesthetics?.toFixed(2), pct(sc.aestheticsPct)),
      row('Face', sc.face?.toFixed(2), sc.lookingAtCamera != null ? `facing camera ${Math.round(sc.lookingAtCamera * 100)}%` : (sc.face ? '' : 'none found')),
      row('Sound', sc.audio != null ? sc.audio.toFixed(3) : null, pct(sc.audioPct)),
      row('Motion', sc.motion != null ? sc.motion.toFixed(3) : null, pct(sc.motionPct)),
      row('Steadiness', sc.steadiness != null ? `${sc.steadiness}%` : null, ''),
      row('Crop', cropChanged(sg.crop) ? `x ${sg.crop.x.toFixed(2)} · y ${sg.crop.y.toFixed(2)} · ${sg.crop.zoom.toFixed(2)}×` : null, '')),
    h('div', { class: 'sp-f' }, 'Click to preview this second, then + Pick'));
  pop.hidden = false;
  const r = anchor.getBoundingClientRect();
  const pw = pop.offsetWidth, ph = pop.offsetHeight;
  let x = Math.min(window.innerWidth - pw - 8, Math.max(8, r.left + r.width / 2 - pw / 2));
  let y = r.top - ph - 8;
  if (y < 70) y = r.bottom + 8;
  pop.style.left = `${x}px`; pop.style.top = `${y}px`;
}
function hideSugPop() { $('#sugPop').hidden = true; }

function renderSuggestUI() {
  const pill = $('#suggestPill');
  const s = S.sug;
  // A poll can change the available swaps even when the completed count is unchanged.
  if (S.edits) renderDrafts();
  const on = !!s?.optedIn;
  $('#suggestBtn').hidden = on;
  $('#sugToggle').hidden = !on;
  $('#showSug').checked = S.showSug;
  const running = on && s.running && s.total && !draftJob;
  pill.hidden = !running;
  if (running) {
    $('.bar i', pill).style.width = `${(100 * s.done) / s.total}%`;
    $('.num', pill).textContent = `${s.done}/${s.total}`;
    pill.title = s.active?.length ? `Analysing ${s.active.join(', ')}` : 'Waiting…';
  }
}

async function toggleSuggest() {
  if (!S.project || !S.month) return;
  if (!S.sug?.optedIn) {
    try {
      S.sug = await api(pUrl(`/api/suggest/${S.month}`), { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ on: true }) });
      setSetting('showSug', true);
      toast(`Analysing ${S.sug.total} clips in the background. ✦ suggestions appear as each clip finishes.`);
      renderSuggestUI(); refresh(); pollSuggest();
    } catch (e) { toast('Could not start suggestions: ' + e.message); }
    return;
  }
  setSetting('showSug', !S.showSug);
}

let sugTimer = null;
async function pollSuggest() {
  clearTimeout(sugTimer);
  const month = S.month, view = S.view;
  if (draftJob) return;
  try {
    const s = await api(pUrl(`/api/suggest/${month}`));
    if (S.view !== view || draftJob) return;
    const before = S.sug?.done;
    S.sug = s;
    renderSuggestUI();
    if (s.done !== before) refresh();
    if (s.running) sugTimer = setTimeout(pollSuggest, 2000);
    else if (s.optedIn && before != null && before < s.total) {
      const nf = Object.keys(s.failed || {}).length;
      toast(`✦ Suggestions ready for ${monthName(month)}${nf ? ` (${nf} clip${nf > 1 ? 's' : ''} failed)` : ''}`);
    }
  } catch { if (S.view === view && !draftJob) sugTimer = setTimeout(pollSuggest, 4000); }
}
$('#suggestBtn').addEventListener('click', toggleSuggest);
$('#showSug').addEventListener('change', toggleSuggest);

