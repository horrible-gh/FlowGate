import { DOMWrapper } from '@vue/test-utils'
import { describe, expect, it } from 'vitest'
import type { CommandRequestActivity, CommandRunActivity, ConversationActivity } from '@/features/conversation/types'
import { elementSize } from '@testkit/browser/elementSize'
import { conversationRequestError, conversationTurn, type ConversationFakeData } from '@testkit/seed/features/conversation/conversationSourceFake'
import { callsOf, mountPanel, panelSession, type MountedPanel } from '@testkit/seed/features/conversation/panelMount'
import { settle } from '@testkit/time/settle'

const A = 'p.m.0001.0002-CH'
const B = 'p.m.0001.0004-CH'

const cmd = (id: string, extra: Partial<CommandRequestActivity> = {}): CommandRequestActivity => ({
  kind: 'command',
  id,
  runId: 'run-1',
  createdAt: null,
  command: `npm ${id}`,
  state: 'succeeded',
  startedAt: '2026-10-06T08:02:00Z',
  exitCode: 0,
  durationMs: 1530,
  anchor: { seq: 2, position: 'before', state: 'reply' },
  ...extra,
})

const chats = (activities: ConversationActivity[], more: Partial<ConversationFakeData> = {}): Partial<ConversationFakeData> => ({
  chats: [
    { id: A, title: '빌드 확인', updatedAt: '2026-10-06T09:00:00Z' },
    { id: B, title: '다른 대화', updatedAt: '2026-10-05T09:00:00Z' },
  ],
  turns: { [A]: [conversationTurn(1, 'user', '빌드 돌려 줘'), conversationTurn(2, 'ai', '돌렸습니다')], [B]: [conversationTurn(1, 'user', '안녕')] },
  activities: { [A]: activities },
  ...more,
})

const inBody = (id: string) => new DOMWrapper(document.body).findAll(`[data-test="${id}"]`)
const row = (id: string) => new DOMWrapper(document.body).get(`[data-test="clw-row"][data-command-id="${id}"]`)
const rowIds = () => inBody('clw-row').map((node) => node.attributes('data-command-id'))

async function press(target: { trigger: (event: string) => Promise<void> }): Promise<void> {
  await target.trigger('click')
  await settle(2)
}

async function serverHas(panel: MountedPanel, ...activities: ConversationActivity[]): Promise<void> {
  panel.data.activities[A] = activities
  await panelSession(panel.wrapper).recover({ activities: true })
  await settle()
}

/** A run of `total` commands whose first one is open: the chat holds that one and the newest 200, the server all of them. */
function longRun(total: number) {
  const all = Array.from({ length: total }, (_, i) => cmd(`k${i + 1}`, i === 0 ? { state: 'running', exitCode: null, durationMs: null } : {}))
  const count = (counts: CommandRunActivity['counts']): CommandRunActivity => ({
    kind: 'command_run', id: 'command_run:run-1', runId: 'run-1', createdAt: null, total, counts, anchor: all[0]!.anchor,
  })
  const newest = all.slice(-200)
  const failed = cmd('k1', { state: 'failed', exitCode: 7, stderr: 'late boom' })
  return {
    start: chats([count({ running: 1, succeeded: total - 1 }), all[0]!, ...newest], { runCommands: { 'run-1': all } }),
    /** The first command failed, so the activity read lists it no more. */
    async fail(panel: MountedPanel): Promise<void> {
      panel.data.runCommands['run-1'] = [failed, ...all.slice(1)]
      await serverHas(panel, count({ failed: 1, succeeded: total - 1 }), ...newest)
    },
  }
}

