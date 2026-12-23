import { DOMWrapper, type VueWrapper } from '@vue/test-utils'
import { describe, expect, it } from 'vitest'
import { ConversationPanel } from '@/features/conversation'
import { RUN_POLL_MS } from '@/features/conversation/conversationSession'
import { mountApp } from '@testkit/mount/mountApp'
import { apiFake } from '@testkit/network/apiFake'
import { HTTP_CHAT, HTTP_GROUP, HTTP_PROJECT, serveHttpPanel } from '@testkit/seed/features/conversation/recoveryHttpServer'
import { fakeClock, type FakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'

// The panel with its own HTTP source, against an in-memory server behind the shared request client: a pending command
// shows up within one polling tick, its decision goes out and the same run carries on, the run change and its stored
// file diff arrive after the run, a reopen restores the server state, and a new chat is a standalone chat made through
// POST /conversations during the run, never through next-empty.

async function mountPanel() {
  const { wrapper } = await mountApp(ConversationPanel, { props: { projectId: HTTP_PROJECT, groupId: HTTP_GROUP } })
  await settle(2)
  return wrapper
}

const requests = (method: string, path: RegExp) => apiFake.requests.filter((request) => request.method === method && path.test(request.path))
const part = (wrapper: VueWrapper, name: string) => wrapper.find(`[data-test="${name}"]`)

/** One AI-run polling tick of the session. */
async function tick(clock: FakeClock): Promise<void> {
  await clock.advance(RUN_POLL_MS)
  await settle(2)
}

describe('the conversation panel over its own HTTP source', () => {
  it('walks a pending command, its approval, the same run carrying on, and the run change with its file diff', async () => {
    const server = serveHttpPanel()
    const clock = fakeClock()
    const wrapper = await mountPanel()
    expect(requests('GET', /^\/api\/v1\/chat-activity\//)).toHaveLength(1)

    await part(wrapper, 'conv-more-btn').trigger('click')
    await part(wrapper, 'conv-invoke-ai').trigger('click')
    await settle(2)
    expect(requests('POST', /^\/api\/v1\/ai-invoke\/start$/)).toHaveLength(1)

    // The model asks to run a command; the server holds it for approval.
    server.commands.push({
      request_id: 'req-1',
      ai_run_id: 'run-1',
      doc_id: HTTP_CHAT,
      command: 'npm run build',
      program: 'npm',
      args: ['run', 'build'],
      cwd: 'client_gui',
      status: 'pending_approval',
      rejected_by: null,
      error_code: null,
      anchor_seq: 1,
      anchor_position: 'after',
      anchor_state: 'run_start',
      created_at: '2026-10-06T08:02:00Z',
    })
    await tick(clock)
    expect(part(wrapper, 'tl-commands').attributes('data-state')).toBe('waiting')
    expect(part(wrapper, 'tl-command-text').text()).toBe('npm run build')

    await clock.advance(400)
    await part(wrapper, 'tl-command-approve').trigger('click')
    await settle(2)
    const [decision] = requests('POST', /\/decision$/)
    expect(decision!.path).toBe('/api/v1/chat-commands/req-1/decision')
    expect(decision!.body).toEqual({ decision: 'approve' })
    expect(part(wrapper, 'tl-commands').attributes('data-state')).toBe('running')
    expect(part(wrapper, 'tl-command-approval').exists()).toBe(false)

    // The same live run runs the command and keeps going; no new run is started.
    server.commands[0]!.status = 'running'
    await tick(clock)
    expect(part(wrapper, 'tl-commands').attributes('data-state')).toBe('running')
    expect(requests('POST', /^\/api\/v1\/ai-invoke\/start$/)).toHaveLength(1)

    // The run answers and ends; its change lands after the reply.
    Object.assign(server.commands[0]!, { status: 'succeeded', exit_code: 0, anchor_seq: 2, anchor_position: 'before', anchor_state: 'reply' })
    server.turns[HTTP_CHAT]!.push({ seq: 2, speaker: 'ai', source_run_id: 'run-1', body: '빌드가 통과했습니다', created_at: '2026-10-06T08:05:00Z' })
    server.changes.push({
      run_id: 'run-1',
      doc_id: HTTP_CHAT,
      files_changed: 1,
      insertions: 1,
      deletions: 1,
      files: [{ path: 'client_gui/build.txt', status: 'M', insertions: 1, deletions: 1 }],
      anchor_seq: 2,
      anchor_position: 'after',
      anchor_state: 'reply',
      created_at: '2026-10-06T08:05:01Z',
    })
    server.run!.status = 'finished'
    await tick(clock)
    await tick(clock)
    const order = part(wrapper, 'conv-log')
      .findAll('[data-test="tl-message"], [data-test="tl-commands"], [data-test="tl-change"]')
      .map((node) => node.attributes('data-test'))
    expect(order).toEqual(['tl-message', 'tl-commands', 'tl-message', 'tl-change'])
    expect(part(wrapper, 'tl-commands').attributes('data-state')).toBe('done')
    expect(part(wrapper, 'conv-send').classes()).not.toContain('is-stop')

    await part(wrapper, 'tl-change-file').trigger('click')
    await settle(2)
    const diffReads = requests('GET', /\/runs\/run-1\/diff$/)
    expect(diffReads.at(-1)?.query).toEqual({ path: 'client_gui/build.txt' })
    const diffWindow = new DOMWrapper(document.body).find('[data-test="rc-window"]')
    expect(diffWindow.find('[data-test="rc-diff-lines"]').findAll('.rc-diff-line').map((line) => line.attributes('data-kind'))).toEqual(['context', 'del', 'add'])
    expect(part(wrapper, 'conv-log').find('[data-test="rc-diff"]').exists()).toBe(false)
    // The read goes to the stored diff of the run.
    expect(diffReads.at(-1)?.path).toBe(`/api/v1/chat-activity/${encodeURIComponent(HTTP_CHAT)}/runs/run-1/diff`)
  })

  it('reads the activity again in a reopened panel and shows the server state', async () => {
    const server = serveHttpPanel()
    server.commands.push({
      request_id: 'req-7',
      ai_run_id: 'run-1',
      doc_id: HTTP_CHAT,
      command: 'git status',
      status: 'pending_approval',
      anchor_seq: 1,
      anchor_position: 'after',
      anchor_state: 'run_start',
    })
    const first = await mountPanel()
    expect(part(first, 'tl-commands').attributes('data-state')).toBe('waiting')
    first.unmount()
    server.commands[0]!.status = 'cancelled'
    server.commands[0]!.error_code = 'chat_command_approval_wait_expired'
    const second = await mountPanel()
    expect(part(second, 'tl-commands').attributes('data-state')).toBe('done')
    expect(part(second, 'tl-command-approval').exists()).toBe(false)
    await part(second, 'tl-commands-open').trigger('click')
    await settle()
    const body = new DOMWrapper(document.body)
    expect(body.get('[data-test="clw-row"]').attributes('data-state')).toBe('cancelled')
    await body.get('[data-test="clw-error"]').trigger('click')
    await settle()
    expect(body.get('[data-test="tl-command-detail-error"]').text()).toContain('승인 대기 시간이 지나')
  })

  it('makes a standalone chat through POST /conversations on the first send during an AI run, never next-empty', async () => {
    serveHttpPanel()
    fakeClock()
    const wrapper = await mountPanel()
    await part(wrapper, 'conv-more-btn').trigger('click')
    await part(wrapper, 'conv-invoke-ai').trigger('click')
    await settle(2)
    expect(part(wrapper, 'conv-send').classes()).toContain('is-stop')

    await part(wrapper, 'conv-new-btn').trigger('click')
    await settle(2)
    // The new-chat button alone stores nothing.
    expect(requests('POST', /^\/api\/v1\/conversations$/)).toHaveLength(0)
    expect((part(wrapper, 'conv-title-input').element as HTMLInputElement).value).toBe('새 대화')

    await part(wrapper, 'conv-input').setValue('빌드가 왜 실패했지?')
    await part(wrapper, 'conv-composer').trigger('submit')
    await settle(3)
    const [create] = requests('POST', /^\/api\/v1\/conversations$/)
    expect(create!.body).toEqual({
      project_id: HTTP_PROJECT, group_id: HTTP_GROUP, title: '새 대화', auto_title: true,
      client_request_id: expect.stringMatching(/^chat-[A-Za-z0-9._:-]{8,}$/),
    })
    expect(apiFake.requests.some((request) => /next-empty/.test(request.path))).toBe(false)
    // The list is read again and the new chat opens with its own (empty) activity.
    expect(requests('GET', /^\/api\/v1\/documents$/).length).toBeGreaterThanOrEqual(2)
    expect(requests('GET', /^\/api\/v1\/chat-activity\//).at(-1)?.path).toBe(`/api/v1/chat-activity/${HTTP_GROUP}.0012-CH`)
    const [sent] = requests('POST', /\/conversation\/turn$/)
    expect(sent!.path).toBe(`/api/v1/documents/${HTTP_GROUP}.0012-CH/conversation/turn`)
    expect(sent!.body).toMatchObject({ body: '빌드가 왜 실패했지?' })
    // Then, once, the AI title on the provider picked in the composer.
    const titled = requests('POST', /\/auto-title$/)
    expect(titled).toHaveLength(1)
    expect(titled[0]!.path).toBe(`/api/v1/conversations/${HTTP_GROUP}.0012-CH/auto-title`)
    expect(titled[0]!.body).toEqual({ provider_id: 'opus' })
    expect((part(wrapper, 'conv-title-input').element as HTMLInputElement).value).toBe('빌드 실패 원인')
  })
})
