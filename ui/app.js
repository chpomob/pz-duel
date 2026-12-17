'use strict';

const $ = (sel, root = document) => root.querySelector(sel);
const app = $('#app');

let S = null;                 // dernier état du service
let presets = [];             // presets chargés
let catalogRequest = 0;
let catalogLoading = false;
let catalog = null;           // settings served by `/api/settings` (P9F15): the page knows none of them
let view = 'auto';            // 'auto' | 'config'
let draft = null;             // brouillon de configuration
let setup = null;             // dernier contrôle de `/api/setup`, `null` tant qu'il manque
let setupPhase = null;        // phase à laquelle ce contrôle a été demandé
let folderDraft = '';         // dossier du jeu en cours de saisie
let addressDraft = '';        // adresse publique en cours de saisie
let portsLease = null;        // dernier bail annonce par `ports_opening`, pour le libelle du bouton
let portsPrefilled = null;    // `expires_at` du resultat `mapped` deja propose dans `#f-address`
let portsProposed = null;     // address the prefill wrote into an empty `#f-address`, until it expires or the host types
let shown = null;             // dernier contenu posé dans `#app`
let quitting = false;         // la sortie est demandée : plus aucun autre écran
let stopped = false;          // le service ne répond plus après cette demande
let quitArmed = false;        // premier clic sur « Quit » pendant un duel
let pollTimer = null;
let polling = false;
let toastTimer = null;
const STREAM_KEY = 'pzduel.streamer';
let streaming = false;
let lastSeen = 0;             // `Date.now()` of the last successful `/api/state`: the last heartbeat
let idleStopped = false;      // the idle quit was due when the service went silent
let qrOpen = false;           // the folded QR was opened by the host: it stays open across renders (P9F13)
const qrOpenSides = {};       // the same, for each side of a referee lobby (P9F14)
const foldOpen = {};          // any other fold the viewer opened, by id: a render keeps it open

// Idle quit (P9F4): the warning shows during these last seconds.
const IDLE_WARN_S = 30;

const TOAST_MS = 2600;
// Bound state reads (including the response body) so a stalled service cannot stop polling.
const STATE_TIMEOUT_MS = 5000;
// `/api/setup` ne mesure qu'en `idle` ; hors de ces phases, il n'y a rien à relire.
const SETTLED_PHASES = ['idle', 'over', 'error'];
const LAUNCHER_FILE = 'pz-duel-join.bat';

// ---------------------------------------------------------------- réseau
async function api(path, body, timeoutMs = 0) {
  const opt = body
    ? { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) }
    : {};
  const controller = timeoutMs > 0 ? new AbortController() : null;
  if (controller) opt.signal = controller.signal;
  const timer = controller ? setTimeout(() => controller.abort(), timeoutMs) : null;
  try {
    const res = await fetch(path, opt);
    return await res.json();
  } finally {
    if (timer !== null) clearTimeout(timer);
  }
}

function unreachable() {
  $('#svc').textContent = 'service injoignable';
  $('#svc').className = 'badge badge-bad';
}

// Start timing is published by the service; the browser never derives a deadline.
function pollDelay() {
  const seconds = S && S.start && S.start.go_poll_s;
  return S && ['lobby', 'countdown'].includes(S.phase) && Number.isFinite(seconds) && seconds > 0
    ? seconds * 1000 : 700;
}

async function poll() {
  if (polling) return;
  polling = true;
  try {
    try {
      const state = await api('/api/state', null, STATE_TIMEOUT_MS);
      // Un 403, un 500 ou le 503 de `turned_away` portent du JSON sans `phase` : `S` ne change pas.
      if (!state || typeof state.phase !== 'string') return unreachable();
      S = state;
      lastSeen = Date.now();
      prefillAddress();
      $('#svc').textContent = 'service : ok';
      $('#svc').className = 'badge badge-ok';
    } catch (e) {
      const left = idleLeft();
      if (!quitting && left !== null && left <= 1) { quitting = true; idleStopped = true; }
      if (quitting) {
        stopped = true;
        clearTimeout(pollTimer);
        $('#svc').textContent = 'service stopped';
        $('#svc').className = 'badge badge-mock';
        return render();
      }
      return unreachable();
    }
    if (S.phase !== setupPhase && SETTLED_PHASES.includes(S.phase)) refreshSetup();
    setupPhase = S.phase;
    render();
  } finally {
    polling = false;
    clearTimeout(pollTimer);
    if (!stopped) pollTimer = setTimeout(poll, pollDelay());
  }
}

// ---------------------------------------------------------------- idle quit
// Seconds before the service closes for want of a viewer, or `null` when it cannot: the service
// sends `armed` false when the idle quit is off or a duel is being played. Every successful
// `/api/state` is a heartbeat: the countdown starts from the last one, and only runs when calls no
// longer get through (tab frozen or put to sleep by the browser, network).
function idleLeft() {
  const idle = S && S.idle_quit;
  if (!idle || !idle.armed || !lastSeen) return null;
  return idle.after_s - (Date.now() - lastSeen) / 1000;
}

function renderIdle() {
  let el = $('#idle-warning');
  const left = quitting ? null : idleLeft();
  if (left === null || left > IDLE_WARN_S) {
    if (el) el.remove();
    return;
  }
  if (!el) {
    el = document.createElement('div');
    el.id = 'idle-warning';
    el.setAttribute('role', 'alert');
    el.style.cssText = 'position:fixed;left:50%;top:12px;transform:translateX(-50%);z-index:50;'
      + 'max-width:min(560px,calc(100% - 32px));padding:10px 14px;border-radius:8px;'
      + 'background:var(--panel);border:2px solid var(--amber);color:var(--amber);';
    document.body.appendChild(el);
  }
  const ports = S.idle_quit.ports_open
    ? ' The ports it opened on your router will be closed cleanly first.'
    : '';
  el.textContent = `Nobody is watching: PZ Duel will close in ${Math.max(0, Math.ceil(left))} s.`
    + ports + ' Click anywhere on this page to stay.';
}

// Une mesure lie les ports et relit le mod : elle suit les changements de phase et les
// actions de l'écran, pas la cadence de `poll`.
async function refreshSetup() {
  try {
    setup = await api('/api/setup');
  } catch (e) {
    setup = null;
  }
  // P9F25: the outfits on offer are read in the game folder this check just measured. The
  // catalogue is fetched after it so an untouched choice follows the detected game folder.
  if (setup && setup.measured) await loadCatalog(draft ? draft.preset : null);
  render();
}

function answered(out) {
  if (!out.ok) toast(out.message || out.error || 'action refusée', true);
  if (out.state) { S = out.state; prefillAddress(); render(); }
  return out;
}

async function act(action, extra = {}) {
  return answered(await api('/api/action', Object.assign({ action }, extra)));
}

async function setupAction(path, body) {
  const out = answered(await api(path, body));
  if (out.ok) toast(out.message);
  await refreshSetup();
}

// P9F14: `side` asks for the launcher of one side of a referee lobby; without it, the guest's.
async function saveLauncher(side) {
  const res = side ? await fetch(`/api/invite/launcher?side=${side}`) : await fetch('/api/invite/launcher');
  if (!res.ok) {
    const out = await res.json();
    return toast(out.error || 'Launcher unavailable', true);
  }
  const url = URL.createObjectURL(await res.blob());
  const link = document.createElement('a');
  link.href = url;
  link.download = LAUNCHER_FILE;
  link.click();
  setTimeout(() => URL.revokeObjectURL(url));
}

async function quit() {
  // Le bouton reste visible en plein duel : un clic égaré n'y met pas fin.
  if (S && !SETTLED_PHASES.includes(S.phase) && !quitArmed) {
    quitArmed = true;
    setTimeout(() => { quitArmed = false; }, TOAST_MS);
    return toast('Click Quit again to stop the duel and exit', true, true);
  }
  let out;
  try {
    out = await api('/api/quit', {});
  } catch (e) {
    return toast('Could not reach the service', true);
  }
  if (!out.ok) return toast(out.error || 'Quit refused', true);
  quitting = true;
  $('#quit').disabled = true;
  render();
}

function toast(msg, bad = false, safe = false) {
  // A response may belong to a request sent before the streamer switched views.
  if (streaming && !safe) msg = bad ? 'Action failed. Check details off stream.' : 'Done';
  let el = $('#toast');
  if (!el) {
    el = document.createElement('div');
    el.id = 'toast';
    el.className = 'toast';
    document.body.appendChild(el);
  }
  el.textContent = msg;
  el.style.borderColor = bad ? 'var(--red)' : 'var(--amber)';
  el.classList.add('show');
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => el.classList.remove('show'), TOAST_MS);
}

function copy(text) {
  if (!navigator.clipboard || !text) return toast('Copy unavailable', true, true);
  navigator.clipboard.writeText(text).then(
    () => toast('Copied. Paste in private only.', false, true),
    () => toast('Could not copy', true, true)
  );
}

// ---------------------------------------------------------------- utils
const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => (
  { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]
));