describe('the command list window', () => {
  it('lists the commands of a run in order and follows new commands and results while it is open', async () => {
    const panel = await mountPanel(chats([cmd('k1'), cmd('k2', { state: 'running', exitCode: null, durationMs: null })]))
    await press(panel.find('tl-commands-open'))
    expect(inBody('clw-row').map((node) => node.text().replace(/\s+/g, ' '))).toEqual([
      expect.stringMatching(/1 ?완료 ?npm k1 ?1\.53 s/), expect.stringMatching(/2 ?실행 중 ?npm k2/),
    ])
    expect(callsOf(panel.calls, 'listRunCommands')).toEqual([])

    await serverHas(panel, cmd('k1'), cmd('k2', { state: 'failed', exitCode: 1 }), cmd('k3', { state: 'pending_approval', startedAt: null }))
    expect(inBody('clw-row').map((node) => node.attributes('data-state'))).toEqual(['succeeded', 'failed', 'pending_approval'])
    expect(panel.windowFind('clw-filter-all').text()).toBe('전체 3')
    expect(panel.windowFind('clw-filter-failed').text()).toBe('실패 1')
    await press(panel.windowFind('clw-filter-failed'))
    expect(rowIds()).toEqual(['k2'])
  })

  it('has the detail button on every command and the error button on the ones that did not succeed', async () => {
    const states = ['succeeded', 'running', 'pending_approval', 'failed', 'timed_out', 'rejected', 'cancelled'] as const
    const panel = await mountPanel(chats(states.map((state) => cmd(state, { state }))))
    await press(panel.find('tl-commands-open'))
    expect(inBody('clw-detail')).toHaveLength(states.length)
    expect(states.filter((state) => row(state).find('[data-test="clw-error"]').exists())).toEqual(['failed', 'timed_out', 'rejected', 'cancelled'])
    const [first, last] = row('failed').findAll('button')
    expect([first!.attributes('aria-label'), first!.attributes('title')]).toEqual(['4번 오류 보기', '4번 오류 보기'])
    expect(last!.attributes('aria-label')).toBe('4번 상세 보기')
  })

  it('reads the commands the chat does not hold once per opening and keeps the newer copy of the others', async () => {
    const stored = Array.from({ length: 250 }, (_, i) => cmd(`k${i + 1}`))
    const count: ConversationActivity = {
      kind: 'command_run', id: 'command_run:run-1', runId: 'run-1', createdAt: null, total: 250, counts: { succeeded: 249, failed: 1 }, anchor: stored[0]!.anchor,
    }
    const held = [...stored.slice(50, 249), cmd('k250', { state: 'failed', exitCode: 1 })]
    const panel = await mountPanel(chats([count, ...held], { runCommands: { 'run-1': stored } }))
    expect(panel.find('tl-commands-text').text()).toBe('명령 250개 실행')
    await press(panel.find('tl-commands-open'))
    expect(callsOf(panel.calls, 'listRunCommands')).toEqual([[A, 'run-1']])
    expect(rowIds()).toEqual(stored.map((command) => command.id))
    expect(inBody('clw-number').at(-1)!.text()).toBe('250')
    expect(row('k250').attributes('data-state')).toBe('failed')
    await serverHas(panel, count, ...held)
    expect(rowIds()).toHaveLength(250)
    expect(callsOf(panel.calls, 'listRunCommands')).toHaveLength(1)
  })

  it('offers a retry when the missing commands cannot be read', async () => {
    const count: ConversationActivity = { kind: 'command_run', id: 'command_run:run-1', runId: 'run-1', createdAt: null, total: 2, counts: { succeeded: 2 }, anchor: cmd('k1').anchor }
    const panel = await mountPanel(chats([count, cmd('k2')], { runCommands: { 'run-1': [cmd('k1'), cmd('k2')] } }))
    panel.once('listRunCommands', async () => { throw conversationRequestError(500) })
    await press(panel.find('tl-commands-open'))
    expect(row('k2').get('[data-test="clw-number"]').text()).toBe('2')
    await press(panel.windowFind('clw-retry'))
    expect(rowIds()).toEqual(['k1', 'k2'])
    expect(panel.windowFind('clw-retry').exists()).toBe(false)
  })

  it('follows a command the activity read lists no more once it ends: its row, its detail and the failure filter', async () => {
    const run = longRun(201)
    const panel = await mountPanel(run.start)
    await press(panel.find('tl-commands-open'))
    await press(row('k1').get('[data-test="clw-detail"]'))
    expect(rowIds()).toHaveLength(201)
    expect(callsOf(panel.calls, 'listRunCommands')).toEqual([])

    await run.fail(panel)
    expect(callsOf(panel.calls, 'listRunCommands')).toEqual([[A, 'run-1']])
    expect(rowIds()).toHaveLength(201)
    expect(row('k1').attributes('data-state')).toBe('failed')
    expect(panel.windowFind('tl-command-detail').attributes('aria-label')).toBe('명령 내역 · 1번 · 실패')
    expect(panel.windowFind('tl-command-detail-stderr').text()).toContain('late boom')
    expect(panel.windowFind('clw-filter-failed').text()).toBe('실패 1')
    await press(panel.windowFind('clw-filter-failed'))
    expect(rowIds()).toEqual(['k1'])

    await run.fail(panel)
    expect(callsOf(panel.calls, 'listRunCommands')).toHaveLength(1)
  })

  it('counts the failure at once when the end of a command cannot be read, and shows it after a retry', async () => {
    const run = longRun(201)
    const panel = await mountPanel(run.start)
    await press(panel.find('tl-commands-open'))
    panel.once('listRunCommands', async () => { throw conversationRequestError(500) })
    await run.fail(panel)
    expect(panel.windowFind('clw-filter-failed').text()).toBe('실패 1')
    expect(row('k1').attributes('data-state')).toBe('running')
    await press(panel.windowFind('clw-retry'))
    expect(row('k1').attributes('data-state')).toBe('failed')
    expect(panel.windowFind('clw-retry').exists()).toBe(false)
  })

  it('gives no number to an old open command until the ones between are read', async () => {
    const panel = await mountPanel(longRun(300).start)
    panel.once('listRunCommands', async () => { throw conversationRequestError(500) })
    await press(panel.find('tl-commands-open'))
    expect(inBody('clw-number').slice(0, 2).map((node) => node.text())).toEqual(['?', '101'])
    await press(row('k1').get('[data-test="clw-detail"]'))
    await press(panel.windowFind('clw-retry'))
    expect(rowIds()).toHaveLength(300)
    expect(row('k1').get('[data-test="clw-number"]').text()).toBe('1')
    expect(panel.windowFind('tl-command-detail').attributes('aria-label')).toBe('명령 내역 · 1번 · 실행 중')
  })

  it('follows the newest command only while the reader is at the end of the list', async () => {
    const panel = await mountPanel(chats([cmd('k1')]))
    await press(panel.find('tl-commands-open'))
    const list = panel.windowFind('clw-list')
    elementSize(list.element, { height: 200, scrollHeight: 1000 })
    await serverHas(panel, cmd('k1'), cmd('k2'))
    expect(list.element.scrollTop).toBe(1000)
    list.element.scrollTop = 100
    await list.trigger('scroll')
    await serverHas(panel, cmd('k1'), cmd('k2'), cmd('k3'))
    expect(list.element.scrollTop).toBe(100)
  })

  it('is one window: another line replaces its content and a minimized one opens again', async () => {
    const panel = await mountPanel(chats([cmd('k1'), cmd('other', { runId: 'run-2' })]))
    const [first, second] = panel.findAll('tl-commands-open')
    await press(first!)
    await press(second!)
    expect(inBody('clw')).toHaveLength(1)
    expect(rowIds()).toEqual(['other'])
    await press(new DOMWrapper(document.body).get('[data-modeless-action="minimize"]'))
    // A new command alone does not open it again.
    await serverHas(panel, cmd('k1'), cmd('other', { runId: 'run-2' }), cmd('next', { runId: 'run-2' }))
    expect(inBody('clw')).toHaveLength(1)
    expect(new DOMWrapper(document.body).find('[data-modeless-action="restore"]').exists()).toBe(true)
    await press(second!)
    expect(new DOMWrapper(document.body).find('[data-modeless-action="restore"]').exists()).toBe(false)
  })
})

