// Runs the script of the install page with a small DOM and scripted answers of the install app.
// usage: node wizard_page.cjs <install.html> <scenario>
'use strict';
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const { Element, parse, documentOf, notify } = require('./page_dom.cjs');

// ── the install app ──
const row = (tool, state, fields = {}) => ({
  tool, state, version: null, managed: state === 'installed', can_install: true, skipped: false, error: null, guide: null, ...fields,
});
const blocked = (tool, reason, fields = {}) => row(tool, 'missing', {
  can_install: false, guide: { reason, command: null, url: null, server: 'Alpine Linux', ...fields },
});
const NOTHING = () => ['git', 'node', 'claude', 'codex', 'gemini', 'excel', 'libreoffice', 'browser'].map((tool) => row(tool, 'missing'));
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
  if (name === '/tools') app.recheck = url.searchParams.get('recheck');
  if (name === '/tools' && app.refused) return { status: 422, ok: false, error: 'dir_not_writable' };
  if (name === '/tools') return { ok: true, data_dir: folder, tools_dir: folder + '/tools', install: app.install, tools: app.tools };
  if (method === 'POST' && name === '/tools/installs') { app.install = app.start || job('done', []); return { ok: true, ...app.install }; }
  if (method === 'DELETE') { app.install = { ...app.install, cancellable: false }; return { ok: true, ...app.install }; }
  if (name.startsWith('/tools/installs/')) return { ok: true, ...app.install };
  return { ok: true };
}

