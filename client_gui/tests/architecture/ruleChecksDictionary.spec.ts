import { describe, expect, it } from 'vitest'
import {
  CENTER_KEYS, centerKeyViolations, centerKindViolations, centerTermViolations, designerBlockViolations, inspectorKeyViolations, paletteKeyViolations,
  runCommandViolations, topKeyViolations,
} from '@testkit/rules/designerDictionary'
import {
  keyParityViolations, keyPaths, leafKeys, leafMap, missingKeyViolations, parameterNames, parameterParityViolations, sessionNoticeViolations,
  worktreeNoticeViolations,
} from '@testkit/rules/dictionaryRules'
import { fakeTree } from '@testkit/rules/fakeTree'

const catalogs = (ko: object, en: object, ja: object) => ({ ko, en, ja })
const same = (tree: object) => catalogs(tree, tree, tree)
const keys = (names: readonly string[]): Record<string, string> => Object.fromEntries(names.map((name) => [name, 'x']))
const words = (prefix: string, count: number): string[] =>
  Array.from({ length: count }, (_, index) => `${prefix}_${String.fromCharCode(97 + Math.floor(index / 26))}${String.fromCharCode(97 + (index % 26))}`)

describe('designer dictionary judgments on small catalogs', () => {
  const dictionaryFile = (blocks: number) => `export default {\n${'  designer: {\n  },\n'.repeat(blocks)}}\n`

  it('names a designer block beyond the list, a missing one and a second designer block in the file, and passes the exact list', () => {
    const srcRoot = fakeTree({ src: { 'app/i18n/ko.ts': dictionaryFile(2) } }).roots.srcRoot
    expect(designerBlockViolations(srcRoot, 'ko', { designer: { center: {}, archive: {} } }, ['center', 'top'])).toEqual([
      'ko.ts: 2 top-level designer blocks, expected 1',
      'designer: missing: top',
      'designer: unexpected: archive',
    ])
    const single = fakeTree({ src: { 'app/i18n/ko.ts': dictionaryFile(1) } }).roots.srcRoot
    expect(designerBlockViolations(single, 'ko', { designer: { center: {}, top: {} } }, ['center', 'top'])).toEqual([])
  })

  it('names a node kind and a state the model lacks or does not know, and passes the model names', () => {
    const messages = { designer: { center: { node_kinds: { a: 1, extra: 1 }, node_states: { x: 1 } } } }
    expect(centerKindViolations(messages, ['a'], ['x'])).toEqual(['designer.center.node_kinds: missing: unknown', 'designer.center.node_kinds: unexpected: extra'])
    expect(centerKindViolations({ designer: { center: { node_kinds: { a: 1, unknown: 1 }, node_states: { x: 1 } } } }, ['a'], ['x'])).toEqual([])
  })

  it('passes the listed center keys with the two edge keys, and names a key beyond them, a dropped key and a shell key that came back', () => {
    const center = { ...keys(CENTER_KEYS), edge: { locked: '1', remove: '2' } }
    expect(centerKeyViolations({ designer: { center, shell: {} } })).toEqual([])
    const broken = { designer: { center: { ...center, extra: 'x', empty_graph: 'x' }, shell: { workspace_label: 'x' } } }
    expect(centerKeyViolations(broken)).toEqual([
      'designer.center: unexpected: empty_graph',
      'designer.center: unexpected: extra',
      'designer.center: must not have empty_graph',
      'designer.shell: must not have workspace_label',
    ])
  })

  it('names a center text that writes Flow, a stream word or a cut word, and a tab label without the term, and passes the right terms', () => {
    const ok = { ko: { designer: { center: { tabs_label: '플로우 탭', a: '카드' } } }, ja: { designer: { center: { tabs_label: 'フロータブ' } } } }
    expect(centerTermViolations(ok.ko, ok.ja)).toEqual([])
    const bad = { ko: { designer: { center: { tabs_label: '탭', a: 'Flow 흐름' } } }, ja: { designer: { center: { tabs_label: 'タブ', b: 'Flow' } } } }
    expect(centerTermViolations(bad.ko, bad.ja)).toEqual(['ko: Flow 흐름', 'ja: Flow', 'ko: tabs_label has no 플로우', 'ja: tabs_label has no フロー'])
  })

  it('names a palette item the model does not list and a missing color, and passes the model keys', () => {
    const model = { PALETTE_CATEGORIES: ['a'], DEFAULT_PALETTE_ITEMS: [{ labelKey: 'x' }], PALETTE_COLOR_CHOICES: [{ key: 'c' }] }
    const palette = { categories: { a: 1 }, items: { x: 1 }, icons: { i: 1 }, colors: { c: 1 } }
    expect(paletteKeyViolations({ designer: { palette } }, model, ['i'])).toEqual([])
    expect(paletteKeyViolations({ designer: { palette: { ...palette, items: { x: 1, plan: 1 }, colors: {} } } }, model, ['i'])).toEqual([
      'palette.items: unexpected: plan',
      'palette.colors: missing: c',
    ])
  })

  it('names an inspector header key beyond the list, a wrong minimap label and a tab order that differs, and passes the listed keys', () => {
    const header = ['copied', 'copy_id', 'kind_bug', 'memo', 'memo_unavailable', 'more', 'read_only', 'read_only_conflict', 'read_only_revision', 'state_tip']
    const inspector = (headerKeys: readonly string[], tabKeys: readonly string[]) => ({
      ...keys(['label', 'tabs_label', 'doc_status_label', 'run_status_label', 'review', 'origin', 'lock', 'unconnected']),
      tabs: keys(tabKeys),
      review_status: keys(['approved', 'pending_review', 'rejected', 'revised', 'wf_done', 'wf_in_progress']),
      run_status: keys(['completed', 'done', 'failed', 'open', 'pending', 'rejected', 'review', 'running', 'stopped']),
      pane: keys(['details', 'disabled', 'empty', 'error', 'loading', 'retry']),
      header: keys(headerKeys),
      slot: { ...keys(['blank', 'edit', 'history', 'history_count', 'history_detail', 'none', 'open', 'progress']), actions: keys(['ai_invoke', 'ai_invoke_running', 'write']), author: keys(['instruction_ai_or_human']) },
      slot_state: keys(['closed', 'in_progress', 'writing']),
      menu: keys(['history']),
      run_settings: keys([
        'advanced', 'ai_judge_mode', 'ai_judge_run_sec', 'ai_judge_runs', 'auto_case_timeout_sec', 'duration', 'failed', 'restart', 'review_ai', 'review_basis', 'review_count',
        'run_ai', 'scenario_title', 'time_limit_sec', 'title', 'verify_max_runs', 'verify_run_sec', 'writer_ai',
      ]),
    })
    const messages = (headerKeys: readonly string[], tabKeys: readonly string[], minimap = 'MINIMAP') => ({ designer: { inspector: inspector(headerKeys, tabKeys), shell: { minimap_label: minimap } } })
    expect(inspectorKeyViolations(messages(header, ['a', 'b']), ['a', 'b'])).toEqual([])
    expect(inspectorKeyViolations(messages([...header, 'copy_doc_id'], ['b', 'a'], 'Map'), ['a', 'b'])).toEqual([
      'inspector.tabs: keys are [b, a], expected [a, b]',
      'inspector.header: unexpected: copy_doc_id',
      'designer.shell.minimap_label is not MINIMAP',
    ])
  })

  it('names a top band scope order that differs and a menu item without text, and passes a block that covers the model', () => {
    const model = {
      DESIGNER_SEARCH_SCOPES: ['all'], DESIGNER_SEARCH_EXAMPLES: ['e1'], DESIGNER_DENSITIES: ['compact'], DESIGNER_ARRANGE_GROUPS: [['edit.alignLeft']],
      DESIGNER_MENUS: [{ key: 'file', entries: [{ kind: 'command', label: 'open' }, { kind: 'separator' }] }],
    }
    const top = { search: { scopes: { all: 1 }, placeholders: { all: 1 }, examples: { e1: 1 }, example_values: { e1: 1 } }, densities: { compact: 1 }, menus: { file: 1 }, arrange: { alignLeft: 1 }, items: { open: 1 } }
    expect(topKeyViolations({ designer: { top, shell: {} } }, model)).toEqual([])
    expect(topKeyViolations({ designer: { top: { ...top, menus: { file: 1, extra: 1 }, items: {} }, shell: {} } }, model)).toEqual([
      'top.menus: keys are [file, extra], expected [file]',
      'top.items: no text for open',
    ])
  })

  it('names a run mode label that is empty, a recovery text that is empty or differs between languages, and passes equal filled blocks', () => {
    const block = (modes: object, recovery: object) => ({ designer: { top: { run_command: modes, run_command_recovery: recovery } } })
    const full = block({ full: 'a', step: 'b' }, { k1: 'x', k2: 'y' })
    expect(runCommandViolations(same(full), 2)).toEqual([])
    expect(runCommandViolations(catalogs(full, block({ full: 'a' }, { k1: 'x', k2: 'y' }), block({ full: 'a', step: 'b' }, { k1: 'x', k3: '' })), 2)).toEqual([
      'en top.run_command: missing: step',
      'en: a run mode label is empty',
      'ja run_command_recovery.k3: not a filled text',
      'run_command_recovery missing: k2',
      'run_command_recovery unexpected: k3',
    ])
  })
})