const durLabel = (s) => {
  s = Math.floor(s || 0);
  if (s < 120) return `${s} s`;
  const m = Math.floor(s / 60), r = s % 60;
  return r ? `${m} min ${r}` : `${m} min`;
};

const mmss = (s) => {
  s = Math.max(0, Math.floor(s || 0));
  return `${String(Math.floor(s / 60)).padStart(2, '0')}:${String(s % 60).padStart(2, '0')}`;
};

function storedPseudo() {
  try { return localStorage.getItem('pzduel.pseudo') || 'hôte'; }
  catch { return 'hôte'; }
}

function newDraft() {
  const p = presets[0] || {};
  return {
    preset: (catalog && catalog.preset) || p.id,
    settings: catalogDefaults(),
    settingsPreset: catalog && catalog.preset,
    pseudo: storedPseudo(),
    password: '',
    launcherCheck: false,       // P9F18: the launcher code is an option, off by default
    mode: 'host',
  };
}

// ---------------------------------------------------------------- settings (P9F15)
// Every field, bound and default comes from the service: nothing here names a setting.
function catalogDefaults() {
  const out = {};
  for (const f of (catalog && catalog.fields) || []) out[f.key] = JSON.parse(JSON.stringify(f.defaut));
  return out;
}

async function loadCatalog(presetId) {
  const request = ++catalogRequest;
  catalogLoading = true;
  try {
    const q = presetId ? `?preset=${encodeURIComponent(presetId)}` : '';
    const res = await api('/api/settings' + q);
    if (request !== catalogRequest) return;
    if (!res || !Array.isArray(res.fields) || (presetId && res.preset !== presetId)) {
      throw new Error('Invalid settings catalogue');
    }
    if (draft && draft.settingsPreset === res.preset && catalog?.preset === res.preset) {
      // A game folder discovered after boot may offer a different default outfit.
      const previous = catalogDefaults();
      for (const f of res.fields) {
        if (f.type === 'choice' && draft.settings[f.key] === previous[f.key]) {
          draft.settings[f.key] = f.defaut;
        }
      }
    }
    catalog = res;
    if (draft && draft.settingsPreset !== res.preset) {
      const defaults = catalogDefaults();
      for (const field of res.fields) {
        if (field.preserve && field.key in draft.settings) defaults[field.key] = draft.settings[field.key];
      }
      draft.settings = defaults;
      draft.settingsPreset = res.preset;
    }
  } catch (e) {
    if (request === catalogRequest) catalog = null;
  } finally {
    if (request === catalogRequest) catalogLoading = false;
  }
}

const fieldId = (f, part = '') => 'set-' + f.key.replace(/[^A-Za-z0-9_-]/g, '-') + part;

function fieldHint(f) {
  const bits = [];
  if (f.type !== 'bool' && !f.choices && f.min !== null) bits.push(`${f.min}–${f.max}`);
  if (f.unit) bits.push(f.unit);
  const head = bits.length ? `<span class="hint">${esc(bits.join(' '))}</span>` : '';
  // `notice` is the service's own warning on a field (P9F25): outfits withdrawn from the offer.
  const notice = f.notice ? `<small class="help notice">${esc(f.notice)}</small>` : '';
  return head + (f.help ? `<small class="help">${esc(f.help)}</small>` : '') + notice;
}

function numberInput(f, id, value, step) {
  return `<input id="${id}" type="number" min="${f.min}" max="${f.max}" step="${step}" value="${esc(value === null || value === undefined ? '' : String(value))}">`;
}

function settingControl(f) {
  const v = draft.settings[f.key];
  const id = fieldId(f);
  if (f.type === 'bool') {
    return `<label class="field check"><input id="${id}" type="checkbox" ${v ? 'checked' : ''}>
      <span>${esc(f.label)}</span>${fieldHint(f)}</label>`;
  }
  let control;
  if (f.choices) {
    control = `<select id="${id}">${f.choices.map((c) =>
      `<option value="${esc(String(c.value))}" ${c.value === v ? 'selected' : ''}>${esc(c.label)}</option>`).join('')}</select>`;
  } else if (f.type === 'range') {
    const pair = Array.isArray(v) ? v : [null, null];
    control = `<span class="pair">${numberInput(f, fieldId(f, '-0'), pair[0], 1)}
      <span>to</span>${numberInput(f, fieldId(f, '-1'), pair[1], 1)}</span>`;
  } else {
    control = numberInput(f, id, v, f.type === 'float' ? 'any' : 1);
  }
  return `<label class="field"><span>${esc(f.label)}</span>${control}${fieldHint(f)}</label>`;
}

// An empty or unreadable box is sent as is: the service names the key in its refusal.
function readNumber(raw) {
  if (raw === '') return null;
  const n = Number(raw);
  return Number.isNaN(n) ? raw : n;
}

function bindSettings() {
  for (const f of (catalog && catalog.fields) || []) {
    if (f.type === 'range') {
      [0, 1].forEach((i) => {
        const el = document.getElementById(fieldId(f, '-' + i));
        if (el) el.oninput = (e) => {
          const pair = Array.isArray(draft.settings[f.key]) ? draft.settings[f.key].slice() : [null, null];
          pair[i] = readNumber(e.target.value);
          draft.settings[f.key] = pair;
        };
      });
      continue;
    }
    const el = document.getElementById(fieldId(f));
    if (!el) continue;
    if (f.type === 'bool') el.onchange = (e) => { draft.settings[f.key] = e.target.checked; };
    // A text choice is sent as it is: the service accepts the exact string or refuses it.
    else if (f.type === 'choice') el.onchange = (e) => { draft.settings[f.key] = e.target.value; };
    else if (f.choices) el.onchange = (e) => { draft.settings[f.key] = Number(e.target.value); };
    else el.oninput = (e) => { draft.settings[f.key] = readNumber(e.target.value); };
  }
}

// The service writes the summary: the last set start, or the defaults before any.
function summaryLine() {
  const last = S && S.config && S.config.settings_summary;
  const text = last || (catalog && catalog.summary);
  if (!text) return '';
  return `<p class="summary-line"><span class="k">${last ? 'Last start' : 'Defaults'}:</span> ${esc(text)}</p>`;
}

function settingsPanel() {
  if (catalogLoading) return '<p class="sub">Loading settings…</p>';
  if (!catalog) return '<button data-action="retry-settings">Retry loading settings</button>';
  const blocks = catalog.groups.map((g) => {
    const fields = catalog.fields.filter((f) => f.group === g.id);
    return `<h3 class="settings-head">${esc(g.label)}</h3>
      <div class="grid three settings">${fields.map(settingControl).join('')}</div>`;
  }).join('');
  return `${blocks}
    <div class="actions"><button class="ghost" data-action="settings-defaults">${esc(catalog.reset_label)}</button></div>`;
}

// Sans mesure, on ne sait rien : le bouton reste désactivé.
const canLaunch = (setup) => Boolean(setup && setup.ok);
const settingsReady = () => !catalogLoading && catalog && catalog.preset === draft.preset
  && draft.settingsPreset === draft.preset;

const presetOf = (id) => presets.find((p) => p.id === id) || presets[0] || { summary: [] };

// ---------------------------------------------------------------- vues
function render() {
  renderIdle();
  if (quitting) return renderQuit();
  if (!S) return;
  const mock = S.mode === 'mock';
  $('#mode-badge').textContent = mock ? 'mode simulé' : 'serveurs réels';
  $('#mode-badge').className = 'badge ' + (mock ? 'badge-mock' : 'badge-ok');
  if (streaming) return renderStream();
  renderLogs();

  if (view === 'config') return renderConfig();

  switch (S.phase) {
    case 'idle': return renderHome();
    case 'over': return renderOver();
    case 'error': return renderError();
    default: return renderLive();
  }
}

// `poll` repasse ici sans cesse : un contenu inchangé garde le QR, le menu ouvert et la saisie.
function shell(inner) {
  if (inner === shown) return;
  const active = document.activeElement;
  const id = active && app.contains(active) ? active.id : '';
  const caret = id ? active.selectionStart : null;
  app.innerHTML = inner;
  shown = inner;
  const next = id && document.getElementById(id);
  if (!next) return;
  next.focus();
  if (caret !== null && caret !== undefined) next.setSelectionRange(caret, caret);
}

function serverChips() {
  const chip = (label, status) => {
    const cls = status === 'up' ? 'up' : ['starting', 'suspect', 'restarting'].includes(status) ? 'busy' : 'down';
    const txt = ({up: 'ready', starting: 'starting…', suspect: 'unresponsive',
      restarting: 'restarting…'})[status] || 'stopped';
    return `<span class="chip"><span class="dot ${cls}"></span>${label} · ${txt}</span>`;
  };
  return `<div class="srv">${chip('Serveur A', S.servers.A)}${chip('Serveur B', S.servers.B)}</div>`;
}

// Le défaut qu'on peut corriger d'ici passe avant ceux qui demandent seulement de réessayer.
function defaultDefect() {
  return setup.defects.find((d) => d.action !== 'retry') || setup.defects[0];
}

