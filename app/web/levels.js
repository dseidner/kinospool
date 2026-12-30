'use strict';
// ------------------------------------------------------------------ audio levels (culling center)
// Each pick may carry `gain` (dB, -24..+24, absent = 0). The server measures every
// saved pick's source audio (RMS / peak dBFS); the month player applies the gain
// through Web Audio so the levelling is audible before rendering.
const gainOf = (p) => p.gain || 0;
const fmtDb = (d) => (d == null ? '–' : `${d > 0.05 ? '+' : d < -0.05 ? '−' : ''}${Math.abs(d).toFixed(1)} dB`);
const clampGain = (g) => Math.round(Math.max(-24, Math.min(24, g)) * 10) / 10;
const LV = { data: null, month: null, sig: null, timer: null, loading: false, target: null, maxBoost: 12, peakCeil: -1 };
const levelData = () => (LV.month === S.month && LV.data) || {};
const measured = (m) => !!m && !m.silent && m.db != null;
function median(xs) { const a = [...xs].sort((x, y) => x - y); const n = a.length; return n ? (n % 2 ? a[(n - 1) / 2] : (a[n / 2 - 1] + a[n / 2]) / 2) : null; }
function levelTarget() {
  if (LV.target != null) return LV.target;
  const L = levelData();
  const m = median(S.edits.picks.map((p) => L[p.id]).filter(measured).map((x) => x.db));
  return m == null ? null : Math.round(m * 2) / 2;
}

// mutate() skips undo and saving while the editor has an unpicked cue selected;
// edits made in the culling center must always be saved and undoable.
function cullMutate(tag, fn, opts) {
  if (!isCue()) { mutate(tag, fn, opts); return; }
  S.selectedId = null;
  try { mutate(tag, fn, opts); } finally { S.selectedId = 'cue'; }
}

// Re-measure when the saved segments change (not for gain-only edits), after the autosave.
function levelsCheck() {
  const sig = S.month + '#' + S.edits.picks.map((p) => `${p.id}:${p.source}:${p.inFrame}:${p.frames}`).join('|');
  if (sig === LV.sig) return;
  LV.sig = sig;
  clearTimeout(LV.timer);
  LV.timer = setTimeout(fetchLevels, LV.month === S.month && LV.data ? 600 : 0);
}
async function fetchLevels() {
  if (!S.cull) { LV.sig = null; return; }   // measured again when the culling center next opens
  if (S.dirty || S.saving) { LV.timer = setTimeout(fetchLevels, 300); return; }
  const month = S.month;
  LV.loading = true; renderLevels();
  try {
    const d = await api(pUrl(`/api/loudness/${month}`));
    if (S.month === month) { LV.data = d.picks; LV.month = month; }
  } catch (e) { toast('Could not measure audio levels: ' + e.message); }
  finally { LV.loading = false; renderLevels(); }
}

function renderLevels() {
  const box = $('#levels');
  if (!S.cull || !S.edits) return;
  const picks = S.edits.picks;
  const L = levelData();
  const meas = picks.map((p) => L[p.id]);
  const live = meas.filter(measured);
  const nSilent = meas.filter((m) => m && m.silent).length;
  const nGain = picks.filter((p) => gainOf(p)).length;
  const tgt = levelTarget();
  $('#lvSum').textContent = !picks.length ? '' : LV.loading && !live.length ? 'Measuring…'
    : `${live.length ? `median ${fmtDb(median(live.map((m) => m.db)))} RMS` : 'nothing measured'}${nSilent ? ` · ${nSilent} silent` : ''}${nGain ? ` · ${nGain} adjusted` : ''}${LV.loading ? ' · measuring…' : ''}`;
  const ti = $('#lvTarget');
  if (document.activeElement !== ti) ti.value = tgt == null ? '' : tgt.toFixed(1);
  ti.placeholder = '–';
  $('#lvAuto').hidden = LV.target == null;
  $('#lvLevel').disabled = !live.length;
  // chart: -60..0 dB RMS bottom to top
  const y = (db) => Math.max(0, Math.min(100, ((db + 60) / 60) * 100));
  const bars = picks.map((p, i) => {
    const m = meas[i]; const g = gainOf(p);
    const tip = `#${p.order} · ` + (!m ? (LV.loading ? 'measuring…' : 'not measured yet') : m.error ? 'could not measure'
      : m.silent ? `silent${m.db != null ? ` (${fmtDb(m.db)} RMS)` : ''}` : `${fmtDb(m.db)} RMS · peak ${fmtDb(m.peak)}`) + (g ? ` · gain ${fmtDb(g)}${measured(m) ? ` → ${fmtDb(m.db + g)}` : ''}` : '');
    return h('button', { class: 'lv-bar' + (p.id === MP.cur ? ' cur' : '') + (!m || m.error ? ' unk' : m.silent ? ' silent' : ''), title: tip, onclick: () => cullSelect(p.id) },
      measured(m) ? h('i', { class: 'lv-m', style: { height: `${y(m.db)}%` } }) : null,
      measured(m) && g ? h('i', { class: 'lv-g', style: { bottom: `${y(m.db + g)}%` } }) : null);
  });
  $('#lvChart').replaceChildren(...bars, tgt != null && picks.length ? h('div', { class: 'lv-target', style: { bottom: `${y(tgt)}%` } }) : '');
  // current pick
  const p = picks.find((q) => q.id === MP.cur);
  box.classList.toggle('nocur', !p);
  if (!p) { $('#lvCur').textContent = 'No pick selected'; $('#lvGainVal').textContent = ''; return; }
  const m = L[p.id]; const g = gainOf(p);
  $('#lvCur').replaceChildren(h('b', {}, `#${p.order}`), ' · ', !m ? (LV.loading ? 'measuring…' : 'not measured')
    : m.silent ? 'silent' : `${fmtDb(m.db)} RMS · peak ${fmtDb(m.peak)}${g ? ` → ${fmtDb(m.db + g)}` : ''}`);
  if (document.activeElement !== $('#lvGain') || +$('#lvGain').value !== g) $('#lvGain').value = g;
  $('#lvGainVal').textContent = fmtDb(g);
}

