// flowgate.v02test.0128 — 「푸시까지」 never reached the server on a plain-http origin (http://flowgate.test2): the run's
// request id came from crypto.randomUUID(), which a browser only offers in a secure context (https / localhost), so
// the click ended in 「요청이 실패했습니다. ()」. The run now takes its id from the shared randomUuid().
import { flushPromises } from '@vue/test-utils'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { createGitSession, type GitSession } from '@/features/git/gitSession'
import { createGitWorktreeSession, type GitWorktreeSession } from '@/features/git/gitWorktreeSession'
import { newExecution, type GitExecution } from '@/features/git/gitExecution'
import { G, P, createFakeGitSource, manualSleep } from './fakeGitSource'
import { createFakeWorktreeSource } from './fakeWorktreeSource'

const sessions: Array<{ git: GitSession; wt: GitWorktreeSession }> = []
afterEach(() => {
  for (const s of sessions.splice(0)) { s.wt.dispose(); s.git.dispose() }
  vi.unstubAllGlobals()
})

describe('0128 run start on an insecure (plain-http) origin', () => {
  it('sends a UUID request id although crypto.randomUUID is missing', async () => {
    const real = globalThis.crypto
    // What Chrome leaves on http://<LAN host>: getRandomValues only.
    vi.stubGlobal('crypto', { getRandomValues: real.getRandomValues.bind(real) })
    expect((globalThis.crypto as { randomUUID?: unknown }).randomUUID).toBeUndefined()
    const run: GitExecution = { ...newExecution('push', 'v0.2'), jobId: 'insecure-1' }
    let started = false
    const startExecution = vi.fn(async () => { started = true; return run })
    const fake = createFakeWorktreeSource({}, { startExecution, loadExecution: vi.fn(async () => started ? run : null) })
    const source = createFakeGitSource({}, { worktree: fake.source })
    const git = createGitSession({ source: source.source, sleep: manualSleep().sleep })
    const wt = createGitWorktreeSession({ git, source: source.source })
    sessions.push({ git, wt })
    git.setContext(P, { groupId: G, name: 'A' })
    await flushPromises()
    await wt.execute('push')
    await flushPromises()
    expect(startExecution).toHaveBeenCalledTimes(1)
    const input = (startExecution.mock.calls[0] as unknown[])[1] as { request_id: string }
    expect(input.request_id).toMatch(/^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/)
    expect(wt.state.execution?.jobId).toBe('insecure-1')
  })
})
