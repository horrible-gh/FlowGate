// Runs the script of the install page with a small DOM and scripted answers of the install app.
// usage: node wizard_page.cjs <install.html> <scenario>
'use strict';
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');

// ── DOM: only what the page uses ──
class Element {
  constructor(tag) {
    Object.assign(this, { tag, id: '', className: '', type: '', value: '', hidden: false, disabled: false, checked: false });
    Object.assign(this, { nodes: [], parent: null, attributes: {}, dataset: {}, style: {}, listeners: {} });
    this.classList = {
      toggle: (name, on) => {
        const names = new Set(this.className.split(' ').filter(Boolean));
        if (on) names.add(name); else names.delete(name);
        this.className = [...names].join(' ');
      },
      add: (...names) => names.forEach((name) => this.classList.toggle(name, true)),
      remove: (...names) => names.forEach((name) => this.classList.toggle(name, false)),
    };
  }
  get children() { return this.nodes.filter((node) => node instanceof Element); }
  get cells() { return this.children; }
  get value() { return this.held; }
  set value(value) { this.held = String(value); }
  get textContent() { return this.nodes.map((node) => (node instanceof Element ? node.textContent : node)).join(''); }
  set textContent(text) { this.nodes = text === '' ? [] : [String(text)]; }
  set innerHTML(html) { assert.equal(html, ''); this.nodes = []; }
  append(...nodes) { for (const node of nodes) { if (node instanceof Element) node.parent = this; this.nodes.push(node); } }
  appendChild(node) { this.append(node); }
  added(tag) { const node = new Element(tag); this.append(node); return node; }
  insertRow() { return this.added('tr'); }
  insertCell() { return this.added('td'); }
  replaceWith(node) { this.parent.nodes[this.parent.nodes.indexOf(this)] = node; node.parent = this.parent; }
  remove() { this.parent.nodes.splice(this.parent.nodes.indexOf(this), 1); }
  setAttribute(name, value) { this.attributes[name] = value; }
  outline() {
    const { tag, id, className, hidden, disabled, attributes, dataset, style } = this;
    return [tag, id, className, hidden, disabled, attributes, dataset, style,
      this.nodes.map((node) => (node instanceof Element ? node.outline() : node))];
  }
  isEqualNode(other) { return JSON.stringify(this.outline()) === JSON.stringify(other.outline()); }
  all() { return this.children.flatMap((node) => [node, ...node.all()]); }
  addEventListener(type, listener) { (this.listeners[type] ||= []).push(listener); }
  fire(type) { for (const listener of this.listeners[type] || []) listener({ target: this, preventDefault() {} }); }
  click() { if (!this.disabled) this.fire('click'); }
  focus() {}
  select() {}
}

function parse(html) {
  const root = new Element('root');
  let at = root;
  for (const [, close, tag, rest, text] of html.matchAll(/<(\/?)([a-z][a-z0-9]*)([^>]*)>|([^<]+)/g)) {
    if (text !== undefined) { if (text.trim()) at.append(text); continue; }
    if (close) { at = at.parent; continue; }
    const node = at.added(tag);
    for (const [, name, value = ''] of rest.matchAll(/([a-z-]+)(?:="([^"]*)")?/g)) {
      if (name === 'hidden' || name === 'disabled') node[name] = true;
      else if (name === 'class') node.className = value;
      else if (name === 'id' || name === 'type' || name === 'value') node[name] = value;
      else node.attributes[name] = value;
    }
    if (tag === 'option' && !at.value) at.value = node.value;
    if (!['input', 'meta'].includes(tag)) at = node;
  }
  assert.equal(at, root, 'unbalanced tags');
  return root;
}

// ── the install app ──
const row = (tool, state, fields = {}) => ({
  tool, state, version: null, managed: state === 'installed', can_install: state !== 'manual', skipped: false, error: null,
  manual_command: null, ...fields,
});
const NOTHING = () => [...['git', 'node', 'claude', 'codex'].map((tool) => row(tool, 'missing')),
  row('gemini', 'manual')];
const step = (tool, state, fields = {}) => ({
  tool, state, stage: state === 'running' ? 'install' : state, received: null, total: null, error: null, log_tail: [], ...fields,
});
const job = (state, items, cancellable = state === 'running') => ({ id: 'job', state, cancellable, items });

const html = fs.readFileSync(process.argv[2], 'utf8');
const script = html.match(/<script>([\s\S]*)<\/script>/)[1];
const page = parse(html.slice(html.indexOf('<main>'), html.indexOf('</main>') + 7));
const body = new Element('body');
body.append(page);
const app = { tools: NOTHING(), install: null, start: null, sent: [], down: false, refused: false };
let timers = [];

