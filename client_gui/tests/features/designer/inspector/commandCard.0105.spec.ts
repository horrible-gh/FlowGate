// The command card (Graph node type `exec`, shown as 실행): the Palette item, the Canvas card (✎ in its footer, the last
// run as a head-row state icon), the Inspector tabs and the pure helpers of its lines and detail windows.
import { afterEach, describe, expect, it } from 'vitest'
import { mount, type VueWrapper } from '@vue/test-utils'
import i18n from '@shared/i18n'
import { registerAppMessages } from '@/app/i18n'
import FlowNodeCard from '@/features/designer/center/canvas/FlowNodeCard.vue'
import { closeAllCommandCardWindows, commandCardWindows } from '@/features/designer/inspector/features/commandCard/useCommandCardWindows'
import { prepareInspectorI18n } from './support/inspectorSupport'
import { DEFAULT_PALETTE_ITEMS, paletteItemDefinition, paletteNodeSpec } from '@/features/designer/palette/paletteCatalog'
import { flowNodeKindView } from '@/features/designer/center/canvas/flowNodeKinds'
import { commandCardView } from '@/features/designer/center/graph/commandCardView'
import { toVueFlowNodes } from '@/features/designer/center/canvas/vueFlowMapping'
import { toCommandsSummary } from '@/features/project/flowCanvasApi'
import { inspectorCardState } from '@/features/designer/inspector/inspectorTarget'
import { cardCommandsPayload, toCardCommandRun, toCardCommands } from '@/features/document'
import {
  commandCardFailure,
  commandDraftOf,
  commandDraftsUnchanged,
  commandFactsOf,
  commandProblem,
  commandResultView,
  commandRunBadge,
  commandRunLine,
  commandSeconds,
  commandsMoved,
  commandsSummary,
  commandCardViewLocked,
  commandOutputNote,
} from '@/features/designer/inspector/features/commandCard/commandCardModel'
import messages from '@/features/designer/inspector/features/commandCard/messages'

const run = (over: Record<string, unknown> = {}) => ({ status: 'succeeded', total: 3, succeeded: 3, stoppedAt: null, current: null, ...over })

