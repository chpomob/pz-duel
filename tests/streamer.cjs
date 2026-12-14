'use strict';

const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const script = fs.readFileSync(path.join(__dirname, '../ui/app.js'), 'utf8');
const secret = 'PRIVATE-DO-NOT-SHOW';
const inv = {link: 'https://example.test/' + secret, qr_text: secret, code: secret,
  launcher_code: secret, password: secret, address: secret, launcher_code_text: secret};
const state = {
  phase: 'lobby', mode: 'real', config: {mode: 'host', host_password: secret, pseudo: secret},
  invite: {...inv, A: inv}, players: {A: secret, B: secret}, logs: [{msg: secret}],
  start: {phase: 'readiness', lobby_id: secret, explicit_ready: {}, implicit_ready: {}, connected: {}},
  steps: [{detail: secret, label: secret}], capabilities: {}, servers: {A: 'up', B: 'up'},
  score: {A: 7, B: 11}, events: [{text: secret}, {text: secret, what: {event: 'zombie_kill', by: 'B'}}],
  result: {outcome: 'death', winner: 'A', reason: secret}, error: secret, clock: {remaining_s: 67},
  ports_opening: {address: secret}, match_id: secret, phase_label: secret,
};
const writes = [], storage = new Map(), copied = [], requests = [];
let reveal = false;
function browser() {
  const elements = {}, handlers = {}, downloads = [];
  function element() {
    return {style: {}, classList: {add() {}, remove() {}}, addEventListener() {},
      setAttribute(k, v) { this[k] = v; },
      remove() { delete elements['#' + this.id]; },
      set textContent(value) { this.innerHTML = value; },
      get textContent() { return this.innerHTML; },
      set innerHTML(value) { writes.push(value); this.html = value; },
      get innerHTML() { return this.html || ''; }};
  }
  const document = {
    querySelector(id) {
      if (id === '#toast' || id === '#idle-warning' || id.startsWith('#qr')) return elements[id] || null;
      return elements[id] ??= element();
    },
    addEventListener(type, fn, capture) { if (!capture) handlers[type] = fn; },
    body: {appendChild(el) { elements['#' + el.id] = el; }},
    createElement(tag) {
      if (tag === 'a') return {click() { downloads.push(this); }};
      return element();
    },
    getElementById() { return null; },
  };
  const ctx = vm.createContext({
    document, Blob, URL: {createObjectURL: blob => blob, revokeObjectURL() {}}, window: {confirm: () => reveal, addEventListener: (key, fn) => handlers[key] = fn},
    localStorage: {getItem: key => storage.get(key), setItem: (key, value) => storage.set(key, value)},
    navigator: {clipboard: {writeText: async text => copied.push(text)}},
    fetch: async (url, opts) => {
      requests.push({url, body: opts.body});
      return {json: async () => url === '/api/state' ? state : {}};
    },
    setTimeout() {}, clearTimeout() {}, setInterval() {}, AbortController,
  });
  const click = (action, side) => handlers.click({target: {closest: () => ({dataset: {action, side}})}});
  const run = text => vm.runInContext(text, ctx);
  return {run, click, elements, handlers, document, downloads};
}

(async () => {
  const {run, click, elements, downloads} = browser();
  await run(script);
  assert(elements['#app'].innerHTML.includes(secret));
  assert(elements['#logs'].innerHTML.includes(secret));
  run("toast(S.error)");
  writes.length = 0;
  await click('stream');
  assert(elements['#logsbox'].hidden);
  assert(!elements['#logs'].innerHTML && !elements['#toast']);
  assert(elements['#app'].innerHTML.includes('Copy private link'));
  await click('copy-link', 'B');
  assert.equal(copied.pop(), inv.link);
  run("answered({ok: false, message: S.error}); renderConfig()");
  for (const phase of ['idle', 'starting', 'preflight', 'contract', 'lobby', 'countdown',
                       'running', 'over', 'stopping', 'error']) {
    state.phase = phase;
    state.config.mode = 'referee';
    run('render()');
    const page = elements['#app'].innerHTML;
    if (phase === 'lobby') {
      assert.equal(page.split('Copy private link').length - 1, 2);
      assert(!page.includes('open-game'));
    }
    if (phase === 'running') {
      assert(page.includes('01:07') && page.includes('Player B killed a zombie'));
    }
    if (phase === 'over') assert(page.includes('Player A wins'));
  }
  await click('stream');
  assert.equal(elements['#stream']['aria-pressed'], 'true');
  state.phase = 'lobby';
  const restored = browser();
  await restored.run(script);
  assert.equal(restored.elements['#stream']['aria-pressed'], 'true');
  assert(!writes.join('').includes(secret), 'A secret reached the DOM, even temporarily');
  const calls = requests.length;
  state.build = {id: 'v0.1.0-beta.1', sha: secret};
  state.steps = [{id: 'serverB', state: 'error', detail: secret}];
  state.clock.drift_s = secret;
  state.start.go = secret;
  state.local_launch = {error: secret};
  state.capabilities = {spawn: {A: 'ok', B: secret}, announce: {A: {channel: secret}}};
  run("setup = {measured: true, ok: false, defects: [{kind: 'ram', message: S.error}], values: {pz_dir: S.error}}");
  await click('export-diagnostics');
  assert.equal(requests.length, calls);
  const download = downloads.pop();
  assert.equal(download.download, 'pz-duel-diagnostics.json');
  assert.equal(download.href.type, 'application/json');
  const json = await download.href.text();
  assert(!json.includes(secret) && !json.includes('example.test'));
  const report = JSON.parse(json);
  assert.equal(report.build, 'v0.1.0-beta.1');
  assert.equal(report.steps.serverB, 'error');
  assert.equal(report.sides.A.spawn, 'ok');
  assert.equal(report.sides.B.spawn, null);
  assert.equal(report.sides.B.score, 11);
  assert.equal(report.start.issued, true);
  assert.deepEqual(report.setup.defects, ['ram']);
  assert(report.start.local_launch_failed);
  assert.equal(report.drift_s, null);
  state.build.id = secret;
  assert.equal(run('diagnosticReport(S, setup).build'), null);
  reveal = true;
  await click('stream');
  assert(elements['#app'].innerHTML.includes(secret));
  assert(!elements['#logsbox'].hidden);
  await click('export-diagnostics');
  assert(!(await downloads.pop().href.text()).includes(secret));
  assert.equal(restored.elements['#stream']['aria-pressed'], 'true');
})().catch(error => { console.error(error); process.exitCode = 1; });
