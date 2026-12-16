// Session wiring for the Group worktree specs: in-memory git and worktree sources under a git session and a worktree session.
import type { ProjectGitStatus } from '@/features/project'
import type { GitSource } from '@/features/git'
import type { GitWorktreeSource } from '@/features/git/gitSource'
import type { GitCenterDiffRefresh } from '@/features/git/types'
import { createGitSession, type GitSession } from '@/features/git/gitSession'
import { createGitWorktreeSession, type GitWorktreeSession } from '@/features/git/gitWorktreeSession'
import { createGitSourceFake, GIT_GROUP_ID, GIT_PROJECT_ID, manualSleep, type RecordedSource } from '@testkit/seed/features/git/gitSourceFake'
import { createWorktreeSourceFake, type WorktreeFakeState } from '@testkit/seed/features/git/worktreeSourceFake'
import { deferred } from '@testkit/time/deferred'
import { settle } from '@testkit/time/settle'

export { GIT_GROUP_ID as G, GIT_PROJECT_ID as P }

export type Recorded = RecordedSource<any>

export interface Flow {
  groupId: string
  name: string
}

export const FLOW: Flow = { groupId: GIT_GROUP_ID, name: '인증 오류 조사' }

export interface SessionInit {
  wt?: Partial<WorktreeFakeState>
  wtExtra?: Partial<GitWorktreeSource>
  gitStatus?: ProjectGitStatus | null
  gitExtra?: Partial<GitSource>
}

const sessions: Array<{ git: GitSession; wt: GitWorktreeSession }> = []

/** A git session and a worktree session over in-memory sources; `refreshes` lists the Center Diff refresh requests. */
export function setupSession(init: SessionInit = {}) {
  const wt = createWorktreeSourceFake(init.wt ?? {}, init.wtExtra ?? {})
  const fake = createGitSourceFake(init.gitStatus === undefined ? {} : { status: init.gitStatus }, {
    worktree: wt.source,
    ...(init.gitExtra ?? {}),
  })
  const git = createGitSession({ source: fake.source, sleep: manualSleep().sleep })
  const refreshes: GitCenterDiffRefresh[] = []
  const session = createGitWorktreeSession({ git, source: fake.source, onCenterDiffRefresh: (r) => refreshes.push(r) })
  sessions.push({ git, wt: session })
  return { wt, fake, git, session, refreshes }
}

export type Session = ReturnType<typeof setupSession>

/** Dispose every session set up by this file's tests. */
export function disposeSessions(): void {
  for (const s of sessions) {
    s.wt.dispose()
    s.git.dispose()
  }
  sessions.length = 0
}

/** Set the Flow (or none) of a project and let the reads it starts settle. */
export async function openFlow(t: Session, flow: Flow | null = FLOW, projectId: string = GIT_PROJECT_ID): Promise<void> {
  t.git.setContext(projectId, flow)
  await settle()
}

/** How many times `method` was called on a recorded source. */
export function countOf(rec: Recorded, method: string): number {
  return rec.calls.filter((call) => call.method === method).length
}

/** The argument lists of every call of `method`, oldest first. */
export function argsOf(rec: Recorded, method: string): unknown[][] {
  return rec.calls.filter((call) => call.method === method).map((call) => call.args)
}

/** The worktree reads: status, merge judgment, merge results and target change list. */
export function readCounts(t: Session) {
  return {
    status: countOf(t.wt, 'loadStatus'),
    merge: countOf(t.wt, 'loadManualMerge'),
    results: countOf(t.wt, 'loadMergeResults'),
    list: countOf(t.wt, 'loadTargetChanges'),
  }
}

/** The next call of `method` runs the source's own answer now; the answer reaches the caller only after `release`. */
export function holdAnswer(rec: Recorded, method: string): { release: () => void } {
  const gate = deferred<void>()
  rec.once(method, async (...args: unknown[]) => {
    const result = await realAnswer(rec, method, args)
    await gate.promise
    return result
  })
  return { release: () => gate.resolve() }
}

/** The next call of `method` waits for `release`, then runs the source's own answer. */
export function holdCall(rec: Recorded, method: string): { release: () => void } {
  const gate = deferred<void>()
  rec.once(method, async (...args: unknown[]) => {
    await gate.promise
    return realAnswer(rec, method, args)
  })
  return { release: () => gate.resolve() }
}

/** The next call of `method` answers with `value`. */
export function replyOnce(rec: Recorded, method: string, value: unknown): void {
  rec.once(method, async () => value)
}

/** The next call of `method` fails with `error`. */
export function failOnce(rec: Recorded, method: string, error: unknown): void {
  rec.once(method, async () => {
    throw error
  })
}

/** Every later call of `method` runs `impl` (until the test ends). */
export function alwaysAnswer(rec: Recorded, method: string, impl: (...args: unknown[]) => unknown): void {
  rec.source[method] = (...args: unknown[]) => {
    rec.calls.push({ method, args })
    return impl(...args)
  }
}

// The source answers through its recorded method; the call is recorded once, so the extra record of this call is dropped.
function realAnswer(rec: Recorded, method: string, args: unknown[]): Promise<any> {
  const at = rec.calls.length
  const answer = rec.source[method](...args)
  rec.calls.splice(at, 1)
  return answer
}