function setupRow(label, kind, value) {
  const bad = setup.defects.some((d) => d.kind === kind);
  return `<div class="row"><span class="k">${label}</span>
    <span class="v ${bad ? 'bad' : 'good'}">${bad ? '✕' : '✓'} ${esc(value)}</span></div>`;
}

function setupNextStep() {
  if (S.phase !== 'idle') {
    return '<p class="hint">Quit and reopen PZ Duel to fix this.</p>';
  }
  const defect = setup.ok ? null : defaultDefect();
  if (defect && defect.action === 'install_mod') {
    return '<div class="actions"><button class="primary" data-action="install-mod">Install mod</button></div>';
  }
  if (defect && defect.action === 'choose_folder') {
    return `<label class="field"><span>Project Zomboid folder</span>
        <input id="f-folder" value="${esc(folderDraft)}" placeholder="Folder that contains the game">
      </label>
      <div class="actions"><button class="primary" data-action="choose-folder">Choose folder</button></div>`;
  }
  return `<div class="actions"><button class="${defect ? 'primary' : 'ghost'}" data-action="retry">Check again</button></div>`;
}

// État de la machine : le service mesure, l'UI affiche. En simulé, il n'y a rien à montrer.
function setupCard() {
  if (!setup || !setup.measured) return '';
  const v = setup.values;
  return `<section class="card">
    <h2>Setup</h2>
    <p class="sub">${setup.ok ? 'Everything is ready.' : 'Fix this before launching a duel.'}</p>
    ${setupRow('Project Zomboid', 'pz', v.pz_dir || 'Not found')}
    ${setupRow('Mod', 'mod', v.mod_fingerprint === setup.expected_mod_fingerprint ? 'Installed' : 'Not installed')}
    ${setupRow('RAM', 'ram', `${v.mem_available_mb ?? '?'} MB free, ${v.min_free_ram_mb} MB needed`)}
    ${setupRow('Ports', 'port', `Free: ${v.free_ports.join(', ') || 'none'}`)}
    ${setup.defects.length ? `<ul class="feed">${setup.defects.map((d) => `<li>${esc(d.message)}</li>`).join('')}</ul>` : ''}
    ${(setup.notices || []).map((n) => `<p class="notice setup-notice">${esc(n)}</p>`).join('')}
    ${setupNextStep()}
  </section>`;
}

function renderHome() {
  const cfg = S.config && S.config.preset ? S.config : null;
  shell(`
    ${setupCard()}
    <section class="card">
      <h2>État</h2>
      <p class="sub">Le service tourne en local. Rien n'est lancé pour l'instant.</p>
      ${serverChips()}
      <div class="grid two" style="margin-top:14px">
        <div class="row"><span class="k">Joueur A</span><span class="v">${esc(S.players.A || '—')}</span></div>
        <div class="row"><span class="k">Joueur B</span><span class="v">${esc(S.players.B || '—')}</span></div>
      </div>
      <div class="actions">
        <button class="primary" data-action="config">Configurer un duel</button>
        ${cfg ? '<button class="ghost" data-action="rematch">Reprendre le dernier réglage</button>' : ''}
        <button class="ghost" data-action="logs">Voir les logs</button>
      </div>
    </section>
    ${cfg ? `<section class="card"><h2>Dernier réglage</h2>
      <div class="row"><span class="k">Preset</span><span class="v">${esc(cfg.preset_label || cfg.preset)}</span></div>
      <div class="row"><span class="k">Durée</span><span class="v">${durLabel(cfg.duration_s)}</span></div>
      ${cfg.settings_summary ? `<div class="row"><span class="k">Settings</span><span class="v">${esc(cfg.settings_summary)}</span></div>` : ''}
    </section>` : ''}
  `);
}

function renderConfig() {
  // The pending preset request can call this directly after a view change.
  if (streaming) return renderStream();
  if (!draft) draft = newDraft();
  const p = presetOf(draft.preset);

  shell(`
    ${canLaunch(setup) ? '' : setupCard()}
    <section class="card">
      <h2>Nouveau duel</h2>
      <p class="sub">You host both servers. Your opponent gets the launcher from you: they run it, and the game opens on the duel.</p>

      <label class="field"><span>Preset</span>
        <select id="f-preset">
          ${presets.map((x) => `<option value="${x.id}" ${x.id === draft.preset ? 'selected' : ''}>${esc(x.label)} — ${esc(x.tagline || '')}</option>`).join('')}
        </select>
      </label>

      ${(p.summary || []).length ? `<div class="preset-rules" id="preset-rules">
        <p class="hint">What this preset does, before you change any setting:</p>
        <ul>${p.summary.map((line) => `<li>${esc(line)}</li>`).join('')}</ul>
      </div>` : ''}

      <label class="field"><span>Who plays</span>
        <select id="f-players">
          <option value="host" ${draft.mode !== 'referee' ? 'selected' : ''}>Me and a guest</option>
          <option value="referee" ${draft.mode === 'referee' ? 'selected' : ''}>Two guests: this computer only hosts and referees</option>
        </select>
      </label>

      <label class="field check" id="launcher-check">
        <input type="checkbox" id="f-launcher-check" ${draft.launcherCheck ? 'checked' : ''}>
        <span>Check the launcher code (paranoid)</span>
        <small class="help">${esc(LAUNCHER_CHECK_HELP)}</small>
      </label>

      <div class="grid two">
        <label class="field"><span>Ton pseudo</span>
          <input id="f-pseudo" value="${esc(draft.pseudo)}" maxlength="20">
        </label>
        <label class="field"><span>Mot de passe de l'invité</span>
          <input id="f-password" value="${esc(draft.password)}" maxlength="24" placeholder="tiré au hasard">
        </label>
      </div>

      <h2 style="margin-top:18px">Settings — ${esc(p.label || draft.preset || '')}</h2>
      <p class="sub">Chosen before the start, sealed with the table. The lobby announces the played table, narrowed if an atom is withdrawn.</p>
      ${settingsPanel()}
      ${summaryLine()}

      <div class="actions">
        <button class="ghost" data-action="back">Annuler</button>
        ${launchButton()}
      </div>
    </section>
  `);

  $('#f-preset').onchange = async (e) => {
    draft.preset = e.target.value;
    // The rules defaults follow the preset: the service reads them in it.
    const pending = loadCatalog(draft.preset);
    renderConfig();
    await pending;
    if (view === 'config') renderConfig();
  };
  $('#f-players').onchange = (e) => { draft.mode = e.target.value; };
  $('#f-launcher-check').onchange = (e) => { draft.launcherCheck = e.target.checked; };
  bindSettings();
  $('#f-pseudo').oninput = (e) => { draft.pseudo = e.target.value; };
  $('#f-password').oninput = (e) => { draft.password = e.target.value; };
}

function stepsList() {
  const ic = { pending: '·', running: '⟳', ok: '✓', error: '✕' };
  return `<ul class="steps">
    ${S.steps.map((s) => `<li class="st-${s.state}">
      <span class="ic">${ic[s.state] || '·'}</span>
      <span>${esc(s.label)}</span>
      <span class="detail">${esc(s.detail || '')}</span>
    </li>`).join('')}
  </ul>`;
}

// La table que le service joue : ni le preset, ni un calcul de l'UI. Le hash vient de la même table.
// A player needs none of this to play: it is folded, for whoever referees or debugs. A rule
// withdrawn from this match changes the game, so that one line stays in the open.
function playedTable() {
  const table = S.capabilities && S.capabilities.table;
  if (!table) return '';
  const rules = S.capabilities.disabled_rules || [];
  const live = S.phase === 'running';
  return `${rules.length ? `<p class="notice" id="rules-withdrawn">Rules withdrawn from this match: ${esc(rules.join(', '))}</p>` : ''}
    <details class="fold" id="fold-tech" ${foldOpen['fold-tech'] ? 'open' : ''}>
      <summary>Technical details</summary>
      <p class="hint">Played table: atoms ${esc(table.atoms.join(', '))}; rules ${esc(table.rules.join(', ') || 'none')}</p>
      <p class="hint">Rules hash: ${esc(S.config.rules_hash || '')}</p>
      ${live ? `<p class="hint">Threats per minute: ${esc(S.threats_per_min)}</p>
      <p class="hint">Clock drift: ${esc(S.clock.drift_s ?? '—')} s</p>` : ''}
    </details>`;
}

// ---------------------------------------------------------------- ports (UPnP, R8)
// Tout vient de `ports_opening` : ports, bail et consigne manuelle sont ceux de l'API.
function portsNamed(po) {
  return (po.ports || []).map((p) => `${p.port}/${p.protocol}`).join(', ');
}

// P9F7: the router opens the external port, the game listens on the internal one.
// `49271 -> 17271/UDP` is what a host types into the router by hand.
function portsMapping(list) {
  return (list || []).map((p) => (Number.isInteger(p.internal) && p.internal !== p.port
    ? `${p.port} -> ${p.internal}/${p.protocol}` : `${p.port}/${p.protocol}`)).join(', ');
}