describe('dictionary judgments on small catalogs', () => {
  it('passes catalogs whose named parameters agree, and names a key that lacks one in another language', () => {
    expect(parameterParityViolations(same({ a: { b: 'x {n} {m}' } }))).toEqual([])
    expect(parameterParityViolations(catalogs({ a: { b: 'x {n}' } }, { a: { b: 'x' } }, { a: { b: 'x {n}' } }))).toEqual(['en a.b: parameters differ from ko'])
  })

  it('names a key that one language lacks, and passes keys all languages have', () => {
    expect(missingKeyViolations(catalogs({ a: { b: 'x' } }, { a: { b: 'x' } }, { a: {} }), ['a.b'])).toEqual(['ja lacks a.b'])
    expect(missingKeyViolations(same({ a: { b: 'x' } }), ['a.b'])).toEqual([])
  })

  it('reads the leaves, the key paths and the sorted parameter names of a dictionary', () => {
    const tree = { a: { b: 'x {y}', c: 'z' }, d: 'w' }
    expect(leafKeys(tree)).toEqual(['a.b', 'a.c', 'd'])
    expect([...leafMap(tree)]).toEqual([['a.b', 'x {y}'], ['a.c', 'z'], ['d', 'w']])
    expect(keyPaths(tree)).toEqual(['a', 'a.b', 'a.c', 'd'])
    expect(parameterNames('x {b} {a} {b}')).toBe('a,b,b')
    expect(parameterNames('plain')).toBe('')
  })

  it('names a session notice code without text, and passes codes that have texts', () => {
    const session = "const out = { code: 'a_b' }\nconst NOTICE_CODES: string[] = ['c_d']\n"
    expect(sessionNoticeViolations(session, { git: { notice: { a_b: 'x' } } })).toEqual(['git.notice has no text for c_d'])
    expect(sessionNoticeViolations(session, { git: { notice: { a_b: 'x', c_d: 'y' } } })).toEqual([])
  })

  it('names a worktree notice and reason without text and lists that are too short, and passes complete lists', () => {
    const notices = words('notice', 41)
    const reasons = words('reason', 31)
    const session = `const WORKTREE_NOTICE_CODES = [${notices.map((word) => `'${word}'`).join(', ')}]\nconst APPLY_NOTICE_CODES = ['apply_a']\n`
    const reasonText = `const WORKTREE_REASON_CODES = [${reasons.map((word) => `'${word}'`).join(', ')}]\n`
    const texts = (list: readonly string[]) => Object.fromEntries(list.map((word) => [word, 'x']))
    const full = { git: { worktree: { notice: texts([...notices, 'apply_a']) }, reason: texts([...reasons, 'unknown']) } }
    expect(worktreeNoticeViolations(session, reasonText, full)).toEqual([])
    const lacking = { git: { worktree: { notice: texts(notices.slice(1).concat('apply_a')) }, reason: texts(reasons) } }
    expect(worktreeNoticeViolations(session, reasonText, lacking)).toEqual([`git.worktree.notice has no text for ${notices[0]}`, 'git.reason has no text for unknown'])
    expect(worktreeNoticeViolations('', '', {})).toEqual([
      'WORKTREE_NOTICE_CODES was not found in the session',
      'APPLY_NOTICE_CODES was not found in the session',
      'only 0 worktree notice codes were found, expected more than 40',
      'only 0 reason codes were found, expected more than 30',
      'git.reason has no text for unknown',
    ])
  })

  it('passes catalogs with equal keys in every language', () => {
    expect(keyParityViolations(same({ a: { b: 'x' }, c: 'y' }))).toEqual([])
  })
})