function answer(method, path, sent) {
  const url = new URL(path, 'http://host');
  const folder = url.searchParams.get('storage_dir');
  const name = url.pathname.replace('/flowgate/install/api', '');
  app.sent.push([method, name, folder || sent]);
  if (name === '/defaults') {
    return { in_container: false, port: 8089, bind_host: '0.0.0.0', storage_dir: '/data', sqlite_path: '/data/flowgate.db' };
  }
  if (name === '/keys') return { ok: true, keys: [{ name: 'K', value: 'value', kept: false }], fingerprint: 'f' };
  if (name === '/tools' && app.refused) return { status: 422, ok: false, error: 'dir_not_writable' };
  if (name === '/tools') return { ok: true, data_dir: folder, tools_dir: folder + '/tools', install: app.install, tools: app.tools };
  if (method === 'POST' && name === '/tools/installs') { app.install = app.start || job('done', []); return { ok: true, ...app.install }; }
  if (method === 'DELETE') { app.install = { ...app.install, cancellable: false }; return { ok: true, ...app.install }; }
  if (name.startsWith('/tools/installs/')) return { ok: true, ...app.install };
  return { ok: true };
}

const $ = (id) => body.all().find((node) => node.id === id);
vm.runInNewContext(script, {
  URLSearchParams, encodeURIComponent,
  document: {
    getElementById: (id) => $(id) || null, createElement: (tag) => new Element(tag), body, activeElement: null,
    querySelectorAll: () => body.all().filter((node) => 'data-back' in node.attributes), querySelector: () => null,
    execCommand: (command) => app.sent.push([command, body.all().at(-1).value]),
  },
  location: { origin: 'http://host', search: '?token=t', pathname: '/flowgate/install' },
  history: { replaceState() {} },
  sessionStorage: { getItem: () => null, setItem() {}, removeItem() {} },
  navigator: {},
  setTimeout: (action) => timers.push(action),
  fetch: async (path, { method, body: sent }) => {
    if (app.down) throw new Error('offline');
    const data = answer(method, path, sent && JSON.parse(sent));
    const status = data.status || 200;
    return { status, ok: status === 200, json: async () => JSON.parse(JSON.stringify(data)) };
  },
});

// ── driving the page ──
const settle = async () => { for (let i = 0; i < 20; i++) await new Promise(setImmediate); };
const click = async (node) => { assert.equal(node.disabled, false, 'button is disabled'); node.click(); await settle(); };
const tick = async () => { const due = timers; timers = []; due.forEach((action) => action()); await settle(); };
const tool = (name) => $('tool-' + name);
const button = (name, text) => tool(name).all().find((node) => node.tag === 'button' && node.textContent === text);
const texts = (name) => tool(name).all().filter((node) => node.tag === 'button').map((node) => node.textContent);
const chosen = (name) => tool(name).all().filter((node) => node.attributes['aria-pressed'] === 'true').map((node) => node.textContent);
const shown = () => Array.from({ length: 9 }, (_, i) => i + 1).filter((n) => !$('step-' + n).hidden);
const summary = () => $('summary').children.find((line) => line.cells[0].textContent === '도구')?.cells[1].textContent;
const says = (name, part) => assert.ok(tool(name).textContent.includes(part), `${name}: ${tool(name).textContent} / ${part}`);
const lastPost = () => app.sent.filter(([method, name]) => method === 'POST' && name === '/tools/installs').at(-1)?.[2];

async function toTools() {
  await settle();
  await click($('db-test'));
  await click($('db-next'));
  await click($('srv-next'));
  await click($('adm-next'));
  $('key-confirm').checked = true;
  $('key-confirm').fire('change');
  await click($('key-next'));
  assert.deepEqual(shown(), [6]);
}