describe('Palette and Canvas', () => {
  it('places the 실행 item of the control category as an exec node', () => {
    const item = DEFAULT_PALETTE_ITEMS.find((entry) => entry.id === 'exec')!
    expect(item.category).toBe('control')
    expect(paletteNodeSpec(paletteItemDefinition(item, '실행'))).toEqual({ nodeType: 'exec', docType: null, paletteItemId: 'exec', label: '실행', kind: 'exec' })
    const confirm = DEFAULT_PALETTE_ITEMS.find((entry) => entry.id === 'confirm')!
    expect(paletteNodeSpec(paletteItemDefinition(confirm, '확인')).nodeType).toBe('gate')
  })

  it('draws the exec kind with its own name and accent', () => {
    const view = flowNodeKindView('exec')
    expect(view.key).toBe('exec')
    expect(view.labelKey).toBe('gui.designer.center.node_kinds.exec')
    expect(view.accent).toBe('#15c9d4')
  })

  it('reads the commands block of a Canvas node', () => {
    expect(toCommandsSummary(null)).toBeNull()
    expect(toCommandsSummary({ count: 2, first: 'cp a b', last_run: { run_no: 4, status: 'failed', total: 2, succeeded: 0, stopped_at: 1, current: null, started_at: 't1', finished_at: 't2' } }))
      .toEqual({ count: 2, first: 'cp a b', lastRun: { runNo: 4, status: 'failed', total: 2, succeeded: 0, stoppedAt: 1, current: null, startedAt: 't1', finishedAt: 't2' } })
  })

  it('gives the ✎ its command count and the head-row icon how the last run ended', () => {
    expect(commandCardView(null)).toEqual({ count: { key: 'gui.designer.center.command_card.empty', params: { count: 0 }, tone: 'neutral' }, run: null })
    const view = commandCardView({ count: 2, first: 'cp a b', lastRun: { runNo: 1, startedAt: null, finishedAt: null, ...run({ status: 'failed', total: 2, succeeded: 0, stoppedAt: 1 }) } })
    expect(view.count.key).toBe('gui.designer.center.command_card.count')
    expect(view.run).toMatchObject({ key: 'gui.designer.center.command_card.stopped', tone: 'danger', params: { stopped: 1, total: 2 }, runNo: 1, glyph: 'error' })
    const glyph = (over: Record<string, unknown>) => commandCardView({ count: 3, first: 'a', lastRun: { runNo: 2, startedAt: null, finishedAt: null, ...run(over) } }).run?.glyph
    expect(glyph({})).toBe('check')
    expect(glyph({ status: 'running', succeeded: 1, current: 2 })).toBe('running')
    expect(glyph({ status: 'partial', succeeded: 2 })).toBe('warning')
    expect(glyph({ status: 'interrupted' })).toBe('error')
  })

  it('gives an exec node its footer line and no AI card state', () => {
    const node = {
      id: 'gn_1', kind: 'exec', title: '결과 복사', state: 'done', x: 0, y: 0,
      definition: { nodeType: 'exec', docType: null, paletteItemId: 'exec', label: '실행', assignee: null, rootBound: false },
      nodeRun: null,
      commands: { count: 3, first: 'cp -r dist/ /srv/', lastRun: { runNo: 4, startedAt: null, finishedAt: null, ...run() } },
    }
    const [drawn] = toVueFlowNodes({ flowId: 'f', nodes: [node], edges: [] } as never, null)
    expect(drawn.data.commandCard?.run).toMatchObject({ key: 'gui.designer.center.command_card.succeeded', tone: 'success', glyph: 'check', runNo: 4 })
    expect(drawn.data.commandCardRef).toEqual({ flowId: 'f', nodeKey: 'gn_1', short: '', title: '결과 복사' })
    expect(drawn.data.cardState).toBeUndefined()
    // a card not stored yet has no commands window to open
    const [placed] = toVueFlowNodes({ flowId: 'f', nodes: [{ ...node, id: 'tmp_1' }], edges: [] } as never, null)
    expect(placed.data.commandCard).toBeDefined()
    expect(placed.data.commandCardRef).toBeUndefined()
    expect(inspectorCardState({ nodeType: 'exec', nodeId: 'gn_1', nodeRun: null })).toBeNull()
  })

  it('F133: a card the run holds pending (rewound) shows no mark for its earlier run; a run going on still turns', () => {
    const node = {
      id: 'gn_1', kind: 'exec', title: '실행', state: 'draft', x: 0, y: 0,
      definition: { nodeType: 'exec', docType: null, paletteItemId: 'exec', label: '실행', assignee: null, rootBound: false },
      nodeRun: { status: 'pending', openedAt: null, finishedAt: null, resultDocId: null },
      commands: { count: 2, first: 'echo a', lastRun: { runNo: 3, startedAt: null, finishedAt: null, ...run({ total: 2, succeeded: 2 }) } },
    }
    const [rewound] = toVueFlowNodes({ flowId: 'f', nodes: [node], edges: [] } as never, null)
    expect(rewound.data.commandCard?.run).toBeNull()
    expect(rewound.data.commandCard?.count.params.count).toBe(2)
    const going = { ...node, commands: { ...node.commands, lastRun: { ...node.commands.lastRun, status: 'running', succeeded: 1, current: 2 } } }
    expect(toVueFlowNodes({ flowId: 'f', nodes: [going], edges: [] } as never, null)[0].data.commandCard?.run?.glyph).toBe('running')
    const done = { ...node, nodeRun: { ...node.nodeRun, status: 'done' } }
    expect(toVueFlowNodes({ flowId: 'f', nodes: [done], edges: [] } as never, null)[0].data.commandCard?.run?.glyph).toBe('check')
  })
})

