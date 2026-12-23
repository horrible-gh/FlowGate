import { describe, expect, it } from 'vitest'
import type { CommandRequestActivity, ConversationActivity } from '@/features/conversation/types'
import { conversationRequestError, conversationTurn } from '@testkit/seed/features/conversation/conversationSourceFake'
import { callsOf, mountPanel, panelSession } from '@testkit/seed/features/conversation/panelMount'
import { fakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'

const A = 'p.m.0001.0002-CH'

const cmd = (id: string, extra: Partial<CommandRequestActivity> = {}): CommandRequestActivity => ({
  kind: 'command',
  id,
  runId: 'run-1',
  createdAt: null,
  command: `npm ${id}`,
  state: 'pending_approval',
  anchor: { seq: 2, position: 'before', state: 'reply' },
  ...extra,
})

const withCommands = (...activities: ConversationActivity[]) => ({
  chats: [{ id: A, title: '빌드 확인', updatedAt: '2026-10-06T09:00:00Z' }],
  turns: { [A]: [conversationTurn(1, 'user', '빌드 돌려 줘', '2026-10-06T08:02:00Z'), conversationTurn(2, 'ai', '돌렸습니다', '2026-10-06T08:03:00Z')] },
  activities: { [A]: activities },
})

describe('the command line of an AI run', () => {
  it('draws one line for a hundred commands, without their text, exit code or output', async () => {
    const commands = Array.from({ length: 100 }, (_, i) => cmd(`k${i}`, { state: 'succeeded', exitCode: 0, stdout: `output ${i}` }))
    const { find, findAll } = await mountPanel(withCommands(...commands))
    expect(findAll('tl-commands')).toHaveLength(1)
    expect(find('tl-commands').attributes('data-state')).toBe('done')
    expect(find('tl-commands-text').text()).toBe('명령 100개 실행')
    expect(find('conv-log').text()).not.toMatch(/npm k|output|종료 코드/)
  })

  it('words running, waiting and done, counts failures and leaves rejected commands out of the done count', async () => {
    const done = [cmd('ok', { state: 'succeeded' }), cmd('bad', { state: 'failed', exitCode: 2 }), cmd('slow', { state: 'timed_out' }),
      cmd('no', { state: 'rejected', rejectedBy: 'user' }), cmd('gone', { state: 'cancelled' })]
    const { wrapper, data, find } = await mountPanel(withCommands(...done))
    const show = async (...commands: CommandRequestActivity[]) => {
      data.activities[A] = commands
      await panelSession(wrapper).recover({ activities: true })
      await settle()
      return [find('tl-commands').attributes('data-state'), find('tl-commands-text').text()]
    }
    expect(find('tl-commands-text').text()).toBe('명령 4개 실행')
    expect(find('tl-commands-failed').text()).toBe('실패 2')
    expect(find('tl-commands-rejected').text()).toBe('거절 1')
    expect(await show(...done, cmd('now', { state: 'running' }))).toEqual(['running', '명령 실행 중 · 6개'])
    expect(await show(...done, cmd('ask'))).toEqual(['waiting', '명령 승인 대기 · 끝난 명령 5개'])
    expect(find('tl-commands-failed').text()).toBe('실패 2')
  })

  it('stays running between two commands until the AI run ends', async () => {
    const { find, findAll } = await mountPanel({ ...withCommands(cmd('k1', { state: 'succeeded' })), activeRun: 'run-1', runs: { 'run-1': ['running'] } })
    expect(find('tl-commands').attributes('data-state')).toBe('running')
    expect(find('tl-commands-text').text()).toBe('명령 실행 중 · 1개')
    expect(findAll('tl-commands-failed')).toHaveLength(0)
  })

  it('has no line for a run without commands and one line per command that names no run', async () => {
    const { findAll } = await mountPanel(withCommands(cmd('k1', { runId: null, state: 'succeeded' }), cmd('k2', { runId: null, state: 'succeeded' })))
    expect(findAll('tl-commands-text').map((node) => node.text())).toEqual(['명령 1개 실행', '명령 1개 실행'])
    const empty = await mountPanel(withCommands())
    expect(empty.findAll('tl-commands')).toHaveLength(0)
  })

  it('shows the server count of runs the chat holds only in part or not at all', async () => {
    const run = (runId: string, total: number, failed: number): ConversationActivity => ({
      kind: 'command_run', id: `command_run:${runId}`, runId, createdAt: null, total, counts: { succeeded: total - failed, failed },
      anchor: { seq: 2, position: 'before', state: 'reply' },
    })
    const { findAll } = await mountPanel(withCommands(run('run-0', 70, 0), run('run-1', 230, 3), cmd('k229', { state: 'succeeded' }), cmd('k230', { state: 'succeeded' })))
    expect(findAll('tl-commands').map((node) => node.text())).toEqual([
      expect.stringContaining('명령 70개 실행'), expect.stringMatching(/명령 230개 실행\s*실패 3/),
    ])
  })
})

describe('deciding a command in the chat', () => {
  it('shows the waiting commands in full, the oldest first, and counts each decision at once', async () => {
    const clock = fakeClock()
    const long = `npm test -- ${'--reporter=verbose '.repeat(12)}--last`
    const { find, findAll, calls, windowFind } = await mountPanel(withCommands(cmd('k0', { state: 'succeeded' }), cmd('k1', { command: long }), cmd('k2')))
    expect(findAll('tl-command-approval')).toHaveLength(1)
    expect(find('tl-command-text').text()).toBe(long)
    await clock.advance(400)
    await find('tl-command-approve').trigger('click')
    await settle()
    expect(find('tl-command-text').text()).toBe('npm k2')
    await clock.advance(400)
    await find('tl-command-reject').trigger('click')
    await settle()
    expect(callsOf(calls, 'decideCommand')).toEqual([[A, 'k1', 'approve'], [A, 'k2', 'reject']])
    expect(find('tl-command-approval').exists()).toBe(false)
    expect(find('tl-commands-text').text()).toBe('명령 실행 중 · 3개')
    expect(find('tl-commands-rejected').text()).toBe('거절 1')
    expect(windowFind('clw').exists()).toBe(false)
  })

  it('shows and decides a waiting command that 200 newer ones follow, before the waiting ones after it', async () => {
    const clock = fakeClock()
    const newer = Array.from({ length: 200 }, (_, i) => cmd(`n${i + 1}`, { state: 'succeeded' }))
    const count: ConversationActivity = {
      kind: 'command_run', id: 'command_run:run-1', runId: 'run-1', createdAt: null, total: 260, counts: { succeeded: 258, pending_approval: 2 }, anchor: newer[0]!.anchor,
    }
    // The server lists an open command also when it is older than the newest 200.
    const { find, calls, data, windowFind } = await mountPanel(withCommands(count, cmd('old', { command: 'npm run first' }), ...newer.slice(1), cmd('last')))
    expect(find('tl-commands-text').text()).toBe('명령 승인 대기 · 끝난 명령 258개')
    expect(find('tl-command-text').text()).toBe('npm run first')
    await clock.advance(400)
    await find('tl-command-approve').trigger('click')
    await settle()
    expect(find('tl-command-text').text()).toBe('npm last')
    data.activities[A] = [{ ...count, counts: { succeeded: 259, pending_approval: 1 } }, ...newer.slice(1), cmd('last')]
    await clock.advance(400)
    await find('tl-command-reject').trigger('click')
    await settle()
    expect(callsOf(calls, 'decideCommand')).toEqual([[A, 'old', 'approve'], [A, 'last', 'reject']])
    expect(find('tl-command-approval').exists()).toBe(false)
    expect(windowFind('clw').exists()).toBe(false)
  })

  it('takes no press in the first 0.4 seconds of each new command', async () => {
    const clock = fakeClock()
    const { find, calls } = await mountPanel(withCommands(cmd('k1'), cmd('k2')))
    const press = () => find('tl-command-approve').trigger('click')
    await press()
    await clock.advance(399)
    expect(find('tl-command-reject').attributes('disabled')).toBeDefined()
    await clock.advance(1)
    expect(find('tl-command-reject').attributes('disabled')).toBeUndefined()
    await press()
    await settle()
    // The second press of a double click lands on the next command.
    await press()
    await settle()
    expect(callsOf(calls, 'decideCommand')).toEqual([[A, 'k1', 'approve']])
    expect(find('tl-command-text').text()).toBe('npm k2')
  })

  it('hides the decision after a refusal with 403 and says why', async () => {
    const clock = fakeClock()
    const { find, once } = await mountPanel(withCommands(cmd('k1')))
    once('decideCommand', async () => { throw conversationRequestError(403, 'no', 'chat_command_decision_forbidden') })
    await clock.advance(400)
    await find('tl-command-approve').trigger('click')
    await settle()
    expect(find('tl-commands').attributes('data-state')).toBe('waiting')
    expect(find('tl-command-approve').exists()).toBe(false)
    expect(find('conv-notice').text()).toContain('결정할 권한이 없습니다')
  })

  it('shows the server state after a 409 with an already handled notice', async () => {
    const clock = fakeClock()
    const { find, data, once } = await mountPanel(withCommands(cmd('k1')))
    once('decideCommand', async () => {
      data.activities[A] = [cmd('k1', { state: 'cancelled', errorCode: 'chat_command_run_finished' })]
      throw conversationRequestError(409, 'finished', 'chat_command_run_finished')
    })
    await clock.advance(400)
    await find('tl-command-reject').trigger('click')
    await settle()
    expect(find('tl-commands').attributes('data-state')).toBe('done')
    expect(find('tl-command-approval').exists()).toBe(false)
    expect(find('conv-notice').text()).toContain('이미 처리된')
  })
})