function leaseText(s) {
  if (s % 3600 === 0) return `${s / 3600} h`;
  if (s % 60 === 0) return `${s / 60} min`;
  return `${s} s`;
}

// Heure locale du navigateur, depuis l'epoch rendue par le service.
function expiryText(expiresAt) {
  return new Date(expiresAt * 1000).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
}

function portsReason(po) {
  if (po.status === 'invalid_config') return `invalid setting ${po.key || ''}`.trim();
  if (po.error_code !== undefined) return `router error ${po.error_code} ${po.error_text || ''}`.trim();
  return po.failure || po.reason || 'unknown reason';
}

// Une proposition par resultat `mapped`, jamais par-dessus une saisie : l'invitation ne change
// qu'au clic sur "Use this address" (R5).
// Once the lease has ended (`expired`), a proposal left untouched in the field is taken back (C5).
// Only a value the prefill wrote into an empty field is a proposal; any typing drops that mark.
function prefillAddress() {
  const po = S && S.ports_opening;
  if (po && po.expired && portsProposed !== null) {
    if (addressDraft === portsProposed) addressDraft = '';
    portsProposed = null;
    return;
  }
  if (!po || po.status !== 'mapped' || !po.address || po.expires_at === portsPrefilled) return;
  portsPrefilled = po.expires_at;
  if (addressDraft !== '') return;
  addressDraft = po.address;
  portsProposed = po.address;
}

// Mappings whose removal the router did not confirm after a failed opening (M2).
function stillActiveText(po) {
  const still = (po.still_active || []).map((p) => `${p.port}/${p.protocol}`).join(', ');
  if (!still) return '';
  return `<p class="err">Ports ${esc(still)} may still be open on your router: their removal was not confirmed. PZ Duel tries again when it stops; otherwise they close when their lease ends, if your router honours it.</p>`;
}

function portsBlock() {
  const po = S.ports_opening || {};
  if (Number.isFinite(po.lease_s) && po.lease_s > 0) portsLease = po.lease_s;
  const busy = po.status === 'in_progress';
  const label = busy ? 'Opening ports…'
    : `Open ports ${portsNamed(po)}${portsLease ? ` for ${leaseText(portsLease)}` : ''}`;
  // Said before the button (P9F7): a private or carrier-grade NAT address cannot be reached.
  const before = `${po.not_public ? `<p class="err" id="ports-not-public">${esc(po.not_public)}</p>` : ''}
        ${po.warning ? `<p class="notice" id="ports-warning">${esc(po.warning)}</p>` : ''}`;
  let result = '';
  if (po.status === 'mapped') {
    result = `${po.first_refused ? `<p class="hint">Your router refused ports ${esc(portsNamed({ ports: po.first_refused }))}: PZ Duel opened these instead.</p>` : ''}
      <p class="hint">Ports ${esc(portsMapping(po.ports))} are open until ${esc(expiryText(po.expires_at))}.</p>
      <p class="hint">${po.address ? `Suggested public address, as reported by the router (not verified, check it before you use it): ${esc(po.address)}` : esc(po.address_note || 'Public address not available.')}</p>`;
  } else if (['no_gateway', 'refused', 'invalid_config'].includes(po.status)) {
    result = `<p class="hint">Ports could not be opened automatically (${esc(portsReason(po))}).</p>
      ${stillActiveText(po)}
      ${po.manual ? `<p class="hint">${esc(po.manual)}</p>` : ''}`;
  } else if (po.expired) {
    result = '<p class="hint">The lease of the earlier port opening has ended: the ports are no longer reported as open.</p>';
  }
  return `<div class="ports ${esc(po.status || '')}">
        ${before}
        <div class="actions"><button class="ghost" data-action="open-ports" ${busy ? 'disabled' : ''}>${esc(label)}</button></div>
        ${result}
        ${po.A ? sidePortsText(po.A) : ''}
      </div>`;
}

// P9F14: with two guests, the same click also opens the three ports of side A, reported apart:
// a failure on A says so on its own line, and never hides the result of B.
function sidePortsText(pa) {
  if (pa.status === 'in_progress') return '<p class="hint" id="ports-a">Side A: opening ports…</p>';
  if (pa.status === 'mapped') {
    return `<p class="hint" id="ports-a">Side A: ports ${esc(portsMapping(pa.ports))} are open until ${esc(expiryText(pa.expires_at))}.</p>`;
  }
  if (['no_gateway', 'refused', 'invalid_config'].includes(pa.status)) {
    return `<p class="err" id="ports-a">Side A: ports could not be opened automatically (${esc(portsReason(pa))}).</p>
      ${stillActiveText(pa)}
      ${pa.manual ? `<p class="hint">${esc(pa.manual)}</p>` : ''}`;
  }
  return `<p class="hint" id="ports-a">Side A: the same click also opens ${esc(portsMapping(pa.ports))}.</p>`;
}

// Two secrets the first real duel mixed up (P9F5): the guest typed the server password at the
// launcher prompt. Each has its own block, label and use.
const LAUNCHER_CODE_LABEL = 'Launcher code: read it aloud to your guest. Their launcher asks for it, to prove the file was not replaced.';
const SERVER_PASSWORD_LABEL = 'Server password: only for a guest who types the address by hand in Project Zomboid.';
const TWO_SECRETS_TEXT = 'The launcher code is not the server password: type the code into the launcher, and the password into Project Zomboid only when joining by hand.';
// P9F13: what the big code is for, and what it is not.
const LAUNCHER_CODE_IS_NOT = 'Click the code to copy it. It is not a password, and not something to send with the file.';
const SEND_LABEL = 'Send the link to your opponent (or the saved launcher), never in the same message as the code.';
// P9F18: the launcher code is an option of the start, off by default. Without it the invitation
// carries no `launcher_code`: no big code, and one sentence instead of the warnings about it.
const LAUNCHER_CHECK_HELP = 'Guards against a file replaced on the way: your guest will have to type a code you read aloud. Unticked, the launcher asks nothing.';
const SEND_LABEL_DIRECT = 'Send the link to your opponent (or the saved launcher): they run it, and it asks nothing.';
const LAUNCHER_FILE_WARNING = 'This file contains the server password: send it through a private channel, and delete it after the game.';
const sendZone = (inv, canSave, id) => `<p class="hint">${esc(inv.launcher_code ? SEND_LABEL : SEND_LABEL_DIRECT)}</p>
            ${!inv.launcher_code && (inv.link || canSave) ? `<p class="notice" id="${id}">${esc(LAUNCHER_FILE_WARNING)}</p>` : ''}`;

// Tout vient de `invite` : le service décide de ce qui existe et le dit en anglais.
// Readiness, presence and host decisions come from the service start projection.
const START_WARNING = 'Once a player connects, their world runs and can injure them before countdown.';
function startSide(side) {
  const start = S.start || {};
  const who = (S.players || {})[side];
  const explicit = (start.explicit_ready || {})[side] ? 'ready' : 'not ready';
  const implicit = (start.implicit_ready || {})[side] ? 'yes' : 'no';
  const connected = (start.connected || {})[side] ? 'yes' : 'no';
  return `<p class="hint" id="start-side-${side}">${side}${who ? ` — ${esc(who)}` : ''}: explicit readiness: ${explicit}; approved implicit readiness: ${implicit}; connected: ${connected}</p>`;
}

function startCause(cause) {
  if (cause.cause === 'legacy_bypass') return `Legacy/manual bypass (side ${cause.side})`;
  if (cause.cause === 'timeout_continuation') {
    return `Timeout continuation (${cause.phase}; missing: ${(cause.missing || []).join(', ') || 'none'})`;
  }
  return `${cause.cause}${cause.side ? ` (side ${cause.side})` : ''}`;
}

function startNotice() {
  const start = S.start || {};
  const phase = start.phase || 'idle';
  const sides = ['A', 'B'];
  const missingReady = missingStartReadiness(start);
  const missingConnections = sides.filter(side => !(start.connected || {})[side]);
  const pending = start.pending_decision;
  const waiting = phase === 'readiness' || phase === 'arrival';
  const decision = startDecision();
  const parts = [
    `<p class="notice" id="start-warning">${START_WARNING}</p>`,
    `<p class="hint" id="start-phase">Start phase: ${esc(phase)}; Common go: ${start.go ? 'issued' : 'waiting'}</p>`,
  ];
  if (!(S.config && S.config.mode === 'referee')) parts.push(...sides.map(startSide));
  parts.push(`<p class="hint">Missing readiness: ${esc(missingReady.join(', ') || 'none')}; Missing connections: ${esc(missingConnections.join(', ') || 'none')}</p>`);
  if (waiting && start.deadline_expired) {
    const missing = (phase === 'arrival' ? missingConnections : missingReady).join(', ') || 'none';
    parts.push(`<p class="hint" id="start-waiting">Still waiting: ${esc(phase)}; missing ${phase === 'arrival' ? 'connections' : 'readiness'}: ${esc(missing)}</p>`);
  } else if (Number.isFinite(start.remaining_s)) {
    parts.push(`<p class="hint" id="start-remaining">Remaining: ${esc(start.remaining_s)} s (service)</p>`);
  }
  if (decision && decision.kind === 'bypass') {
    parts.push(`<p class="err" id="start-bypass">Legacy/manual bypass: ${esc(pending.side)}; host decision required</p>`);
  }
  if (start.degraded) {
    parts.push(`<div class="notice" id="start-degraded">Degraded start<ul>${(start.degraded_causes || []).map(cause => `<li>${esc(startCause(cause))}</li>`).join('')}</ul></div>`);
  }
  if (waiting) {
    if (decision) parts.push(`<p class="hint" id="start-decision-label">${esc(decision.label)}</p>`);
    parts.push(`<div class="actions" id="start-decision">${decision ? '<button class="ghost" data-action="continue-start" aria-describedby="start-decision-label">Continue in degraded mode</button>' : ''}<button class="danger" data-action="cancel">Cancel start</button></div>`);
  }
  return parts.join('');
}