function setGain(id, g, tag = 'gain-' + id) {
  const p = S.edits.picks.find((q) => q.id === id);
  if (!p) return;
  g = clampGain(g);
  if (g === gainOf(p)) return;
  cullMutate(tag, () => { if (g) p.gain = g; else delete p.gain; });
}
function nudgeGain(d) {
  const p = S.edits.picks.find((q) => q.id === MP.cur);
  if (!p) return;
  setGain(p.id, gainOf(p) + d);
  if (!setting('levelsOpen')) toast(`#${p.order} gain ${fmtDb(gainOf(p))}`);
}
// Level all: aim every measured pick's RMS at the target; boost at most +12 dB and
// never push the measured peak above -1 dBFS (that pick gets less boost instead).
function levelAll() {
  const L = levelData(); const tgt = levelTarget();
  if (tgt == null) { toast('No audio measured yet'); return; }
  const plan = []; let held = 0;
  for (const p of S.edits.picks) {
    const m = L[p.id];
    if (!measured(m)) continue;
    const want = tgt - m.db;
    let g = Math.min(want, LV.maxBoost);
    if (g > 0 && m.peak != null) g = Math.max(0, Math.min(g, LV.peakCeil - m.peak));
    g = clampGain(g);
    if (g < clampGain(want) - 0.05) held++;
    plan.push([p, g]);
  }
  if (!plan.length) { toast('No audio measured yet'); return; }
  cullMutate('level-all-' + Date.now(), () => { for (const [p, g] of plan) { if (g) p.gain = g; else delete p.gain; } }, { keepDrafts: true });
  toast(`Levelled ${plan.length} pick${plan.length > 1 ? 's' : ''} to ${fmtDb(tgt)}${held ? ` · ${held} held back (peak or +${LV.maxBoost} dB cap)` : ''}`, 'Undo', doUndo);
}
function resetGains() {
  if (!S.edits.picks.some((p) => gainOf(p))) { toast('All gains are already 0 dB'); return; }
  cullMutate('gain-reset-' + Date.now(), () => { for (const p of S.edits.picks) delete p.gain; }, { keepDrafts: true });
  toast('All gains reset to 0 dB', 'Undo', doUndo);
}
$('#lvToggle').addEventListener('click', () => setSetting('levelsOpen', !setting('levelsOpen')));
$('#lvLevel').addEventListener('click', levelAll);
$('#lvReset').addEventListener('click', resetGains);
$('#lvAuto').addEventListener('click', () => { LV.target = null; renderLevels(); });
$('#lvTarget').addEventListener('change', (e) => {
  const v = parseFloat(e.target.value);
  LV.target = Number.isFinite(v) ? Math.max(-60, Math.min(0, Math.round(v * 2) / 2)) : null;
  renderLevels();
});
$('#lvGain').addEventListener('input', (e) => { if (MP.cur) setGain(MP.cur, +e.target.value); });
$('#lvGainZero').addEventListener('click', () => { if (MP.cur) setGain(MP.cur, 0); });

// Month-player audio: each <video> -> its own GainNode -> a limiter -> speakers.
// video.volume cannot go above 1, so boosts need Web Audio. Created on a user
// gesture (opening the culling center); muting the elements still works.
const AU = { ctx: null, gains: [null, null] };
function audioInit() {
  if (AU.ctx) { if (AU.ctx.state !== 'running') AU.ctx.resume().catch(() => {}); return; }
  try {
    const ctx = new (window.AudioContext || /** @type {AudioWindow} */ (window).webkitAudioContext)();
    const lim = ctx.createDynamicsCompressor();
    lim.threshold.value = -1; lim.knee.value = 0; lim.ratio.value = 20; lim.attack.value = 0.002; lim.release.value = 0.12;
    lim.connect(ctx.destination);
    AU.gains = MP.vids.map((v) => { const g = ctx.createGain(); ctx.createMediaElementSource(v).connect(g); g.connect(lim); return g; });
    AU.ctx = ctx;
  } catch (e) { console.warn('Web Audio unavailable, month player plays without gain', e); }
}
function mpApplyGain(k, p) {
  const g = AU.gains[k];
  if (!g || !p) return;
  const lin = Math.pow(10, gainOf(p) / 20);
  if (Math.abs(g.gain.value - lin) > 1e-4) g.gain.setTargetAtTime(lin, AU.ctx.currentTime, 0.015);
}
function mpApplyGains() {
  for (let k = 0; k < 2; k++) { const id = MP.loaded[k]?.id; if (id) mpApplyGain(k, S.edits.picks.find((q) => q.id === id)); }
}
['pointerdown', 'keydown'].forEach((ev) => document.addEventListener(ev, () => { if (AU.ctx && AU.ctx.state === 'suspended') AU.ctx.resume().catch(() => {}); }, true));