describe('the command detail window', () => {
  it('shows one command at a time, follows its result and puts the error first from the error button', async () => {
    const panel = await mountPanel(chats([cmd('k1', { state: 'failed', exitCode: 2, stderr: 'boom' }), cmd('k2', { state: 'running', exitCode: null })]))
    await press(panel.find('tl-commands-open'))
    await press(row('k1').get('[data-test="clw-error"]'))
    expect(panel.windowFind('tl-command-detail').element.firstElementChild?.textContent).toContain('종료 코드 2')
    await press(row('k2').get('[data-test="clw-detail"]'))
    expect(inBody('tl-command-detail')).toHaveLength(1)
    expect(panel.windowFind('tl-command-detail-command').text()).toBe('npm k2')
    expect(row('k2').attributes('aria-current')).toBe('true')
    await serverHas(panel, cmd('k1'), cmd('k2', { stdout: 'all green' }))
    expect(panel.windowFind('tl-command-detail-stdout').text()).toContain('all green')
    expect(panel.windowFind('tl-command-detail').attributes('aria-label')).toBe('명령 내역 · 2번 · 완료')
  })

  it('follows a command the activity read lists no more also after the list is closed', async () => {
    const run = longRun(201)
    const panel = await mountPanel(run.start)
    await press(panel.find('tl-commands-open'))
    await press(row('k1').get('[data-test="clw-detail"]'))
    await press(new DOMWrapper(inBody('clw')[0]!.element.closest('.ui-modeless-panel')!).get('[data-modeless-action="close"]'))
    expect(inBody('clw')).toHaveLength(0)
    await run.fail(panel)
    expect(panel.windowFind('tl-command-detail').attributes('data-state')).toBe('failed')
  })

  it('follows a command of an earlier message whose line leaves the chat when it ends', async () => {
    const turns = { [A]: [conversationTurn(50, 'user', '이어서'), conversationTurn(51, 'ai', '네')] }
    const running = cmd('k1', { state: 'running', exitCode: null })
    const count: CommandRunActivity = { kind: 'command_run', id: 'command_run:run-1', runId: 'run-1', createdAt: null, total: 1, counts: { running: 1 }, anchor: running.anchor }
    const panel = await mountPanel(chats([count, running], { turns, runCommands: { 'run-1': [cmd('k1')] } }))
    await press(panel.find('tl-commands-open'))
    await press(row('k1').get('[data-test="clw-detail"]'))
    await serverHas(panel, { ...count, counts: { succeeded: 1 } })
    expect(panel.findAll('tl-commands')).toHaveLength(0)
    expect(row('k1').attributes('data-state')).toBe('succeeded')
    expect(panel.windowFind('tl-command-detail').attributes('data-state')).toBe('succeeded')
  })

  it('closes with the list when another chat opens', async () => {
    const panel = await mountPanel(chats([cmd('k1')]))
    await press(panel.find('tl-commands-open'))
    await press(row('k1').get('[data-test="clw-detail"]'))
    expect(inBody('clw').length + inBody('tl-command-detail').length).toBe(2)
    await panelSession(panel.wrapper).selectChat(B)
    await settle()
    expect(inBody('clw').length + inBody('tl-command-detail').length).toBe(0)
  })
})