// P9F22: in-game announcements float above the character, sent through the mod. When a side
// cannot show them (`channel: chat`), they only reach the game chat through `servermsg`, which
// nobody reads during a duel: the lobby says so instead of pretending they are visible.
const ANNOUNCE_WHY = {
  no_hud_caps: 'its mod cannot relay them',
  no_hud_api: 'its game cannot show floating text',
  no_reply: 'its game does not answer',
};
function announceNotice(view) {
  const chat = ['A', 'B'].filter((side) => view[side] && view[side].channel === 'chat');
  if (!chat.length) return '';
  const why = (side) => `${side} (${ANNOUNCE_WHY[view[side].reason] || view[side].reason || 'chat only'})`;
  return `<p class="err" id="announce-chat">In-game announcements on side ${esc(chat.map(why).join(', '))}
      only go to the chat: nothing shows on screen, the player has to open the chat to read them.</p>`;
}

// One primary action submits local readiness; only the service can authorize launch.
const DUEL_STARTING = 'Common go issued. Waiting for both players to connect and start checks to pass.';

// Keep readiness decisions with the primary action so invitation rendering includes both.
function missingStartReadiness(start) {
  return ['A', 'B'].filter(side => !(start.explicit_ready || {})[side]
    && !((start.implicit_ready || {})[side] && (start.connected || {})[side]));
}

// Approval and forcing are separate decisions. Recheck the latest state at click time too.
function startDecision() {
  const start = S.start || {};
  if (S.phase !== 'lobby' || start.phase !== 'readiness' || start.go) return null;
  const pending = start.pending_decision;
  if (pending) {
    return pending.cause === 'legacy_bypass'
      ? { kind: 'bypass', label: `Approve bypass for side ${pending.side}` } : null;
  }
  return start.deadline_expired && missingStartReadiness(start).length
    ? { kind: 'force', label: 'Force readiness' } : null;
}

function primaryAction() {
  const start = S.start || {};
  if (S.local_launch?.error) {
    const retry = S.local_launch.retryable;
    return { label: retry ? 'Retry launch' : 'Launch failed', disabled: !retry,
      why: S.local_launch.error, id: 'local-launch-error' };
  }
  if (start.go) return { label: 'Starting the game', disabled: true, why: DUEL_STARTING, id: 'duel-starting' };
  if ((start.explicit_ready || {}).A) {
    const pending = start.pending_decision;
    const why = pending && pending.cause === 'legacy_bypass'
      ? 'Your readiness is recorded. A host decision is required before launch.'
      : startDecision()?.kind === 'force'
        ? 'Your readiness is recorded. You can keep waiting or use Continue in degraded mode below to force readiness.'
        : 'Your readiness is recorded. Waiting for the other side to be ready.';
    return { label: 'Waiting for opponent readiness', disabled: true, why, id: 'readiness-wait' };
  }
  return { label: 'Ready', disabled: false, why: '', id: '' };
}

// P9F13: three zones, in the order they are used: what you do now, what you read aloud, what you
// send. The invitation token (`inv.code`) is not shown any more: it looked like the launcher code.
function inviteCard() {
  if (S.config && S.config.mode === 'referee') return refereeCard();
  const inv = S.invite || {};
  const real = S.mode === 'real';
  const canSave = real && inv.address && !inv.launcher_refused;
  const act = primaryAction();
  return `
    <section class="card">
      <h2>Invitation</h2>
      <div class="zone now" id="zone-now">
        <button class="primary wide" data-action="open-game" ${act.disabled ? 'disabled' : ''}>${esc(act.label)}</button>
        ${act.why ? `<p class="hint" id="${act.id}">${esc(act.why)}</p>` : ''}
        ${S.mode === 'mock' ? '<div class="actions"><button class="ghost" data-action="simulate">Simuler l\'adversaire</button></div>' : ''}
      </div>
      ${inv.scope_text ? `<p class="${inv.needs_address ? 'err' : 'notice'}">${esc(inv.scope_text)}</p>` : ''}
      ${inv.share_text ? `<p class="err">${esc(inv.share_text)}</p>` : ''}
      ${inv.launcher_refused ? `<p class="err">${esc(inv.launcher_refused)}</p>` : ''}
      <div class="invite">
        <div class="invite-body">
          ${inv.launcher_code ? `<div class="secret zone say" id="launcher-code">
            <p class="hint">${esc(LAUNCHER_CODE_LABEL)}</p>
            <div class="big-code" title="Click to copy" data-action="copy-code"><b>${esc(inv.launcher_code)}</b></div>
            <p class="hint">${esc(inv.launcher_code_text)}</p>
            <p class="hint">${esc(LAUNCHER_CODE_IS_NOT)}</p>
          </div>` : ''}
          <div class="zone send" id="zone-send">
            ${sendZone(inv, canSave, 'launcher-file-warning')}
            ${inv.link ? `<div class="line link">${esc(inv.link)}</div>` : ''}
            <div class="actions">
              ${inv.link ? '<button class="ghost" data-action="copy-link">Copy link</button>' : ''}
              ${canSave ? '<button class="ghost" data-action="save-launcher">Save launcher</button>' : ''}
            </div>
            ${inv.qr_text ? `<details class="qr-fold" id="qr-fold" ${qrOpen ? 'open' : ''}>
              <summary>Show the QR code (phone)</summary>
              <div class="qr" id="qr"></div>
            </details>` : ''}
          </div>
          ${inv.needs_address ? '' : `<div class="secret" id="server-password">
            <p class="hint">${esc(SERVER_PASSWORD_LABEL)}</p>
            <div class="line">${esc(inv.ip)}:${inv.port}</div>
            <div class="line">server password: ${esc(inv.password)}</div>
          </div>`}
          ${inv.launcher_code && !inv.needs_address ? `<p class="notice">${esc(TWO_SECRETS_TEXT)}</p>` : ''}
          ${real ? `<p class="hint" style="margin-top:10px">Ton accès, à garder pour toi : ${esc(S.config.host_address)}, mot de passe <b>${esc(S.config.host_password)}</b></p>` : ''}
          <p class="hint" style="margin-top:10px">Adversaire : ${S.players.B ? esc(S.players.B) : 'en attente…'}</p>
        </div>
      </div>
      ${real ? `<label class="field address"><span>Public address, for a guest outside your network</span>
        <input id="f-address" value="${esc(addressDraft)}" maxlength="253" placeholder="IP address or host name">
      </label>
      <div class="actions"><button class="ghost" data-action="set-address">Use this address</button></div>
      ${portsBlock()}` : ''}
      ${inv.rematch_note ? `<p class="hint">${esc(inv.rematch_note)}</p>` : ''}
      ${playedTable()}
    </section>`;
}

// P9F31: the identity of the running binary (`master-53068e1`, a tag, or `dev` from the sources),
// at the foot of the lobby: over the phone, the host reads it out. Same text as `--version`.
function buildFoot(build) {
  const id = build && build.id;
  if (!id) return '';
  return `<p class="hint build" id="build-id" title="${esc(build.sha || '')}">version ${esc(id)}</p>`;
}