describe('API mapping', () => {
  it('maps the list and a run, and sends the list in the server names', () => {
    const data = toCardCommands({ commands: [{ command: 'cp a b', cwd: '.', timeout_seconds: 60, on_failure: 'continue' }, { cwd: 'x' }], version: 2, editable: true, running: false, last_run: null })
    expect(data).toEqual({ commands: [{ command: 'cp a b', cwd: '.', timeoutSeconds: 60, onFailure: 'continue' }], version: 2, editable: true, running: false, lastRun: null })
    expect(cardCommandsPayload(data.commands, 2)).toEqual({ commands: [{ command: 'cp a b', cwd: '.', timeout_seconds: 60, on_failure: 'continue' }], expected_version: 2 })
    expect(cardCommandsPayload([], null)).toEqual({ commands: [] })
    const mapped = toCardCommandRun({ command_run_id: 'cmdrun_1', run_no: 2, status: 'failed', total: 2, succeeded: 0, stopped_at: 1, trigger: 'flow',
      results: [{ index: 1, command: 'rsync', status: 'failed', exit_code: 255, duration_ms: 10000, output_tail: 'ssh: timed out' }, { index: 2, command: 'cp', status: 'skipped' }] })
    expect(mapped).toMatchObject({ runNo: 2, stoppedAt: 1, trigger: 'flow' })
    expect(mapped!.results.map((r) => [r.status, r.exitCode, r.outputTail])).toEqual([['failed', 255, 'ssh: timed out'], ['skipped', null, '']])
    expect(toCardCommandRun({})).toBeNull()
  })
})