const $ = (id) => body.all().find((node) => node.id === id);
const document = documentOf(body, $, (command) => app.sent.push([command, body.all().at(-1).value]));
vm.runInNewContext(script, {
  URLSearchParams, encodeURIComponent, document,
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
const GONE = /건너뛰기|없음|필수|AI 도구|설치 위치|로그인|카드를 실행할 수 없습니다|설치함|직접 설치해야|배포판|다시 시도|선택한 항목/;
const settle = async () => {
  for (let i = 0; i < 20; i++) await new Promise(setImmediate);
  assert.doesNotMatch($('step-6').textContent, GONE);
};
const press = (node) => { notify('pointerdown', { target: node }); node.focus(); };
const click = async (node) => { assert.equal(node.disabled, false, 'button is disabled'); press(node); node.click(); await settle(); };
const tick = async () => { const due = timers; timers = []; due.forEach((action) => action()); await settle(); };
const back = (n) => click($('step-' + n).all().find((node) => node.textContent === '이전'));
const tool = (name) => $('tool-' + name);
const button = (name, text) => tool(name).all().find((node) => node.tag === 'button' && node.textContent === text);
const buttons = (name) => tool(name).all().filter((node) => node.tag === 'button').map((node) => node.textContent);
const opened = () => body.all().filter((node) => node.attributes.role === 'dialog');
const checked = () => app.tools.map((t) => t.tool).filter((name) => $('pick-' + name)?.checked);
// '<on|off> <name>|<text at the right>' of a row with a checkbox
const line = (name) => {
  const [box, label, right] = tool(name).children[0].children;
  assert.equal(box.type, 'checkbox');
  assert.equal(tool(name).children[0].className, box.disabled ? 'pick off' : 'pick');
  return `${box.disabled ? 'off' : 'on'} ${label.textContent}|${right.textContent}`;
};
const toggle = async (name) => {
  const box = $('pick-' + name);
  assert.equal(box.disabled, false, 'checkbox is disabled');
  press(box);
  box.checked = !box.checked;
  box.fire('change');
  await settle();
  assert.equal(document.activeElement, $('pick-' + name));
};
const shown = () => Array.from({ length: 9 }, (_, i) => i + 1).filter((n) => !$('step-' + n).hidden);
const summary = () => $('summary').children.find((entry) => entry.cells[0].textContent === '도구')?.cells[1].textContent;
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

const DEFAULTS = ['git', 'node', 'claude', 'codex', 'excel'];
const LATER = ['gemini', 'libreoffice', 'browser'];
const PAGE_OF_NODE = 'https://nodejs.org/en/download';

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
    assert.deepEqual($('tools-list').children.map((node) => node.textContent),
      ['Git', 'Node.js', 'Claude', 'Codex', 'Gemini', '엑셀', 'LibreOffice', '브라우저약 700MB']);
    assert.deepEqual([checked(), $('tools-install').textContent], [DEFAULTS, '설치 (5)']);
    await toggle('git');
    await toggle('codex');
    await toggle('browser');
    assert.equal($('tools-install').textContent, '설치 (4)');
    await toggle('node');
    assert.deepEqual([line('claude'), line('codex')], ['off Claude|Node.js 필요', 'off Codex|Node.js 필요']);
    assert.deepEqual([checked(), $('tools-install').textContent], [['excel', 'browser'], '설치 (2)']);
    await toggle('node');
    assert.deepEqual([line('claude'), checked()], ['on Claude|', ['node', 'claude', 'excel', 'browser']]);
    await click($('tools-install'));
    assert.deepEqual(lastPost(), { storage_dir: '/data', tools: ['node', 'claude', 'excel', 'browser'],
      skipped: ['git', 'codex', 'gemini', 'libreoffice'], reinstall: false });
  },

  async present_tools() {
    const there = (name, state, version = null) => row(name, state, { version, can_install: false });
    app.tools = [there('git', 'system', '2.40.1'), there('node', 'system', '22.3.0'), there('claude', 'installed', '2.0.1'),
      row('codex', 'missing'), there('gemini', 'system', '1.6.3'), there('excel', 'installed'),
      there('libreoffice', 'system', '25.2.3'), there('browser', 'installed')];
    await toTools();
    assert.deepEqual($('tools-list').children.map((node) => node.textContent), ['✔Git2.40.1', '✔Node.js22.3.0', '✔Claude2.0.1',
      'Codex', '✔Gemini1.6.3', '✔엑셀', '✔LibreOffice25.2.3', '✔브라우저']);
    assert.deepEqual([buttons('git'), checked()], [[], ['codex']]);
    await click($('tools-next'));
    assert.equal(lastPost(), undefined);
    assert.equal(summary(), 'Git ✔ · Node ✔ · Claude ✔ · Codex ✖ · Gemini ✔ · 엑셀 ✔ · LibreOffice ✔ · 브라우저 ✔');
  },

  async install_and_failure() {
    await toTools();
    app.start = job('running', [step('git', 'done'), step('node', 'running', { stage: 'download', received: 42.9, total: 100 }),
      step('claude', 'waiting'), step('codex', 'waiting')]);
    app.tools[0] = row('git', 'system', { version: '2.40.1', can_install: false });
    await click($('tools-install'));
    assert.deepEqual(['node', 'claude', 'excel', 'browser'].map(line),
      ['off Node.js|내려받기 42%', 'off Claude|대기', 'off 엑셀|', 'off 브라우저|약 700MB']);
    assert.deepEqual([buttons('node'), buttons('claude')], [['취소'], []]);
    assert.deepEqual([checked(), $('tools-install').textContent], [['node', 'claude', 'codex', 'excel'], '설치 중']);
    assert.deepEqual(['install', 'back', 'next'].map((name) => $('tools-' + name).disabled), [true, true, true]);

    app.install.items[1] = step('node', 'running', { stage: 'verify', received: 100, total: 100 });
    await tick();
    assert.equal(line('node'), 'off Node.js|설치 중');
    app.down = true;
    await tick();
    assert.equal($('tools-msg').textContent, '서버에 연결할 수 없습니다.');
    app.down = false;
    await tick();
    assert.equal($('tools-msg').textContent, '');

    app.install = job('failed', [step('git', 'done'), step('node', 'done'), step('claude', 'failed', { error: 'node_failed' }),
      step('codex', 'failed', { error: 'npm_failed', log_tail: ['first line', '<b>last line</b>'] })]);
    app.tools[1] = row('node', 'installed', { version: '26.15.1' });
    app.tools[2] = row('claude', 'failed', { error: 'node_failed' });
    app.tools[3] = row('codex', 'failed', { error: 'npm_failed' });
    app.tools[5] = row('excel', 'failed', { error: 'pip_failed' });
    app.tools[7] = row('browser', 'failed', { error: 'system_packages_required' });
    await tick();
    assert.equal(tool('claude').textContent, 'Claude설치 실패Node.js를 설치하지 못했습니다.');
    assert.equal(tool('codex').textContent, 'Codex설치 실패npm 설치가 실패했습니다. 자세히');
    assert.equal(tool('excel').textContent, '엑셀설치 실패파이썬 패키지를 설치하지 못했습니다.');
    assert.equal(tool('browser').textContent, '브라우저설치 실패시스템 라이브러리가 필요합니다.');
    assert.deepEqual([line('codex'), timers.length], ['on Codex|설치 실패', 0]);
    await click(button('codex', '자세히'));
    const log = () => tool('codex').all().find((node) => node.tag === 'pre')?.textContent;
    assert.equal(log(), 'first line\n<b>last line</b>');
    await click(button('codex', '자세히'));
    assert.equal(log(), undefined);

    await toggle('claude');
    await toggle('excel');
    await click($('tools-install'));
    assert.deepEqual(lastPost().tools, ['codex']);
  },

  async reloaded_page() {
    app.install = job('running', [step('gemini', 'running', { stage: 'download' }), step('browser', 'waiting')]);
    await toTools();
    assert.deepEqual([line('gemini'), line('browser')], ['off Gemini|설치 중', 'off 브라우저|대기']);
    assert.ok($('pick-gemini').checked && $('pick-browser').checked);
    assert.equal($('tools-next').disabled, true);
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
    assert.deepEqual([line('git'), checked(), timers.length], ['on Git|', DEFAULTS, 0]);
    assert.deepEqual([$('tools-install').disabled, $('tools-next').disabled], [false, false]);
  },

  async skip_everything() {
    await toTools();
    for (const name of ['claude', 'codex', 'excel', 'node', 'git']) await toggle(name);
    assert.deepEqual([$('tools-install').textContent, $('tools-install').disabled], ['설치 (0)', true]);
    await click($('tools-next'));
    assert.deepEqual(lastPost(), { storage_dir: '/data', tools: [], reinstall: false,
      skipped: ['git', 'node', 'claude', 'codex', 'gemini', 'excel', 'libreoffice', 'browser'] });
    assert.deepEqual(shown(), [7]);
    assert.equal(summary(), ['Git', 'Node', 'Claude', 'Codex', 'Gemini', '엑셀', 'LibreOffice', '브라우저']
      .map((name) => name + ' 건너뜀').join(' · '));
  },

  async guides() {
    const byHand = '이 서버에는 자동으로 설치할 수 없습니다. 직접 설치한 뒤 다시 확인하세요.';
    const command = 'sudo apk add <git>';
    app.tools = [blocked('git', 'needs_admin', { command }), blocked('node', 'by_hand', { url: PAGE_OF_NODE }),
      blocked('claude', 'needs_node'), blocked('codex', 'needs_node'), blocked('gemini', 'unsupported'),
      blocked('excel', 'unsupported'), blocked('libreoffice', 'by_hand', { command: 'sudo office' }), blocked('browser', 'unsupported')];
    await toTools();
    assert.deepEqual([line('git'), line('node'), line('claude')], ['off Git|', 'off Node.js|', 'off Claude|Node.js 필요']);
    assert.deepEqual(['git', 'claude', 'gemini', 'browser'].map(buttons), [['안내'], [], ['안내'], ['안내']]);
    assert.deepEqual([checked(), $('tools-install').disabled], [[], true]);

    const guide = async (name) => { await click(button(name, '안내')); return opened()[0].textContent; };
    assert.equal(await guide('git'), '관리자 권한이 필요합니다. 서버에서 실행하세요.' + command + '복사다시 확인');
    await click(button('git', '복사'));
    assert.deepEqual(app.sent.at(-1), ['copy', command]);
    assert.equal(document.activeElement, button('git', '복사'));
    assert.equal(await guide('node'), byHand + 'Node.js 내려받기다시 확인');
    const link = tool('node').all().find((node) => node.tag === 'a');
    assert.deepEqual([link.href, link.target, link.rel], [PAGE_OF_NODE, '_blank', 'noopener noreferrer']);
    assert.equal(await guide('libreoffice'), byHand + 'sudo office복사다시 확인');
    assert.equal(await guide('gemini'), 'Alpine Linux에서는 쓸 수 없습니다. Claude나 Codex를 쓰세요.');
    assert.equal(await guide('browser'), 'Alpine Linux에서는 쓸 수 없습니다. Debian이나 Ubuntu 서버가 필요합니다.');
    assert.equal(await guide('excel'), 'Alpine Linux에서는 쓸 수 없습니다.');
    await click($('tools-next'));
    assert.deepEqual(lastPost().skipped, ['claude', 'codex', ...LATER], 'a tool that cannot be chosen is not skipped');
  },

  async guide_window() {
    app.tools[0] = blocked('git', 'needs_admin', { command: 'sudo git' });
    app.tools[1] = blocked('node', 'by_hand', { url: PAGE_OF_NODE });
    await toTools();
    const open = () => opened().map((node) => node.attributes['aria-label']);
    assert.deepEqual(open(), []);
    await click(button('git', '안내'));
    await click(button('node', '안내'));
    assert.deepEqual(open(), ['Node.js 설치 안내'], 'one window at a time');
    assert.deepEqual(['git', 'node'].map((name) => button(name, '안내').attributes['aria-expanded']), ['false', 'true']);
    await click(opened()[0]);
    assert.equal(open().length, 1, 'a click inside closed the window');
    await click(button('node', '안내'));
    assert.deepEqual(open(), []);
    await click(button('node', '안내'));
    await toggle('excel');
    assert.deepEqual([open(), checked()], [[], []], 'a click outside closes the window and still counts');
    await click(button('node', '안내'));
    button('node', '다시 확인').focus();
    notify('keydown', { key: 'Escape' });
    assert.deepEqual([open(), document.activeElement], [[], button('node', '안내')]);
  },

  async recheck() {
    app.tools[1] = blocked('node', 'by_hand', { url: PAGE_OF_NODE });
    app.tools[2] = blocked('claude', 'needs_node');
    await toTools();
    assert.equal(app.recheck, null);
    await click(button('node', '안내'));
    await click(button('node', '다시 확인'));
    assert.equal(app.recheck, 'true');
    assert.deepEqual([opened().length, document.activeElement], [1, button('node', '다시 확인')]);
    app.tools[1] = row('node', 'system', { version: '22.3.0', can_install: false });
    app.tools[2] = row('claude', 'missing');
    await click(button('node', '다시 확인'));
    assert.deepEqual([tool('node').textContent, opened()], ['✔Node.js22.3.0', []]);
    assert.equal(document.activeElement, tool('node'), 'the focus left the list');
    assert.deepEqual(checked(), ['git', 'claude', 'codex', 'excel']);
  },

  async polling() {
    app.tools[6] = blocked('libreoffice', 'needs_admin', { command: 'sudo office' });
    await toTools();
    app.start = job('running', [step('node', 'running', { stage: 'download', received: 10, total: 100 }), step('claude', 'waiting')]);
    await click($('tools-install'));
    const cancel = button('node', '취소');
    cancel.focus();
    app.install.items[0] = { ...app.install.items[0], received: 20 };
    await tick();
    assert.equal(line('node'), 'off Node.js|내려받기 20%');
    assert.ok(button('node', '취소') === cancel && document.activeElement === cancel, 'the button was replaced');

    await click(button('libreoffice', '안내'));
    const [guide, copy] = [opened()[0], button('libreoffice', '복사')];
    copy.focus();
    app.install.items[0] = step('node', 'done');
    app.install.items[1] = step('claude', 'running');
    app.tools[1] = row('node', 'installed', { version: '26.15.1' });
    await tick();
    assert.deepEqual([tool('node').textContent, line('claude')], ['✔Node.js26.15.1', 'off Claude|설치 중']);
    assert.ok(opened()[0] === guide && document.activeElement === copy, 'the window was replaced');
  },

  async changed_folder() {
    app.tools[1] = row('node', 'installed', { version: '26.15.1' });
    await toTools();
    assert.equal(tool('node').textContent, '✔Node.js26.15.1');
    for (const n of [6, 5, 4]) await back(n);
    assert.deepEqual(shown(), [3]);
    $('srv-storage').value = '/new folder';
    app.tools = NOTHING();
    await toToolsAgain();
    assert.deepEqual(app.sent.at(-1), ['GET', '/tools', '/new folder']);
    assert.equal(line('node'), 'on Node.js|');
  },

  async choices_per_folder() {
    await toTools();
    await toggle('codex');
    await toggle('gemini');
    await back(6);
    await click($('key-next'));
    assert.deepEqual(checked(), ['git', 'node', 'claude', 'gemini', 'excel'], 'the same folder keeps its choices');
    await click($('tools-next'));
    assert.deepEqual([lastPost().storage_dir, lastPost().skipped], ['/data', ['codex', 'libreoffice', 'browser']]);
    for (const n of [7, 6, 5, 4]) await back(n);
    assert.deepEqual(shown(), [3]);

    $('srv-storage').value = '/new folder';
    app.tools = NOTHING().map((t) => ({ ...t, skipped: ['git', ...LATER].includes(t.tool) }));
    app.sent.length = 0;
    await toToolsAgain();
    assert.deepEqual([checked(), $('tools-install').textContent], [['node', 'claude', 'codex', 'excel'], '설치 (4)']);
    await click($('tools-next'));
    assert.equal(lastPost(), undefined, 'a skip of the other folder was recorded');
    assert.equal(summary(), 'Git 건너뜀 · Node ✖ · Claude ✖ · Codex ✖ · Gemini 건너뜀 · 엑셀 ✖ · LibreOffice 건너뜀 · 브라우저 건너뜀');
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