function renderLive() {
  const phase = S.phase;
  let body = '';

  if (phase === 'running' || phase === 'countdown') {
    body = `
      <section class="card">
        <div class="clock">${mmss(S.clock.remaining_s)}</div>
        <div class="scorebar">
          <div class="side"><div class="n">${S.score.A}</div><div class="who">${esc(S.players.A || 'A')}</div></div>
          <div class="vs">VS</div>
          <div class="side"><div class="n">${S.score.B}</div><div class="who">${esc(S.players.B || 'B')}</div></div>
        </div>
        ${playedTable()}
        <div class="actions">${phase === 'running' ? '<button class="danger" data-action="cancel">Arrêter le match</button>' : ''}</div>
      </section>`;
    if (phase === 'countdown') {
      const missing = ['A', 'B'].filter(side => !S.players[side]);
      const message = missing.length ? `Waiting for side ${missing.join(' and ')}` : 'The duel is starting';
      body = `<section class="card">${missing.length ? '' : `<div class="countdown">${S.clock.countdown ?? 3}</div>`}
        <p class="hint" style="text-align:center">${message}</p>${playedTable()}
        <div class="actions"><button class="danger" data-action="cancel">Cancel start</button></div></section>`;
    }
    if (S.events.length) {
      body += `<section class="card"><h2>Fil du match</h2>
        ${feedList()}
      </section>`;
    }
    return shell(body + `<section class="card">${serverChips()}</section>`);
  }

  if (phase === 'lobby') {
    body = inviteCard();
    shell(`<section class="card"><h2>Lancement</h2>${stepsList()}${startNotice()}${announceNotice((S.capabilities && S.capabilities.announce) || {})}</section>` + body +
      `<section class="card"><div class="actions"><button class="danger" data-action="cancel">Annuler le duel</button></div>${buildFoot(S.build)}</section>`);
    renderQr();
    return;
  }

  // preflight / starting / contract / stopping
  shell(`
    <section class="card">
      <h2>${esc(S.phase_label || phase)}</h2>
      <p class="sub">Chaque étape est vérifiée. Si ça bloque, tu vois où.</p>
      ${stepsList()}
      ${serverChips()}
      <div class="actions"><button class="danger" data-action="cancel">Annuler</button></div>
    </section>`);
}

// P9F14: referee mode. This computer hosts and referees: no game opens here, there is no
// "open the game" button, and each side gets its own complete invitation — its own ports to
// forward included (review P9F14 A2): A's scope text names A's ports, never B's.
const REFEREE_WAIT = 'Nobody plays on this computer: both guests submit readiness through their own launchers and wait for the common go. Countdown requires both connections and successful start checks.';
function refereeSide(inv, side) {
  const real = S.mode === 'real';
  const canSave = real && inv.address && !inv.launcher_refused;
  const fold = `qr-fold-${side}`;
  return `<div class="invite side-invite" id="invite-${side}">
      <div class="invite-body">
        <h2>Player ${side}</h2>
        ${inv.scope_text ? `<p class="${inv.needs_address ? 'err' : 'notice'}" id="scope-${side}">${esc(inv.scope_text)}</p>` : ''}
        ${inv.share_text ? `<p class="err">${esc(inv.share_text)}</p>` : ''}
        ${inv.launcher_refused ? `<p class="err">${esc(inv.launcher_refused)}</p>` : ''}
        ${inv.launcher_code ? `<div class="secret zone say" id="launcher-code-${side}">
          <p class="hint">${esc(LAUNCHER_CODE_LABEL)}</p>
          <div class="big-code" title="Click to copy" data-action="copy-code" data-side="${side}"><b>${esc(inv.launcher_code)}</b></div>
          <p class="hint">${esc(inv.launcher_code_text)}</p>
          <p class="hint">${esc(LAUNCHER_CODE_IS_NOT)}</p>
        </div>` : ''}
        <div class="zone send" id="zone-send-${side}">
          ${sendZone(inv, canSave, `launcher-file-warning-${side}`)}
          ${inv.link ? `<div class="line link">${esc(inv.link)}</div>` : ''}
          <div class="actions">
            ${inv.link ? `<button class="ghost" data-action="copy-link" data-side="${side}">Copy link</button>` : ''}
            ${canSave ? `<button class="ghost" data-action="save-launcher" data-side="${side}">Save launcher</button>` : ''}
          </div>
          ${inv.qr_text ? `<details class="qr-fold" id="${fold}" ${qrOpenSides[fold] ? 'open' : ''}>
            <summary>Show the QR code (phone)</summary>
            <div class="qr" id="qr-${side}"></div>
          </details>` : ''}
        </div>
        ${inv.needs_address ? '' : `<div class="secret" id="server-password-${side}">
          <p class="hint">${esc(SERVER_PASSWORD_LABEL)}</p>
          <div class="line">${esc(inv.ip)}:${inv.port}</div>
          <div class="line">server password: ${esc(inv.password)}</div>
        </div>`}
        ${startSide(side)}
      </div>
    </div>`;
}

function refereeCard() {
  const inv = S.invite || {};
  const real = S.mode === 'real';
  const ports = real ? portsBlock() : '';
  const table = playedTable();
  return `
    <section class="card">
      <h2>Two invitations</h2>
      <div class="zone now" id="zone-now">
        <p class="notice" id="referee-wait">${esc(REFEREE_WAIT)}</p>
        ${S.mode === 'mock' ? '<div class="actions"><button class="ghost" data-action="simulate">Simulate a guest</button></div>' : ''}
      </div>
      ${inv.launcher_code || (inv.A || {}).launcher_code ? `<p class="notice" id="two-secrets">${esc(TWO_SECRETS_TEXT)}</p>` : ''}
      <div class="grid two">
        ${refereeSide(inv.A || {}, 'A')}
        ${refereeSide(inv, 'B')}
      </div>
      ${real ? `<label class="field address"><span>Public address, for guests outside your network</span>
        <input id="f-address" value="${esc(addressDraft)}" maxlength="253" placeholder="IP address or host name">
      </label>
      <div class="actions"><button class="ghost" data-action="set-address">Use this address</button></div>
      ${ports}` : ''}
      ${inv.rematch_note ? `<p class="hint">${esc(inv.rematch_note)}</p>` : ''}
      ${table}
    </section>`;
}

// The service decides who won (`result`): a player who dies loses, even ahead on kills. The page
// only falls back on the score when no result came (simulated mode).
const sideName = (state, side) => (state.players && state.players[side]) || `Player ${side}`;
const OUTCOME_WHY = {
  death: (state, loser) => `${sideName(state, loser)} died: sudden death.`,
  forfeit: (state, loser) => `${sideName(state, loser)} left the game for too long.`,
  win: () => 'Time is up: best score.',
  draw: () => 'Time is up: same score.',
  invalidated: () => 'This match does not count.',
};
function matchVerdict(state) {
  const result = state.result;
  const score = state.score || { A: 0, B: 0 };
  if (!result) {
    if (score.A === score.B) return { title: 'Draw', why: '', winner: null };
    const side = score.A > score.B ? 'A' : 'B';
    return { title: `${sideName(state, side)} wins`, why: '', winner: side };
  }
  const winner = result.winner === 'A' || result.winner === 'B' ? result.winner : null;
  const loser = winner === 'A' ? 'B' : 'A';
  const why = OUTCOME_WHY[result.outcome];
  const title = winner ? `${sideName(state, winner)} wins`
    : result.outcome === 'invalidated' ? 'No winner' : 'Draw';
  return { title, why: why ? why(state, loser) : '', winner, detail: result.reason || '' };
}

// The feed says what happened with the players' names. The service sends the fact (`what`); a
// fact this page does not know keeps the service's own text.
const FEED_COMMANDS = {
  spawn_pop: (n, who) => `${n} zombie${n > 1 ? 's' : ''} sent to ${who}`,
  probe_spawn: (n, who) => `A first zombie shows up near ${who}`,
  spawn_sprinter: (n, who) => `${n} sprinter${n > 1 ? 's' : ''} sent to ${who}`,
  horde_area: (n, who) => `A horde is heading for ${who}`,
  noise: (n, who) => `A loud noise near ${who}`,
  weather_rain: (n, who) => `Rain is falling on ${who}`,
  supply_drop: (n, who) => `Medical supplies requested for ${who}`,
};
const FEED_EVENTS = {
  zombie_kill: (who) => `${who} killed a zombie`,
  damage_taken: (who) => `${who} got hurt`,
  player_death: (who) => `${who} died`,
  craft: (who) => `${who} crafted something`,
  explosion: (who) => `${who} set off an explosion`,
};
function feedText(e, state) {
  const what = e.what || {};
  const command = FEED_COMMANDS[what.command];
  if (command) return command(what.n || 1, sideName(state, what.to));
  const event = FEED_EVENTS[what.event];
  if (event) return event(sideName(state, what.by));
  return e.text;
}
const feedList = () => `<ul class="feed">${S.events.slice().reverse().map((e) =>
  `<li><span class="t">${e.t}</span>${esc(feedText(e, S))}</li>`).join('')}</ul>`;

