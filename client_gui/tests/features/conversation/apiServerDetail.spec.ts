import { describe, expect, it, onTestFinished } from 'vitest'
import { ConversationRequestError, createChat, decideCommand, issueChatMention } from '@/features/conversation/api'
import { call } from '@/features/conversation/apiRequest'
import { createConversationSession } from '@/features/conversation/conversationSession'
import { apiFake } from '@testkit/network/apiFake'
import { httpError, networkError } from '@testkit/network/httpErrors'
import { createConversationSourceFake } from '@testkit/seed/features/conversation/conversationSourceFake'
import { restoreConnection } from '@testkit/seed/shared/connectionRestore'
import { fakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'

const SCOPE = { projectId: 'p', groupId: 'p.m.0001' }
const CHAT = 'p.m.0001.0002-CH'
const ARCHIVED = 'The group is archived; restore it before creating a chat.'
const CREATE = 'POST /api/v1/conversations'

const refused = (status: number, code: string, message: string) => httpError(status, { ok: false, error: { code, message } })
const failure = (promise: Promise<unknown>) => promise.then(() => null, (error: unknown) => error as ConversationRequestError)

describe('a server diagnostic is told apart by where it came from', () => {
  it('keeps the message the response body carries', async () => {
    apiFake.on(CREATE, refused(409, 'group_archived', ARCHIVED))
    const error = await failure(createChat(SCOPE, '새 채팅'))
    expect(error).toBeInstanceOf(ConversationRequestError)
    expect(error!.message).toBe(ARCHIVED)
    expect(error!.status).toBe(409)
    expect(error!.code).toBe('group_archived')
  })

  it('keeps the body message when the thrown Error repeats it', async () => {
    const repeated = Object.assign(new Error(ARCHIVED), {
      isAxiosError: true,
      response: { status: 409, data: { ok: false, error: { code: 'group_archived', message: ARCHIVED } } },
    })
    const error = await failure(call(() => Promise.reject(repeated)))
    expect(error).toBeInstanceOf(ConversationRequestError)
    expect(error!.message).toBe(ARCHIVED)
    expect(error!.status).toBe(409)
    expect(error!.code).toBe('group_archived')
  })

  it('drops the transport line, a code repeated as the message and a network failure', async () => {
    const clock = fakeClock()
    apiFake.on(CREATE, httpError(502, {}), refused(409, 'group_archived', 'group_archived'), networkError())
    expect((await failure(createChat(SCOPE, 'x')))!.message).toBe('')
    expect((await failure(createChat(SCOPE, 'x')))!.message).toBe('')
    const network = await failure(createChat(SCOPE, 'x'))
    expect(network!.message).toBe('')
    expect(network!.status).toBeNull()
    // The bad gateway and the dropped connection started the recovery probe.
    await restoreConnection(clock)
  })
})

describe('a check the app makes itself carries no words', () => {
  it('has no words for an answer without doc_id, request id or mention, and for an id that is not a document id', async () => {
    apiFake.on(CREATE, apiFake.ok({}))
    apiFake.on('POST /api/v1/chat-commands/:id/decision', apiFake.ok({}))
    apiFake.on('POST /api/v1/token/issue', apiFake.ok({}))
    for (const request of [
      () => createChat(SCOPE, '새 채팅'),
      () => decideCommand(CHAT, 'k1', 'approve'),
      () => issueChatMention(CHAT),
    ]) {
      const error = await failure(request())
      expect(error).toBeInstanceOf(ConversationRequestError)
      expect(error).toMatchObject({ message: '', status: null, code: null })
    }
    expect(apiFake.sequence()).toEqual([CREATE, 'POST /api/v1/chat-commands/k1/decision', 'POST /api/v1/token/issue'])

    const notAnId = await failure(issueChatMention('not-a-document-id'))
    await settle()
    expect(notAnId).toBeInstanceOf(ConversationRequestError)
    expect(notAnId).toMatchObject({ message: '', status: null, code: null })
    expect(apiFake.requests).toHaveLength(3)
  })

  it('shows the session notices of create and decision without any detail', async () => {
    apiFake.on(CREATE, apiFake.ok({}))
    apiFake.on('POST /api/v1/chat-commands/:id/decision', apiFake.ok({}))
    const fake = createConversationSourceFake(
      {
        chats: [{ id: CHAT, title: '빌드 확인', updatedAt: '2026-10-06T08:00:00Z' }],
        activities: { [CHAT]: [{ kind: 'command', id: 'k1', createdAt: null, command: 'x', state: 'pending_approval' }] },
      },
      { createChat, decideCommand },
    )
    const session = createConversationSession({ source: fake.source })
    onTestFinished(() => session.dispose())
    await session.setScope(SCOPE)
    await settle(2)

    expect(await session.createChat('새 채팅')).toBe(false)
    expect(session.state.notice).toMatchObject({ code: 'create_failed', detail: '' })
    await session.decideCommand('k1', 'approve')
    await settle()
    // The decision failure is a line of the chat's history, also without words.
    expect(session.state.activities.find((a) => a.kind === 'status')).toMatchObject({ code: 'command_decision_failed', text: null })
  })
})
