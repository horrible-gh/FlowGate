import { describe, expect, it } from 'vitest'
import type { CommandRequestActivity } from '@/features/conversation/types'
import { conversationRequestError, conversationTurn } from '@testkit/seed/features/conversation/conversationSourceFake'
import { callsOf, mountPanel, type MountedPanel } from '@testkit/seed/features/conversation/panelMount'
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

const withCommands = (...activities: CommandRequestActivity[]) => ({
  chats: [{ id: A, title: '빌드 확인', updatedAt: '2026-10-06T09:00:00Z' }],
  turns: { [A]: [conversationTurn(1, 'user', '빌드 돌려 줘', '2026-10-06T08:02:00Z'), conversationTurn(2, 'ai', '돌렸습니다', '2026-10-06T08:03:00Z')] },
  activities: { [A]: activities },
})

const card = (panel: MountedPanel, id: string) => panel.findAll('tl-command').find((node) => node.text().includes(`npm ${id}`))!

describe('command request cards', () => {
  it('approves and rejects a command request in the timeline', async () => {
    const { findAll, calls } = await mountPanel(withCommands(
      cmd('k1', { command: 'git diff', runId: undefined }),
      cmd('k2', { command: 'npm test', runId: undefined }),
    ))
    const [first, second] = findAll('tl-command')
    expect(first.find('[data-test="tl-command-state"]').text()).toBe('승인 대기')
    await first.find('[data-test="tl-command-approve"]').trigger('click')
    await second.find('[data-test="tl-command-reject"]').trigger('click')
    await settle()
    expect(callsOf(calls, 'decideCommand')).toContainEqual([A, 'k1', 'approve'])
    expect(callsOf(calls, 'decideCommand')).toContainEqual([A, 'k2', 'reject'])
    expect(findAll('tl-command').map((node) => node.attributes('data-state'))).toEqual(['approved', 'rejected'])
    expect(findAll('tl-command-approve')).toHaveLength(0)
  })

  it('words each card from the server state and reason and offers a decision only while pending', async () => {
    const panel = await mountPanel(withCommands(
      cmd('pending'),
      cmd('policy', { state: 'rejected', rejectedBy: 'policy' }),
      cmd('user', { state: 'rejected', rejectedBy: 'user' }),
      cmd('expired', { state: 'cancelled', errorCode: 'chat_command_approval_wait_expired' }),
      cmd('lost', { state: 'failed', errorCode: 'chat_command_process_owner_unavailable' }),
      cmd('exit', { state: 'failed', exitCode: 2 }),
      cmd('running', { state: 'running' }),
      cmd('timeout', { state: 'timed_out' }),
    ))
    expect(card(panel, 'pending').find('[data-test="tl-command-state"]').text()).toBe('승인 대기')
    expect(card(panel, 'pending').find('[data-test="tl-command-approve"]').exists()).toBe(true)
    expect(card(panel, 'policy').find('[data-test="tl-command-reason"]').text()).toContain('명령 정책이 거절')
    expect(card(panel, 'user').find('[data-test="tl-command-reason"]').text()).toContain('사용자가 거절')
    expect(card(panel, 'expired').find('[data-test="tl-command-state"]').text()).toBe('취소됨')
    expect(card(panel, 'expired').find('[data-test="tl-command-reason"]').text()).toContain('승인 대기 시간이 지나')
    expect(card(panel, 'lost').find('[data-test="tl-command-reason"]').text()).toContain('프로세스를 잃었습니다')
    expect(card(panel, 'exit').find('[data-test="tl-command-reason"]').text()).toBe('종료 코드 2')
    expect(card(panel, 'running').find('[data-test="tl-command-state"]').text()).toBe('실행 중')
    expect(card(panel, 'timeout').find('[data-test="tl-command-state"]').text()).toBe('시간 초과')
    // Exactly one card, the pending one, can be decided.
    expect(panel.findAll('tl-command-approve')).toHaveLength(1)
  })

  it('hides the decision after a refusal with 403 and says why', async () => {
    const { find, once } = await mountPanel(withCommands(cmd('k1')))
    once('decideCommand', async () => { throw conversationRequestError(403, 'no', 'chat_command_decision_forbidden') })
    await find('tl-command-approve').trigger('click')
    await settle()
    expect(find('tl-command').attributes('data-state')).toBe('pending_approval')
    expect(find('tl-command-approve').exists()).toBe(false)
    expect(find('conv-notice').text()).toContain('결정할 권한이 없습니다')
  })

  it('shows the server state after a 409 with an already handled notice', async () => {
    const { find, data, once } = await mountPanel(withCommands(cmd('k1')))
    once('decideCommand', async () => {
      data.activities[A] = [cmd('k1', { state: 'cancelled', errorCode: 'chat_command_run_finished' })]
      throw conversationRequestError(409, 'finished', 'chat_command_run_finished')
    })
    await find('tl-command-reject').trigger('click')
    await settle()
    expect(find('tl-command').attributes('data-state')).toBe('cancelled')
    expect(find('tl-command-reason').text()).toContain('AI 호출이 끝나')
    expect(find('conv-notice').text()).toContain('이미 처리된')
  })
})
