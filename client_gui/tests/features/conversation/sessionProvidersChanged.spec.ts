import { describe, expect, it, onTestFinished } from 'vitest'
import { emitAiProvidersChanged } from '@shared/aiProvidersChanged'
import { createConversationSession } from '@/features/conversation/conversationSession'
import type { ConversationSource } from '@/features/conversation/conversationSource'
import { createConversationSourceFake } from '@testkit/seed/features/conversation/conversationSourceFake'
import { deferred } from '@testkit/time/deferred'
import { settle } from '@testkit/time/settle'

type Offered = Awaited<ReturnType<ConversationSource['listProviders']>>

const SCOPE = { projectId: 'p', groupId: 'p.m.0001' }
const INITIAL: Offered = { providers: [{ id: 'opus', name: 'Opus 5' }, { id: 'sonnet', name: 'Sonnet 5' }], defaultProviderId: 'opus' }

// A session over a source whose AI list is whatever `offered()` answers when the session reads it.
async function startSession(offered: () => Promise<Offered>) {
  const fake = createConversationSourceFake({}, { listProviders: offered })
  const session = createConversationSession({ source: fake.source })
  onTestFinished(() => session.dispose())
  await session.setScope(SCOPE)
  await settle()
  return { session, ...fake }
}

const listReads = (calls: { method: string }[]) => calls.filter((call) => call.method === 'listProviders').length

describe('the chat AI list when the AI list changes', () => {
  it('refreshes chat additions and renames, keeps a valid pick, falls back on removal, and stops after dispose', async () => {
    let offered: Offered = INITIAL
    const { session, calls } = await startSession(async () => offered)
    session.selectProvider('sonnet')

    offered = { providers: [{ id: 'sonnet', name: 'Renamed' }, { id: 'new', name: 'New AI' }], defaultProviderId: 'new' }
    emitAiProvidersChanged()
    await settle()
    expect(session.state.providers.map((p) => p.name)).toEqual(['Renamed', 'New AI'])
    expect(session.state.selectedProviderId).toBe('sonnet')

    offered = { providers: [{ id: 'new', name: 'New AI' }], defaultProviderId: 'new' }
    emitAiProvidersChanged()
    await settle()
    expect(session.state.selectedProviderId).toBe('new')
    expect(session.state.notice).toMatchObject({ code: 'chat_ai_fallback', detail: 'Renamed' })

    session.dispose()
    const reads = listReads(calls)
    emitAiProvidersChanged()
    await settle()
    expect(listReads(calls)).toBe(reads)
  })

  it('ignores an older chat list response after a second change', async () => {
    let offered: Offered = INITIAL
    const { session, once } = await startSession(async () => offered)
    const older = deferred<Offered>()
    once('listProviders', () => older.promise)

    emitAiProvidersChanged()
    offered = { providers: [{ id: 'latest', name: 'Latest' }], defaultProviderId: 'latest' }
    emitAiProvidersChanged()
    await settle()
    older.resolve({ providers: [{ id: 'old', name: 'Old' }], defaultProviderId: 'old' })
    await settle()

    expect(session.state.providers.map((p) => p.id)).toEqual(['latest'])
  })
})