describe('Inspector lines and windows (model)', () => {
  it('summarizes the commands line', () => {
    expect(commandsSummary(0)).toBeNull()
    expect(commandsSummary(1)).toEqual({ key: 'commands.summary', params: { count: 1 } })
    expect(commandsSummary(3)).toEqual({ key: 'commands.summary', params: { count: 3 } })
  })

  it('gives the run history line one badge, without run no., time or stop point (F133)', () => {
    expect(commandRunBadge(run({ total: 2, succeeded: 2 }))).toEqual({ key: 'badge.succeeded', params: { total: 2, succeeded: 2 }, tone: 'success' })
    expect(commandRunBadge(run({ status: 'running', succeeded: 1, current: 2 }))).toEqual({ key: 'badge.running', params: {}, tone: 'info' })
    expect(commandRunBadge(run({ status: 'partial', total: 2, succeeded: 1 }))).toMatchObject({ key: 'badge.partial', tone: 'warning' })
    expect(commandRunBadge(run({ status: 'failed', total: 2, succeeded: 1, stoppedAt: 2 }))).toEqual({ key: 'badge.failed', params: { total: 2, succeeded: 1 }, tone: 'danger' })
    expect(commandRunBadge(run({ status: 'interrupted' }))).toMatchObject({ key: 'badge.interrupted', tone: 'danger' })
    for (const locale of ['ko', 'en', 'ja'] as const) {
      const all = messages[locale] as unknown as Record<string, Record<string, string>>
      for (const key of ['running', 'succeeded', 'partial', 'failed', 'interrupted']) expect(all.badge[key]).toBeTruthy()
      expect(all.commands.summary_one).toBeUndefined()
      expect(all.runs.summary).toBeUndefined()
      expect(all.runs.summary_took).toBeUndefined()
    }
    for (const locale of ['ko', 'en', 'ja'] as const) i18n.global.mergeLocaleMessage(locale, { gui: { inspector: { commandCard: messages[locale] } } })
    i18n.global.locale.value = 'ko'
    const t = (key: string, params: Record<string, unknown> = {}) => i18n.global.t(`gui.inspector.commandCard.${key}`, params)
    expect(t('commands.summary', { count: 2 })).toBe('2개')
    expect(t('commands.empty')).toBe('비어 있음')
    expect(t('badge.succeeded', { succeeded: 2, total: 2 })).toBe('성공 2/2')
    expect(t('badge.running')).toBe('실행 중')
    expect(t('badge.failed', { succeeded: 1, total: 2 })).toBe('실패 1/2')
    expect(t('runs.empty')).toBe('아직 실행 안 함')
  })

  it('names a run by how it ended', () => {
    expect(commandRunLine(run())).toMatchObject({ key: 'run.succeeded', tone: 'success' })
    expect(commandRunLine(run({ status: 'running', succeeded: 1, current: 2 }))).toMatchObject({ key: 'run.running', tone: 'info', params: { current: 2, total: 3 } })
    expect(commandRunLine(run({ status: 'partial', succeeded: 2 }))).toMatchObject({ key: 'run.partial', tone: 'warning' })
    expect(commandRunLine(run({ status: 'failed', succeeded: 0, stoppedAt: 1 }))).toMatchObject({ key: 'run.stopped', tone: 'danger', params: { stopped: 1 } })
    expect(commandRunLine(run({ status: 'interrupted' }))).toMatchObject({ key: 'run.interrupted', tone: 'danger' })
    expect(commandResultView('skipped')).toEqual({ key: 'result.skipped', tone: 'neutral' })
    expect(commandResultView('whatever')).toEqual({ key: 'result.failed', tone: 'danger' })
    expect(commandSeconds(null)).toBeNull()
    expect(commandSeconds(120)).toBe(1)
    expect(commandSeconds(25400)).toBe(25)
  })

  it('checks a command before it is sent', () => {
    const draft = commandDraftOf({ command: 'cp a b', cwd: '.', timeoutSeconds: 300, onFailure: 'stop' })
    expect(draft).toMatchObject({ command: 'cp a b', cwd: '', timeout: '300', onFailure: 'stop' })
    expect(commandProblem(draft)).toBeNull()
    expect(commandFactsOf(draft)).toEqual({ command: 'cp a b', cwd: '.', timeoutSeconds: 300, onFailure: 'stop' })
    expect(commandProblem({ ...draft, command: '  ' })).toBe('command_required')
    expect(commandProblem({ ...draft, command: 'x'.repeat(2001) })).toBe('command_too_long')
    expect(commandProblem({ ...draft, cwd: '/etc' })).toBe('cwd_invalid')
    expect(commandProblem({ ...draft, cwd: 'a/../b' })).toBe('cwd_invalid')
    expect(commandProblem({ ...draft, timeout: '0' })).toBe('timeout_range')
    expect(commandProblem({ ...draft, timeout: '1.5' })).toBe('timeout_range')
  })

  it('tells a changed form from the stored list and moves a line', () => {
    const stored = [{ command: 'a', cwd: '.', timeoutSeconds: 300, onFailure: 'stop' as const }, { command: 'b', cwd: 'out', timeoutSeconds: 10, onFailure: 'continue' as const }]
    const drafts = stored.map((facts) => commandDraftOf(facts))
    expect(commandDraftsUnchanged(drafts, stored)).toBe(true)
    expect(commandDraftsUnchanged(commandsMoved(drafts, 0, 1), stored)).toBe(false)
    expect(commandsMoved(['a', 'b', 'c'], 2, -1)).toEqual(['a', 'c', 'b'])
    expect(commandsMoved(['a', 'b'], 0, -1)).toEqual(['a', 'b'])
    drafts[0].timeout = '301'
    expect(commandDraftsUnchanged(drafts, stored)).toBe(false)
  })

  it('words a refusal and names the command it is about', () => {
    const base = { code: null, status: null, network: false, message: '', field: null, reason: null }
    expect(commandCardFailure({ ...base, network: true })).toMatchObject({ key: 'network' })
    expect(commandCardFailure({ ...base, code: 'commands_running', status: 409 })).toMatchObject({ key: 'commands_running' })
    expect(commandCardFailure({ ...base, code: 'token_kind_not_allowed', status: 403 })).toMatchObject({ key: 'forbidden' })
    expect(commandCardFailure({ ...base, code: 'invalid_request', status: 422, field: 'commands[2].command', reason: 'unbalanced_quote' }))
      .toEqual({ key: 'invalid', message: 'commands[2].command: unbalanced_quote', index: 2 })
    for (const locale of ['ko', 'en', 'ja'] as const) {
      for (const key of ['commands_running', 'commands_changed', 'forbidden', 'invalid', 'network', 'other']) {
        expect((messages[locale].failure as Record<string, string>)[key]).toBeTruthy()
      }
    }
  })
})

