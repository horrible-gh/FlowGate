import { DOMWrapper, type VueWrapper } from '@vue/test-utils'
import { describe, expect, it } from 'vitest'
import { toCommand } from '@/features/conversation/api'
import CommandDetailWindow from '@/features/conversation/CommandDetailWindow.vue'
import { mountApp } from '@testkit/mount/mountApp'
import { settle } from '@testkit/time/settle'
import type { CommandRequestActivity } from '@/features/conversation/types'

// The detail window shows the full command, stdout / stderr, the exit code and the error of one command, in any state.
let wrapper: VueWrapper | null = null

const LONG = `npm run test -- ${'--reporter=verbose '.repeat(12)}--grep "a b"`

const cmd = (extra: Partial<CommandRequestActivity> = {}): CommandRequestActivity => ({
  kind: 'command',
  id: 'req-1',
  runId: 'run-1',
  createdAt: null,
  command: LONG,
  cwd: 'client_gui',
  state: 'succeeded',
  startedAt: '2026-11-07T11:00:00Z',
  exitCode: 0,
  durationMs: 1530,
  stdout: 'line 1\nline 2\n<b>not html</b>',
  stderr: '',
  stdoutTruncated: false,
  stderrTruncated: false,
  ...extra,
})

async function mountDetail(command: CommandRequestActivity, errorFirst = false) {
  wrapper = (await mountApp(CommandDetailWindow, { props: { command, number: 3, errorFirst, requestVersion: 1 } })).wrapper
  await settle()
}

const find = (sel: string) => new DOMWrapper(document.body).find(`[data-test="${sel}"]`)
const partOrder = () => new DOMWrapper(document.body).findAll('[data-test="tl-command-detail-meta"], [data-test="tl-command-detail-error"], [data-test="tl-command-detail-stdout"], [data-test="tl-command-detail-stderr"]')
  .map((node) => node.attributes('data-test')!.replace('tl-command-detail-', ''))

describe('command detail window', () => {
  it('names the command number and its state in the title for every state', async () => {
    for (const [state, name] of [['pending_approval', '승인 대기'], ['running', '실행 중'], ['succeeded', '완료'], ['failed', '실패'], ['cancelled', '취소됨'], ['rejected', '거절됨']] as const) {
      await mountDetail(cmd({ state }))
      expect(find('tl-command-detail').attributes('aria-label')).toBe(`명령 내역 · 3번 · ${name}`)
      expect(find('tl-command-detail-state').text()).toBe(name)
      wrapper!.unmount()
    }
  })

  it('puts the error and stderr first only when opened from the error button', async () => {
    const failed = cmd({ state: 'failed', exitCode: 2, stderr: 'boom' })
    await mountDetail(failed)
    expect(partOrder()).toEqual(['meta', 'error', 'stdout', 'stderr'])
    expect(find('tl-command-detail-error').text()).toBe('종료 코드 2')
    wrapper!.unmount()
    await mountDetail(failed, true)
    expect(partOrder()).toEqual(['error', 'stderr', 'meta', 'stdout'])
  })

  it('shows the full command, the directory, exit code 0, duration and both streams as text', async () => {
    await mountDetail(cmd())
    expect(find('tl-command-detail-command').text()).toBe(LONG)
    expect(find('tl-command-detail-cwd').text()).toBe('client_gui')
    expect(find('tl-command-detail-exit').text()).toBe('0')
    expect(find('tl-command-detail-duration').text()).toBe('1.53 s')
    const out = find('tl-command-detail-stdout')
    expect(out.find('pre').element.textContent).toBe('line 1\nline 2\n<b>not html</b>')
    expect(out.find('b').exists()).toBe(false)
    expect(find('tl-command-detail-stderr').text()).toContain('(출력 없음)')
    expect(find('tl-command-detail-error').exists()).toBe(false)
  })

  it('shows a failure with its exit code, stderr, the error wording with its code and the cut marks', async () => {
    await mountDetail(cmd({
      state: 'failed', exitCode: 2, stdout: 'partial', stderr: 'boom\nstack',
      stdoutTruncated: true, stderrTruncated: true, errorCode: 'chat_command_internal_error',
    }))
    expect(find('tl-command-detail-exit').text()).toBe('2')
    expect(find('tl-command-detail-stderr').find('pre').element.textContent).toBe('boom\nstack')
    expect(find('tl-command-detail-error').text()).toBe('실행 중 서버 오류가 발생했습니다. (chat_command_internal_error)')
    expect(find('tl-command-detail-stdout-truncated').exists()).toBe(true)
    expect(find('tl-command-detail-stderr-truncated').exists()).toBe(true)
  })

  it('names a timeout, a rejection and an unknown code; a command that never ran has no output', async () => {
    await mountDetail(cmd({ state: 'timed_out', timedOut: true, exitCode: null }))
    expect(find('tl-command-detail-exit').text()).toBe('없음')
    expect(find('tl-command-detail-error').text()).toContain('제한 시간을 넘어')
    wrapper!.unmount()

    await mountDetail(cmd({ state: 'rejected', rejectedBy: 'policy', startedAt: null, exitCode: null, durationMs: null, stdout: '', stderr: '' }))
    expect(find('tl-command-detail-error').text()).toContain('명령 정책이 거절')
    expect(find('tl-command-detail-no-output').text()).toBe('실행되지 않아 결과가 없습니다.')
    expect(find('tl-command-detail-stdout').exists()).toBe(false)
    wrapper!.unmount()

    await mountDetail(cmd({ state: 'failed', errorCode: 'chat_command_something_new', startedAt: null, stdout: '', stderr: 'refused by policy' }))
    expect(find('tl-command-detail-error').text()).toBe('chat_command_something_new')
    expect(find('tl-command-detail-stderr').text()).toContain('refused by policy')
  })

  it('tells a running command apart from an empty output and follows the server update', async () => {
    await mountDetail(cmd({ state: 'running', exitCode: null, durationMs: null, stdout: '', stderr: '' }))
    expect(find('tl-command-detail-no-output').text()).toBe('실행 중입니다. 끝나면 결과가 표시됩니다.')
    await wrapper!.setProps({ command: cmd({ state: 'succeeded', stdout: 'done' }) })
    expect(find('tl-command-detail').exists()).toBe(true)
    expect(find('tl-command-detail-stdout').text()).toContain('done')
    expect(find('tl-command-detail-exit').text()).toBe('0')
  })

  it('keeps the server output fields in the adapter', () => {
    const c = toCommand({
      request_id: 'req-1', program: 'npm', args: ['test'], status: 'failed', exit_code: 1,
      started_at: '2026-11-07T11:00:00Z', stdout_tail: 'out', stderr_tail: 'err', stdout_truncated: true, stderr_truncated: false,
    })
    expect(c).toMatchObject({
      startedAt: '2026-11-07T11:00:00Z', stdout: 'out', stderr: 'err', stdoutTruncated: true, stderrTruncated: false, exitCode: 1,
    })
    const pending = toCommand({ request_id: 'req-2', program: 'npm', status: 'pending_approval' })
    expect(pending).toMatchObject({ startedAt: null, stdout: null, stderr: null, stdoutTruncated: false, stderrTruncated: false })
  })
})
