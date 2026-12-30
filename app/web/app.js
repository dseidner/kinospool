// OSAD month editor — vanilla JS, no build step.
'use strict';

/** @typedef {Window & {webkitAudioContext?: typeof AudioContext}} AudioWindow */
const FPS = 30;
const MONTH_NAMES = ['January', 'February', 'March', 'April', 'May', 'June', 'July', 'August', 'September', 'October', 'November', 'December'];
const $ = (s, el = document) => el.querySelector(s);
const $$ = (s, el = document) => [...el.querySelectorAll(s)];
const h = (tag, attrs = {}, ...kids) => {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (v == null || v === false) continue;
    if (k === 'class') el.className = v;
    else if (k === 'style' && typeof v === 'object') { for (const [sk, sv] of Object.entries(v)) { if (sk.startsWith('--')) el.style.setProperty(sk, sv); else el.style[sk] = sv; } }
    else if (k.startsWith('on')) el.addEventListener(k.slice(2), v);
    else if (k === 'dataset') Object.assign(el.dataset, v);
    else el.setAttribute(k, v === true ? '' : v);
  }
  for (const kid of kids.flat()) if (kid != null && kid !== false) el.append(kid.nodeType ? kid : document.createTextNode(kid));
  return el;
};
// The length of a new pick, in frames: the project's (Settings → Timeline). A saved pick has its own.
const defFrames = () => S.project?.video.defaultFrames || FPS;
const fmtLen = (frames) => `${+(frames / FPS).toFixed(2)} s`;   // 45 -> "1.5 s"
const fmtT = (s) => s.toFixed(3).replace(/0+$/, '').replace(/\.$/, '') + 's';
const fmtClock = (sec) => { const m = Math.floor(sec / 60); const s = sec - m * 60; return `${m}:${s.toFixed(1).padStart(4, '0')}`; };
// An old sample tab must never save into a real library after the server restarts on the same port.
const sessionUrl = (url) => S.sampleSession ? url + (url.includes('?') ? '&' : '?') + 'sampleSession=' + encodeURIComponent(S.sampleSession) : url;
// A fresh server on this port can belong to a different data folder.
const serverSession = document.documentElement.dataset.session;
function editorFetch(url, opts = {}) {
  const headers = new Headers(opts.headers);
  headers.set('X-Editor-Session', serverSession);
  return fetch(sessionUrl(url), { ...opts, headers });
}
const editorBeacon = (body) => new Blob([JSON.stringify({ ...JSON.parse(body), serverSession })], { type: 'application/json' });
const api = async (url, opts = {}) => {
  const r = await editorFetch(url, opts);
  if (!r.ok) throw new Error(`${r.status} ${await r.text()}`);
  return r.json();
};

// The open project: {id, name, start, end, video: {aspect, show, renderQuality, fitBackground, fitLook, label}, orientation, rendersFolder, ...}, set once
// in boot(). Every project route carries its id: pUrl('/api/months') is '/api/p/<id>/months' and pUrl('/renders/x.mp4') is
// '/p/<id>/renders/x.mp4'. Library routes (settings, scan, catalog, strip, frame, proxy) are used as they are.
// The server keeps no current project, so this tab can only ever save into the project its own URLs name.
const pUrl = (u) => (u.startsWith('/api/') ? `/api/p/${S.project.id}/${u.slice(5)}` : `/p/${S.project.id}${u}`);
let projectReady;
const whenProject = new Promise((res) => { projectReady = res; });   // for code in the other files that loads at start-up

const S = {
  app: document.title,   // the app's name: the server wrote it into the page, and sends it with the projects
  project: null, dataFolder: null, sample: false, sampleSession: null,   // both stay null when there is no data folder; project stays null when it has no projects
  months: [], month: null, opening: null, view: null, edits: null, clips: new Map(),
  selectedId: null, playing: true, muted: false, outputView: false,
  cue: null,      // a tapped-but-not-picked start point: {id:'cue', source, inFrame, frames, crop, ...}
  full: null,     // clip name being played in full in the preview (no pick involved)
  zoomed: new Set(), // clip names expanded to the detailed contact sheet
  cull: false,    // culling center open
  undo: [], redo: [], lastUndoTag: null, lastUndoAt: 0,
  saveTimer: null, saving: false, dirty: false,
  revision: null, uncertainWrite: null, conflict: false,   // belongs to the open month, outside undo/redo
  sug: null,      // pick suggestions for this month: {optedIn, running, total, done, active, results: {name: [..]}}
  showSug: true,
  skim: null,     // hover-to-skim overlay: {name, t}; never touches selection, cue, picks, undo or saving
  hiddenNew: null,   // {month, names}: clips that arrived but are hidden for their shape, until a message says so
  sel: new Set(), selAnchor: null,   // multi-selected clip cards (names), for bulk remove / date / person changes
};

// ------------------------------------------------------------------ toast
let toastTimer, toastAction;
function toast(msg, actionLabel, action, ms = 5000) {
  const t = $('#toast');
  toastAction = action;
  t.replaceChildren(h('span', {}, msg), actionLabel ? h('button', { onclick: () => { t.hidden = true; action(); } }, actionLabel) : '');
  t.hidden = false;
  clearTimeout(toastTimer); toastTimer = setTimeout(() => { t.hidden = true; }, ms);
}

