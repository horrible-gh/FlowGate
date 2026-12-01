// The command card (Graph node type `exec`, shown as 실행): the Palette item, the Canvas footer line, the Inspector
// tabs and the pure helpers of its lines and detail windows.
import { describe, expect, it } from 'vitest'
import i18n from '@shared/i18n'
import { registerAppMessages } from '@/app/i18n'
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

  it('says the command count and the last run under the card title', () => {
    expect(commandCardView(null)).toEqual({ count: { key: 'gui.designer.center.command_card.empty', params: { count: 0 }, tone: 'neutral' }, run: null })
    const view = commandCardView({ count: 2, first: 'cp a b', lastRun: { runNo: 1, startedAt: null, finishedAt: null, ...run({ status: 'failed', total: 2, succeeded: 0, stoppedAt: 1 }) } })
    expect(view.count.key).toBe('gui.designer.center.command_card.count')
    expect(view.run).toMatchObject({ key: 'gui.designer.center.command_card.stopped', tone: 'danger', params: { stopped: 1, total: 2 } })
  })

  it('gives an exec node its footer line and no AI card state', () => {
    const node = {
      id: 'gn_1', kind: 'exec', title: '결과 복사', state: 'done', x: 0, y: 0,
      definition: { nodeType: 'exec', docType: null, paletteItemId: 'exec', label: '실행', assignee: null, rootBound: false },
      nodeRun: null,
      commands: { count: 3, first: 'cp -r dist/ /srv/', lastRun: { runNo: 4, startedAt: null, finishedAt: null, ...run() } },
    }
    const [drawn] = toVueFlowNodes({ flowId: 'f', nodes: [node], edges: [] } as never, null)
    expect(drawn.data.commandCard?.run).toMatchObject({ key: 'gui.designer.center.command_card.succeeded', tone: 'success' })
    expect(drawn.data.cardState).toBeUndefined()
    expect(inspectorCardState({ nodeType: 'exec', nodeId: 'gn_1', nodeRun: null })).toBeNull()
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
    expect(commandsSummary(0, null)).toBeNull()
    expect(commandsSummary(1, 'cp a b')).toEqual({ key: 'commands.summary_one', params: { first: 'cp a b' } })
    expect(commandsSummary(3, 'cp -r dist/ /srv/share/flowgate/')).toEqual({ key: 'commands.summary', params: { count: 3, first: 'cp -r dist/ /srv/share/flow…', rest: 2 } })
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

  it('shows the whole command hint: the pipe is not read as a plural separator', () => {
    registerAppMessages(i18n)
    // the Inspector registry merges a feature's strings the same way when it loads
    for (const locale of ['ko', 'en', 'ja'] as const) i18n.global.mergeLocaleMessage(locale, { gui: { inspector: { commandCard: messages[locale] } } })
    const t = (key: string, params: Record<string, string> = {}) => i18n.global.t(`gui.inspector.commandCard.${key}`, params)
    const hint = (locale: 'ko' | 'en' | 'ja') => { i18n.global.locale.value = locale; return t('window.field_command_hint') }
    expect(hint('ko')).toBe('프로그램과 인자를 한 줄로 적습니다. 셸을 거치지 않으므로 파이프(|), &&, $(…)는 그대로 글자로 전달됩니다.')
    expect(hint('en')).toBe('Write the program and its arguments on one line. No shell is used, so a pipe (|), && and $(…) are passed as plain text.')
    expect(hint('ja')).toBe('プログラムと引数を1行で書きます。シェルを通さないため、パイプ(|)、&&、$(…)はそのまま文字として渡されます。')
    i18n.global.locale.value = 'ko'
    expect(t('window.output_worktree', { reason: 'git_unavailable' })).toBe('작업 폴더를 준비하지 못해 실행하지 않았습니다. (사유: git_unavailable)')
  })
})