describe('fixes after the first trial (0105)', () => {
  it('keeps the card changeable while a Graph run waits on it, and locked where the view really is read only', () => {
    expect(commandCardViewLocked({ readOnly: null })).toBe(false)
    expect(commandCardViewLocked({ readOnly: 'revision', editLock: 'run' })).toBe(false)
    expect(commandCardViewLocked({ readOnly: 'revision', editLock: null })).toBe(true)
    expect(commandCardViewLocked({ readOnly: 'revision', editLock: 'unknown' })).toBe(true)
    expect(commandCardViewLocked({ readOnly: 'archived', editLock: 'run' })).toBe(true)
    expect(commandCardViewLocked({ readOnly: 'conflict', editLock: 'run' })).toBe(true)
    // the latest revision: confirmed and not run, a run stopped at this card with an error (idle), a run that ended
    expect(commandCardViewLocked({ readOnly: 'revision', editLock: null, viewsLatest: true })).toBe(false)
    expect(commandCardViewLocked({ readOnly: 'revision', editLock: 'unknown', viewsLatest: true })).toBe(false)
    // a past revision outside a run, an archived Flow and an ownership conflict stay locked
    expect(commandCardViewLocked({ readOnly: 'revision', editLock: null, viewsLatest: false })).toBe(true)
    expect(commandCardViewLocked({ readOnly: 'archived', editLock: null, viewsLatest: true })).toBe(true)
    expect(commandCardViewLocked({ readOnly: 'conflict', editLock: null, viewsLatest: true })).toBe(true)
    expect(commandCardViewLocked(null)).toBe(false)
  })

  it('words the server note of a command that had no work folder to run in', () => {
    expect(commandOutputNote('worktree_unavailable: provision_failed')).toEqual({ key: 'window.output_worktree', params: { reason: 'provision_failed' } })
    expect(commandOutputNote('worktree_unavailable')).toEqual({ key: 'window.output_worktree', params: { reason: 'worktree_missing' } })
    expect(commandOutputNote('ssh: worktree_unavailable')).toBeNull()
    expect(commandOutputNote('')).toBeNull()
    for (const locale of ['ko', 'en', 'ja'] as const) expect(messages[locale].window.output_worktree).toContain('{reason}')
  })

  it('words the work folder note in full', () => {
    registerAppMessages(i18n)
    // the Inspector registry merges a feature's strings the same way when it loads
    for (const locale of ['ko', 'en', 'ja'] as const) i18n.global.mergeLocaleMessage(locale, { gui: { inspector: { commandCard: messages[locale] } } })
    i18n.global.locale.value = 'ko'
    expect(i18n.global.t('gui.inspector.commandCard.window.output_worktree', { reason: 'git_unavailable' })).toBe('작업 폴더를 준비하지 못해 실행하지 않았습니다. (사유: git_unavailable)')
  })
})

describe('no guidance text (0105, mockup 9kx92zxg v3)', () => {
  it('the windows keep field names, buttons, an error line and the work folder placeholder only', () => {
    for (const locale of ['ko', 'en', 'ja'] as const) {
      const window = messages[locale].window as Record<string, string>
      for (const gone of ['notice_lead', 'notice', 'none', 'pick', 'field_command_hint', 'field_cwd_hint', 'output_note']) expect(window[gone]).toBeUndefined()
      expect(window.field_cwd_placeholder).toBeTruthy()
      // F133: the empty lines say so in words, not a dash
      expect(messages[locale].commands.empty).not.toBe('—')
      expect(messages[locale].runs.empty).not.toBe('—')
    }
  })
})

