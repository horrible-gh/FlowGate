import { afterEach, describe, expect, it } from 'vitest'
import { createGitSession, type GitSession } from '@/features/git/gitSession'
import { createGitWorktreeSession, type GitWorktreeSession } from '@/features/git/gitWorktreeSession'
import { newExecution, type GitExecution } from '@/features/git/gitExecution'
import { GIT_GROUP_ID, GIT_PROJECT_ID, createGitSourceFake, manualSleep, type SourceCall } from '@testkit/seed/features/git/gitSourceFake'
import { createWorktreeSourceFake } from '@testkit/seed/features/git/worktreeSourceFake'
import { fakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'

// The durable Git execution observer: one submission, the server's result restored after a Flow switch, polling that stops with the session.

const sessions: Array<{ git: GitSession; wt: GitWorktreeSession }> = []
afterEach(() => {
  for (const s of sessions.splice(0)) {
    s.wt.dispose()
    s.git.dispose()
  }
})

const count = (fake: { calls: SourceCall[] }, method: string) => fake.calls.filter((call) => call.method === method).length

function setup() {
  const server = new Map<string, GitExecution>()
  let resolve!: (value: GitExecution) => void
  const accepted = new Promise<GitExecution>((r) => {
    resolve = r
  })
  const fake = createWorktreeSourceFake(
    {},
    {
      startExecution: async (gid: string) => {
        const run = { ...newExecution('push', 'v0.2'), jobId: 'durable-a' }
        server.set(gid, run)
        return accepted
      },
      loadExecution: async (gid: string) => server.get(gid) ?? null,
    },
  )
  const source = createGitSourceFake({}, { worktree: fake.source })
  const git = createGitSession({ source: source.source, sleep: manualSleep().sleep })
  const wt = createGitWorktreeSession({ git, source: source.source })
  sessions.push({ git, wt })
  return { git, wt, fake, server, resolve }
}

describe('durable Git execution observer', () => {
  it('submits once, survives a Flow switch and restores the server result without replaying mutations', async () => {
    const t = setup()
    t.git.setContext(GIT_PROJECT_ID, { groupId: GIT_GROUP_ID, name: 'A' })
    await settle(2)
    const request = t.wt.execute('push')
    expect(count(t.fake, 'startExecution')).toBe(1)
    t.git.setContext(GIT_PROJECT_ID, { groupId: 'p.m.0002', name: 'B' })
    await settle(2)
    const done: GitExecution = { ...t.server.get(GIT_GROUP_ID)!, status: 'complete', cursor: 4, completed: ['commit', 'update', 'merge', 'push'] }
    t.server.set(GIT_GROUP_ID, done)
    t.resolve(done)
    await request
    expect(t.wt.state.execution).toBeNull()
    t.git.setContext(GIT_PROJECT_ID, { groupId: GIT_GROUP_ID, name: 'A' })
    await settle(2)
    expect(t.wt.state.execution?.jobId).toBe('durable-a')
    expect(t.wt.state.execution?.status).toBe('complete')
    expect(count(t.fake, 'startExecution')).toBe(1)
    expect(count(t.fake, 'stage')).toBe(0)
    expect(count(t.fake, 'commit')).toBe(0)
    expect(count(t.fake, 'manualMerge')).toBe(0)
    expect(count(t.fake, 'pushMergeResult')).toBe(0)
  })

  it('restores a running job in a new session and stops polling on disposal', async () => {
    const clock = fakeClock()
    const t = setup()
    t.server.set(GIT_GROUP_ID, { ...newExecution('merge', 'v0.2'), jobId: 'before-reload' })
    t.git.setContext(GIT_PROJECT_ID, { groupId: GIT_GROUP_ID, name: 'A' })
    await settle(2)
    expect(t.wt.state.execution?.status).toBe('running')
    expect(count(t.fake, 'startExecution')).toBe(0)
    await clock.advance(2600)
    expect(count(t.fake, 'loadExecution')).toBeGreaterThan(1)
    t.wt.dispose()
    const reads = count(t.fake, 'loadExecution')
    await clock.advance(6000)
    expect(count(t.fake, 'loadExecution')).toBe(reads)
  })
})