const SCENARIOS = {
  async steps() {
    assert.equal($('progress').children.length, 9);
    assert.equal($('progress').children[5].textContent, '6. 도구');
    await toTools();
    assert.equal($('progress').children[5].className, 'on');
    await click($('tools-back'));
    assert.deepEqual(shown(), [5]);
    await click($('key-next'));
    await click($('tools-next'));
    assert.deepEqual(shown(), [7]);
    app.sent.length = 0;
    await click($('install'));
    assert.equal(app.sent.at(-1)[1], '/install');
    assert.deepEqual(shown(), [8]);
  },

  async choices() {
    await toTools();
    for (const name of ['git', 'node', 'claude', 'codex']) assert.deepEqual(chosen(name), ['설치']);
    assert.equal($('tools-install').textContent, '선택한 항목 설치 (4)');
    says('gemini', '직접 설치해야 합니다');
    assert.deepEqual(texts('gemini'), []);
    assert.ok(!tool('git').textContent.includes('카드를 실행할 수 없습니다'));
    await click(button('git', '건너뛰기'));
    says('git', '카드를 실행할 수 없습니다');
    await click(button('codex', '건너뛰기'));
    await click(button('node', '건너뛰기'));
    says('claude', 'Node가 필요합니다');
    assert.equal(button('claude', '설치').disabled, true);
    assert.equal($('tools-install').disabled, true);
    await click(button('node', '설치'));
    assert.deepEqual([chosen('claude'), chosen('codex')], [['설치'], ['건너뛰기']]);
    await click($('tools-install'));
    assert.deepEqual(lastPost(), { storage_dir: '/data', tools: ['node', 'claude'], skipped: ['git', 'codex'], reinstall: false });
  },

  async present_tools() {
    app.tools = [row('git', 'system', { version: '2.40.1', can_install: false }), row('node', 'system', { version: '22.3.0', can_install: false }),
      row('claude', 'installed', { version: '2.0.1' }), row('codex', 'missing'), row('gemini', 'system')];
    await toTools();
    assert.equal(tool('git').textContent, 'Git✔ 2.40.1');
    assert.equal(tool('claude').textContent, 'Claude✔ 설치함 2.0.1');
    assert.equal(tool('gemini').textContent, 'Gemini있음');
    assert.deepEqual(['git', 'node', 'claude', 'gemini'].flatMap(texts), []);
    await click($('tools-next'));
    assert.equal(summary(), 'Git ✔ · Node ✔ · Claude ✔ · Codex ✖ · Gemini ✔');
  },

  async install_and_failure() {
    await toTools();
    app.start = job('running', [step('git', 'done'), step('node', 'running', { stage: 'download', received: 18.4e6, total: 29.6e6 }),
      step('claude', 'waiting'), step('codex', 'waiting')]);
    app.tools[0] = row('git', 'system', { version: '2.40.1', can_install: false });
    await click($('tools-install'));
    says('node', '설치 중 · 18.4 / 29.6 MB');
    says('node', '✓ 대기 · 내려받기 · 확인 · 풀기 · 시험');
    says('claude', '대기 중');
    assert.deepEqual([$('tools-install').disabled, $('tools-back').disabled], [true, true]);
    await click($('tools-next'));
    assert.deepEqual(shown(), [6]);
    assert.equal($('tools-msg').textContent, '설치가 끝나기를 기다리거나 취소하세요');

    const cancel = button('node', '취소');
    app.install.items[1] = { ...app.install.items[1], received: 20e6 };
    await tick();
    says('node', '20.0 / 29.6 MB');
    assert.equal(button('node', '취소'), cancel, 'the button was replaced while polling');
    app.down = true;
    await tick();
    assert.equal($('tools-msg').textContent, '서버에 연결할 수 없습니다.');
    app.down = false;
    await tick();
    assert.equal($('tools-msg').textContent, '');

    app.install = job('failed', [step('git', 'done'), step('node', 'done'), step('claude', 'done'),
      step('codex', 'failed', { error: 'npm_failed', log_tail: ['first line', 'last line'] })]);
    app.tools = [app.tools[0], row('node', 'installed', { version: '26.15.1' }), row('claude', 'installed', { version: '2.0.1' }),
      row('codex', 'failed', { error: 'npm_failed' }), row('gemini', 'manual')];
    await tick();
    says('codex', 'npm 설치가 실패했습니다.');
    assert.deepEqual(texts('codex'), ['자세히', '다시 시도']);
    await click(button('codex', '자세히'));
    says('codex', 'first line\nlast line');
    await click($('tools-next'));
    assert.equal(summary(), 'Git ✔ · Node ✔ · Claude ✔ · Codex ✖ · Gemini 건너뜀');
    await click($('step-7').all().find((node) => node.textContent === '이전'));
    app.start = job('running', [step('codex', 'running')]);
    await click(button('codex', '다시 시도'));
    assert.deepEqual([lastPost().tools, lastPost().skipped], [['codex'], []]);
    says('codex', '✓ 대기 · 설치 · 시험');
  },

  async cancel() {
    await toTools();
    app.start = job('running', [step('git', 'running')], false);
    await click($('tools-install'));
    assert.equal(button('git', '취소').disabled, true);
    app.install = job('running', [step('git', 'running')], true);
    await tick();
    await click(button('git', '취소'));
    assert.deepEqual(app.sent.at(-1).slice(0, 2), ['DELETE', '/tools/installs/job']);
    assert.equal(button('git', '취소').disabled, true);
    app.install = job('cancelled', [step('git', 'cancelled')]);
    await tick();
    assert.deepEqual([chosen('git'), $('tools-install').disabled, timers.length], [['설치'], false, 0]);
  },

  async skip_everything() {
    await toTools();
    for (const name of ['claude', 'codex', 'node', 'git']) await click(button(name, '건너뛰기'));
    assert.equal($('tools-install').disabled, true);
    await click($('tools-next'));
    assert.deepEqual(lastPost(), { storage_dir: '/data', tools: [], skipped: ['git', 'node', 'claude', 'codex'], reinstall: false });
    assert.deepEqual(shown(), [7]);
    assert.equal(summary(), 'Git 건너뜀 · Node 건너뜀 · Claude 건너뜀 · Codex 건너뜀 · Gemini 건너뜀');
  },

  async manual_git() {
    const command = 'sudo dnf install -y git';
    app.tools[0] = row('git', 'missing', { can_install: false, manual_command: command });
    await toTools();
    says('git', command);
    assert.equal(button('git', '설치').disabled, true);
    await click(button('git', '복사'));
    assert.deepEqual(app.sent.at(-1), ['copy', command]);
    app.tools[0] = row('git', 'missing', { can_install: false });
    await click(button('git', '다시 확인'));
    says('git', '배포판의 패키지 관리자로 git을 설치하세요');
    assert.equal(button('git', '복사'), undefined);
    app.tools[0] = row('git', 'system', { version: '2.40.1', can_install: false });
    await click(button('git', '다시 확인'));
    assert.equal(tool('git').textContent, 'Git✔ 2.40.1');
  },

  async changed_folder() {
    app.tools[1] = row('node', 'installed', { version: '26.15.1' });
    await toTools();
    says('node', '26.15.1');
    for (const n of [6, 5, 4]) await click($('step-' + n).all().find((node) => node.textContent === '이전'));
    assert.deepEqual(shown(), [3]);
    $('srv-storage').value = '/new folder';
    app.tools = NOTHING();
    await toToolsAgain();
    assert.deepEqual(app.sent.at(-1), ['GET', '/tools', '/new folder']);
    assert.equal($('tools-place').textContent, '/new folder/tools');
    says('node', '없음');
  },

  async choices_per_folder() {
    const back = (n) => click($('step-' + n).all().find((node) => node.textContent === '이전'));
    await toTools();
    await click(button('codex', '건너뛰기'));
    await back(6);
    await click($('key-next'));
    assert.deepEqual([chosen('git'), chosen('codex')], [['설치'], ['건너뛰기']], 'the same folder keeps its choices');
    await click($('tools-next'));
    assert.deepEqual([lastPost().storage_dir, lastPost().skipped], ['/data', ['codex']]);
    app.tools[3] = row('codex', 'missing', { skipped: true });
    for (const n of [7, 6, 5, 4]) await back(n);
    assert.deepEqual(shown(), [3]);

    $('srv-storage').value = '/new folder';
    app.tools = NOTHING();
    app.tools[0] = row('git', 'missing', { skipped: true });
    app.sent.length = 0;
    await toToolsAgain();
    assert.deepEqual(['git', 'node', 'claude', 'codex'].map(chosen), [['건너뛰기'], ['설치'], ['설치'], ['설치']]);
    assert.equal($('tools-install').textContent, '선택한 항목 설치 (3)');
    await click($('tools-next'));
    assert.equal(lastPost(), undefined, 'a skip of the other folder was recorded');
    assert.equal(summary(), 'Git 건너뜀 · Node ✖ · Claude ✖ · Codex ✖ · Gemini 건너뜀');
  },

  async state_unavailable() {
    app.refused = true;
    await toTools();
    assert.equal($('tools-msg').textContent, '이 폴더에 쓸 수 없습니다.');
    await click($('tools-next'));
    assert.deepEqual([shown(), summary()], [[7], undefined]);
  },
};

async function toToolsAgain() {
  await click($('srv-next'));
  await click($('adm-next'));
  $('key-confirm').checked = true;
  $('key-confirm').fire('change');
  await click($('key-next'));
  assert.deepEqual(shown(), [6]);
}

SCENARIOS[process.argv[3]]().then(
  () => console.log(process.argv[3] + ' passed'),
  (error) => { console.error(error); process.exitCode = 1; });