describe('the Canvas card (0105, mockup 9kx92zxg v3)', () => {
  const cardI18n = prepareInspectorI18n()
  const wrappers: VueWrapper[] = []
  afterEach(() => { wrappers.splice(0).forEach((w) => w.unmount()); closeAllCommandCardWindows(); cardI18n.global.locale.value = 'ko' })
  const ref = { flowId: 'f', nodeKey: 'gn_1', short: 'F105-3', title: '결과 복사' }
  const render = (summary: Parameters<typeof commandCardView>[0], extra: Record<string, unknown> = {}) => {
    const data = { kind: 'exec', title: '결과 복사', selected: false, state: 'done', commandCard: commandCardView(summary), commandCardRef: ref, ...extra }
    const w = mount(FlowNodeCard, { props: { id: 'gn_1', data: data as never }, global: { plugins: [cardI18n], stubs: { Handle: true } } })
    wrappers.push(w)
    return w
  }
  const stopped = { count: 3, first: 'cp a b', lastRun: { runNo: 2, startedAt: null, finishedAt: null, ...run({ status: 'failed', total: 3, succeeded: 1, stoppedAt: 2 }) } }

  it('the footer holds the ✎ only, no words', () => {
    const w = render(stopped)
    const footer = w.get('[data-test="designer-canvas-node-footer"]')
    expect(footer.text()).toBe('')
    const buttons = footer.findAll('button')
    expect(buttons).toHaveLength(1)
    expect(buttons[0].attributes('data-test')).toBe('designer-canvas-node-command-edit')
    expect(buttons[0].attributes('title')).toBe('커맨드 편집 · 커맨드 3개')
    expect(buttons[0].classes()).not.toContain('is-empty')
    expect(footer.find('[data-test="designer-canvas-node-command-run"]').exists()).toBe(false)
  })

  it('the ✎ is dashed while the card holds no command, and still opens', async () => {
    const w = render({ count: 0, first: null, lastRun: null })
    const edit = w.get('[data-test="designer-canvas-node-command-edit"]')
    expect(edit.classes()).toContain('is-empty')
    expect(edit.attributes('title')).toBe('커맨드 편집 · 커맨드 없음')
    await edit.trigger('click')
    expect(commandCardWindows.map((win) => [win.kind, win.card.nodeKey])).toEqual([['commands', 'gn_1']])
  })

  it('the ✎ opens the commands window of the card', async () => {
    const w = render(stopped)
    await w.get('[data-test="designer-canvas-node-command-edit"]').trigger('click')
    expect(commandCardWindows).toHaveLength(1)
    expect(commandCardWindows[0]).toMatchObject({ kind: 'commands', card: ref })
  })

  it('the last run is a head-row state icon at the right end, its words on hover', () => {
    const w = render(stopped)
    const icon = w.get('.flow-node-head [data-test="designer-canvas-node-command-run"]')
    expect(icon.element.tagName).toBe('SPAN')
    expect(icon.attributes('role')).toBe('img')
    expect(icon.classes()).toEqual(expect.arrayContaining(['flow-node-state', 'is-icon', 'flow-node-state--danger']))
    expect(icon.attributes('title')).toBe('실행 #2 · 2/3에서 멈춤')
    expect(icon.attributes('aria-label')).toBe('실행 #2 · 2/3에서 멈춤')
    expect(icon.text()).toBe('')
    // the command card's own run is its state: no second state icon from the node state
    expect(w.findAll('.flow-node-head .flow-node-state')).toHaveLength(1)
    const head = w.get('.flow-node-head').element
    expect(head.lastElementChild).toBe(icon.element)
  })

  it('a running card turns its icon; a card that never ran shows none', () => {
    const running = render({ count: 3, first: 'a', lastRun: { runNo: 5, startedAt: null, finishedAt: null, ...run({ status: 'running', succeeded: 1, current: 2 }) } })
    const icon = running.get('[data-test="designer-canvas-node-command-run"]')
    expect(icon.attributes('data-glyph')).toBe('running')
    expect(icon.find('svg').classes()).toContain('is-spinning')
    expect(icon.attributes('title')).toBe('실행 #5 · 실행 중 2/3')
    const never = render({ count: 3, first: 'a', lastRun: null })
    expect(never.find('[data-test="designer-canvas-node-command-run"]').exists()).toBe(false)
    expect(never.find('.flow-node-head .flow-node-state').exists()).toBe(false)
  })

  it('a held card shows the Hold mark instead of the run icon', () => {
    const w = render(stopped, { hold: true })
    expect(w.find('[data-test="designer-canvas-node-command-run"]').exists()).toBe(false)
    expect(w.find('[data-test="designer-canvas-node-hold-icon"]').exists()).toBe(true)
  })
})