function renderOver() {
  const a = S.score.A, b = S.score.B;
  const verdict = matchVerdict(S);
  const won = (side) => (verdict.winner === side ? ' winner' : '');
  shell(`
    <section class="card">
      <h2 id="verdict">${esc(verdict.title)}</h2>
      ${verdict.why ? `<p class="notice" id="verdict-why">${esc(verdict.why)}</p>` : ''}
      <p class="sub">${esc(S.config.preset_label || '')} · ${durLabel(S.config.duration_s || 0)}</p>
      <div class="scorebar">
        <div class="side${won('A')}"><div class="n">${a}</div><div class="who">${esc(sideName(S, 'A'))}</div></div>
        <div class="vs">VS</div>
        <div class="side${won('B')}"><div class="n">${b}</div><div class="who">${esc(sideName(S, 'B'))}</div></div>
      </div>
      ${verdict.detail ? `<details class="fold" id="fold-note" ${foldOpen['fold-note'] ? 'open' : ''}><summary>Referee's note</summary><p class="hint">${esc(verdict.detail)}</p></details>` : ''}
      ${playedTable()}
      <div class="actions">
        <button class="primary" data-action="rematch">Revanche</button>
        <button class="ghost" data-action="config">Nouveau duel</button>
      </div>
    </section>
    <section class="card"><h2>Fil du match</h2>
      ${feedList()}
    </section>`);
}

// Hors d'`idle`, `/api/setup` ne remesure plus : seul un nouveau départ repasse le préflight.
function renderError() {
  shell(`<section class="card"><h2>Erreur</h2>
    <div class="err">${esc(S.error || 'erreur inconnue')}</div>
    <div class="actions">
      <button class="primary" data-action="rematch">Try again</button>
      <button class="ghost" data-action="config">Nouveau duel</button>
    </div>
  </section>`);
}

// Écran de fin : il attend que le service ne réponde plus pour dire qu'il est arrêté.
function renderQuit() {
  const why = idleStopped
    ? 'Nobody was watching it, so it closed by itself. '
    : '';
  shell(stopped
    ? `<section class="card"><h2>PZ Duel has stopped</h2>
        <p class="sub">${why}You can close this tab. Start PZ Duel again for a new duel.</p>
      </section>`
    : `<section class="card"><h2>Shutting down</h2>
        <p class="sub">PZ Duel is stopping the servers. This can take a moment.</p>
      </section>`);
}

// Le QR porte `invite.qr_text` tel quel : l'UI ne fabrique aucun lien.
function renderQr() {
  const inv = S.invite || {};
  // P9F14: a referee lobby folds one QR per side.
  qrInto($('#qr-A'), (inv.A || {}).qr_text);
  qrInto($('#qr-B'), inv.qr_text);
  const text = (S.invite || {}).qr_text;
  qrInto($('#qr'), text);
}

function qrInto(box, text) {
  if (!box || !text || box.dataset.text === text) return;
  box.dataset.text = text;
  try {
    const qr = qrcode(0, 'M');
    qr.addData(text);
    qr.make();
    box.innerHTML = qr.createSvgTag({ cellSize: 4, margin: 0 });
  } catch (e) {
    box.innerHTML = '<div class="hint" style="color:#333">QR code unavailable</div>';
  }
}

function renderLogs() {
  if (streaming) return;
  const box = $('#logs');
  if (!box || !S) return;
  box.innerHTML = (S.logs || []).slice().reverse()
    .map((l) => `<div class="logline ${l.level}"><span class="lt">${l.t}</span>${esc(l.msg)}</div>`)
    .join('');
  $('#logcount').textContent = String((S.logs || []).length);
}

function launchButton() {
  return `<button class="primary" data-action="start" ${canLaunch(setup) && settingsReady() ? '' : 'disabled'}>Launch duel</button>`;
}

// Streamer mode builds a separate view. Never render private markup behind a blur.
function setStreaming(on, persist = true) {
  streaming = on;
  if (persist) {
    try { localStorage.setItem(STREAM_KEY, on ? 'on' : 'off'); } catch {}
  }
  $('#stream').setAttribute('aria-pressed', String(on));
  $('#stream').textContent = on ? 'Streamer mode ON' : 'Streamer mode';
  $('#logsbox').hidden = on;
  $('#logsbox').classList.add('collapsed');
  $('#logs').textContent = '';
  $('#logcount').textContent = '0';
  $('#toast')?.remove();
  // Clear the private view even if the next render fails.
  app.textContent = '';
  shown = null;
  qrOpen = false;
  qrOpenSides.A = qrOpenSides.B = false;
  render();
}

const STREAM_PHASES = {
  idle: 'Standby', preflight: 'Checking setup', starting: 'Starting servers',
  contract: 'Checking both worlds', lobby: 'Lobby', countdown: 'Countdown',
  running: 'Live duel', over: 'Final score', stopping: 'Stopping', error: 'Start failed',
};
const SIDES = ['A', 'B'];
const known = (value, choices) => choices.includes(value) ? value : null;
const metric = value => Number.isFinite(value) ? value : null;

function streamFeed() {
  const items = [];
  for (const {what} of (S.events || []).slice().reverse()) {
    if (!what) continue;
    const event = known(what.event, Object.keys(FEED_EVENTS));
    const command = known(what.command, Object.keys(FEED_COMMANDS));
    if (event && SIDES.includes(what.by)) items.push(FEED_EVENTS[event](`Player ${what.by}`));
    if (command && SIDES.includes(what.to)) {
      items.push(FEED_COMMANDS[command](metric(what.n) ?? 1, `Player ${what.to}`));
    }
  }
  return items.length ? `<ul class="feed">${items.slice(0, 5).map(text => `<li>${esc(text)}</li>`).join('')}</ul>` : '';
}

function streamLobby() {
  const start = S.start || {};
  const referee = S.config?.mode === 'referee';
  const player = side => {
    const inv = side === 'A' ? S.invite?.A : S.invite;
    const ready = start.explicit_ready?.[side] || start.implicit_ready?.[side];
    const status = start.connected?.[side] ? 'Connected' : ready ? 'Ready' : 'Waiting';
    let controls = '';
    if (side === 'A' && !referee) {
      const action = primaryAction();
      controls = `<button class="primary" data-action="open-game" ${action.disabled ? 'disabled' : ''}>${action.label}</button>`;
    } else if (S.mode === 'mock') {
      controls = '<button data-action="simulate">Simulate join</button>';
    } else if (inv?.link) {
      controls = `<button data-action="copy-link" data-side="${side}">Copy private link</button>`;
      if (inv.launcher_code) controls += `<button data-action="copy-code" data-side="${side}">Copy verification code</button>`;
    } else {
      controls = '<span class="hint">Check invitation off stream.</span>';
    }
    return `<div class="stream-player"><h2>Player ${side}</h2><strong>${status}</strong><div class="actions">${controls}</div></div>`;
  };
  const decision = startDecision();
  const approval = decision?.kind === 'bypass' && SIDES.includes(start.pending_decision.side);
  const force = decision?.kind === 'force';
  const label = approval ? decision.label : `Force readiness for ${missingStartReadiness(start).join(' and ')}`;
  return `<div class="grid two">${SIDES.map(player).join('')}</div>
    <p class="hint">Send invitations privately. Share verification codes separately.</p>
    <p class="notice">${START_WARNING}</p>
    ${start.deadline_expired ? '<p>Still waiting. Players can still join.</p>' : ''}
    ${force || approval ? `<button data-action="continue-start">${label}</button>` : ''}`;
}

function renderStream() {
  if (!S) return;
  const phase = known(S.phase, Object.keys(STREAM_PHASES));
  const score = {A: metric(S.score?.A) ?? 0, B: metric(S.score?.B) ?? 0};
  const result = S.result && {
    winner: known(S.result.winner, SIDES),
    outcome: known(S.result.outcome, Object.keys(OUTCOME_WHY)),
  };
  const verdict = phase === 'over' ? matchVerdict({result, score}) : null;
  const side = id => `<div class="side ${verdict?.winner === id ? 'winner' : ''}">
    <div class="who">Player ${id}</div><div class="n">${score[id]}</div></div>`;
  let body = '';
  if (phase === 'running' || phase === 'over') {
    const center = verdict ? 'Final' : mmss(metric(S.clock?.remaining_s));
    body = `<div class="scorebar">${side('A')}<div class="clock">${center}</div>${side('B')}</div>
      ${verdict ? `<p class="sub">${verdict.why}</p>` : ''}${streamFeed()}`;
  } else if (phase === 'countdown') {
    const missing = SIDES.filter(id => !S.players?.[id]);
    body = missing.length ? `Waiting for side ${missing.join(' and ')}`
      : `<div class="countdown">${metric(S.clock?.countdown) ?? 3}</div>`;
  } else if (phase === 'lobby') {
    body = streamLobby();
  } else if (phase === 'idle' || phase === 'error') {
    body = view === 'config' && draft && phase === 'idle'
      ? `<p>Ready to use your prepared settings. Check the world reset option off stream before launching.</p>${launchButton()}`
      : '<p>Pause capture and turn off streamer mode to review setup or configure a duel.</p>';
  }
  const cancel = phase && !SETTLED_PHASES.includes(phase) && phase !== 'stopping';
  shell(`<section class="card stream-view">
    <h2>${verdict?.title || STREAM_PHASES[phase] || 'Waiting'}</h2>
    ${body}
    ${cancel ? '<div class="actions"><button class="danger" data-action="cancel">Cancel duel</button></div>' : ''}
    </section>
    <p class="hint">Streamer mode covers this page only. Keep the desktop, clipboard, launcher and game menus out of capture.</p>`);
}

// No free text, raw objects, paths, identifiers or timestamps from the service.
// A new state field must be explicitly classified before it can enter the file.
function diagnosticReport(state, checks) {
  const start = state.start || {};
  const caps = state.capabilities || {};
  const build = state.build?.id;
  const version = /^(dev|local|master-[0-9a-f]{7}|v\d+\.\d+\.\d+(?:-(?:alpha|beta|rc)\.\d+)?)$/;
  const statuses = ['ok', 'ko', 'insufficient', 'unknown'];
  const sideReport = id => {
    const ports = id === 'A' ? state.ports_opening?.A : state.ports_opening;
    const invitation = id === 'A' ? state.invite?.A : state.invite;
    return {
      server: known(state.servers?.[id], ['down', 'starting', 'up', 'suspect', 'restarting', 'stopping']),
      connected: Boolean(state.players?.[id]),
      ready: Boolean(start.explicit_ready?.[id] || start.implicit_ready?.[id]),
      score: metric(state.score?.[id]),
      spawn: known(caps.spawn?.[id], statuses),
      announcements: known(caps.announce?.[id]?.channel, ['hud', 'chat']),
      invitation: invitation ? {
        link_available: Boolean(invitation.link),
        needs_address: Boolean(invitation.needs_address),
        launcher_refused: Boolean(invitation.launcher_refused),
      } : null,
      port_mapping: known(ports?.status, ['idle', 'in_progress', 'mapped', 'refused', 'no_gateway', 'invalid_config']),
      mapping_expired: Boolean(ports?.expired),
    };
  };
  return {
    schema: 'pz-duel-diagnostics-v1',
    build: typeof build === 'string' && version.test(build) ? build : null,
    recent_state: Boolean(lastSeen && Date.now() - lastSeen < 10000),
    streamer_mode: streaming,
    mode: known(state.mode, ['mock', 'real']),
    role: known(state.config?.mode, ['host', 'referee']),
    preset: known(state.config?.preset, ['demo', 'duel_rapide', 'pression', 'hardcore']),
    phase: known(state.phase, Object.keys(STREAM_PHASES)),
    setup: checks?.measured ? {
      ok: checks.ok === true,
      defects: ['pz', 'port', 'ram', 'mod', 'ini', 'table'].filter(kind =>
        checks.defects?.some(defect => defect.kind === kind)),
    } : null,
    steps: Object.fromEntries(['preflight', 'serverA', 'serverB', 'contract', 'lobby'].map(id =>
      [id, known(state.steps?.find(step => step.id === id)?.state, ['pending', 'running', 'ok', 'error'])])),
    start: {
      phase: known(start.phase, ['idle', 'readiness', 'arrival', 'complete', 'terminated']),
      issued: Boolean(start.go),
      expired: Boolean(start.deadline_expired),
      degraded: Boolean(start.degraded),
      pending: Boolean(start.pending_decision),
      local_launch_failed: Boolean(state.local_launch?.error),
    },
    sides: {A: sideReport('A'), B: sideReport('B')},
    remaining_s: metric(state.clock?.remaining_s),
    drift_s: metric(state.clock?.drift_s),
    attribution: known(caps.attribution, statuses),
    error: Boolean(state.error),
    warnings_in_recent_logs: state.logs?.filter(entry => entry.level === 'warn').length ?? 0,
    result: state.result ? {
      outcome: known(state.result.outcome, Object.keys(OUTCOME_WHY)),
      winner: known(state.result.winner, SIDES),
    } : null,
  };
}

function exportDiagnostics() {
  const report = diagnosticReport(S || {}, setup);
  const contents = JSON.stringify(report, null, 2) + '\n';
  const url = URL.createObjectURL(new Blob([contents], {type: 'application/json'}));
  try {
    const link = document.createElement('a');
    link.href = url;
    link.download = 'pz-duel-diagnostics.json';
    link.click();
  } finally {
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  }
  toast('Diagnostic download requested. Nothing was sent.', false, true);
}

// ---------------------------------------------------------------- actions
// A click anywhere is enough to stay: it makes an `/api/state` call, the service's heartbeat.
document.addEventListener('click', () => {
  if (!quitting && $('#idle-warning')) poll();
}, true);

document.addEventListener('click', async (ev) => {
  const btn = ev.target.closest('[data-action]');
  if (!btn) return;
  const a = btn.dataset.action;

  if (a === 'export-diagnostics') {
    try { exportDiagnostics(); }
    catch { toast('Could not export diagnostics', true, true); }
    return;
  }
  if (a === 'stream') {
    if (streaming && !window.confirm('Show private information on this page? Hide your capture first.')) return;
    setStreaming(!streaming);
    return;
  }
  if (a === 'config') {
    view = 'config';
    draft = draft || newDraft();
    render();
    return refreshSetup();
  }
  if (a === 'back') { view = 'auto'; return render(); }
  if (a === 'logs') { $('#logsbox').classList.toggle('collapsed'); return; }
  if (a === 'quit') { return quit(); }
  if (a === 'retry') { return refreshSetup(); }
  if (a === 'retry-settings') { await loadCatalog(draft.preset); return render(); }
  if (a === 'install-mod') { return setupAction('/api/setup/install-mod', {}); }
  if (a === 'choose-folder') { return setupAction('/api/setup/pz-dir', { folder: folderDraft }); }
  // P9F14: a referee lobby names the side of each button.
  const invNow = (S && S.invite) || {};
  const sideInvite = btn.dataset.side === 'A' ? (invNow.A || {}) : invNow;
  if (a === 'copy-link' && btn.dataset.side) { return copy(sideInvite.link); }
  if (a === 'copy-code' && btn.dataset.side) { return copy(sideInvite.launcher_code); }
  if (a === 'save-launcher' && btn.dataset.side) { return saveLauncher(btn.dataset.side); }
  if (a === 'copy-link') { return copy(S.invite.link); }
  if (a === 'copy-code') { return copy(S.invite.launcher_code); }
  if (a === 'save-launcher') { return saveLauncher(); }
  if (a === 'open-ports') { return answered(await api('/api/ports/open', {})); }
  if (a === 'set-address') { return answered(await api('/api/invite/address', { address: addressDraft })); }
  if (a === 'start') {
    if (!canLaunch(setup) || !settingsReady()) return;
    try { localStorage.setItem('pzduel.pseudo', draft.pseudo); } catch {}
    view = 'auto';
    const start = { preset: draft.preset };
    if (catalog) start.settings = draft.settings;
    const out = await act('start', {
      ...start,
      pseudo: draft.pseudo,
      password: draft.password,
      mode: draft.mode,
      launcher_check: draft.launcherCheck === true,
    });
    // A refusal names the faulty setting: the panel stays open, values kept, to fix it.
    if (!out.ok) { view = 'config'; render(); }
    return out;
  }
  if (a === 'settings-defaults' && settingsReady()) { draft.settings = catalogDefaults(); return renderConfig(); }
  if (a === 'rematch') { view = 'auto'; return act('rematch'); }
  const lobby = S.start?.lobby_id ? { lobby_id: S.start.lobby_id } : {};
  if (a === 'cancel') { return act('cancel', lobby); }
  if (a === 'simulate') { return act('simulate_join', lobby); }
  if (a === 'open-game') { return act('ready', lobby); }
  if (a === 'continue-start' && !btn.disabled && startDecision()) {
    const decision = S.start.pending_decision ||
      { cause: 'timeout_continuation', missing: missingStartReadiness(S.start) };
    btn.disabled = true;
    try { return await act('continue_start', { ...lobby, decision }); }
    finally { btn.disabled = false; }
  }
});

// The QR fold keeps the host's choice: `shell` rewrites the card at each change (P9F13).
document.addEventListener('toggle', (ev) => {
  if (ev.target.id === 'qr-fold') qrOpen = ev.target.open;
  if (ev.target.id.startsWith('qr-fold-')) qrOpenSides[ev.target.id] = ev.target.open;
  if (ev.target.classList.contains('fold') && ev.target.id) foldOpen[ev.target.id] = ev.target.open;
}, true);

// Délégué : `shell` remplace ces champs, et leur saisie doit survivre à `poll`.
document.addEventListener('input', (ev) => {
  if (ev.target.id === 'f-folder') folderDraft = ev.target.value;
  if (ev.target.id === 'f-address') addressDraft = ev.target.value;
  // Typed by the host: no longer a proposal, even if equal to the reported address (P9F2).
  if (ev.target.id === 'f-address') portsProposed = null;
});

$('#logstoggle').addEventListener('click', () => $('#logsbox').classList.toggle('collapsed'));

// ---------------------------------------------------------------- boot
(async function boot() {
  // Restore before the first state read. Another tab can hide this one, never unmask it.
  try { if (localStorage.getItem(STREAM_KEY) === 'on') setStreaming(true); } catch {}
  window.addEventListener('storage', event => {
    if (event.key === STREAM_KEY && event.newValue === 'on' && !streaming) setStreaming(true, false);
  });
  try {
    const res = await api('/api/presets');
    presets = res.presets || [];
  } catch (e) {
    presets = [];
  }
  await loadCatalog(null);
  draft = newDraft();
  await poll();
  // The warning follows the countdown while a state request is pending.
  setInterval(renderIdle, 1000);
})();
